"""Byte-oriented commands for point-in-time macro data ingestion."""
from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass

from ... import macro_data
from ..errors import AppError, macro_validation_failed
from ..ports import Actor, Clock


def _parse_csv(data: bytes, *, required: set[str]) -> list[dict[str, str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise macro_validation_failed("macro CSV must be UTF-8 (BOM allowed)") from None
    reader = csv.DictReader(io.StringIO(text, newline=""))
    fields = set(reader.fieldnames or [])
    if not fields:
        raise macro_validation_failed("macro CSV has no header")
    missing = sorted(required - fields)
    if missing:
        raise macro_validation_failed(f"macro CSV missing columns: {', '.join(missing)}")
    return [dict(row) for row in reader]


@dataclass(frozen=True)
class ImportObservationsCommand:
    series_id: str
    source_name: str
    data: bytes
    actor: Actor
    request_id: str | None = None


def import_observations(
    conn: sqlite3.Connection, clock: Clock, cmd: ImportObservationsCommand
) -> macro_data.IngestResult:
    try:
        rows = _parse_csv(
            cmd.data,
            required={"period_end", "revision", "value", "published_at", "known_at", "source_record_id"},
        )
        for row in rows:
            row["source_name"] = cmd.source_name
            try:
                row["revision"] = int(row["revision"])
            except (TypeError, ValueError):
                raise macro_validation_failed("revision must be a nonnegative integer") from None
        return macro_data.ingest_observations(
            conn, clock, cmd.actor, cmd.series_id, rows, request_id=cmd.request_id
        )
    except AppError:
        raise


@dataclass(frozen=True)
class ImportReleasesCommand:
    series_id: str
    source_name: str
    data: bytes
    actor: Actor
    request_id: str | None = None


def import_releases(
    conn: sqlite3.Connection, clock: Clock, cmd: ImportReleasesCommand
) -> macro_data.ReleaseIngestResult:
    rows = _parse_csv(
        cmd.data,
        required={"release_id", "period_end", "known_at", "importance", "surprise", "status"},
    )
    for row in rows:
        row["source_name"] = cmd.source_name
    return macro_data.ingest_releases(
        conn, clock, cmd.actor, cmd.series_id, rows, request_id=cmd.request_id
    )
