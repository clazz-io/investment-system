import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from investment_ledger.db import connect, initialize
from investment_ledger.models import PortfolioState
from investment_ledger.operations import rebuild_actual_state


def _seed(conn) -> None:
    conn.execute(
        "INSERT INTO accounts(account_id, broker, created_at) "
        "VALUES('a1', 'gf', '2026-01-01T00:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO import_batches(batch_id, account_id, broker, source_path, "
        "file_sha256, imported_at, status, source_kind) "
        "VALUES('b1', 'a1', 'gf', 'statement.csv', 'h1', '2026-01-01T00:00:00+00:00', "
        "'success', 'statement')"
    )
    conn.execute(
        "INSERT INTO instruments(symbol, exchange, name) VALUES('600000', 'SSE', '浦发')"
    )
    conn.commit()


class RebuildCashEventTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = connect(self.root / "ledger.sqlite3")
        initialize(self.conn)
        _seed(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_external_deposit_is_applied(self) -> None:
        self.conn.execute(
            "INSERT INTO cash_events(event_id, batch_id, account_id, event_at, "
            "event_type, amount) VALUES('e1', 'b1', 'a1', "
            "'2026-01-02T09:00:00+08:00', 'external_deposit', '1000')"
        )
        self.conn.commit()
        result = rebuild_actual_state(
            self.conn,
            account_id="a1",
            date_from="2026-01-02",
            as_of_date="2026-01-02",
            initial_state=PortfolioState.empty(Decimal("0"), as_of_date="2026-01-01"),
            initial_state_verified=True,
        )
        self.assertEqual(Decimal("1000"), result.state.cash)
        self.assertEqual(1, result.applied_cash_events)
        self.assertTrue(result.actual_fidelity_complete)
        self.assertEqual((), result.missing)

    def test_financing_interest_and_withdrawal_apply_in_order(self) -> None:
        self.conn.executemany(
            "INSERT INTO cash_events(event_id, batch_id, account_id, event_at, "
            "event_type, amount) VALUES(?, 'b1', 'a1', ?, ?, ?)",
            [
                ("e1", "2026-01-02T09:00:00+08:00", "external_deposit", "1000"),
                ("e2", "2026-01-03T09:00:00+08:00", "financing_interest", "-25"),
                ("e3", "2026-01-04T09:00:00+08:00", "external_withdrawal", "-300"),
            ],
        )
        self.conn.commit()
        result = rebuild_actual_state(
            self.conn,
            account_id="a1",
            date_from="2026-01-02",
            as_of_date="2026-01-04",
            initial_state=PortfolioState.empty(Decimal("0"), as_of_date="2026-01-01"),
            initial_state_verified=True,
        )
        self.assertEqual(Decimal("675"), result.state.cash)
        self.assertEqual(3, result.applied_cash_events)
        self.assertTrue(result.actual_fidelity_complete)

    def test_cash_event_same_day_applies_before_trades(self) -> None:
        self.conn.execute(
            "INSERT INTO cash_events(event_id, batch_id, account_id, event_at, "
            "event_type, amount) VALUES('e1', 'b1', 'a1', "
            "'2026-01-02T08:00:00+08:00', 'external_deposit', '1200')"
        )
        self.conn.execute(
            "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, "
            "trade_date, symbol, name, business_type, raw_business_type, quantity, price, "
            "settlement_amount, fee, financing) VALUES('t1', 'b1', 'a1', 1, "
            "'2026-01-02T10:00:00+08:00', '2026-01-02', '600000', '浦发', 'cash_buy', "
            "'证券买入', '100', '10.00', '-1005.00', '5.00', 0)"
        )
        self.conn.commit()
        result = rebuild_actual_state(
            self.conn,
            account_id="a1",
            date_from="2026-01-02",
            as_of_date="2026-01-02",
            initial_state=PortfolioState.empty(Decimal("0"), as_of_date="2026-01-01"),
            initial_state_verified=True,
        )
        self.assertEqual(Decimal("195"), result.state.cash)
        self.assertEqual(Decimal("100"), result.state.positions["600000"].quantity)
        self.assertTrue(result.actual_fidelity_complete)

    def test_unverified_corporate_action_marks_incomplete(self) -> None:
        self.conn.execute(
            "INSERT INTO corporate_actions(action_id, account_id, symbol, "
            "source_batch_id, action_date, action_type, cash_amount, verification_status) "
            "VALUES('x1', 'a1', '600000', 'b1', '2026-01-02', 'cash_dividend', '30', "
            "'unverified')"
        )
        self.conn.commit()
        result = rebuild_actual_state(
            self.conn,
            account_id="a1",
            date_from="2026-01-02",
            as_of_date="2026-01-02",
            initial_state=PortfolioState.empty(Decimal("0"), as_of_date="2026-01-01"),
            initial_state_verified=True,
        )
        self.assertEqual(Decimal("30"), result.state.cash)
        self.assertFalse(result.actual_fidelity_complete)
        self.assertIn("unverified_corporate_action:x1", result.missing)

    def test_verified_share_ratio_and_dividend_apply(self) -> None:
        self.conn.execute(
            "INSERT INTO trades(trade_id, batch_id, account_id, source_row, traded_at, "
            "trade_date, symbol, name, business_type, raw_business_type, quantity, price, "
            "settlement_amount, fee, financing) VALUES('t1', 'b1', 'a1', 1, "
            "'2026-01-02T10:00:00+08:00', '2026-01-02', '600000', '浦发', 'cash_buy', "
            "'证券买入', '100', '10.00', '-1005.00', '5.00', 0)"
        )
        self.conn.executemany(
            "INSERT INTO corporate_actions(action_id, account_id, symbol, "
            "source_batch_id, action_date, action_type, cash_per_share, share_ratio, "
            "verification_status) VALUES(?, 'a1', '600000', 'b1', ?, ?, ?, ?, 'verified')",
            [
                ("d1", "2026-01-05", "cash_dividend", "0.10", None),
                ("s1", "2026-01-06", "share_change", None, "0.05"),
            ],
        )
        self.conn.commit()
        result = rebuild_actual_state(
            self.conn,
            account_id="a1",
            date_from="2026-01-02",
            as_of_date="2026-01-06",
            initial_state=PortfolioState.empty(Decimal("1200"), as_of_date="2026-01-01"),
            initial_state_verified=True,
        )
        position = result.state.positions["600000"]
        self.assertEqual(Decimal("105"), position.quantity)
        self.assertEqual(Decimal("205.00"), result.state.cash)  # 1200-1005+100*0.10
        self.assertTrue(result.actual_fidelity_complete)
        self.assertEqual(2, result.applied_corporate_actions)


if __name__ == "__main__":
    unittest.main()
