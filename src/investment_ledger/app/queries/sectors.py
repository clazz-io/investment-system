"""Sector board read model (decision-support P0, read-only)."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Mapping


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
    cutoff = None if as_of is None else as_of.isoformat()
    rows: dict[str, sqlite3.Row] = {}
    for row in conn.execute(
        "SELECT s.sector_id, s.name, st.* FROM analysis_sector_states st "
        "JOIN analysis_sectors s ON s.sector_id = st.sector_id "
        + ("WHERE st.as_of <= ? " if cutoff is not None else "")
        + "ORDER BY st.as_of",
        ((cutoff,) if cutoff is not None else ()),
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


def open_calls(conn: sqlite3.Connection, limit: int = 50) -> tuple[dict[str, object], ...]:
    rows = conn.execute(
        "SELECT call_id, subject_type, subject_id, claim, direction, horizon, confidence, "
        "invalidation, review_at, status, decision_impact FROM analysis_calls "
        "ORDER BY created_at DESC LIMIT ?",
        (max(1, min(limit, 200)),),
    ).fetchall()
    return tuple(dict(row) for row in rows)
