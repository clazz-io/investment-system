"""Dashboard read model: the first screen answers "can I attack today, what is
missing, what is due" — with server-computed permissions only."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Mapping

from ...cockpit_history import next_midnight
from ..calendar import decision_cutoff, next_trading_day, register_utc_clock
from ..dto import dumps
from .health import DataHealth, DataHealthService
from .portfolios import (
    AccountSummary,
    PositionRow,
    RiskView,
    account_summary,
    equity_series,
    holdings_at,
    positions,
    risk_view,
)


@dataclass(frozen=True)
class DueItem:
    kind: str
    as_of: str
    deadline: str
    status: str  # missing | ready | late


@dataclass(frozen=True)
class Dashboard:
    as_of: str
    health: DataHealth
    account: AccountSummary | None
    risk: RiskView | None
    permissions: Mapping[str, object]
    due: tuple[DueItem, ...]
    holdings_status: str
    positions: tuple[PositionRow, ...]
    equity: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, object]:
        return dumps(self)


def active_attack(risk: RiskView | None, health: DataHealth) -> Mapping[str, object]:
    """Server-computed permission state (web-design §7.3). Red never gets
    downgraded by missing data; missing data never shows green."""
    if risk is None:
        return {
            "active_attack": "unknown",
            "reasons": ["risk_state_unavailable"],
        }
    reasons: list[str] = [f"risk_{code}" for code in risk.reason_codes]
    if risk.status == "red":
        return {"active_attack": "blocked", "reasons": reasons}
    if not risk.state_fidelity_complete:
        return {"active_attack": "unknown", "reasons": ["state_replay_incomplete"]}
    if risk.status == "yellow":
        return {"active_attack": "conditional", "reasons": reasons}
    # Green risk plus unverifiable market/crowding gates stays conditional:
    # those gates have no structured evidence yet (design-review D2).
    return {
        "active_attack": "conditional",
        "reasons": ["market_gate_unverified", "crowding_gate_unverified"],
    }


def _due_items(
    conn: sqlite3.Connection, as_of: date, reference_day: date
) -> tuple[DueItem, ...]:
    from ..calendar import DEFAULT_EXCHANGE

    next_session = next_trading_day(conn, reference_day, DEFAULT_EXCHANGE)
    if next_session is None:
        return ()
    deadline = decision_cutoff(reference_day)
    batch = conn.execute(
        "SELECT status FROM decision_batches WHERE as_of_date = ? AND utc_instant(created_at) < utc_instant(?) ORDER BY utc_instant(created_at) DESC LIMIT 1",
        (reference_day.isoformat(), next_midnight(as_of)),
    ).fetchone()
    if batch is None:
        status = "missing"
    elif batch["status"] == "late":
        status = "late"
    elif batch["status"] == "ready":
        status = "ready"
    else:
        status = "ready" if batch["status"] in {"superseded"} else "missing"
    return (
        DueItem(
            kind="decision_batch",
            as_of=next_session.isoformat(),
            deadline=deadline.isoformat(),
            status=status,
        ),
    )


def build(
    conn: sqlite3.Connection,
    *,
    as_of: date,
    account_id: str | None = None,
    health_service: DataHealthService | None = None,
) -> Dashboard:
    register_utc_clock(conn)
    service = health_service or DataHealthService()
    health = service.evaluate(conn, as_of=as_of, account_id=account_id)
    if account_id is None:
        row = conn.execute(
            "SELECT account_id FROM accounts WHERE utc_instant(created_at) < utc_instant(?) ORDER BY created_at, account_id LIMIT 1", (next_midnight(as_of),)
        ).fetchone()
        account_id = None if row is None else row["account_id"]
    holdings = None if account_id is None else holdings_at(conn, account_id, as_of)
    summary = None if account_id is None else account_summary(conn, account_id, as_of, holdings=holdings)
    risk = None if account_id is None else risk_view(conn, account_id, as_of, holdings=holdings)
    _, position_rows = (
        (None, ()) if account_id is None else positions(conn, account_id, as_of, holdings=holdings)
    )
    from .health import _reference_trading_day

    reference_day = _reference_trading_day(conn, as_of)
    due = _due_items(conn, as_of, reference_day)
    equity = () if account_id is None else equity_series(conn, account_id, as_of=as_of)
    return Dashboard(
        as_of=as_of.isoformat(),
        health=health,
        account=summary,
        risk=risk,
        permissions=active_attack(risk, health),
        due=due,
        positions=position_rows,
        holdings_status="missing" if holdings is None else holdings.status,
        equity=equity,
    )
