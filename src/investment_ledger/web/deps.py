"""Per-request wiring: read-only DB connection, session actor, request IDs."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request

from .security import CSRF_COOKIE, SESSION_COOKIE, SessionManager


@dataclass(frozen=True)
class WebConfig:
    db_path: Path
    allowed_hosts: frozenset[str]
    read_only: bool
    report_root: Path | None = None
    demo: bool = False


class DatabasePool:
    """Read paths use query-only connections; writes go through the app layer
    on the single writer connection (none in the M1 read-only console)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def connect(self) -> sqlite3.Connection:
        path = self._db_path.expanduser().resolve()
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN")  # Keep all fields in this request on one committed snapshot.
        return conn


def require_session(request: Request, sessions: SessionManager) -> str:
    cookie = request.cookies.get(SESSION_COOKIE)
    csrf = request.cookies.get(CSRF_COOKIE, "")
    if request.method != "GET":
        csrf = request.headers.get("X-CSRF-Token", csrf)
    if not cookie:
        raise HTTPException(status_code=401, detail="unauthenticated")
    actor = sessions.verify(cookie, csrf)
    if actor is None:
        raise HTTPException(status_code=401, detail="unauthenticated")
    return actor
