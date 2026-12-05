"""Standalone evidence recording (design-review D1): gates become recordable
before any decision packet references them."""
from __future__ import annotations

from datetime import datetime
import json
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
        with write_unit(conn):
            return _record_evidence(conn, clock.now(), cmd)
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc


def _record_evidence(
    conn: sqlite3.Connection, now: datetime, cmd: RecordEvidenceCommand, *, generated_company_report: bool = False
) -> RecordEvidenceResult:
    available = datetime.fromisoformat(cmd.available_at.replace("Z", "+00:00"))
    if available.tzinfo is None:
        raise ValueError("available_at must include a timezone")
    if available > now:
        raise ValueError("evidence is not available yet (available_at in the future)")
    available_at = cmd.available_at
    if cmd.payload.get("schema") == "company-research-v1":
        available_at = _issuer_available_at(conn, now, cmd, generated_company_report)
    snapshot_id, created = decisions_domain.record_evidence_snapshot(
        conn,
        as_of_date=cmd.as_of_date,
        available_at=available_at,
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
        occurred_at=now.isoformat(),
        request_id=cmd.request_id,
        detail={
            "scope_type": cmd.scope_type,
            "scope_id": cmd.scope_id,
            "signal_type": cmd.signal_type,
            "as_of_date": cmd.as_of_date,
            "created": created,
        },
    )
    return RecordEvidenceResult(snapshot_id, created)


def _issuer_available_at(
    conn: sqlite3.Connection, now: datetime, cmd: RecordEvidenceCommand, generated_company_report: bool
) -> str:
    payload = cmd.payload
    if (cmd.signal_type, cmd.scope_type, cmd.scope_id) != ("fundamental_research", "symbol", payload.get("symbol")):
        raise ValueError("issuer evidence scope does not match the security")
    required = ("symbol", "industry", "segment", "period_end", "analysis_as_of", "inputs_hash")
    if not all(isinstance(payload.get(key), str) and payload[key] for key in required):
        raise ValueError("incomplete issuer evidence identity")
    analysis_at = datetime.fromisoformat(payload["analysis_as_of"])
    if analysis_at.tzinfo is None or analysis_at > now:
        raise ValueError("analysis cutoff requires an available, timezone-aware timestamp")
    # An identical retry reuses the original receipt even if the reporting model has since changed.
    for old in conn.execute(
        "SELECT available_at, payload_json FROM decision_snapshots WHERE scope_type='symbol' AND scope_id=? "
        "AND signal_type=? AND source=? AND verification_status=? AND as_of_date=? "
        "AND json_extract(payload_json,'$.inputs_hash')=?",
        (cmd.scope_id, cmd.signal_type, cmd.source, cmd.verification_status, cmd.as_of_date, payload["inputs_hash"]),
    ):
        if json.loads(old["payload_json"]) == payload:
            if datetime.fromisoformat(old["available_at"]) > now:
                raise ValueError("original issuer evidence registration occurs after the supplied clock")
            return old["available_at"]
    if not generated_company_report:
        from ..queries.industries import consumer_report

        if payload["industry"] != "consumer":
            raise ValueError("unsupported company evidence industry")
        report = consumer_report(
            conn, payload["analysis_as_of"], segment=payload["segment"], symbol=cmd.scope_id, period=payload["period_end"]
        )
        expected = report["evidence_card"]
        fields = ("payload", "scope_type", "scope_id", "source", "as_of_date", "signal_type", "verification_status")
        if expected is None or any(getattr(cmd, key) != expected[key] for key in fields):
            raise ValueError("issuer evidence differs from the report generated from the recorded source filings")
    # Retrospective analysis becomes available to decision consumers only when first registered.
    return now.isoformat()


def register_company_evidence(conn: sqlite3.Connection, clock: Clock, *, segment: str, symbol: str,
                              period: str, as_of: str) -> RecordEvidenceResult:
    """Freeze the report and its receipts in a single ledger transaction."""
    from ..queries.industries import consumer_report

    with write_unit(conn):
        if not (symbol and segment and period):
            raise ValueError("select a security, segment and reporting period")
        report = consumer_report(conn, as_of, segment=segment, symbol=symbol, period=period)
        card = report["evidence_card"]
        if card is None:
            raise ValueError("no verified disclosure for the selected company and reporting period")
        cmd = RecordEvidenceCommand(**card, actor=Actor("company-research"))
        return _record_evidence(conn, clock.now(), cmd, generated_company_report=True)
