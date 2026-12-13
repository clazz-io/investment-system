"""Per-request wiring: read-only DB connection, session actor, request IDs."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request

from ..app.uow import connect_readonly
from .security import CSRF_COOKIE, SESSION_COOKIE, SessionManager


@dataclass(frozen=True)
class WebConfig:
    db_path: Path
    allowed_hosts: frozenset[str]
    read_only: bool
    report_root: Path | None = None
    demo: bool = False
    profile: str = "local_private"


class DatabasePool:
    """Read paths use query-only connections; writes go through the app layer
    on the single writer connection (none in the M1 read-only console)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def connect(self) -> sqlite3.Connection:
        conn = connect_readonly(self._db_path)
        conn.execute("BEGIN")  # Keep all fields in this request on one committed snapshot.
        return conn


async def require_session(request: Request, sessions: SessionManager) -> str:
    cookie = request.cookies.get(SESSION_COOKIE)
    csrf = request.cookies.get(CSRF_COOKIE, "")
    if request.method != "GET":
        csrf = request.headers.get("X-CSRF-Token")
        if (not csrf and cookie and request.url.path == "/research/workbench/preview"
                and request.headers.get("content-type", "").startswith("multipart/form-data;")):
            tokens = (await request.form(max_files=1, max_fields=32)).getlist("csrf")
            csrf = tokens[0] if len(tokens) == 1 else None
        if (
            not csrf
            and request.headers.get("content-type", "").split(";")[0] == "application/x-www-form-urlencoded"
        ):
            tokens = (await request.form()).getlist("csrf")
            csrf = tokens[0] if len(tokens) == 1 else None
        if cookie and (not csrf or not isinstance(csrf, str)):
            raise HTTPException(status_code=403, detail="csrf_required")
    if not cookie:
        raise HTTPException(status_code=401, detail="unauthenticated")
    actor = sessions.verify(cookie, csrf)
    if actor is None:
        raise HTTPException(status_code=401, detail="unauthenticated")
    return actor
