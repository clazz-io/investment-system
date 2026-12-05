"""Structured ledger validation as a read model (shared by CLI and web)."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from ...db import SCHEMA_VERSION, validate_schema
from ...macro_models import load_indicator_registry, load_research_registry


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _timestamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def validation_result(conn: sqlite3.Connection) -> dict[str, object]:
    problems: list[dict[str, object]] = []

    def add(code: str, details: list[object]) -> None:
        if details:
            problems.append({"code": code, "count": len(details), "details": details})

    schema = validate_schema(conn)
    add("schema", list(schema))
    foreign_keys = [
        {
            "table": row[0],
            "rowid": row[1],
            "parent": row[2],
            "foreign_key_index": row[3],
        }
        for row in conn.execute("PRAGMA foreign_key_check")
    ]
    add("foreign_key", foreign_keys)
    weekly = [
        {"week_start": row["week_start"], "count": row["n"]}
        for row in conn.execute(
            "SELECT week_start, COUNT(*) AS n FROM universe_snapshots "
            "GROUP BY week_start HAVING COUNT(*) > 1"
        )
    ]
    add("conflicting_active_weekly_snapshots", weekly)
    active_slots = [
        {"as_of_date": row["as_of_date"], "track": row["track"], "count": row["n"]}
        for row in conn.execute(
            "SELECT as_of_date, track, COUNT(*) AS n FROM decision_active_slots "
            "GROUP BY as_of_date, track HAVING COUNT(*) > 1"
        )
    ]
    ready_slots: dict[tuple[str, str], set[str]] = {}
    for row in conn.execute(
        "SELECT batch.batch_id, batch.as_of_date, batch.generation_json, orders.track "
        "FROM decision_batches AS batch LEFT JOIN decision_orders AS orders "
        "ON orders.batch_id = batch.batch_id WHERE batch.status = 'ready'"
    ):
        tracks: set[str] = set()
        if row["track"] is not None:
            tracks.add(str(row["track"]))
        try:
            generation = json.loads(row["generation_json"])
        except (json.JSONDecodeError, TypeError):
            generation = {}
        declared = generation.get("tracks") if isinstance(generation, dict) else None
        if isinstance(declared, list):
            tracks.update(str(track) for track in declared)
        for track in tracks:
            ready_slots.setdefault((str(row["as_of_date"]), track), set()).add(
                str(row["batch_id"])
            )
    duplicate_ready = [
        {"as_of_date": key[0], "track": key[1], "count": len(batch_ids)}
        for key, batch_ids in sorted(ready_slots.items())
        if len(batch_ids) > 1
    ]
    add("duplicate_active_decision_batches", active_slots + duplicate_ready)

    evidence_after_cutoff: list[dict[str, object]] = []
    snapshot_cache: dict[str, sqlite3.Row | None] = {}
    for order in conn.execute(
        "SELECT orders.decision_id, orders.evidence_snapshot_ids_json, batch.as_of_date, "
        "batch.cutoff_ts FROM decision_orders AS orders "
        "JOIN decision_batches AS batch ON batch.batch_id = orders.batch_id"
    ):
        try:
            identifiers = json.loads(order["evidence_snapshot_ids_json"])
        except (json.JSONDecodeError, TypeError):
            identifiers = []
        if not isinstance(identifiers, list):
            identifiers = []
        cutoff = _timestamp(order["cutoff_ts"])
        for identifier in identifiers:
            snapshot_id = str(identifier)
            if snapshot_id not in snapshot_cache:
                snapshot_cache[snapshot_id] = conn.execute(
                    "SELECT as_of_date, available_at FROM decision_snapshots WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
            snapshot = snapshot_cache[snapshot_id]
            available = None if snapshot is None else _timestamp(snapshot["available_at"])
            invalid = (
                snapshot is None
                or cutoff is None
                or available is None
                or available > cutoff
                or str(snapshot["as_of_date"]) > str(order["as_of_date"])
            )
            if invalid:
                evidence_after_cutoff.append({
                    "decision_id": order["decision_id"],
                    "snapshot_id": snapshot_id,
                })
    add("decision_evidence_after_cutoff", evidence_after_cutoff)

    outside_universe = [
        {"decision_id": row["decision_id"], "symbol": row["symbol"]}
        for row in conn.execute(
            "SELECT orders.decision_id, orders.symbol FROM decision_orders AS orders "
            "JOIN decision_batches AS batch ON batch.batch_id = orders.batch_id "
            "LEFT JOIN universe_members AS member ON member.snapshot_id = batch.universe_snapshot_id "
            "AND member.symbol = orders.symbol WHERE orders.track = 'shadow' "
            "AND batch.status = 'ready' AND orders.permission = 'allowed' "
            "AND orders.verification_status = 'verified' "
            "AND (member.symbol IS NULL OR member.eligible != 1)"
        )
    ]
    add("shadow_symbol_outside_eligible_universe", outside_universe)

    shadow_balances = []
    for row in conn.execute(
        "SELECT run_id, trade_date, cash, debt FROM comparison_daily_portfolios "
        "WHERE track = 'shadow'"
    ):
        cash = _decimal(row["cash"])
        debt = _decimal(row["debt"])
        if cash is None or debt is None or cash < 0 or debt != 0:
            shadow_balances.append({
                "run_id": row["run_id"],
                "trade_date": row["trade_date"],
                "cash": row["cash"],
                "debt": row["debt"],
            })
    add("invalid_shadow_cash_or_debt", shadow_balances)

    score_bounds = []
    bounds = {
        "process_score": Decimal("50"),
        "risk_score": Decimal("30"),
        "execution_score": Decimal("20"),
        "total_score": Decimal("100"),
    }
    for row in conn.execute(
        "SELECT scorecard_id, process_score, risk_score, execution_score, total_score "
        "FROM weekly_scorecards"
    ):
        invalid_fields = []
        for field, maximum in bounds.items():
            value = _decimal(row[field])
            if row[field] is not None and (value is None or value < 0 or value > maximum):
                invalid_fields.append(field)
        if invalid_fields:
            score_bounds.append({
                "scorecard_id": row["scorecard_id"],
                "fields": invalid_fields,
            })
    add("score_outside_bounds", score_bounds)

    macro_presence = conn.execute(
        "SELECT COUNT(*) AS n FROM analysis_series"
    ).fetchone()["n"] + conn.execute(
        "SELECT COUNT(*) AS n FROM analysis_observations"
    ).fetchone()["n"] + conn.execute(
        "SELECT COUNT(*) AS n FROM analysis_features"
    ).fetchone()["n"]
    macro_missing_series: list[dict[str, object]] = []
    macro_stale_releases: list[dict[str, object]] = []
    macro_insufficient: list[dict[str, object]] = []
    macro_unknown_sources: list[dict[str, object]] = []
    macro_replay_blockers: list[dict[str, object]] = []
    if macro_presence:
        expected = set(load_indicator_registry().definitions)
        stored = {
            row["series_id"] for row in conn.execute("SELECT series_id FROM analysis_series")
        }
        # Official industry releases share these tables but have their own coverage contract.
        # All integrity, source and replay checks below still apply to the stored rows.
        if stored - load_research_registry().definitions.keys() or conn.execute(
            "SELECT 1 FROM analysis_features LIMIT 1"
        ).fetchone():
            macro_missing_series = [{"series_id": series_id} for series_id in sorted(expected - stored)]
        unknown = {"", "unknown", "unknown-source", "未核查", "未知"}
        macro_unknown_sources = [
            {"subject": row["subject"], "source": row["source"]}
            for row in conn.execute(
                "SELECT series_id AS subject, source FROM analysis_series "
                "WHERE lower(trim(source)) IN ('', 'unknown', 'unknown-source', '未核查', '未知') "
                "UNION ALL SELECT observation_id, source_name FROM analysis_observations "
                "WHERE lower(trim(source_name)) IN ('', 'unknown', 'unknown-source', '未核查', '未知')"
            )
        ]
        today = datetime.now(timezone.utc).date()
        for row in conn.execute(
            "SELECT release_id, series_id, scheduled_at FROM analysis_releases "
            "WHERE status = 'scheduled' AND scheduled_at IS NOT NULL"
        ):
            try:
                scheduled = date.fromisoformat(str(row["scheduled_at"])[:10])
            except ValueError:
                continue
            if scheduled < today - timedelta(days=7):
                macro_stale_releases.append({
                    "release_id": row["release_id"],
                    "series_id": row["series_id"],
                    "scheduled_at": row["scheduled_at"],
                })
        macro_insufficient = [
            {"feature_id": row["feature_id"], "as_of": row["as_of"], "status": row["status"]}
            for row in conn.execute(
                "SELECT feature_id, as_of, status FROM analysis_features "
                "WHERE status IN ('incomplete', 'unknown') OR sample_size = 0"
            )
        ]
        macro_replay_blockers = [
            {"subject": row[0], "as_of": row[1], "status": row[2]}
            for row in conn.execute(
                "SELECT feature_id, as_of, status FROM analysis_features WHERE status = 'blocked' "
                "UNION ALL SELECT composite_id, as_of, status FROM analysis_composite_values WHERE status = 'blocked' "
                "UNION ALL SELECT rule_id, test_end, status FROM analysis_rule_evaluations WHERE status = 'blocked'"
            )
        ]
    add("macro_missing_series", macro_missing_series)
    add("macro_stale_releases", macro_stale_releases)
    add("macro_insufficient_samples", macro_insufficient)
    add("macro_unknown_sources", macro_unknown_sources)
    add("macro_replay_blockers", macro_replay_blockers)
    return {
        "status": "ok" if not problems else "error",
        "schema_version": SCHEMA_VERSION,
        "checks": {
            "schema": len(schema),
            "foreign_keys": len(foreign_keys),
            "weekly_snapshot_conflicts": len(weekly),
            "decision_batch_conflicts": len(active_slots) + len(duplicate_ready),
            "evidence_cutoff_violations": len(evidence_after_cutoff),
            "shadow_universe_violations": len(outside_universe),
            "shadow_balance_violations": len(shadow_balances),
            "score_bound_violations": len(score_bounds),
            "macro_missing_series": len(macro_missing_series),
            "macro_stale_releases": len(macro_stale_releases),
            "macro_insufficient_samples": len(macro_insufficient),
            "macro_unknown_sources": len(macro_unknown_sources),
            "macro_replay_blockers": len(macro_replay_blockers),
        },
        "problems": problems,
    }
