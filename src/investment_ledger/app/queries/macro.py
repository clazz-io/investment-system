"""Read-only macro projections for CLI and Web adapters."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..errors import macro_validation_failed
from ...macro_data import _as_of, latest_known, series_as_of
from ...macro_models import load_indicator_registry


def list_series(conn) -> dict[str, object]:
    registry = load_indicator_registry()
    rows = {
        row["series_id"]: row
        for row in conn.execute(
            "SELECT series_id, MAX(period_end) AS latest_period, MAX(known_at) AS latest_known_at "
            "FROM analysis_observations GROUP BY series_id"
        )
    }
    series = []
    for series_id in sorted(registry.definitions):
        definition = registry.definitions[series_id]
        row = rows.get(series_id)
        series.append({
            "series_id": series_id,
            "name": definition.name,
            "scope_type": definition.scope_type,
            "scope_id": definition.scope_id,
            "category": definition.category,
            "frequency": definition.frequency,
            "unit": definition.unit,
            "source": definition.source,
            "verification_status": definition.verification_status,
            "latest_period": None if row is None else row["latest_period"],
            "latest_known_at": None if row is None else row["latest_known_at"],
        })
    return {"schema_version": registry.schema_version, "series": series}


def series_detail(conn, series_id: str, as_of: str) -> dict[str, object]:
    registry = load_indicator_registry()
    definition = registry.definitions.get(series_id)
    if definition is None:
        raise macro_validation_failed(f"unknown series_id: {series_id}")
    observations = series_as_of(conn, series_id, as_of)
    return {
        "series_id": series_id,
        "definition": definition.to_dict(),
        "as_of": as_of,
        "observations": [item.to_dict() for item in observations],
    }


def latest_series(conn, series_id: str, as_of: str) -> dict[str, object]:
    detail = series_detail(conn, series_id, as_of)
    latest = latest_known(conn, series_id, as_of)
    return {
        "series_id": series_id,
        "as_of": as_of,
        "observations": [item.to_dict() for item in latest],
        "definition": detail["definition"],
    }


def _stored_outputs(conn, kinds: tuple[str, ...], as_of: str | None) -> list[dict[str, Any]]:
    clauses = " OR ".join("kind = ?" for _ in kinds)
    params: list[object] = list(kinds)
    sql = (
        "SELECT kind, as_of, known_at, model_version, outputs_json, contributions_json, "
        "missing_json, confidence FROM analysis_inference_runs WHERE (" + clauses + ")"
    )
    cutoff = _as_of(as_of) if as_of is not None else datetime.now(timezone.utc)
    day = cutoff.date().isoformat()
    sql += " AND as_of <= ? AND known_at <= ?"
    params.extend((day, cutoff.isoformat()))
    sql += " ORDER BY as_of DESC, known_at DESC, model_version DESC, run_id DESC"
    rows = conn.execute(sql, params).fetchall()
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if row["kind"] in seen:
            continue
        seen.add(row["kind"])
        output = json.loads(row["outputs_json"])
        components = output.get("components", {})
        expired = [
            key for key, axis in components.items()
            if isinstance(axis, dict) and axis.get("fresh_through", day) < day
        ]
        # v1 did not record the period used to determine its confidence.
        legacy = row["model_version"] == "macro-state-v1"
        if legacy:
            expired = list(output.get("axes", {}))
        missing = json.loads(row["missing_json"])
        confidence = row["confidence"]
        contributions = json.loads(row["contributions_json"])
        if legacy or (expired and row["as_of"] < day):
            missing = sorted(set(missing) | set(expired))
            confidence = "low"
            output.update(
                state="unknown", status="unverified" if legacy else "stale", confidence=confidence,
                missing=missing,
                freshness_reason="legacy_freshness_unverified" if legacy else "observation_overdue",
            )
            if output.get("mechanism"):
                output["mechanism"] = contributions["mechanism"] = "unknown"
            for axis in expired:
                components[axis]["status"] = "unverified" if legacy else "stale"
                output["axes"][axis] = contributions[axis] = "unknown"
            output["contributions"] = contributions
        result.append({
            "kind": row["kind"],
            "as_of": row["as_of"],
            "known_at": row["known_at"],
            "model_version": row["model_version"],
            "output": output,
            "contributions": contributions,
            "missing": missing,
            "confidence": confidence,
        })
    return result


def state(conn, as_of: str | None = None) -> dict[str, object]:
    return {"as_of": as_of, "states": _stored_outputs(conn, ("china_macro", "global_rates", "market_mechanism_A_SHARE", "market_mechanism_US"), as_of)}


def transmission(conn, market: str, as_of: str | None = None) -> dict[str, object]:
    rows = conn.execute(
        "SELECT edge_id, source_feature, target_feature, sign, lag_window_json, applicable_market, "
        "applicable_regime, mechanism, required_evidence_json, validation_status, version "
        "FROM analysis_transmission_edges WHERE applicable_market = ? ORDER BY edge_id",
        (market.upper(),),
    ).fetchall()
    return {
        "market": market.upper(),
        "as_of": as_of,
        "edges": [
            {
                "edge_id": row["edge_id"],
                "source": row["source_feature"],
                "target": row["target_feature"],
                "sign": row["sign"],
                "lag_window": json.loads(row["lag_window_json"]),
                "regime": json.loads(row["applicable_regime"]),
                "mechanism": row["mechanism"],
                "required_evidence": json.loads(row["required_evidence_json"]),
                "validation_status": row["validation_status"],
                "version": row["version"],
            }
            for row in rows
        ],
    }


def scenarios(conn, status: str | None = None) -> dict[str, object]:
    if status is None:
        rows = conn.execute(
            "SELECT scenario_id, name, status, known_at, inputs_hash, version "
            "FROM analysis_scenarios ORDER BY scenario_id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT scenario_id, name, status, known_at, inputs_hash, version "
            "FROM analysis_scenarios WHERE status = ? ORDER BY scenario_id", (status,)
        ).fetchall()
    return {
        "scenarios": [dict(row) for row in rows],
        "status": status,
    }
