import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

from investment_ledger.models import Lot, PortfolioState, Position, TradeEvent
from investment_ledger.risk import (
    InstrumentClassification,
    Rules,
    evaluate_buy,
    evaluate_portfolio,
    load_rules,
)


def buy(symbol: str, amount: str, day: str = "2026-01-10") -> TradeEvent:
    return TradeEvent(
        trade_id=f"buy-{symbol}",
        traded_at=f"{day}T10:00:00",
        trade_date=day,
        symbol=symbol,
        name=symbol,
        business_type="cash_buy",
        quantity=Decimal(amount) / Decimal("10"),
        price=Decimal("10"),
        settlement_amount=-Decimal(amount),
        fee=None,
        financing=False,
    )


def classification(
    symbol: str,
    *,
    industry: str = "银行",
    chain: str = "金融",
    driver: str = "利差",
    verified: bool = True,
) -> InstrumentClassification:
    return InstrumentClassification(
        symbol=symbol,
        stock_type="value",
        framework_bucket="high_dividend",
        industry=industry,
        industry_chain=chain,
        profit_driver=driver,
        verified=verified,
        source="fixture",
    )


def state_with_positions(
    cash: str,
    debt: str,
    holdings: dict[str, str],
) -> PortfolioState:
    positions = {
        symbol: Position(
            symbol=symbol,
            name=symbol,
            quantity=Decimal(value) / Decimal("10"),
            average_cost=Decimal("10"),
            lots=(Lot("2026-01-01", Decimal(value) / Decimal("10")),),
        )
        for symbol, value in holdings.items()
    }
    return PortfolioState(
        cash=Decimal(cash),
        debt=Decimal(debt),
        positions=MappingProxyType(positions),
        as_of_date="2026-01-09",
    )


class RiskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = Rules.default()

    def test_load_rules_rejects_content_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.json"
            payload = self.rules.to_dict()
            payload["rule_id"] = "wrong-id"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_rules(path)

    def test_account_red_before_trade_blocks_buy(self) -> None:
        state = state_with_positions("100", "500", {"000001": "1000"})
        classes = {"000001": classification("000001")}

        decision = evaluate_buy(
            state,
            buy("000001", "10"),
            {"000001": Decimal("10")},
            classes,
            self.rules,
            mode="red_gate",
        )

        self.assertFalse(decision.allowed)
        self.assertIn("account_red_pretrade", decision.reason_codes)

    def test_post_trade_cash_red_blocks_buy(self) -> None:
        state = state_with_positions("60", "0", {"000001": "940"})
        classes = {"000001": classification("000001")}

        decision = evaluate_buy(
            state,
            buy("000001", "20"),
            {"000001": Decimal("10")},
            classes,
            self.rules,
            mode="red_gate",
        )

        self.assertFalse(decision.allowed)
        self.assertIn("cash_red_posttrade", decision.reason_codes)

    def test_single_stock_active_limit_is_eight_percent(self) -> None:
        state = state_with_positions("10000", "0", {})
        classes = {"000001": classification("000001")}

        allowed = evaluate_buy(
            state,
            buy("000001", "800"),
            {"000001": Decimal("10")},
            classes,
            self.rules,
            mode="full_rules",
        )
        blocked = evaluate_buy(
            state,
            buy("000001", "801"),
            {"000001": Decimal("10")},
            classes,
            self.rules,
            mode="full_rules",
        )

        self.assertTrue(allowed.allowed)
        self.assertFalse(blocked.allowed)
        self.assertIn("single_stock_limit", blocked.reason_codes)

    def test_industry_chain_and_driver_limits_are_independent(self) -> None:
        cases = [
            ("industry_limit", classification("000002", industry="银行", chain="其他", driver="其他")),
            ("industry_chain_limit", classification("000002", industry="其他", chain="金融", driver="其他")),
            ("profit_driver_limit", classification("000002", industry="其他", chain="其他", driver="利差")),
        ]
        limits = {
            "industry_limit": ("1900", "101"),
            "industry_chain_limit": ("2400", "101"),
            "profit_driver_limit": ("2900", "101"),
        }
        for reason, target_class in cases:
            with self.subTest(reason=reason):
                existing, addition = limits[reason]
                state = state_with_positions(
                    str(10000 - Decimal(existing)), "0", {"000001": existing}
                )
                classes = {
                    "000001": classification("000001"),
                    "000002": target_class,
                }
                decision = evaluate_buy(
                    state,
                    buy("000002", addition),
                    {"000001": Decimal("10"), "000002": Decimal("10")},
                    classes,
                    self.rules,
                    mode="full_rules",
                )
                self.assertFalse(decision.allowed)
                self.assertIn(reason, decision.reason_codes)

    def test_buy_emits_profit_driver_absolute_limit_above_thirty_five_percent(self) -> None:
        state = state_with_positions("6600", "0", {"000001": "3400"})
        classes = {
            "000001": classification(
                "000001", industry="银行", chain="金融", driver="共同驱动"
            ),
            "000002": classification(
                "000002", industry="科技", chain="硬件", driver="共同驱动"
            ),
        }

        decision = evaluate_buy(
            state,
            buy("000002", "101"),
            {"000001": Decimal("10"), "000002": Decimal("10")},
            classes,
            self.rules,
            mode="full_rules",
        )

        self.assertIn("profit_driver_limit", decision.reason_codes)
        self.assertIn("profit_driver_absolute_limit", decision.reason_codes)

    def test_portfolio_emits_profit_driver_absolute_limit_above_thirty_five_percent(self) -> None:
        state = state_with_positions("6400", "0", {"000001": "3600"})

        snapshot = evaluate_portfolio(
            state,
            {"000001": Decimal("10")},
            {"000001": classification("000001", driver="共同驱动")},
            self.rules,
        )

        self.assertIn("profit_driver_limit", snapshot.reason_codes)
        self.assertIn("profit_driver_absolute_limit", snapshot.reason_codes)

    def test_missing_or_unverified_classification_fails_closed(self) -> None:
        state = state_with_positions("10000", "0", {})
        for classes in (
            {},
            {"000001": classification("000001", verified=False)},
        ):
            with self.subTest(classes=classes):
                decision = evaluate_buy(
                    state,
                    buy("000001", "100"),
                    {"000001": Decimal("10")},
                    classes,
                    self.rules,
                    mode="full_rules",
                )
                self.assertFalse(decision.allowed)
                self.assertIn("classification_unverified", decision.reason_codes)


if __name__ == "__main__":
    unittest.main()
