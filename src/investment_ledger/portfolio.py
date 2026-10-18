from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType

from .models import (
    ZERO,
    ExecutionResult,
    Lot,
    PortfolioState,
    Position,
    TradeEvent,
)


BUY_TYPES = {"cash_buy", "financing_buy"}
SELL_TYPES = {"cash_sell", "repayment_sell"}


def _blocked(state: PortfolioState, reason: str, detail: str = "") -> ExecutionResult:
    return ExecutionResult(state, "blocked", ZERO, reason, detail)


def _settled_amount(trade: TradeEvent) -> Decimal:
    if trade.settlement_amount != ZERO:
        return abs(trade.settlement_amount)
    gross = abs(trade.quantity) * trade.price
    fee = trade.fee or ZERO
    return gross + fee if trade.business_type in BUY_TYPES else max(gross - fee, ZERO)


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


def _apply_buy(
    state: PortfolioState,
    trade: TradeEvent,
    allow_negative_cash: bool,
) -> ExecutionResult:
    if trade.quantity <= ZERO:
        return _blocked(state, "invalid_quantity", "buy quantity must be positive")
    settled = _settled_amount(trade)
    if (
        trade.business_type == "cash_buy"
        and state.cash < settled
        and not allow_negative_cash
    ):
        return _blocked(
            state,
            "insufficient_cash",
            f"required={settled}; available={state.cash}",
        )

    positions = dict(state.positions)
    existing = positions.get(trade.symbol)
    existing_quantity = ZERO if existing is None else existing.quantity
    existing_cost = ZERO if existing is None else existing.average_cost * existing.quantity
    new_quantity = existing_quantity + trade.quantity
    average_cost = (existing_cost + settled) / new_quantity
    lots = (() if existing is None else existing.lots) + (
        Lot(trade.trade_date, trade.quantity),
    )
    positions[trade.symbol] = Position(
        symbol=trade.symbol,
        name=trade.name,
        quantity=new_quantity,
        average_cost=average_cost,
        lots=lots,
    )
    cash = state.cash - settled if trade.business_type == "cash_buy" else state.cash
    debt = state.debt + settled if trade.business_type == "financing_buy" else state.debt
    return ExecutionResult(
        _new_state(
            state,
            cash=cash,
            debt=debt,
            positions=positions,
            as_of_date=trade.trade_date,
        ),
        "executed",
        trade.quantity,
        "executed",
    )


def _eligible_quantity(position: Position, trade_date: str, enforce_t1: bool) -> Decimal:
    if not enforce_t1:
        return position.quantity
    return sum(
        (lot.quantity for lot in position.lots if lot.acquired_date < trade_date),
        start=ZERO,
    )


def _consume_lots(
    position: Position,
    quantity: Decimal,
    trade_date: str,
    enforce_t1: bool,
) -> tuple[Lot, ...]:
    remaining = quantity
    output: list[Lot] = []
    for lot in position.lots:
        eligible = not enforce_t1 or lot.acquired_date < trade_date
        if eligible and remaining > ZERO:
            consumed = min(lot.quantity, remaining)
            remaining -= consumed
            leftover = lot.quantity - consumed
            if leftover > ZERO:
                output.append(Lot(lot.acquired_date, leftover))
        else:
            output.append(lot)
    return tuple(output)


def _apply_sell(
    state: PortfolioState,
    trade: TradeEvent,
    enforce_t1: bool,
) -> ExecutionResult:
    if trade.quantity >= ZERO:
        return _blocked(state, "invalid_quantity", "sell quantity must be negative")
    position = state.positions.get(trade.symbol)
    if position is None or position.quantity <= ZERO:
        return _blocked(state, "insufficient_position", "no long position")

    requested = abs(trade.quantity)
    eligible = _eligible_quantity(position, trade.trade_date, enforce_t1)
    if eligible <= ZERO:
        return _blocked(
            state,
            "t1_unavailable" if enforce_t1 else "insufficient_position",
            f"requested={requested}; eligible={eligible}",
        )
    executed = min(requested, eligible)
    total_proceeds = _settled_amount(trade)
    proceeds = total_proceeds * executed / requested

    positions = dict(state.positions)
    remaining_quantity = position.quantity - executed
    if remaining_quantity <= ZERO:
        positions.pop(trade.symbol, None)
    else:
        positions[trade.symbol] = Position(
            symbol=position.symbol,
            name=position.name,
            quantity=remaining_quantity,
            average_cost=position.average_cost,
            lots=_consume_lots(position, executed, trade.trade_date, enforce_t1),
        )

    cash = state.cash
    debt = state.debt
    if trade.business_type == "cash_sell":
        cash += proceeds
    else:
        repayment = min(debt, proceeds)
        debt -= repayment
        cash += proceeds - repayment

    if executed == requested:
        decision = "executed"
        reason = "executed"
    else:
        decision = "partial"
        reason = (
            "t1_partial"
            if enforce_t1 and position.quantity >= requested
            else "insufficient_position"
        )
    return ExecutionResult(
        _new_state(
            state,
            cash=cash,
            debt=debt,
            positions=positions,
            as_of_date=trade.trade_date,
        ),
        decision,
        -executed,
        reason,
        f"requested={requested}; executed={executed}",
    )


def apply_trade(
    state: PortfolioState,
    trade: TradeEvent,
    enforce_t1: bool = True,
    allow_negative_cash: bool = False,
) -> ExecutionResult:
    if trade.business_type in BUY_TYPES:
        return _apply_buy(state, trade, allow_negative_cash)
    if trade.business_type in SELL_TYPES:
        return _apply_sell(state, trade, enforce_t1)
    return _blocked(state, "unsupported_business_type", trade.business_type)
