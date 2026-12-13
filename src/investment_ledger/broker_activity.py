"""Prove closing statement bridges without posting distributions to NAV a second time."""

from collections import defaultdict

from .broker_scalars import decimal, identifier, instant, integer
from .research_store import dec, text


def reconcile(source, cash, positions, cutoff):
    seen = set()
    changes = defaultdict(int)
    splits = {}
    checked = []
    for event in source.get("activities", []):
        key = identifier(event["id"])
        when = instant(event["at"])
        if key in seen or when > cutoff:
            raise ValueError("repeated or future activity")
        seen.add(key)
        kind = event["kind"]
        line = dict(id=key, kind=kind, at=event["at"], evidence=text(event, "evidence"))
        if kind == "split":
            sid = identifier(event["securityId"])
            prior = decimal(event["before"])
            factor = decimal(event["ratio"])
            after = decimal(event["after"])
            if (
                sid not in positions
                or prior * factor != after
                or (sid in splits and (splits[sid][0] != prior or splits[sid][1] > when))
            ):
                raise ValueError("split does not reconcile")
            splits[sid] = after, when
            line.update(securityId=sid, before=dec(prior), ratio=dec(factor), after=dec(after))
        elif kind in {"dividend", "withholding", "fee", "interest"}:
            ccy = event["currency"]
            change = integer(event["amountMinor"])
            if ccy not in cash or not change or (kind == "dividend") != (change > 0):
                raise ValueError("invalid distribution or charge")
            changes[ccy] += change
            line.update(currency=ccy, amountMinor=str(change))
        else:
            raise ValueError("unsupported corporate activity")
        checked.append(line)
    for sid, (last, _) in splits.items():
        if decimal(positions[sid]["quantity"]) != last:
            raise ValueError("closing quantity differs from split")
    for check in source.get("cashBridge", []):
        ccy = check["currency"]
        if ccy not in changes:
            raise ValueError("unmatched cash bridge")
        expected = integer(check["openingMinor"]) + integer(check["otherMinor"]) + changes.pop(ccy)
        if expected != integer(cash[ccy]["rawCashMinor"]):
            raise ValueError("closing cash does not reconcile")
    if changes:
        raise ValueError("missing opening cash bridge")
    return checked


def subtotals(cash, positions):
    """A security's denomination is independent of the cash available in that currency."""
    units = sorted(set(cash) | {row["currency"] for row in positions.values()})
    totals = []
    for ccy in units:
        line = cash.get(ccy)
        market = [row["marketMinor"] for row in positions.values() if row["currency"] == ccy]
        value = str(sum(map(int, market))) if None not in market else None
        net = None
        if value is not None and line is not None:
            net = str(int(value) + int(line["cashMinor"]) - int(line["debtMinor"]))
        totals.append(
            dict(
                currency=ccy,
                cashMinor=line["cashMinor"] if line else None,
                debtMinor=line["debtMinor"] if line else None,
                marketMinor=value,
                netMinor=net,
            )
        )
    return totals
