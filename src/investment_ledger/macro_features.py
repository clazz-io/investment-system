"""Deterministic point-in-time macro transforms, features and composites."""
from __future__ import annotations

import json
import math
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Context, Decimal, InvalidOperation, localcontext
from typing import Mapping

from .app.errors import AppError, from_exception, macro_validation_failed
from .config_paths import CONFIG_DIR
from .ids import sha256_bytes
from .macro_data import series_as_of
from .macro_models import Observation


MACRO_PRECISION = 40
DEFAULT_RULES_PATH = CONFIG_DIR / "macro-rules-v1.json"


@dataclass(frozen=True)
class TransformResult:
    transform_id: str
    as_of: str
    known_at: str
    value: str | None
    status: str
    direction: str
    sample_size: int
    inputs: tuple[str, ...]
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class FeatureResult:
    feature_id: str
    as_of: str
    known_at: str
    value: str | None
    z_score: str | None
    percentile: str | None
    direction: str
    sample_size: int
    status: str
    missing: tuple[str, ...]
    inputs_hash: str
    transform_version: str


@dataclass(frozen=True)
class CompositeResult:
    composite_id: str
    as_of: str
    known_at: str
    value: str | None
    status: str
    contributions: dict[str, str]
    missing: tuple[str, ...]
    renormalized_weights: dict[str, str] | None
    inputs_hash: str
    version: str
    normalization: dict[str, object]


def _validation(message: str, **details: object) -> AppError:
    return macro_validation_failed(message, details=details)


def _load_rules() -> dict[str, object]:
    try:
        payload = json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise _validation(f"invalid macro rule registry: {DEFAULT_RULES_PATH}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != "1":
        raise _validation("macro rule registry schema_version must be '1'")
    return payload


def _rules(kind: str, key: str) -> dict[str, object] | None:
    for raw in _load_rules().get(kind, []):
        if isinstance(raw, dict) and raw.get(f"{kind[:-1]}_id", raw.get("composite_id")) == key:
            return raw
    return None


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: object) -> str:
    return sha256_bytes(_canonical(value).encode("utf-8"))


def _decimal(value: str | int | float | Decimal, field: str = "value") -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise _validation(f"{field} must be decimal") from None
    if not number.is_finite():
        raise _validation(f"{field} must be finite")
    return number


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _as_of_date(value: str) -> str:
    raw = str(value).strip()
    if len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10]).isoformat()
        except ValueError:
            pass
    raise _validation("as_of must start with an ISO date")


def _known_at(value: str) -> str:
    raw = str(value).strip().replace("Z", "+00:00")
    if len(raw) == 10:
        try:
            return datetime.combine(
                date.fromisoformat(raw), datetime.min.time(), tzinfo=timezone.utc
            ).isoformat()
        except ValueError:
            raise _validation("known_at must be an ISO date or timestamp with timezone") from None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise _validation("known_at must be an ISO timestamp with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _validation("known_at must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _observations(
    conn, series_id: str, as_of: str, known_at: str
) -> list[Observation]:
    return [
        item for item in series_as_of(conn, series_id, known_at)
        if item.period_end <= _as_of_date(as_of)
    ]


def _latest(
    conn, series_id: str, as_of: str, known_at: str
) -> Observation | None:
    values = _observations(conn, series_id, as_of, known_at)
    return values[-1] if values else None


def _observation_status(items: list[Observation]) -> str:
    return "unverified" if any(item.verification_status != "verified" for item in items) else "ready"


def _period_key(end: date, frequency: str) -> str:
    if frequency == "M":
        return end.isoformat()[:7]
    if frequency == "Q":
        return f"{end.year:04d}-Q{(end.month - 1) // 3 + 1}"
    return end.isoformat()


def _calendar_growth(conn, token: str, parts: list[str], as_of: str, known_at: str) -> TransformResult:
    operation, series_id = parts[:2]
    lag = int(parts[2]) if len(parts) == 3 else None
    if lag is not None and lag <= 0:
        raise _validation("calendar lag must be positive")

    def gap(reason: str, count: int) -> TransformResult:
        return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", count,
                               (series_id,), (series_id, reason))

    values = _observations(conn, series_id, as_of, known_at)
    if not values:
        return gap("missing_current_period", 0)
    frequency = conn.execute("SELECT frequency FROM analysis_series WHERE series_id=?", (series_id,)).fetchone()[0]
    if frequency not in {"D", "W", "M", "Q"} or (frequency == "Q" and operation == "mom"):
        return gap(f"unsupported_frequency:{frequency}:{operation}", 1)
    current_end = date.fromisoformat(values[-1].period_end)
    # Named rates refer to calendar months. An explicit lag counts units of the
    # registered frequency (calendar days, weeks, months or quarters).
    if lag is not None and frequency in {"D", "W"}:
        ordinal = current_end.toordinal() - lag * (7 if frequency == "W" else 1)
        if ordinal < 1:
            return gap("base_date_out_of_range", 1)
        base_end = date.fromordinal(ordinal)
    else:
        months = {"mom": 1, "qoq": 3, "yoy": 12}[operation] if lag is None else lag * (3 if frequency == "Q" else 1)
        year, month_index = divmod(current_end.year * 12 + current_end.month - 1 - months, 12)
        if year < 1:
            return gap("base_date_out_of_range", 1)
        month = month_index + 1
        base_end = date(year, month, min(current_end.day, monthrange(year, month)[1]))
    current_key = _period_key(current_end, frequency)
    base_key = _period_key(base_end, frequency)
    periods: dict[str, list[Observation]] = {current_key: [], base_key: []}
    for item in values:
        key = _period_key(date.fromisoformat(item.period_end), frequency)
        if key in periods:
            periods[key].append(item)
    for key, items in periods.items():
        if not items or items[0].verification_status == "missing":
            return gap(f"missing_period:{key}", 1)
        if len(items) > 1:
            return gap(f"ambiguous_period:{key}", 1)
    current, base = periods[current_key][0], periods[base_key][0]
    denominator = _decimal(base.value)
    if denominator == 0:
        return gap(f"zero_base:{base_key}", 2)
    result = (_decimal(current.value) / denominator - 1) * 100
    direction = "up" if result > 0 else "down" if result < 0 else "flat"
    return TransformResult(token, as_of, known_at, _text(result), _observation_status([current, base]),
                           direction, 2, (series_id,))


def _binary(
    conn, left_id: str, right_id: str, as_of: str, known_at: str, operation: str
) -> TransformResult:
    left = _latest(conn, left_id, as_of, known_at)
    right = _latest(conn, right_id, as_of, known_at)
    missing = tuple(
        series_id for series_id, item in ((left_id, left), (right_id, right))
        if item is None
    )
    if missing:
        return TransformResult(
            f"{operation}:{left_id}:{right_id}", as_of, known_at, None,
            "incomplete", "unknown", 0, (left_id, right_id), missing,
        )
    a = _decimal(left.value)  # type: ignore[union-attr]
    b = _decimal(right.value)  # type: ignore[union-attr]
    result = _binary_value(a, b, operation)
    if result is None:
        return TransformResult(
            f"{operation}:{left_id}:{right_id}", as_of, known_at, None,
            "incomplete", "unknown", 2, (left_id, right_id), (right_id,),
        )
    status = _observation_status([left, right])  # type: ignore[list-item]
    return TransformResult(
        f"{operation}:{left_id}:{right_id}", as_of, known_at, _text(result),
        status, "up" if result > 0 else "down" if result < 0 else "flat",
        2, (left_id, right_id),
    )


def _binary_value(a: Decimal, b: Decimal, operation: str) -> Decimal | None:
    if operation in ("spread", "real"):
        return a - b
    return a / b if b else None


def compute_transform(conn, transform_id: str, as_of: str, known_at: str) -> TransformResult:
    """Compute a named transform without writing a feature snapshot."""
    with localcontext(Context(prec=MACRO_PRECISION)):
        return _compute_transform(conn, transform_id, as_of, known_at)


def _compute_transform(conn, transform_id: str, as_of: str, known_at: str) -> TransformResult:
    try:
        token = str(transform_id).strip()
        parts = token.split(":")
        operation = parts[0]
        if operation == "level" and len(parts) == 2:
            series_id = parts[1]
            item = _latest(conn, series_id, as_of, known_at)
            if item is None:
                return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", 0, (series_id,), (series_id,))
            value = _decimal(item.value)
            return TransformResult(token, as_of, known_at, _text(value), _observation_status([item]), "up" if value > 0 else "down" if value < 0 else "flat", 1, (series_id,))
        if operation in {"spread", "ratio", "real"} and len(parts) == 3:
            return _binary(conn, parts[1], parts[2], as_of, known_at, operation)
        if operation in {"yoy", "mom", "qoq"} and len(parts) in {2, 3}:
            return _calendar_growth(conn, token, parts, as_of, known_at)
        if operation in {"rolling_z", "rolling_percentile"} and len(parts) == 3:
            series_id, window_raw = parts[1], parts[2]
            window = int(window_raw)
            if window <= 0:
                raise _validation("rolling window must be positive")
            values = _observations(conn, series_id, as_of, known_at)
            if len(values) < window:
                return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", len(values), (series_id,), (series_id,))
            sample = [_decimal(item.value) for item in values[-window:]]
            current = sample[-1]
            if operation == "rolling_z":
                mean = sum(sample, Decimal("0")) / Decimal(len(sample))
                variance = sum((item - mean) ** 2 for item in sample) / Decimal(len(sample))
                if variance == 0:
                    result = Decimal("0")
                else:
                    result = Decimal(str((float(current - mean) / math.sqrt(float(variance)))))
            else:
                result = Decimal(sum(item <= current for item in sample)) / Decimal(len(sample)) * Decimal("100")
            return TransformResult(token, as_of, known_at, _text(result), _observation_status(values[-window:]), "up" if result > 0 else "down" if result < 0 else "flat", len(sample), (series_id,))
        if operation == "diffusion" and len(parts) == 2:
            series_ids = tuple(item for item in parts[1].split(",") if item)
            if not series_ids:
                raise _validation("diffusion requires at least one series")
            signs: list[Decimal] = []
            missing: list[str] = []
            for series_id in series_ids:
                item = _latest(conn, series_id, as_of, known_at)
                if item is None:
                    missing.append(series_id)
                    continue
                value = _decimal(item.value)
                signs.append(Decimal("1") if value > 0 else Decimal("-1") if value < 0 else Decimal("0"))
            if missing:
                return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", len(signs), series_ids, tuple(missing))
            result = sum(signs, Decimal("0")) / Decimal(len(signs))
            available = [
                _latest(conn, series_id, as_of, known_at)
                for series_id in series_ids
            ]
            return TransformResult(token, as_of, known_at, _text(result), _observation_status([item for item in available if item is not None]), "up" if result > 0 else "down" if result < 0 else "flat", len(signs), series_ids)
        raise _validation(f"unsupported transform_id: {transform_id}")
    except AppError:
        raise
    except (ValueError, KeyError) as exc:
        raise _validation(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        raise from_exception(exc) from exc


def _find_feature(feature_id: str) -> dict[str, object]:
    item = _rules("features", feature_id)
    if item is None:
        raise _validation(f"unknown feature_id: {feature_id}")
    return item


def compute_feature(conn, feature_id: str, as_of: str, known_at: str) -> FeatureResult:
    rule = _find_feature(feature_id)
    transform_id = str(rule["transform_id"])
    as_of, known_at = _as_of_date(as_of), _known_at(known_at)
    transform = compute_transform(conn, transform_id, as_of, known_at)
    direction_rule = str(rule.get("direction", "higher_is_up"))
    direction = transform.direction
    if direction_rule == "lower_is_up":
        direction = {"up": "down", "down": "up", "flat": "flat", "unknown": "unknown"}[direction]
    inputs_hash = _hash({"transform": transform.__dict__, "rule": rule})
    result = FeatureResult(
        feature_id, as_of, known_at, transform.value, None, None,
        direction, transform.sample_size, transform.status, transform.missing,
        inputs_hash, str(rule.get("version", "1")),
    )
    with conn:
        inserted = conn.execute(
            "INSERT INTO analysis_features(feature_id, as_of, known_at, value, z_score, percentile, "
            "direction, sample_size, status, inputs_hash, transform_version, missing_json) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(feature_id, as_of, known_at) DO UPDATE SET inputs_hash = excluded.inputs_hash "
            "WHERE analysis_features.inputs_hash = excluded.inputs_hash",
            (
                result.feature_id, result.as_of, result.known_at, result.value, result.z_score,
                result.percentile, result.direction, result.sample_size, result.status,
                result.inputs_hash, result.transform_version, _canonical(list(result.missing)),
            ),
        )
        if not inserted.rowcount:
            raise _validation("feature already recorded with different inputs at this cutoff")
    return result


def _find_composite(composite_id: str) -> dict[str, object]:
    item = _rules("composites", composite_id)
    if item is None:
        raise _validation(f"unknown composite_id: {composite_id}")
    return item


def _component_history(conn, feature_id, day, cutoff, source_cache):
    """Use observed dates for every transform operand; a carried quote is not a new sample."""
    feature = _find_feature(feature_id)
    transform_id = str(feature["transform_id"])
    current = compute_transform(conn, transform_id, day, cutoff)
    operands = []
    for series_id in current.inputs:
        if series_id not in source_cache:
            source_cache[series_id] = {r.period_end: r for r in _observations(conn, series_id, day, cutoff)}
        operands.append(source_cache[series_id])
    source_hash = _hash([[r.content_sha256 for r in history.values()] for history in operands])
    seen = set().union(*(history.keys() for history in operands))
    aligned = set.intersection(*(set(history) for history in operands))
    operation = transform_id.split(":")[0]
    values = {}
    for period in sorted(aligned):
        rows = [history[period] for history in operands]
        if _observation_status(rows) != "ready":
            continue
        if operation == "level":
            value = _decimal(rows[0].value)
        elif operation in {"spread", "real", "ratio"}:
            value = _binary_value(_decimal(rows[0].value), _decimal(rows[1].value), operation)
        else:
            result = compute_transform(conn, transform_id, period, cutoff)
            value = _decimal(result.value) if result.status == "ready" and result.value is not None else None
        if value is not None:
            values[period] = value
    latest = max(seen, default=None)
    reason = "missing_current_period"
    if latest in aligned and latest not in values:
        reason = ("unverified_input" if any(h[latest].verification_status != "verified" for h in operands)
                  else "transform_unavailable")
    return values, latest, reason, _hash([feature, source_hash])


def _standardize(conn, weights, day, cutoff, window):
    histories = {}
    components = {}
    source_cache = {}
    latest = {}
    unavailable = {}
    for key, weight in weights.items():
        detail = components[key] = {"weight": _text(weight)}
        if weight == 0:
            detail["reason"] = "zero_weight"
            continue
        history, last_period, unavailable[key], source_hash = _component_history(conn, key, day, cutoff, source_cache)
        histories[key] = history
        detail.update(verified_periods=len(history), last_input_period=last_period, inputs_hash=source_hash)
        if last_period is not None:
            latest[key] = last_period
    target = max(latest.values(), default=None)
    active = []
    for key, history in histories.items():
        detail = components[key]
        if target not in history:
            detail["reason"] = unavailable[key] if latest.get(key) == target else "missing_current_period"
        elif len(history) < 2:
            detail["reason"] = "insufficient_samples"
        elif len(set(history.values())) < 2:
            detail["reason"] = "zero_variance"
        else:
            active.append(key)
        detail["current"] = _text(history.get(target))

    periods = []
    scores = {}
    while active:
        periods = sorted(set.intersection(*(set(histories[key]) for key in active)))
        if len(periods) < 2:
            for key in active:
                components[key]["reason"] = "insufficient_common_periods"
            break
        flat = [key for key in active if len({histories[key][period] for period in periods}) == 1]
        if flat:
            for key in flat:
                components[key]["reason"] = "zero_variance_on_common_periods"
            active = [key for key in active if key not in flat]
            continue
        for key in active:
            sample = [histories[key][period] for period in periods]
            mean = sum(sample) / len(sample)
            std = (sum((value - mean) ** 2 for value in sample) / len(sample)).sqrt()
            scores[key] = (sample[-1] - mean) / std
            components[key].update(mean=_text(mean), population_stddev=_text(std), z_score=_text(scores[key]))
        break
    return scores, dict(window=window, target_period=target, periods=periods,
                        sample_size=len(periods), components=components)


def compute_composite(conn, composite_id: str, as_of: str, known_at: str) -> CompositeResult:
    with localcontext(Context(prec=MACRO_PRECISION)):
        return _compute_composite(conn, composite_id, as_of, known_at)


def _compute_composite(conn, composite_id: str, as_of: str, known_at: str) -> CompositeResult:
    rule = _find_composite(composite_id)
    day, cutoff = _as_of_date(as_of), _known_at(known_at)
    frozen = conn.execute(
        "SELECT * FROM analysis_composite_values WHERE composite_id=? AND as_of=? AND known_at=?",
        (composite_id, day, cutoff),
    ).fetchone()
    if frozen:
        payload = json.loads(frozen["contribution_json"])
        if "normalization" not in payload:
            # v1 stored raw weighted values and no sample. Its original report stays replayable.
            return CompositeResult(composite_id, day, cutoff, frozen["value"], frozen["status"],
                                   payload, tuple(json.loads(frozen["missing_json"])),
                                   json.loads(frozen["renormalized_weights_json"] or "null"),
                                   frozen["inputs_hash"], "1", {})
    components = rule.get("components")
    if not isinstance(components, list) or not components:
        raise _validation(f"composite {composite_id} has no components")
    window = rule.get("standardization_window")
    if rule.get("method") != "weighted_zscore" or window != "all_visible_common_periods":
        raise _validation("unsupported composite method or standardization window")
    weights = {}
    for component in components:
        if not isinstance(component, dict):
            raise _validation(f"invalid component in {composite_id}")
        key = str(component.get("feature_id") or "")
        weights[key] = _decimal(component.get("weight", "0"), "weight")
        compute_feature(conn, key, day, cutoff)
    scores, normalization = _standardize(conn, weights, day, cutoff, window)
    missing = tuple(key for key in weights if weights[key] != 0 and key not in scores)
    policy = str(rule.get("missing_policy", "fail"))
    renormalized = None
    contributions = {}
    value, status = None, "incomplete"
    total_weight = sum(weights[key] for key in scores)
    if scores and (not missing or (policy == "renormalize" and total_weight != 0)):
        effective = {key: weights[key] / total_weight if missing else weights[key] for key in scores}
        if missing:
            renormalized = {key: _text(weight) for key, weight in effective.items()}
        amounts = {key: score * effective[key] for key, score in scores.items()}
        amounts.update((key, Decimal(0)) for key, weight in weights.items() if weight == 0)
        contributions = {key: _text(v) for key, v in amounts.items()}
        value, status = _text(sum(amounts.values())), "ready"
    inputs_hash = _hash({"rule": rule, "as_of": day, "known_at": cutoff, "normalization": normalization})
    result = CompositeResult(composite_id, day, cutoff, value, status, contributions, missing,
                             renormalized, inputs_hash, str(rule["version"]), normalization)
    component_ids = [str(item["feature_id"]) for item in components]
    with conn:
        conn.execute(
            "INSERT INTO analysis_composites(composite_id, name, method, component_ids_json, "
            "weights_json, missing_policy, version, status, definition_sha256) VALUES(?, ?, ?, ?, ?, ?, ?, 'active', ?) "
            "ON CONFLICT(composite_id) DO UPDATE SET component_ids_json = excluded.component_ids_json, "
            "weights_json = excluded.weights_json, missing_policy = excluded.missing_policy, version = excluded.version, "
            "definition_sha256 = excluded.definition_sha256",
            (
                composite_id, str(rule.get("name", composite_id)), str(rule.get("method", "weighted_zscore")),
                _canonical(component_ids), _canonical({key: _text(value) for key, value in weights.items()}),
                policy, result.version, _hash(rule),
            ),
        )
        inserted = conn.execute(
            "INSERT INTO analysis_composite_values(composite_id, as_of, known_at, value, status, "
            "contribution_json, missing_json, renormalized_weights_json, inputs_hash) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(composite_id, as_of, known_at) DO UPDATE SET inputs_hash = excluded.inputs_hash "
            "WHERE analysis_composite_values.inputs_hash = excluded.inputs_hash",
            (
                composite_id, result.as_of, result.known_at, result.value, result.status,
                _canonical(dict(version=result.version, contributions=result.contributions, normalization=normalization)),
                _canonical(list(result.missing)),
                None if result.renormalized_weights is None else _canonical(result.renormalized_weights),
                result.inputs_hash,
            ),
        )
        if not inserted.rowcount:
            raise _validation("composite already recorded with different inputs at this cutoff")
    return result
