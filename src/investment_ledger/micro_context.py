"""Evidence-only bridge from macro/industry context to company analysis."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .ids import sha256_bytes
from .industry_profiles import (
    EvidenceStatus,
    evaluate_evidence_status,
    load_industry_profiles,
    required_industry_evidence,
    resolve_industry_profile,
)


PRICE_DRIVERS = frozenset({
    "earnings_driven", "rate_valuation_driven", "policy_driven", "liquidity_driven",
    "theme_driven", "crowding_driven", "mixed", "unknown",
})


@dataclass(frozen=True)
class ExposureWriteResult:
    inserted: int
    duplicates: int
    inputs_hash: str


@dataclass(frozen=True)
class PriceDriverResult:
    driver: str
    confidence: str
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "driver": self.driver,
            "confidence": self.confidence,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class TradeRisk:
    level: str
    position_cap: str | None
    valuation_discount: str
    reasons: tuple[str, ...]
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "position_cap": self.position_cap,
            "valuation_discount": self.valuation_discount,
            "reasons": list(self.reasons),
            "status": self.status,
        }


@dataclass(frozen=True)
class PriceImpliedContext:
    symbol: str
    current_price: str
    assumptions: dict[str, Any]
    ranges: dict[str, str]
    target_price_authorized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "current_price": self.current_price,
            "assumptions": self.assumptions,
            "ranges": self.ranges,
            "target_price_authorized": self.target_price_authorized,
        }


@dataclass(frozen=True)
class MicroContext:
    symbol: str
    as_of: str
    industry: str
    profile_id: str | None
    valuation_models: tuple[str, ...]
    market_driver: PriceDriverResult
    evidence_status: EvidenceStatus
    exposures: dict[str, dict[str, str]]
    trade_risk: TradeRisk
    macro_state: dict[str, Any]
    unverified_reasons: tuple[str, ...]
    price_implied: PriceImpliedContext | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "as_of": self.as_of,
            "industry": self.industry,
            "profile_id": self.profile_id,
            "valuation_models": list(self.valuation_models),
            "market_driver": self.market_driver.to_dict(),
            "evidence_status": self.evidence_status.to_dict(),
            "exposures": self.exposures,
            "trade_risk": self.trade_risk.to_dict(),
            "macro_state": self.macro_state,
            "unverified_reasons": list(self.unverified_reasons),
            "price_implied": None if self.price_implied is None else self.price_implied.to_dict(),
        }


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: object) -> str:
    return sha256_bytes(_canonical(value).encode("utf-8"))


def _decimal_text(value: object, field: str) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be decimal") from None
    if not number.is_finite():
        raise ValueError(f"{field} must be finite")
    return format(number, "f")


def _timestamp(value: object, field: str) -> str:
    raw = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be ISO-8601 with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _cutoff(value: str) -> str:
    raw = str(value).strip()
    if len(raw) == 10:
        return datetime.combine(date.fromisoformat(raw), time.max, tzinfo=timezone.utc).isoformat()
    return _timestamp(raw, "as_of")


def record_instrument_exposure(
    conn,
    *,
    symbol: str,
    exposures: Mapping[str, Mapping[str, object]],
    known_at: str,
    source: str,
    verification_status: str,
) -> ExposureWriteResult:
    symbol = str(symbol or "").strip()
    source = str(source or "").strip()
    if not symbol or not source:
        raise ValueError("symbol and source must be nonempty")
    if verification_status not in {"verified", "unverified"}:
        raise ValueError("unsupported verification_status")
    normalized_known_at = _timestamp(known_at, "known_at")
    normalized: list[dict[str, str]] = []
    for factor, raw in exposures.items():
        if not isinstance(raw, Mapping):
            raise ValueError(f"exposure {factor} must be an object")
        factor = str(factor or "").strip()
        unit = str(raw.get("unit") or "").strip()
        confidence = str(raw.get("confidence") or "unknown").strip()
        if not factor or not unit:
            raise ValueError("exposure factor and unit must be nonempty")
        if confidence not in {"low", "medium", "high", "unknown"}:
            raise ValueError(f"unsupported exposure confidence: {confidence}")
        value = None if raw.get("value") is None else _decimal_text(raw["value"], f"{factor}.value")
        normalized.append({
            "symbol": symbol,
            "factor": factor,
            "value": "" if value is None else value,
            "unit": unit,
            "confidence": confidence,
            "source": source,
            "known_at": normalized_known_at,
            "verification_status": verification_status,
        })
    inputs_hash = _hash(normalized)
    inserted = duplicates = 0
    for item in normalized:
        existing = conn.execute(
            "SELECT value, unit, confidence, source, verification_status FROM analysis_instrument_exposures "
            "WHERE symbol = ? AND factor = ? AND known_at = ?",
            (symbol, item["factor"], normalized_known_at),
        ).fetchone()
        if existing is not None:
            old = {
                "symbol": symbol,
                "factor": item["factor"],
                "value": existing["value"] or "",
                "unit": existing["unit"],
                "confidence": existing["confidence"],
                "source": existing["source"],
                "known_at": normalized_known_at,
                "verification_status": existing["verification_status"],
            }
            if _hash(old) != _hash(item):
                raise ValueError("instrument exposure is immutable and conflicts with existing known_at")
            duplicates += 1
            continue
        conn.execute(
            "INSERT INTO analysis_instrument_exposures(symbol, factor, value, unit, confidence, source, "
            "known_at, verification_status, inputs_hash) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["symbol"], item["factor"], None if item["value"] == "" else item["value"],
                item["unit"], item["confidence"], item["source"], item["known_at"],
                item["verification_status"], _hash(item),
            ),
        )
        inserted += 1
    conn.commit()
    return ExposureWriteResult(inserted, duplicates, inputs_hash)


def _latest_exposures(conn, symbol: str, as_of: str) -> dict[str, dict[str, str]]:
    rows = conn.execute(
        "SELECT symbol, factor, value, unit, confidence, source, known_at, verification_status "
        "FROM analysis_instrument_exposures WHERE symbol = ? AND known_at <= ? "
        "ORDER BY factor, known_at DESC",
        (symbol, _cutoff(as_of)),
    ).fetchall()
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        result.setdefault(row["factor"], {
            "value": row["value"] or "",
            "unit": row["unit"],
            "confidence": row["confidence"],
            "source": row["source"],
            "known_at": row["known_at"],
            "verification_status": row["verification_status"],
        })
    return result


def _trade_risk(exposures: Mapping[str, Mapping[str, str]]) -> TradeRisk:
    def ratio(*names: str) -> Decimal | None:
        for name in names:
            if name in exposures and exposures[name].get("value") not in {None, ""}:
                return Decimal(exposures[name]["value"])
        return None

    export_share = ratio("export_share", "export_us_eu_share")
    customer_share = ratio("customer_us_eu_share", "customer_us_share", "customer_eu_share")
    supply_share = ratio("supply_chain_us_eu_share", "supply_chain_us_share", "supply_chain_eu_share")
    reasons: list[str] = []
    if export_share is not None and export_share > Decimal("0.20"):
        reasons.append("export_share_gt_20pct")
    if customer_share is not None and customer_share > 0:
        reasons.append("customer_us_eu_exposure")
    if supply_share is not None and supply_share > 0:
        reasons.append("supply_chain_us_eu_exposure")
    highest = max((item for item in (export_share, customer_share, supply_share) if item is not None), default=None)
    if highest is None:
        return TradeRisk("unverified", None, "1.00", ("trade_exposure_unverified",), "unverified")
    if (export_share is not None and export_share >= Decimal("0.50")) or highest >= Decimal("0.50"):
        return TradeRisk("black", "0.03", "0.70", tuple(reasons), "verified")
    if (export_share is not None and export_share > Decimal("0.20")) or highest > Decimal("0.20"):
        return TradeRisk("red", "0.05", "0.80", tuple(reasons), "verified")
    if reasons:
        return TradeRisk("yellow", "0.08", "0.90", tuple(reasons), "verified")
    return TradeRisk("green", None, "1.00", (), "verified")


def classify_price_driver(
    *,
    company_evidence: Mapping[str, Mapping[str, object]] | None = None,
    market_mechanism: str | None = None,
    policy_active: bool = False,
    liquidity_supportive: bool = False,
    theme_or_crowding: str | None = None,
) -> PriceDriverResult:
    evidence = company_evidence or {}
    verified_growth = any(
        key.startswith("company.growth.") and isinstance(value, Mapping) and value.get("status") == "verified"
        for key, value in evidence.items()
    )
    reasons: list[str] = []
    if verified_growth:
        reasons.append("verified_company_growth_evidence")
        return PriceDriverResult("earnings_driven", "medium", tuple(reasons))
    if policy_active:
        return PriceDriverResult("policy_driven", "low", ("active_policy_event",))
    if liquidity_supportive:
        return PriceDriverResult("liquidity_driven", "low", ("supportive_liquidity_state",))
    if market_mechanism in PRICE_DRIVERS:
        return PriceDriverResult(str(market_mechanism), "low", ("market_mechanism_context",))
    if theme_or_crowding in {"theme_driven", "crowding_driven"}:
        return PriceDriverResult(str(theme_or_crowding), "low", ("price_action_label",))
    return PriceDriverResult("unknown", "low", ("company_driver_evidence_missing",))


def compute_price_implied_context(
    *,
    symbol: str,
    current_price: str,
    assumptions: Mapping[str, Any],
    ranges: Mapping[str, object],
) -> PriceImpliedContext:
    if not str(symbol or "").strip():
        raise ValueError("symbol must be nonempty")
    current = _decimal_text(current_price, "current_price")
    normalized_ranges = {
        str(key): _decimal_text(value, f"ranges.{key}")
        for key, value in ranges.items()
    }
    return PriceImpliedContext(
        str(symbol).strip(), current, dict(assumptions), normalized_ranges, False
    )


def company_macro_context(
    conn,
    *,
    symbol: str,
    industry: str,
    stock_type: str | None,
    as_of: str,
    company_evidence: Mapping[str, Mapping[str, object]] | None = None,
    macro_state: Mapping[str, Any] | None = None,
    market_mechanism: str | None = None,
    price_implied: PriceImpliedContext | None = None,
) -> MicroContext:
    symbol = str(symbol or "").strip()
    registry = load_industry_profiles()
    resolution = resolve_industry_profile(registry, industry, stock_type)
    supplied = dict(company_evidence or {})
    evidence_status = evaluate_evidence_status(resolution, supplied, as_of)
    profile = resolution.profile
    valuation_models = () if profile is None else profile.valuation_models
    exposures = _latest_exposures(conn, symbol, as_of)
    trade_risk = _trade_risk(exposures)
    macro = dict(macro_state or {})
    driver = classify_price_driver(
        company_evidence=supplied,
        market_mechanism=market_mechanism or macro.get("mechanism"),
        policy_active=bool(macro.get("policy_active")),
        liquidity_supportive=bool(macro.get("liquidity_supportive")),
    )
    reasons = list(evidence_status.reason_codes)
    for key in evidence_status.missing_keys + evidence_status.unverified_keys:
        if key.startswith("company.customer_and_supply_chain."):
            reasons.append("customer_and_supply_chain")
        if key.startswith("risk."):
            reasons.append("trade_risk_evidence_missing")
    if not macro:
        reasons.append("macro_state_missing")
    elif macro.get("status") not in {None, "ready"}:
        reasons.append("macro_state_unverified")
    return MicroContext(
        symbol=symbol,
        as_of=date.fromisoformat(as_of).isoformat(),
        industry=str(industry),
        profile_id=resolution.profile_id,
        valuation_models=valuation_models,
        market_driver=driver,
        evidence_status=evidence_status,
        exposures=exposures,
        trade_risk=trade_risk,
        macro_state=macro,
        unverified_reasons=tuple(dict.fromkeys(reasons)),
        price_implied=price_implied,
    )
