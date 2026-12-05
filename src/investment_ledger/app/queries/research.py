"""Strict as-of projections for release-backed observations only."""

from dataclasses import asdict
from datetime import date, timedelta
import json

from ...macro_data import _as_of
from ...macro_models import load_research_registry
from ...research_sources import SOURCES


def catalog():
    registry = load_research_registry()
    return [dict(registry.definitions[sid].to_dict(), **asdict(source)) for sid, source in SOURCES.items()]


def source_health(conn, sid, as_of):
    cutoff = _as_of(as_of)
    # Require both the immutable receipt and the observation. A generic CSV
    # marked verified cannot manufacture provenance in the research projection.
    rows = conn.execute(
        "SELECT o.period_end, o.revision, o.value, o.known_at, o.content_sha256, "
        "d.content_markdown, d.created_at, d.created_by FROM analysis_observations o JOIN documents d "
        "ON d.document_id=o.source_record_id AND d.kind='research_release' AND d.subject_id=o.series_id "
        "AND d.document_key=o.series_id || '/' || o.period_end AND d.version=o.revision AND o.known_at=d.created_at "
        "WHERE o.series_id=? AND o.known_at<=? AND d.created_at<=? "
        "ORDER BY o.period_end, o.revision",
        (sid, cutoff.isoformat(), cutoff.isoformat()),
    )
    by_period = {}
    for row in rows:
        receipt = json.loads(row["content_markdown"])
        by_period[row["period_end"]] = dict(
            receipt,
            known_at=row["known_at"],
            received_at=row["created_at"],
            fetched_at=row["created_at"] if row["created_by"] == "official-fetch" else None,
            observation_hash=row["content_sha256"],
        )
    history = list(by_period.values())
    latest = history[-1] if history else None
    attempts = conn.execute(
        "SELECT occurred_at, action, detail_json FROM audit_log WHERE subject_type='series' AND subject_id=? "
        "AND action IN ('research.import','research.failure') AND occurred_at<=? ORDER BY seq",
        (sid, cutoff.isoformat()),
    )
    last_success = last_attempt = None
    conflicts = {}
    for attempt in attempts:
        detail = json.loads(attempt["detail_json"])
        last_attempt = dict(detail, at=attempt["occurred_at"])
        url = detail["source_url"]
        if detail["status"] == "success":
            last_success = attempt["occurred_at"]
            if not detail["duplicate"]:
                conflicts.pop(url, None)
        elif detail["status"] == "conflict":
            conflicts[url] = last_attempt
    due = (
        (date.fromisoformat(latest["period_end"]) + timedelta(days=SOURCES[sid].max_age_days))
        if latest
        else None
    )
    status = "missing"
    if latest:
        status = latest["verification_status"]
        if status == "verified" and due < cutoff.date():
            status = "stale"
    if conflicts:
        status = "conflict"
    attempt_status = (last_attempt or {}).get("status")
    if attempt_status in ("failed", "conflict"):
        collection = attempt_status
    elif latest is None:
        collection = "no_attempt"
    elif due and cutoff.date() > due:
        collection = "update_due"
    else:
        collection = "within_review_window"
    return dict(
        series_id=sid,
        status=status,
        collection=collection,
        as_of=cutoff.isoformat(),
        latest=latest,
        history=history,
        last_success=last_success,
        last_attempt=last_attempt,
        conflicts=list(conflicts.values()),
        latest_period=latest["period_end"] if latest else None,
        review_due=str(due) if due else None,
        publication_schedule="unknown" if not latest else SOURCES[sid].cadence,
    )
