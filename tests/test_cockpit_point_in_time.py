"""Portfolio reconstruction and historical cockpit views, using synthetic accounts only."""
import json
from datetime import date
from decimal import Decimal
import unittest

from investment_ledger import analysis
from investment_ledger.app.queries import dashboard, portfolios, sectors
from investment_ledger.db import account_reference
from investment_ledger.importers import import_trades_bytes
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE

ANCHOR = date(2026, 1, 2)
DAY = date(2026, 1, 5)


class PortfolioCutoffTests(AppFixture):
    def setUp(self):
        super().setUp()
        self.seed_verified_snapshot()

    def trade(self, day, kind, qty, settlement):
        data = ("成交日期,成交时间,证券代码,证券名称,业务类型,成交数量,成交价格,清算金额\n"
                f"{day},13:10:00,000001,A,{kind},{qty},10,{settlement}\n")
        import_trades_bytes(self.conn, "a1", "gf", "synthetic.csv", data.encode())

    def test_late_statement_can_reconcile_quantity_but_not_certify_historical_risk(self):
        with self.conn:
            self.conn.execute("UPDATE import_batches SET imported_at='2026-03-01T08:00:00Z' WHERE batch_id='b1'")
        risk = portfolios.risk_view(self.conn, "a1", ANCHOR)
        self.assertEqual(Decimal(50), portfolios.positions(self.conn, "a1", ANCHOR)[1][0].quantity)
        self.assertFalse(risk.reliable_for_execution)
        self.assertIn("snapshot_not_known_at_cutoff", risk.reason_codes)

    def test_sold_out_matches_cash_and_previous_date_keeps_position(self):
        self.trade(DAY, "普通卖出", 50, 500)
        self.assertEqual((), portfolios.positions(self.conn, "a1", DAY)[1])
        risk = portfolios.risk_view(self.conn, "a1", DAY)
        self.assertEqual((Decimal("10500"), Decimal(1)), (risk.net_asset, risk.cash_ratio))
        self.assertFalse(risk.reliable_for_execution)
        self.assertEqual(Decimal(50), portfolios.positions(self.conn, "a1", ANCHOR)[1][0].quantity)

    def test_snapshot_day_not_double_counted_and_future_trades_excluded(self):
        self.trade(ANCHOR, "普通买入", 50, -500)
        self.trade(DAY, "普通买入", 50, -500)
        self.trade("2026-01-06", "普通卖出", 100, 1000)
        self.assertEqual(Decimal(100), portfolios.positions(self.conn, "a1", DAY)[1][0].quantity)
        self.assertEqual(Decimal(50), portfolios.positions(self.conn, "a1", ANCHOR)[1][0].quantity)

    def test_incomplete_rebuild_exposes_no_current_position_or_net_asset(self):
        self.trade(DAY, "普通卖出", 100, 1000)  # only 50 shares in the opening statement
        risk = portfolios.risk_view(self.conn, "a1", DAY)
        self.assertFalse(risk.reliable_for_execution)
        self.assertFalse(risk.state_fidelity_complete)
        self.assertIsNone(risk.net_asset)
        self.assertIn("state_replay_incomplete", risk.reason_codes)
        self.assertFalse(portfolios.positions(self.conn, "a1", DAY)[1])

    def test_stale_quotes_and_missing_quotes_never_certify_weights(self):
        self.assertFalse(portfolios.risk_view(self.conn, "a1", DAY).reliable_for_execution)
        with self.conn:
            self.conn.execute("INSERT INTO instruments(symbol,exchange,name) VALUES('000002','SZ','B')")
            self.conn.execute("INSERT INTO account_snapshot_positions(account_id,as_of_date,symbol,"
                              "source_batch_id,name,quantity,market_value,verification_status) "
                              "VALUES('a1','2026-01-02','000002','b1','B','5','50','verified')")
        self.assertTrue(all(row.weight is None for row in portfolios.positions(self.conn, "a1", ANCHOR)[1]))

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
    def test_sale_through_authenticated_cockpit(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        self.trade(DAY, "普通卖出", 50, 500)
        app = create_app(db_path=self.db_path, bootstrap_token="synthetic", secret_path=self.root/"web-key")
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            self.assertEqual(200, client.post("/api/v1/session", json={"token":"synthetic"}).status_code)
            path = "/api/v1/accounts/" + account_reference("a1")
            pos = client.get(path+"/positions", params={"as_of": DAY.isoformat()}).json()
            risk = client.get(path+"/risk", params={"as_of": DAY.isoformat()}).json()["risk"]
            self.assertEqual([], pos["positions"])
            self.assertEqual(ANCHOR.isoformat(), pos["snapshot_date"])
            self.assertFalse(risk["reliable_for_execution"])


class HistoricalDashboardTests(AppFixture):
    def setUp(self):
        super().setUp()
        self.seed_verified_snapshot()

    def call(self, name, at):
        return analysis.register_call(self.conn, subject_type="sector", subject_id="A", claim=name,
                                      direction="up", horizon="month", confidence="medium",
                                      invalidation="synthetic", created_by="fixture", created_at=at,
                                      review_at="2026-01-15")

    def test_future_snapshot_and_failed_import_cannot_change_old_dashboard(self):
        before = dashboard.build(self.conn, as_of=ANCHOR, account_id="a1")
        with self.conn:
            self.conn.execute("INSERT INTO account_snapshots(account_id,as_of_date,net_asset,cash,debt,"
                              "stock_market_value,source_batch_id,verification_status) "
                              "VALUES('a1','2099-12-30','1','1','0','0','b1','verified')")
            self.conn.execute("INSERT INTO import_batches(batch_id,account_id,broker,source_path,"
                              "file_sha256,imported_at,status,source_kind) VALUES('b2','a1','fixture',"
                              "'x','x','2099-12-30T00:00:00Z','failed','trades')")
        after = dashboard.build(self.conn, as_of=ANCHOR, account_id="a1")
        self.assertEqual(before.equity, after.equity)
        self.assertEqual(before.health, after.health)

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
    def test_sector_api_and_html_observe_shanghai_day_and_historical_reviews(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        call = self.call("visible-before-midnight", "2026-01-02T15:59:59.999999Z")
        app = create_app(db_path=self.db_path, bootstrap_token="synthetic", secret_path=self.root/"web-key")
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            self.assertEqual(200, client.post("/api/v1/session", json={"token":"synthetic"}).status_code)
            def past():
                return client.get("/api/v1/sectors?as_of=2026-01-02").json()["open_calls"]
            before = past()
            self.assertEqual(["visible-before-midnight"], [r["claim"] for r in before])
            self.call("hidden-after-midnight", "2026-01-02T16:00:00Z")
            analysis.review_call(self.conn, call_id=call, status="review", reviewed_at="2026-01-04T00:00:00Z")
            analysis.review_call(self.conn, call_id=call, status="hit", reviewed_at="2026-01-06T00:00:00Z")
            self.assertEqual(before, past())
            later = client.get("/api/v1/sectors?as_of=2026-01-05").json()["open_calls"]
            self.assertEqual("review", next(row for row in later if row["call_id"] == call)["status"])
            html = client.get("/sectors?as_of=2026-01-02").text
            self.assertIn("visible-before-midnight", html)
            self.assertNotIn("hidden-after-midnight", html)

    def test_backdated_market_inputs_received_later_cannot_change_a_historical_view(self):
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at='2026-01-02T08:00:00Z'")
            self.conn.execute("UPDATE instrument_classifications SET known_at='2026-01-02T08:00:00Z'")
        before = dashboard.build(self.conn, as_of=ANCHOR, account_id="a1")
        self.assertEqual(Decimal(10500), before.risk.net_asset)
        with self.conn:
            self.conn.execute("INSERT INTO market_prices(symbol,trade_date,high,low,close,adjustment,source,ingested_at) "
                              "VALUES('000001','2026-01-02','100','100','100','qfq','later','2026-03-01T00:00:00Z')")
            self.conn.execute("INSERT INTO instrument_classifications(classification_id,symbol,valid_from,stock_type,"
                              "verification_status,source,known_at) VALUES('later','000001','2026-01-02','growth',"
                              "'unverified','later','2026-03-01T00:00:00Z')")
        after = dashboard.build(self.conn, as_of=ANCHOR, account_id="a1")
        self.assertEqual(before.risk, after.risk)
        self.assertEqual(before.positions, after.positions)
        self.assertEqual(before.health, after.health)

    def test_undated_market_rows_are_gaps_in_historical_risk(self):
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at=NULL")
            self.conn.execute("UPDATE instrument_classifications SET known_at=NULL")
        risk = portfolios.risk_view(self.conn, "a1", ANCHOR)
        self.assertFalse(risk.reliable_for_execution)
        self.assertIsNone(risk.net_asset)
        self.assertIn("000001", risk.missing_prices)

    def test_future_activation_does_not_replace_previously_active_rules(self):
        with self.conn:
            self.conn.execute("INSERT INTO active_rules(scope,rule_id,activated_at,activated_by) VALUES"
                              "('risk','rule_fixture','2026-01-01T12:00:00Z','tester')")
            rules = json.loads(self.conn.execute("SELECT rules_json FROM rule_versions").fetchone()[0])
            rules["stock_to_nav_red_max"] = "0.01"
            self.conn.execute("INSERT INTO rule_versions VALUES(?,?,?,?)", (
                "future", json.dumps(rules), "hash2", "2026-01-02T00:00:00Z"))
        before = portfolios.risk_view(self.conn, "a1", ANCHOR)
        with self.conn:
            self.conn.execute("UPDATE active_rules SET rule_id='future',activated_at='2026-01-05T00:00:00Z'")
        self.assertEqual(before, portfolios.risk_view(self.conn, "a1", ANCHOR))
        self.assertEqual("red", portfolios.risk_view(self.conn, "a1", DAY).status)

    def test_revision_of_past_sector_state_preserves_original_visible_version(self):
        with self.conn:
            self.conn.execute("INSERT INTO analysis_sectors(sector_id,name,taxonomy_version,status,benchmark_id) "
                              "VALUES('A','A','v','active','bench')")
            self.conn.execute("INSERT INTO analysis_sectors(sector_id,name,taxonomy_version,status) "
                              "VALUES('bench','B','v','active')")
            self.conn.executemany("INSERT INTO analysis_sector_members(sector_id,symbol,valid_from,source) "
                                  "VALUES(?,'000001','2026-01-01','fixture')", [("A",), ("bench",)])
            self.conn.execute("INSERT INTO analysis_sector_states VALUES('A','2026-01-02','bench',"
                              "'bottom_watch','bottom_watch',1,'{}','{}','{}','[]','h1','v','2026-01-02T09:00:00Z')")
        before = sectors.latest_states(self.conn, ANCHOR)
        self.assertEqual(1, len(before))
        with self.conn:
            self.conn.execute("UPDATE analysis_sector_states SET inputs_hash='h2',state='main_uptrend',"
                              "known_at='2026-01-03T09:00:00Z'")
        self.assertEqual(before, sectors.latest_states(self.conn, ANCHOR))
        self.assertEqual("h2", sectors.latest_states(self.conn, DAY)[0].inputs_hash)

        # A later correction for an earlier business day must also be invisible to
        # a freshly reconstructed inference with an earlier knowledge timestamp.
        result = analysis.analyze_sector(self.conn, sector_id="A", as_of="2026-01-03",
                                         known_at="2026-01-03T08:00:00Z")
        self.assertEqual("bottom_watch", result.previous_state)
