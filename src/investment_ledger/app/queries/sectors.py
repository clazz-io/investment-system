"""Sector board read model (decision-support P0, read-only)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Mapping

from ..calendar import register_utc_clock
from ...cockpit_history import has_table, next_midnight


@dataclass(frozen=True)
class SectorStateRow:
    sector_id: str
    name: str
    state: str
    state_label: str
    permission: str
    previous_state: str
    consecutive_closes: int
    as_of: str
    scores: Mapping[str, int | None]
    total: int
    missing: tuple[str, ...]
    benchmark_id: str
    inputs_hash: str
    model_version: str


def _label(state: str) -> str:
    from ...analysis import STATE_LABELS

    return STATE_LABELS.get(state, state)


def _permission(state: str, evidence: Mapping[str, object]) -> str:
    from ...analysis import DEFAULT_PERMISSIONS

    return str(evidence.get("permission") or DEFAULT_PERMISSIONS.get(state, ""))


def latest_states(conn: sqlite3.Connection, as_of: date | None = None) -> tuple[SectorStateRow, ...]:
    """Latest state row per sector on or before ``as_of``."""
    register_utc_clock(conn)
    table = "analysis_sector_states"
    params = ()
    predicate = ""
    if as_of is not None:
        if has_table(conn, "analysis_sector_state_history"):
            table = "(SELECT * FROM analysis_sector_state_history UNION ALL SELECT * FROM analysis_sector_states)"
        predicate = "WHERE st.as_of <= ? AND utc_instant(st.known_at) < utc_instant(?) "
        params = (as_of.isoformat(), next_midnight(as_of))
    rows: dict[str, sqlite3.Row] = {}
    for row in conn.execute(
        f"SELECT s.name, st.* FROM {table} st JOIN analysis_sectors s ON s.sector_id = st.sector_id "
        + predicate + "ORDER BY st.as_of, utc_instant(st.known_at)", params,
    ):
        rows[row["sector_id"]] = row
    output: list[SectorStateRow] = []
    for row in rows.values():
        try:
            scores = json.loads(row["scores_json"])
        except json.JSONDecodeError:
            scores = {}
        try:
            missing = tuple(json.loads(row["missing_json"]))
        except json.JSONDecodeError:
            missing = ()
        try:
            evidence = json.loads(row["evidence_json"])
        except json.JSONDecodeError:
            evidence = {}
        total = sum(value for value in scores.values() if isinstance(value, int))
        output.append(SectorStateRow(
            sector_id=row["sector_id"],
            name=row["name"],
            state=row["state"],
            state_label=_label(row["state"]),
            permission=_permission(row["state"], evidence),
            previous_state=row["previous_state"],
            consecutive_closes=row["consecutive_closes"],
            as_of=row["as_of"],
            scores=scores,
            total=total,
            missing=missing,
            benchmark_id=row["benchmark_id"],
            inputs_hash=row["inputs_hash"],
            model_version=row["model_version"],
        ))
    return tuple(sorted(output, key=lambda item: (item.state != "main_uptrend", item.sector_id)))


def state_history(conn: sqlite3.Connection, sector_id: str, limit: int = 30) -> tuple[dict[str, object], ...]:
    rows = conn.execute(
        "SELECT as_of, state, consecutive_closes, scores_json FROM analysis_sector_states "
        "WHERE sector_id = ? ORDER BY as_of DESC LIMIT ?",
        (sector_id, max(1, min(limit, 365))),
    ).fetchall()
    return tuple(
        {
            "as_of": row["as_of"],
            "state": row["state"],
            "consecutive_closes": row["consecutive_closes"],
            "scores": json.loads(row["scores_json"]),
        }
        for row in reversed(rows)
    )


def open_calls(conn: sqlite3.Connection, limit: int = 50, *, as_of: date | None = None) -> tuple[dict[str, object], ...]:
    register_utc_clock(conn)
    columns = ("c.call_id, c.subject_type, c.subject_id, c.claim, c.direction, c.horizon, "
               "c.confidence, c.invalidation, c.decision_impact")
    limit = max(1, min(limit, 200))
    if as_of is None:
        rows = conn.execute(f"SELECT {columns}, c.review_at, c.status FROM analysis_calls c "
                            "ORDER BY utc_instant(c.created_at) DESC, c.call_id LIMIT ?", (limit,))
    elif has_table(conn, "analysis_call_history"):
        cutoff = next_midnight(as_of)
        rows = conn.execute(
            f"SELECT {columns}, h.review_at, h.status FROM analysis_calls c JOIN analysis_call_history h "
            "ON h.id = (SELECT id FROM analysis_call_history WHERE call_id=c.call_id "
            "AND utc_instant(effective_at) < utc_instant(?) ORDER BY utc_instant(effective_at) DESC, id DESC LIMIT 1) "
            "WHERE utc_instant(c.created_at) < utc_instant(?) ORDER BY utc_instant(c.created_at) DESC, c.call_id LIMIT ?",
            (cutoff, cutoff, limit),
        )
    else:
        # For read-only v5 files, a replaced review schedule cannot be reconstructed.
        cutoff = next_midnight(as_of)
        rows = conn.execute(
            f"SELECT {columns}, CASE WHEN c.outcome_json IS NULL OR utc_instant(c.review_at)<utc_instant(?) "
            "THEN c.review_at END AS review_at, CASE WHEN c.outcome_json IS NOT NULL AND "
            "utc_instant(c.review_at)>=utc_instant(?) THEN 'open' ELSE c.status END AS status "
            "FROM analysis_calls c WHERE utc_instant(c.created_at)<utc_instant(?) "
            "ORDER BY utc_instant(c.created_at) DESC, c.call_id LIMIT ?", (cutoff, cutoff, cutoff, limit),
        )
    return tuple(dict(row) for row in rows)
