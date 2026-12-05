"""Deterministic point-in-time macro transforms, features and composites."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, getcontext
from typing import Mapping

from .app.errors import AppError, from_exception, macro_validation_failed
from .config_paths import CONFIG_DIR
from .ids import sha256_bytes
from .macro_data import series_as_of
from .macro_models import Observation


getcontext().prec = 40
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
    if operation == "spread" or operation == "real":
        result = a - b
    else:
        if b == 0:
            return TransformResult(
                f"{operation}:{left_id}:{right_id}", as_of, known_at, None,
                "incomplete", "unknown", 2, (left_id, right_id), (right_id,),
            )
        result = a / b
    status = _observation_status([left, right])  # type: ignore[list-item]
    return TransformResult(
        f"{operation}:{left_id}:{right_id}", as_of, known_at, _text(result),
        status, "up" if result > 0 else "down" if result < 0 else "flat",
        2, (left_id, right_id),
    )


def compute_transform(conn, transform_id: str, as_of: str, known_at: str) -> TransformResult:
    """Compute a named transform without writing a feature snapshot."""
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
            series_id = parts[1]
            lag = int(parts[2]) if len(parts) == 3 else (12 if operation == "yoy" else 1)
            if operation == "qoq" and len(parts) == 2:
                lag = 3
            values = _observations(conn, series_id, as_of, known_at)
            if len(values) <= lag:
                return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", len(values), (series_id,), (series_id,))
            current = _decimal(values[-1].value)
            previous = _decimal(values[-1 - lag].value)
            if previous == 0:
                return TransformResult(token, as_of, known_at, None, "incomplete", "unknown", len(values), (series_id,), (series_id,))
            result = (current / previous - Decimal("1")) * Decimal("100")
            return TransformResult(token, as_of, known_at, _text(result), _observation_status(values), "up" if result > 0 else "down" if result < 0 else "flat", len(values), (series_id,))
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


def compute_composite(conn, composite_id: str, as_of: str, known_at: str) -> CompositeResult:
    rule = _find_composite(composite_id)
    components = rule.get("components")
    if not isinstance(components, list) or not components:
        raise _validation(f"composite {composite_id} has no components")
    features: dict[str, FeatureResult] = {}
    weights: dict[str, Decimal] = {}
    for component in components:
        if not isinstance(component, dict):
            raise _validation(f"invalid component in {composite_id}")
        feature_id = str(component.get("feature_id") or "")
        features[feature_id] = compute_feature(conn, feature_id, as_of, known_at)
        weights[feature_id] = _decimal(component.get("weight", "0"), "weight")
    missing = tuple(feature_id for feature_id, feature in features.items() if feature.status != "ready" or feature.value is None)
    policy = str(rule.get("missing_policy", "fail"))
    active = [feature_id for feature_id in features if feature_id not in missing]
    renormalized: dict[str, str] | None = None
    if missing and policy == "fail":
        value = None
        status = "incomplete"
        contributions: dict[str, str] = {}
    else:
        active_weight_total = sum((weights[key] for key in active), Decimal("0"))
        if not active or active_weight_total == 0:
            value = None
            status = "incomplete"
            contributions = {}
        else:
            effective = {
                key: (weights[key] / active_weight_total if missing else weights[key])
                for key in active
            }
            if missing:
                renormalized = {key: _text(value) or "0" for key, value in effective.items()}
            contributions = {
                key: _text(_decimal(features[key].value or "0") * effective[key]) or "0"
                for key in active
            }
            total = sum((_decimal(item) for item in contributions.values()), Decimal("0"))
            value = _text(total)
            status = "ready" if not missing or policy == "renormalize" else "incomplete"
    inputs_hash = _hash({
        "rule": rule,
        "features": {key: feature.__dict__ for key, feature in features.items()},
    })
    result = CompositeResult(
        composite_id, as_of[:10], _known_at(known_at), value, status,
        contributions, missing, renormalized, inputs_hash, str(rule.get("version", "1")),
    )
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
                _canonical(result.contributions), _canonical(list(result.missing)),
                None if result.renormalized_weights is None else _canonical(result.renormalized_weights),
                result.inputs_hash,
            ),
        )
        if not inserted.rowcount:
            raise _validation("composite already recorded with different inputs at this cutoff")
    return result
