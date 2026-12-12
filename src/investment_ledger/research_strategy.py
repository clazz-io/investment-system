"""Point-in-time sector → segment → covered company research mandates."""

from datetime import date, datetime, timezone
import json

from .config_paths import CONFIG_DIR
from .macro_data import _as_of
from .macro_models import canonical_observation_hash


def read_editions(directory):
    editions = [
        json.loads(path.read_text(encoding="utf-8")) for path in directory.glob("research-strategies-v*.json")
    ]
    editions.sort(key=lambda entry: _as_of(entry["effective_at"]))
    dates = [_as_of(entry["effective_at"]) for entry in editions]
    if not editions or len(set(dates)) != len(dates):
        raise ValueError("research strategy editions must have unique effective times")
    return editions


EDITIONS = read_editions(CONFIG_DIR)


def edition_at(as_of, editions=EDITIONS):
    cutoff = _as_of(as_of)
    return next((e for e in reversed(editions) if _as_of(e["effective_at"]) <= cutoff), None)


INDUSTRIES = (edition_at(datetime.now(timezone.utc)) or EDITIONS[0])["industries"]


def annual_period(period):
    """Validate the December fiscal year ends supported by the consumer annual model."""
    if not isinstance(period, str):
        raise ValueError("expected December year-end in YYYY-MM-DD format")
    end = date.fromisoformat(period)
    if end.isoformat() != period or (end.month, end.day) != (12, 31):
        raise ValueError("expected December year-end in YYYY-MM-DD format")
    return period


def company_segments(symbol, sectors):
    return {
        (industry_id, segment_id)
        for industry_id, sector in sectors.items()
        for segment_id, segment in sector["segments"].items()
        if symbol in segment["targets"]
    }


def matches_company(industry, symbol, sectors):
    if not isinstance(symbol, str):
        return False
    owners = {key for key, _ in company_segments(symbol, sectors)}
    # Legacy grid filings were open to any mainland issuer, including those without a profile.
    return industry in owners or (industry == "grid" and not owners)


def strategy(industry, segment=None, symbol=None, *, as_of=None):
    edition = edition_at(as_of if as_of is not None else datetime.now(timezone.utc))
    if edition is None:
        raise ValueError("no strategy published by the requested cutoff")
    if industry not in edition["industries"]:
        raise ValueError("unknown industry")
    sector = edition["industries"][industry]
    result = dict(
        industry=industry,
        name=sector["sector"],
        version=sector["version"],
        question=sector["question"],
        tracking=sector["tracking"],
        review_rule=sector["review_rule"],
        effective_at=edition["effective_at"],
        segments={k: v["name"] for k, v in sector["segments"].items()},
    )
    for field in ("macro", "valuation"):
        if field in sector:
            result[field] = sector[field]
    if symbol and not segment:
        raise ValueError("select a segment before a company")
    if segment is not None:
        if segment not in sector["segments"]:
            raise ValueError("segment outside selected industry")
        sub = sector["segments"][segment]
        result["segment"] = dict(
            id=segment, **{k: v for k, v in sub.items() if k != "targets"}, targets=list(sub["targets"])
        )
        if symbol is not None:
            if symbol not in sub["targets"]:
                raise ValueError("company outside selected segment")
            result["target"] = dict(symbol=symbol, **sub["targets"][symbol])
    result["rules_hash"] = canonical_observation_hash(result)
    return result
