"""Point-in-time macro replay and walk-forward rule quality reports.

This module evaluates information availability and rule stability.  It does
not turn historical classification accuracy into an investment-return claim or
an order permission.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

from .app.errors import macro_validation_failed
from .ids import sha256_bytes, stable_id


EVALUATION_MODEL_VERSION = "macro-evaluation-v1"


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _decimal_text(value: Decimal | int | float) -> str:
    number = Decimal(str(value))
    if number == number.to_integral_value():
        return str(number.quantize(Decimal("1")))
    return format(number.normalize(), "f")


def _as_of(value: object) -> tuple[str, datetime]:
    raw = str(value or "").strip().replace("Z", "+00:00")
    if not raw:
        raise macro_validation_failed("as_of must be an ISO date or timestamp")
    try:
        if len(raw) == 10:
            day = date.fromisoformat(raw)
            return day.isoformat(), datetime.combine(day, time.max, tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise macro_validation_failed("as_of must be an ISO date or timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise macro_validation_failed("as_of must include a timezone")
    parsed = parsed.astimezone(timezone.utc)
    return parsed.date().isoformat(), parsed


def _period(value: object) -> str:
    try:
        return date.fromisoformat(str(value).strip()[:10]).isoformat()
    except ValueError:
        raise macro_validation_failed("evaluation period must be an ISO date") from None


def _window(value: Sequence[object]) -> tuple[str, str]:
    if len(value) != 2:
        raise macro_validation_failed("evaluation windows require start and end dates")
    start, end = _period(value[0]), _period(value[1])
    if start > end:
        raise macro_validation_failed("evaluation window start cannot be after end")
    return start, end


def _timestamp(value: object, default: datetime) -> datetime:
    if value is None or not str(value).strip():
        return default
    raw = str(value).strip().replace("Z", "+00:00")
    try:
        if len(raw) == 10:
            parsed = datetime.combine(date.fromisoformat(raw), time.max, tzinfo=timezone.utc)
        else:
            parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise macro_validation_failed("sample known_at must be an ISO date or timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise macro_validation_failed("sample known_at must include a timezone")
    return parsed.astimezone(timezone.utc)


def _binary(value: object, field: str) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in (0, 1):
        return value
    if isinstance(value, str) and value.strip().lower() in {"0", "1"}:
        return int(value.strip())
    raise macro_validation_failed(f"sample {field} must be binary")


@dataclass(frozen=True)
class ReplayStateReport:
    model_id: str
    as_of: str
    status: str
    model_version: str
    available_features: tuple[str, ...]
    blocked_features: tuple[str, ...]
    missing_features: tuple[str, ...]
    sample_count: int
    missing_count: int
    inputs_hash: str
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "as_of": self.as_of,
            "status": self.status,
            "model_version": self.model_version,
            "available_features": list(self.available_features),
            "blocked_features": list(self.blocked_features),
            "missing_features": list(self.missing_features),
            "sample_count": self.sample_count,
            "missing_count": self.missing_count,
            "inputs_hash": self.inputs_hash,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class RuleQualityReport:
    rule_id: str
    status: str
    rule_version: str
    model_version: str
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    train_sample_count: int
    test_sample_count: int
    train_missing_count: int
    test_missing_count: int
    train_coverage: str
    test_coverage: str
    false_positive_count: int
    false_negative_count: int
    invalidation_periods: tuple[str, ...]
    train_accuracy: str | None
    test_accuracy: str | None
    baseline_accuracy: str | None
    inputs_hash: str
    metrics: dict[str, Any]

    @property
    def sample_count(self) -> int:
        return self.train_sample_count + self.test_sample_count

    @property
    def missing_count(self) -> int:
        return self.train_missing_count + self.test_missing_count

    def to_dict(self) -> dict[str, Any]:
        classification = {
            "train_accuracy": self.train_accuracy,
            "test_accuracy": self.test_accuracy,
            "train_sample_count": self.train_sample_count,
            "test_sample_count": self.test_sample_count,
            "train_coverage": self.train_coverage,
            "test_coverage": self.test_coverage,
        }
        stability = {
            "status": self.status,
            "baseline_accuracy": self.baseline_accuracy,
            "false_positive_count": self.false_positive_count,
            "false_negative_count": self.false_negative_count,
            "invalidation_periods": list(self.invalidation_periods),
            "missing_count": self.missing_count,
        }
        return {
            "rule_id": self.rule_id,
            "status": self.status,
            "rule_version": self.rule_version,
            "model_version": self.model_version,
            "train_window": {"start": self.train_start, "end": self.train_end},
            "test_window": {"start": self.test_start, "end": self.test_end},
            "sample_count": self.sample_count,
            "missing_count": self.missing_count,
            "train_missing_count": self.train_missing_count,
            "test_missing_count": self.test_missing_count,
            "coverage": {"train": self.train_coverage, "test": self.test_coverage},
            "false_positive_count": self.false_positive_count,
            "false_negative_count": self.false_negative_count,
            "invalidation_periods": list(self.invalidation_periods),
            "inputs_hash": self.inputs_hash,
            "state_classification_quality": classification,
            "directional_rule_stability": stability,
            "metrics": self.metrics,
        }


def feature_health_rows(conn, day: str | None = None, cutoff: str | None = None):
    """One visible vintage per feature/business day; older warnings remain replayable."""
    params = {"day": day, "cutoff": cutoff}
    visible = "WHERE (:day IS NULL OR as_of <= :day) AND (:cutoff IS NULL OR known_at <= :cutoff)"
    features = f"""WITH features AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY feature_id, as_of ORDER BY known_at DESC) AS rn
        FROM analysis_features {visible}
    ) """
    insufficient = conn.execute(features + """
        SELECT feature_id, as_of, status, sample_size FROM features
        WHERE rn = 1 AND (status IN ('incomplete', 'unknown') OR sample_size = 0)
        ORDER BY feature_id, as_of""", params).fetchall()
    blocked = conn.execute(features + f""", composites AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY composite_id, as_of ORDER BY known_at DESC) AS rn
        FROM analysis_composite_values {visible}
    )
        SELECT feature_id, as_of, status FROM features WHERE rn = 1 AND status = 'blocked'
        UNION ALL SELECT composite_id, as_of, status FROM composites WHERE rn = 1 AND status = 'blocked'
        UNION ALL SELECT rule_id, test_end, status FROM analysis_rule_evaluations WHERE status = 'blocked'
            AND (:cutoff IS NULL OR created_at <= :cutoff) AND (:day IS NULL OR test_end <= :day)
        ORDER BY 1,2""", params).fetchall()
    return insufficient, blocked


def replay_state(
    conn: sqlite3.Connection, model_id: str, as_of: str
) -> ReplayStateReport:
    """Replay one stored feature/state using only information known by ``as_of``."""
    token = str(model_id or "").strip()
    if not token:
        raise macro_validation_failed("model_id must be nonempty")
    target_day, cutoff = _as_of(as_of)
    # Both v5 and v6 writers normalize known_at to UTC before storing it.
    visible = conn.execute(
        "SELECT as_of, known_at, sample_size, status, inputs_hash, transform_version, missing_json "
        "FROM analysis_features WHERE feature_id = ? AND as_of <= ? AND known_at <= ? "
        "ORDER BY as_of DESC, known_at DESC LIMIT 1",
        (token, target_day, cutoff.isoformat()),
    ).fetchone()
    if visible is None:
        detail = {"reason": "feature_missing", "candidate_count": 0}
        inputs_hash = sha256_bytes(_canonical({"model_id": token, "as_of": target_day, "detail": detail}).encode("utf-8"))
        return ReplayStateReport(
            token, target_day, "incomplete", EVALUATION_MODEL_VERSION, (), (), (token,),
            0, 1, inputs_hash, detail,
        )

    row_status = str(visible["status"])
    status = "ready" if row_status == "ready" else "unverified" if row_status == "unverified" else "blocked"
    detail = {
        "as_of": visible["as_of"],
        "known_at": visible["known_at"],
        "feature_status": row_status,
        "transform_version": visible["transform_version"],
        "missing": json.loads(visible["missing_json"] or "[]"),
    }
    return ReplayStateReport(
        token, target_day, status, EVALUATION_MODEL_VERSION,
        (token,) if status in {"ready", "unverified"} else (),
        (token,) if status == "blocked" else (),
        () if status in {"ready", "unverified"} else (token,),
        int(visible["sample_size"]),
        0 if status in {"ready", "unverified"} else 1,
        str(visible["inputs_hash"]),
        detail,
    )


def _sample_groups(
    samples: Iterable[Mapping[str, object]],
    train: tuple[str, str],
    test: tuple[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    groups: tuple[list[dict[str, Any]], list[dict[str, Any]]] = ([], [])
    for raw in samples:
        if not isinstance(raw, Mapping):
            raise macro_validation_failed("evaluation samples must be mappings")
        period = _period(raw.get("period"))
        target = 0 if train[0] <= period <= train[1] else 1 if test[0] <= period <= test[1] else -1
        if target < 0:
            continue
        row = dict(raw)
        row["period"] = period
        row["_group"] = target
        groups[target].append(row)
    return groups


def _prepare_group(rows: Sequence[Mapping[str, object]], window_end: str) -> tuple[list[dict[str, Any]], int]:
    cutoff = datetime.combine(date.fromisoformat(window_end), time.max, tzinfo=timezone.utc)
    prepared: list[dict[str, Any]] = []
    missing = 0
    for raw in rows:
        try:
            prediction = _binary(raw.get("prediction"), "prediction")
            actual = _binary(raw.get("actual"), "actual")
            known_at = _timestamp(raw.get("known_at"), cutoff)
        except Exception:
            missing += 1
            continue
        if known_at > cutoff:
            missing += 1
            continue
        prepared.append({
            "period": str(raw["period"]),
            "prediction": prediction,
            "actual": actual,
            "invalidated": bool(raw.get("invalidated", False)),
            "verification_status": str(raw.get("verification_status", "verified")),
        })
    return prepared, missing


def _accuracy(rows: Sequence[Mapping[str, Any]]) -> str | None:
    if not rows:
        return None
    correct = sum(int(row["prediction"] == row["actual"]) for row in rows)
    return _decimal_text(Decimal(correct) / Decimal(len(rows)))


def _majority(rows: Sequence[Mapping[str, Any]]) -> int | None:
    if not rows:
        return None
    ones = sum(int(row["actual"] == 1) for row in rows)
    zeros = len(rows) - ones
    return 1 if ones > zeros else 0


def _coverage(visible_count: int, total_count: int) -> str:
    if total_count == 0:
        return "0"
    return _decimal_text(Decimal(visible_count) / Decimal(total_count))


def evaluate_rule_stability(
    conn: sqlite3.Connection,
    rule_id: str,
    samples: Iterable[Mapping[str, object]],
    train_window: Sequence[object],
    test_window: Sequence[object],
    *,
    rule_version: str = "macro-rule-v1",
) -> RuleQualityReport:
    """Evaluate classification quality and directional stability separately."""
    rule = str(rule_id or "").strip()
    if not rule:
        raise macro_validation_failed("rule_id must be nonempty")
    train, test = _window(train_window), _window(test_window)
    normalized_samples = [dict(sample) for sample in samples]
    groups = _sample_groups(normalized_samples, train, test)
    train_rows, train_missing = _prepare_group(groups[0], train[1])
    test_rows, test_missing = _prepare_group(groups[1], test[1])
    all_missing = train_missing + test_missing
    train_accuracy = _accuracy(train_rows)
    test_accuracy = _accuracy(test_rows)
    majority = _majority(train_rows)
    baseline_accuracy = None
    if majority is not None and test_rows:
        baseline_accuracy = _decimal_text(
            Decimal(sum(int(row["actual"] == majority) for row in test_rows)) / Decimal(len(test_rows))
        )
    false_positive_count = sum(
        int(row["prediction"] == 1 and row["actual"] == 0) for row in test_rows
    )
    false_negative_count = sum(
        int(row["prediction"] == 0 and row["actual"] == 1) for row in test_rows
    )
    invalidation_periods = tuple(
        row["period"] for row in test_rows if row["invalidated"]
    )
    if all_missing:
        status = "blocked"
    elif not train_rows or not test_rows:
        status = "incomplete"
    elif (
        train_accuracy is not None
        and test_accuracy is not None
        and Decimal(train_accuracy) >= Decimal("0.75")
        and (
            Decimal(test_accuracy) < Decimal("0.5")
            or (
                baseline_accuracy is not None
                and Decimal(test_accuracy) < Decimal(baseline_accuracy)
            )
        )
    ):
        status = "unstable"
    elif any(row["verification_status"] != "verified" for row in (*train_rows, *test_rows)):
        status = "unverified"
    else:
        status = "ready"
    canonical_samples = [
        {str(key): value for key, value in sorted(sample.items(), key=lambda item: str(item[0]))}
        for sample in normalized_samples
    ]
    inputs_hash = sha256_bytes(_canonical({
        "rule_id": rule,
        "rule_version": rule_version,
        "train_window": train,
        "test_window": test,
        "samples": canonical_samples,
    }).encode("utf-8"))
    metrics: dict[str, Any] = {
        "train_accuracy": train_accuracy,
        "test_accuracy": test_accuracy,
        "baseline_accuracy": baseline_accuracy,
        "train_total_count": len(groups[0]),
        "test_total_count": len(groups[1]),
        "train_missing_count": train_missing,
        "test_missing_count": test_missing,
        "missing_count": all_missing,
        "train_coverage": _coverage(len(train_rows), len(groups[0])),
        "test_coverage": _coverage(len(test_rows), len(groups[1])),
        "state_quality_label": "classification_accuracy",
        "directional_quality_label": "sample_out_of_sample_stability",
        "investment_performance_proof": False,
    }
    report = RuleQualityReport(
        rule, status, rule_version, EVALUATION_MODEL_VERSION,
        train[0], train[1], test[0], test[1], len(train_rows), len(test_rows),
        train_missing, test_missing, metrics["train_coverage"], metrics["test_coverage"],
        false_positive_count, false_negative_count, invalidation_periods,
        train_accuracy, test_accuracy, baseline_accuracy, inputs_hash, metrics,
    )
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn.execute(
        "INSERT INTO analysis_rule_evaluations(evaluation_id, rule_id, train_start, train_end, "
        "test_start, test_end, sample_count, coverage, false_positive_count, false_negative_count, "
        "status, metrics_json, inputs_hash, model_version, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(evaluation_id) DO UPDATE SET status=excluded.status, metrics_json=excluded.metrics_json, "
        "sample_count=excluded.sample_count, coverage=excluded.coverage, false_positive_count=excluded.false_positive_count, "
        "false_negative_count=excluded.false_negative_count, created_at=excluded.created_at",
        (
            stable_id("macro_eval", rule, train, test, inputs_hash), rule, train[0], train[1],
            test[0], test[1], report.sample_count, report.test_coverage,
            false_positive_count, false_negative_count, status, _canonical(report.to_dict()),
            inputs_hash, rule_version, now,
        ),
    )
    conn.commit()
    return report


def walk_forward_rule(
    conn: sqlite3.Connection,
    rule_id: str,
    train_window: Sequence[object],
    test_window: Sequence[object],
    *,
    samples: Iterable[Mapping[str, object]] | None = None,
    rule_version: str = "macro-rule-v1",
) -> RuleQualityReport:
    """Run one deterministic train/test split.

    Sample rows are supplied by the rule adapter because the v5 schema stores
    evaluation results, not an untyped second copy of raw market labels.
    Omitting them intentionally produces a blocked report rather than silently
    treating an empty dataset as a successful backtest.
    """
    source = list(samples or [])
    return evaluate_rule_stability(
        conn, rule_id, source, train_window, test_window, rule_version=rule_version
    )

