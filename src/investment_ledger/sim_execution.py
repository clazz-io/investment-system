from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import MappingProxyType

from .comparison_models import CostModel, DecisionOrder, PriceBar, SimExecution
from .models import ZERO, Lot, PortfolioState, Position


LOT_SIZE = Decimal("100")
_BUY_ACTIONS = frozenset(("buy", "add"))
_SELL_ACTIONS = frozenset(("trim", "exit"))
_PERMISSIONS = frozenset(("allowed", "partial", "blocked", "unverified"))
_ACTIONS = frozenset(("hold", "buy", "add", "trim", "exit", "repay_debt"))
_TRADE_TYPES = frozenset(("swing", "position", "long_term", "execution", "risk_exit"))


def _date(value: object, field: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be an ISO date") from None


def _validate_contract(order: DecisionOrder, bar: PriceBar) -> tuple[date, date, date]:
    if order.permission not in _PERMISSIONS:
        raise ValueError(f"unsupported permission: {order.permission}")
    if order.action not in _ACTIONS:
        raise ValueError(f"unsupported action: {order.action}")
    if order.trade_type not in _TRADE_TYPES:
        raise ValueError(f"unsupported trade_type: {order.trade_type}")
    if order.trade_type == "risk_exit" and order.action != "exit":
        raise ValueError("risk_exit requires action=exit")
    valid_from = _date(order.valid_from, "valid_from")
    valid_until = _date(order.valid_until, "valid_until")
    trade_date = _date(bar.trade_date, "bar.trade_date")
    if valid_from > valid_until:
        raise ValueError("order valid_until must not precede valid_from")
    if bar.symbol != order.symbol:
        raise ValueError("bar symbol must match order symbol")
    return valid_from, valid_until, trade_date


def _result(
    state: PortfolioState,
    status: str,
    reason: str,
    *,
    requested: Decimal = ZERO,
    filled: Decimal = ZERO,
    fill_price: Decimal | None = None,
    gross: Decimal = ZERO,
    commission: Decimal = ZERO,
    stamp_duty: Decimal = ZERO,
    slippage: Decimal = ZERO,
) -> SimExecution:
    return SimExecution(
        state=state,
        status=status,
        requested_quantity=requested,
        filled_quantity=filled,
        fill_price=fill_price,
        gross_amount=gross,
        commission=commission,
        stamp_duty=stamp_duty,
        fees=commission + stamp_duty,
        slippage=slippage,
        reason_codes=(reason,),
    )


def _new_state(
    state: PortfolioState,
    *,
    cash: Decimal,
    debt: Decimal,
    positions: dict[str, Position],
    as_of_date: str,
) -> PortfolioState:
    return PortfolioState(
        cash=cash,
        debt=debt,
        positions=MappingProxyType(dict(positions)),
        as_of_date=as_of_date,
    )


def _limit_pct(symbol: str, costs: CostModel) -> Decimal:
    if symbol.startswith(("300", "301", "688")):
        return costs.growth_board_limit_pct
    if symbol.startswith(("4", "8")):
        return costs.beijing_limit_pct
    return costs.main_board_limit_pct


def _locked_at_adverse_limit(order: DecisionOrder, bar: PriceBar, costs: CostModel) -> str | None:
    if bar.previous_close is None or bar.previous_close <= ZERO or bar.open is None:
        return None
    if not (bar.open == bar.high == bar.low == bar.close):
        return None
    move = (bar.open - bar.previous_close) / bar.previous_close
    limit = _limit_pct(order.symbol, costs)
    if order.action in _BUY_ACTIONS and move >= limit:
        return "limit_up_locked"
    if order.action in _SELL_ACTIONS and -move >= limit:
        return "limit_down_locked"
    return None


def _adverse_gap(order: DecisionOrder, bar: PriceBar) -> bool:
    if (
        order.max_open_gap_pct is None
        or bar.previous_close is None
        or bar.previous_close <= ZERO
        or bar.open is None
    ):
        return False
    if order.action in _BUY_ACTIONS:
        gap = (bar.open - bar.previous_close) / bar.previous_close
    elif order.action in _SELL_ACTIONS:
        gap = (bar.previous_close - bar.open) / bar.previous_close
    else:
        return False
    return gap > order.max_open_gap_pct


def _fill_price(open_price: Decimal, buying: bool, costs: CostModel) -> Decimal:
    adjustment = costs.slippage_bps / Decimal("10000")
    return open_price * (Decimal("1") + adjustment if buying else Decimal("1") - adjustment)


def _costs(
    quantity: Decimal, fill_price: Decimal, selling: bool, costs: CostModel
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    gross = quantity * fill_price
    commission = max(gross * costs.commission_rate, costs.minimum_commission)
    stamp_duty = gross * costs.stamp_duty_rate if selling else ZERO
    return gross, commission, stamp_duty, commission + stamp_duty


def _settled_quantity(position: Position, trade_date: str) -> Decimal:
    return sum((lot.quantity for lot in position.lots if lot.acquired_date < trade_date), start=ZERO)


def _consume_lots(position: Position, quantity: Decimal, trade_date: str) -> tuple[Lot, ...]:
    remaining = quantity
    output: list[Lot] = []
    for lot in position.lots:
        if lot.acquired_date < trade_date and remaining > ZERO:
            consumed = min(lot.quantity, remaining)
            remaining -= consumed
            leftover = lot.quantity - consumed
            if leftover > ZERO:
                output.append(Lot(lot.acquired_date, leftover))
        else:
            output.append(lot)
    return tuple(output)


def _buy_quantity(
    state: PortfolioState,
    order: DecisionOrder,
    nav: Decimal,
    open_price: Decimal,
    fill_price: Decimal,
) -> Decimal:
    target_weight = min(
        order.target_weight or ZERO,
        order.target_weight if order.max_weight is None else order.max_weight,
    )
    target_value = nav * target_weight
    position = state.positions.get(order.symbol)
    current_quantity = ZERO if position is None else position.quantity
    current_value = current_quantity * open_price
    raw_quantity = max(target_value - current_value, ZERO) / fill_price
    return (raw_quantity // LOT_SIZE) * LOT_SIZE


def _trim_quantity(state: PortfolioState, order: DecisionOrder, nav: Decimal, open_price: Decimal) -> Decimal:
    position = state.positions.get(order.symbol)
    if position is None:
        return ZERO
    target_weight = min(
        order.target_weight or ZERO,
        order.target_weight if order.max_weight is None else order.max_weight,
    )
    target_quantity = ((nav * target_weight) / open_price // LOT_SIZE) * LOT_SIZE
    requested = max(position.quantity - target_quantity, ZERO)
    return (requested // LOT_SIZE) * LOT_SIZE


def _cash_fill_quantity(
    requested: Decimal, fill_price: Decimal, state: PortfolioState, costs: CostModel
) -> Decimal:
    quantity = requested
    while quantity > ZERO:
        gross, _, _, fees = _costs(quantity, fill_price, False, costs)
        if gross + fees <= state.cash:
            return quantity
        quantity -= LOT_SIZE
    return ZERO


def _permission_reason(order: DecisionOrder) -> str | None:
    if order.permission == "blocked":
        return "permission_blocked"
    if order.permission == "unverified":
        return "permission_unverified"
    return None


def execute_at_open(
    state: PortfolioState,
    order: DecisionOrder,
    bar: PriceBar,
    nav: Decimal,
    cost_model: CostModel,
) -> SimExecution:
    valid_from, valid_until, trade_date = _validate_contract(order, bar)
    permission_reason = _permission_reason(order)
    if permission_reason is not None:
        return _result(state, "blocked", permission_reason)
    if order.verification_status != "verified":
        return _result(state, "blocked", "verification_unverified")
    if trade_date < valid_from:
        return _result(state, "blocked", "order_not_yet_valid")
    if trade_date > valid_until:
        return _result(state, "blocked", "order_expired")
    if order.action == "hold":
        return _result(state, "no_op", "hold")
    if order.action == "repay_debt":
        if state.debt <= ZERO:
            return _result(state, "blocked", "no_debt")
        if state.cash <= ZERO:
            return _result(state, "blocked", "insufficient_cash")
        repayment = min(state.cash, state.debt)
        updated = _new_state(
            state,
            cash=state.cash - repayment,
            debt=state.debt - repayment,
            positions=dict(state.positions),
            as_of_date=bar.trade_date,
        )
        return _result(updated, "executed", "repay_debt", requested=repayment, filled=repayment)
    if bar.open is None or bar.open <= ZERO:
        return _result(state, "blocked", "price_unavailable")
    if bar.volume == ZERO:
        return _result(state, "blocked", "suspended")
    limit_reason = _locked_at_adverse_limit(order, bar, cost_model)
    if limit_reason is not None:
        return _result(state, "blocked", limit_reason)
    if not (order.action == "exit" and order.trade_type == "risk_exit") and _adverse_gap(order, bar):
        return _result(state, "blocked", "open_gap_exceeded")

    if order.action in _BUY_ACTIONS:
        price = _fill_price(bar.open, True, cost_model)
        requested = _buy_quantity(state, order, nav, bar.open, price)
        if requested <= ZERO:
            return _result(state, "no_op", "target_reached")
        filled = _cash_fill_quantity(requested, price, state, cost_model)
        if filled <= ZERO:
            return _result(state, "blocked", "insufficient_cash", requested=requested)
        gross, commission, stamp_duty, fees = _costs(filled, price, False, cost_model)
        position = state.positions.get(order.symbol)
        existing_quantity = ZERO if position is None else position.quantity
        existing_cost = ZERO if position is None else position.average_cost * position.quantity
        positions = dict(state.positions)
        positions[order.symbol] = Position(
            symbol=order.symbol,
            name=order.symbol if position is None else position.name,
            quantity=existing_quantity + filled,
            average_cost=(existing_cost + gross + fees) / (existing_quantity + filled),
            lots=(() if position is None else position.lots) + (Lot(bar.trade_date, filled),),
        )
        updated = _new_state(
            state,
            cash=state.cash - gross - fees,
            debt=state.debt,
            positions=positions,
            as_of_date=bar.trade_date,
        )
        status = "executed" if filled == requested else "partial"
        reason = "executed" if status == "executed" else "partial_cash_fill"
        return _result(
            updated, status, reason, requested=requested, filled=filled, fill_price=price,
            gross=gross, commission=commission, stamp_duty=stamp_duty,
            slippage=gross - (filled * bar.open),
        )

    if order.action not in _SELL_ACTIONS:
        return _result(state, "blocked", "unsupported_action")
    position = state.positions.get(order.symbol)
    if position is None or position.quantity <= ZERO:
        return _result(state, "blocked", "insufficient_position")
    price = _fill_price(bar.open, False, cost_model)
    requested = position.quantity if order.action == "exit" else _trim_quantity(state, order, nav, bar.open)
    if requested <= ZERO:
        return _result(state, "no_op", "target_reached")
    settled = _settled_quantity(position, bar.trade_date)
    if settled <= ZERO:
        return _result(state, "blocked", "t1_unavailable", requested=requested)
    filled = min(requested, settled)
    gross, commission, stamp_duty, fees = _costs(filled, price, True, cost_model)
    if state.cash + gross < fees:
        return _result(
            state,
            "blocked",
            "insufficient_cash_for_fees",
            requested=requested,
        )
    positions = dict(state.positions)
    remaining = position.quantity - filled
    if remaining <= ZERO:
        positions.pop(order.symbol, None)
    else:
        positions[order.symbol] = Position(
            symbol=position.symbol,
            name=position.name,
            quantity=remaining,
            average_cost=position.average_cost,
            lots=_consume_lots(position, filled, bar.trade_date),
        )
    updated = _new_state(
        state,
        cash=state.cash + gross - fees,
        debt=state.debt,
        positions=positions,
        as_of_date=bar.trade_date,
    )
    status = "executed" if filled == requested else "partial"
    reason = "executed" if status == "executed" else "t1_partial"
    return _result(
        updated, status, reason, requested=requested, filled=filled, fill_price=price,
        gross=gross, commission=commission, stamp_duty=stamp_duty,
        slippage=(filled * bar.open) - gross,
    )
