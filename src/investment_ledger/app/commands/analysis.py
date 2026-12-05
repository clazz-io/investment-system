"""Decision-support use cases: sector registry import, daily sector analysis
with server-known timestamps, and the falsifiable call registry."""
from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from typing import Mapping

from ... import analysis as analysis_domain
from .. import audit
from ..errors import from_exception
from ..ports import Actor, Clock
from ..uow import write_unit


@dataclass(frozen=True)
class ImportSectorsCommand:
    sectors_data: bytes
    members_data: bytes
    taxonomy_version: str
    source: str
    valid_from: str
    actor: Actor
    request_id: str | None = None


def _parse_csv(data: bytes, name: str) -> list[dict[str, str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{name} CSV must be UTF-8 (BOM allowed)") from None
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if reader.fieldnames is None:
        raise ValueError(f"{name} CSV has no header")
    return [dict(row) for row in reader]


def import_sectors(conn: sqlite3.Connection, clock: Clock, cmd: ImportSectorsCommand):
    try:
        sectors = _parse_csv(cmd.sectors_data, "sectors")
        members = _parse_csv(cmd.members_data, "members")
        with write_unit(conn):
            sector_count, member_count = analysis_domain.register_sectors(
                conn,
                sectors=sectors,
                members=members,
                taxonomy_version=cmd.taxonomy_version,
                source=cmd.source,
                valid_from=cmd.valid_from,
                manage_transaction=False,
            )
            audit.record(
                conn,
                actor=cmd.actor,
                action="analysis.sectors.import",
                subject_type="analysis_sector",
                subject_id=cmd.taxonomy_version,
                occurred_at=clock.now().isoformat(),
                request_id=cmd.request_id,
                detail={
                    "sectors": sector_count,
                    "members": member_count,
                    "taxonomy_version": cmd.taxonomy_version,
                    "valid_from": cmd.valid_from,
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return sector_count, member_count


@dataclass(frozen=True)
class AnalyzeSectorsCommand:
    as_of: str
    fundamentals: Mapping[str, int | None]
    manual: Mapping[str, Mapping[str, bool]]
    weekly_review: bool
    actor: Actor
    request_id: str | None = None


def analyze_sectors(conn: sqlite3.Connection, clock: Clock, cmd: AnalyzeSectorsCommand):
    """Run the sector state machine for every active sector. ``known_at`` is
    stamped by the server clock so replays can prove what was knowable when."""
    known_at = clock.now().isoformat()
    try:
        outcomes = analysis_domain.analyze_all_sectors(
            conn,
            as_of=cmd.as_of,
            known_at=known_at,
            fundamentals=cmd.fundamentals,
            manual=cmd.manual,
            weekly_review=cmd.weekly_review,
        )
        with write_unit(conn):
            audit.record(
                conn,
                actor=cmd.actor,
                action="analysis.sectors.run",
                subject_type="analysis_run",
                subject_id=cmd.as_of,
                occurred_at=known_at,
                request_id=cmd.request_id,
                detail={
                    "as_of": cmd.as_of,
                    "sectors": {
                        sector_id: outcome.state
                        for sector_id, outcome in outcomes.items()
                    },
                    "weekly_review": cmd.weekly_review,
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return outcomes


@dataclass(frozen=True)
class RecordCallCommand:
    subject_type: str
    subject_id: str | None
    claim: str
    direction: str
    horizon: str
    confidence: str
    invalidation: str
    actor: Actor
    evidence: Mapping[str, object] | None = None
    review_at: str | None = None
    decision_impact: str | None = None
    request_id: str | None = None


def record_call(conn: sqlite3.Connection, clock: Clock, cmd: RecordCallCommand) -> str:
    try:
        created_at = clock.now().isoformat()
        call_id = analysis_domain.register_call(
            conn,
            subject_type=cmd.subject_type,
            subject_id=cmd.subject_id,
            claim=cmd.claim,
            direction=cmd.direction,
            horizon=cmd.horizon,
            confidence=cmd.confidence,
            invalidation=cmd.invalidation,
            created_by=cmd.actor.name,
            evidence=cmd.evidence,
            review_at=cmd.review_at,
            decision_impact=cmd.decision_impact,
            created_at=created_at,
        )
        with write_unit(conn):
            audit.record(
                conn,
                actor=cmd.actor,
                action="analysis.call.record",
                subject_type="analysis_call",
                subject_id=call_id,
                occurred_at=created_at,
                request_id=cmd.request_id,
                detail={
                    "subject_type": cmd.subject_type,
                    "subject_id": cmd.subject_id,
                    "direction": cmd.direction,
                    "horizon": cmd.horizon,
                },
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
    return call_id


@dataclass(frozen=True)
class ReviewCallCommand:
    call_id: str
    status: str
    outcome: Mapping[str, object] | None
    notes: str | None
    actor: Actor
    request_id: str | None = None


def review_call(conn: sqlite3.Connection, clock: Clock, cmd: ReviewCallCommand) -> None:
    try:
        reviewed_at = clock.now().isoformat()
        analysis_domain.review_call(
            conn,
            call_id=cmd.call_id,
            status=cmd.status,
            reviewed_at=reviewed_at,
            outcome=cmd.outcome,
            notes=cmd.notes,
        )
        with write_unit(conn):
            audit.record(
                conn,
                actor=cmd.actor,
                action="analysis.call.review",
                subject_type="analysis_call",
                subject_id=cmd.call_id,
                occurred_at=reviewed_at,
                request_id=cmd.request_id,
                detail={"status": cmd.status},
            )
    except Exception as exc:  # noqa: BLE001 - normalized for adapters
        raise from_exception(exc) from exc
