"""Point-in-time macro observations and release facts.

The module treats a published value as immutable evidence. Revisions are new
rows, and all reads are explicitly bounded by the timestamp at which the
value became knowable.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping

from .app import audit
from .app.errors import AppError, from_exception, macro_validation_failed
from .app.ports import Actor, Clock, new_id
from .app.uow import write_unit
from .ids import sha256_bytes, stable_id
from .macro_models import (
    IndicatorDefinition,
    Observation,
    Release,
    SUPPORTED_VERIFICATION_STATUSES,
    canonical_observation_hash,
    indicator_definition,
    load_indicator_registry,
    load_research_registry,
)


@dataclass(frozen=True)
class IngestResult:
    inserted: int
    duplicates: int
    content_sha256: str
    observation_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReleaseIngestResult:
    inserted: int
    duplicates: int
    content_sha256: str
    release_ids: tuple[str, ...] = ()


def _validation(message: str, **details: object) -> AppError:
    return macro_validation_failed(message, details=details)


def _aware_timestamp(value: object, field: str) -> tuple[datetime, str]:
    raw = str(value or "").strip()
    if not raw:
        raise _validation(f"{field} must be nonempty")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise _validation(f"{field} must be an ISO-8601 timestamp with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise _validation(f"{field} must include a timezone")
    normalized = parsed.astimezone(timezone.utc)
    return normalized, normalized.isoformat()


def _as_of(value: object) -> datetime:
    raw = str(value or "").strip()
    if not raw:
        raise _validation("as_of must be nonempty")
    try:
        if len(raw) == 10:
            return datetime.combine(date.fromisoformat(raw), time.max, tzinfo=timezone.utc)
        parsed, _ = _aware_timestamp(raw, "as_of")
        return parsed
    except ValueError:
        raise _validation("as_of must be an ISO date or timestamp") from None


def _period_date(value: object, field: str) -> str:
    raw = str(value or "").strip()
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        raise _validation(f"{field} must be an ISO date") from None


def _decimal_text(value: object, field: str) -> str:
    raw = str(value if value is not None else "").strip().replace(",", "")
    if not raw:
        raise _validation(f"{field} must be a decimal")
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise _validation(f"{field} must be a decimal") from None
    if not number.is_finite():
        raise _validation(f"{field} must be finite")
    return format(number, "f")


def _definition(conn: sqlite3.Connection, series_id: str) -> IndicatorDefinition:
    registry = load_indicator_registry()
    if series_id not in registry.definitions:
        registry = load_research_registry()
    try:
        definition = indicator_definition(registry, series_id)
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    return definition


def _ensure_series(conn: sqlite3.Connection, definition: IndicatorDefinition) -> None:
    row = conn.execute(
        "SELECT definition_sha256 FROM analysis_series WHERE series_id = ?",
        (definition.series_id,),
    ).fetchone()
    if row is not None:
        if row["definition_sha256"] != definition.definition_sha256:
            raise _validation(
                f"series definition changed: {definition.series_id}",
                series_id=definition.series_id,
            )
        return
    conn.execute(
        "INSERT INTO analysis_series(series_id, name, scope_type, scope_id, category, "
        "frequency, unit, seasonal_adjustment, source, source_url, license, "
        "publication_lag_days, revision_policy, verification_status, definition_sha256) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            definition.series_id,
            definition.name,
            definition.scope_type,
            definition.scope_id,
            definition.category,
            definition.frequency,
            definition.unit,
            definition.seasonal_adjustment,
            definition.source,
            definition.source_url,
            definition.license,
            definition.publication_lag_days,
            definition.revision_policy,
            definition.verification_status,
            definition.definition_sha256,
        ),
    )


def _normalize_observation(
    definition: IndicatorDefinition,
    record: Mapping[str, object],
    *,
    now: datetime,
) -> dict[str, object]:
    period_end = _period_date(record.get("period_end"), "period_end")
    period_start_raw = str(record.get("period_start") or "").strip()
    period_start = None if not period_start_raw else _period_date(period_start_raw, "period_start")
    revision = record.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise _validation("revision must be a nonnegative integer")
    value = _decimal_text(record.get("value"), "value")
    published_dt, published_at = _aware_timestamp(record.get("published_at"), "published_at")
    known_dt, known_at = _aware_timestamp(record.get("known_at"), "known_at")
    if published_dt > known_dt:
        raise _validation("published_at cannot be later than known_at")
    if known_dt > now:
        raise _validation("known_at cannot be in the future")
    source_record_id = str(record.get("source_record_id") or "").strip()
    if not source_record_id:
        raise _validation("source_record_id must be nonempty")
    source_name = str(record.get("source_name") or definition.source).strip()
    if not source_name:
        raise _validation("source_name must be nonempty")
    supplied_unit = str(record.get("unit") or "").strip()
    if supplied_unit and supplied_unit != definition.unit:
        raise _validation(
            f"unit mismatch: expected {definition.unit}, got {supplied_unit}",
            expected_unit=definition.unit,
            actual_unit=supplied_unit,
        )
    supplied_frequency = str(record.get("frequency") or "").strip()
    if supplied_frequency and supplied_frequency != definition.frequency:
        raise _validation(
            f"frequency mismatch: expected {definition.frequency}, got {supplied_frequency}",
            expected_frequency=definition.frequency,
            actual_frequency=supplied_frequency,
        )
    status = str(record.get("verification_status") or "unverified").strip()
    if status not in {"verified", "unverified", "missing"}:
        raise _validation(f"unsupported observation verification_status: {status}")
    normalized = {
        "series_id": definition.series_id,
        "period_start": period_start,
        "period_end": period_end,
        "revision": revision,
        "value": value,
        "published_at": published_at,
        "known_at": known_at,
        "source_record_id": source_record_id,
        "source_name": source_name,
        "verification_status": status,
    }
    normalized["content_sha256"] = canonical_observation_hash(normalized)
    return normalized


def _batch_hash(records: Iterable[Mapping[str, object]]) -> str:
    payload = json.dumps(
        list(records), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return sha256_bytes(payload)


def ingest_observations(
    conn: sqlite3.Connection,
    clock: Clock,
    actor: Actor,
    series_id: str,
    records: Iterable[Mapping[str, object]],
    request_id: str | None = None,
    *,
    manage_transaction: bool = True,
) -> IngestResult:
    """Validate and append immutable observations, atomically with audit."""
    try:
        definition = _definition(conn, series_id)
        now, _ = _aware_timestamp(clock.now().isoformat(), "clock.now")
        normalized = [
            _normalize_observation(definition, record, now=now)
            for record in records
        ]
        batch_hash = _batch_hash(normalized)
        inserted_ids: list[str] = []
        duplicates = 0
        if not manage_transaction and not conn.in_transaction:
            raise ValueError("caller must hold a write transaction")
        with write_unit(conn) if manage_transaction else nullcontext():
            _ensure_series(conn, definition)
            for item in normalized:
                existing = conn.execute(
                    "SELECT observation_id, content_sha256 FROM analysis_observations "
                    "WHERE series_id = ? AND period_end = ? AND revision = ? "
                    "AND source_record_id = ?",
                    (
                        item["series_id"], item["period_end"], item["revision"],
                        item["source_record_id"],
                    ),
                ).fetchone()
                if existing is not None:
                    if existing["content_sha256"] != item["content_sha256"]:
                        raise _validation(
                            "immutable observation conflict for source_record_id",
                            source_record_id=item["source_record_id"],
                        )
                    duplicates += 1
                    continue
                observation_id = stable_id(
                    "macro_obs",
                    item["series_id"],
                    item["period_end"],
                    item["revision"],
                    item["source_record_id"],
                    item["content_sha256"],
                )
                conn.execute(
                    "INSERT INTO analysis_observations(observation_id, series_id, period_start, "
                    "period_end, revision, value, published_at, known_at, source_record_id, "
                    "source_name, verification_status, content_sha256) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        observation_id,
                        item["series_id"], item["period_start"], item["period_end"],
                        item["revision"], item["value"], item["published_at"],
                        item["known_at"], item["source_record_id"], item["source_name"],
                        item["verification_status"], item["content_sha256"],
                    ),
                )
                inserted_ids.append(observation_id)
            audit.record(
                conn,
                actor=actor,
                action="macro.observations.ingest",
                subject_type="macro_series",
                subject_id=definition.series_id,
                occurred_at=clock.now().isoformat(),
                request_id=request_id,
                detail={
                    "series_id": definition.series_id,
                    "source_names": list(dict.fromkeys(
                        str(item["source_name"]) for item in normalized
                    )),
                    "inserted": len(inserted_ids),
                    "duplicates": duplicates,
                    "content_sha256": batch_hash,
                },
            )
        return IngestResult(len(inserted_ids), duplicates, batch_hash, tuple(inserted_ids))
    except AppError:
        raise
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        raise from_exception(exc) from exc


def _observation_from_row(row: sqlite3.Row) -> Observation:
    return Observation(
        series_id=row["series_id"],
        period_end=row["period_end"],
        revision=row["revision"],
        value=row["value"],
        published_at=row["published_at"],
        known_at=row["known_at"],
        source_record_id=row["source_record_id"],
        verification_status=row["verification_status"],
        content_sha256=row["content_sha256"],
    )


def series_as_of(
    conn: sqlite3.Connection, series_id: str, as_of: str
) -> tuple[Observation, ...]:
    try:
        definition = _definition(conn, series_id)
        cutoff = _as_of(as_of).isoformat()
        rows = conn.execute(
            "SELECT series_id, period_end, revision, value, published_at, known_at, "
            "source_record_id, verification_status, content_sha256 "
            "FROM analysis_observations WHERE series_id = ? AND known_at <= ? "
            "ORDER BY period_end, revision DESC, known_at DESC, source_record_id DESC",
            (definition.series_id, cutoff),
        ).fetchall()
    except AppError:
        raise
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    chosen: dict[str, sqlite3.Row] = {}
    for row in rows:
        chosen.setdefault(row["period_end"], row)
    return tuple(_observation_from_row(chosen[key]) for key in sorted(chosen))


def latest_known(
    conn: sqlite3.Connection, series_id: str, as_of: str
) -> tuple[Observation, ...]:
    return series_as_of(conn, series_id, as_of)


def _normalize_release(
    definition: IndicatorDefinition,
    record: Mapping[str, object],
    *,
    now: datetime,
) -> dict[str, object]:
    period_end = _period_date(record.get("period_end"), "period_end")
    release_id = str(record.get("release_id") or "").strip()
    if not release_id:
        raise _validation("release_id must be nonempty")
    known_dt, known_at = _aware_timestamp(record.get("known_at"), "known_at")
    if known_dt > now:
        raise _validation("known_at cannot be in the future")
    scheduled_at = None
    if str(record.get("scheduled_at") or "").strip():
        _, scheduled_at = _aware_timestamp(record["scheduled_at"], "scheduled_at")
    actual_at = None
    if str(record.get("actual_at") or "").strip():
        _, actual_at = _aware_timestamp(record["actual_at"], "actual_at")
    source_name = str(record.get("source_name") or definition.source).strip()
    importance = str(record.get("importance") or "medium").strip()
    surprise = str(record.get("surprise") or "unknown").strip()
    status = str(record.get("status") or "unknown").strip()
    if importance not in {"low", "medium", "high", "critical"}:
        raise _validation(f"unsupported release importance: {importance}")
    if surprise not in {"expected", "unexpected", "unknown"}:
        raise _validation(f"unsupported release surprise: {surprise}")
    if status not in {"scheduled", "released", "cancelled", "unknown"}:
        raise _validation(f"unsupported release status: {status}")
    return {
        "release_id": release_id,
        "series_id": definition.series_id,
        "period_end": period_end,
        "scheduled_at": scheduled_at,
        "actual_at": actual_at,
        "importance": importance,
        "consensus": None if record.get("consensus") in (None, "") else _decimal_text(record["consensus"], "consensus"),
        "actual": None if record.get("actual") in (None, "") else _decimal_text(record["actual"], "actual"),
        "surprise": surprise,
        "known_at": known_at,
        "status": status,
        "source_name": source_name,
    }


def ingest_releases(
    conn: sqlite3.Connection,
    clock: Clock,
    actor: Actor,
    series_id: str,
    records: Iterable[Mapping[str, object]],
    request_id: str | None = None,
) -> ReleaseIngestResult:
    try:
        definition = _definition(conn, series_id)
        now, _ = _aware_timestamp(clock.now().isoformat(), "clock.now")
        normalized = [_normalize_release(definition, item, now=now) for item in records]
        batch_hash = _batch_hash(normalized)
        inserted_ids: list[str] = []
        duplicates = 0
        with write_unit(conn):
            _ensure_series(conn, definition)
            for item in normalized:
                existing = conn.execute(
                    "SELECT content_sha256 FROM analysis_releases WHERE release_id = ?",
                    (item["release_id"],),
                ).fetchone()
                content_hash = canonical_observation_hash(item)
                if existing is not None:
                    if existing["content_sha256"] != content_hash:
                        raise _validation("immutable release conflict for release_id", release_id=item["release_id"])
                    duplicates += 1
                    continue
                conn.execute(
                    "INSERT INTO analysis_releases(release_id, series_id, period_end, scheduled_at, "
                    "actual_at, importance, consensus, actual, surprise, known_at, status, "
                    "source_name, content_sha256) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["release_id"], item["series_id"], item["period_end"],
                        item["scheduled_at"], item["actual_at"], item["importance"],
                        item["consensus"], item["actual"], item["surprise"], item["known_at"],
                        item["status"], item["source_name"], content_hash,
                    ),
                )
                inserted_ids.append(str(item["release_id"]))
            audit.record(
                conn,
                actor=actor,
                action="macro.releases.ingest",
                subject_type="macro_series",
                subject_id=definition.series_id,
                occurred_at=clock.now().isoformat(),
                request_id=request_id,
                detail={
                    "series_id": definition.series_id,
                    "inserted": len(inserted_ids),
                    "duplicates": duplicates,
                    "content_sha256": batch_hash,
                },
            )
        return ReleaseIngestResult(len(inserted_ids), duplicates, batch_hash, tuple(inserted_ids))
    except AppError:
        raise
    except (KeyError, ValueError) as exc:
        raise _validation(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        raise from_exception(exc) from exc
