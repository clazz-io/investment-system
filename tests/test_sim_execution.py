import unittest
from decimal import Decimal
from types import MappingProxyType

from investment_ledger.comparison_models import DecisionOrder
from investment_ledger.models import Lot, PortfolioState, Position
from investment_ledger.sim_execution import CostModel, PriceBar, execute_at_open


D = Decimal


def order(**overrides: object) -> DecisionOrder:
    values: dict[str, object] = {
        "decision_id": "decision-1",
        "batch_id": "batch-1",
        "track": "shadow",
        "sequence_no": 1,
        "symbol": "000001",
        "action": "buy",
        "trade_type": "swing",
        "permission": "allowed",
        "target_weight": D("0.05"),
        "max_weight": D("0.08"),
        "risk_budget_r": D("0.004"),
        "stress_stop_price": D("10"),
        "max_open_gap_pct": D("0.03"),
        "logic_invalidation": "thesis invalidated",
        "valid_from": "2026-08-10",
        "valid_until": "2026-08-12",
        "reason_codes": ("fixture",),
        "evidence_snapshot_ids": ("evidence-1",),
        "verification_status": "verified",
    }
    values.update(overrides)
    return DecisionOrder(**values)  # type: ignore[arg-type]


def bar(**overrides: object) -> PriceBar:
    values: dict[str, object] = {
        "symbol": "000001",
        "trade_date": "2026-08-11",
        "open": D("12"),
        "high": D("12.4"),
        "low": D("11.8"),
        "close": D("12.2"),
        "previous_close": D("12"),
        "volume": D("1000000"),
    }
    values.update(overrides)
    return PriceBar(**values)  # type: ignore[arg-type]


def costs(**overrides: object) -> CostModel:
    values: dict[str, object] = {
        "commission_rate": D("0.00025"),
        "minimum_commission": D("5"),
        "stamp_duty_rate": D("0.0005"),
        "slippage_bps": D("5"),
        "financing_daily_rate": None,
        "main_board_limit_pct": D("0.10"),
        "growth_board_limit_pct": D("0.20"),
        "beijing_limit_pct": D("0.30"),
    }
    values.update(overrides)
    return CostModel(**values)  # type: ignore[arg-type]


def state(
    cash: str = "100000",
    debt: str = "0",
    quantity: str = "0",
    acquired_date: str = "2026-08-10",
    average_cost: str = "10",
) -> PortfolioState:
    positions: dict[str, Position] = {}
    if D(quantity) > D("0"):
        positions["000001"] = Position(
            symbol="000001",
            name="Ping An Bank",
            quantity=D(quantity),
            average_cost=D(average_cost),
            lots=(Lot(acquired_date, D(quantity)),),
        )
    return PortfolioState(
        cash=D(cash), debt=D(debt), positions=MappingProxyType(positions), as_of_date="2026-08-10"
    )


class SimExecutionTests(unittest.TestCase):
    def test_buy_sizes_to_target_weight_in_hundred_share_lots_with_costs(self) -> None:
        result = execute_at_open(state(), order(), bar(), D("100000"), costs())

        self.assertEqual("executed", result.status)
        self.assertEqual(D("400"), result.requested_quantity)
        self.assertEqual(D("400"), result.filled_quantity)
        self.assertEqual(D("12.006"), result.fill_price)
        self.assertEqual(D("4802.400"), result.gross_amount)
        self.assertEqual(D("5"), result.commission)
        self.assertEqual(D("0"), result.stamp_duty)
        self.assertEqual(D("5"), result.fees)
        self.assertEqual(D("2.400"), result.slippage)
        self.assertEqual(D("95192.600"), result.state.cash)
        self.assertEqual(D("12.0185"), result.state.positions["000001"].average_cost)
        self.assertIsInstance(result.state.positions, MappingProxyType)

    def test_add_values_existing_shares_at_the_open_before_slippage(self) -> None:
        result = execute_at_open(
            state(quantity="100"), order(action="add"), bar(), D("48012"), costs()
        )

        self.assertEqual("executed", result.status)
        self.assertEqual(D("100"), result.filled_quantity)
        self.assertEqual(D("200"), result.state.positions["000001"].quantity)

    def test_buy_partially_fills_available_cash_without_creating_debt(self) -> None:
        result = execute_at_open(state(cash="2500"), order(), bar(), D("100000"), costs())

        self.assertEqual("partial", result.status)
        self.assertEqual(D("400"), result.requested_quantity)
        self.assertEqual(D("200"), result.filled_quantity)
        self.assertEqual(D("93.800"), result.state.cash)
        self.assertEqual(D("0"), result.state.debt)
        self.assertEqual(("partial_cash_fill",), result.reason_codes)

    def test_buy_blocks_when_cash_cannot_fund_one_lot(self) -> None:
        result = execute_at_open(state(cash="100"), order(), bar(), D("100000"), costs())

        self.assertEqual("blocked", result.status)
        self.assertEqual(D("0"), result.filled_quantity)
        self.assertEqual("insufficient_cash", result.reason_codes[0])
        self.assertEqual(D("100"), result.state.cash)

    def test_zero_max_weight_prevents_a_buy(self) -> None:
        result = execute_at_open(state(), order(max_weight=D("0")), bar(), D("100000"), costs())

        self.assertEqual("no_op", result.status)
        self.assertEqual(D("0"), result.filled_quantity)
        self.assertEqual(("target_reached",), result.reason_codes)

    def test_permission_precedes_expiry_and_partial_permission_executes(self) -> None:
        blocked = execute_at_open(
            state(), order(permission="blocked", valid_until="2026-08-10"), bar(), D("100000"), costs()
        )
        unverified = execute_at_open(state(), order(permission="unverified"), bar(), D("100000"), costs())
        partial = execute_at_open(state(), order(permission="partial"), bar(), D("100000"), costs())

        self.assertEqual(("permission_blocked",), blocked.reason_codes)
        self.assertEqual(("permission_unverified",), unverified.reason_codes)
        self.assertEqual("executed", partial.status)

    def test_canonical_contract_values_are_accepted(self) -> None:
        for permission in ("allowed", "partial", "blocked", "unverified"):
            with self.subTest(permission=permission):
                result = execute_at_open(
                    state(), order(action="hold", permission=permission), bar(open=None), D("100000"), costs()
                )
                self.assertIn(result.status, {"no_op", "blocked"})

        for action in ("hold", "buy", "add", "trim", "exit", "repay_debt"):
            with self.subTest(action=action):
                execute_at_open(state(), order(action=action), bar(open=None), D("100000"), costs())

        for trade_type in ("swing", "position", "long_term", "execution"):
            with self.subTest(trade_type=trade_type):
                result = execute_at_open(
                    state(), order(action="hold", trade_type=trade_type), bar(open=None), D("100000"), costs()
                )
                self.assertEqual("no_op", result.status)

        risk_exit = execute_at_open(
            state(quantity="100"), order(action="exit", trade_type="risk_exit", target_weight=None, max_weight=None),
            bar(), D("100000"), costs(),
        )
        self.assertEqual("executed", risk_exit.status)

    def test_unknown_contract_values_and_invalid_risk_exit_raise_value_error(self) -> None:
        cases = (
            ("permission", order(permission="unknown"), "unsupported permission: unknown"),
            ("action", order(action="unknown"), "unsupported action: unknown"),
            ("trade_type", order(trade_type="unknown"), "unsupported trade_type: unknown"),
            ("risk_exit", order(action="buy", trade_type="risk_exit"), "risk_exit requires action=exit"),
        )

        for name, invalid_order, message in cases:
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, message):
                    execute_at_open(state(), invalid_order, bar(open=None), D("100000"), costs())

    def test_invalid_dates_and_reversed_order_window_raise_value_error_before_market_gates(self) -> None:
        cases = (
            ("valid_from", order(valid_from="2026-13-01"), bar(open=None), "valid_from must be an ISO date"),
            ("valid_until", order(valid_until="not-a-date"), bar(open=None), "valid_until must be an ISO date"),
            ("bar_date", order(), bar(trade_date="2026/08/11", open=None), "bar.trade_date must be an ISO date"),
            ("window", order(valid_from="2026-08-12", valid_until="2026-08-11"), bar(open=None), "order valid_until must not precede valid_from"),
        )

        for name, invalid_order, invalid_bar, message in cases:
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, message):
                    execute_at_open(state(), invalid_order, invalid_bar, D("100000"), costs())

    def test_mismatched_bar_symbol_raises_before_price_gate(self) -> None:
        with self.assertRaisesRegex(ValueError, "bar symbol must match order symbol"):
            execute_at_open(state(), order(), bar(symbol="600000", open=None), D("100000"), costs())

    def test_executable_permission_with_unverified_status_is_blocked_before_price_gate(self) -> None:
        result = execute_at_open(
            state(), order(verification_status="unverified"), bar(open=None), D("100000"), costs()
        )

        self.assertEqual("blocked", result.status)
        self.assertEqual(("verification_unverified",), result.reason_codes)

    def test_tiny_odd_lot_sale_blocks_when_cash_and_proceeds_cannot_cover_fees(self) -> None:
        initial = state(cash="0", quantity="1")
        result = execute_at_open(
            initial, order(action="exit", target_weight=None, max_weight=None),
            bar(open=D("1"), high=D("1.1"), low=D("0.9"), close=D("1"), previous_close=D("1")),
            D("100000"), costs(),
        )

        self.assertEqual("blocked", result.status)
        self.assertEqual(("insufficient_cash_for_fees",), result.reason_codes)
        self.assertEqual(initial, result.state)

    def test_expired_order_is_blocked_after_permission_check(self) -> None:
        result = execute_at_open(state(), order(valid_until="2026-08-10"), bar(), D("100000"), costs())

        self.assertEqual(("order_expired",), result.reason_codes)

    def test_hold_is_a_price_independent_no_op(self) -> None:
        initial = state(cash="500", debt="100")
        result = execute_at_open(initial, order(action="hold"), bar(open=None, volume=D("0")), D("100000"), costs())

        self.assertEqual("no_op", result.status)
        self.assertEqual(initial, result.state)
        self.assertEqual(("hold",), result.reason_codes)
        self.assertEqual(D("0"), result.fees)

    def test_repay_debt_transfers_minimum_of_cash_and_debt_without_market_costs(self) -> None:
        result = execute_at_open(
            state(cash="500", debt="800"), order(action="repay_debt"), bar(open=None), D("100000"), costs()
        )
        no_cash = execute_at_open(state(cash="0", debt="800"), order(action="repay_debt"), bar(), D("100000"), costs())
        no_debt = execute_at_open(state(cash="500", debt="0"), order(action="repay_debt"), bar(), D("100000"), costs())

        self.assertEqual("executed", result.status)
        self.assertEqual(D("500"), result.filled_quantity)
        self.assertEqual(D("0"), result.state.cash)
        self.assertEqual(D("300"), result.state.debt)
        self.assertEqual(D("0"), result.fees)
        self.assertEqual(("insufficient_cash",), no_cash.reason_codes)
        self.assertEqual(("no_debt",), no_debt.reason_codes)

    def test_price_and_market_gates_have_deterministic_reasons(self) -> None:
        unavailable = execute_at_open(state(), order(), bar(open=None), D("100000"), costs())
        suspended = execute_at_open(state(), order(), bar(volume=D("0")), D("100000"), costs())
        gap_buy = execute_at_open(state(), order(), bar(open=D("12.5")), D("100000"), costs())
        limit_buy = execute_at_open(
            state(), order(), bar(open=D("13.2"), high=D("13.2"), low=D("13.2"), close=D("13.2")), D("100000"), costs()
        )

        self.assertEqual("price_unavailable", unavailable.reason_codes[0])
        self.assertEqual("suspended", suspended.reason_codes[0])
        self.assertEqual("open_gap_exceeded", gap_buy.reason_codes[0])
        self.assertEqual("limit_up_locked", limit_buy.reason_codes[0])

    def test_exit_allows_odd_lot_but_respects_t1_and_limit_down_lock(self) -> None:
        same_day = execute_at_open(
            state(quantity="150", acquired_date="2026-08-11"), order(action="exit", target_weight=None, max_weight=None), bar(), D("100000"), costs()
        )
        locked = execute_at_open(
            state(quantity="150"), order(action="exit", target_weight=None, max_weight=None),
            bar(open=D("10.8"), high=D("10.8"), low=D("10.8"), close=D("10.8")), D("100000"), costs(),
        )
        exited = execute_at_open(
            state(quantity="150"), order(action="exit", target_weight=None, max_weight=None), bar(), D("100000"), costs()
        )

        self.assertEqual("t1_unavailable", same_day.reason_codes[0])
        self.assertEqual("limit_down_locked", locked.reason_codes[0])
        self.assertEqual(D("150"), exited.filled_quantity)
        self.assertNotIn("000001", exited.state.positions)
        self.assertEqual(D("0.900"), exited.slippage)
        self.assertEqual(D("5"), exited.commission)
        self.assertEqual(D("0.899550"), exited.stamp_duty)
        self.assertEqual(D("5.899550"), exited.fees)

    def test_exit_consumes_only_settled_fifo_lots_and_preserves_average_cost(self) -> None:
        initial = PortfolioState(
            cash=D("1000"),
            positions=MappingProxyType({
                "000001": Position(
                    symbol="000001", name="Ping An Bank", quantity=D("300"), average_cost=D("10.5"),
                    lots=(Lot("2026-08-09", D("100")), Lot("2026-08-10", D("100")), Lot("2026-08-11", D("100"))),
                ),
            }),
            as_of_date="2026-08-10",
        )
        result = execute_at_open(
            initial, order(action="exit", target_weight=None, max_weight=None), bar(), D("100000"), costs()
        )

        self.assertEqual("partial", result.status)
        self.assertEqual(D("300"), result.requested_quantity)
        self.assertEqual(D("200"), result.filled_quantity)
        remaining = result.state.positions["000001"]
        self.assertEqual(D("100"), remaining.quantity)
        self.assertEqual(D("10.5"), remaining.average_cost)
        self.assertEqual((Lot("2026-08-11", D("100")),), remaining.lots)

    def test_trim_uses_target_weight_and_never_oversells(self) -> None:
        result = execute_at_open(
            state(quantity="500"), order(action="trim", target_weight=D("0.02"), max_weight=D("0.08")),
            bar(), D("120000"), costs(),
        )
        capped = execute_at_open(
            state(quantity="100"), order(action="trim", target_weight=D("0"), max_weight=D("0.08")),
            bar(), D("100000"), costs(),
        )

        self.assertEqual(D("300"), result.requested_quantity)
        self.assertEqual(D("300"), result.filled_quantity)
        self.assertEqual(D("200"), result.state.positions["000001"].quantity)
        self.assertEqual(D("100"), capped.filled_quantity)
        self.assertNotIn("000001", capped.state.positions)

    def test_trim_calculates_target_shares_at_the_open(self) -> None:
        result = execute_at_open(
            state(quantity="300"), order(action="trim", target_weight=D("0.02"), max_weight=D("0.08")),
            bar(), D("119940"), costs(),
        )

        self.assertEqual(D("200"), result.filled_quantity)
        self.assertEqual(D("100"), result.state.positions["000001"].quantity)

    def test_risk_exit_bypasses_only_the_opening_gap_gate(self) -> None:
        risk_exit = execute_at_open(
            state(quantity="100"), order(action="exit", trade_type="risk_exit", target_weight=None, max_weight=None),
            bar(open=D("11")), D("100000"), costs(),
        )
        ordinary_exit = execute_at_open(
            state(quantity="100"), order(action="exit", target_weight=None, max_weight=None),
            bar(open=D("11")), D("100000"), costs(),
        )
        self.assertEqual("executed", risk_exit.status)
        self.assertEqual("open_gap_exceeded", ordinary_exit.reason_codes[0])

    def test_growth_and_beijing_limits_are_inferred_from_symbol_prefix(self) -> None:
        growth = execute_at_open(
            state(), order(symbol="300001", max_open_gap_pct=D("0.20")), bar(symbol="300001", open=D("13.2"), high=D("13.2"), low=D("13.2"), close=D("13.2")), D("100000"), costs()
        )
        beijing = execute_at_open(
            state(), order(symbol="830001", max_open_gap_pct=D("0.40")), bar(symbol="830001", open=D("15.6"), high=D("15.6"), low=D("15.6"), close=D("15.6")), D("100000"), costs()
        )

        self.assertEqual("executed", growth.status)
        self.assertEqual("limit_up_locked", beijing.reason_codes[0])


if __name__ == "__main__":
    unittest.main()
