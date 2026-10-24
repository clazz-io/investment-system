"""Versioned industry evidence contracts for classification-aware research."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping


DEFAULT_PROFILE_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "industry-profiles-v1.json"
)
STOCK_TYPES = (
    "value",
    "stable_growth",
    "growth",
    "cycle",
    "theme",
    "turnaround",
)
VALID_EVIDENCE_STATUSES = {"verified", "unverified", "missing"}


def _normalize(value: object) -> str:
    return str(value or "").strip().casefold()


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(payload: object) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _as_string_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(not str(item).strip() for item in value):
        raise ValueError(f"{field} must be a nonempty list of strings")
    return tuple(str(item).strip() for item in value)


def _as_mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return dict(value)


@dataclass(frozen=True)
class IndustryProfile:
    profile_id: str
    profile_version: str
    name: str
    aliases: tuple[str, ...]
    stock_types: tuple[str, ...]
    valuation_models: tuple[str, ...]
    outlook: dict[str, object]
    company_evidence: dict[str, object]
    risk_checks: tuple[str, ...]
    freshness_days: dict[str, int]
    degradation: dict[str, str]

    def to_dict(self) -> dict[str, object]:
        return {
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "name": self.name,
            "aliases": list(self.aliases),
            "stock_types": list(self.stock_types),
            "valuation_models": list(self.valuation_models),
            "outlook": self.outlook,
            "company_evidence": self.company_evidence,
            "risk_checks": list(self.risk_checks),
            "freshness_days": self.freshness_days,
            "degradation": self.degradation,
        }


@dataclass(frozen=True)
class IndustryProfileRegistry:
    schema_version: str
    profiles: dict[str, IndustryProfile]
    aliases: dict[str, str]
    content_sha256: str

    def resolve(self, industry: str) -> IndustryProfile:
        profile_id = self.aliases.get(_normalize(industry))
        if profile_id is None:
            raise KeyError(f"unknown industry: {industry}")
        return self.profiles[profile_id]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "template_sha256": self.content_sha256,
            "profiles": [
                self.profiles[profile_id].to_dict()
                for profile_id in sorted(self.profiles)
            ],
        }


@dataclass(frozen=True)
class ProfileResolution:
    requested_industry: str
    requested_stock_type: str | None
    status: str
    reason_codes: tuple[str, ...]
    profile: IndustryProfile | None
    template_sha256: str | None

    @property
    def profile_id(self) -> str | None:
        return None if self.profile is None else self.profile.profile_id

    @property
    def template_version(self) -> str | None:
        return None if self.profile is None else self.profile.profile_version

    @property
    def valuation_candidates(self) -> tuple[str, ...]:
        return () if self.profile is None else self.profile.valuation_models

    def to_dict(self) -> dict[str, object]:
        return {
            "requested_industry": self.requested_industry,
            "requested_stock_type": self.requested_stock_type,
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "profile_id": self.profile_id,
            "valuation_candidates": list(self.valuation_candidates),
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
        }


@dataclass(frozen=True)
class EvidenceStatus:
    status: str
    reason_codes: tuple[str, ...]
    missing_keys: tuple[str, ...]
    unverified_keys: tuple[str, ...]
    stale_keys: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "missing_keys": list(self.missing_keys),
            "unverified_keys": list(self.unverified_keys),
            "stale_keys": list(self.stale_keys),
        }


def _validate_profile(raw: object, index: int) -> IndustryProfile:
    if not isinstance(raw, dict):
        raise ValueError(f"profiles[{index}] must be an object")
    prefix = f"profiles[{index}]"
    profile_id = str(raw.get("profile_id") or "").strip()
    version = str(raw.get("profile_version") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not profile_id or not version or not name:
        raise ValueError(f"{prefix} needs profile_id, profile_version and name")
    aliases = _as_string_list(raw.get("aliases"), f"{prefix}.aliases")
    stock_types = _as_string_list(raw.get("stock_types"), f"{prefix}.stock_types")
    if any(item not in STOCK_TYPES for item in stock_types):
        raise ValueError(f"{prefix}.stock_types contains an unsupported value")
    valuation_models = _as_string_list(
        raw.get("valuation_models"), f"{prefix}.valuation_models"
    )
    outlook = _as_mapping(raw.get("outlook"), f"{prefix}.outlook")
    for key in ("drivers", "leading_indicators", "competition_checks"):
        _as_string_list(outlook.get(key), f"{prefix}.outlook.{key}")
    if not isinstance(outlook.get("cycle_required"), bool):
        raise ValueError(f"{prefix}.outlook.cycle_required must be boolean")
    company_evidence = _as_mapping(
        raw.get("company_evidence"), f"{prefix}.company_evidence"
    )
    for key, value in company_evidence.items():
        _as_string_list(value, f"{prefix}.company_evidence.{key}")
    risk_checks = _as_string_list(raw.get("risk_checks"), f"{prefix}.risk_checks")
    raw_freshness = _as_mapping(raw.get("freshness_days"), f"{prefix}.freshness_days")
    freshness_days: dict[str, int] = {}
    for key, value in raw_freshness.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{prefix}.freshness_days.{key} must be a positive integer")
        freshness_days[str(key)] = value
    degradation = _as_mapping(raw.get("degradation"), f"{prefix}.degradation")
    for key in ("stale_required", "missing_risk", "unverified_required"):
        if not str(degradation.get(key) or "").strip():
            raise ValueError(f"{prefix}.degradation.{key} is required")
    return IndustryProfile(
        profile_id=profile_id,
        profile_version=version,
        name=name,
        aliases=aliases,
        stock_types=stock_types,
        valuation_models=valuation_models,
        outlook=outlook,
        company_evidence=company_evidence,
        risk_checks=risk_checks,
        freshness_days=freshness_days,
        degradation={str(key): str(value) for key, value in degradation.items()},
    )


def load_industry_profiles(path: Path | str | None = None) -> IndustryProfileRegistry:
    target = Path(path) if path is not None else DEFAULT_PROFILE_PATH
    if not target.exists():
        fallback = Path.cwd() / "config" / "industry-profiles-v1.json"
        if path is None and fallback.exists():
            target = fallback
        else:
            raise FileNotFoundError(f"industry profile config does not exist: {target}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid industry profile JSON: {target}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != "1":
        raise ValueError("industry profile schema_version must be '1'")
    raw_profiles = payload.get("profiles")
    if not isinstance(raw_profiles, list) or not raw_profiles:
        raise ValueError("industry profile profiles must be a nonempty list")
    profiles: dict[str, IndustryProfile] = {}
    aliases: dict[str, str] = {}
    for index, raw in enumerate(raw_profiles):
        profile = _validate_profile(raw, index)
        if profile.profile_id in profiles:
            raise ValueError(f"duplicate profile_id: {profile.profile_id}")
        profiles[profile.profile_id] = profile
        for alias in profile.aliases:
            normalized = _normalize(alias)
            if normalized in aliases:
                raise ValueError(f"duplicate alias: {alias}")
            aliases[normalized] = profile.profile_id
    canonical = {
        "schema_version": payload["schema_version"],
        "profiles": [profiles[key].to_dict() for key in sorted(profiles)],
    }
    return IndustryProfileRegistry(
        schema_version="1",
        profiles=profiles,
        aliases=aliases,
        content_sha256=_sha256(canonical),
    )


def resolve_industry_profile(
    registry: IndustryProfileRegistry,
    industry: str,
    stock_type: str | None,
) -> ProfileResolution:
    requested_industry = str(industry or "").strip()
    profile = registry.aliases.get(_normalize(requested_industry))
    if profile is None:
        return ProfileResolution(
            requested_industry=requested_industry,
            requested_stock_type=stock_type,
            status="unknown_industry",
            reason_codes=("unknown_industry",),
            profile=None,
            template_sha256=registry.content_sha256,
        )
    selected = registry.profiles[profile]
    normalized_stock_type = None if stock_type is None else _normalize(stock_type)
    if normalized_stock_type is not None and normalized_stock_type not in selected.stock_types:
        return ProfileResolution(
            requested_industry=requested_industry,
            requested_stock_type=stock_type,
            status="incompatible_stock_type",
            reason_codes=("incompatible_stock_type",),
            profile=None,
            template_sha256=registry.content_sha256,
        )
    return ProfileResolution(
        requested_industry=requested_industry,
        requested_stock_type=stock_type,
        status="resolved",
        reason_codes=(),
        profile=selected,
        template_sha256=registry.content_sha256,
    )


def _evidence_rows(profile: IndustryProfile) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []

    def add(evidence_id: str, category: str, label: str) -> None:
        rows.append({
            "evidence_id": evidence_id,
            "category": category,
            "label": label,
            "freshness_days": profile.freshness_days[category],
        })

    for key in ("drivers", "leading_indicators", "competition_checks"):
        for item in profile.outlook[key]:
            add(f"outlook.{key}.{item}", "industry_outlook", str(item))
    company_categories = {
        "growth": "company_financials",
        "quality": "company_financials",
        "special_metrics": "company_financials",
        "capital_intensity": "company_capital",
        "customer_and_supply_chain": "company_dependencies",
    }
    for group, items in profile.company_evidence.items():
        category = company_categories.get(group, "company_financials")
        for item in items:
            add(f"company.{group}.{item}", category, str(item))
    for item in profile.risk_checks:
        add(f"risk.{item}", "risk", str(item))
    return rows


def required_industry_evidence(
    resolution: ProfileResolution,
) -> dict[str, object]:
    profile = resolution.profile
    if profile is None:
        return {
            **resolution.to_dict(),
            "required_evidence": [],
        }
    return {
        **resolution.to_dict(),
        "industry_outlook": profile.outlook,
        "company_evidence": profile.company_evidence,
        "risk_checks": list(profile.risk_checks),
        "freshness_days": profile.freshness_days,
        "degradation": profile.degradation,
        "required_evidence": _evidence_rows(profile),
    }


def _parse_date(value: object, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise ValueError(f"{field} must use YYYY-MM-DD") from None


def evaluate_evidence_status(
    resolution: ProfileResolution,
    supplied: Mapping[str, Mapping[str, object]],
    as_of: str | None = None,
) -> EvidenceStatus:
    if resolution.status != "resolved" or resolution.profile is None:
        return EvidenceStatus(
            status="blocked",
            reason_codes=resolution.reason_codes,
            missing_keys=(),
            unverified_keys=(),
            stale_keys=(),
        )
    as_of_date = None if as_of is None else _parse_date(as_of, "as_of")
    missing: list[str] = []
    unverified: list[str] = []
    stale: list[str] = []
    for item in required_industry_evidence(resolution)["required_evidence"]:
        evidence_id = str(item["evidence_id"])
        record = supplied.get(evidence_id)
        if record is None:
            missing.append(evidence_id)
            continue
        if not isinstance(record, Mapping) or record.get("status") != "verified":
            unverified.append(evidence_id)
            continue
        record_date = record.get("as_of")
        if record_date is None:
            unverified.append(evidence_id)
            continue
        observed = _parse_date(record_date, f"{evidence_id}.as_of")
        if as_of_date is not None:
            age = (as_of_date - observed).days
            if age < 0 or age > int(item["freshness_days"]):
                stale.append(evidence_id)
    reason_codes: list[str] = []
    if missing:
        reason_codes.append("missing_required_evidence")
        if any(item.startswith("risk.") for item in missing):
            reason_codes.append("missing_risk_check")
    if unverified:
        reason_codes.append("unverified_evidence")
    if stale:
        reason_codes.append("stale_evidence")
    if missing or stale:
        status = "blocked"
    elif unverified:
        status = "unverified"
    else:
        status = "ready"
    return EvidenceStatus(
        status=status,
        reason_codes=tuple(reason_codes),
        missing_keys=tuple(missing),
        unverified_keys=tuple(unverified),
        stale_keys=tuple(stale),
    )
