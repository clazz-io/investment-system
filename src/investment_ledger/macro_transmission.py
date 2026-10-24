"""Policy lifecycle, macro transmission edges and explanatory scenarios."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from .app.errors import AppError, macro_validation_failed
from .ids import sha256_bytes, stable_id
from .macro_data import series_as_of


DEFAULT_TRANSMISSION_PATH = Path(__file__).resolve().parents[2] / "config" / "macro-transmission-v1.json"


@dataclass(frozen=True)
class PolicyEventResult:
    event_id: str
    created: bool
    status: str


@dataclass(frozen=True)
class TransmissionResult:
    source: str
    target: str
    market: str
    sign: str
    status: str
    validation_status: str
    mechanism: str
    confidence: str
    missing: tuple[str, ...] = ()
    edge_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "market": self.market,
            "sign": self.sign,
            "status": self.status,
            "validation_status": self.validation_status,
            "mechanism": self.mechanism,
            "confidence": self.confidence,
            "missing": list(self.missing),
            "edge_id": self.edge_id,
        }


@dataclass(frozen=True)
class ScenarioResult:
    scenario_id: str
    status: str
    payload_json: str
    inputs_hash: str


@dataclass(frozen=True)
class ScenarioStatus:
    scenario_id: str
    status: str
    known_at: str
    inputs_hash: str
    invalidation_conditions: Any


def _validation(message: str, **details: object) -> AppError:
    return macro_validation_failed(message, details=details)


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: object) -> str:
    return sha256_bytes(_canonical(value).encode("utf-8"))


def _timestamp(value: object, field: str, *, optional: bool = False) -> str | None:
    raw = str(value or "").strip()
    if not raw and optional:
        return None
    if not raw:
        raise _validation(f"{field} must be nonempty")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise _validation(f"{field} must be ISO-8601 with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _validation(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _date(value: object, field: str) -> str:
    try:
        return date.fromisoformat(str(value).strip()[:10]).isoformat()
    except ValueError:
        raise _validation(f"{field} must be an ISO date") from None


def _query_cutoff(value: object, field: str) -> str:
    raw = str(value or "").strip()
    if len(raw) == 10:
        try:
            return datetime.combine(
                date.fromisoformat(raw), time.max, tzinfo=timezone.utc
            ).isoformat()
        except ValueError:
            raise _validation(f"{field} must be an ISO date or timezone timestamp") from None
    parsed = _timestamp(raw, field)
    assert parsed is not None
    return parsed


def _rules() -> dict[str, Any]:
    try:
        payload = json.loads(DEFAULT_TRANSMISSION_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise _validation("invalid macro transmission registry") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != "1":
        raise _validation("macro transmission registry schema_version must be '1'")
    return payload


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json_object(value: object, field: str) -> object:
    if isinstance(value, (dict, list, tuple)):
        return value
    raise _validation(f"{field} must be a JSON object or array")


def record_policy_event(conn, event: Mapping[str, object]) -> PolicyEventResult:
    event_id = str(event.get("event_id") or "").strip()
    if not event_id:
        raise _validation("event_id must be nonempty")
    source_name = str(event.get("source_name") or "").strip()
    if not source_name:
        raise _validation("source_name must be nonempty")
    known_at = _timestamp(event.get("known_at"), "known_at")
    assert known_at is not None
    if datetime.fromisoformat(known_at) > _now():
        raise _validation("known_at cannot be in the future")
    category = str(event.get("category") or "").strip()
    direction = str(event.get("direction") or "").strip()
    stage = str(event.get("stage") or "").strip()
    allowed = {
        "category": {"monetary", "fiscal", "industrial", "trade", "regulatory"},
        "direction": {"supportive", "restrictive", "neutral", "unclear"},
        "stage": {"rumor", "consultation", "announcement", "decision", "implementation", "effect"},
        "expected_status": {"expected", "unexpected", "unknown"},
        "verification_status": {"verified", "unverified"},
    }
    for name, choices in allowed.items():
        value = str(event.get(name) or "").strip()
        if value not in choices:
            raise _validation(f"unsupported {name}: {value}")
    decay = event.get("decay_days")
    if decay is not None and (isinstance(decay, bool) or not isinstance(decay, int) or decay < 0):
        raise _validation("decay_days must be a nonnegative integer")
    announced_at = _timestamp(event.get("announced_at"), "announced_at", optional=True)
    effective_at = _timestamp(event.get("effective_at"), "effective_at", optional=True)
    affected = _json_object(event.get("affected_sectors", []), "affected_sectors")
    evidence = _json_object(event.get("evidence", {}), "evidence")
    normalized = {
        "event_id": event_id,
        "category": category,
        "issuer": str(event.get("issuer") or "").strip(),
        "direction": direction,
        "stage": stage,
        "announced_at": announced_at,
        "effective_at": effective_at,
        "decay_days": decay,
        "expected_status": str(event["expected_status"]),
        "affected_sectors": affected,
        "evidence": evidence,
        "verification_status": str(event["verification_status"]),
        "known_at": known_at,
        "source_name": source_name,
    }
    if not normalized["issuer"]:
        raise _validation("issuer must be nonempty")
    content_hash = _hash(normalized)
    existing = conn.execute(
        "SELECT content_sha256 FROM analysis_policy_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    if existing is not None:
        if existing["content_sha256"] != content_hash:
            raise _validation("policy event is immutable and conflicts with existing event_id")
        return PolicyEventResult(event_id, False, "duplicate")
    conn.execute(
        "INSERT INTO analysis_policy_events(event_id, category, issuer, direction, stage, "
        "announced_at, effective_at, decay_days, expected_status, affected_sectors_json, "
        "evidence_json, verification_status, known_at, source_name, content_sha256) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            event_id, category, normalized["issuer"], direction, stage, announced_at,
            effective_at, decay, normalized["expected_status"], _canonical(affected),
            _canonical(evidence), normalized["verification_status"], known_at, source_name,
            content_hash,
        ),
    )
    conn.commit()
    return PolicyEventResult(event_id, True, "created")


def active_policy_events(conn, as_of: str, known_at: str) -> tuple[dict[str, Any], ...]:
    target = _date(as_of, "as_of")
    cutoff = _query_cutoff(known_at, "known_at")
    rows = conn.execute(
        "SELECT * FROM analysis_policy_events WHERE known_at <= ? "
        "ORDER BY announced_at, event_id",
        (cutoff,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        announced = row["announced_at"]
        if announced and announced[:10] > target:
            continue
        if row["decay_days"] is not None and announced:
            expires = datetime.fromisoformat(announced) + timedelta(days=int(row["decay_days"]))
            if expires.date().isoformat() < target:
                continue
        result.append({
            "event_id": row["event_id"],
            "category": row["category"],
            "direction": row["direction"],
            "stage": row["stage"],
            "issuer": row["issuer"],
            "verification_status": row["verification_status"],
            "affected_sectors": json.loads(row["affected_sectors_json"]),
            "known_at": row["known_at"],
            "source_name": row["source_name"],
        })
    return tuple(result)


def _find_edge(source: str, target: str) -> dict[str, Any]:
    for edge in _rules().get("edges", []):
        if isinstance(edge, dict) and edge.get("source_feature") == source and edge.get("target_feature") == target:
            return edge
    raise _validation(f"unknown transmission edge: {source}->{target}")


def evaluate_transmission(
    conn,
    *,
    source: str,
    target: str,
    market: str,
    as_of: str,
    regime: str | None = None,
    known_at: str | None = None,
) -> TransmissionResult:
    edge = _find_edge(source, target)
    market_key = str(market).strip().upper()
    edge_market = str(edge["market"]).upper()
    sign = str(edge["sign"])
    validation_status = str(edge["validation_status"])
    if market_key != edge_market:
        return TransmissionResult(source, target, market_key, sign, "inapplicable", validation_status, str(edge["mechanism"]), "low", edge_id=str(edge["edge_id"]))
    regimes = tuple(str(item) for item in edge.get("regimes", ()))
    if regime is not None and regimes and regime not in regimes:
        return TransmissionResult(source, target, market_key, sign, "inapplicable", validation_status, str(edge["mechanism"]), "low", edge_id=str(edge["edge_id"]))
    cutoff = known_at or f"{_date(as_of, 'as_of')}T23:59:59.999999+00:00"
    values = [item for item in series_as_of(conn, source, cutoff) if item.period_end <= _date(as_of, "as_of")]
    inputs = (source, target, market_key, as_of, cutoff)
    content = _hash({"edge": edge, "inputs": inputs, "values": [item.to_dict() for item in values]})
    if not values:
        result = TransmissionResult(source, target, market_key, sign, "incomplete", validation_status, str(edge["mechanism"]), "low", (source,), str(edge["edge_id"]))
    else:
        latest = values[-1]
        if latest.verification_status != "verified":
            status, confidence = "unverified", "medium"
        elif validation_status == "economic_hypothesis":
            status, confidence = "hypothesis", "low"
        elif validation_status == "empirical_rule":
            status, confidence = "ready", "high"
        else:
            status, confidence = "unverified", "low"
        result = TransmissionResult(source, target, market_key, sign, status, validation_status, str(edge["mechanism"]), confidence, edge_id=str(edge["edge_id"]))
    conn.execute(
        "INSERT INTO analysis_transmission_edges(edge_id, source_feature, target_feature, sign, lag_window_json, "
        "applicable_market, applicable_regime, mechanism, required_evidence_json, validation_status, version, definition_sha256) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(edge_id) DO NOTHING",
        (
            edge["edge_id"], source, target, sign, _canonical(edge["lag_window_days"]), edge_market,
            _canonical(edge.get("regimes", [])), edge["mechanism"], _canonical(edge.get("required_evidence", [])),
            validation_status, edge["version"], _hash(edge),
        ),
    )
    conn.commit()
    return result


def _contains_decision_permission(value: object) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in {
                "permission", "decision_permission", "order_permission", "decision_orders", "action", "recommendation",
            }:
                return True
            if _contains_decision_permission(child):
                return True
    if isinstance(value, (list, tuple)):
        return any(_contains_decision_permission(item) for item in value)
    return False


def build_scenario(
    conn,
    *,
    scenario_id: str,
    name: str,
    trigger_conditions: object,
    assumptions: object,
    transmission_path: object,
    expected_sector_effects: object,
    company_evidence: object,
    invalidation_conditions: object,
    known_at: str,
    status: str = "draft",
) -> ScenarioResult:
    if not str(scenario_id).strip() or not str(name).strip():
        raise _validation("scenario_id and name must be nonempty")
    if status not in {"draft", "active", "invalidated", "completed"}:
        raise _validation(f"unsupported scenario status: {status}")
    known = _timestamp(known_at, "known_at")
    assert known is not None
    if datetime.fromisoformat(known) > _now():
        raise _validation("known_at cannot be in the future")
    payload = {
        "scenario_id": scenario_id,
        "name": name,
        "trigger_conditions": _json_object(trigger_conditions, "trigger_conditions"),
        "assumptions": _json_object(assumptions, "assumptions"),
        "transmission_path": _json_object(transmission_path, "transmission_path"),
        "expected_sector_effects": _json_object(expected_sector_effects, "expected_sector_effects"),
        "company_evidence": _json_object(company_evidence, "company_evidence"),
        "invalidation_conditions": _json_object(invalidation_conditions, "invalidation_conditions"),
    }
    if _contains_decision_permission(payload):
        raise _validation("scenario cannot set decision permission")
    payload_json = _canonical(payload)
    inputs_hash = _hash({"payload": payload, "known_at": known, "status": status})
    existing = conn.execute(
        "SELECT inputs_hash, status, trigger_conditions_json, assumptions_json, transmission_path_json, "
        "expected_sector_effects_json, company_evidence_json, invalidation_conditions_json FROM analysis_scenarios "
        "WHERE scenario_id = ?", (scenario_id,)
    ).fetchone()
    if existing is not None:
        if existing["inputs_hash"] != inputs_hash:
            raise _validation("scenario is immutable and conflicts with existing scenario_id")
        return ScenarioResult(scenario_id, existing["status"], payload_json, inputs_hash)
    conn.execute(
        "INSERT INTO analysis_scenarios(scenario_id, name, trigger_conditions_json, assumptions_json, "
        "transmission_path_json, expected_sector_effects_json, company_evidence_json, invalidation_conditions_json, "
        "status, known_at, inputs_hash, version) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            scenario_id, name, _canonical(payload["trigger_conditions"]), _canonical(payload["assumptions"]),
            _canonical(payload["transmission_path"]), _canonical(payload["expected_sector_effects"]),
            _canonical(payload["company_evidence"]), _canonical(payload["invalidation_conditions"]),
            status, known, inputs_hash, str(_rules().get("scenario_defaults", {}).get("version", "1")),
        ),
    )
    conn.commit()
    return ScenarioResult(scenario_id, status, payload_json, inputs_hash)


def scenario_status(conn, scenario_id: str) -> ScenarioStatus:
    row = conn.execute(
        "SELECT scenario_id, status, known_at, inputs_hash, invalidation_conditions_json "
        "FROM analysis_scenarios WHERE scenario_id = ?", (scenario_id,)
    ).fetchone()
    if row is None:
        raise _validation(f"unknown scenario_id: {scenario_id}")
    return ScenarioStatus(
        row["scenario_id"], row["status"], row["known_at"], row["inputs_hash"],
        json.loads(row["invalidation_conditions_json"]),
    )
