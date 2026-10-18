from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .models import ExecutionResult, PortfolioState
from .portfolio import apply_trade
from .replay import serialize_state, trade_from_row


@dataclass(frozen=True)
class RebuildResult:
    state: PortfolioState
    outcomes: tuple[ExecutionResult, ...]
    actual_fidelity_complete: bool

    def to_dict(self) -> dict[str, object]:
        payload = serialize_state(self.state)
        payload.update(
            {
                "actual_fidelity_complete": self.actual_fidelity_complete,
                "executed": sum(item.decision == "executed" for item in self.outcomes),
                "partial": sum(item.decision == "partial" for item in self.outcomes),
                "blocked": sum(item.decision == "blocked" for item in self.outcomes),
            }
        )
        return payload


def rebuild_actual_state(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    date_from: str,
    as_of_date: str,
    initial_state: PortfolioState,
    initial_state_verified: bool,
) -> RebuildResult:
    rows = conn.execute(
        "SELECT * FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ? "
        "ORDER BY traded_at, source_row, trade_id",
        (account_id, date_from, as_of_date),
    ).fetchall()
    state = initial_state
    outcomes: list[ExecutionResult] = []
    for row in rows:
        outcome = apply_trade(
            state,
            trade_from_row(row),
            enforce_t1=False,
            allow_negative_cash=True,
        )
        state = outcome.state
        outcomes.append(outcome)
    complete = initial_state_verified and all(
        item.decision == "executed" for item in outcomes
    )
    return RebuildResult(state, tuple(outcomes), complete)
