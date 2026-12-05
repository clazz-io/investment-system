"""Versioned macro indicator definitions and point-in-time value objects."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .config_paths import CONFIG_DIR


DEFAULT_REGISTRY_PATH = CONFIG_DIR / "macro-indicators-v1.json"
SUPPORTED_CATEGORIES = frozenset({
    "growth", "inflation", "liquidity", "credit", "policy", "commodity", "market", "flow",
})
SUPPORTED_FREQUENCIES = frozenset({"D", "W", "M", "Q", "E"})
SUPPORTED_UNITS = frozenset({
    "percent", "bp", "index", "ratio", "usd", "cny", "shares", "count",
    "cny_per_ton", "cny_100m", "ton", "usd_per_barrel", "usd_per_ton", "usd_per_ounce",
})
SUPPORTED_SEASONAL_ADJUSTMENTS = frozenset({"SA", "NSA", "NA"})
SUPPORTED_REVISION_POLICIES = frozenset({"none", "occasional", "regular"})
SUPPORTED_VERIFICATION_STATUSES = frozenset({"verified", "unverified", "deprecated"})


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(payload: object) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _required_text(raw: Mapping[str, object], key: str, prefix: str) -> str:
    value = str(raw.get(key) or "").strip()
    if not value:
        raise ValueError(f"{prefix}.{key} must be a nonempty string")
    return value


@dataclass(frozen=True)
class IndicatorDefinition:
    series_id: str
    name: str
    scope_type: str
    scope_id: str
    category: str
    frequency: str
    unit: str
    seasonal_adjustment: str
    source: str
    source_url: str
    license: str
    publication_lag_days: int
    revision_policy: str
    verification_status: str = "unverified"
    definition_sha256: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "name": self.name,
            "scope_type": self.scope_type,
            "scope_id": self.scope_id,
            "category": self.category,
            "frequency": self.frequency,
            "unit": self.unit,
            "seasonal_adjustment": self.seasonal_adjustment,
            "source": self.source,
            "source_url": self.source_url,
            "license": self.license,
            "publication_lag_days": self.publication_lag_days,
            "revision_policy": self.revision_policy,
            "verification_status": self.verification_status,
            "definition_sha256": self.definition_sha256,
        }


@dataclass(frozen=True)
class IndicatorRegistry:
    schema_version: str
    definitions: dict[str, IndicatorDefinition]
    content_sha256: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "content_sha256": self.content_sha256,
            "definitions": [
                self.definitions[key].to_dict() for key in sorted(self.definitions)
            ],
        }


@dataclass(frozen=True)
class Observation:
    series_id: str
    period_end: str
    revision: int
    value: str
    published_at: str
    known_at: str
    source_record_id: str
    verification_status: str = "unverified"
    content_sha256: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "series_id": self.series_id,
            "period_end": self.period_end,
            "revision": self.revision,
            "value": self.value,
            "published_at": self.published_at,
            "known_at": self.known_at,
            "source_record_id": self.source_record_id,
            "verification_status": self.verification_status,
            "content_sha256": self.content_sha256,
        }


@dataclass(frozen=True)
class Release:
    release_id: str
    series_id: str
    period_end: str
    scheduled_at: str | None
    actual_at: str | None
    importance: str
    consensus: str | None
    actual: str | None
    surprise: str
    known_at: str
    status: str

    def to_dict(self) -> dict[str, object]:
        return {
            "release_id": self.release_id,
            "series_id": self.series_id,
            "period_end": self.period_end,
            "scheduled_at": self.scheduled_at,
            "actual_at": self.actual_at,
            "importance": self.importance,
            "consensus": self.consensus,
            "actual": self.actual,
            "surprise": self.surprise,
            "known_at": self.known_at,
            "status": self.status,
        }


def _validate_definition(raw: object, index: int) -> IndicatorDefinition:
    if not isinstance(raw, dict):
        raise ValueError(f"definitions[{index}] must be an object")
    prefix = f"definitions[{index}]"
    series_id = _required_text(raw, "series_id", prefix)
    fields = {
        key: _required_text(raw, key, prefix)
        for key in (
            "name", "scope_type", "scope_id", "category", "frequency", "unit",
            "seasonal_adjustment", "source", "license", "revision_policy",
        )
    }
    source_url = str(raw.get("source_url") or "").strip()
    if fields["category"] not in SUPPORTED_CATEGORIES:
        raise ValueError(f"{prefix}.category has unsupported value")
    if fields["frequency"] not in SUPPORTED_FREQUENCIES:
        raise ValueError(f"{prefix}.frequency has unsupported value")
    if fields["unit"] not in SUPPORTED_UNITS:
        raise ValueError(f"{prefix}.unit has unsupported unit")
    if fields["seasonal_adjustment"] not in SUPPORTED_SEASONAL_ADJUSTMENTS:
        raise ValueError(f"{prefix}.seasonal_adjustment has unsupported value")
    if fields["revision_policy"] not in SUPPORTED_REVISION_POLICIES:
        raise ValueError(f"{prefix}.revision_policy has unsupported value")
    lag = raw.get("publication_lag_days")
    if not isinstance(lag, int) or isinstance(lag, bool) or lag < 0:
        raise ValueError(f"{prefix}.publication_lag_days must be a nonnegative integer")
    status = str(raw.get("verification_status") or "unverified").strip()
    if status not in SUPPORTED_VERIFICATION_STATUSES:
        raise ValueError(f"{prefix}.verification_status has unsupported value")
    payload = {
        "series_id": series_id,
        **fields,
        "source_url": source_url,
        "publication_lag_days": lag,
        "verification_status": status,
    }
    return IndicatorDefinition(**payload, definition_sha256=_sha256(payload))


def load_indicator_registry(path: Path | str | None = None) -> IndicatorRegistry:
    target = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
    if not target.exists():
        fallback = Path.cwd() / "config" / "macro-indicators-v1.json"
        if path is None and fallback.exists():
            target = fallback
        else:
            raise FileNotFoundError(f"macro indicator registry does not exist: {target}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid macro indicator registry JSON: {target}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != "1":
        raise ValueError("macro indicator registry schema_version must be '1'")
    raw_definitions = payload.get("definitions")
    if not isinstance(raw_definitions, list) or not raw_definitions:
        raise ValueError("macro indicator registry definitions must be a nonempty list")
    definitions: dict[str, IndicatorDefinition] = {}
    for index, raw in enumerate(raw_definitions):
        definition = _validate_definition(raw, index)
        if definition.series_id in definitions:
            raise ValueError(f"duplicate series_id: {definition.series_id}")
        definitions[definition.series_id] = definition
    canonical = {
        "schema_version": "1",
        "definitions": [definitions[key].to_dict() for key in sorted(definitions)],
    }
    return IndicatorRegistry("1", definitions, _sha256(canonical))


def load_research_registry() -> IndicatorRegistry:
    return load_indicator_registry(CONFIG_DIR / "research-indicators-v1.json")


def indicator_definition(registry: IndicatorRegistry, series_id: str) -> IndicatorDefinition:
    key = str(series_id or "").strip()
    try:
        return registry.definitions[key]
    except KeyError:
        raise KeyError(f"unknown series_id: {key}") from None


def canonical_observation_hash(payload: Mapping[str, object]) -> str:
    return _sha256(dict(payload))
