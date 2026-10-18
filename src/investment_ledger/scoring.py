from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import pstdev
from types import MappingProxyType
from typing import Mapping, Sequence

from .comparison_models import TRACKS
from .ids import stable_id
from .locks import exclusive_lock


ZERO = Decimal("0")
ONE = Decimal("1")
_SCORE_TRACKS = frozenset(("actual", "shadow"))
_PASS_STATUSES = frozenset((
    "allowed", "complete", "compliant", "green", "ok", "pass", "passed",
    "verified", "within_limit", "yes",
))
_FAIL_STATUSES = frozenset((
    "blocked", "breach", "fail", "failed", "no", "noncompliant", "red",
    "violated",
))
_PRETRADE_SOURCES = frozenset(("broker-order-export", "model", "pretrade-plan"))
_SECTION_KEYS = {
    "process": (
        "account_permission", "portfolio_limits", "four_gates_and_logic",
        "exit_and_risk_plan", "behavioral_discipline",
    ),
    "risk": (
        "cash_and_leverage", "concentration", "stress_and_open_risk",
        "drawdown_response",
    ),
    "execution": (
        "plan_adherence", "timing_protocol", "feasibility_and_costs",
        "debt_and_cash_flow",
    ),
}
_SECTION_TOTALS = {
    "process": Decimal("50"),
    "risk": Decimal("30"),
    "execution": Decimal("20"),
}
_CAP_KEYS = (
    "missing_pretrade_card_process", "account_red_financing_total",
    "any_red_violation_total", "incomplete_daily_plan_total",
)
_SIGNAL_ALIASES = {
    "account_permission": frozenset(("account_gate", "account_permission")),
    "portfolio_limits": frozenset(("concentration_gate", "portfolio_limits")),
    "four_gates_and_logic": frozenset((
        "classification_gate", "data_freshness", "four_gates_and_logic", "logic_gate",
        "market_gate", "sector_gate", "stock_gate", "valuation_gate",
    )),
    "exit_and_risk_plan": frozenset(("exit_and_risk_plan", "risk_plan")),
    "behavioral_discipline": frozenset(("behavioral_discipline",)),
    "cash_and_leverage": frozenset(("account_gate", "cash_and_leverage", "leverage_gate")),
    "concentration": frozenset(("concentration", "concentration_gate", "portfolio_limits")),
    "stress_and_open_risk": frozenset(("stress_and_open_risk", "stress_gate")),
    "drawdown_response": frozenset(("drawdown_response",)),
    "plan_adherence": frozenset(("plan_adherence",)),
    "timing_protocol": frozenset(("timing_protocol",)),
    "feasibility_and_costs": frozenset(("feasibility_and_costs",)),
    "debt_and_cash_flow": frozenset(("debt_and_cash_flow",)),
}
_SIGNAL_SUBCHECKS = {
    ("account_permission", "account_gate"): ("account_gate",),
    ("four_gates_and_logic", "market_gate"): ("market_gate",),
    ("four_gates_and_logic", "sector_gate"): ("sector_gate",),
    ("four_gates_and_logic", "stock_gate"): ("stock_gate",),
    ("four_gates_and_logic", "classification_gate"): ("stock_gate",),
    ("four_gates_and_logic", "logic_gate"): ("logic_gate",),
    ("four_gates_and_logic", "valuation_gate"): ("logic_gate",),
    ("four_gates_and_logic", "data_freshness"): ("logic_gate",),
    ("cash_and_leverage", "leverage_gate"): ("debt_direction",),
}
_OPTIONAL_COMPONENTS = frozenset((
    "behavioral_discipline", "drawdown_response", "debt_and_cash_flow",
))
_SUBCHECKS = {
    "account_permission": (
        ("account_gate", True), ("cash_gate", True), ("debt_gate", True),
        ("market_gate", True),
    ),
    "portfolio_limits": (
        ("single_stock", True), ("industry", True), ("industry_chain", True),
        ("profit_driver", True),
    ),
    "four_gates_and_logic": (
        ("market_gate", True), ("sector_gate", True), ("stock_gate", True),
        ("logic_gate", True),
    ),
    "exit_and_risk_plan": (
        ("target_weight", True), ("max_weight", True), ("risk_budget", True),
        ("stress_stop", True), ("max_open_gap", True),
        ("logic_invalidation", True),
    ),
    "behavioral_discipline": (
        ("fomo", False), ("recovery_anchor", False), ("retrospective_thesis", False),
        ("revenge", False), ("sell_strong_buy_weak", False),
    ),
    "cash_and_leverage": (
        ("cash_buffer", True), ("debt_direction", True), ("stock_to_nav", True),
        ("legal_risk_reduction", True),
    ),
    "concentration": (
        ("single_stock", True), ("industry", True), ("industry_chain", True),
        ("profit_driver", True),
    ),
    "stress_and_open_risk": (
        ("portfolio_stress", True), ("per_trade_r", True), ("stress_stop", True),
        ("total_open_risk", True),
    ),
    "drawdown_response": (
        ("drawdown_state", False), ("action_allowed", False),
        ("risk_reduction", False),
    ),
    "plan_adherence": (
        ("frozen_plan", True), ("verified_plan", True),
        ("execution_match", True), ("permission_match", True),
    ),
    "timing_protocol": (
        ("pretrade_provenance", True), ("frozen_cutoff", True),
        ("validity_window", True), ("timing_constraints", True),
    ),
    "feasibility_and_costs": (
        ("execution_status", True), ("recorded_costs", True),
        ("quantity_feasibility", True), ("market_constraints", True),
    ),
    "debt_and_cash_flow": (
        ("repayment_priority", False), ("external_flow_separation", False),
        ("financing_classification", False),
    ),
}
_REASON_SUBCHECKS = {
    "account_permission": {
        "account_gate_not_green": ("account_gate",),
        "account_red": ("account_gate",),
        "cash_red": ("cash_gate",),
        "crowding_red": ("market_gate",),
        "market_red": ("market_gate",),
        "permission_blocked": ("account_gate",),
        "stock_to_nav_red": ("debt_gate",),
    },
    "portfolio_limits": {
        "industry_chain_limit": ("industry_chain",),
        "industry_limit": ("industry",),
        "position_limit": ("single_stock",),
        "profit_driver_absolute_limit": ("profit_driver",),
        "profit_driver_limit": ("profit_driver",),
        "single_stock_limit": ("single_stock",),
        "trade_risk_limit": ("single_stock",),
        "type_limit": ("single_stock",),
    },
    "four_gates_and_logic": {
        "account_gate_not_green": ("market_gate",),
        "classification_gate_not_passing": ("stock_gate",),
        "classification_unverified": ("stock_gate",),
        "logic_unverified": ("logic_gate",),
        "market_gate_not_passing": ("market_gate",),
        "missing_gate": ("market_gate",),
        "sector_gate_not_passing": ("sector_gate",),
        "stock_gate_not_passing": ("stock_gate",),
        "valuation_unverified": ("logic_gate",),
    },
    "exit_and_risk_plan": {
        "missing_logic": ("logic_invalidation",),
        "missing_max_open_gap": ("max_open_gap",),
        "missing_max_weight": ("max_weight",),
        "missing_risk_budget": ("risk_budget",),
        "missing_stress_stop": ("stress_stop",),
        "missing_target_weight": ("target_weight",),
    },
    "behavioral_discipline": {
        "fomo": ("fomo",),
        "recovery_anchor": ("recovery_anchor",),
        "retrospective_thesis": ("retrospective_thesis",),
        "revenge": ("revenge",),
        "sell_strong_buy_weak": ("sell_strong_buy_weak",),
    },
    "cash_and_leverage": {
        "account_red": ("debt_direction",),
        "cash_red": ("cash_buffer",),
        "leverage_red": ("debt_direction",),
        "negative_cash": ("cash_buffer",),
        "stock_to_nav_red": ("stock_to_nav",),
    },
    "concentration": {
        "industry_chain_limit": ("industry_chain",),
        "industry_limit": ("industry",),
        "position_limit": ("single_stock",),
        "profit_driver_absolute_limit": ("profit_driver",),
        "profit_driver_limit": ("profit_driver",),
        "single_stock_limit": ("single_stock",),
    },
    "stress_and_open_risk": {
        "missing_risk_budget": ("per_trade_r",),
        "missing_stress_stop": ("stress_stop",),
        "open_risk_red": ("total_open_risk",),
        "stress_red": ("portfolio_stress",),
    },
    "drawdown_response": {
        "drawdown_violation": ("action_allowed",),
        "drawdown_response_red": ("risk_reduction",),
    },
    "plan_adherence": {
        "no_pretrade_plan": ("frozen_plan",),
        "plan_deviation": ("execution_match",),
        "unauthorized_action": ("permission_match",),
    },
    "timing_protocol": {
        "late_packet": ("frozen_cutoff",),
        "order_expired": ("validity_window",),
        "same_day_rotation": ("timing_constraints",),
        "timing_violation": ("timing_constraints",),
    },
    "feasibility_and_costs": {
        "board_lot_violation": ("quantity_feasibility",),
        "fee_unverified": ("recorded_costs",),
        "slippage_unverified": ("recorded_costs",),
        "t1_violation": ("market_constraints",),
    },
    "debt_and_cash_flow": {
        "cash_flow_unverified": ("external_flow_separation",),
        "debt_priority_violation": ("repayment_priority",),
        "external_flow_misclassified": ("financing_classification",),
    },
}
_POSITIVE_REASON_SUBCHECKS = {
    "within_position_limit": "single_stock",
    "within_industry_limit": "industry",
    "within_industry_chain_limit": "industry_chain",
    "within_profit_driver_limit": "profit_driver",
}
_EXPLICIT_RED_REASONS = frozenset(("profit_driver_absolute_limit",))


@dataclass(frozen=True)
class ScoringConfig:
    version: int
    evidence_completeness_min: Decimal
    minimum_closed_trades_for_trade_stats: int
    process: Mapping[str, Decimal]
    risk: Mapping[str, Decimal]
    execution: Mapping[str, Decimal]
    caps: Mapping[str, Decimal]
    scoring_sha256: str


@dataclass(frozen=True)
class Scorecard:
    scorecard_id: str
    track: str
    process_score: Decimal | None
    risk_score: Decimal | None
    execution_score: Decimal | None
    total_score: Decimal | None
    evidence_completeness: Decimal
    comparable: bool
    components: Mapping[str, object]
    unavailable: tuple[str, ...]
    performance: Mapping[str, object]


@dataclass(frozen=True)
class _Check:
    status: str
    evidence_present: bool
    sources: tuple[str, ...]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _decimal(value: object, field: str, *, positive: bool = True) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"scoring config {field} must be a decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"scoring config {field} must be a decimal") from None
    if not result.is_finite() or (result <= ZERO if positive else result < ZERO):
        qualifier = "positive" if positive else "nonnegative"
        raise ValueError(f"scoring config {field} must be {qualifier}")
    return result


def _validate_keys(payload: object, expected: set[str], field: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise ValueError(f"scoring config {field} must be an object")
    keys = set(payload)
    unknown = sorted(keys - expected)
    missing = sorted(expected - keys)
    if unknown:
        raise ValueError(f"unknown scoring config {field} keys: {', '.join(unknown)}")
    if missing:
        raise ValueError(f"missing scoring config {field} keys: {', '.join(missing)}")
    return payload


def load_scoring_config(path: Path | str) -> ScoringConfig:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("invalid scoring config") from None
    top_keys = {
        "version", "evidence_completeness_min", "minimum_closed_trades_for_trade_stats",
        "process", "risk", "execution", "caps",
    }
    root = _validate_keys(payload, top_keys, "root")
    if type(root["version"]) is not int or root["version"] != 1:
        raise ValueError("unsupported scoring config version")
    minimum = root["minimum_closed_trades_for_trade_stats"]
    if type(minimum) is not int or minimum <= 0:
        raise ValueError("minimum_closed_trades_for_trade_stats must be a positive integer")
    threshold = _decimal(root["evidence_completeness_min"], "evidence_completeness_min")
    if threshold > ONE:
        raise ValueError("evidence_completeness_min must not exceed 1")
    sections: dict[str, Mapping[str, Decimal]] = {}
    normalized: dict[str, object] = {
        "version": 1,
        "evidence_completeness_min": str(threshold),
        "minimum_closed_trades_for_trade_stats": minimum,
    }
    for section, keys in _SECTION_KEYS.items():
        source = _validate_keys(root[section], set(keys), section)
        weights = {key: _decimal(source[key], f"{section}.{key}") for key in keys}
        if sum(weights.values(), start=ZERO) != _SECTION_TOTALS[section]:
            raise ValueError(f"scoring config {section} weights must sum to {_SECTION_TOTALS[section]}")
        sections[section] = MappingProxyType(weights)
        normalized[section] = {key: str(weights[key]) for key in keys}
    cap_source = _validate_keys(root["caps"], set(_CAP_KEYS), "caps")
    caps = {key: _decimal(cap_source[key], f"caps.{key}") for key in _CAP_KEYS}
    if caps["missing_pretrade_card_process"] > Decimal("50"):
        raise ValueError("missing_pretrade_card_process cap must not exceed 50")
    if any(caps[key] > Decimal("100") for key in _CAP_KEYS[1:]):
        raise ValueError("total scoring caps must not exceed 100")
    normalized["caps"] = {key: str(caps[key]) for key in _CAP_KEYS}
    scoring_sha256 = hashlib.sha256(_canonical_json(normalized).encode("utf-8")).hexdigest()
    return ScoringConfig(
        version=1,
        evidence_completeness_min=threshold,
        minimum_closed_trades_for_trade_stats=minimum,
        process=sections["process"],
        risk=sections["risk"],
        execution=sections["execution"],
        caps=MappingProxyType(caps),
        scoring_sha256=scoring_sha256,
    )


def time_weighted_return(
    opening_nav: Decimal | None,
    daily: Sequence[tuple[Decimal | None, Decimal | None]],
) -> Decimal | None:
    if opening_nav is None or opening_nav <= ZERO or not daily:
        return None
    cumulative = ONE
    starting = opening_nav
    for ending, external_flow in daily:
        if ending is None or external_flow is None or starting <= ZERO:
            return None
        period_return = (ending - external_flow) / starting - ONE
        cumulative *= ONE + period_return
        starting = ending
    return cumulative - ONE


def _period_returns(
    opening_nav: Decimal | None,
    daily: Sequence[tuple[Decimal | None, Decimal | None]],
) -> tuple[Decimal, ...] | None:
    if opening_nav is None or opening_nav <= ZERO or not daily:
        return None
    result: list[Decimal] = []
    starting = opening_nav
    for ending, external_flow in daily:
        if ending is None or external_flow is None or starting <= ZERO:
            return None
        result.append((ending - external_flow) / starting - ONE)
        starting = ending
    return tuple(result)


def maximum_drawdown(period_returns: Sequence[Decimal]) -> Decimal | None:
    if not period_returns:
        return None
    wealth = ONE
    peak = ONE
    worst = ZERO
    for value in period_returns:
        wealth *= ONE + value
        peak = max(peak, wealth)
        if peak > ZERO:
            worst = min(worst, wealth / peak - ONE)
    return worst


def _database_lock_path(conn: sqlite3.Connection) -> Path:
    rows = conn.execute("PRAGMA database_list").fetchall()
    main = next((row for row in rows if row[1] == "main"), None)
    database = "" if main is None else str(main[2])
    if not database:
        return Path.cwd() / ".investment-ledger-scoring.lock"
    path = Path(database).expanduser().resolve()
    return path.with_name(f"{path.name}.scoring.lock")


def _json_list(value: object) -> tuple[str, ...]:
    try:
        payload = json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return ()
    if not isinstance(payload, list):
        return ()
    return tuple(str(item) for item in payload if isinstance(item, str))


def _run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM comparison_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise ValueError(f"unknown comparison run: {run_id}")
    return row


def _opening_payload(run: sqlite3.Row) -> dict[str, object]:
    try:
        payload = json.loads(run["opening_state_json"])
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _opening_nav(run: sqlite3.Row) -> Decimal | None:
    payload = _opening_payload(run)
    snapshot = payload.get("snapshot")
    if not isinstance(snapshot, dict) or snapshot.get("net_asset") is None:
        return None
    try:
        value = Decimal(str(snapshot["net_asset"]))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _events(conn: sqlite3.Connection, run_id: str, track: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM comparison_events WHERE run_id = ? AND track = ? ORDER BY sequence_no",
        (run_id, track),
    ).fetchall()


def _instant(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if isinstance(item, str))
    return _json_list(value)


def _manifest_structure_valid(manifest: Mapping[str, object]) -> bool:
    dates = manifest.get("trading_dates")
    plans = manifest.get("plans")
    bars = manifest.get("price_bars")
    adjustments = manifest.get("price_adjustments")
    benchmark = manifest.get("benchmark_symbols")
    if (
        not isinstance(dates, list)
        or not dates
        or any(not isinstance(day, str) for day in dates)
        or len(set(dates)) != len(dates)
        or dates != sorted(dates)
        or not isinstance(plans, dict)
        or not isinstance(bars, dict)
        or not isinstance(adjustments, dict)
        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in adjustments.items())
        or not isinstance(benchmark, list)
        or any(not isinstance(symbol, str) for symbol in benchmark)
        or len(set(benchmark)) != len(benchmark)
    ):
        return False
    required_batch = {
        "batch_id", "as_of_date", "cutoff_ts", "execution_cutoff_ts",
        "next_session_date", "intent_source", "verification_status", "status",
        "orders", "evidence",
    }
    required_order = {
        "decision_id", "batch_id", "track", "sequence_no", "symbol", "action",
        "permission", "valid_from", "valid_until", "verification_status",
        "reason_codes", "evidence_snapshot_ids", "logic_invalidation_present",
    }
    evidence_keys = {
        "snapshot_id", "as_of_date", "available_at", "signal_type",
        "verification_status", "scoring", "payload_sha256", "source_sha256",
    }
    for day in dates:
        day_plans = plans.get(day)
        if not isinstance(day_plans, dict) or not {"actual", "filtered", "shadow"} <= set(day_plans):
            return False
        if not isinstance(bars.get(day), dict):
            return False
        for symbol, row in bars[day].items():
            if (
                not isinstance(symbol, str)
                or not isinstance(row, dict)
                or row.get("symbol") != symbol
                or row.get("trade_date") != day
                or row.get("adjustment") != adjustments.get(symbol)
            ):
                return False
        for track in ("actual", "filtered", "shadow"):
            batch = day_plans[track]
            if batch is None:
                continue
            if not isinstance(batch, dict) or not required_batch <= set(batch):
                return False
            if not isinstance(batch["batch_id"], str) or not isinstance(batch["orders"], list) or not isinstance(batch["evidence"], list):
                return False
            for order in batch["orders"]:
                if (
                    not isinstance(order, dict)
                    or not required_order <= set(order)
                    or order.get("batch_id") != batch["batch_id"]
                    or order.get("track") != track
                    or not isinstance(order.get("reason_codes"), list)
                    or not isinstance(order.get("evidence_snapshot_ids"), list)
                    or type(order.get("logic_invalidation_present")) is not bool
                ):
                    return False
            for evidence in batch["evidence"]:
                if (
                    not isinstance(evidence, dict)
                    or set(evidence) != evidence_keys
                    or not isinstance(evidence.get("snapshot_id"), str)
                    or not isinstance(evidence.get("scoring"), dict)
                    or not set(evidence["scoring"]) <= {"status", "subchecks"}
                ):
                    return False
    return True


def _scoring_manifest(
    conn: sqlite3.Connection,
    run: sqlite3.Row,
) -> tuple[dict[str, object] | None, tuple[str, ...]]:
    rows = conn.execute(
        "SELECT source_id, detail_json FROM comparison_events WHERE run_id = ? "
        "AND source_type = 'scoring_manifest' ORDER BY track, sequence_no",
        (run["run_id"],),
    ).fetchall()
    if not rows:
        return None, ("scoring_manifest_missing",)
    if len(rows) != 1:
        return None, ("scoring_manifest_ambiguous",)
    try:
        manifest = json.loads(rows[0]["detail_json"])
    except (json.JSONDecodeError, TypeError):
        return None, ("scoring_manifest_invalid_json",)
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("manifest_version")) is not int
        or manifest.get("manifest_version") != 2
    ):
        return None, ("scoring_manifest_version_unsupported",)
    frozen_payload = dict(manifest)
    frozen_payload.pop("input_sha256", None)
    manifest_sha256 = hashlib.sha256(
        _canonical_json(frozen_payload).encode("utf-8")
    ).hexdigest()
    if rows[0]["source_id"] != manifest_sha256:
        return None, ("scoring_manifest_hash_mismatch",)
    if manifest.get("input_sha256") != run["input_sha256"]:
        return None, ("scoring_manifest_input_mismatch",)
    if not _manifest_structure_valid(manifest):
        return None, ("scoring_manifest_structure_invalid",)
    try:
        tolerance = Decimal(str(manifest["attribution_tolerance_cny"]))
        cost_model = json.loads(run["cost_model_json"])
        configured = Decimal(str(cost_model["attribution_tolerance_cny"]))
    except (InvalidOperation, KeyError, TypeError, json.JSONDecodeError):
        return None, ("scoring_manifest_tolerance_unavailable",)
    if (
        not tolerance.is_finite()
        or tolerance < ZERO
        or not configured.is_finite()
        or configured < ZERO
        or tolerance != configured
    ):
        return None, ("scoring_manifest_tolerance_mismatch",)
    return manifest, ()


def _plan_entries(
    manifest: Mapping[str, object] | None,
    track: str,
    calendar: Sequence[str],
) -> list[tuple[str, Mapping[str, object] | None]]:
    if manifest is None or not isinstance(manifest.get("plans"), dict):
        return [(day, None) for day in calendar]
    plans = manifest["plans"]
    result: list[tuple[str, Mapping[str, object] | None]] = []
    for day in calendar:
        day_plans = plans.get(day)
        plan = day_plans.get(track) if isinstance(day_plans, dict) else None
        result.append((day, plan if isinstance(plan, dict) else None))
    return result


def _batch_verified(batch: Mapping[str, object] | None) -> bool:
    return bool(
        batch is not None
        and batch.get("verification_status") == "verified"
        and batch.get("status") == "ready"
    )


def _order_verified(order: Mapping[str, object], day: str) -> bool:
    return bool(
        order.get("verification_status") == "verified"
        and isinstance(order.get("valid_from"), str)
        and isinstance(order.get("valid_until"), str)
        and str(order["valid_from"]) <= day <= str(order["valid_until"])
    )


def _plan_verified(batch: Mapping[str, object] | None, day: str) -> bool:
    if not _batch_verified(batch):
        return False
    orders = batch.get("orders")
    return isinstance(orders, list) and all(
        isinstance(order, dict) and _order_verified(order, day) for order in orders
    )


def _manifest_orders(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
) -> list[Mapping[str, object]]:
    selected: dict[str, Mapping[str, object]] = {}
    for day, batch in plans:
        if not _batch_verified(batch) or not isinstance(batch.get("orders"), list):
            continue
        for order in batch["orders"]:
            if not isinstance(order, dict) or not _order_verified(order, day):
                continue
            identifier = str(order.get("decision_id", ""))
            if identifier:
                selected.setdefault(identifier, order)
    return list(selected.values())


def _manifest_evidence(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
) -> list[Mapping[str, object]]:
    selected: dict[str, Mapping[str, object]] = {}
    for day, batch in plans:
        if not _batch_verified(batch):
            continue
        orders = batch.get("orders")
        evidence = batch.get("evidence")
        if not isinstance(orders, list) or not isinstance(evidence, list):
            continue
        eligible_ids = {
            identifier
            for order in orders
            if isinstance(order, dict) and _order_verified(order, day)
            for identifier in _strings(order.get("evidence_snapshot_ids"))
        }
        cutoff = _instant(batch.get("cutoff_ts"))
        if cutoff is None:
            continue
        for row in evidence:
            if not isinstance(row, dict):
                continue
            identifier = row.get("snapshot_id")
            available_at = _instant(row.get("available_at"))
            if (
                not isinstance(identifier, str)
                or identifier not in eligible_ids
                or row.get("verification_status") != "verified"
                or available_at is None
                or available_at > cutoff
                or str(row.get("as_of_date", "")) > str(batch.get("as_of_date", ""))
            ):
                continue
            selected.setdefault(identifier, row)
    return list(selected.values())


def _contains_reason(reasons: Sequence[str], tokens: Sequence[str]) -> bool:
    return any(
        reason.casefold() == token
        or reason.casefold().startswith(f"{token}:")
        or reason.casefold().startswith(f"{token}_")
        for reason in reasons
        for token in tokens
    )


def _subcheck_has_violation(
    component: str,
    subcheck: str,
    reasons: Sequence[str],
) -> bool:
    tokens = tuple(
        reason
        for reason, targets in _REASON_SUBCHECKS[component].items()
        if subcheck in targets
    )
    return _contains_reason(reasons, tokens)


def _is_red_reason(reason: str) -> bool:
    normalized = reason.casefold()
    return normalized in _EXPLICIT_RED_REASONS or "red" in re.split(
        r"[_:\-]", normalized
    )


def _reason_codes(
    events: Sequence[sqlite3.Row],
    orders: Sequence[Mapping[str, object]],
) -> tuple[str, ...]:
    values: list[str] = []
    for row in events:
        values.extend(_json_list(row["reason_codes_json"]))
    for row in orders:
        values.extend(_strings(row.get("reason_codes")))
    return tuple(dict.fromkeys(values))


def _normalized_status(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    status = value.strip().casefold()
    if status in _PASS_STATUSES:
        return "passed"
    if status in _FAIL_STATUSES:
        return "failed"
    return None


def _evidence_subchecks(
    component: str,
    evidence: Sequence[Mapping[str, object]],
) -> dict[str, _Check]:
    names = {name for name, _ in _SUBCHECKS[component]}
    observations: dict[str, list[tuple[str, str]]] = {name: [] for name in names}
    aliases = _SIGNAL_ALIASES[component]
    for row in evidence:
        signal = str(row.get("signal_type", ""))
        scoring = row.get("scoring")
        if not isinstance(scoring, dict):
            continue
        source = str(row.get("snapshot_id", ""))
        exact_name = signal.removeprefix(f"{component}:")
        if signal.startswith(f"{component}:") and exact_name in names:
            status = _normalized_status(scoring.get("status"))
            if status is not None:
                observations[exact_name].append((status, source))
            continue
        if signal not in aliases:
            continue
        subchecks = scoring.get("subchecks")
        if isinstance(subchecks, dict):
            for name, value in subchecks.items():
                status = _normalized_status(value)
                if name in names and status is not None:
                    observations[name].append((status, source))
            continue
        status = _normalized_status(scoring.get("status"))
        if status is not None:
            targets = (
                names if signal == component
                else _SIGNAL_SUBCHECKS.get((component, signal), ())
            )
            if signal in {"concentration_gate", "risk_plan", "stress_gate"}:
                targets = names
            for name in targets:
                observations[name].append((status, source))
    result: dict[str, _Check] = {}
    for name, values in observations.items():
        if not values:
            continue
        status = "failed" if any(value[0] == "failed" for value in values) else "passed"
        result[name] = _Check(
            status, True,
            tuple(dict.fromkeys(value[1] for value in values if value[1])),
        )
    return result


def _action_family(action: object) -> str:
    value = str(action).casefold()
    if value in {"add", "buy", "cash_buy", "financing_buy"}:
        return "buy"
    if value in {"cash_sell", "exit", "reduce", "repayment_sell", "sell", "trim"}:
        return "sell"
    return value


def _selected_plan(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    day: str,
) -> Mapping[str, object] | None:
    return next((batch for selected_day, batch in plans if selected_day == day), None)


def _selected_orders(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    day: str,
) -> tuple[Mapping[str, object], ...]:
    batch = _selected_plan(plans, day)
    if not _plan_verified(batch, day) or not isinstance(batch.get("orders"), list):
        return ()
    return tuple(
        order for order in batch["orders"]
        if isinstance(order, dict) and _order_verified(order, day)
    )


def _order_matches_event(
    order: Mapping[str, object],
    event: sqlite3.Row,
) -> bool:
    return bool(
        event["symbol"] is not None
        and order.get("symbol") == event["symbol"]
        and _action_family(order.get("action")) == _action_family(event["action"])
    )


def _matching_order(
    event: sqlite3.Row,
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    *,
    require_permission: bool = True,
) -> Mapping[str, object] | None:
    day = event["execution_date"]
    if day is None or event["symbol"] is None:
        return None
    return next((
        order for order in _selected_orders(plans, str(day))
        if (not require_permission or order.get("permission") in {"allowed", "partial"})
        and _order_matches_event(order, event)
    ), None)


def _execution_matches_plan(
    event: sqlite3.Row,
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
) -> bool:
    return _matching_order(event, plans) is not None


def _actionable_orders(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
) -> tuple[tuple[str, Mapping[str, object]], ...]:
    return tuple(
        (day, order)
        for day, _ in plans
        for order in _selected_orders(plans, day)
        if order.get("permission") in {"allowed", "partial"}
        and _action_family(order.get("action")) in {"buy", "sell"}
    )


def _execution_plan_checks(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    executions: Sequence[sqlite3.Row],
) -> tuple[bool, bool]:
    events_match = all(_matching_order(event, plans) is not None for event in executions)
    permissions_match = all(
        _matching_order(event, plans, require_permission=False) is not None
        and _matching_order(event, plans) is not None
        for event in executions
    )
    planned_actions_execute = all(
        any(
            str(event["execution_date"]) == day
            and _order_matches_event(order, event)
            for event in executions
        )
        for day, order in _actionable_orders(plans)
    )
    return events_match and planned_actions_execute, permissions_match


def _executions(events: Sequence[sqlite3.Row]) -> list[sqlite3.Row]:
    return [
        row for row in events
        if row["source_type"] in {"decision_order", "trade"}
        and row["execution_status"] in {"filled", "partial"}
    ]


def _plan_covers_calendar(
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    calendar: Sequence[str],
) -> bool:
    return bool(calendar) and len(plans) == len(calendar) and all(
        day == expected and _plan_verified(batch, day)
        for (day, batch), expected in zip(plans, calendar)
    )


def _field_checks(
    orders: Sequence[Mapping[str, object]],
    mapping: Mapping[str, str],
) -> dict[str, _Check]:
    buys = [order for order in orders if _action_family(order.get("action")) == "buy"]
    if not buys:
        return {}
    result: dict[str, _Check] = {}
    for name, field in mapping.items():
        present = all(
            order.get(field) is True
            if field.endswith("_present")
            else order.get(field) not in (None, "")
            for order in buys
        )
        result[name] = _Check(
            "passed" if present else "failed", present,
            (f"manifest_order_field:{field}",),
        )
    return result


def _derived_subchecks(
    component: str,
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    orders: Sequence[Mapping[str, object]],
    events: Sequence[sqlite3.Row],
    reasons: Sequence[str],
    calendar: Sequence[str],
) -> dict[str, _Check]:
    complete_plan = _plan_covers_calendar(plans, calendar)
    executions = _executions(events)
    if component in {"portfolio_limits", "concentration"}:
        result: dict[str, _Check] = {}
        for reason, subcheck in _POSITIVE_REASON_SUBCHECKS.items():
            if _contains_reason(reasons, (reason,)):
                result[subcheck] = _Check("passed", True, (reason,))
        return result
    if component == "exit_and_risk_plan":
        return _field_checks(orders, {
            "target_weight": "target_weight", "max_weight": "max_weight",
            "risk_budget": "risk_budget_r", "stress_stop": "stress_stop_price",
            "max_open_gap": "max_open_gap_pct",
            "logic_invalidation": "logic_invalidation_present",
        })
    if component == "stress_and_open_risk":
        return _field_checks(orders, {
            "per_trade_r": "risk_budget_r", "stress_stop": "stress_stop_price",
            "portfolio_stress": "max_open_gap_pct",
        })
    if component == "plan_adherence":
        intent_sources = tuple(dict.fromkeys(
            str(batch.get("intent_source"))
            for _, batch in plans if batch is not None
        ))
        if "execution-derived-intent" in intent_sources:
            return {
                name: _Check("failed", False, ("execution-derived-intent",))
                for name, _ in _SUBCHECKS[component]
            }
        sources = tuple(
            str(batch.get("batch_id")) for _, batch in plans if batch is not None
        ) or ("scoring_manifest",)
        if not complete_plan:
            return {
                name: _Check("failed", False, sources)
                for name, _ in _SUBCHECKS[component]
            }
        matches, permission_matches = _execution_plan_checks(plans, executions)
        return {
            "frozen_plan": _Check("passed", True, sources),
            "verified_plan": _Check("passed", True, sources),
            "execution_match": _Check(
                "passed" if matches else "failed", True, ("comparison_events",),
            ),
            "permission_match": _Check(
                "passed" if permission_matches else "failed", True, ("comparison_events",),
            ),
        }
    if component == "timing_protocol":
        sources = [
            str(batch.get("intent_source")) for _, batch in plans if batch is not None
        ]
        if not complete_plan or not sources:
            return {
                name: _Check("failed", False, tuple(sources) or ("scoring_manifest",))
                for name, _ in _SUBCHECKS[component]
            }
        if any(source == "execution-derived-intent" for source in sources):
            return {
                name: _Check("failed", True, tuple(sources) or ("scoring_manifest",))
                for name, _ in _SUBCHECKS[component]
            }
        cutoffs_present = all(
            _instant(batch.get("cutoff_ts")) is not None
            for _, batch in plans if batch is not None
        )
        valid = all(_execution_matches_plan(event, plans) for event in executions)
        no_violation = not _subcheck_has_violation(
            component, "timing_constraints", reasons
        )
        return {
            "pretrade_provenance": _Check(
                "passed" if all(source in _PRETRADE_SOURCES for source in sources) else "failed",
                True, tuple(sources),
            ),
            "frozen_cutoff": _Check(
                "passed" if cutoffs_present else "failed", cutoffs_present,
                ("manifest_batch_cutoff",),
            ),
            "validity_window": _Check(
                "passed" if valid else "failed", True, ("manifest_order_validity",),
            ),
            "timing_constraints": _Check(
                "passed" if no_violation else "failed", True, ("persisted_reason_codes",),
            ),
        }
    if component == "feasibility_and_costs":
        if not executions:
            return {}
        costs_present = all(
            row[field] is not None for row in executions
            for field in ("commission", "stamp_duty", "fees", "slippage")
        )
        quantities_valid = all(
            row["filled_quantity"] is not None
            and abs(Decimal(str(row["filled_quantity"]))) >= ZERO
            and (
                row["requested_quantity"] is None
                or abs(Decimal(str(row["filled_quantity"])))
                <= abs(Decimal(str(row["requested_quantity"])))
            )
            for row in executions
        )
        constraints_ok = not _subcheck_has_violation(
            component, "market_constraints", reasons
        )
        return {
            "execution_status": _Check("passed", True, ("comparison_events",)),
            "recorded_costs": _Check(
                "passed" if costs_present else "failed", costs_present,
                ("comparison_event_costs",),
            ),
            "quantity_feasibility": _Check(
                "passed" if quantities_valid else "failed", True,
                ("comparison_event_quantities",),
            ),
            "market_constraints": _Check(
                "passed" if constraints_ok else "failed", True,
                ("persisted_reason_codes",),
            ),
        }
    if component == "debt_and_cash_flow":
        related = [
            row for row in events
            if row["source_type"] == "cash_event" or "financing" in str(row["action"])
        ]
        if not related:
            return {}
        return {
            name: _Check(
                "failed" if _subcheck_has_violation(component, name, reasons) else "passed",
                True,
                ("cash_and_financing_events",),
            )
            for name, _ in _SUBCHECKS[component]
        }
    return {}


def _score_discipline(
    config: ScoringConfig,
    track: str,
    plans: Sequence[tuple[str, Mapping[str, object] | None]],
    orders: Sequence[Mapping[str, object]],
    evidence: Sequence[Mapping[str, object]],
    events: Sequence[sqlite3.Row],
    calendar: Sequence[str],
    manifest_available: bool,
    manifest_reasons: Sequence[str],
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, dict[str, object], tuple[str, ...]]:
    reasons = _reason_codes(events, orders)
    sections: dict[str, dict[str, object]] = {}
    raw_totals: dict[str, Decimal] = {}
    evidence_present = 0
    evidence_total = 0
    unavailable: list[str] = []
    for section, keys in _SECTION_KEYS.items():
        weights = getattr(config, section)
        section_components: dict[str, object] = {}
        total = ZERO
        for component in keys:
            explicit = _evidence_subchecks(component, evidence)
            derived = _derived_subchecks(
                component, plans, orders, events, reasons, calendar
            )
            subchecks: dict[str, object] = {}
            available_checks = 0
            passed_checks = 0
            component_present = 0
            for name, mandatory in _SUBCHECKS[component]:
                check = explicit.get(name) or derived.get(name)
                if _subcheck_has_violation(component, name, reasons):
                    sources = () if check is None else check.sources
                    check = _Check(
                        "failed", True,
                        tuple(dict.fromkeys((*sources, "reason_code_violation"))),
                    )
                if check is None:
                    check = _Check(
                        "failed" if mandatory else "unavailable", False,
                        ("missing_mandatory_evidence" if mandatory else "optional_evidence_unavailable",),
                    )
                available = mandatory or check.status != "unavailable"
                if available:
                    available_checks += 1
                    evidence_total += 1
                    component_present += int(check.evidence_present)
                    evidence_present += int(check.evidence_present)
                    passed_checks += int(check.status == "passed")
                if not check.evidence_present or check.status == "unavailable":
                    unavailable.append(f"{component}.{name}")
                subchecks[name] = {
                    "status": check.status,
                    "mandatory": mandatory,
                    "available": available,
                    "evidence_present": check.evidence_present,
                    "sources": check.sources,
                }
            score = (
                ZERO if available_checks == 0
                else weights[component] * Decimal(passed_checks) / Decimal(available_checks)
            )
            if not manifest_available:
                score = ZERO
            total += score
            if not manifest_available:
                status = "unavailable"
            elif available_checks == 0:
                status = "unavailable"
            elif passed_checks == available_checks:
                status = "passed"
            elif passed_checks == 0:
                status = "failed"
            else:
                status = "partial"
            section_components[component] = {
                "weight": weights[component],
                "score": score,
                "status": status,
                "evidence_present": component_present == available_checks and available_checks > 0,
                "available_checks": available_checks,
                "passed_checks": passed_checks,
                "subchecks": subchecks,
                "sources": tuple(dict.fromkeys(
                    source for item in subchecks.values() for source in item["sources"]
                )),
            }
        sections[section] = section_components
        raw_totals[section] = total
    process = raw_totals["process"]
    risk = raw_totals["risk"]
    execution = raw_totals["execution"]
    applied_caps: list[str] = []
    if not any(
        _batch_verified(batch) and str(batch.get("intent_source")) in _PRETRADE_SOURCES
        for _, batch in plans if batch is not None
    ):
        process = min(process, config.caps["missing_pretrade_card_process"])
        applied_caps.append("missing_pretrade_card_process")
    total = process + risk + execution
    financing_red = _contains_reason(reasons, ("account_red_financing",)) or (
        _contains_reason(reasons, ("account_red",))
        and any("financing" in str(row["action"]) for row in events)
    )
    any_red = any(_is_red_reason(reason) for reason in reasons)
    if financing_red:
        total = min(total, config.caps["account_red_financing_total"])
        applied_caps.append("account_red_financing_total")
    if any_red:
        total = min(total, config.caps["any_red_violation_total"])
        applied_caps.append("any_red_violation_total")
    daily_plan_complete = _plan_covers_calendar(plans, calendar)
    if not daily_plan_complete:
        total = min(total, config.caps["incomplete_daily_plan_total"])
        applied_caps.append("incomplete_daily_plan_total")
    completeness = (
        ZERO if evidence_total == 0 else Decimal(evidence_present) / Decimal(evidence_total)
    )
    components: dict[str, object] = {
        **sections,
        "discipline_available": manifest_available,
        "raw_totals": raw_totals,
        "capped_totals": {"process": process, "risk": risk, "execution": execution, "total": total},
        "applied_caps": tuple(applied_caps),
        "daily_plan_complete": daily_plan_complete,
        "reason_codes": reasons,
        "evidence": {"present": evidence_present, "total": evidence_total},
        "manifest_reasons": tuple(manifest_reasons),
    }
    unavailable.extend(manifest_reasons)
    return process, risk, execution, total, completeness, components, tuple(sorted(set(unavailable)))


def _daily_rows(
    conn: sqlite3.Connection,
    run_id: str,
    track: str,
    calendar: Sequence[str],
) -> tuple[list[sqlite3.Row], tuple[str, ...]]:
    rows = conn.execute(
        "SELECT * FROM comparison_daily_portfolios WHERE run_id = ? AND track = ? ORDER BY trade_date",
        (run_id, track),
    ).fetchall()
    by_date = {str(row["trade_date"]): row for row in rows}
    missing: list[str] = []
    ordered: list[sqlite3.Row] = []
    for day in calendar:
        row = by_date.get(day)
        if row is None:
            missing.append(f"daily_nav_missing:{day}")
            continue
        ordered.append(row)
        if not row["complete"] or row["net_asset"] is None or row["external_flow"] is None:
            missing.append(f"daily_nav_incomplete:{day}")
            missing.extend(_json_list(row["missing_data_json"]))
    if len(rows) != len(calendar):
        missing.append("calendar_mismatch")
    return ordered, tuple(sorted(set(missing)))


def _event_decimal(row: sqlite3.Row, field: str) -> Decimal:
    value = row[field]
    return ZERO if value is None else Decimal(str(value))


def _costs(events: Sequence[sqlite3.Row]) -> dict[str, object]:
    executions = [
        row for row in events
        if row["source_type"] in {"decision_order", "trade"}
        and row["execution_status"] in {"filled", "partial"}
    ]

    def total(field: str, rows: Sequence[sqlite3.Row]) -> Decimal | None:
        if any(row[field] is None for row in rows):
            return None
        return sum((abs(Decimal(str(row[field]))) for row in rows), start=ZERO)

    commission = total("commission", executions)
    stamp = total("stamp_duty", executions)
    fees = total("fees", executions)
    slippage = total("slippage", executions)
    interest_rows = [row for row in events if row["action"] == "financing_interest"]
    financing = total("gross_amount", interest_rows)
    return {
        "costs_available": None not in (commission, stamp, fees, slippage, financing),
        "commission": commission,
        "stamp_duty": stamp,
        "fees": fees,
        "slippage": slippage,
        "financing_interest": financing,
    }


def _performance_base(
    conn: sqlite3.Connection,
    run: sqlite3.Row,
    track: str,
    calendar: Sequence[str],
    minimum_closed_trades: int,
) -> dict[str, object]:
    rows, unavailable = _daily_rows(conn, run["run_id"], track, calendar)
    opening = _opening_nav(run)
    if opening is None:
        unavailable = tuple(sorted(set((*unavailable, "opening_nav_unavailable"))))
    if not calendar:
        unavailable = tuple(sorted(set((*unavailable, "explicit_calendar_unavailable"))))
    complete = not unavailable and len(rows) == len(calendar)
    daily = [
        (
            None if row["net_asset"] is None else Decimal(row["net_asset"]),
            None if row["external_flow"] is None else Decimal(row["external_flow"]),
        )
        for row in rows
    ]
    period_returns = _period_returns(opening, daily) if complete else None
    twr = time_weighted_return(opening, daily) if complete else None
    events = _events(conn, run["run_id"], track)
    costs = _costs(events)
    traded_rows = [
        row for row in events
        if row["source_type"] in {"decision_order", "trade"}
        and row["execution_status"] in {"filled", "partial"}
    ]
    traded = None if any(row["gross_amount"] is None for row in traded_rows) else sum(
        (abs(Decimal(str(row["gross_amount"]))) for row in traded_rows), start=ZERO
    )
    nav_values = [opening] if opening is not None else []
    nav_values.extend(ending for ending, _ in daily if ending is not None)
    average_nav = sum(nav_values, start=ZERO) / Decimal(len(nav_values)) if nav_values else ZERO
    closed = [
        row for row in events
        if row["action"] in {"cash_sell", "exit", "reduce", "repayment_sell", "sell", "trim"}
        and row["execution_status"] in {"filled", "partial"}
    ]
    win_rate: Decimal | None = None
    profit_factor: Decimal | None = None
    average_holding_period: Decimal | None = None
    trade_stats_available = False
    holding_period_available = False
    realized: list[Decimal] = []
    holding_days: list[Decimal] = []
    for row in closed:
        try:
            detail = json.loads(row["detail_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        try:
            pnl = Decimal(str(detail["realized_pnl"]))
        except (InvalidOperation, KeyError, TypeError):
            pass
        else:
            if pnl.is_finite():
                realized.append(pnl)
        try:
            days = Decimal(str(detail["holding_days"]))
        except (InvalidOperation, KeyError, TypeError):
            continue
        if days.is_finite() and days >= ZERO:
            holding_days.append(days)
    if len(realized) >= minimum_closed_trades:
        trade_stats_available = True
        wins = sum(1 for value in realized if value > ZERO)
        win_rate = Decimal(wins) / Decimal(len(realized))
        gross_profit = sum((value for value in realized if value > ZERO), start=ZERO)
        gross_loss = abs(sum((value for value in realized if value < ZERO), start=ZERO))
        profit_factor = None if gross_loss == ZERO else gross_profit / gross_loss
    if len(holding_days) >= minimum_closed_trades:
        holding_period_available = True
        average_holding_period = sum(holding_days, start=ZERO) / Decimal(len(holding_days))
    downside = None
    if period_returns is not None and len(period_returns) >= 10:
        downside_values = [float(min(value, ZERO)) for value in period_returns]
        downside = Decimal(str(pstdev(downside_values)))
    ending_nav = daily[-1][0] if complete and daily else None
    external_flows = sum((flow for _, flow in daily if flow is not None), start=ZERO) if complete else None
    return {
        "available": complete,
        "unavailable": unavailable,
        "sample_label": str(run["sample_label"]),
        "calendar": tuple(calendar),
        "time_weighted_return": twr,
        "cumulative_return": twr,
        "ending_net_asset": ending_nav,
        "external_flows": external_flows,
        "maximum_drawdown": None if period_returns is None else maximum_drawdown(period_returns),
        "downside_volatility": downside,
        "turnover": None if average_nav <= ZERO or traded is None else traded / average_nav,
        **costs,
        "closed_trades": len(realized),
        "trade_stats_available": trade_stats_available,
        "holding_period_available": holding_period_available,
        "win_rate": win_rate,
        "profit_factor": profit_factor,
        "average_holding_period": average_holding_period,
        "excess_return_vs_hold": None,
        "excess_return_vs_filtered": None,
    }


def _opening_positions(run: sqlite3.Row) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    payload = _opening_payload(run)
    rows = payload.get("positions")
    quantities: dict[str, Decimal] = {}
    prices: dict[str, Decimal] = {}
    if not isinstance(rows, list):
        return quantities, prices
    for row in rows:
        if not isinstance(row, dict) or row.get("symbol") is None or row.get("quantity") is None:
            continue
        symbol = str(row["symbol"])
        try:
            quantities[symbol] = Decimal(str(row["quantity"]))
            price = row.get("market_price")
            if price is not None:
                prices[symbol] = Decimal(str(price))
        except InvalidOperation:
            continue
    return quantities, prices


def _positions_by_day(
    conn: sqlite3.Connection,
    run_id: str,
    track: str,
    calendar: Sequence[str],
    tolerance: Decimal,
) -> tuple[dict[str, dict[str, Decimal]], dict[str, dict[str, Decimal]], tuple[str, ...]]:
    quantity: dict[str, dict[str, Decimal]] = {day: {} for day in calendar}
    prices: dict[str, dict[str, Decimal]] = {day: {} for day in calendar}
    missing: list[str] = []
    rows = conn.execute(
        "SELECT * FROM comparison_daily_positions WHERE run_id = ? AND track = ? ORDER BY trade_date, symbol",
        (run_id, track),
    ).fetchall()
    for row in rows:
        day = str(row["trade_date"])
        if day not in quantity:
            missing.append(f"position_calendar_mismatch:{day}")
            continue
        symbol = str(row["symbol"])
        quantity[day][symbol] = Decimal(row["quantity"])
        if not row["complete"] or row["market_price"] is None:
            missing.append(f"daily_position_incomplete:{day}:{symbol}")
        else:
            prices[day][symbol] = Decimal(row["market_price"])
    portfolios = {
        str(row["trade_date"]): row
        for row in conn.execute(
            "SELECT trade_date, market_value FROM comparison_daily_portfolios "
            "WHERE run_id = ? AND track = ?",
            (run_id, track),
        )
    }
    position_values: dict[str, Decimal] = {day: ZERO for day in calendar}
    for row in rows:
        if row["market_value"] is not None and str(row["trade_date"]) in position_values:
            position_values[str(row["trade_date"])] += Decimal(row["market_value"])
    for day in calendar:
        portfolio = portfolios.get(day)
        if (
            portfolio is not None
            and portfolio["market_value"] is not None
            and abs(Decimal(portfolio["market_value"]) - position_values[day]) > tolerance
        ):
            missing.append(f"daily_position_reconciliation_missing:{track}:{day}")
    return quantity, prices, tuple(sorted(set(missing)))


def _frozen_price_bar(
    manifest: Mapping[str, object],
    symbol: str,
    day: str,
) -> tuple[Decimal, Decimal, Decimal | None] | None:
    bars = manifest.get("price_bars")
    adjustments = manifest.get("price_adjustments")
    if not isinstance(bars, dict) or not isinstance(adjustments, dict):
        return None
    day_bars = bars.get(day)
    row = day_bars.get(symbol) if isinstance(day_bars, dict) else None
    if (
        not isinstance(row, dict)
        or row.get("adjustment") != adjustments.get(symbol)
        or row.get("open") is None
        or row.get("close") is None
    ):
        return None
    try:
        open_price = Decimal(str(row["open"]))
        close_price = Decimal(str(row["close"]))
        previous = row.get("previous_close")
        previous_close = None if previous is None else Decimal(str(previous))
    except InvalidOperation:
        return None
    if (
        not open_price.is_finite()
        or not close_price.is_finite()
        or (previous_close is not None and not previous_close.is_finite())
    ):
        return None
    return open_price, close_price, previous_close


def _benchmark_return(
    manifest: Mapping[str, object],
    day: str,
    *,
    carried: bool = False,
) -> Decimal | None:
    symbols = manifest.get("benchmark_symbols")
    if not isinstance(symbols, list) or not symbols:
        return None
    values: list[Decimal] = []
    for symbol in symbols:
        if not isinstance(symbol, str):
            return None
        bar = _frozen_price_bar(manifest, symbol, day)
        start = None if bar is None else (bar[2] if carried else bar[0])
        if bar is None or start is None or start <= ZERO:
            return None
        values.append(bar[1] / start - ONE)
    return sum(values, start=ZERO) / Decimal(len(values))


def _attribution(
    conn: sqlite3.Connection,
    run: sqlite3.Row,
    track: str,
    calendar: Sequence[str],
    performance: Mapping[str, Mapping[str, object]],
    manifest: Mapping[str, object] | None,
    manifest_reasons: Sequence[str],
) -> dict[str, object]:
    names = (
        "opening_holding_return", "source_sale_timing", "target_buy_timing",
        "position_size", "security_selection", "financing_and_cash_drag",
        "explicit_costs",
    )
    components = {name: ZERO for name in names}
    tolerance = (
        None if manifest is None
        else Decimal(str(manifest["attribution_tolerance_cny"]))
    )
    if track == "hold":
        return {
            "available": False,
            "complete": False,
            "components": components,
            "residual": ZERO,
            "active_excess_pnl": ZERO,
            "tolerance_cny": tolerance,
            "unavailable": tuple(sorted(set(("benchmark_track", *manifest_reasons)))),
        }
    track_perf = performance[track]
    hold_perf = performance["hold"]
    unavailable: list[str] = []
    if not track_perf["available"] or not hold_perf["available"]:
        unavailable.append("performance_unavailable")
    opening_nav = _opening_nav(run)
    track_end = track_perf["ending_net_asset"]
    hold_end = hold_perf["ending_net_asset"]
    track_flow = track_perf["external_flows"]
    hold_flow = hold_perf["external_flows"]
    active_excess = None
    if None not in (opening_nav, track_end, hold_end, track_flow, hold_flow):
        active_excess = (track_end - opening_nav - track_flow) - (hold_end - opening_nav - hold_flow)
    else:
        unavailable.append("active_excess_pnl_unavailable")
    if manifest is None or tolerance is None:
        unavailable.extend(manifest_reasons or ("scoring_manifest_missing",))
        unavailable_tuple = tuple(sorted(set(unavailable)))
        return {
            "available": active_excess is not None,
            "complete": False,
            "components": components,
            "residual": active_excess,
            "active_excess_pnl": active_excess,
            "tolerance_cny": None,
            "unavailable": unavailable_tuple,
        }
    opening_quantity, _ = _opening_positions(run)
    track_quantity, track_prices, track_missing = _positions_by_day(
        conn, run["run_id"], track, calendar, tolerance
    )
    hold_quantity, hold_prices, hold_missing = _positions_by_day(
        conn, run["run_id"], "hold", calendar, tolerance
    )
    unavailable.extend(track_missing)
    unavailable.extend(hold_missing)
    previous_track = dict(opening_quantity)
    previous_hold = dict(opening_quantity)
    for day in calendar:
        current_track = track_quantity.get(day, {})
        current_hold = hold_quantity.get(day, {})
        symbols = set(previous_track) | set(previous_hold) | set(current_track) | set(current_hold)
        open_benchmark = _benchmark_return(manifest, day)
        carried_benchmark = _benchmark_return(manifest, day, carried=True)
        for symbol in symbols:
            marked = track_prices.get(day, {}).get(symbol) or hold_prices.get(day, {}).get(symbol)
            bar = _frozen_price_bar(manifest, symbol, day)
            if bar is None:
                unavailable.append(f"attribution_price_missing:{day}:{symbol}")
                continue
            open_price, close_price, previous_close = bar
            if marked is not None and marked != close_price:
                unavailable.append(f"frozen_bar_daily_mark_mismatch:{day}:{symbol}")
            previous_track_quantity = previous_track.get(symbol, ZERO)
            previous_hold_quantity = previous_hold.get(symbol, ZERO)
            track_quantity_now = current_track.get(symbol, ZERO)
            hold_quantity_now = current_hold.get(symbol, ZERO)
            previous_difference = previous_track_quantity - previous_hold_quantity
            current_difference = track_quantity_now - hold_quantity_now
            difference_change = current_difference - previous_difference
            opening_symbol = symbol in opening_quantity
            if previous_close is None and previous_difference != ZERO:
                unavailable.append(f"previous_close_missing:{day}:{symbol}")
            elif previous_close is not None:
                carried_pnl = previous_difference * (close_price - previous_close)
                if opening_symbol:
                    if previous_difference < ZERO:
                        components["source_sale_timing"] += carried_pnl
                    elif previous_difference > ZERO:
                        components["position_size"] += carried_pnl
                elif previous_difference != ZERO:
                    if carried_benchmark is None:
                        unavailable.append(f"benchmark_previous_return_missing:{day}")
                    else:
                        exposure = previous_difference * previous_close
                        symbol_return = close_price / previous_close - ONE
                        components["target_buy_timing"] += exposure * carried_benchmark
                        components["security_selection"] += exposure * (
                            symbol_return - carried_benchmark
                        )
            if not opening_symbol and difference_change != ZERO:
                if open_benchmark is None:
                    unavailable.append(f"benchmark_return_missing:{day}")
                elif open_price <= ZERO:
                    unavailable.append(f"open_price_invalid:{day}:{symbol}")
                else:
                    exposure = difference_change * open_price
                    symbol_return = close_price / open_price - ONE
                    components["target_buy_timing"] += exposure * open_benchmark
                    components["security_selection"] += exposure * (
                        symbol_return - open_benchmark
                    )
            elif difference_change < ZERO:
                components["source_sale_timing"] += difference_change * (close_price - open_price)
            elif difference_change > ZERO:
                components["position_size"] += difference_change * (close_price - open_price)
        previous_track = dict(current_track)
        previous_hold = dict(current_hold)
    track_events = _events(conn, run["run_id"], track)
    hold_events = _events(conn, run["run_id"], "hold")
    track_costs = _costs(track_events)
    hold_costs = _costs(hold_events)
    if not track_costs["costs_available"] or not hold_costs["costs_available"]:
        unavailable.append("attribution_costs_unavailable")
    else:
        components["financing_and_cash_drag"] = -track_costs["financing_interest"] + hold_costs["financing_interest"]
        components["explicit_costs"] = -(
            track_costs["commission"] + track_costs["stamp_duty"] + track_costs["slippage"]
            - hold_costs["commission"] - hold_costs["stamp_duty"] - hold_costs["slippage"]
        )
    attribution_quantum = Decimal("0.000000000001")
    components = {
        name: value.quantize(attribution_quantum)
        for name, value in components.items()
    }
    explained = sum(components.values(), start=ZERO)
    residual = ZERO if active_excess is None else active_excess - explained
    if active_excess is not None and abs(residual) > tolerance:
        unavailable.append("attribution_residual_out_of_tolerance")
    unavailable_tuple = tuple(sorted(set(unavailable)))
    complete = active_excess is not None and not unavailable_tuple
    return {
        "available": active_excess is not None,
        "complete": complete,
        "components": components,
        "residual": residual,
        "active_excess_pnl": active_excess,
        "tolerance_cny": tolerance,
        "unavailable": unavailable_tuple,
    }


def _json_safe(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(child) for child in value]
    return value


_DECIMAL_JSON_KEYS = frozenset((
    "active_excess_pnl", "average_holding_period", "commission", "cumulative_return",
    "downside_volatility", "ending_net_asset", "evidence_completeness", "execution_score",
    "external_flows", "fees", "financing_interest", "maximum_drawdown", "process_score",
    "excess_return_vs_filtered", "excess_return_vs_hold", "profit_factor", "residual",
    "risk_score", "score", "slippage", "stamp_duty", "time_weighted_return",
    "tolerance_cny", "total", "total_score", "turnover", "weight", "win_rate",
))


def _restore_json(value: object, key: str | None = None, parent: str | None = None) -> object:
    if isinstance(value, dict):
        return {name: _restore_json(child, name, key) for name, child in value.items()}
    if isinstance(value, list):
        return tuple(_restore_json(child, key, parent) for child in value)
    decimal_total = parent in {"raw_totals", "capped_totals"} and key in {
        "process", "risk", "execution", "total",
    }
    if (key in _DECIMAL_JSON_KEYS or decimal_total) and isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation:
            return value
    if key in {
        "opening_holding_return", "source_sale_timing", "target_buy_timing", "position_size",
        "security_selection", "financing_and_cash_drag", "explicit_costs",
    } and isinstance(value, str):
        return Decimal(value)
    return value


def _load_scorecards(
    conn: sqlite3.Connection,
    run_id: str,
    scoring_sha256: str,
) -> Mapping[str, Scorecard] | None:
    rows = conn.execute(
        "SELECT * FROM weekly_scorecards WHERE run_id = ? AND scoring_sha256 = ? ORDER BY track",
        (run_id, scoring_sha256),
    ).fetchall()
    if not rows:
        return None
    if len(rows) != len(TRACKS) or {row["track"] for row in rows} != set(TRACKS):
        raise ValueError("partial immutable scorecard set")
    result: dict[str, Scorecard] = {}
    for row in rows:
        components = _restore_json(json.loads(row["component_json"]))
        performance = _restore_json(json.loads(row["performance_json"]))
        result[row["track"]] = Scorecard(
            scorecard_id=row["scorecard_id"],
            track=row["track"],
            process_score=None if row["process_score"] is None else Decimal(row["process_score"]),
            risk_score=None if row["risk_score"] is None else Decimal(row["risk_score"]),
            execution_score=None if row["execution_score"] is None else Decimal(row["execution_score"]),
            total_score=None if row["total_score"] is None else Decimal(row["total_score"]),
            evidence_completeness=Decimal(row["evidence_completeness"]),
            comparable=bool(row["comparable"]),
            components=MappingProxyType(components),
            unavailable=tuple(json.loads(row["unavailable_json"])),
            performance=MappingProxyType(performance),
        )
    return MappingProxyType(result)


def score_week(
    conn: sqlite3.Connection,
    run_id: str,
    scoring_config_path: Path,
) -> Mapping[str, Scorecard]:
    with exclusive_lock(_database_lock_path(conn), 5):
        config = load_scoring_config(scoring_config_path)
        conn.execute("BEGIN IMMEDIATE")
        try:
            run = _run(conn, run_id)
            manifest, manifest_reasons = _scoring_manifest(conn, run)
            stored = _load_scorecards(conn, run_id, config.scoring_sha256)
            if stored is not None:
                if manifest is None:
                    raise ValueError(
                        "cached scorecard manifest integrity failure: "
                        + ", ".join(manifest_reasons)
                    )
                conn.commit()
                return stored
            calendar = (
                tuple(manifest["trading_dates"])
                if manifest is not None
                else ()
            )
            performance: dict[str, dict[str, object]] = {
                track: _performance_base(
                    conn, run, track, calendar, config.minimum_closed_trades_for_trade_stats
                )
                for track in TRACKS
            }
            hold_return = performance["hold"]["time_weighted_return"]
            filtered_return = performance["filtered"]["time_weighted_return"]
            for track in TRACKS:
                value = performance[track]["time_weighted_return"]
                if value is not None and hold_return is not None:
                    performance[track]["excess_return_vs_hold"] = value - hold_return
                if value is not None and filtered_return is not None:
                    performance[track]["excess_return_vs_filtered"] = value - filtered_return
            for track in TRACKS:
                performance[track]["attribution"] = _attribution(
                    conn, run, track, calendar, performance, manifest, manifest_reasons
                )
                performance[track]["performance_available"] = performance[track]["available"]
                performance[track]["attribution_available"] = performance[track]["attribution"]["complete"]
            scored: dict[str, tuple[Decimal, Decimal, Decimal, Decimal, Decimal, dict[str, object], tuple[str, ...]]] = {}
            for track in _SCORE_TRACKS:
                plans = _plan_entries(manifest, track, calendar)
                orders = _manifest_orders(plans)
                evidence = _manifest_evidence(plans)
                scored[track] = _score_discipline(
                    config, track, plans, orders, evidence,
                    _events(conn, run_id, track), calendar,
                    manifest is not None, manifest_reasons,
                )
            comparable = all(
                scored[track][5]["discipline_available"]
                and scored[track][4] >= config.evidence_completeness_min
                for track in ("actual", "shadow")
            )
            week_start = str(
                manifest.get("week_start", run["date_from"])
                if manifest is not None else run["date_from"]
            )
            report_version = f"scoring-v{config.version}-{config.scoring_sha256[:12]}"
            created_at = _utc_now()
            cards: dict[str, Scorecard] = {}
            for track in TRACKS:
                scorecard_id = stable_id("scorecard", run_id, track, config.scoring_sha256)
                if track in _SCORE_TRACKS:
                    process, risk, execution, total, completeness, components, unavailable = scored[track]
                    track_comparable = comparable
                else:
                    process = risk = execution = total = None
                    completeness = ZERO
                    components = {
                        "discipline_available": False,
                        "applied_caps": (),
                        "performance_available": performance[track]["available"],
                        "attribution_complete": performance[track]["attribution"]["complete"],
                    }
                    unavailable = ("discipline_not_scored",)
                    track_comparable = False
                conn.execute(
                    "INSERT INTO weekly_scorecards(scorecard_id, run_id, track, week_start, "
                    "process_score, risk_score, execution_score, total_score, evidence_completeness, "
                    "comparable, component_json, unavailable_json, performance_json, scoring_sha256, "
                    "report_version, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        scorecard_id, run_id, track, week_start,
                        None if process is None else str(process),
                        None if risk is None else str(risk),
                        None if execution is None else str(execution),
                        None if total is None else str(total),
                        str(completeness), int(track_comparable),
                        _canonical_json(_json_safe(components)),
                        _canonical_json(unavailable),
                        _canonical_json(_json_safe(performance[track])),
                        config.scoring_sha256, report_version, created_at,
                    ),
                )
                cards[track] = Scorecard(
                    scorecard_id=scorecard_id,
                    track=track,
                    process_score=process,
                    risk_score=risk,
                    execution_score=execution,
                    total_score=total,
                    evidence_completeness=completeness,
                    comparable=track_comparable,
                    components=MappingProxyType(components),
                    unavailable=unavailable,
                    performance=MappingProxyType(performance[track]),
                )
            conn.commit()
            return MappingProxyType(cards)
        except Exception:
            conn.rollback()
            raise
