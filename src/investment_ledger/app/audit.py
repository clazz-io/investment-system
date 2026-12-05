"""Append-only audit log with a verifiable hash chain (schema v3)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Mapping

from ..ids import sha256_bytes, stable_id
from .dto import dumps
from .ports import Actor

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class AuditVerification:
    ok: bool
    entries: int
    first_bad_seq: int | None
    reason: str | None


def _entry_hash(
    *,
    audit_id: str,
    occurred_at: str,
    actor: str,
    action: str,
    subject_type: str,
    subject_id: str | None,
    request_id: str | None,
    detail_json: str,
    prev_hash: str,
) -> str:
    payload = "\x1f".join((
        "audit-v1",
        audit_id,
        occurred_at,
        actor,
        action,
        subject_type,
        "" if subject_id is None else subject_id,
        "" if request_id is None else request_id,
        detail_json,
        prev_hash,
    ))
    return sha256_bytes(payload.encode("utf-8"))


def record(
    conn: sqlite3.Connection,
    *,
    actor: Actor,
    action: str,
    subject_type: str,
    subject_id: str | None,
    occurred_at: str,
    detail: Mapping[str, object],
    request_id: str | None = None,
) -> str:
    """Append one audit entry. Must be called inside the caller's write unit
    so that the audit record commits with the business change it describes."""
    detail_json = dumps(dict(detail))
    prev = conn.execute(
        "SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    prev_hash = GENESIS_HASH if prev is None else prev["entry_hash"]
    audit_id = stable_id(
        "audit", actor.name, action, subject_type, subject_id, occurred_at, detail_json, prev_hash
    )
    entry_hash = _entry_hash(
        audit_id=audit_id,
        occurred_at=occurred_at,
        actor=actor.name,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        request_id=request_id,
        detail_json=detail_json,
        prev_hash=prev_hash,
    )
    conn.execute(
        "INSERT INTO audit_log(audit_id, occurred_at, actor, action, subject_type, "
        "subject_id, request_id, detail_json, prev_hash, entry_hash) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (audit_id, occurred_at, actor.name, action, subject_type, subject_id,
         request_id, detail_json, prev_hash, entry_hash),
    )
    return audit_id


def verify(conn: sqlite3.Connection) -> AuditVerification:
    rows = conn.execute(
        "SELECT seq, audit_id, occurred_at, actor, action, subject_type, subject_id, "
        "request_id, detail_json, prev_hash, entry_hash FROM audit_log ORDER BY seq"
    ).fetchall()
    prev_hash = GENESIS_HASH
    for row in rows:
        expected = _entry_hash(
            audit_id=row["audit_id"],
            occurred_at=row["occurred_at"],
            actor=row["actor"],
            action=row["action"],
            subject_type=row["subject_type"],
            subject_id=row["subject_id"],
            request_id=row["request_id"],
            detail_json=row["detail_json"],
            prev_hash=prev_hash,
        )
        if row["prev_hash"] != prev_hash or row["entry_hash"] != expected:
            return AuditVerification(False, len(rows), row["seq"], "hash_chain_broken")
        prev_hash = row["entry_hash"]
    return AuditVerification(True, len(rows), None, None)


def tail(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, object]]:
    rows = conn.execute(
        "SELECT seq, audit_id, occurred_at, actor, action, subject_type, subject_id, "
        "request_id, detail_json, entry_hash FROM audit_log ORDER BY seq DESC LIMIT ?",
        (max(1, min(limit, 500)),),
    ).fetchall()
    output: list[dict[str, object]] = []
    for row in rows:
        try:
            detail = json.loads(row["detail_json"])
        except json.JSONDecodeError:
            detail = {"unparseable": True}
        output.append({
            "seq": row["seq"],
            "audit_id": row["audit_id"],
            "occurred_at": row["occurred_at"],
            "actor": row["actor"],
            "action": row["action"],
            "subject_type": row["subject_type"],
            "subject_id": row["subject_id"],
            "request_id": row["request_id"],
            "detail": detail,
            "entry_hash": row["entry_hash"],
        })
    return output
