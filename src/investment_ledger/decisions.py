from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

from .app.calendar import execution_cutoff, latest_completed_daily_bar_date, utc_instant, verified_session_days
from .app.uow import write_unit
from .cockpit_history import active_rule_id_at
from .comparison_models import DecisionFreezeResult, DecisionOrder, TRACKS
from .ids import sha256_bytes, stable_id
from .replay import market_inputs_at


_DEADLINE_RULE = "sse-next-session-0915-v1"
_ACTIONS = frozenset(("hold", "buy", "add", "trim", "exit", "repay_debt"))
_TRADE_TYPES = frozenset(("swing", "position", "long_term", "execution", "risk_exit"))
_PERMISSIONS = frozenset(("allowed", "partial", "blocked", "unverified"))
_VERIFICATION_STATUSES = frozenset(("verified", "unverified"))
_INTENT_SOURCES = frozenset((
    "model", "pretrade-plan", "broker-order-export", "execution-derived-intent",
))
_REQUIRED_ORDER_KEYS = frozenset((
    "track", "sequence_no", "symbol", "action", "trade_type", "permission",
    "valid_from", "valid_until", "reason_codes", "evidence_indexes", "verification_status",
))
_DECIMAL_KEYS = (
    "target_weight", "max_weight", "risk_budget_r", "stress_stop_price", "max_open_gap_pct",
)
_TOKEN = re.compile(r"^[a-z][a-z0-9_:-]*$")
_PAYLOAD_FIELDS = frozenset(("status", "value", "threshold", "unit", "reason_codes", "metrics", "missing_fields"))
_PROHIBITED_PAYLOAD_KEYS = frozenset((
    "account", "broker", "shareholder", "action", "recommendation", "conclusion", "note",
))
_UNKNOWN_AVAILABLE_AT = "9999-12-31T23:59:59+00:00"
_RULE_FIELDS = (
    "version", "single_stock_active_limit", "industry_active_limit", "industry_chain_active_limit",
    "profit_driver_active_limit", "profit_driver_absolute_limit", "cash_target_min", "cash_red_min",
    "stock_to_nav_red_max",
)
_CLASSIFICATION_FIELDS = (
    "stock_type", "framework_bucket", "industry", "industry_chain", "profit_driver", "trade_risk",
)


def _canonical_json(value: object) -> str:
    def normalize(item: object) -> object:
        if isinstance(item, Decimal):
            return _decimal_text(item)
        if isinstance(item, dict):
            return {str(key): normalize(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [normalize(child) for child in item]
        return item

    return json.dumps(normalize(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _date(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO date")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError(f"{field} must be an ISO date") from None


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be an ISO timestamp") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed


def _timestamp_text(value: object, field: str) -> str:
    return _timestamp(value, field).astimezone(ZoneInfo("Asia/Shanghai")).isoformat()


def _decimal(value: object, field: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a nonnegative decimal")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be a nonnegative decimal") from None
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{field} must be a nonnegative decimal")
    return parsed


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    return "0" if normalized == 0 else format(normalized, "f")


def _string(value: object, field: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value.strip()


def _enum(value: object, field: str, choices: frozenset[str] | tuple[str, ...]) -> str:
    parsed = _string(value, field)
    assert parsed is not None
    if parsed not in choices:
        raise ValueError(f"unsupported {field}: {parsed}")
    return parsed


def _normalized_evidence(
    evidence: object, as_of_date: str, cutoff_ts: str
) -> tuple[list[dict[str, object]], tuple[str, ...]]:
    if not isinstance(evidence, list):
        raise ValueError("evidence must be a list")
    normalized: list[dict[str, object]] = []
    ids: list[str] = []
    cutoff = _timestamp(cutoff_ts, "cutoff_ts")
    for index, entry in enumerate(evidence):
        if not isinstance(entry, dict):
            raise ValueError(f"evidence[{index}] must be an object")
        scope_type = _enum(entry.get("scope_type"), f"evidence[{index}].scope_type", frozenset(("account", "symbol", "sector", "market")))
        scope_id = _string(entry.get("scope_id"), f"evidence[{index}].scope_id")
        signal_type = _string(entry.get("signal_type"), f"evidence[{index}].signal_type")
        source = _string(entry.get("source"), f"evidence[{index}].source")
        status = _enum(entry.get("verification_status"), f"evidence[{index}].verification_status", _VERIFICATION_STATUSES)
        evidence_date = _date(entry.get("as_of_date", as_of_date), f"evidence[{index}].as_of_date")
        if evidence_date > as_of_date:
            raise ValueError("future evidence is not allowed")
        available_at = _timestamp_text(entry.get("available_at", cutoff_ts), f"evidence[{index}].available_at")
        if _timestamp(available_at, f"evidence[{index}].available_at") > cutoff:
            raise ValueError("evidence availability after cutoff")
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            raise ValueError(f"evidence[{index}].payload must be an object")
        normalized_entry = {
            "as_of_date": evidence_date,
            "available_at": available_at,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "signal_type": signal_type,
            "payload": payload,
            "verification_status": status,
            "source": source,
        }
        normalized.append(normalized_entry)
        ids.append(stable_id("evidence", _canonical_json(normalized_entry)))
    return normalized, tuple(ids)


def _normalized_order(order: object, index: int, evidence_ids: tuple[str, ...]) -> dict[str, object]:
    if not isinstance(order, dict):
        raise ValueError(f"orders[{index}] must be an object")
    missing = sorted(_REQUIRED_ORDER_KEYS - set(order))
    if missing:
        raise ValueError(f"orders[{index}] missing keys: {', '.join(missing)}")
    track = _enum(order["track"], f"orders[{index}].track", TRACKS)
    sequence_no = order["sequence_no"]
    if isinstance(sequence_no, bool) or not isinstance(sequence_no, int) or sequence_no <= 0:
        raise ValueError(f"orders[{index}].sequence_no must be a positive integer")
    symbol = _string(order["symbol"], f"orders[{index}].symbol")
    action = _enum(order["action"], f"orders[{index}].action", _ACTIONS)
    trade_type = _enum(order["trade_type"], f"orders[{index}].trade_type", _TRADE_TYPES)
    if track == "hold" and action != "hold":
        raise ValueError("hold track permits action=hold only")
    if trade_type == "risk_exit" and action != "exit":
        raise ValueError("risk_exit requires action=exit")
    requested_permission = _enum(order["permission"], f"orders[{index}].permission", _PERMISSIONS)
    requested_status = _enum(order["verification_status"], f"orders[{index}].verification_status", _VERIFICATION_STATUSES)
    numeric = {key: _decimal(order.get(key), f"orders[{index}].{key}") for key in _DECIMAL_KEYS}
    if numeric["target_weight"] is not None and numeric["max_weight"] is not None and numeric["target_weight"] > numeric["max_weight"]:
        raise ValueError("target_weight must not exceed max_weight")
    valid_from = _date(order["valid_from"], f"orders[{index}].valid_from")
    valid_until = _date(order["valid_until"], f"orders[{index}].valid_until")
    if valid_until < valid_from:
        raise ValueError("order valid_until must not precede valid_from")
    raw_invalidation = order.get("logic_invalidation")
    if raw_invalidation is not None and not isinstance(raw_invalidation, str):
        raise ValueError(f"orders[{index}].logic_invalidation must be a string")
    invalidation = None if raw_invalidation is None else raw_invalidation.strip() or None
    reasons = order["reason_codes"]
    if not isinstance(reasons, list) or any(not isinstance(item, str) or not item.strip() for item in reasons):
        raise ValueError(f"orders[{index}].reason_codes must be a list of nonempty strings")
    indexes = order["evidence_indexes"]
    if not isinstance(indexes, list) or any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0 or item >= len(evidence_ids)
        for item in indexes
    ) or len(set(indexes)) != len(indexes):
        raise ValueError(f"orders[{index}].evidence_indexes are invalid")
    if trade_type == "risk_exit" and (invalidation is None or not reasons):
        raise ValueError("risk_exit requires invalidation and reason_codes")
    return {
        "track": track, "sequence_no": sequence_no, "symbol": symbol, "action": action,
        "trade_type": trade_type, "requested_permission": requested_permission,
        "requested_status": requested_status, **numeric, "logic_invalidation": invalidation,
        "valid_from": valid_from, "valid_until": valid_until,
        "reason_codes": tuple(item.strip() for item in reasons), "evidence_indexes": tuple(indexes),
    }


def _normalized_tracks(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError("tracks must be a nonempty explicit list")
    if any(not isinstance(item, str) or item not in TRACKS for item in value):
        raise ValueError("tracks must contain canonical track names")
    if len(set(value)) != len(value):
        raise ValueError("tracks must be unique")
    return tuple(track for track in TRACKS if track in value)


def _validate_and_normalize(packet: dict[str, object]) -> dict[str, object]:
    schema_version = packet.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        raise ValueError("unsupported decision packet schema_version")
    as_of_date = _date(packet.get("as_of_date"), "as_of_date")
    cutoff_ts = _timestamp_text(packet.get("cutoff_ts"), "cutoff_ts")
    if _timestamp(cutoff_ts, "cutoff_ts").date().isoformat() != as_of_date:
        raise ValueError("cutoff_ts Asia/Shanghai date must equal as_of_date")
    execution_cutoff_ts = _timestamp_text(packet.get("execution_cutoff_ts"), "execution_cutoff_ts")
    if _timestamp(cutoff_ts, "cutoff_ts") > _timestamp(execution_cutoff_ts, "execution_cutoff_ts"):
        raise ValueError("cutoff_ts must not follow execution_cutoff_ts")
    next_session_date = _date(packet.get("next_session_date"), "next_session_date")
    if next_session_date < as_of_date:
        raise ValueError("next_session_date must not precede as_of_date")
    intent_source = _enum(packet.get("intent_source"), "intent_source", _INTENT_SOURCES)
    source_execution_ts: str | None = None
    if intent_source == "execution-derived-intent":
        source_execution_ts = _timestamp_text(packet.get("source_execution_ts"), "source_execution_ts")
        if _timestamp(cutoff_ts, "cutoff_ts") < _timestamp(source_execution_ts, "source_execution_ts"):
            raise ValueError("execution-derived-intent cutoff precedes source execution")
    model = packet.get("model")
    if intent_source == "model":
        if not isinstance(model, dict):
            raise ValueError("model intent requires model metadata")
        provider = _string(model.get("provider"), "model.provider")
        model_id = _string(model.get("id"), "model.id")
        settings = model.get("settings")
        if not isinstance(settings, dict):
            raise ValueError("model.settings must be an object")
    else:
        provider, model_id, settings = None, None, {}
    universe_snapshot_id = _string(packet.get("universe_snapshot_id"), "universe_snapshot_id")
    rule_id = _string(packet.get("rule_id"), "rule_id")
    evidence, evidence_ids = _normalized_evidence(packet.get("evidence"), as_of_date, cutoff_ts)
    orders_value = packet.get("orders")
    if not isinstance(orders_value, list):
        raise ValueError("orders must be a list")
    orders = [_normalized_order(order, index, evidence_ids) for index, order in enumerate(orders_value)]
    if "tracks" in packet:
        tracks = _normalized_tracks(packet["tracks"])
        if any(order["track"] not in tracks for order in orders):
            raise ValueError("every order must belong to the declared tracks")
    else:
        if not orders:
            raise ValueError("empty orders require nonempty explicit tracks")
        tracks = tuple(track for track in TRACKS if any(order["track"] == track for order in orders))
    if any(order["valid_from"] < next_session_date for order in orders):
        raise ValueError("order valid_from must not precede next_session_date")
    sequence_nos = [order["sequence_no"] for order in orders]
    if len(set(sequence_nos)) != len(sequence_nos):
        raise ValueError("sequence_no values must be unique")
    supersedes = packet.get("supersedes_batch_id")
    if supersedes is not None:
        supersedes = _string(supersedes, "supersedes_batch_id")
    return {
        "schema_version": "1", "as_of_date": as_of_date, "cutoff_ts": cutoff_ts,
        "execution_cutoff_ts": execution_cutoff_ts, "next_session_date": next_session_date,
        "universe_snapshot_id": universe_snapshot_id, "rule_id": rule_id,
        "intent_source": intent_source, "model_provider": provider, "model_id": model_id,
        "tracks": tracks,
        "generation": {
            "model_settings": settings,
            "source_execution_ts": source_execution_ts,
            "tracks": tracks,
        },
        "evidence": evidence, "evidence_ids": evidence_ids, "orders": orders,
        "supersedes_batch_id": supersedes,
    }


def _decision_inputs_at(
    conn: sqlite3.Connection, universe_id: str, rule_id: str, cutoff: datetime, session: str,
) -> tuple[sqlite3.Row, sqlite3.Row]:
    snapshot = conn.execute(
        "SELECT account_id, holdings_as_of, content_sha256, week_start, cutoff_ts, created_at "
        "FROM universe_snapshots WHERE snapshot_id = ?", (universe_id,),
    ).fetchone()
    if snapshot is None:
        raise ValueError("unknown universe_snapshot_id")
    if (
        snapshot["holdings_as_of"] > latest_completed_daily_bar_date(conn, cutoff).isoformat() or snapshot["week_start"] > session
        or _timestamp(snapshot["cutoff_ts"], "universe cutoff_ts") > cutoff
        or _timestamp(snapshot["created_at"], "universe created_at") > cutoff
    ):
        raise ValueError("universe snapshot was unavailable or inapplicable at the decision cutoff")
    rule = conn.execute("SELECT rules_json, created_at FROM rule_versions WHERE rule_id = ?", (rule_id,)).fetchone()
    if rule is None:
        raise ValueError("unknown rule_id")
    if _timestamp(rule["created_at"], "rule created_at") > cutoff:
        raise ValueError("rule version was unavailable at the decision cutoff")
    active_id = active_rule_id_at(conn, "risk", cutoff.isoformat())
    if active_id is not None and active_id != rule_id:
        raise ValueError("rule version differs from the active risk rule at the decision cutoff")
    return snapshot, rule


def _load_result(conn: sqlite3.Connection, batch_id: str, duplicate: bool) -> DecisionFreezeResult:
    batch = conn.execute("SELECT status, verification_status FROM decision_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise ValueError("missing stored decision batch")
    rows = conn.execute("SELECT * FROM decision_orders WHERE batch_id = ? ORDER BY track, sequence_no", (batch_id,)).fetchall()
    orders = tuple(DecisionOrder(
        decision_id=row["decision_id"], batch_id=batch_id, track=row["track"], sequence_no=row["sequence_no"],
        symbol=row["symbol"], action=row["action"], trade_type=row["trade_type"], permission=row["permission"],
        target_weight=None if row["target_weight"] is None else Decimal(row["target_weight"]),
        max_weight=None if row["max_weight"] is None else Decimal(row["max_weight"]),
        risk_budget_r=None if row["risk_budget_r"] is None else Decimal(row["risk_budget_r"]),
        stress_stop_price=None if row["stress_stop_price"] is None else Decimal(row["stress_stop_price"]),
        max_open_gap_pct=None if row["max_open_gap_pct"] is None else Decimal(row["max_open_gap_pct"]),
        logic_invalidation=row["logic_invalidation"], valid_from=row["valid_from"], valid_until=row["valid_until"],
        reason_codes=tuple(json.loads(row["reason_codes_json"])),
        evidence_snapshot_ids=tuple(json.loads(row["evidence_snapshot_ids_json"])),
        verification_status=row["verification_status"],
    ) for row in rows)
    return DecisionFreezeResult(batch_id, batch["status"], batch["verification_status"], orders, duplicate)


def _status(entry: dict[str, object]) -> str | None:
    value = entry["payload"].get("status")
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def _latest_selected(
    evidence: list[dict[str, object]], indexes: tuple[int, ...], scope_type: str, scope_id: str, signal_type: str,
) -> dict[str, object] | None:
    matches = [
        evidence[index] for index in indexes
        if evidence[index]["scope_type"] == scope_type and evidence[index]["scope_id"] == scope_id
        and evidence[index]["signal_type"] == signal_type
    ]
    if not matches:
        return None
    latest_at = max(_timestamp(item["available_at"], "available_at") for item in matches)
    latest = [item for item in matches if _timestamp(item["available_at"], "available_at") == latest_at]
    fingerprints = {
        _canonical_json({"verification_status": item["verification_status"], "payload": item["payload"]})
        for item in latest
    }
    if len(fingerprints) > 1:
        return {"verification_status": "unverified", "payload": {"status": "conflict"}, "conflict": True}
    return min(latest, key=_canonical_json)


def _gate_state(entry: dict[str, object] | None, accepted: frozenset[str]) -> str:
    if entry is None or entry["verification_status"] != "verified" or _status(entry) is None:
        return "unverified"
    return "pass" if _status(entry) in accepted else "blocked"


def _order_safety(
    order: dict[str, object], evidence: list[dict[str, object]], evidence_ids: tuple[str, ...],
    eligible_symbols: set[str], account_id: str, as_of_date: str, late: bool,
) -> tuple[dict[str, object], tuple[str, ...], str, str, tuple[str, ...]]:
    reasons = list(order["reason_codes"])
    permission = order["requested_permission"]
    verification_status = order["requested_status"]
    unverified = False
    blocked = False
    if order["symbol"] not in eligible_symbols:
        reasons.append("outside_frozen_universe")
        unverified = True
    if order["action"] in {"buy", "add"}:
        for field, reason in {
            "target_weight": "missing_target_weight", "max_weight": "missing_max_weight",
            "risk_budget_r": "missing_risk_budget_r", "stress_stop_price": "missing_stress_stop_price",
            "max_open_gap_pct": "missing_max_open_gap_pct", "logic_invalidation": "missing_logic_invalidation",
        }.items():
            if order[field] is None:
                reasons.append(reason)
                unverified = True
        account_gate = _latest_selected(evidence, order["evidence_indexes"], "account", account_id, "account_gate")
        classification_gate = _latest_selected(evidence, order["evidence_indexes"], "symbol", order["symbol"], "classification_gate")
        account_state = _gate_state(account_gate, frozenset(("green",)))
        classification_state = _gate_state(classification_gate, frozenset(("verified", "green")))
        if account_state == "unverified":
            reasons.append("conflicting_account_evidence" if account_gate and account_gate.get("conflict") else "unverified_account_evidence")
            unverified = True
        elif account_state == "blocked":
            reasons.append("account_gate_not_green")
            blocked = True
        if classification_state == "unverified":
            reasons.append("conflicting_classification_evidence" if classification_gate and classification_gate.get("conflict") else "unverified_classification_evidence")
            unverified = True
        elif classification_state == "blocked":
            reasons.append("classification_gate_not_passing")
            blocked = True
    if order["trade_type"] == "risk_exit":
        risk_gate = _latest_selected(evidence, order["evidence_indexes"], "symbol", order["symbol"], "risk_exit_gate")
        risk_state = "unverified" if risk_gate is None or risk_gate["as_of_date"] != as_of_date else _gate_state(
            risk_gate, frozenset(("triggered",))
        )
        if risk_state == "unverified":
            reasons.append(
                "conflicting_risk_exit_evidence"
                if risk_gate and risk_gate.get("conflict")
                else "unverified_risk_exit_evidence"
            )
            unverified = True
        elif risk_state == "blocked":
            reasons.append("risk_exit_gate_not_triggered")
            blocked = True
    if late:
        reasons.append("late_packet")
        unverified = True
    if unverified:
        permission, verification_status = "unverified", "unverified"
    elif blocked:
        permission, verification_status = "blocked", "verified"
    elif permission == "unverified" or verification_status == "unverified":
        permission, verification_status = "unverified", "unverified"
    selected_ids = tuple(evidence_ids[index] for index in order["evidence_indexes"])
    return order, tuple(dict.fromkeys(reasons)), permission, verification_status, selected_ids


def _final_output(normalized: dict[str, object], prepared: list[tuple[dict[str, object], tuple[str, ...], str, str, tuple[str, ...]]], status: str, verification_status: str) -> dict[str, object]:
    return {
        "schema_version": normalized["schema_version"], "as_of_date": normalized["as_of_date"],
        "cutoff_ts": normalized["cutoff_ts"], "execution_cutoff_ts": normalized["execution_cutoff_ts"],
        "next_session_date": normalized["next_session_date"], "universe_snapshot_id": normalized["universe_snapshot_id"],
        "rule_id": normalized["rule_id"], "intent_source": normalized["intent_source"],
        "model_provider": normalized["model_provider"], "model_id": normalized["model_id"],
        "tracks": normalized["tracks"], "generation": normalized["generation"],
        "evidence": normalized["evidence"],
        "supersedes_batch_id": normalized["supersedes_batch_id"], "status": status,
        "verification_status": verification_status,
        "orders": [{
            **{key: value for key, value in order.items() if key not in {"requested_permission", "requested_status", "evidence_indexes"}},
            "permission": permission, "verification_status": order_status,
            "reason_codes": reasons, "evidence_snapshot_ids": evidence_ids,
        } for order, reasons, permission, order_status, evidence_ids in prepared],
    }


def _stored_batch_tracks(conn: sqlite3.Connection, batch_id: str) -> set[str]:
    row = conn.execute(
        "SELECT generation_json FROM decision_batches WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    if row is not None:
        try:
            generation = json.loads(row["generation_json"])
            declared = generation.get("tracks") if isinstance(generation, dict) else None
            if (
                isinstance(declared, list)
                and declared
                and len(set(declared)) == len(declared)
                and all(isinstance(track, str) and track in TRACKS for track in declared)
            ):
                return set(declared)
        except (json.JSONDecodeError, TypeError):
            pass
    return {
        row["track"] for row in conn.execute(
            "SELECT DISTINCT track FROM decision_orders WHERE batch_id = ?", (batch_id,)
        )
    }


def freeze_decision_packet(conn: sqlite3.Connection, packet_path: Path, received_at: str) -> DecisionFreezeResult:
    return freeze_decision_packet_bytes(
        conn, Path(packet_path).expanduser().resolve().read_bytes(), received_at
    )


def freeze_decision_packet_bytes(
    conn: sqlite3.Connection,
    packet_bytes: bytes,
    received_at: str,
    *,
    manage_transaction: bool = True,
    decided_by: str | None = None,
) -> DecisionFreezeResult:
    received = _timestamp(received_at, "received_at")
    received_text = _timestamp_text(received_at, "received_at")
    if manage_transaction:
        with write_unit(conn):
            return _freeze_decision_locked(conn, packet_bytes, received, received_text, decided_by)
    return _freeze_decision_locked(conn, packet_bytes, received, received_text, decided_by)


def _freeze_decision_locked(
    conn: sqlite3.Connection,
    packet_bytes: bytes,
    received: datetime,
    received_text: str,
    decided_by: str | None,
) -> DecisionFreezeResult:
    try:
        packet = json.loads(packet_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("invalid decision packet") from None
    if not isinstance(packet, dict):
        raise ValueError("decision packet must be an object")
    input_sha256 = sha256_bytes(packet_bytes)
    exact = conn.execute(
        "SELECT batch_id, generation_json, created_at FROM decision_batches WHERE input_sha256 = ? ORDER BY created_at LIMIT 1",
        (input_sha256,),
    ).fetchone()
    if exact is not None and json.loads(exact["generation_json"]).get("deadline_rule") == _DEADLINE_RULE:
        # Its first receipt was already checked against these frozen inputs.
        return _load_result(conn, exact["batch_id"], True)
    normalized = _validate_and_normalize(packet)
    as_of = normalized["as_of_date"]
    cutoff = _timestamp(normalized["cutoff_ts"], "cutoff_ts")
    session = date.fromisoformat(normalized["next_session_date"])
    snapshot, _ = _decision_inputs_at(
        conn, normalized["universe_snapshot_id"], normalized["rule_id"], cutoff, session.isoformat(),
    )
    deadline = execution_cutoff(session)
    if _timestamp(normalized["execution_cutoff_ts"], "execution_cutoff_ts") != deadline:
        raise ValueError("execution_cutoff_ts must match the next session's 09:15 Asia/Shanghai deadline")
    first_receipt = received if exact is None else _timestamp(exact["created_at"], "stored received_at")
    if first_receipt < cutoff:
        raise ValueError("received_at precedes the decision evidence cutoff")
    days = verified_session_days(conn, date.fromisoformat(as_of), session)
    if not days:
        raise ValueError("calendar_unverified: cannot establish the next session or classify receipt as on time or late")
    if exact is not None:
        historical = _load_result(conn, exact["batch_id"], True)
        if (first_receipt > deadline) != (historical.status == "late"):
            raise ValueError("historical receipt conflicts with the stored decision timing")
        return historical
    normalized["generation"]["deadline_rule"] = _DEADLINE_RULE
    normalized["generation"]["calendar_sha256"] = sha256_bytes(_canonical_json([dict(day) for day in days]).encode("utf-8"))
    eligible_symbols = {row["symbol"] for row in conn.execute(
        "SELECT symbol FROM universe_members WHERE snapshot_id = ? AND eligible = 1", (normalized["universe_snapshot_id"],)
    )}
    late = received > deadline
    prepared = [_order_safety(
        order, normalized["evidence"], normalized["evidence_ids"], eligible_symbols,
        snapshot["account_id"], normalized["as_of_date"], late
    ) for order in normalized["orders"]]
    batch_status = "late" if late else "ready"
    batch_verification = (
        "unverified"
        if late
        else "verified" if all(item[3] == "verified" for item in prepared) else "unverified"
    )
    final = _final_output(normalized, prepared, batch_status, batch_verification)
    output_sha256 = sha256_bytes(_canonical_json(final).encode("utf-8"))
    batch_id = stable_id("decision_batch", output_sha256)
    existing = conn.execute("SELECT batch_id FROM decision_batches WHERE output_sha256 = ?", (output_sha256,)).fetchone()
    if existing is not None:
        return _load_result(conn, existing["batch_id"], True)
    supersedes = normalized["supersedes_batch_id"]
    tracks = set(normalized["tracks"])
    slots = []
    if not late:
        slots = conn.execute(
            "SELECT track, batch_id FROM decision_active_slots WHERE as_of_date = ?", (normalized["as_of_date"],)
        ).fetchall()
    if supersedes is not None:
        target = conn.execute(
            "SELECT as_of_date, status FROM decision_batches WHERE batch_id = ?", (supersedes,)
        ).fetchone()
        if target is None or target["as_of_date"] != normalized["as_of_date"] or target["status"] != "ready":
            raise ValueError("invalid supersedes_batch_id")
        old_tracks = _stored_batch_tracks(conn, supersedes)
        if tracks != old_tracks:
            raise ValueError("replacement tracks must equal superseded batch tracks")
        if not late and any(row["batch_id"] != supersedes and row["track"] in tracks for row in slots):
            raise ValueError("conflicting active decision batch")
    elif not late and any(row["track"] in tracks for row in slots):
        raise ValueError("conflicting active decision batch")
    for evidence, evidence_id in zip(normalized["evidence"], normalized["evidence_ids"], strict=True):
        conn.execute(
            "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
            "payload_json, verification_status, source) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(snapshot_id) DO NOTHING",
            (evidence_id, evidence["as_of_date"], evidence["available_at"], evidence["scope_type"], evidence["scope_id"],
             evidence["signal_type"], _canonical_json(evidence["payload"]), evidence["verification_status"], evidence["source"]),
        )
    conn.execute(
        "INSERT INTO decision_batches(batch_id, as_of_date, cutoff_ts, execution_cutoff_ts, next_session_date, "
        "universe_snapshot_id, rule_id, intent_source, model_provider, model_id, generation_json, input_sha256, "
        "output_sha256, packet_json, schema_version, verification_status, status, supersedes_batch_id, decided_by, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (batch_id, normalized["as_of_date"], normalized["cutoff_ts"], normalized["execution_cutoff_ts"],
         normalized["next_session_date"], normalized["universe_snapshot_id"], normalized["rule_id"], normalized["intent_source"],
         normalized["model_provider"], normalized["model_id"], _canonical_json(normalized["generation"]), input_sha256,
         output_sha256, packet_bytes.decode("utf-8"), normalized["schema_version"], batch_verification, batch_status, supersedes,
         decided_by, received_text),
    )
    for order, reasons, permission, order_status, evidence_ids in prepared:
        decision_id = stable_id("decision", batch_id, order["track"], order["sequence_no"])
        conn.execute(
            "INSERT INTO decision_orders(decision_id, batch_id, track, sequence_no, symbol, action, trade_type, permission, "
            "target_weight, max_weight, risk_budget_r, stress_stop_price, max_open_gap_pct, logic_invalidation, valid_from, "
            "valid_until, reason_codes_json, evidence_snapshot_ids_json, verification_status) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (decision_id, batch_id, order["track"], order["sequence_no"], order["symbol"], order["action"], order["trade_type"], permission,
             *(_decimal_text(order[key]) for key in _DECIMAL_KEYS), order["logic_invalidation"], order["valid_from"], order["valid_until"],
             _canonical_json(reasons), _canonical_json(evidence_ids), order_status),
        )
    if supersedes is not None and not late:
        conn.execute("DELETE FROM decision_active_slots WHERE batch_id = ?", (supersedes,))
        conn.execute("UPDATE decision_batches SET status = 'superseded' WHERE batch_id = ?", (supersedes,))
    if not late:
        for track in tracks:
            conn.execute(
                "INSERT INTO decision_active_slots(as_of_date, track, batch_id) VALUES(?, ?, ?)",
                (normalized["as_of_date"], track, batch_id),
            )
    return _load_result(conn, batch_id, False)


def record_evidence_snapshot(
    conn: sqlite3.Connection,
    *,
    as_of_date: str,
    available_at: str,
    scope_type: str,
    scope_id: str,
    signal_type: str,
    payload: Mapping[str, object],
    verification_status: str,
    source: str,
) -> tuple[str, bool]:
    """Record one standalone evidence snapshot (gate reading, sector state, ...).

    Returns ``(snapshot_id, created)``; re-recording identical evidence is a
    no-op so the command can be retried safely."""
    entry = _normalized_evidence(
        [{
            "as_of_date": as_of_date,
            "available_at": available_at,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "signal_type": signal_type,
            "payload": payload,
            "verification_status": verification_status,
            "source": source,
        }],
        as_of_date=_date(as_of_date, "as_of_date"),
        cutoff_ts="9999-12-31T23:59:59+00:00",
    )[0][0]
    snapshot_id = stable_id("evidence", _canonical_json(entry))
    cursor = conn.execute(
        "INSERT INTO decision_snapshots(snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, "
        "payload_json, verification_status, source) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(snapshot_id) DO NOTHING",
        (snapshot_id, entry["as_of_date"], entry["available_at"], entry["scope_type"], entry["scope_id"],
         entry["signal_type"], _canonical_json(entry["payload"]), entry["verification_status"], entry["source"]),
    )
    return snapshot_id, cursor.rowcount > 0


def _source_hash(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def _contains_prohibited_text(value: str) -> bool:
    normalized = value.casefold()
    return any(token in normalized for token in _PROHIBITED_PAYLOAD_KEYS)


def _token(value: object) -> str | None:
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) and not _contains_prohibited_text(value) else None


def _safe_primitive(value: object) -> object | None:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _token(value)


def _payload_has_prohibited_key(value: object) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower()
            if any(token in normalized for token in _PROHIBITED_PAYLOAD_KEYS) or _payload_has_prohibited_key(child):
                return True
    if isinstance(value, list):
        return any(_payload_has_prohibited_key(child) for child in value)
    return False


def _project_payload(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or _payload_has_prohibited_key(value):
        return {}
    projected: dict[str, object] = {}
    for key in _PAYLOAD_FIELDS & set(value):
        child = value[key]
        if key in {"status", "unit"}:
            token = _token(child)
            if token is not None:
                projected[key] = token
        elif key in {"value", "threshold"}:
            primitive = _safe_primitive(child)
            if primitive is not None:
                projected[key] = primitive
        elif key in {"reason_codes", "missing_fields"} and isinstance(child, list):
            tokens = [_token(item) for item in child]
            if all(item is not None for item in tokens):
                projected[key] = tokens
        elif key == "metrics" and isinstance(child, dict):
            metrics: dict[str, object] = {}
            for metric, metric_value in child.items():
                token = _token(metric)
                primitive = _safe_primitive(metric_value)
                if token is not None and primitive is not None:
                    metrics[token] = primitive
            projected[key] = metrics
    return projected


def _project_rules(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    projected: dict[str, object] = {}
    for field in _RULE_FIELDS:
        item = value.get(field)
        if field == "version":
            if type(item) is int and item >= 1:
                projected[field] = item
            continue
        if isinstance(item, str) and not _contains_prohibited_text(item):
            try:
                decimal = Decimal(item)
            except InvalidOperation:
                continue
            if decimal.is_finite() and decimal >= 0:
                projected[field] = _decimal_text(decimal)
    return projected


def _project_member(row: sqlite3.Row) -> dict[str, object]:
    symbol = row["symbol"]
    stage = _token(str(row["stage"]).casefold()) or "watch"
    classification_status = row["classification_status"] if row["classification_status"] in _VERIFICATION_STATUSES else "unverified"
    exclusion_reason = _token(row["exclusion_reason"]) if row["exclusion_reason"] is not None else None
    return {
        "symbol": symbol, "stage": stage, "eligible": bool(row["eligible"]),
        "classification_status": classification_status, "exclusion_reason": exclusion_reason,
        "source_sha256": _source_hash(row["source"]),
    }


def _project_classification(row: sqlite3.Row) -> dict[str, object]:
    projected = {
        "valid_from": row["valid_from"], "valid_to": row["valid_to"],
        "verification_status": row["verification_status"], "source_sha256": _source_hash(row["source"]),
    }
    for field in _CLASSIFICATION_FIELDS:
        label = row[field]
        if isinstance(label, str) and label:
            projected[f"{field}_sha256"] = _source_hash(label)
    return projected


def prepare_decision_context(
    conn: sqlite3.Connection, universe_snapshot_id: str, as_of_date: str, cutoff_ts: str,
    next_session_date: str, rule_id: str,
) -> Mapping[str, object]:
    as_of_date = _date(as_of_date, "as_of_date")
    cutoff_ts = _timestamp_text(cutoff_ts, "cutoff_ts")
    cutoff = _timestamp(cutoff_ts, "cutoff_ts")
    if cutoff.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat() != as_of_date:
        raise ValueError("cutoff_ts Asia/Shanghai date must equal as_of_date")
    next_session_date = _date(next_session_date, "next_session_date")
    snapshot, rule = _decision_inputs_at(conn, universe_snapshot_id, rule_id, cutoff, next_session_date)
    session = date.fromisoformat(next_session_date)
    calendar_verified = bool(verified_session_days(conn, date.fromisoformat(as_of_date), session))
    try:
        rules = _project_rules(json.loads(rule["rules_json"]))
    except json.JSONDecodeError:
        raise ValueError("stored rules_json is invalid") from None
    members = [_project_member(row) for row in conn.execute(
        "SELECT symbol, stage, source, eligible, classification_status, exclusion_reason FROM universe_members "
        "WHERE snapshot_id = ? ORDER BY symbol", (universe_snapshot_id,)
    )]
    eligible_symbols = [row["symbol"] for row in members if row["eligible"]]
    account_id = snapshot["account_id"]

    closing_date = latest_completed_daily_bar_date(conn, cutoff).isoformat()
    quotes, class_rows = market_inputs_at(conn, as_of_date, tuple(eligible_symbols), cutoff, last_quote_day=closing_date)
    prices = {}
    for symbol, row in quotes.items():
        item = dict(row)
        del item["symbol"]
        item["source_sha256"] = _source_hash(item.pop("source"))
        prices[symbol] = item
    classifications = {symbol: _project_classification(row) for symbol, row in class_rows.items()}

    def portfolio(day: str, *, exact: bool) -> dict[str, object]:
        comparison = "=" if exact else "<="
        header = conn.execute(
            "SELECT s.as_of_date, s.source_batch_id, s.net_asset, s.cash, s.debt, s.stock_market_value, "
            "s.maintenance_ratio, s.verification_status FROM account_snapshots s "
            "JOIN import_batches b ON b.batch_id=s.source_batch_id AND b.account_id=s.account_id "
            f"WHERE s.account_id=? AND s.as_of_date {comparison} ? AND b.status='success' AND utc_instant(b.imported_at)<=? "
            "ORDER BY s.as_of_date DESC LIMIT 1", (account_id, day, utc_instant(cutoff_ts)),
        ).fetchone()
        if header is None:
            return {"as_of_date": None, "summary": {}, "positions": []}
        summary = dict(header)
        snapshot_date = summary.pop("as_of_date")
        batch_id = summary.pop("source_batch_id")
        positions = [dict(row) for row in conn.execute(
            "SELECT symbol, quantity, available_quantity, average_cost, market_price, market_value, financed_quantity, "
            "financed_debt, verification_status FROM account_snapshot_positions "
            "WHERE account_id=? AND as_of_date=? AND source_batch_id=? ORDER BY symbol", (account_id, snapshot_date, batch_id),
        )]
        return {"as_of_date": snapshot_date, "summary": summary, "positions": positions}

    opening = portfolio(snapshot["holdings_as_of"], exact=True)
    current = portfolio(closing_date, exact=False)
    latest: dict[tuple[str, str, str], tuple[datetime, dict[str, object], str, bool]] = {}
    for row in conn.execute(
        "SELECT snapshot_id, as_of_date, available_at, scope_type, scope_id, signal_type, payload_json, verification_status, source "
        "FROM decision_snapshots"
    ):
        if row["as_of_date"] > as_of_date:
            continue
        available_at_text = _timestamp_text(row["available_at"], "available_at")
        available_at = _timestamp(available_at_text, "available_at")
        if available_at > cutoff:
            continue
        if row["scope_type"] == "account" and row["scope_id"] != account_id:
            continue
        if row["scope_type"] == "symbol" and row["scope_id"] not in eligible_symbols:
            continue
        key = (row["scope_type"], row["scope_id"], row["signal_type"])
        try:
            payload = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            payload = {}
        item = {
            "snapshot_sha256": _source_hash(row["snapshot_id"]), "as_of_date": row["as_of_date"], "available_at": available_at_text,
            "scope_type": row["scope_type"], "signal_type": row["signal_type"], "payload": _project_payload(payload),
            "verification_status": row["verification_status"], "source_sha256": _source_hash(row["source"]),
        }
        if row["scope_type"] == "symbol":
            item["symbol"] = row["scope_id"]
        fingerprint = _canonical_json({
            "verification_status": item["verification_status"], "payload": item["payload"],
        })
        existing = latest.get(key)
        if existing is None or available_at > existing[0]:
            latest[key] = (available_at, item, fingerprint, False)
        elif available_at == existing[0] and (existing[3] or existing[2] != fingerprint):
            conflict = {
                "snapshot_sha256": _source_hash(stable_id("evidence_conflict", key, available_at_text)),
                "as_of_date": row["as_of_date"], "available_at": available_at_text,
                "scope_type": row["scope_type"], "signal_type": row["signal_type"],
                "payload": {"status": "conflict"}, "verification_status": "unverified",
                "source_sha256": _source_hash("equal_timestamp_conflict"), "conflict": "equal_timestamp",
            }
            if row["scope_type"] == "symbol":
                conflict["symbol"] = row["scope_id"]
            latest[key] = (available_at, conflict, "conflict", True)
    evidence = sorted(
        (item for _, item, _, _ in latest.values()),
        key=lambda item: (item["scope_type"], item.get("symbol", ""), item["signal_type"]),
    )
    missing_evidence: dict[str, list[str]] = {}
    account_gate = latest.get(("account", account_id, "account_gate"))
    account_ok = account_gate is not None and account_gate[1]["verification_status"] == "verified" and account_gate[1]["payload"].get("status") == "green"
    for symbol in eligible_symbols:
        classification_gate = latest.get(("symbol", symbol, "classification_gate"))
        classification_ok = classification_gate is not None and classification_gate[1]["verification_status"] == "verified" and classification_gate[1]["payload"].get("status") in {"verified", "green"}
        missing: list[str] = []
        if symbol not in prices:
            missing.append("price_known_by_cutoff")
        if symbol not in classifications:
            missing.append("classification_known_by_cutoff")
        if current["as_of_date"] is None or opening["as_of_date"] is None:
            missing.append("snapshot_known_by_cutoff")
        if not account_ok:
            missing.append("account_gate")
        if not classification_ok:
            missing.append("classification_gate")
        missing_evidence[symbol] = missing
    context: dict[str, object] = {
        "as_of_date": as_of_date, "cutoff_ts": cutoff_ts, "next_session_date": next_session_date,
        "input_basis": "recorded_by_evidence_cutoff",
        "calendar_status": "verified" if calendar_verified else "calendar_unverified",
        "execution_cutoff_ts": execution_cutoff(session).isoformat() if calendar_verified else None,
        "universe_snapshot_id": universe_snapshot_id, "universe_sha256": snapshot["content_sha256"],
        "rule_id": rule_id,
        "universe_members": members, "opening_portfolio": opening, "current_portfolio": current, "prices": prices,
        "classifications": classifications, "rules": rules, "evidence": evidence, "missing_evidence": missing_evidence,
        "privacy_sentinels": {
            "evidence_payload": "allowlisted", "provenance": "sha256", "account_scope": "redacted",
            "rules": "exact_schema", "security_identity": "symbol_only",
            "classification_values": "per_field_sha256",
        },
    }
    context["context_sha256"] = sha256_bytes(_canonical_json(context).encode("utf-8"))
    return context
