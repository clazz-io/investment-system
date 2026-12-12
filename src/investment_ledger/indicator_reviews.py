"""Human interpretation of a source for one mandate indicator, never trade evidence."""

from datetime import date, datetime
from urllib.parse import urlsplit

from .ids import stable_id
from .research_strategy import strategy


FIELDS = {
    "kind", "industry", "segment", "indicator", "scope", "finding", "stance",
    "period_end", "published_at", "review_due", "source_url", "locator", "raw_sha256",
}
STANCES = {"supports", "challenges", "inconclusive"}


def check_review(card, raw, now):
    """The common filing writer checks the SHA-256 and enforces append-only revisions."""
    date_only = "published_on" in card
    expected = FIELDS - {"published_at"} | {"published_on"} if date_only else FIELDS
    if set(card) != expected or not all(isinstance(v, str) and v.strip() == v and v for v in card.values()):
        raise ValueError("expected exactly the nonempty indicator review fields")
    rule = strategy(card["industry"], card["segment"], as_of=now)
    if card["indicator"] not in {row[0] for row in rule["segment"]["indicators"]}:
        raise ValueError("unknown indicator for this segment")
    if card["stance"] not in STANCES:
        raise ValueError("expected supports, challenges or inconclusive")
    url = urlsplit(card["source_url"])
    if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
        raise ValueError("provide a public HTTPS source without credentials")
    if not ((raw.startswith(b"%PDF-") and b"%%EOF" in raw[-2048:]) or b"<html" in raw[:8192].lower()):
        raise ValueError("expected a PDF or HTML original")
    period = date.fromisoformat(card["period_end"])
    due = date.fromisoformat(card["review_due"])
    if date_only:
        from .app.calendar import now_shanghai
        day = date.fromisoformat(card["published_on"])
        if day.isoformat() != card["published_on"] or day > now_shanghai(now).date():
            raise ValueError("invalid disclosure date")
    else:
        published = datetime.fromisoformat(card["published_at"])
        if published.tzinfo is None or published > now:
            raise ValueError("invalid publication instant")
        day = published.date()
    if (period.isoformat() != card["period_end"] or due.isoformat() != card["review_due"]
            or not period <= day < due):
        raise ValueError("check period, publication instant and review date")
    key = stable_id("review", card["industry"], card["segment"], card["indicator"],
                    card["period_end"], card["scope"], card["source_url"])
    return key, dict(card, rules_hash=rule["rules_hash"])


def assessment(rows, rules_hash, day):
    """Do not roll back to an older, more favorable observation or ignore a dissenting source."""
    # A newer sample for a different product must not silently replace an older counterexample.
    latest = {}
    for row in rows:
        scope = row["scope"]
        latest[scope] = max(latest.get(scope, ""), row["period_end"])
    period = max(latest.values(), default=None)
    current = [r for r in rows if r["period_end"] == latest[r["scope"]]]
    due = min((r["review_due"] for r in current), default=None)
    stances = {r["stance"] for r in current if r["verification_status"] == "verified"}
    if not current:
        status = "missing"
    elif any(r["rules_hash"] != rules_hash for r in current):
        status = "changed"
    elif {"supports", "challenges"} <= stances:
        status = "mixed_scope" if len(latest) > 1 else "conflict"
    elif any(r["verification_status"] != "verified" for r in current):
        status = "unverified"
    elif due <= day:
        status = "stale"
    elif "inconclusive" in stances:
        status = "inconclusive"
    else:
        status = next(iter(stances))
    return dict(status=status, period_end=period, review_due=due, receipts=current)
