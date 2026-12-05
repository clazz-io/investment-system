"""Configured China, global-rates and market-mechanism state machines."""
from __future__ import annotations

import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .app.errors import AppError, from_exception, macro_validation_failed
from .ids import sha256_bytes, stable_id
from .macro_data import series_as_of
from .macro_features import _load_rules
from .macro_models import IndicatorDefinition, load_indicator_registry


STATE_MODEL_VERSION = "macro-state-v2"
MECHANISMS = frozenset({
    "earnings_driven", "rate_valuation_driven", "policy_driven", "liquidity_driven",
    "theme_driven", "crowding_driven", "mixed", "unknown",
})


@dataclass(frozen=True)
class StateResult:
    state: str
    axes: dict[str, str]
    components: dict[str, Any]
    contributions: dict[str, Any]
    confidence: str
    status: str
    rule_version: str
    inputs_hash: str
    missing: tuple[str, ...] = ()
    mechanism: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "mechanism": self.mechanism,
            "axes": self.axes,
            "components": self.components,
            "contributions": self.contributions,
            "confidence": self.confidence,
            "status": self.status,
            "rule_version": self.rule_version,
            "inputs_hash": self.inputs_hash,
            "missing": list(self.missing),
        }


def _validation(message: str, **details: object) -> AppError:
    return macro_validation_failed(message, details=details)


def _as_of(value: str) -> str:
    raw = str(value).strip()
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        raise _validation("as_of must start with an ISO date") from None


def _known_at(value: str) -> str:
    raw = str(value).strip().replace("Z", "+00:00")
    if len(raw) == 10:
        try:
            return datetime.combine(date.fromisoformat(raw), datetime.min.time(), tzinfo=timezone.utc).isoformat()
        except ValueError:
            raise _validation("known_at must be an ISO date or timezone timestamp") from None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise _validation("known_at must be an ISO timestamp with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _validation("known_at must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _decimal(value: object) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise _validation("state input must be decimal") from None
    if not number.is_finite():
        raise _validation("state input must be finite")
    return number


def _rules() -> dict[str, Any]:
    payload = _load_rules()
    states = payload.get("states")
    if not isinstance(states, dict):
        raise _validation("macro state rules are missing")
    return states


def _due_date(period: date, definition: IndicatorDefinition) -> date | None:
    """Last day a periodic observation can still represent the current release."""
    frequency = definition.frequency
    if frequency == "D":
        next_period = period + timedelta(days=1)
        while next_period.weekday() >= 5:
            next_period += timedelta(days=1)
    elif frequency == "W":
        next_period = period + timedelta(weeks=1)
    elif frequency in {"M", "Q"}:
        months = 1 if frequency == "M" else 3
        year, month_index = divmod(period.year * 12 + period.month - 1 + months, 12)
        month = month_index + 1
        next_period = date(year, month, monthrange(year, month)[1])
    else:
        # Event-driven inputs have no scheduled next print.
        return None
    return next_period + timedelta(days=definition.publication_lag_days)


def _freshness(previous: str, current: str, as_of: str, *series_ids: str) -> dict[str, str]:
    registry = load_indicator_registry()
    details = {"previous_period": previous, "period_end": current}
    deadlines: list[date] = []
    for sid in series_ids:
        definition = registry.definitions[sid]
        due = _due_date(date.fromisoformat(current), definition)
        prior_due = _due_date(date.fromisoformat(previous), definition)
        if due is None or prior_due is None:
            return {**details, "status": "freshness_unknown"}
        deadlines.append(due)
        if current > prior_due.isoformat():
            return {**details, "status": "stale", "reason": "comparison_period_overdue"}
    deadline = min(deadlines).isoformat()
    return {**details, "fresh_through": deadline, "status": "stale" if as_of > deadline else "ready"}


def _trend(
    conn, series_id: str, as_of: str, known_at: str
) -> tuple[str, dict[str, str], str | None]:
    values = [
        item for item in series_as_of(conn, series_id, known_at)
        if item.period_end <= as_of
    ]
    if len(values) < 2:
        return "unknown", {"series_id": series_id, "sample_size": str(len(values))}, series_id
    previous, current = values[-2], values[-1]
    freshness = _freshness(previous.period_end, current.period_end, as_of, series_id)
    if freshness["status"] != "ready":
        return "unknown", {"series_id": series_id, **freshness}, series_id
    delta = _decimal(current.value) - _decimal(previous.value)
    epsilon = _decimal(_rules().get("thresholds", {}).get("trend_epsilon", "0"))
    direction = "rising" if delta > epsilon else "falling" if delta < -epsilon else "stable"
    status = "ready" if previous.verification_status == current.verification_status == "verified" else "unverified"
    return direction, {
        **freshness,
        "series_id": series_id,
        "previous": previous.value,
        "current": current.value,
        "delta": format(delta, "f"),
        "sample_size": str(len(values)),
        "status": status,
    }, None


def _curve(
    conn, long_id: str, short_id: str, as_of: str, known_at: str
) -> tuple[str, dict[str, str], str | None]:
    long_values = {
        item.period_end: item for item in series_as_of(conn, long_id, known_at)
        if item.period_end <= as_of
    }
    short_values = {
        item.period_end: item for item in series_as_of(conn, short_id, known_at)
        if item.period_end <= as_of
    }
    common = sorted(set(long_values) & set(short_values))
    if len(common) < 2:
        return "unknown", {"long": long_id, "short": short_id, "sample_size": str(len(common))}, "curve"
    previous_period, current_period = common[-2], common[-1]
    freshness = _freshness(previous_period, current_period, as_of, long_id, short_id)
    if freshness["status"] != "ready":
        return "unknown", {"long": long_id, "short": short_id, **freshness}, "curve"
    previous = _decimal(long_values[previous_period].value) - _decimal(short_values[previous_period].value)
    current = _decimal(long_values[current_period].value) - _decimal(short_values[current_period].value)
    delta = current - previous
    epsilon = _decimal(_rules().get("thresholds", {}).get("curve_epsilon", "0"))
    direction = "bull_steepening" if delta > epsilon else "bear_steepening" if delta < -epsilon else "stable"
    status = "ready"
    if any(item.verification_status != "verified" for item in (
        long_values[previous_period], long_values[current_period],
        short_values[previous_period], short_values[current_period],
    )):
        status = "unverified"
    return direction, {
        "long": long_id,
        "short": short_id,
        **freshness,
        "previous_spread": format(previous, "f"),
        "current_spread": format(current, "f"),
        "delta": format(delta, "f"),
        "sample_size": str(len(common)),
        "status": status,
    }, None


def _status_and_confidence(components: dict[str, dict[str, str]], missing: tuple[str, ...]) -> tuple[str, str]:
    if missing:
        return "incomplete", "low"
    if any(item.get("status") == "unverified" for item in components.values()):
        return "unverified", "medium"
    return "ready", "high"


def _persist(conn, kind: str, result: StateResult, as_of: str, known_at: str) -> None:
    inputs = {"axes": result.axes, "components": result.components}
    with conn:
        inserted = conn.execute(
            "INSERT INTO analysis_inference_runs(run_id, kind, as_of, known_at, model_version, "
            "weights_version, inputs_json, outputs_json, contributions_json, missing_json, confidence, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET run_id=excluded.run_id "
            "WHERE analysis_inference_runs.outputs_json = excluded.outputs_json",
            (
                stable_id("macro_state", STATE_MODEL_VERSION, kind, as_of, known_at),
                kind, as_of, known_at, STATE_MODEL_VERSION, result.rule_version,
                _canonical(inputs), _canonical(result.to_dict()), _canonical(result.contributions),
                _canonical(list(result.missing)), result.confidence, known_at,
            ),
        )
        if not inserted.rowcount:
            raise _validation("state already recorded with different inputs at this cutoff")


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _result(
    *, kind: str, state: str, axes: dict[str, str], components: dict[str, Any],
    contributions: dict[str, Any], missing: tuple[str, ...], as_of: str, known_at: str,
    mechanism: str | None = None,
) -> StateResult:
    status, confidence = _status_and_confidence(
        {key: value for key, value in components.items() if isinstance(value, dict)}, missing
    )
    inputs_hash = sha256_bytes(_canonical({"kind": kind, "axes": axes, "components": components}).encode("utf-8"))
    return StateResult(
        state, axes, components, contributions, confidence, status, str(_rules().get("version", "1")),
        inputs_hash, missing, mechanism,
    )


def evaluate_china_state(conn, as_of: str, known_at: str) -> StateResult:
    try:
        target_date, cutoff = _as_of(as_of), _known_at(known_at)
        definitions = _rules()["china"]
        axes: dict[str, str] = {}
        components: dict[str, Any] = {"required_inputs": []}
        missing: list[str] = []
        for axis, series_id in definitions.items():
            direction, detail, absent = _trend(conn, series_id, target_date, cutoff)
            axes[axis] = direction
            components[axis] = detail
            components["required_inputs"].append(series_id)
            if absent:
                missing.append(axis)
        growth, inflation = axes["growth"], axes["inflation"]
        liquidity, credit = axes["liquidity"], axes["credit"]
        if missing:
            state = "unknown"
        elif growth == "rising" and inflation in {"stable", "falling"} and liquidity == "rising" and credit == "rising":
            state = "recovery"
        elif growth == "rising" and inflation == "rising":
            state = "overheating"
        elif growth in {"stable", "falling"} and inflation == "rising":
            state = "stagflation"
        elif growth == "falling" and inflation in {"stable", "falling"} and liquidity in {"stable", "falling"} and credit in {"stable", "falling"}:
            state = "recession_deleveraging"
        else:
            state = "mixed"
        result = _result(
            kind="china_macro", state=state, axes=axes, components=components,
            contributions={axis: direction for axis, direction in axes.items()},
            missing=tuple(missing), as_of=target_date, known_at=cutoff,
        )
        _persist(conn, "china_macro", result, target_date, cutoff)
        return result
    except AppError:
        raise
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        raise from_exception(exc) from exc


def evaluate_global_rates_state(conn, as_of: str, known_at: str) -> StateResult:
    try:
        target_date, cutoff = _as_of(as_of), _known_at(known_at)
        definitions = _rules()["global"]
        axes: dict[str, str] = {}
        components: dict[str, Any] = {"required_inputs": []}
        missing: list[str] = []
        for axis in ("fed_policy", "nominal_10y", "real_yield", "dollar", "credit_stress"):
            series_id = definitions[axis]
            direction, detail, absent = _trend(conn, series_id, target_date, cutoff)
            axes[axis] = direction
            components[axis] = detail
            components["required_inputs"].append(series_id)
            if absent:
                missing.append(axis)
        curve, detail, absent = _curve(conn, definitions["curve_long"], definitions["curve_short"], target_date, cutoff)
        axes["curve"] = curve
        components["curve"] = detail
        components["required_inputs"].extend((definitions["curve_long"], definitions["curve_short"]))
        if absent:
            missing.append(absent)
        if missing:
            state = "unknown"
        elif axes["nominal_10y"] == "rising" and axes["real_yield"] == "falling":
            state = "inflation_repricing"
        elif axes["real_yield"] == "rising" and axes["credit_stress"] == "rising":
            state = "tightening_stress"
        elif axes["real_yield"] == "rising":
            state = "rate_valuation_pressure"
        elif axes["real_yield"] == "falling" and axes["fed_policy"] == "falling":
            state = "easing"
        else:
            state = "mixed"
        result = _result(
            kind="global_rates", state=state, axes=axes, components=components,
            contributions={axis: direction for axis, direction in axes.items()},
            missing=tuple(missing), as_of=target_date, known_at=cutoff,
        )
        _persist(conn, "global_rates", result, target_date, cutoff)
        return result
    except AppError:
        raise
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        raise from_exception(exc) from exc


def evaluate_market_mechanism(conn, market: str, as_of: str, known_at: str) -> StateResult:
    market_key = str(market).strip().upper()
    if market_key not in {"A_SHARE", "US"}:
        raise _validation(f"unsupported market: {market}")
    if market_key == "A_SHARE":
        result = evaluate_china_state(conn, as_of, known_at)
        mechanism = "earnings_driven" if result.axes.get("growth") == "rising" else (
            "liquidity_driven" if result.axes.get("liquidity") == "rising" else "unknown"
        )
        required = list(_rules()["markets"]["A_SHARE"])
        components = dict(result.components)
        components["required_inputs"] = required
        state = result.state
        missing = result.missing
        kind = "market_mechanism_A_SHARE"
    else:
        result = evaluate_global_rates_state(conn, as_of, known_at)
        mechanism = "rate_valuation_driven" if result.axes.get("real_yield") == "rising" or result.axes.get("dollar") == "rising" else "liquidity_driven"
        required = list(_rules()["markets"]["US"])
        components = dict(result.components)
        components["required_inputs"] = required
        state = result.state
        missing = result.missing
        kind = "market_mechanism_US"
    if missing:
        mechanism = "unknown"
    if mechanism not in MECHANISMS:
        mechanism = "mixed"
    market_result = _result(
        kind=kind, state=state, axes=result.axes, components=components,
        contributions={"mechanism": mechanism, **result.contributions},
        missing=missing, as_of=_as_of(as_of), known_at=_known_at(known_at), mechanism=mechanism,
    )
    _persist(conn, kind, market_result, _as_of(as_of), _known_at(known_at))
    return market_result
