"""Audit read models: tail and chain verification."""
from __future__ import annotations

import sqlite3

from .. import audit as audit_module


def tail(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, object]]:
    return audit_module.tail(conn, limit)


def verify(conn: sqlite3.Connection) -> dict[str, object]:
    result = audit_module.verify(conn)
    return {
        "ok": result.ok,
        "entries": result.entries,
        "first_bad_seq": result.first_bad_seq,
        "reason": result.reason,
    }
