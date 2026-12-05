"""Maintenance use cases: backups (SQLite backup API, never a live copy)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ...db import backup_database_file
from .. import audit
from ..errors import from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


@dataclass(frozen=True)
class CreateBackupCommand:
    target_dir: Path
    actor: Actor
    request_id: str | None = None


@dataclass(frozen=True)
class BackupResult:
    backup_path: Path
    size_bytes: int


def create_backup(conn: sqlite3.Connection, clock: Clock, cmd: CreateBackupCommand) -> BackupResult:
    rows = conn.execute("PRAGMA database_list").fetchall()
    main = next((row for row in rows if row[1] == "main"), None)
    if main is None or not main[2]:
        raise ValueError("backup requires a file-backed database")
    database_path = Path(main[2]).expanduser().resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = cmd.target_dir / f"{database_path.stem}-{stamp}.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError("backup target already exists; pick a new name")
    try:
        backup_database_file(database_path, target)
        with write_unit(conn):
            audit.record(
                conn,
                actor=cmd.actor,
                action="maintenance.backup",
                subject_type="database",
                subject_id=database_path.name,
                occurred_at=clock.now().isoformat(),
                request_id=cmd.request_id,
                detail={"backup_name": target.name, "size_bytes": target.stat().st_size},
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return BackupResult(target, target.stat().st_size)
