from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Sequence

from .ids import stable_id
from .locks import exclusive_lock
from .risk import Rules
from .scoring import _manifest_structure_valid


HORIZONS = (5, 10, 20)
SAFETY_REASONS = frozenset(
    {
        "account_red_financing_buy",
        "single_stock_hard_limit",
        "industry_hard_limit",
        "industry_chain_hard_limit",
        "profit_driver_absolute_limit",
    }
)
_REASON_ALIASES = {
    "single_stock_limit": "single_stock_hard_limit",
    "industry_limit": "industry_hard_limit",
    "industry_chain_limit": "industry_chain_hard_limit",
}
_SAFETY_FIELDS = {
    "account_red_financing_buy": frozenset(
        {"cash_red_min", "stock_to_nav_red_max"}
    ),
    "single_stock_hard_limit": frozenset({"single_stock_active_limit"}),
    "industry_hard_limit": frozenset({"industry_active_limit"}),
    "industry_chain_hard_limit": frozenset({"industry_chain_active_limit"}),
    "profit_driver_absolute_limit": frozenset(
        {"profit_driver_absolute_limit"}
    ),
}
_UPPER_LIMIT_FIELDS = frozenset(
    {
        "single_stock_active_limit",
        "industry_active_limit",
        "industry_chain_active_limit",
        "profit_driver_active_limit",
        "profit_driver_absolute_limit",
        "stock_to_nav_red_max",
    }
)
_LOWER_LIMIT_FIELDS = frozenset({"cash_target_min", "cash_red_min"})
_BUY_ACTIONS = frozenset({"add", "buy", "cash_buy", "financing_buy"})
_OBSERVABLE_REASON_FAMILIES = SAFETY_REASONS | frozenset(
    {
        "actual_vs_shadow_underperformance",
        "account_gate_not_green",
        "account_red",
        "account_red_buy",
        "account_red_financing",
        "account_red_posttrade",
        "account_red_pretrade",
        "board_lot_violation",
        "cash_below_target",
        "cash_flow_unverified",
        "cash_red",
        "cash_target_breach",
        "classification_unverified",
        "classification_gate_not_passing",
        "closing_account_reconciliation_mismatch",
        "closing_position_evidence_missing",
        "closing_position_reconciliation_mismatch",
        "closing_position_unverified",
        "closing_snapshot_missing_or_unverified",
        "crowding_red",
        "debt_priority_violation",
        "decision_evidence_missing",
        "decision_evidence_not_on_time",
        "decision_unverified",
        "drawdown_response_red",
        "drawdown_violation",
        "execution_derived_intent_limitation",
        "external_flow_misclassified",
        "fee_unverified",
        "fomo",
        "fomo_red",
        "late_packet",
        "late_entry",
        "leverage_red",
        "logic_unverified",
        "market_gate_not_passing",
        "market_red",
        "missing_gate",
        "missing_logic",
        "missing_logic_invalidation",
        "missing_max_open_gap",
        "missing_max_open_gap_pct",
        "missing_max_weight",
        "missing_risk_budget",
        "missing_risk_budget_r",
        "missing_stress_stop",
        "missing_stress_stop_price",
        "missing_target_weight",
        "negative_cash",
        "no_pretrade_plan",
        "nonpositive_nav",
        "open_risk_red",
        "order_expired",
        "permission_blocked",
        "plan_deviation",
        "poor_entry",
        "position_limit",
        "price_unverified",
        "profit_driver_limit",
        "retrospective_thesis",
        "revenge",
        "same_day_rotation",
        "sector_gate_not_passing",
        "sell_strong_buy_weak",
        "slippage_unverified",
        "stock_gate_not_passing",
        "stock_leverage_red",
        "stock_to_nav_red",
        "stress_red",
        "t1_violation",
        "timing_violation",
        "trade_risk_limit",
        "type_limit",
        "unauthorized_action",
        "valuation_unverified",
    }
)
_LOCK_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class EvolutionResult:
    observations_created: int
    candidates_created: int
    testing_updated: int
    mature_samples: int
    pending_samples: int
    recommendations: tuple[Mapping[str, object], ...]


@dataclass(frozen=True)
class _Occurrence:
    rule_key: str
    reason_code: str
    reason_family: str
    trade_type: str
    run_id: str
    event_id: str
    source_type: str
    source_id: str | None
    provenance_key: str
    scorecard_id: str
    scoring_sha256: str
    scorecard_week: str
    event_date: str
    run_date_to: str
    rule_id: str
    sample_label: str
    comparable: bool
    safety: bool
    trade_sample: Mapping[str, object] | None
    old_rule: Mapping[str, object]
    proposed_rule: Mapping[str, object]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _today() -> date:
    return date.today()


def _database_lock_path(conn: sqlite3.Connection) -> Path:
    rows = conn.execute("PRAGMA database_list").fetchall()
    main = next((row for row in rows if row[1] == "main"), None)
    if main is None or not main[2]:
        raise ValueError("rule evolution requires a file-backed database for process locking")
    database_path = Path(main[2]).expanduser().resolve()
    return database_path.with_name(f"{database_path.name}.lock")


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )


def _parse_date(value: object, field: str) -> str:
    raw = str(value or "").strip()
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        raise ValueError(f"{field} must be an ISO date") from None


def _nonempty(value: str, field: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise ValueError(f"{field} must be nonempty")
    return normalized


def _json_object(value: object) -> dict[str, object]:
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_strings(value: object) -> tuple[str, ...]:
    try:
        parsed = json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(item.strip() for item in parsed if isinstance(item, str) and item.strip())


def _decimal(value: object, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be numeric")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be numeric") from None
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    return result


def _reason_family(reason_code: str, trade_type: str) -> str:
    family = reason_code.strip().casefold().split(":", 1)[0]
    family = re.sub(r"[^a-z0-9_]+", "_", family).strip("_")
    family = _REASON_ALIASES.get(family, family)
    if family in {
        "account_red",
        "account_red_pretrade",
        "account_red_posttrade",
    } and trade_type == "financing_buy":
        return "account_red_financing_buy"
    return family


def _trade_type(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    detail: Mapping[str, object],
) -> str:
    explicit = detail.get("trade_type")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().casefold()
    if event["source_type"] == "decision_order" and event["source_id"] is not None:
        row = conn.execute(
            "SELECT trade_type FROM decision_orders WHERE decision_id = ?",
            (event["source_id"],),
        ).fetchone()
        if row is not None:
            return str(row["trade_type"]).strip().casefold()
    if event["source_type"] == "trade" and event["source_id"] is not None:
        row = conn.execute(
            "SELECT business_type FROM trades WHERE trade_id = ?",
            (event["source_id"],),
        ).fetchone()
        if row is not None:
            return str(row["business_type"]).strip().casefold()
    return str(event["action"]).strip().casefold() or "unknown"


def _decision_order_verified(conn: sqlite3.Connection, decision_id: str) -> bool:
    row = conn.execute(
        "SELECT decision.verification_status, decision.evidence_snapshot_ids_json, "
        "batch.verification_status AS batch_verification "
        "FROM decision_orders AS decision JOIN decision_batches AS batch "
        "ON batch.batch_id = decision.batch_id WHERE decision.decision_id = ?",
        (decision_id,),
    ).fetchone()
    if row is None or row["verification_status"] != "verified" or row["batch_verification"] != "verified":
        return False
    evidence_ids = _json_strings(row["evidence_snapshot_ids_json"])
    if not evidence_ids:
        return True
    placeholders = ",".join("?" for _ in evidence_ids)
    evidence = conn.execute(
        f"SELECT snapshot_id, verification_status FROM decision_snapshots "
        f"WHERE snapshot_id IN ({placeholders})",
        evidence_ids,
    ).fetchall()
    return len(evidence) == len(set(evidence_ids)) and all(
        item["verification_status"] == "verified" for item in evidence
    )


def _event_verified(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    detail: Mapping[str, object],
    reasons: Sequence[str],
) -> bool:
    if any(
        token in reason.casefold()
        for reason in reasons
        for token in ("unverified", "evidence_missing", "unknown_evidence")
    ):
        return False
    explicit = detail.get("evidence_verified")
    if isinstance(explicit, bool):
        return explicit
    status = detail.get("verification_status")
    if isinstance(status, str):
        return status.strip().casefold() == "verified"
    source_id = event["source_id"]
    if event["source_type"] == "decision_order" and source_id is not None:
        return _decision_order_verified(conn, str(source_id))
    if event["source_type"] == "trade" and source_id is not None:
        return conn.execute(
            "SELECT 1 FROM trades WHERE trade_id = ?", (source_id,)
        ).fetchone() is not None
    return False


def _comparison_claim(reason: str, detail: Mapping[str, object]) -> bool:
    claim_type = str(detail.get("claim_type") or "").strip().casefold()
    if claim_type in {"actual_vs_shadow", "shadow_vs_actual", "comparison"}:
        return True
    normalized = reason.casefold()
    return "actual_vs_shadow" in normalized or "shadow_vs_actual" in normalized


def _manifest_for_event(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
) -> tuple[Mapping[str, object] | None, str | None, str | None]:
    rows = conn.execute(
        "SELECT source_id, detail_json FROM comparison_events WHERE run_id = ? "
        "AND source_type = 'scoring_manifest' ORDER BY track, sequence_no",
        (event["run_id"],),
    ).fetchall()
    if len(rows) != 1:
        return None, None, "scoring_manifest_missing_or_ambiguous"
    manifest = _json_object(rows[0]["detail_json"])
    if manifest.get("input_sha256") != event["input_sha256"]:
        return None, None, "scoring_manifest_input_mismatch"
    hash_payload = dict(manifest)
    hash_payload.pop("input_sha256", None)
    expected = hashlib.sha256(_canonical_json(hash_payload).encode("utf-8")).hexdigest()
    if rows[0]["source_id"] != expected:
        return None, None, "scoring_manifest_hash_mismatch"
    if type(manifest.get("manifest_version")) is not int or manifest.get("manifest_version") != 2:
        return None, None, "scoring_manifest_version_unsupported"
    if not _manifest_structure_valid(manifest):
        return None, None, "scoring_manifest_structure_invalid"
    return manifest, expected, None


def _missing_trade_sample(event_id: str, reason: str) -> Mapping[str, object]:
    return MappingProxyType(
        {
            "event_id": event_id,
            "status": "missing",
            "adjustment": None,
            "unavailable_reason": reason,
            "horizons": {
                str(horizon): {"status": "missing", "return": None}
                for horizon in HORIZONS
            },
        }
    )


def _bar_evidence(
    symbol: str,
    adjustment: str,
    trade_date: str,
    close: Decimal,
) -> dict[str, str]:
    payload = {
        "symbol": symbol,
        "adjustment": adjustment,
        "trade_date": trade_date,
        "close": str(close),
    }
    return {
        **payload,
        "bar_sha256": hashlib.sha256(
            _canonical_json(payload).encode("utf-8")
        ).hexdigest(),
    }


def _frozen_event_studies(
    conn: sqlite3.Connection,
) -> dict[str, tuple[Mapping[str, object], ...]]:
    grouped: dict[str, list[Mapping[str, object]]] = {}
    for row in conn.execute(
        "SELECT trigger_evidence_json FROM rule_experiments "
        "ORDER BY created_at, experiment_id"
    ):
        trigger = _json_object(row["trigger_evidence_json"])
        for bucket in ("forward", "in_sample"):
            evidence = trigger.get(bucket)
            if not isinstance(evidence, list):
                continue
            for item in evidence:
                if not isinstance(item, dict):
                    continue
                key = item.get("provenance_key")
                sample = item.get("event_study")
                if not isinstance(key, str) or not isinstance(sample, dict):
                    continue
                horizons = sample.get("horizons")
                if not isinstance(horizons, dict):
                    continue
                if any(
                    isinstance(horizons.get(str(horizon)), dict)
                    and horizons[str(horizon)].get("status") == "mature"
                    for horizon in HORIZONS
                ):
                    grouped.setdefault(key, []).append(sample)
    return {key: tuple(values) for key, values in grouped.items()}


def _event_study_cache_identity(
    *,
    provenance_key: str,
    scoring_sha256: str,
    manifest_sha256: str,
    symbol: str,
    adjustment: str,
    entry_bar: Mapping[str, object],
) -> tuple[str, dict[str, object]]:
    payload = {
        "provenance_key": provenance_key,
        "scoring_sha256": scoring_sha256,
        "manifest_sha256": manifest_sha256,
        "symbol": symbol,
        "adjustment": adjustment,
        "entry_bar_sha256": entry_bar["bar_sha256"],
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest(), payload


def _matching_frozen_sample(
    frozen: Sequence[Mapping[str, object]],
    *,
    event_id: str,
    cache_key: str,
    scoring_sha256: str,
    manifest_sha256: str,
    adjustment: str,
    entry_bar: Mapping[str, object],
) -> tuple[Mapping[str, object] | None, bool]:
    same_event = [item for item in frozen if item.get("event_id") == event_id]
    candidates = same_event or [
        item
        for item in frozen
        if item.get("scoring_sha256") == scoring_sha256
        and item.get("manifest_sha256") == manifest_sha256
    ]
    if not candidates:
        return None, False
    for item in candidates:
        frozen_entry = item.get("entry_bar")
        if (
            item.get("cache_key") == cache_key
            and item.get("scoring_sha256") == scoring_sha256
            and item.get("manifest_sha256") == manifest_sha256
            and item.get("adjustment") == adjustment
            and isinstance(frozen_entry, Mapping)
            and frozen_entry.get("bar_sha256") == entry_bar.get("bar_sha256")
            and frozen_entry.get("close") == entry_bar.get("close")
        ):
            return item, False
    return None, True


def _trade_sample(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    event_id: str,
    through_date: str,
    provenance_key: str,
    scoring_sha256: str,
    frozen: Sequence[Mapping[str, object]],
) -> Mapping[str, object] | None:
    action = str(event["action"]).strip().casefold()
    if action not in _BUY_ACTIONS or event["execution_status"] not in {"filled", "partial"}:
        return None
    if event["symbol"] is None or event["execution_date"] is None or event["fill_price"] is None:
        return None
    entry_date = str(event["execution_date"])
    if entry_date > through_date:
        return None
    symbol = str(event["symbol"])
    manifest, manifest_sha256, unavailable = _manifest_for_event(conn, event)
    if manifest is None:
        return _missing_trade_sample(event_id, str(unavailable))
    adjustments = manifest.get("price_adjustments")
    price_bars = manifest.get("price_bars")
    adjustment = adjustments.get(symbol) if isinstance(adjustments, dict) else None
    day_bars = price_bars.get(entry_date) if isinstance(price_bars, dict) else None
    entry_bar = day_bars.get(symbol) if isinstance(day_bars, dict) else None
    if (
        not isinstance(adjustment, str)
        or not isinstance(entry_bar, dict)
        or entry_bar.get("adjustment") != adjustment
        or entry_bar.get("close") is None
    ):
        return _missing_trade_sample(event_id, "scoring_manifest_symbol_missing")
    try:
        entry_price = _decimal(entry_bar["close"], "manifest.entry_close")
    except ValueError:
        return _missing_trade_sample(event_id, "scoring_manifest_entry_invalid")
    if entry_price <= 0:
        return _missing_trade_sample(event_id, "scoring_manifest_entry_invalid")
    entry_evidence = _bar_evidence(symbol, adjustment, entry_date, entry_price)
    cache_key, _cache_identity = _event_study_cache_identity(
        provenance_key=provenance_key,
        scoring_sha256=scoring_sha256,
        manifest_sha256=str(manifest_sha256),
        symbol=symbol,
        adjustment=adjustment,
        entry_bar=entry_evidence,
    )
    frozen_sample, identity_mismatch = _matching_frozen_sample(
        frozen,
        event_id=event_id,
        cache_key=cache_key,
        scoring_sha256=scoring_sha256,
        manifest_sha256=str(manifest_sha256),
        adjustment=adjustment,
        entry_bar=entry_evidence,
    )
    if identity_mismatch:
        return _missing_trade_sample(event_id, "frozen_event_study_identity_mismatch")
    frozen_horizons = (
        frozen_sample.get("horizons")
        if isinstance(frozen_sample, Mapping)
        else None
    )
    if not isinstance(frozen_horizons, Mapping):
        frozen_horizons = {}
    rows = conn.execute(
        "SELECT trade_date, close FROM market_prices WHERE symbol = ? "
        "AND adjustment = ? AND trade_date >= ? AND trade_date <= ? "
        "ORDER BY trade_date LIMIT 21",
        (symbol, adjustment, entry_date, through_date),
    ).fetchall()
    if not rows or str(rows[0]["trade_date"]) != entry_date:
        return _missing_trade_sample(event_id, "event_study_entry_bar_missing")
    bars_available = len(rows) - 1
    horizons: dict[str, object] = {}
    for horizon in HORIZONS:
        previous = frozen_horizons.get(str(horizon))
        if (
            isinstance(previous, Mapping)
            and previous.get("status") == "mature"
            and isinstance(previous.get("trade_date"), str)
            and str(previous["trade_date"]) <= through_date
        ):
            horizons[str(horizon)] = dict(previous)
            continue
        if bars_available < horizon:
            horizons[str(horizon)] = {"status": "pending", "return": None}
            continue
        close = _decimal(rows[horizon]["close"], "close")
        horizons[str(horizon)] = {
            "status": "mature",
            **_bar_evidence(
                symbol,
                adjustment,
                str(rows[horizon]["trade_date"]),
                close,
            ),
            "return": str(close / entry_price - Decimal("1")),
        }
    statuses = {str(item["status"]) for item in horizons.values()}
    overall = "mature" if statuses == {"mature"} else "pending"
    return MappingProxyType(
        {
            "event_id": event_id,
            "status": overall,
            "scoring_sha256": scoring_sha256,
            "manifest_sha256": manifest_sha256,
            "cache_key": cache_key,
            "adjustment": adjustment,
            "bars_available": bars_available,
            "entry_bar": entry_evidence,
            "horizons": horizons,
        }
    )


def _rule_payload(conn: sqlite3.Connection, rule_id: str) -> dict[str, object]:
    row = conn.execute(
        "SELECT rules_json FROM rule_versions WHERE rule_id = ?", (rule_id,)
    ).fetchone()
    return {} if row is None else _json_object(row["rules_json"])


def _safety_proposal(
    family: str,
    detail: Mapping[str, object],
    persisted_rules: Mapping[str, object],
) -> tuple[Mapping[str, object], Mapping[str, object]]:
    relevant = _SAFETY_FIELDS[family]
    old_rule = {
        key: persisted_rules[key]
        for key in sorted(relevant)
        if key in persisted_rules
    }
    explicit_old = detail.get("old_rule")
    if explicit_old is not None:
        if not isinstance(explicit_old, dict) or explicit_old != old_rule:
            raise ValueError("event old_rule does not match persisted P0 baseline")
    explicit_proposed = detail.get("proposed_rule")
    if explicit_proposed is None:
        proposed_rule = dict(old_rule)
    elif isinstance(explicit_proposed, dict):
        proposed_rule = dict(explicit_proposed)
    else:
        raise ValueError("P0 proposed_rule must be an object")
    if not proposed_rule or not old_rule:
        raise ValueError(f"P0 proposal lacks frozen rule values: {family}")
    unknown = set(proposed_rule) - relevant
    if unknown:
        raise ValueError(
            "P0 proposal may only retain or tighten its hard limit: "
            + ", ".join(sorted(unknown))
        )
    for field, proposed in proposed_rule.items():
        if field not in old_rule:
            raise ValueError(f"P0 proposal lacks old value for {field}")
        old_value = _decimal(old_rule[field], f"old_rule.{field}")
        new_value = _decimal(proposed, f"proposed_rule.{field}")
        relaxed = (
            field in _UPPER_LIMIT_FIELDS and new_value > old_value
        ) or (
            field in _LOWER_LIMIT_FIELDS and new_value < old_value
        )
        if relaxed:
            raise ValueError(f"proposal would relax P0 hard limit: {field}")
    return old_rule, proposed_rule


def _scorecards(
    conn: sqlite3.Connection,
    through_date: str,
    scoring_sha256: str | None,
) -> dict[tuple[str, str], sqlite3.Row]:
    if scoring_sha256 is not None and not scoring_sha256.strip():
        raise ValueError("scoring_sha256 must be nonempty when supplied")
    rows = conn.execute(
        "SELECT scorecard.* FROM weekly_scorecards AS scorecard "
        "JOIN comparison_runs AS run ON run.run_id = scorecard.run_id "
        "WHERE run.date_to <= ? AND run.status IN ('success', 'incomplete') "
        "ORDER BY scorecard.run_id, scorecard.track, scorecard.created_at, "
        "scorecard.scorecard_id",
        (through_date,),
    ).fetchall()
    hashes = sorted({str(row["scoring_sha256"]) for row in rows})
    if scoring_sha256 is None:
        if len(hashes) > 1:
            raise ValueError(
                "ambiguous scoring_sha256 in candidate population: "
                + ", ".join(hashes)
            )
    else:
        rows = [
            row for row in rows
            if str(row["scoring_sha256"]) == scoring_sha256
        ]
    selected: dict[tuple[str, str], sqlite3.Row] = {}
    for row in rows:
        selected.setdefault((str(row["run_id"]), str(row["track"])), row)
    return selected


def _collect_occurrences(
    conn: sqlite3.Connection,
    through_date: str,
    scoring_sha256: str | None,
) -> tuple[_Occurrence, ...]:
    scorecards = _scorecards(conn, through_date, scoring_sha256)
    frozen_samples = _frozen_event_studies(conn)
    rows = conn.execute(
        "SELECT event.*, run.sample_label, run.rule_id, run.date_to AS run_date_to, "
        "run.input_sha256 FROM comparison_events AS event "
        "JOIN comparison_runs AS run ON run.run_id = event.run_id "
        "WHERE run.status IN ('success', 'incomplete') "
        "AND run.date_to <= ? "
        "ORDER BY event.run_id, event.track, event.sequence_no",
        (through_date,),
    ).fetchall()
    occurrences: list[_Occurrence] = []
    for event in rows:
        scorecard = scorecards.get((str(event["run_id"]), str(event["track"])))
        if scorecard is None:
            continue
        reasons = _json_strings(event["reason_codes_json"])
        if not reasons:
            continue
        detail = _json_object(event["detail_json"])
        if not _event_verified(conn, event, detail, reasons):
            continue
        trade_type = _trade_type(conn, event, detail)
        event_id = f"{event['run_id']}:{event['track']}:{event['sequence_no']}"
        event_date = str(
            event["execution_date"] or event["decision_date"] or scorecard["week_start"]
        )
        persisted_rules = _rule_payload(conn, str(event["rule_id"]))
        for reason in reasons:
            if _comparison_claim(reason, detail) and not bool(scorecard["comparable"]):
                continue
            family = _reason_family(reason, trade_type)
            if family not in _OBSERVABLE_REASON_FAMILIES:
                continue
            source_type = str(event["source_type"])
            source_id = None if event["source_id"] is None else str(event["source_id"])
            provenance_key = _canonical_json(
                {
                    "source_type": source_type,
                    "source_id": source_id or event_id,
                    "reason_family": family,
                    "trade_type": trade_type,
                }
            )
            sample = _trade_sample(
                conn,
                event,
                event_id,
                through_date,
                provenance_key,
                str(scorecard["scoring_sha256"]),
                frozen_samples.get(provenance_key, ()),
            )
            safety = family in SAFETY_REASONS
            if safety:
                old_rule, proposed_rule = _safety_proposal(
                    family, detail, persisted_rules
                )
            else:
                old_rule = persisted_rules
                proposed_rule = {
                    "action": "manual_review",
                    "rule_key": f"{family}:{trade_type}",
                }
            occurrences.append(
                _Occurrence(
                    rule_key=f"{family}:{trade_type}",
                    reason_code=reason,
                    reason_family=family,
                    trade_type=trade_type,
                    run_id=str(event["run_id"]),
                    event_id=event_id,
                    source_type=source_type,
                    source_id=source_id,
                    provenance_key=provenance_key,
                    scorecard_id=str(scorecard["scorecard_id"]),
                    scoring_sha256=str(scorecard["scoring_sha256"]),
                    scorecard_week=str(scorecard["week_start"]),
                    event_date=event_date,
                    run_date_to=str(event["run_date_to"]),
                    rule_id=str(event["rule_id"]),
                    sample_label=str(event["sample_label"]),
                    comparable=bool(scorecard["comparable"]),
                    safety=safety,
                    trade_sample=sample,
                    old_rule=MappingProxyType(dict(old_rule)),
                    proposed_rule=MappingProxyType(dict(proposed_rule)),
                )
            )
    return tuple(occurrences)


def _is_red(family: str) -> bool:
    return "red" in re.split(r"[_:\-]", family)


def _unique_occurrences(items: Sequence[_Occurrence]) -> tuple[_Occurrence, ...]:
    selected: dict[str, _Occurrence] = {}
    for item in items:
        selected.setdefault(item.provenance_key, item)
    return tuple(selected[key] for key in sorted(selected))


def _bucket_metrics(items: Sequence[_Occurrence]) -> dict[str, object]:
    unique = _unique_occurrences(items)
    stable = tuple(item for item in unique if item.source_id is not None)
    trade_samples = {
        item.provenance_key: item.trade_sample
        for item in stable
        if item.trade_sample is not None
    }
    mature = [
        sample for sample in trade_samples.values() if sample["status"] == "mature"
    ]
    pending = [
        sample for sample in trade_samples.values() if sample["status"] == "pending"
    ]
    missing = [
        sample for sample in trade_samples.values() if sample["status"] == "missing"
    ]
    horizons: dict[str, object] = {}
    for horizon in HORIZONS:
        horizon_rows = [
            sample["horizons"][str(horizon)]
            for sample in trade_samples.values()
            if sample["horizons"][str(horizon)]["status"] == "mature"
        ]
        returns = [
            _decimal(row["return"], f"return_{horizon}d") for row in horizon_rows
        ]
        horizons[str(horizon)] = {
            "mature": len(returns),
            "return_denominator": len(returns),
            "average_return": None
            if not returns
            else str(sum(returns, start=Decimal("0")) / Decimal(len(returns))),
            "win_rate": None
            if not returns
            else str(
                Decimal(sum(value > 0 for value in returns)) / Decimal(len(returns))
            ),
        }
    return {
        "occurrence_count": len(unique),
        "unstable_source_occurrence_count": sum(
            item.source_id is None for item in unique
        ),
        "distinct_valid_weeks": len({item.scorecard_week for item in stable}),
        "mature_trade_count": len(mature),
        "pending_trade_count": len(pending),
        "missing_trade_count": len(missing),
        "repeated_red_behavior_count": sum(
            1 for item in stable if _is_red(item.reason_family)
        ),
        "safety_event_count": sum(item.safety for item in stable),
        "support_event_ids": [item.event_id for item in stable],
        "horizons": horizons,
    }


def _eligible(metrics: Mapping[str, object]) -> tuple[bool, tuple[str, ...]]:
    reasons: list[str] = []
    if int(metrics["distinct_valid_weeks"]) >= 4:
        reasons.append("four_distinct_valid_weeks")
    if int(metrics["mature_trade_count"]) >= 10:
        reasons.append("ten_mature_trades")
    if int(metrics["repeated_red_behavior_count"]) >= 3:
        reasons.append("three_repeated_red_behaviors")
    if int(metrics["safety_event_count"]) >= 1:
        reasons.append("p0_safety_event")
    return bool(reasons), tuple(reasons)


def _evidence(items: Sequence[_Occurrence]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in sorted(_unique_occurrences(items), key=lambda value: value.event_id):
        rows.append(
            {
                "run_id": item.run_id,
                "event_id": item.event_id,
                "source_type": item.source_type,
                "source_id": item.source_id,
                "provenance_key": item.provenance_key,
                "scorecard_id": item.scorecard_id,
                "scoring_sha256": item.scoring_sha256,
                "scorecard_week": item.scorecard_week,
                "event_date": item.event_date,
                "run_date_to": item.run_date_to,
                "rule_id": item.rule_id,
                "reason_code": item.reason_code,
                "reason_family": item.reason_family,
                "trade_type": item.trade_type,
                "sample_label": item.sample_label,
                "evidence_verified": True,
                "comparable": item.comparable,
                "event_study": None
                if item.trade_sample is None
                else dict(item.trade_sample),
            }
        )
    return rows


def _thresholds() -> dict[str, object]:
    return {
        "candidate": {
            "distinct_valid_weeks": 4,
            "mature_trades": 10,
            "repeated_red_behaviors": 3,
            "p0_safety_events": 1,
        },
        "testing_and_decision": "forward samples on or after frozen start_date",
        "required_horizons": list(HORIZONS),
        "pending_and_missing_excluded": True,
    }


def _recommendation(status: str, eligible: bool) -> str:
    if status == "observation" and not eligible:
        return "insufficient evidence"
    if status == "candidate":
        return "human approval required before forward testing"
    if status == "testing":
        return "collect qualifying forward evidence before a manual decision"
    if status == "promoted":
        return "manual promotion recorded; implementation requires a new versioned rule file"
    return "manual rejection recorded"


def _scorecard_population(
    conn: sqlite3.Connection,
    *,
    rule_id: str,
    scoring_sha256: str,
    date_from: str | None,
    date_to: str,
    before_date: str | None = None,
) -> tuple[sqlite3.Row, ...]:
    clauses = [
        "run.rule_id = ?",
        "run.sample_label = 'forward'",
        "run.status = 'success'",
        "run.date_to <= ?",
        "scorecard.track = 'actual'",
        "scorecard.scoring_sha256 = ?",
    ]
    params: list[object] = [rule_id, date_to, scoring_sha256]
    if date_from is not None:
        clauses.append("run.date_to >= ?")
        params.append(date_from)
    if before_date is not None:
        clauses.append("run.date_to < ?")
        params.append(before_date)
    rows = conn.execute(
        "SELECT scorecard.*, run.date_to AS run_date_to FROM weekly_scorecards AS scorecard "
        "JOIN comparison_runs AS run ON run.run_id = scorecard.run_id WHERE "
        + " AND ".join(clauses)
        + " ORDER BY scorecard.week_start, run.date_to DESC, run.run_id, scorecard.scorecard_id",
        params,
    ).fetchall()
    by_week: dict[str, sqlite3.Row] = {}
    for row in rows:
        by_week.setdefault(str(row["week_start"]), row)
    return tuple(by_week[key] for key in sorted(by_week))


def _performance_metric(row: sqlite3.Row, *keys: str) -> Decimal | None:
    performance = _json_object(row["performance_json"])
    if performance.get("available") is not True:
        return None
    for key in keys:
        value = performance.get(key)
        if value is None:
            continue
        try:
            return _decimal(value, f"performance.{key}")
        except ValueError:
            return None
    return None


def _population_quality(rows: Sequence[sqlite3.Row]) -> dict[str, object]:
    scores: list[Decimal] = []
    drawdowns: list[Decimal] = []
    returns: list[Decimal] = []
    for row in rows:
        if row["total_score"] is None:
            return {
                "available": False,
                "average_compliance_score": None,
                "maximum_drawdown": None,
                "tail_return": None,
            }
        try:
            score = _decimal(row["total_score"], "total_score")
        except ValueError:
            return {
                "available": False,
                "average_compliance_score": None,
                "maximum_drawdown": None,
                "tail_return": None,
            }
        drawdown = _performance_metric(row, "maximum_drawdown")
        twr = _performance_metric(row, "time_weighted_return", "cumulative_return")
        if drawdown is None or twr is None:
            return {
                "available": False,
                "average_compliance_score": None,
                "maximum_drawdown": None,
                "tail_return": None,
            }
        scores.append(score)
        drawdowns.append(drawdown)
        returns.append(twr)
    if not rows:
        return {
            "available": False,
            "average_compliance_score": None,
            "maximum_drawdown": None,
            "tail_return": None,
        }
    return {
        "available": True,
        "average_compliance_score": str(
            sum(scores, start=Decimal("0")) / Decimal(len(scores))
        ),
        "maximum_drawdown": str(min(drawdowns)),
        "tail_return": str(min(returns)),
    }


def _metric_contract(
    rule_key: str,
    baseline_rule_id: str,
    testing_rule_id: str,
    scoring_sha256: str,
) -> dict[str, object]:
    return {
        "contract_version": 1,
        "target": {
            "reason": rule_key,
            "metric": "target_violation_rate",
            "numerator": "distinct_forward_weeks_with_target_reason",
            "denominator": "distinct_completed_forward_weeks",
            "comparison": "lower",
        },
        "sample_threshold": {
            "operator": "any",
            "checks": [
                {
                    "metric": "completed_weeks",
                    "comparison": "greater_than_or_equal",
                    "value": 4,
                },
                {
                    "metric": "mature_trade_count",
                    "comparison": "greater_than_or_equal",
                    "value": 10,
                },
            ],
        },
        "non_degradation_checks": [
            {
                "metric": "average_compliance_score",
                "comparison": "greater_than_or_equal",
            },
            {
                "metric": "maximum_drawdown",
                "comparison": "greater_than_or_equal",
            },
            {
                "metric": "tail_return",
                "comparison": "greater_than_or_equal",
            },
        ],
        "baseline_rule_id": baseline_rule_id,
        "testing_rule_id": testing_rule_id,
        "scoring_sha256": scoring_sha256,
    }


def _validated_metric_contract(
    approval: Mapping[str, object],
    rule_key: str,
) -> Mapping[str, object] | None:
    contract = approval.get("metric_contract")
    claimed_hash = approval.get("metric_contract_sha256")
    if not isinstance(contract, dict) or not isinstance(claimed_hash, str):
        return None
    actual_hash = hashlib.sha256(_canonical_json(contract).encode("utf-8")).hexdigest()
    if actual_hash != claimed_hash:
        return None
    expected = _metric_contract(
        rule_key,
        str(approval.get("baseline_rule_id") or ""),
        str(approval.get("testing_rule_id") or ""),
        str(approval.get("scoring_sha256") or ""),
    )
    if set(contract) != set(expected):
        return None
    for field in ("contract_version", "target", "non_degradation_checks", "baseline_rule_id", "testing_rule_id", "scoring_sha256"):
        if contract.get(field) != expected[field]:
            return None
    threshold = contract.get("sample_threshold")
    expected_threshold = expected["sample_threshold"]
    if not isinstance(threshold, dict) or set(threshold) != set(expected_threshold):
        return None
    if threshold.get("operator") != "any":
        return None
    checks = threshold.get("checks")
    expected_checks = expected_threshold["checks"]
    if not isinstance(checks, list) or len(checks) != len(expected_checks):
        return None
    for check, expected_check in zip(checks, expected_checks, strict=True):
        if not isinstance(check, dict) or set(check) != set(expected_check):
            return None
        if (
            check.get("metric") != expected_check["metric"]
            or check.get("comparison") != expected_check["comparison"]
            or type(check.get("value")) is not int
            or int(check["value"]) <= 0
        ):
            return None
    return MappingProxyType(contract)


def _sample_contract_satisfied(
    contract: Mapping[str, object],
    values: Mapping[str, int],
) -> bool:
    threshold = contract["sample_threshold"]
    checks = threshold["checks"]
    outcomes = [
        values[str(check["metric"])] >= int(check["value"])
        for check in checks
    ]
    return any(outcomes)


def _testing_evaluation(
    conn: sqlite3.Connection,
    experiment: sqlite3.Row,
    occurrences: Sequence[_Occurrence],
    cutoff: str,
) -> dict[str, object]:
    metrics = _json_object(experiment["metrics_json"])
    audit = metrics.get("audit")
    approval = audit.get("testing_approval") if isinstance(audit, dict) else None
    if not isinstance(approval, dict):
        return {
            "completed_weeks": 0,
            "promotion_eligible": False,
            "unavailable_reasons": ["testing_approval_audit_missing"],
        }
    contract = _validated_metric_contract(approval, str(experiment["rule_key"]))
    if contract is None:
        return {
            "completed_weeks": 0,
            "promotion_eligible": False,
            "unavailable_reasons": ["testing_metric_contract_invalid"],
        }
    start = str(approval.get("start_date") or "")
    baseline_rule_id = str(approval.get("baseline_rule_id") or "")
    testing_rule_id = str(approval.get("testing_rule_id") or "")
    scoring = str(approval.get("scoring_sha256") or "")
    baseline_rows = _scorecard_population(
        conn,
        rule_id=baseline_rule_id,
        scoring_sha256=scoring,
        date_from=None,
        date_to=cutoff,
        before_date=start,
    )
    testing_rows = _scorecard_population(
        conn,
        rule_id=testing_rule_id,
        scoring_sha256=scoring,
        date_from=start,
        date_to=cutoff,
    )
    rule_key = str(experiment["rule_key"])
    baseline_weeks = {str(row["week_start"]) for row in baseline_rows}
    testing_weeks = {str(row["week_start"]) for row in testing_rows}
    baseline_items = _unique_occurrences(
        [
            item for item in occurrences
            if item.rule_key == rule_key
            and item.rule_id == baseline_rule_id
            and item.scoring_sha256 == scoring
            and item.sample_label == "forward"
            and item.scorecard_week in baseline_weeks
            and item.run_date_to < start
        ]
    )
    testing_items = _unique_occurrences(
        [
            item for item in occurrences
            if item.rule_key == rule_key
            and item.rule_id == testing_rule_id
            and item.scoring_sha256 == scoring
            and item.sample_label == "forward"
            and item.scorecard_week in testing_weeks
            and start <= item.run_date_to <= cutoff
        ]
    )
    baseline_violation_weeks = {item.scorecard_week for item in baseline_items}
    testing_violation_weeks = {item.scorecard_week for item in testing_items}
    baseline_rate = (
        None if not baseline_weeks
        else Decimal(len(baseline_violation_weeks)) / Decimal(len(baseline_weeks))
    )
    testing_rate = (
        None if not testing_weeks
        else Decimal(len(testing_violation_weeks)) / Decimal(len(testing_weeks))
    )
    trade_metrics = _bucket_metrics(testing_items)
    baseline_quality = _population_quality(baseline_rows)
    testing_quality = _population_quality(testing_rows)
    reasons: list[str] = []
    sample_qualified = _sample_contract_satisfied(
        contract,
        {
            "completed_weeks": len(testing_weeks),
            "mature_trade_count": int(trade_metrics["mature_trade_count"]),
        },
    )
    if not sample_qualified:
        reasons.append("minimum_forward_sample_missing")
    improved = (
        baseline_rate is not None
        and testing_rate is not None
        and testing_rate < baseline_rate
    )
    if not improved:
        reasons.append("target_violation_rate_not_improved")
    quality_available = bool(baseline_quality["available"] and testing_quality["available"])
    if not quality_available:
        reasons.append("comparison_metrics_unavailable")
        non_degraded = False
    else:
        non_degraded = (
            _decimal(testing_quality["average_compliance_score"], "testing.compliance")
            >= _decimal(baseline_quality["average_compliance_score"], "baseline.compliance")
            and _decimal(testing_quality["maximum_drawdown"], "testing.drawdown")
            >= _decimal(baseline_quality["maximum_drawdown"], "baseline.drawdown")
            and _decimal(testing_quality["tail_return"], "testing.tail_return")
            >= _decimal(baseline_quality["tail_return"], "baseline.tail_return")
        )
        if not non_degraded:
            reasons.append("comparison_metrics_degraded")
    return {
        "baseline_rule_id": baseline_rule_id,
        "testing_rule_id": testing_rule_id,
        "scoring_sha256": scoring,
        "start_date": start,
        "evaluated_through": cutoff,
        "completed_weeks": len(testing_weeks),
        "completed_week_starts": sorted(testing_weeks),
        "mature_trade_count": int(trade_metrics["mature_trade_count"]),
        "baseline_target_violation_rate": None if baseline_rate is None else str(baseline_rate),
        "target_violation_rate": None if testing_rate is None else str(testing_rate),
        "baseline_quality": baseline_quality,
        "testing_quality": testing_quality,
        "sample_qualified": sample_qualified,
        "target_improved": improved,
        "metrics_non_degraded": non_degraded,
        "promotion_eligible": sample_qualified and improved and non_degraded,
        "unavailable_reasons": reasons,
        "last_completed_date": None
        if not testing_rows
        else max(str(row["run_date_to"]) for row in testing_rows),
        "support_event_ids": [item.event_id for item in testing_items],
    }


def evaluate_rule_evolution(
    conn: sqlite3.Connection,
    through_date: str,
    *,
    scoring_sha256: str | None = None,
) -> EvolutionResult:
    with exclusive_lock(_database_lock_path(conn), _LOCK_TIMEOUT_SECONDS):
        return _evaluate_rule_evolution(
            conn, through_date, scoring_sha256=scoring_sha256
        )


def _evaluate_rule_evolution(
    conn: sqlite3.Connection,
    through_date: str,
    *,
    scoring_sha256: str | None,
) -> EvolutionResult:
    cutoff = _parse_date(through_date, "through_date")
    occurrences = _collect_occurrences(conn, cutoff, scoring_sha256)
    grouped: dict[tuple[str, str, str], list[_Occurrence]] = {}
    for item in occurrences:
        grouped.setdefault(
            (item.rule_key, item.scoring_sha256, item.rule_id), []
        ).append(item)
    existing: dict[tuple[str, str, str], sqlite3.Row] = {}
    for row in conn.execute(
        "SELECT * FROM rule_experiments ORDER BY created_at, experiment_id"
    ):
        metrics = _json_object(row["metrics_json"])
        identities = metrics.get("scoring_sha256")
        baseline_rule_id = metrics.get("baseline_rule_id")
        if (
            isinstance(identities, list)
            and len(identities) == 1
            and isinstance(identities[0], str)
            and isinstance(baseline_rule_id, str)
        ):
            existing[(str(row["rule_key"]), identities[0], baseline_rule_id)] = row
    observations_created = 0
    candidates_created = 0
    testing_updated = 0
    recommendations: list[Mapping[str, object]] = []
    now = _utc_now()
    with conn:
        for identity in sorted(grouped):
            rule_key, scoring_identity, baseline_rule_id = identity
            items = grouped[identity]
            forward_items = [item for item in items if item.sample_label == "forward"]
            in_sample_items = [
                item for item in items if item.sample_label == "backfill_unverified"
            ]
            forward_metrics = _bucket_metrics(forward_items)
            in_sample_metrics = _bucket_metrics(in_sample_items)
            eligible, basis = _eligible(forward_metrics)
            previous = existing.get(identity)
            start_date = None if previous is None else previous["start_date"]
            post_start_items = [] if start_date is None else [
                item
                for item in forward_items
                if item.event_date >= str(start_date)
            ]
            post_start_metrics = _bucket_metrics(post_start_items)
            post_start_eligible, post_start_basis = _eligible(post_start_metrics)
            scoring_identities = [scoring_identity]
            previous_metrics = (
                {} if previous is None else _json_object(previous["metrics_json"])
            )
            metrics = {
                "evaluated_through": cutoff,
                "scoring_sha256": scoring_identities,
                "baseline_rule_id": baseline_rule_id,
                "forward": forward_metrics,
                "in_sample": in_sample_metrics,
                "post_start": {
                    **post_start_metrics,
                    "eligible": post_start_eligible,
                    "candidate_basis": list(post_start_basis),
                },
                "candidate_eligible": eligible,
                "candidate_basis": list(basis),
            }
            audit = previous_metrics.get("audit")
            if isinstance(audit, dict):
                metrics["audit"] = audit
            if previous is not None and previous["lifecycle_status"] == "testing":
                metrics["testing"] = _testing_evaluation(
                    conn, previous, occurrences, cutoff
                )
            trigger = {
                "forward": _evidence(forward_items),
                "in_sample": _evidence(in_sample_items),
            }
            first = sorted(items, key=lambda item: item.event_id)[0]
            if previous is None:
                old_rule = dict(first.old_rule)
                proposed_rule = dict(first.proposed_rule)
                for item in items[1:]:
                    if item.safety and dict(item.proposed_rule) != proposed_rule:
                        raise ValueError(f"conflicting P0 proposals for {rule_key}")
            else:
                old_rule = _json_object(previous["old_rule_json"])
                proposed_rule = _json_object(previous["proposed_rule_json"])
            if previous is None:
                status = "candidate" if eligible else "observation"
                experiment_id = stable_id(
                    "experiment", rule_key, scoring_identity, baseline_rule_id
                )
                conn.execute(
                    "INSERT INTO rule_experiments(experiment_id, rule_key, "
                    "lifecycle_status, trigger_evidence_json, old_rule_json, "
                    "proposed_rule_json, sample_thresholds_json, start_date, end_date, "
                    "metrics_json, decision, approved_by, approved_at, approval_note, "
                    "created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, "
                    "NULL, NULL, NULL, NULL, ?, ?)",
                    (
                        experiment_id,
                        rule_key,
                        status,
                        _canonical_json(trigger),
                        _canonical_json(old_rule),
                        _canonical_json(proposed_rule),
                        _canonical_json(_thresholds()),
                        _canonical_json(metrics),
                        now,
                        now,
                    ),
                )
                if status == "candidate":
                    candidates_created += 1
                else:
                    observations_created += 1
            else:
                experiment_id = str(previous["experiment_id"])
                previous_status = str(previous["lifecycle_status"])
                status = previous_status
                previous_cutoff = previous_metrics.get("evaluated_through")
                backdated_audit = (
                    isinstance(previous_cutoff, str) and cutoff < previous_cutoff
                )
                if (
                    not backdated_audit
                    and previous_status == "observation"
                    and eligible
                ):
                    status = "candidate"
                    candidates_created += 1
                trigger_json = _canonical_json(trigger)
                metrics_json = _canonical_json(metrics)
                changed = not backdated_audit and (
                    status != previous_status
                    or trigger_json != str(previous["trigger_evidence_json"])
                    or metrics_json != str(previous["metrics_json"])
                )
                if changed:
                    conn.execute(
                        "UPDATE rule_experiments SET lifecycle_status = ?, "
                        "trigger_evidence_json = ?, metrics_json = ?, updated_at = ? "
                        "WHERE experiment_id = ?",
                        (status, trigger_json, metrics_json, now, experiment_id),
                    )
                    if previous_status == "testing":
                        testing_updated += 1
            recommendations.append(
                {
                    "experiment_id": experiment_id,
                    "rule_key": rule_key,
                    "lifecycle_status": status,
                    "recommendation": _recommendation(status, eligible),
                    "candidate_basis": list(basis),
                    "mature_samples": int(forward_metrics["mature_trade_count"]),
                    "pending_samples": int(forward_metrics["pending_trade_count"]),
                    "in_sample_evidence": trigger["in_sample"],
                    "forward_evidence": trigger["forward"],
                    "metrics": metrics,
                    "old_rule": old_rule,
                    "proposed_rule": proposed_rule,
                }
            )
    unique_trade_samples = {
        item.provenance_key: item.trade_sample
        for item in occurrences
        if item.sample_label == "forward"
        and item.source_id is not None
        and item.trade_sample is not None
    }
    return EvolutionResult(
        observations_created=observations_created,
        candidates_created=candidates_created,
        testing_updated=testing_updated,
        mature_samples=sum(
            sample["status"] == "mature" for sample in unique_trade_samples.values()
        ),
        pending_samples=sum(
            sample["status"] == "pending" for sample in unique_trade_samples.values()
        ),
        recommendations=tuple(recommendations),
    )


def start_experiment_testing(
    conn: sqlite3.Connection,
    experiment_id: str,
    approved_by: str,
    approval_note: str,
    start_date: str,
) -> None:
    with exclusive_lock(_database_lock_path(conn), _LOCK_TIMEOUT_SECONDS):
        _start_experiment_testing(
            conn, experiment_id, approved_by, approval_note, start_date
        )


def _start_experiment_testing(
    conn: sqlite3.Connection,
    experiment_id: str,
    approved_by: str,
    approval_note: str,
    start_date: str,
) -> None:
    approver = _nonempty(approved_by, "approved_by")
    note = _nonempty(approval_note, "approval_note")
    start = _parse_date(start_date, "start_date")
    row = conn.execute(
        "SELECT * FROM rule_experiments WHERE experiment_id = ?", (experiment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown rule experiment: {experiment_id}")
    if row["lifecycle_status"] != "candidate":
        raise ValueError("only a Candidate can move to Testing")
    if start <= _today().isoformat():
        raise ValueError("testing start_date must be strictly in the future at approval time")
    trigger = _json_object(row["trigger_evidence_json"])
    evidence_dates = [
        str(item.get("event_date"))
        for bucket in ("forward", "in_sample")
        for item in trigger.get(bucket, [])
        if isinstance(item, dict) and item.get("event_date") is not None
    ]
    if evidence_dates and start <= max(evidence_dates):
        raise ValueError("testing start_date must be after existing evidence")
    metrics = _json_object(row["metrics_json"])
    baseline_rule_id = metrics.get("baseline_rule_id")
    identities = metrics.get("scoring_sha256")
    if (
        not isinstance(baseline_rule_id, str)
        or not isinstance(identities, list)
        or len(identities) != 1
        or not isinstance(identities[0], str)
    ):
        raise ValueError("candidate lacks deterministic rule/scoring identity")
    baseline_payload = _rule_payload(conn, baseline_rule_id)
    proposed = _json_object(row["proposed_rule_json"])
    if proposed.get("action") == "manual_review" or not proposed:
        raise ValueError("Testing requires a concrete versioned proposal")
    unknown = set(proposed) - set(baseline_payload)
    if unknown:
        raise ValueError(
            "proposed rule fields are outside the baseline Rules contract: "
            + ", ".join(sorted(unknown))
        )
    testing_payload = {**baseline_payload, **proposed}
    rules = Rules.from_payload(testing_payload)
    if rules.payload() == Rules.from_payload(baseline_payload).payload():
        raise ValueError("Testing requires a concrete versioned proposal")
    now = _utc_now()
    audit = metrics.get("audit")
    audit_payload = dict(audit) if isinstance(audit, dict) else {}
    if "testing_approval" in audit_payload:
        raise ValueError("testing approval audit already exists")
    metric_contract = _metric_contract(
        str(row["rule_key"]),
        baseline_rule_id,
        rules.rule_id,
        identities[0],
    )
    audit_payload["testing_approval"] = {
        "approved_by": approver,
        "approved_at": now,
        "approval_note": note,
        "start_date": start,
        "baseline_rule_id": baseline_rule_id,
        "testing_rule_id": rules.rule_id,
        "scoring_sha256": identities[0],
        "metric_contract": metric_contract,
        "metric_contract_sha256": hashlib.sha256(
            _canonical_json(metric_contract).encode("utf-8")
        ).hexdigest(),
    }
    metrics["audit"] = audit_payload
    with conn:
        existing_rule = conn.execute(
            "SELECT rules_json, rules_sha256 FROM rule_versions WHERE rule_id = ?",
            (rules.rule_id,),
        ).fetchone()
        canonical_rules = _canonical_json(rules.payload())
        if existing_rule is None:
            conn.execute(
                "INSERT INTO rule_versions(rule_id, rules_json, rules_sha256, created_at) "
                "VALUES(?, ?, ?, ?)",
                (rules.rule_id, canonical_rules, rules.content_sha256, now),
            )
        elif (
            str(existing_rule["rules_json"]) != canonical_rules
            or str(existing_rule["rules_sha256"]) != rules.content_sha256
        ):
            raise ValueError("deterministic testing rule_id collision")
        conn.execute(
            "UPDATE rule_experiments SET lifecycle_status = 'testing', "
            "start_date = ?, end_date = NULL, decision = 'testing', approved_by = NULL, "
            "approved_at = NULL, approval_note = NULL, metrics_json = ?, updated_at = ? "
            "WHERE experiment_id = ?",
            (start, _canonical_json(metrics), now, experiment_id),
        )


def record_experiment_decision(
    conn: sqlite3.Connection,
    experiment_id: str,
    decision: str,
    approved_by: str,
    approval_note: str,
) -> None:
    with exclusive_lock(_database_lock_path(conn), _LOCK_TIMEOUT_SECONDS):
        _record_experiment_decision(
            conn, experiment_id, decision, approved_by, approval_note
        )


def _record_experiment_decision(
    conn: sqlite3.Connection,
    experiment_id: str,
    decision: str,
    approved_by: str,
    approval_note: str,
) -> None:
    normalized_decision = str(decision).strip().casefold()
    if normalized_decision not in {"promoted", "rejected"}:
        raise ValueError("decision must be promoted or rejected")
    approver = _nonempty(approved_by, "approved_by")
    note = _nonempty(approval_note, "approval_note")
    row = conn.execute(
        "SELECT * FROM rule_experiments WHERE experiment_id = ?", (experiment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown rule experiment: {experiment_id}")
    if row["lifecycle_status"] != "testing":
        raise ValueError("only a Testing experiment can be promoted or rejected")
    metrics = _json_object(row["metrics_json"])
    testing = metrics.get("testing")
    audit = metrics.get("audit")
    approval = audit.get("testing_approval") if isinstance(audit, dict) else None
    if normalized_decision == "promoted" and (
        not isinstance(approval, dict)
        or _validated_metric_contract(approval, str(row["rule_key"])) is None
    ):
        raise ValueError("testing metric contract is invalid")
    if normalized_decision == "promoted" and (
        not isinstance(testing, dict) or not testing.get("promotion_eligible")
    ):
        raise ValueError("promotion eligibility is not satisfied")
    now = _utc_now()
    if not isinstance(audit, dict) or not isinstance(
        audit.get("testing_approval"), dict
    ):
        raise ValueError("testing approval audit is missing")
    if "final_decision" in audit:
        raise ValueError("final decision audit already exists")
    audit = dict(audit)
    audit["final_decision"] = {
        "decision": normalized_decision,
        "approved_by": approver,
        "approved_at": now,
        "approval_note": note,
    }
    metrics["audit"] = audit
    ending_date = (
        testing.get("last_completed_date")
        if isinstance(testing, dict)
        else None
    )
    if ending_date is None:
        ending_date = now[:10]
    with conn:
        conn.execute(
            "UPDATE rule_experiments SET lifecycle_status = ?, decision = ?, "
            "end_date = ?, approved_by = ?, approved_at = ?, approval_note = ?, "
            "metrics_json = ?, updated_at = ? WHERE experiment_id = ?",
            (
                normalized_decision,
                normalized_decision,
                ending_date,
                approver,
                now,
                note,
                _canonical_json(metrics),
                now,
                experiment_id,
            ),
        )
