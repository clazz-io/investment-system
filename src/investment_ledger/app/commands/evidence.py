"""Standalone evidence recording (design-review D1): gates become recordable
before any decision packet references them."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Mapping

from ... import decisions as decisions_domain
from .. import audit
from ..errors import from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


@dataclass(frozen=True)
class RecordEvidenceCommand:
    as_of_date: str
    available_at: str
    scope_type: str
    scope_id: str
    signal_type: str
    payload: Mapping[str, object]
    verification_status: str
    source: str
    actor: Actor
    request_id: str | None = None


@dataclass(frozen=True)
class RecordEvidenceResult:
    snapshot_id: str
    created: bool


def record_evidence(
    conn: sqlite3.Connection, clock: Clock, cmd: RecordEvidenceCommand
) -> RecordEvidenceResult:
    try:
        from datetime import datetime

        available = datetime.fromisoformat(cmd.available_at.replace("Z", "+00:00"))
        if available.tzinfo is None:
            raise ValueError("available_at must include a timezone")
        if available > clock.now():
            raise ValueError("evidence is not available yet (available_at in the future)")
        with write_unit(conn):
            snapshot_id, created = decisions_domain.record_evidence_snapshot(
                conn,
                as_of_date=cmd.as_of_date,
                available_at=cmd.available_at,
                scope_type=cmd.scope_type,
                scope_id=cmd.scope_id,
                signal_type=cmd.signal_type,
                payload=cmd.payload,
                verification_status=cmd.verification_status,
                source=cmd.source,
            )
            audit.record(
                conn,
                actor=cmd.actor,
                action="evidence.record",
                subject_type="decision_snapshot",
                subject_id=snapshot_id,
                occurred_at=clock.now().isoformat(),
                request_id=cmd.request_id,
                detail={
                    "scope_type": cmd.scope_type,
                    "scope_id": cmd.scope_id,
                    "signal_type": cmd.signal_type,
                    "as_of_date": cmd.as_of_date,
                    "created": created,
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return RecordEvidenceResult(snapshot_id, created)
