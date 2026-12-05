from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from investment_ledger.comparison import ComparisonRequest, run_comparison
from investment_ledger.comparison_models import CostModel
from investment_ledger.db import connect, initialize
from investment_ledger.decisions import freeze_decision_packet
from investment_ledger.risk import Rules


D = Decimal


class ComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        with self.conn:
            self.conn.execute(
                "INSERT INTO accounts(account_id, broker, created_at) VALUES('a1', 'fixture', '2026-08-01T00:00:00+00:00')"
            )
            self.conn.executemany(
                "INSERT INTO instruments(symbol, exchange, name) VALUES(?, ?, ?)",
                [("000001", "SZ", "Actual"), ("601567", "SH", "Shadow")],
            )
            self.conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) VALUES(?, ?, ?, ?)",
                (Rules.default().rule_id, json.dumps(Rules.default().to_dict(), sort_keys=True), Rules.default().content_sha256, "2026-08-01T00:00:00+00:00"),
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, stock_market_value, verification_status, verification_reasons_json, reconciliation_tolerance) "
                "VALUES('a1', '2026-08-10', '100000', '20000', '0', '80000', 'verified', '[]', '1')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, available_quantity, average_cost, market_price, market_value, verification_status) "
                "VALUES('a1', '2026-08-10', '000001', 'Actual', '8000', '8000', '10', '10', '80000', 'verified')"
            )
            self.conn.execute(
                "INSERT INTO universe_snapshots(snapshot_id, week_start, cutoff_ts, account_id, holdings_as_of, source_hashes_json, content_sha256, schema_version, verification_status, created_at) "
                "VALUES('u1', '2026-08-10', '2026-08-10T15:00:00+08:00', 'a1', '2026-08-10', '{}', 'universe-hash', '1', 'verified', '2026-08-10T15:00:00+08:00')"
            )
            self.conn.executemany(
                "INSERT INTO universe_members(snapshot_id, symbol, name, stage, source, eligible, classification_status) VALUES('u1', ?, ?, 'watch', 'fixture', 1, 'verified')",
                [("000001", "Actual"), ("601567", "Shadow")],
            )
            self.conn.executemany(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source) VALUES(?, ?, ?, ?, ?, ?, '1000', 'fixture')",
                [
                    ("000001", "2026-08-11", "10", "10", "10", "10"),
                    ("000001", "2026-08-12", "10", "10", "10", "10"),
                    ("601567", "2026-08-11", "10", "10", "10", "10"),
                    ("601567", "2026-08-12", "10", "10", "10", "10"),
                ],
            )
            self.conn.executemany(
                "INSERT INTO instrument_classifications(classification_id, symbol, valid_from, stock_type, framework_bucket, industry, industry_chain, profit_driver, trade_risk, verification_status, source) "
                "VALUES(?, ?, '2020-01-01', 'equity', 'core', 'industry', 'chain', 'driver', 'low', 'verified', 'fixture')",
                [("class-actual", "000001"), ("class-shadow", "601567")],
            )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def request(self) -> ComparisonRequest:
        return ComparisonRequest(
            account_id="a1",
            date_from="2026-08-11",
            date_to="2026-08-12",
            opening_snapshot_date="2026-08-10",
            universe_snapshot_id="u1",
            rules=Rules.default(),
            cost_model=CostModel(
                commission_rate=D("0"), minimum_commission=D("0"), stamp_duty_rate=D("0"),
                slippage_bps=D("0"), financing_daily_rate=None, main_board_limit_pct=D("0.10"),
                growth_board_limit_pct=D("0.20"), beijing_limit_pct=D("0.30"),
            ),
            sample_label="forward",
            trading_dates=("2026-08-11", "2026-08-12"),
        )

    def _batch(self, *, track: str, intent_source: str, as_of_date: str, next_session: str, orders: list[tuple[str, int, str, str, str, str, str | None, str | None]], batch_id: str | None = None, cutoff_ts: str | None = None) -> None:
        batch_id = batch_id or f"{track}-{as_of_date}-{intent_source}"
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_batches(batch_id, as_of_date, cutoff_ts, execution_cutoff_ts, next_session_date, universe_snapshot_id, rule_id, intent_source, generation_json, input_sha256, output_sha256, schema_version, verification_status, status, created_at) "
                "VALUES(?, ?, ?, ?, ?, 'u1', ?, ?, '{}', ?, ?, '1', 'verified', 'ready', ?)",
                (batch_id, as_of_date, cutoff_ts or f"{as_of_date}T15:00:00+08:00", f"{next_session}T09:15:00+08:00", next_session, Rules.default().rule_id, intent_source, f"in-{batch_id}", f"out-{batch_id}", f"{as_of_date}T15:00:00+08:00"),
            )
            self.conn.execute(
                "INSERT INTO decision_active_slots(as_of_date, track, batch_id) VALUES(?, ?, ?)",
                (as_of_date, track, batch_id),
            )
            for decision_id, sequence, symbol, action, permission, verification, target, maximum in orders:
                self.conn.execute(
                    "INSERT INTO decision_orders(decision_id, batch_id, track, sequence_no, symbol, action, trade_type, permission, target_weight, max_weight, valid_from, valid_until, reason_codes_json, evidence_snapshot_ids_json, verification_status) "
                    "VALUES(?, ?, ?, ?, ?, ?, 'swing', ?, ?, ?, ?, ?, '[]', '[]', ?)",
                    (decision_id, batch_id, track, sequence, symbol, action, permission, target, maximum, next_session, next_session, verification),
                )

    def _ending_quantity(self, run_id: str, track: str, symbol: str) -> Decimal:
        row = self.conn.execute(
            "SELECT quantity FROM comparison_daily_positions WHERE run_id = ? AND track = ? AND symbol = ? ORDER BY trade_date DESC LIMIT 1",
            (run_id, track, symbol),
        ).fetchone()
        return D("0") if row is None else D(row["quantity"])

    def _freeze_empty_plan(self, track: str = "filtered") -> str:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO exchange_calendar(exchange, trade_date, is_open, source, verification_status) "
                              "VALUES ('SSE','2026-08-11',1,'fixture','verified')")
        packet = {
            "schema_version": 1,
            "as_of_date": "2026-08-10",
            "cutoff_ts": "2026-08-10T15:00:00+08:00",
            "execution_cutoff_ts": "2026-08-11T09:15:00+08:00",
            "next_session_date": "2026-08-11",
            "universe_snapshot_id": "u1",
            "rule_id": Rules.default().rule_id,
            "intent_source": "pretrade-plan",
            "tracks": [track],
            "evidence": [],
            "orders": [],
        }
        path = self.root / f"empty-{track}.json"
        path.write_text(json.dumps(packet), encoding="utf-8")
        return freeze_decision_packet(
            self.conn, path, "2026-08-11T08:00:00+08:00"
        ).batch_id

    def test_four_tracks_are_independent_and_repeatable(self) -> None:
        """Removing the comparison engine must lose isolated actual/filter/shadow/hold curves."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) VALUES('trades', 'a1', 'fixture', 'fixture', 'trades-hash', '2026-08-11T00:00:00+00:00', 'success')"
            )
            self.conn.execute(
                "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) "
                "VALUES('actual-buy', 'trades', 'a1', 1, '2026-08-11T10:00:00+08:00', '2026-08-11', '000001', 'Actual', 'cash_buy', 'cash_buy', '1000', '10', '-10000', 0)"
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, stock_market_value, verification_status, verification_reasons_json, reconciliation_tolerance) "
                "VALUES('a1', '2026-08-12', '100000', '10000', '0', '90000', 'verified', '[]', '1')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, market_value, verification_status) VALUES('a1', '2026-08-12', '000001', 'Actual', '9000', '90000', 'verified')"
            )
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("shadow-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])

        first = run_comparison(self.conn, self.request())
        second = run_comparison(self.conn, self.request())

        self.assertEqual("incomplete", first.status)
        self.assertEqual("incomplete", first.track_status["filtered"])
        self.assertEqual(first.run_id, second.run_id)
        self.assertEqual(first.input_sha256, second.input_sha256)
        self.assertGreater(self._ending_quantity(first.run_id, "actual", "000001"), D("8000"))
        self.assertEqual(D("8000"), self._ending_quantity(first.run_id, "filtered", "000001"))
        self.assertGreater(self._ending_quantity(first.run_id, "shadow", "601567"), D("0"))
        self.assertEqual(D("8000"), self._ending_quantity(first.run_id, "hold", "000001"))

    def test_true_pretrade_orders_take_precedence_over_execution_proxy(self) -> None:
        """Changing a pretrade plan must affect filtered execution even when broker fills disagree."""
        with self.conn:
            self.conn.execute("INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) VALUES('trades', 'a1', 'fixture', 'fixture', 'proxy-hash', '2026-08-11T00:00:00+00:00', 'success')")
            self.conn.execute(
                "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) VALUES('proxy-buy', 'trades', 'a1', 1, '2026-08-11T10:00:00+08:00', '2026-08-11', '601567', 'Shadow', 'cash_buy', 'cash_buy', '100', '10', '-1000', 0)"
            )
        self._batch(track="filtered", intent_source="pretrade-plan", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("plan-hold", 1, "601567", "hold", "allowed", "verified", None, None)])

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "filtered", "601567"))
        source = self.conn.execute("SELECT intent_source FROM comparison_events WHERE run_id = ? AND track = 'filtered'", (result.run_id,)).fetchone()
        self.assertEqual("pretrade-plan", source["intent_source"])

    def test_missing_close_and_unverified_account_dividend_are_explicitly_incomplete(self) -> None:
        """A stale price or actual-only dividend must not become a counterfactual valuation."""
        with self.conn:
            self.conn.execute("DELETE FROM market_prices WHERE symbol = '000001' AND trade_date = '2026-08-12'")
            self.conn.execute(
                "INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, cash_amount, verification_status) VALUES('account-dividend', 'a1', '000001', '2026-08-11', 'cash_dividend', '10', 'unverified')"
            )

        result = run_comparison(self.conn, self.request())

        self.assertEqual("incomplete", result.status)
        self.assertIn("missing_close:000001", result.reason_codes)
        self.assertEqual("incomplete", result.track_status["filtered"])
        missing = self.conn.execute(
            "SELECT missing_data_json FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-12'",
            (result.run_id,),
        ).fetchone()["missing_data_json"]
        self.assertIn("missing_close:000001", json.loads(missing))

    def test_verified_per_share_dividend_and_external_flow_apply_to_every_track(self) -> None:
        """Removing shared cash-action handling must change at least one of the four cash curves."""
        with self.conn:
            self.conn.execute("INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, cash_per_share, verification_status) VALUES('dividend', 'a1', '000001', '2026-08-11', 'cash_dividend', '0.10', 'verified')")
            self.conn.execute("INSERT INTO cash_events(event_id, account_id, event_at, event_type, amount) VALUES('deposit', 'a1', '2026-08-11T08:00:00+08:00', 'external_deposit', '50')")

        result = run_comparison(self.conn, self.request())

        rows = self.conn.execute(
            "SELECT track, cash, external_flow FROM comparison_daily_portfolios WHERE run_id = ? AND trade_date = '2026-08-11' ORDER BY track",
            (result.run_id,),
        ).fetchall()
        self.assertEqual(["actual", "filtered", "hold", "shadow"], [row["track"] for row in rows])
        self.assertEqual([D("50")] * 4, [D(row["external_flow"]) for row in rows])
        self.assertEqual(D("20850"), D(next(row["cash"] for row in rows if row["track"] == "hold")))

    def test_holdings_only_start_disables_execution_claims(self) -> None:
        """Adding a fabricated opening cash total must be required to enable replay."""
        with self.conn:
            self.conn.execute("UPDATE account_snapshots SET cash = NULL, net_asset = NULL WHERE account_id = 'a1' AND as_of_date = '2026-08-10'")

        result = run_comparison(self.conn, self.request())

        self.assertEqual("incomplete", result.status)
        self.assertEqual("unavailable", result.track_status["filtered"])
        self.assertEqual("unverified", result.track_status["actual_execution"])
        self.assertIn("holdings_only_opening", result.reason_codes)

    def test_unknown_opening_cost_stays_unknown_after_a_sell(self) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE account_snapshot_positions SET average_cost = NULL "
                "WHERE account_id = 'a1' AND as_of_date = '2026-08-10' "
                "AND symbol = '000001'"
            )
            self.conn.execute(
                "INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, "
                "imported_at, status) VALUES('unknown-cost-trades', 'a1', 'fixture', 'fixture', "
                "'unknown-cost-hash', '2026-08-11T00:00:00+00:00', 'success')"
            )
            self.conn.execute(
                "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, "
                "symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) "
                "VALUES('unknown-cost-sell', 'unknown-cost-trades', 'a1', 1, "
                "'2026-08-11T10:00:00+08:00', '2026-08-11', '000001', 'Actual', "
                "'cash_sell', 'cash_sell', '-1000', '10', '10000', 0)"
            )
            self.conn.execute(
                "INSERT INTO account_snapshots(account_id, as_of_date, net_asset, cash, debt, "
                "stock_market_value, verification_status, verification_reasons_json, reconciliation_tolerance) "
                "VALUES('a1', '2026-08-12', '100000', '30000', '0', '70000', 'verified', '[]', '1')"
            )
            self.conn.execute(
                "INSERT INTO account_snapshot_positions(account_id, as_of_date, symbol, name, quantity, "
                "available_quantity, average_cost, market_price, market_value, verification_status) "
                "VALUES('a1', '2026-08-12', '000001', 'Actual', '7000', '7000', NULL, '10', "
                "'70000', 'verified')"
            )

        result = run_comparison(self.conn, self.request())
        details = [
            json.loads(row["detail_json"])
            for row in self.conn.execute(
                "SELECT detail_json FROM comparison_events WHERE run_id = ? "
                "AND action IN ('cash_sell', 'sell') AND execution_status IN ('filled', 'partial')",
                (result.run_id,),
            )
        ]
        persisted_costs = [
            row["average_cost"]
            for row in self.conn.execute(
                "SELECT average_cost FROM comparison_daily_positions WHERE run_id = ? "
                "AND symbol = '000001'",
                (result.run_id,),
            )
        ]

        self.assertGreaterEqual(len(details), 2)
        self.assertTrue(all("realized_pnl" not in detail for detail in details))
        self.assertTrue(all("cost_basis" not in detail for detail in details))
        self.assertTrue(all(detail["net_proceeds"] == "10000" for detail in details))
        self.assertTrue(persisted_costs)
        self.assertTrue(all(cost is None for cost in persisted_costs))

    def test_shadow_order_outside_active_universe_is_not_executed(self) -> None:
        """Changing universe eligibility to false must prevent a manually inserted active order from trading."""
        with self.conn:
            self.conn.execute("UPDATE universe_members SET eligible = 0 WHERE snapshot_id = 'u1' AND symbol = '601567'")
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("outside-shadow", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "shadow", "601567"))
        self.assertIn("outside_frozen_universe:601567", result.reason_codes)

    def test_actual_negative_cash_is_retained_but_marked_incomplete(self) -> None:
        """Removing actual-cash validation would turn an imported overdraft into a successful result."""
        with self.conn:
            self.conn.execute("INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) VALUES('trades', 'a1', 'fixture', 'fixture', 'negative-hash', '2026-08-11T00:00:00+00:00', 'success')")
            self.conn.execute(
                "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) VALUES('overdraft-buy', 'trades', 'a1', 1, '2026-08-11T10:00:00+08:00', '2026-08-11', '601567', 'Shadow', 'cash_buy', 'cash_buy', '3000', '10', '-30000', 0)"
            )

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("-10000"), D(self.conn.execute("SELECT cash FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'actual' AND trade_date = '2026-08-11'", (result.run_id,)).fetchone()["cash"]))
        self.assertIn("actual_negative_cash", result.reason_codes)

    def test_verified_account_quantity_change_applies_only_to_actual(self) -> None:
        """Replacing an account-level quantity delta with a counterfactual share ratio would hide unavailable terms."""
        with self.conn:
            self.conn.execute("INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, quantity_delta, verification_status) VALUES('account-shares', 'a1', '000001', '2026-08-11', 'share_change', '200', 'verified')")

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("8200"), self._ending_quantity(result.run_id, "actual", "000001"))
        self.assertEqual(D("8000"), self._ending_quantity(result.run_id, "hold", "000001"))
        self.assertEqual("incomplete", result.track_status["hold"])

    def test_shadow_open_execution_sizes_from_opening_not_closing_nav(self) -> None:
        """Using the same-day close for target sizing would turn this 500-share buy into 900 shares."""
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '20' WHERE symbol = '000001' AND trade_date = '2026-08-11'")
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("open-nav", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("500"), self._ending_quantity(result.run_id, "shadow", "601567"))

    def test_frozen_calendar_controls_rows_and_moves_off_session_flow_forward(self) -> None:
        """Adding a weekend price must not create a portfolio day outside the frozen calendar."""
        request = replace(self.request(), date_to="2026-08-13", trading_dates=("2026-08-11", "2026-08-13"))
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '99', source = 'unrelated-calendar' WHERE symbol = '000001' AND trade_date = '2026-08-12'")
            self.conn.execute("INSERT INTO cash_events(event_id, account_id, event_at, event_type, amount) VALUES('weekend-flow', 'a1', '2026-08-12T08:00:00+08:00', 'external_deposit', '50')")

        result = run_comparison(self.conn, request)

        days = [row["trade_date"] for row in self.conn.execute("SELECT trade_date FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' ORDER BY trade_date", (result.run_id,))]
        self.assertEqual(["2026-08-11", "2026-08-13"], days)
        self.assertEqual(D("50"), D(self.conn.execute("SELECT external_flow FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-13'", (result.run_id,)).fetchone()["external_flow"]))

    def test_empty_active_pretrade_batch_blocks_execution_derived_proxy(self) -> None:
        """Removing empty active batches from selection would replay this broker fill through the proxy."""
        with self.conn:
            self.conn.execute("INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) VALUES('trades', 'a1', 'fixture', 'fixture', 'empty-plan-trades', '2026-08-11T00:00:00+00:00', 'success')")
            self.conn.execute("INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) VALUES('broker-fill', 'trades', 'a1', 1, '2026-08-11T10:00:00+08:00', '2026-08-11', '601567', 'Shadow', 'cash_buy', 'cash_buy', '100', '10', '-1000', 0)")
        self._batch(track="filtered", intent_source="pretrade-plan", as_of_date="2026-08-10", next_session="2026-08-11", orders=[])

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "filtered", "601567"))
        self.assertFalse(self.conn.execute("SELECT 1 FROM comparison_events WHERE run_id = ? AND track = 'filtered' AND intent_source = 'execution-derived-intent'", (result.run_id,)).fetchone())

    def test_public_frozen_empty_pretrade_packet_blocks_execution_proxy(self) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO import_batches(batch_id, account_id, broker, source_path, file_sha256, imported_at, status) VALUES('public-empty-trades', 'a1', 'fixture', 'fixture', 'public-empty-hash', '2026-08-11T00:00:00+00:00', 'success')")
            self.conn.execute("INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, trade_date, symbol, name, business_type, raw_business_type, quantity, price, settlement_amount, financing) VALUES('public-broker-fill', 'public-empty-trades', 'a1', 1, '2026-08-11T10:00:00+08:00', '2026-08-11', '601567', 'Shadow', 'cash_buy', 'cash_buy', '100', '10', '-1000', 0)")
        batch_id = self._freeze_empty_plan()

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "filtered", "601567"))
        self.assertEqual(batch_id, self.conn.execute(
            "SELECT batch_id FROM decision_active_slots WHERE as_of_date = '2026-08-10' AND track = 'filtered'"
        ).fetchone()[0])
        self.assertFalse(self.conn.execute(
            "SELECT 1 FROM comparison_events WHERE run_id = ? AND track = 'filtered'",
            (result.run_id,),
        ).fetchone())

    def test_future_batch_cannot_backfill_an_earlier_execution_day(self) -> None:
        self._batch(
            track="shadow", intent_source="model", as_of_date="2026-08-11",
            next_session="2026-08-12", batch_id="future-shadow",
            orders=[("future-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")],
        )
        with self.conn:
            self.conn.execute(
                "UPDATE decision_orders SET valid_from = '2026-08-11', valid_until = '2026-08-11' WHERE batch_id = 'future-shadow'"
            )

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "shadow", "601567"))
        self.assertFalse(self.conn.execute(
            "SELECT 1 FROM comparison_events WHERE run_id = ? AND source_id = 'future-buy'",
            (result.run_id,),
        ).fetchone())

    def test_exact_true_plan_beats_overlapping_old_plan_and_derived_batches(self) -> None:
        """A current empty true plan is a hold instruction, not an invitation to mix older intent."""
        self._batch(track="filtered", intent_source="pretrade-plan", as_of_date="2026-08-10", next_session="2026-08-12", batch_id="old-plan", orders=[("old-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        self._batch(track="filtered", intent_source="execution-derived-intent", as_of_date="2026-08-11", next_session="2026-08-11", batch_id="derived", orders=[("derived-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        self._batch(track="filtered", intent_source="pretrade-plan", as_of_date="2026-08-09", next_session="2026-08-11", batch_id="exact-empty", orders=[])
        with self.conn:
            self.conn.execute("UPDATE decision_orders SET valid_until = '2026-08-11' WHERE batch_id = 'old-plan'")

        result = run_comparison(self.conn, self.request())

        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "filtered", "601567"))
        self.assertFalse(self.conn.execute("SELECT 1 FROM comparison_events WHERE run_id = ? AND track = 'filtered'", (result.run_id,)).fetchone())

    def test_overlapping_true_plan_beats_exact_execution_derived_batch(self) -> None:
        self._batch(
            track="filtered", intent_source="pretrade-plan", as_of_date="2026-08-09",
            next_session="2026-08-11", batch_id="overlapping-true",
            orders=[("true-hold", 1, "601567", "hold", "allowed", "verified", None, None)],
        )
        self._batch(
            track="filtered", intent_source="execution-derived-intent", as_of_date="2026-08-11",
            next_session="2026-08-12", batch_id="exact-derived-later",
            orders=[("exact-derived-buy-later", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")],
        )
        with self.conn:
            self.conn.execute(
                "UPDATE decision_orders SET valid_until = '2026-08-12' WHERE batch_id = 'overlapping-true'"
            )

        result = run_comparison(self.conn, self.request())

        rows = self.conn.execute(
            "SELECT source_id FROM comparison_events WHERE run_id = ? AND track = 'filtered' ORDER BY sequence_no",
            (result.run_id,),
        ).fetchall()
        self.assertEqual(["true-hold", "true-hold"], [row["source_id"] for row in rows])
        self.assertEqual(D("0"), self._ending_quantity(result.run_id, "filtered", "601567"))

    def test_latest_execution_derived_batch_is_selected_without_mixing(self) -> None:
        """Only one derived batch may contribute orders when no true plan applies."""
        self._batch(track="filtered", intent_source="execution-derived-intent", as_of_date="2026-08-10", next_session="2026-08-12", batch_id="old-derived", orders=[("old-derived-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        self._batch(track="filtered", intent_source="execution-derived-intent", as_of_date="2026-08-11", next_session="2026-08-11", batch_id="exact-derived", orders=[("exact-derived-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        with self.conn:
            self.conn.execute("UPDATE decision_orders SET valid_until = '2026-08-11' WHERE batch_id = 'old-derived'")

        result = run_comparison(self.conn, self.request())

        rows = self.conn.execute("SELECT source_id, intent_source FROM comparison_events WHERE run_id = ? AND track = 'filtered'", (result.run_id,)).fetchall()
        self.assertEqual([("exact-derived-buy", "execution-derived-intent")], [(row["source_id"], row["intent_source"]) for row in rows])
        self.assertEqual(D("500"), self._ending_quantity(result.run_id, "filtered", "601567"))

    def test_shadow_selects_one_exact_batch_and_empty_exact_batch_means_hold(self) -> None:
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-09", next_session="2026-08-11", batch_id="old-shadow", orders=[("old-shadow-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-12", batch_id="empty-exact-shadow", orders=[])
        with self.conn:
            self.conn.execute("UPDATE decision_orders SET valid_until = '2026-08-12' WHERE batch_id = 'old-shadow'")

        result = run_comparison(self.conn, self.request())

        day_two = self.conn.execute(
            "SELECT source_id FROM comparison_events WHERE run_id = ? AND track = 'shadow' AND execution_date = '2026-08-12'",
            (result.run_id,),
        ).fetchall()
        self.assertEqual([], day_two)
        self.assertEqual(D("500"), self._ending_quantity(result.run_id, "shadow", "601567"))

    def test_verified_action_uses_raw_prices_and_unavailable_shadow_has_no_events(self) -> None:
        """Explicit verified actions force raw prices while an unavailable shadow has no synthetic activity."""
        with self.conn:
            self.conn.execute("UPDATE market_prices SET adjustment = 'qfq' WHERE symbol = '000001'")
            self.conn.executemany("INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, adjustment, source) VALUES('000001', ?, '20', '20', '20', '20', '1000', 'raw', 'fixture')", [("2026-08-11",), ("2026-08-12",)])
            self.conn.execute("INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, cash_per_share, verification_status) VALUES('raw-action', 'a1', '000001', '2026-08-11', 'cash_dividend', '0', 'verified')")
            self.conn.execute("UPDATE account_snapshots SET net_asset = '70000' WHERE account_id = 'a1' AND as_of_date = '2026-08-10'")
            self.conn.execute("INSERT INTO cash_events(event_id, account_id, event_at, event_type, amount) VALUES('shadow-flow', 'a1', '2026-08-11T08:00:00+08:00', 'external_deposit', '50')")

        result = run_comparison(self.conn, self.request())

        hold = self.conn.execute("SELECT market_value FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-11'", (result.run_id,)).fetchone()
        shadow = self.conn.execute("SELECT market_value, net_asset FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'shadow' AND trade_date = '2026-08-11'", (result.run_id,)).fetchone()
        self.assertEqual(D("160000"), D(hold["market_value"]))
        self.assertEqual((None, None), (shadow["market_value"], shadow["net_asset"]))
        self.assertFalse(self.conn.execute("SELECT 1 FROM comparison_events WHERE run_id = ? AND track = 'shadow'", (result.run_id,)).fetchone())

    def test_unverified_other_account_and_out_of_window_actions_do_not_force_raw_policy(self) -> None:
        """Only verified explicit actions for this account and window can select raw price series."""
        with self.conn:
            self.conn.execute("UPDATE market_prices SET adjustment = 'qfq' WHERE symbol = '000001'")
            self.conn.execute("INSERT INTO accounts(account_id, broker, created_at) VALUES('a2', 'fixture', 't')")
            self.conn.executemany("INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, cash_per_share, verification_status) VALUES(?, ?, '000001', ?, 'cash_dividend', '1', ?)", [("unverified", "a1", "2026-08-11", "unverified"), ("other-account", "a2", "2026-08-11", "verified"), ("outside-window", "a1", "2026-08-13", "verified")])

        result = run_comparison(self.conn, self.request())

        row = self.conn.execute("SELECT market_value FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-11'", (result.run_id,)).fetchone()
        self.assertEqual(D("80000"), D(row["market_value"]))

    def test_qfq_series_hole_does_not_fallback_to_available_raw_day(self) -> None:
        with self.conn:
            self.conn.execute("UPDATE market_prices SET adjustment = 'raw' WHERE symbol = '000001'")
            self.conn.execute("INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, adjustment, source) VALUES('000001', '2026-08-11', '20', '20', '20', '20', '1000', 'qfq', 'fixture')")

        result = run_comparison(self.conn, self.request())

        first = self.conn.execute("SELECT market_value FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-11'", (result.run_id,)).fetchone()
        second = self.conn.execute("SELECT market_value, missing_data_json FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-12'", (result.run_id,)).fetchone()
        self.assertEqual(D("160000"), D(first["market_value"]))
        self.assertIsNone(second["market_value"])
        self.assertIn("missing_close:000001", json.loads(second["missing_data_json"]))

    def test_verified_action_without_raw_series_fails_closed(self) -> None:
        with self.conn:
            self.conn.execute("UPDATE market_prices SET adjustment = 'qfq' WHERE symbol = '000001'")
            self.conn.execute("INSERT INTO corporate_actions(action_id, account_id, symbol, action_date, action_type, cash_per_share, verification_status) VALUES('raw-required', 'a1', '000001', '2026-08-11', 'cash_dividend', '0', 'verified')")

        result = run_comparison(self.conn, self.request())

        self.assertIn("required_raw_price_missing:000001", result.reason_codes)
        self.assertIsNone(self.conn.execute(
            "SELECT market_value FROM comparison_daily_portfolios WHERE run_id = ? AND track = 'hold' AND trade_date = '2026-08-11'",
            (result.run_id,),
        ).fetchone()[0])

    def test_previous_close_uses_and_hashes_only_the_frozen_adjustment(self) -> None:
        with self.conn:
            self.conn.execute("UPDATE market_prices SET adjustment = 'raw' WHERE symbol = '601567'")
            self.conn.execute("INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, adjustment, source) VALUES('601567', '2026-08-10', '1', '1', '1', '1', '1000', 'raw', 'fixture')")
            self.conn.executemany(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, adjustment, source) VALUES('601567', ?, ?, ?, ?, ?, '1000', 'qfq', 'fixture')",
                [
                    ("2026-08-10", "10", "10", "10", "10"),
                    ("2026-08-11", "10", "10", "10", "10"),
                    ("2026-08-12", "10", "10", "10", "10"),
                ],
            )
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("adjustment-buy", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        with self.conn:
            self.conn.execute("UPDATE decision_orders SET max_open_gap_pct = '0.03' WHERE decision_id = 'adjustment-buy'")

        first = run_comparison(self.conn, self.request())
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '2' WHERE symbol = '601567' AND trade_date = '2026-08-10' AND adjustment = 'raw'")
        unselected_change = run_comparison(self.conn, self.request())
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '9' WHERE symbol = '601567' AND trade_date = '2026-08-10' AND adjustment = 'qfq'")
        selected_change = run_comparison(self.conn, self.request())

        self.assertEqual(D("500"), self._ending_quantity(first.run_id, "shadow", "601567"))
        self.assertEqual(first.run_id, unselected_change.run_id)
        self.assertNotEqual(first.run_id, selected_change.run_id)
        self.assertEqual(D("0"), self._ending_quantity(selected_change.run_id, "shadow", "601567"))

    def test_identical_run_loads_persisted_result_without_simulating_again(self) -> None:
        first = run_comparison(self.conn, self.request())

        with patch("investment_ledger.comparison._trade_days", side_effect=AssertionError("simulation reran")):
            second = run_comparison(self.conn, self.request())

        self.assertEqual(first, second)

    def test_identical_incomplete_opening_run_loads_without_daily_rows(self) -> None:
        with self.conn:
            self.conn.execute("UPDATE account_snapshots SET cash = NULL, net_asset = NULL WHERE account_id = 'a1' AND as_of_date = '2026-08-10'")
        first = run_comparison(self.conn, self.request())
        self.assertEqual(0, self.conn.execute(
            "SELECT COUNT(*) FROM comparison_daily_portfolios WHERE run_id = ?", (first.run_id,)
        ).fetchone()[0])

        with patch("investment_ledger.comparison._trade_days", side_effect=AssertionError("simulation reran")):
            second = run_comparison(self.conn, self.request())

        self.assertEqual(first, second)

    def test_legacy_comparison_labels_are_rejected(self) -> None:
        """Comparison calibration labels are deliberately distinct from replay labels."""
        for label in ("in_sample", "out_of_sample"):
            with self.assertRaisesRegex(ValueError, "sample_label"):
                run_comparison(self.conn, replace(self.request(), sample_label=label))

    def test_reachable_input_mutations_change_hash_but_unrelated_price_does_not(self) -> None:
        """Hashing all market rows would change the run for an unrelated instrument, while missing prior close would not."""
        self._batch(track="shadow", intent_source="model", as_of_date="2026-08-10", next_session="2026-08-11", orders=[("hash-shadow", 1, "601567", "buy", "allowed", "verified", "0.05", "0.08")])
        with self.conn:
            self.conn.execute("INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source) VALUES('601567', '2026-08-10', '9', '9', '9', '9', '1000', 'fixture')")
            self.conn.execute("INSERT INTO instruments(symbol, exchange, name) VALUES('300001', 'SZ', 'Unrelated')")
            self.conn.execute("INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source) VALUES('300001', '2026-08-11', '1', '1', '1', '1', '1000', 'fixture')")
        first = run_comparison(self.conn, self.request())
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '2' WHERE symbol = '300001' AND trade_date = '2026-08-11'")
        unrelated = run_comparison(self.conn, self.request())
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close = '8' WHERE symbol = '601567' AND trade_date = '2026-08-10'")
        previous_close = run_comparison(self.conn, self.request())
        cost_changed = run_comparison(self.conn, replace(self.request(), cost_model=replace(self.request().cost_model, slippage_bps=D("1"))))

        self.assertEqual(first.run_id, unrelated.run_id)
        self.assertNotEqual(first.run_id, previous_close.run_id)
        self.assertNotEqual(previous_close.run_id, cost_changed.run_id)

    def test_invalid_trading_dates_are_rejected(self) -> None:
        """Accepting duplicate, weekend-derived, or out-of-range dates would make the frozen calendar mutable."""
        for dates in ((), ("2026-08-12", "2026-08-11"), ("2026-08-11", "2026-08-11"), ("2026-08-10",)):
            with self.assertRaisesRegex(ValueError, "trading_dates"):
                run_comparison(self.conn, replace(self.request(), trading_dates=dates))

    def test_actual_zero_order_plan_changes_run_identity_and_is_frozen(self) -> None:
        first = run_comparison(self.conn, self.request())
        self._batch(
            track="actual",
            intent_source="pretrade-plan",
            as_of_date="2026-08-10",
            next_session="2026-08-11",
            orders=[],
            batch_id="actual-empty-plan",
        )

        second = run_comparison(self.conn, self.request())

        self.assertNotEqual(first.run_id, second.run_id)
        row = self.conn.execute(
            "SELECT detail_json FROM comparison_events WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (second.run_id,),
        ).fetchone()
        self.assertIsNotNone(row)
        manifest = json.loads(row["detail_json"])
        selected = manifest["plans"]["2026-08-11"]["actual"]
        self.assertEqual("actual-empty-plan", selected["batch_id"])
        self.assertEqual([], selected["orders"])
        self.assertEqual("verified", selected["verification_status"])

    def test_scoring_manifest_freezes_price_adjustment_bars_and_tolerance(self) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO market_prices(symbol, trade_date, open, high, low, close, volume, source) "
                "VALUES('000001', '2026-08-10', '9', '9', '9', '9', '1000', 'fixture')"
            )
        request = replace(
            self.request(),
            cost_model=replace(
                self.request().cost_model,
                attribution_tolerance_cny=D("0.25"),
            ),
        )

        result = run_comparison(self.conn, request)
        row = self.conn.execute(
            "SELECT detail_json FROM comparison_events WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (result.run_id,),
        ).fetchone()
        manifest = json.loads(row["detail_json"])
        bar = manifest["price_bars"]["2026-08-11"]["000001"]

        self.assertEqual(2, manifest["manifest_version"])
        self.assertEqual("0.25", manifest["attribution_tolerance_cny"])
        self.assertEqual("unknown", bar["adjustment"])
        self.assertEqual("10", bar["open"])
        self.assertEqual("10", bar["close"])
        self.assertEqual("9", bar["previous_close"])
        stored_costs = json.loads(self.conn.execute(
            "SELECT cost_model_json FROM comparison_runs WHERE run_id = ?", (result.run_id,)
        ).fetchone()[0])
        self.assertEqual("0.25", stored_costs["attribution_tolerance_cny"])

    def test_scoring_manifest_projects_private_evidence_to_minimum_fields(self) -> None:
        self._batch(
            track="actual", intent_source="pretrade-plan", as_of_date="2026-08-10",
            next_session="2026-08-11", batch_id="private-plan",
            orders=[(
                "private-order", 1, "000001", "buy", "allowed", "verified",
                "0.05", "0.08",
            )],
        )
        raw_source = "broker/private/account/a1"
        private_logic = "PRIVATE LOGIC: sell only after account 998877 recovers"
        private_signal = "PRIVATE SIGNAL for account 998877"
        private_reason = "PRIVATE REASON from broker account 998877"
        with self.conn:
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, "
                "scope_id, signal_type, payload_json, verification_status, source) VALUES(" 
                "'private-evidence', '2026-08-10', '2026-08-10T14:00:00+08:00', "
                "'account', 'private-account-identifier', 'account_permission', ?, 'verified', ?)",
                (json.dumps({
                    "status": "pass",
                    "subchecks": {
                        "account_gate": "pass", "market_gate": "red",
                        "private_account_number": "pass",
                    },
                    "note": "private investment thesis",
                    "nested": {"broker": "secret broker account"},
                }), raw_source),
            )
            self.conn.execute(
                "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, "
                "scope_id, signal_type, payload_json, verification_status, source) VALUES(" 
                "'private-signal-evidence', '2026-08-10', '2026-08-10T14:00:00+08:00', "
                "'account', 'private-account-identifier', ?, '{\"status\":\"pass\"}', "
                "'verified', ?)",
                (private_signal, raw_source),
            )
            self.conn.execute(
                "UPDATE decision_orders SET logic_invalidation = ?, "
                "reason_codes_json = ?, evidence_snapshot_ids_json = ? "
                "WHERE decision_id = 'private-order'",
                (
                    private_logic,
                    json.dumps([
                        "within_position_limit",
                        "profit_driver_absolute_limit",
                        private_reason,
                    ]),
                    json.dumps(["private-evidence", "private-signal-evidence"]),
                ),
            )

        result = run_comparison(self.conn, self.request())
        row = self.conn.execute(
            "SELECT detail_json FROM comparison_events WHERE run_id = ? "
            "AND source_type = 'scoring_manifest'",
            (result.run_id,),
        ).fetchone()
        manifest = json.loads(row["detail_json"])
        plan = manifest["plans"]["2026-08-11"]["actual"]
        evidence = next(
            item for item in plan["evidence"]
            if item["snapshot_id"] == "private-evidence"
        )
        encoded = json.dumps(evidence, sort_keys=True)
        encoded_manifest = json.dumps(manifest, sort_keys=True)

        self.assertEqual({
            "snapshot_id", "as_of_date", "available_at", "signal_type",
            "verification_status", "scoring", "payload_sha256", "source_sha256",
        }, set(evidence))
        self.assertEqual({
            "status": "pass",
            "subchecks": {"account_gate": "pass", "market_gate": "red"},
        }, evidence["scoring"])
        self.assertEqual(hashlib.sha256(raw_source.encode()).hexdigest(), evidence["source_sha256"])
        self.assertNotIn("private-account-identifier", encoded)
        self.assertNotIn("private_account_number", encoded)
        self.assertNotIn(raw_source, encoded)
        self.assertNotIn("private investment thesis", encoded)
        self.assertNotIn("secret broker account", encoded)
        self.assertTrue(plan["orders"][0]["logic_invalidation_present"])
        self.assertNotIn("logic_invalidation", plan["orders"][0])
        self.assertEqual("within_position_limit", plan["orders"][0]["reason_codes"][0])
        self.assertEqual(
            "profit_driver_absolute_limit",
            plan["orders"][0]["reason_codes"][1],
        )
        self.assertTrue(plan["orders"][0]["reason_codes"][2].startswith("sha256:"))
        self.assertNotIn(private_logic, encoded_manifest)
        self.assertNotIn(private_signal, encoded_manifest)
        self.assertNotIn(private_reason, encoded_manifest)

    def test_invalid_attribution_tolerance_is_rejected_before_writes(self) -> None:
        for tolerance in (D("-0.01"), D("NaN"), D("Infinity")):
            with self.subTest(tolerance=tolerance):
                request = replace(
                    self.request(),
                    cost_model=replace(
                        self.request().cost_model,
                        attribution_tolerance_cny=tolerance,
                    ),
                )
                before = self.conn.execute("SELECT COUNT(*) FROM comparison_runs").fetchone()[0]
                with self.assertRaisesRegex(ValueError, "attribution_tolerance_cny"):
                    run_comparison(self.conn, request)
                self.assertEqual(
                    before,
                    self.conn.execute("SELECT COUNT(*) FROM comparison_runs").fetchone()[0],
                )


if __name__ == "__main__":
    unittest.main()
