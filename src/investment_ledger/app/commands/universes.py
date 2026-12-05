"""Universe freeze use case from watchlist bytes."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ... import universe as universe_domain
from .. import audit
from ..errors import from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


@dataclass(frozen=True)
class FreezeUniverseCommand:
    account_id: str
    week_start: str
    cutoff_ts: str
    holdings_as_of: str
    watchlist_bytes: bytes
    max_watchlist_age_days: int
    actor: Actor
    request_id: str | None = None


def freeze_universe(conn: sqlite3.Connection, clock: Clock, cmd: FreezeUniverseCommand):
    try:
        result = universe_domain.freeze_universe_bytes(
            conn,
            account_id=cmd.account_id,
            week_start=cmd.week_start,
            cutoff_ts=cmd.cutoff_ts,
            holdings_as_of=cmd.holdings_as_of,
            watchlist_bytes=cmd.watchlist_bytes,
            max_watchlist_age_days=cmd.max_watchlist_age_days,
        )
        with write_unit(conn):
            audit.record(
                conn,
                actor=cmd.actor,
                action="universe.freeze",
                subject_type="universe_snapshot",
                subject_id=result.snapshot_id,
                occurred_at=clock.now().isoformat(),
                request_id=cmd.request_id,
                detail={
                    "week_start": result.week_start,
                    "members": len(result.members),
                    "verification_status": result.verification_status,
                    "duplicate": result.duplicate,
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return result
