import unittest
from decimal import Decimal

from investment_ledger.models import PortfolioState, TradeEvent
from investment_ledger.portfolio import apply_trade


def trade(
    trade_id: str,
    day: str,
    business_type: str,
    quantity: str,
    price: str,
    settlement: str,
) -> TradeEvent:
    return TradeEvent(
        trade_id=trade_id,
        traded_at=f"{day}T10:00:00",
        trade_date=day,
        symbol="000001",
        name="平安银行",
        business_type=business_type,
        quantity=Decimal(quantity),
        price=Decimal(price),
        settlement_amount=Decimal(settlement),
        fee=None,
        financing=business_type in {"financing_buy", "repayment_sell"},
    )


class PortfolioTests(unittest.TestCase):
    def test_cash_buy_and_next_day_sell_rebuild_cash_and_position(self) -> None:
        initial = PortfolioState.empty(cash=Decimal("10000"))

        bought = apply_trade(
            initial,
            trade("b1", "2026-01-02", "cash_buy", "100", "10", "-1001"),
            enforce_t1=True,
        )
        sold = apply_trade(
            bought.state,
            trade("s1", "2026-01-03", "cash_sell", "-100", "10.5", "1048.5"),
            enforce_t1=True,
        )

        self.assertEqual("executed", bought.decision)
        self.assertEqual(Decimal("8999"), bought.state.cash)
        self.assertEqual(Decimal("100"), bought.state.positions["000001"].quantity)
        self.assertEqual(Decimal("10.01"), bought.state.positions["000001"].average_cost)
        self.assertEqual("executed", sold.decision)
        self.assertEqual(Decimal("10047.5"), sold.state.cash)
        self.assertNotIn("000001", sold.state.positions)

    def test_financing_buy_and_repayment_sell_update_debt(self) -> None:
        initial = PortfolioState.empty(cash=Decimal("10000"))

        bought = apply_trade(
            initial,
            trade("b1", "2026-01-02", "financing_buy", "100", "10", "-1001"),
            enforce_t1=True,
        )
        sold = apply_trade(
            bought.state,
            trade("s1", "2026-01-03", "repayment_sell", "-100", "10.5", "1048.5"),
            enforce_t1=True,
        )

        self.assertEqual(Decimal("10000"), bought.state.cash)
        self.assertEqual(Decimal("1001"), bought.state.debt)
        self.assertEqual(Decimal("10047.5"), sold.state.cash)
        self.assertEqual(Decimal("0"), sold.state.debt)

    def test_t1_blocks_same_day_sale_of_new_shares(self) -> None:
        initial = PortfolioState.empty(cash=Decimal("10000"))
        bought = apply_trade(
            initial,
            trade("b1", "2026-01-02", "cash_buy", "100", "10", "-1000"),
            enforce_t1=True,
        )

        sold = apply_trade(
            bought.state,
            trade("s1", "2026-01-02", "cash_sell", "-100", "10", "1000"),
            enforce_t1=True,
        )

        self.assertEqual("blocked", sold.decision)
        self.assertEqual("t1_unavailable", sold.reason_code)
        self.assertEqual(Decimal("0"), sold.executed_quantity)
        self.assertEqual(Decimal("100"), sold.state.positions["000001"].quantity)

    def test_oversell_is_capped_at_available_position(self) -> None:
        initial = PortfolioState.empty(cash=Decimal("10000"))
        bought = apply_trade(
            initial,
            trade("b1", "2026-01-02", "cash_buy", "100", "10", "-1000"),
            enforce_t1=False,
        )

        sold = apply_trade(
            bought.state,
            trade("s1", "2026-01-03", "cash_sell", "-200", "10", "2000"),
            enforce_t1=True,
        )

        self.assertEqual("partial", sold.decision)
        self.assertEqual("insufficient_position", sold.reason_code)
        self.assertEqual(Decimal("-100"), sold.executed_quantity)
        self.assertEqual(Decimal("10000"), sold.state.cash)
        self.assertNotIn("000001", sold.state.positions)

    def test_cash_buy_is_blocked_when_cash_is_insufficient(self) -> None:
        initial = PortfolioState.empty(cash=Decimal("500"))

        result = apply_trade(
            initial,
            trade("b1", "2026-01-02", "cash_buy", "100", "10", "-1000"),
            enforce_t1=True,
        )

        self.assertEqual("blocked", result.decision)
        self.assertEqual("insufficient_cash", result.reason_code)
        self.assertEqual(initial, result.state)


if __name__ == "__main__":
    unittest.main()
