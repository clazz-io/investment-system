import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.ids import stable_id
from investment_ledger.importers import import_trades
from investment_ledger.models import PortfolioState
from investment_ledger.prices import import_prices
from investment_ledger.replay import ReplayRequest, run_replay
from investment_ledger.risk import Rules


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
                    "verification_status, source) VALUES(?, ?, '2025-01-01', NULL, "
                    "'value', 'true_growth', ?, ?, ?, 'low', 'verified', 'fixture')",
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
