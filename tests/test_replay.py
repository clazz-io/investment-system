import csv
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from threading import Barrier

from investment_ledger.db import connect, initialize
from investment_ledger.ids import stable_id
from investment_ledger.importers import import_trades
from investment_ledger.models import Lot, PortfolioState, Position
from investment_ledger.prices import import_prices
from investment_ledger.replay import ReplayRequest, run_replay
from investment_ledger.risk import Rules
from investment_ledger.reports import write_run_reports


class ReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def seed_trades(self, rows: list[dict[str, str]]) -> None:
        fields = [
            "dt",
            "date",
            "symbol",
            "name",
            "biz",
            "trade_class",
            "成交数量_num",
            "成交价格_num",
            "清算金额_num",
            "approx_debt_before",
            "approx_debt_after",
        ]
        path = self.root / f"trades-{len(list(self.root.glob('trades-*.csv')))}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        import_trades(self.conn, "test-account", "legacy", path)

    def seed_prices(self, symbols: list[str], dates: list[str]) -> None:
        path = self.root / "prices.csv"
        fields = ["symbol", "date", "open", "high", "low", "close", "volume", "source"]
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for symbol in symbols:
                for day in dates:
                    writer.writerow(
                        {
                            "symbol": symbol,
                            "date": day,
                            "open": "10",
                            "high": "10",
                            "low": "10",
                            "close": "10",
                            "volume": "1000",
                            "source": "fixture_qfq",
                        }
                    )
        import_prices(self.conn, path)

    def classify(self, symbols: list[str]) -> None:
        with self.conn:
            for i, symbol in enumerate(symbols):
                self.conn.execute(
                    "INSERT INTO instrument_classifications(" 
                    "classification_id, symbol, valid_from, valid_to, stock_type, "
                    "framework_bucket, industry, industry_chain, profit_driver, trade_risk, "
                    "verification_status, source, known_at) VALUES(?, ?, '2025-01-01', NULL, "
                    "'value', 'true_growth', ?, ?, ?, 'low', 'verified', 'fixture', '2025-01-01T00:00:00Z')",
                    (
                        stable_id("class", symbol),
                        symbol,
                        f"industry-{i}",
                        f"chain-{i}",
                        f"driver-{i}",
                    ),
                )

    def request(self, cash: str = "10000") -> ReplayRequest:
        return ReplayRequest(
            account_id="test-account",
            date_from="2026-01-02",
            date_to="2026-01-10",
            rules=Rules.default(),
            initial_state=PortfolioState.empty(Decimal(cash)),
            sample_label="out_of_sample",
            initial_state_verified=True,
        )

    def seed_morning_buy(self):
        self.seed_trades([{
            "dt": "2026-01-02 09:35:00", "date": "2026-01-02", "symbol": "000001",
            "name": "A", "biz": "普通买入", "trade_class": "成长", "成交数量_num": "50",
            "成交价格_num": "10", "清算金额_num": "-500", "approx_debt_before": "0",
            "approx_debt_after": "0",
        }])
        self.classify(["000001"])

    def test_intraday_decision_is_independent_of_same_session_close(self):
        self.seed_morning_buy()
        self.seed_prices(["000001"], ["2026-01-01", "2026-01-02"])
        first = run_replay(self.conn, self.request())
        with self.conn:
            self.conn.execute("UPDATE market_prices SET close='20', high='20' WHERE trade_date='2026-01-02'")
        second = run_replay(self.conn, self.request())
        self.assertEqual("executed", first.scenarios["full_rules"].events[0].decision)
        self.assertEqual(first.scenarios["full_rules"].events, second.scenarios["full_rules"].events)
        self.assertEqual(Decimal("10500"), second.scenarios["full_rules"].daily[0].net_asset)

    def test_prior_close_and_classification_must_be_known_at_execution(self):
        self.seed_morning_buy()
        self.seed_prices(["000002"], ["2026-01-01"])
        self.classify(["000002"])
        holding = Position("000002", "B", Decimal("1"), Decimal("10"))
        request = replace(self.request(), initial_state=PortfolioState(Decimal("10000"), positions={"000002": holding}))
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at='2026-01-02T01:35:00.000001Z'")
        missed = run_replay(self.conn, request).scenarios["full_rules"].events[0]
        self.assertIn("price_unverified", missed.reason_code)
        with self.conn:
            self.conn.execute("UPDATE market_prices SET ingested_at='2026-01-02T01:34:00Z'")
            self.conn.execute("UPDATE instrument_classifications SET known_at='2026-01-02T01:35:00.000001Z' WHERE symbol='000001'")
        decision = run_replay(self.conn, request).scenarios["full_rules"].events[0]
        self.assertIn("classification_unverified", decision.reason_code)
        with self.conn:
            self.conn.execute("UPDATE instrument_classifications SET known_at='2026-01-02T01:34:00Z' WHERE symbol='000001'")
        self.assertEqual("executed", run_replay(self.conn, request).scenarios["full_rules"].events[0].decision)

    def test_carry_in_price_versions_runs_and_keeps_db_equal_to_return(self):
        self.seed_morning_buy()
        first = run_replay(self.conn, self.request())
        self.seed_prices(["000001"], ["2026-01-01"])
        second = run_replay(self.conn, self.request())
        self.assertEqual([Decimal("9500"), Decimal("10000")],
                         [r.scenarios["actual"].daily[0].net_asset for r in (first, second)])
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(second, run_replay(self.conn, self.request()))
        for result in (first, second):
            for scenario, track in result.scenarios.items():
                stored = self.conn.execute(
                    "SELECT net_asset, complete, missing_data_json FROM daily_portfolios WHERE run_id=? AND scenario=?",
                    (result.run_id, scenario),
                ).fetchone()
                daily = track.daily[0]
                self.assertEqual((daily.net_asset, daily.complete, list(daily.missing_symbols)),
                                 (Decimal(stored[0]), bool(stored[1]), json.loads(stored[2])))

    def test_retry_preserves_frozen_receipt_and_detects_divergent_stored_rows(self):
        self.seed_morning_buy()
        first = run_replay(self.conn, self.request())
        stamp = "2026-01-02T16:00:00+08:00"
        with self.conn:
            self.conn.execute("UPDATE replay_runs SET completed_at=? WHERE run_id=?", (stamp, first.run_id))
        self.assertEqual(first, run_replay(self.conn, self.request()))
        self.assertEqual(stamp, self.conn.execute("SELECT completed_at FROM replay_runs WHERE run_id=?", (first.run_id,)).fetchone()[0])
        with self.conn:
            self.conn.execute("UPDATE daily_portfolios SET net_asset='1' WHERE run_id=? AND scenario='actual'", (first.run_id,))
        with self.assertRaisesRegex(ValueError, "stored replay"):
            run_replay(self.conn, self.request())

    def test_same_run_exports_identically_after_wall_clock_changes(self):
        self.seed_morning_buy()
        result = run_replay(self.conn, self.request())
        stamp = "2026-01-02T16:00:00+08:00"
        with self.conn:
            self.conn.execute("UPDATE replay_runs SET completed_at=? WHERE run_id=?", (stamp, result.run_id))
        files = write_run_reports(self.conn, result.run_id, self.root / "older")
        summary = json.loads((self.root / "older" / "run-summary.json").read_text())
        self.assertEqual(stamp, summary["generated_at"])
        run_replay(self.conn, self.request())
        repeated = write_run_reports(self.conn, result.run_id, self.root / "newer")
        self.assertEqual([p.read_bytes() for p in files], [p.read_bytes() for p in repeated])

    def test_replay_cannot_open_with_a_future_portfolio(self):
        self.seed_morning_buy()
        request = replace(self.request(), initial_state=PortfolioState.empty(
            Decimal("10000"), as_of_date="2026-01-08",
        ))
        with self.assertRaisesRegex(ValueError, "initial_state"):
            run_replay(self.conn, request)

    def test_later_trade_with_utc_offset_cannot_supply_an_earlier_price(self):
        self.seed_morning_buy()
        self.seed_trades([{
            "dt": "2026-01-02T02:35:00+00:00", "date": "2026-01-02", "symbol": "000002",
            "name": "B", "biz": "普通卖出", "trade_class": "成长", "成交数量_num": "-1",
            "成交价格_num": "10", "清算金额_num": "10", "approx_debt_before": "0",
            "approx_debt_after": "0",
        }])
        self.classify(["000002"])
        held = Position("000002", "B", Decimal("1"), Decimal("10"), (Lot("2025-12-31", Decimal("1")),))
        request = replace(self.request(), initial_state=PortfolioState(Decimal("10000"), positions={"000002": held}))
        result = run_replay(self.conn, request)
        morning, later = result.scenarios["full_rules"].events
        self.assertEqual(("000001", "price_unverified"), (morning.symbol, morning.reason_code))
        self.assertEqual(("000002", "executed"), (later.symbol, later.decision))

    def test_two_retries_commit_one_set_of_rows(self):
        self.seed_morning_buy()
        barrier = Barrier(2)
        request = self.request()
        def replay_worker():
            with closing(connect(self.root / "ledger.sqlite3")) as worker:
                barrier.wait(timeout=5)
                return run_replay(worker, request)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(replay_worker) for _ in range(2)]
            first, second = (future.result(timeout=10) for future in futures)
        self.assertEqual(first, second)
        self.assertEqual(1, self.conn.execute("SELECT COUNT(*) FROM replay_runs").fetchone()[0])
        self.assertEqual(4, self.conn.execute("SELECT COUNT(*) FROM daily_portfolios").fetchone()[0])

    def test_legacy_report_without_frozen_opening_prices_stays_unknown(self):
        self.seed_morning_buy()
        self.seed_prices(["000001"], ["2026-01-01"])
        held = Position("000001", "A", Decimal("10"), Decimal("10"))
        request = replace(self.request(), initial_state=PortfolioState(Decimal("10000"), positions={"000001": held}))
        result = run_replay(self.conn, request)
        with self.conn:
            self.conn.execute(
                "INSERT INTO replay_runs SELECT 'legacy-run', account_id, date_from, date_to, rule_id, "
                "'legacy-input-hash', json_remove(initial_state_json, '$.opening_prices'), sample_label, "
                "status, started_at, completed_at, error FROM replay_runs WHERE run_id=?", (result.run_id,),
            )
        write_run_reports(self.conn, "legacy-run", self.root / "legacy")
        report = json.loads((self.root / "legacy/run-summary.json").read_text())
        self.assertEqual(["000001"], report["initial_state_missing_prices"])
        self.assertEqual("", report["scenarios"]["actual"]["initial_nav"])

    def test_closed_portfolio_cannot_replay_its_same_session_fills_twice(self):
        self.seed_morning_buy()
        request = replace(self.request(), date_to="2026-01-02")
        close = run_replay(self.conn, request).scenarios["actual"].final_state
        self.assertEqual("2026-01-02", close.as_of_date)
        self.assertEqual(Decimal("50"), close.positions["000001"].quantity)
        with self.assertRaisesRegex(ValueError, "initial_state"):
            run_replay(self.conn, replace(request, initial_state=close))

    def test_initial_report_marks_are_frozen_with_the_run(self):
        self.seed_morning_buy()
        self.seed_prices(["000001"], ["2026-01-02"])
        holding = Position("000001", "A", Decimal("10"), Decimal("10"), (Lot("2025-12-31", Decimal("10")),))
        request = replace(self.request(), initial_state=PortfolioState(Decimal("10000"), positions={"000001": holding}))
        first = run_replay(self.conn, request)
        def summary(result):
            write_run_reports(self.conn, result.run_id, self.root / "report")
            report = json.loads((self.root / "report" / "run-summary.json").read_text())
            return report["initial_state_missing_prices"], report["scenarios"]["actual"]["initial_nav"]
        self.assertEqual((["000001"], ""), summary(first))
        self.seed_prices(["000001"], ["2026-01-01"])
        second = run_replay(self.conn, request)
        self.assertEqual((["000001"], ""), summary(first))
        self.assertEqual(([], "10100"), summary(second))

    def test_scenarios_apply_cumulative_permissions(self) -> None:
        self.seed_trades(
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "融资买入",
                    "trade_class": "成长",
                    "成交数量_num": "100",
                    "成交价格_num": "10",
                    "清算金额_num": "-1000",
                    "approx_debt_before": "0",
                    "approx_debt_after": "1000",
                },
                {
                    "dt": "2026-01-03 09:35:00",
                    "date": "2026-01-03",
                    "symbol": "000002",
                    "name": "B",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "90",
                    "成交价格_num": "10",
                    "清算金额_num": "-900",
                    "approx_debt_before": "1000",
                    "approx_debt_after": "1000",
                },
            ]
        )
        self.seed_prices(["000001", "000002"], ["2026-01-02", "2026-01-03"])
        self.classify(["000001", "000002"])

        result = run_replay(self.conn, self.request())

        actual = result.scenarios["actual"].events
        no_leverage = result.scenarios["no_leverage"].events
        red_gate = result.scenarios["red_gate"].events
        full_rules = result.scenarios["full_rules"].events
        self.assertEqual("executed", actual[0].decision)
        self.assertEqual("blocked", no_leverage[0].decision)
        self.assertEqual("financing_buy_blocked", no_leverage[0].reason_code)
        self.assertEqual("executed", red_gate[1].decision)
        self.assertEqual("blocked", full_rules[1].decision)
        self.assertIn("single_stock_limit", full_rules[1].reason_code)

    def test_oversell_is_partial_and_never_creates_short_position(self) -> None:
        self.seed_trades(
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "50",
                    "成交价格_num": "10",
                    "清算金额_num": "-500",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                },
                {
                    "dt": "2026-01-03 09:35:00",
                    "date": "2026-01-03",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通卖出",
                    "trade_class": "成长",
                    "成交数量_num": "-100",
                    "成交价格_num": "10",
                    "清算金额_num": "1000",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                },
            ]
        )
        self.seed_prices(["000001"], ["2026-01-02", "2026-01-03"])
        self.classify(["000001"])

        result = run_replay(self.conn, self.request())

        self.assertEqual("incomplete", result.status)
        self.assertFalse(result.actual_fidelity_complete)
        for scenario in result.scenarios.values():
            self.assertEqual("partial", scenario.events[1].decision)
            self.assertEqual(Decimal("-50"), scenario.events[1].executed_quantity)
            self.assertNotIn("000001", scenario.final_state.positions)

    def test_actual_scenario_replays_cash_trade_even_if_initial_cash_is_too_low(self) -> None:
        self.seed_trades(
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "100",
                    "成交价格_num": "10",
                    "清算金额_num": "-1000",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                }
            ]
        )
        self.seed_prices(["000001"], ["2026-01-02"])
        self.classify(["000001"])

        result = run_replay(self.conn, self.request(cash="100"))

        actual = result.scenarios["actual"]
        self.assertEqual("executed", actual.events[0].decision)
        self.assertEqual(Decimal("-900"), actual.final_state.cash)
        self.assertEqual("blocked", result.scenarios["no_leverage"].events[0].decision)

    def test_run_hash_is_deterministic_and_initial_state_is_required(self) -> None:
        self.seed_trades(
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "10",
                    "成交价格_num": "10",
                    "清算金额_num": "-100",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                }
            ]
        )
        self.seed_prices(["000001"], ["2026-01-02"])
        self.classify(["000001"])

        first = run_replay(self.conn, self.request())
        second = run_replay(self.conn, self.request())
        self.assertEqual("success", first.status)
        self.assertTrue(first.actual_fidelity_complete)
        self.assertEqual(first.input_sha256, second.input_sha256)
        self.assertEqual(first.run_id, second.run_id)

        invalid = ReplayRequest(
            account_id="test-account",
            date_from="2026-01-02",
            date_to="2026-01-10",
            rules=Rules.default(),
            initial_state=None,
            sample_label="out_of_sample",
            initial_state_verified=True,
        )
        with self.assertRaisesRegex(ValueError, "initial_state"):
            run_replay(self.conn, invalid)

    def test_unverified_initial_state_makes_replay_incomplete_and_changes_hash(self) -> None:
        self.seed_trades(
            [
                {
                    "dt": "2026-01-02 09:35:00",
                    "date": "2026-01-02",
                    "symbol": "000001",
                    "name": "A",
                    "biz": "普通买入",
                    "trade_class": "成长",
                    "成交数量_num": "10",
                    "成交价格_num": "10",
                    "清算金额_num": "-100",
                    "approx_debt_before": "0",
                    "approx_debt_after": "0",
                }
            ]
        )
        self.seed_prices(["000001"], ["2026-01-02"])
        self.classify(["000001"])

        verified = run_replay(self.conn, self.request())
        unverified_request = ReplayRequest(
            account_id="test-account",
            date_from="2026-01-02",
            date_to="2026-01-10",
            rules=Rules.default(),
            initial_state=PortfolioState.empty(Decimal("10000")),
            sample_label="out_of_sample",
            initial_state_verified=False,
        )
        unverified = run_replay(self.conn, unverified_request)

        self.assertEqual("incomplete", unverified.status)
        self.assertFalse(unverified.actual_fidelity_complete)
        self.assertNotEqual(verified.input_sha256, unverified.input_sha256)


if __name__ == "__main__":
    unittest.main()
