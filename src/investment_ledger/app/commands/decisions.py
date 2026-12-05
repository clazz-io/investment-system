"""Decision freeze use case: server-authoritative time + atomic audit."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from ... import decisions as decisions_domain
from ...comparison_models import DecisionOrder
from .. import audit
from ..errors import from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


@dataclass(frozen=True)
class FreezeDecisionCommand:
    packet_bytes: bytes
    actor: Actor
    client_prepared_at: datetime | None = None
    request_id: str | None = None


@dataclass(frozen=True)
class FreezeDecisionResult:
    batch_id: str
    status: str
    verification_status: str
    received_at: datetime
    output_sha256: str | None
    late: bool
    duplicate: bool
    orders: tuple[DecisionOrder, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "batch_id": self.batch_id,
            "status": self.status,
            "verification_status": self.verification_status,
            "received_at": self.received_at,
            "late": self.late,
            "duplicate": self.duplicate,
        }


def _batch_output_sha(conn: sqlite3.Connection, batch_id: str) -> str | None:
    row = conn.execute(
        "SELECT output_sha256 FROM decision_batches WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    return None if row is None else row["output_sha256"]


def freeze_decision(
    conn: sqlite3.Connection, clock: Clock, cmd: FreezeDecisionCommand
) -> FreezeDecisionResult:
    """Freeze a decision packet. ``received_at`` always comes from the server
    clock; the client may only submit ``client_prepared_at`` for audit."""
    received_at = clock.now()
    try:
        with write_unit(conn):
            result = decisions_domain.freeze_decision_packet_bytes(
                conn,
                cmd.packet_bytes,
                received_at.isoformat(),
                manage_transaction=False,
                decided_by=cmd.actor.name,
            )
            audit.record(
                conn,
                actor=cmd.actor,
                action="decision.freeze",
                subject_type="decision_batch",
                subject_id=result.batch_id,
                occurred_at=received_at.isoformat(),
                request_id=cmd.request_id,
                detail={
                    "status": result.status,
                    "verification_status": result.verification_status,
                    "duplicate": result.duplicate,
                    "order_count": len(result.orders),
                    "client_prepared_at": (
                        None if cmd.client_prepared_at is None
                        else cmd.client_prepared_at.isoformat()
                    ),
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return FreezeDecisionResult(
        batch_id=result.batch_id,
        status=result.status,
        verification_status=result.verification_status,
        received_at=received_at,
        output_sha256=_batch_output_sha(conn, result.batch_id),
        late=result.status == "late",
        duplicate=result.duplicate,
        orders=result.orders,
    )
