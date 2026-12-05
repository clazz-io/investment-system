"""Unit of work: one process-wide write path with flock + BEGIN IMMEDIATE."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..db import database_lock_path
from ..locks import exclusive_lock

DEFAULT_LOCK_TIMEOUT_SECONDS = 10.0


@contextmanager
def write_unit(
    conn: sqlite3.Connection,
    *,
    lock_timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
) -> Iterator[sqlite3.Connection]:
    """Serialize a write use case: advisory file lock, then one transaction.

    Domain functions called inside must not manage their own transaction
    (``manage_transaction=False``); the audit entry and the business change
    commit together or not at all."""
    lock_path = database_lock_path(conn)
    with exclusive_lock(lock_path, lock_timeout):
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()


def connect_readonly(path: Path | str) -> sqlite3.Connection:
    """Open a query-only connection for read models."""
    db_path = Path(path).expanduser().resolve()
    if not db_path.exists():
        raise FileNotFoundError(f"database does not exist: {db_path.name}")
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn
