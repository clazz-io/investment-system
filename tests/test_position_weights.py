"""Synthetic holdings, quotes and NAV boundaries for the cockpit."""
from datetime import date
from decimal import Decimal
import unittest

from investment_ledger.app.queries import portfolios
from investment_ledger.db import account_reference
from investment_ledger.importers import import_trades_bytes
from tests.test_app import AppFixture
from tests.test_web import WEB_DEPS_AVAILABLE


ANCHOR = date(2026, 1, 2)
DAY = date(2026, 1, 5)


class PositionWeightsTests(AppFixture):
    def setUp(self):
        super().setUp()
        self.seed_verified_snapshot()
        with self.conn:
            self.conn.execute("INSERT INTO instruments(symbol,exchange,name) VALUES('000002','SZ','B')")
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id,as_of_date,symbol,source_batch_id,"
                "name,quantity,market_value,verification_status) "
                "VALUES('a1','2026-01-02','000002','b1','B','10','200','verified')"
            )
            self.conn.execute("UPDATE account_snapshots SET net_asset='10700',stock_market_value='700'")

    def quote(self, close, day=ANCHOR):
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO market_prices(symbol,trade_date,high,low,close,source,ingested_at) "
                "VALUES('000002',?,?,?,?, 'fixture',?)",
                (day.isoformat(), close, close, close, day.isoformat() + "T06:00:00Z"),
            )

    def test_one_unpriced_position_makes_all_weights_unknown(self):
        for close in (None, "0", "-1"):
            with self.subTest(close=close):
                if close is not None:
                    self.quote(close)
                rows = portfolios.positions(self.conn, "a1", ANCHOR)[1]
                risk = portfolios.risk_view(self.conn, "a1", ANCHOR)
                self.assertIsNone(risk.net_asset)
                self.assertFalse(risk.single_stock_weights)
                self.assertEqual((None, None), tuple(r.weight for r in rows))
                self.assertEqual((Decimal(500), None), tuple(r.market_value for r in rows))
                self.assertEqual(("ok", "missing"), tuple(r.price_status for r in rows))
                self.assertTrue(all(r.weight_status == "incomplete_prices" for r in rows))

    def test_priced_positions_require_positive_nav(self):
        self.quote("20")
        for nav in (Decimal(10700), Decimal(0), Decimal(-100)):
            with self.subTest(nav=nav), self.conn:
                self.conn.execute("UPDATE account_snapshots SET net_asset=?,debt=?",
                                  (str(nav), str(10700 - nav)))
                rows = portfolios.positions(self.conn, "a1", ANCHOR)[1]
                risk = portfolios.risk_view(self.conn, "a1", ANCHOR)
                self.assertEqual(nav, risk.net_asset)
                for row in rows:
                    self.assertEqual(risk.single_stock_weights.get(row.symbol), row.weight)
                    self.assertEqual("ok" if nav > 0 else "nonpositive_nav", row.weight_status)

    def test_sold_out_unpriced_security_does_not_block_remaining_weight(self):
        sale = ("成交日期,成交时间,证券代码,证券名称,业务类型,成交数量,成交价格,清算金额\n"
                "2026-01-05,13:10:00,000002,B,普通卖出,10,20,200\n")
        import_trades_bytes(self.conn, "a1", "gf", "synthetic.csv", sale.encode())
        anchor, rows = portfolios.positions(self.conn, "a1", DAY)
        self.assertEqual(ANCHOR.isoformat(), anchor)
        self.assertEqual(["000001"], [r.symbol for r in rows])
        self.assertEqual(Decimal(500) / 10700, rows[0].weight)
        self.assertEqual("ok", rows[0].weight_status)

    def test_zero_quantity_statement_line_is_preserved_but_needs_no_quote(self):
        with self.conn:
            self.conn.execute("UPDATE account_snapshot_positions SET quantity='0.00',market_value='0' "
                              "WHERE symbol='000002'")
            self.conn.execute("UPDATE account_snapshots SET net_asset='10500',stock_market_value='500'")
        risk = portfolios.risk_view(self.conn, "a1", ANCHOR)
        self.assertEqual(Decimal(10500), risk.net_asset)
        rows = portfolios.positions(self.conn, "a1", ANCHOR)[1]
        self.assertEqual(["000001"], [r.symbol for r in rows])
        self.assertEqual(Decimal(500) / 10500, rows[0].weight)
        self.assertEqual("0.00", self.conn.execute("SELECT quantity FROM account_snapshot_positions "
                                                  "WHERE symbol='000002'").fetchone()[0])

    def test_unverified_account_balance_preserves_prices_but_no_weights(self):
        self.quote("20")
        with self.conn:
            self.conn.execute("UPDATE account_snapshots SET verification_status='unverified'")
        rows = portfolios.positions(self.conn, "a1", ANCHOR)[1]
        self.assertEqual([Decimal(500), Decimal(200)], [r.market_value for r in rows])
        self.assertEqual([None, None], [r.weight for r in rows])
        self.assertEqual({"unknown_balance"}, {r.weight_status for r in rows})

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra not installed")
    def test_api_and_pages_distinguish_query_snapshot_and_quote_dates(self):
        from fastapi.testclient import TestClient
        from investment_ledger.web.app import create_app

        self.quote("21", DAY)
        app = create_app(db_path=self.db_path, bootstrap_token="synthetic", secret_path=self.root / "web-key")
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            self.assertEqual(200, client.post("/api/v1/session", json={"token": "synthetic"}).status_code)
            ref = account_reference("a1")
            path = f"/api/v1/accounts/{ref}/positions"
            day = client.get(path, params={"as_of": DAY.isoformat()}).json()
            self.assertEqual((DAY.isoformat(), ANCHOR.isoformat()), (day["as_of"], day["snapshot_date"]))
            self.assertEqual([ANCHOR.isoformat(), DAY.isoformat()], [r["price_date"] for r in day["positions"]])
            partial = client.get(path, params={"as_of": ANCHOR.isoformat()}).json()
            self.assertEqual([None, None], [r["weight"] for r in partial["positions"]])
            self.assertEqual({"incomplete_prices"}, {r["weight_status"] for r in partial["positions"]})
            for route in ("/", f"/portfolio/{ref}"):
                html = client.get(route, params={"as_of": DAY.isoformat()}).text
                self.assertIn("查询日 2026-01-05", html)
                self.assertIn("起始快照 2026-01-02", html)
                self.assertIn("行情日 2026-01-02", html)
                self.assertIn("行情日 2026-01-05", html)
