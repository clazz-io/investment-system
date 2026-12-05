from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from .models import ExecutionResult, Lot, PortfolioState, Position, ZERO
from .portfolio import apply_trade
from .replay import serialize_state, trade_from_row


_CASH_EVENT_TYPES = frozenset((
    "external_deposit", "external_withdrawal", "financing_interest",
))


@dataclass(frozen=True)
class RebuildResult:
    state: PortfolioState
    outcomes: tuple[ExecutionResult, ...]
    actual_fidelity_complete: bool
    missing: tuple[str, ...] = ()
    applied_cash_events: int = 0
    applied_corporate_actions: int = 0

    def to_dict(self) -> dict[str, object]:
        payload = serialize_state(self.state)
        payload.update(
            {
                "actual_fidelity_complete": self.actual_fidelity_complete,
                "missing": list(self.missing),
                "applied_cash_events": self.applied_cash_events,
                "applied_corporate_actions": self.applied_corporate_actions,
                "executed": sum(item.decision == "executed" for item in self.outcomes),
                "partial": sum(item.decision == "partial" for item in self.outcomes),
                "blocked": sum(item.decision == "blocked" for item in self.outcomes),
            }
        )
        return payload


def _new_state(state: PortfolioState, **changes: object) -> PortfolioState:
    return PortfolioState(
        cash=changes.get("cash", state.cash),
        debt=changes.get("debt", state.debt),
        positions=changes.get("positions", state.positions),
        as_of_date=changes.get("as_of_date", state.as_of_date),
    )


def _apply_cash_event(
    state: PortfolioState, row: sqlite3.Row, day: str
) -> PortfolioState:
    amount = Decimal(row["amount"])
    return _new_state(state, cash=state.cash + amount, as_of_date=day)


def _apply_corporate_action(
    state: PortfolioState, row: sqlite3.Row, day: str, missing: list[str]
) -> PortfolioState:
    verified = row["verification_status"] == "verified"
    symbol = row["symbol"]
    if row["action_type"] == "cash_dividend" and verified and row["cash_per_share"] is not None:
        per_share = Decimal(row["cash_per_share"])
        position = state.positions.get(symbol)
        amount = ZERO if position is None else position.quantity * per_share
        return _new_state(state, cash=state.cash + amount, as_of_date=day)
    if row["action_type"] == "share_change" and verified and row["share_ratio"] is not None:
        factor = Decimal("1") + Decimal(row["share_ratio"])
        if factor <= ZERO:
            missing.append(f"invalid_share_ratio:{symbol}")
            return state
        position = state.positions.get(symbol)
        if position is not None:
            positions = dict(state.positions)
            positions[symbol] = Position(
                position.symbol,
                position.name,
                position.quantity * factor,
                position.average_cost / factor,
                tuple(Lot(lot.acquired_date, lot.quantity * factor) for lot in position.lots),
            )
            return _new_state(state, positions=MappingProxyType(positions), as_of_date=day)
        return state
    if row["action_type"] == "share_change" and verified and row["quantity_delta"] is not None:
        delta = Decimal(row["quantity_delta"])
        position = state.positions.get(symbol)
        if position is None or position.quantity + delta < ZERO:
            missing.append(f"invalid_account_quantity_change:{symbol}")
            return state
        positions = dict(state.positions)
        quantity = position.quantity + delta
        if quantity == ZERO:
            positions.pop(symbol)
        else:
            positions[symbol] = Position(
                position.symbol,
                position.name,
                quantity,
                position.average_cost,
                position.lots + (Lot(day, delta),),
            )
        return _new_state(
            state, positions=MappingProxyType(positions), as_of_date=day
        )
    if row["cash_amount"] is not None:
        state = _new_state(
            state, cash=state.cash + Decimal(row["cash_amount"]), as_of_date=day
        )
    if not verified:
        missing.append(f"unverified_corporate_action:{row['action_id']}")
    return state


def rebuild_actual_state(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    date_from: str,
    as_of_date: str,
    initial_state: PortfolioState,
    initial_state_verified: bool,
) -> RebuildResult:
    """Replay the actual track: per day, cash events and corporate actions first,
    then broker executions, mirroring the comparison actual-track semantics."""
    cash_rows = conn.execute(
        "SELECT * FROM cash_events WHERE account_id = ? AND substr(event_at, 1, 10) "
        "BETWEEN ? AND ? ORDER BY event_at, event_id",
        (account_id, date_from, as_of_date),
    ).fetchall()
    action_rows = conn.execute(
        "SELECT * FROM corporate_actions WHERE account_id = ? AND action_date "
        "BETWEEN ? AND ? ORDER BY action_date, action_id",
        (account_id, date_from, as_of_date),
    ).fetchall()
    trade_rows = conn.execute(
        "SELECT * FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? "
        "ORDER BY traded_at, source_row, trade_id",
        (account_id, date_from, as_of_date),
    ).fetchall()
    events_by_day: dict[str, list[tuple[str, int, sqlite3.Row]]] = {}
    for row in cash_rows:
        if row["event_type"] not in _CASH_EVENT_TYPES:
            continue
        events_by_day.setdefault(str(row["event_at"])[:10], []).append(
            ("cash", 0, row)
        )
    for row in action_rows:
        events_by_day.setdefault(str(row["action_date"]), []).append(("action", 1, row))
    for row in trade_rows:
        events_by_day.setdefault(str(row["trade_date"]), []).append(("trade", 2, row))

    state = initial_state
    outcomes: list[ExecutionResult] = []
    missing: list[str] = []
    applied_cash = 0
    applied_actions = 0
    for day in sorted(events_by_day):
        for kind, order_key, row in sorted(
            events_by_day[day], key=lambda item: (item[1], item[0])
        ):
            if order_key == 0:
                state = _apply_cash_event(state, row, day)
                applied_cash += 1
            elif order_key == 1:
                state = _apply_corporate_action(state, row, day, missing)
                applied_actions += 1
            else:
                outcome = apply_trade(
                    state,
                    trade_from_row(row),
                    enforce_t1=False,
                    allow_negative_cash=True,
                )
                state = outcome.state
                outcomes.append(outcome)
                if state.cash < ZERO:
                    missing.append("actual_negative_cash")
                if outcome.decision != "executed":
                    missing.append(f"actual_trade_{outcome.reason_code}:{row['trade_id']}")
    complete = (
        initial_state_verified
        and all(item.decision == "executed" for item in outcomes)
        and not missing
    )
    return RebuildResult(
        state,
        tuple(outcomes),
        complete,
        tuple(dict.fromkeys(missing)),
        applied_cash,
        applied_actions,
    )
