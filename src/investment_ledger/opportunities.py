"""Three-year enterprise DCF in reporting currency, compared at a single quote instant."""

import re
from collections import Counter
from datetime import date
from decimal import Decimal

from .app.calendar import utc_instant
from .grid import number

CASES = ("bear", "base", "bull")


def security(row):
    exchange, code = row.get("exchange"), row.get("code")
    if not isinstance(exchange, str):
        raise ValueError("exchange must be text")
    width = {"SSE": 6, "SZSE": 6, "BSE": 6, "HKEX": 5}.get(exchange)
    if not width or not isinstance(code, str) or not re.fullmatch(r"[0-9]{1,%d}" % width, code):
        raise ValueError("invalid exchange or security code")
    return exchange, code.zfill(width)


def timestamp(raw):
    if not isinstance(raw, str) or not (stamp := utc_instant(raw)):
        raise ValueError("timestamp with UTC offset required")
    return stamp


def value(row, key):
    if isinstance(row.get(key), str) and len(row[key]) > 64:
        raise ValueError("unsupported precision")
    result = number(row.get(key), signed=True)
    if result and abs(result.adjusted()) > 30:
        raise ValueError(f"{key} outside supported magnitude")
    return result


def provenance(record, cutoff):
    for field in ("source", "locator"):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ValueError(f"missing {field}")
    if timestamp(record.get("known_at")) > cutoff:
        raise ValueError("evidence unavailable at cutoff")


def dcf(flows, rate, growth, bridge, shares):
    if rate <= growth or rate <= 0 or growth <= -1 or flows[-1] <= 0:
        raise ValueError("terminal FCFF must be positive and WACC must exceed terminal growth")
    ev = sum(flow / (1 + rate) ** year for year, flow in enumerate(flows, 1))
    ev += flows[-1] * (1 + growth) / (rate - growth) / (1 + rate) ** 3
    return ev, (ev + bridge) / shares


def historical_pe(row, current, period, cutoff):
    history = row.get("annual_pe", [])
    try:
        if not isinstance(history, list) or len(history) > 100:
            raise ValueError("expected annual PE observations")
        years, sample = set(), []
        for item in history:
            provenance(item, cutoff)
            day = date.fromisoformat(item["period_end"])
            if (
                day.isoformat() > timestamp(item["known_at"])[:10]
                or day >= period
                or (day.month, day.day) != (period.month, period.day)
                or day.year in years
            ):
                raise ValueError("inconsistent or duplicate fiscal year")
            years.add(day.year)
            pe = value(item, "pe")
            if pe <= 0:
                raise ValueError("nonpositive historical PE")
            sample.append(pe)
        if current is None or len(sample) < 5:
            raise ValueError("positive current PE and five distinct comparable fiscal years required")
        return {"n": len(sample), "percentile": str(Decimal(sum(x <= current for x in sample)) / len(sample))}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"percentile": None, "reason": str(exc)}


def compare(doc):
    if not isinstance(doc, dict):
        raise ValueError("comparison requires an object")
    cutoff = timestamp(doc.get("as_of"))
    fiscal = doc.get("fiscal_year_end")
    if not isinstance(fiscal, str) or len(fiscal) != 10:
        raise ValueError("fiscal_year_end requires YYYY-MM-DD")
    period = date.fromisoformat(fiscal)
    if fiscal != period.isoformat():
        raise ValueError("fiscal_year_end requires YYYY-MM-DD")
    rows = doc.get("companies")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("companies must be a nonempty list of objects")
    if len(rows) > 100:
        raise ValueError("maximum 100 companies")
    from time import monotonic

    deadline = monotonic() + 3
    ids = Counter(security(r) for r in rows)
    result = []
    for row in rows:
        if monotonic() > deadline:
            raise ValueError("comparison time budget exceeded")
        exchange, code = security(row)
        output = dict(
            exchange=exchange,
            code=code,
            as_of=cutoff,
            fiscal_year_end=fiscal,
            binding="draft / unbound",
            inputs=row,
            cases={},
            margin=None,
        )
        result.append(output)
        try:
            if ids[(exchange, code)] > 1:
                raise ValueError("duplicate security")
            provenance(row, cutoff)
            if (
                row.get("period_end") != period.isoformat()
                or period.isoformat() > timestamp(row["known_at"])[:10]
            ):
                raise ValueError("incomparable annual reporting period")
            currency = row.get("currency")
            if currency not in ("CNY", "HKD"):
                raise ValueError("unsupported reporting currency")
            quote = row["quote"]
            provenance(quote, cutoff)
            if timestamp(quote["at"]) != cutoff or timestamp(quote["known_at"]) != cutoff:
                raise ValueError("quote instant mismatch")
            price, shares = value(quote, "price"), value(row, "diluted_shares")
            if min(price, shares) <= 0:
                raise ValueError("positive price and diluted shares required")
            quote_ccy = "HKD" if exchange == "HKEX" else "CNY"
            if quote.get("currency") != quote_ccy:
                raise ValueError("quote currency mismatch")
            fx = Decimal(1)
            if quote_ccy != currency:
                rate = row["fx"]
                provenance(rate, cutoff)
                if (rate.get("from"), rate.get("to"), timestamp(rate["at"])) != (currency, quote_ccy, cutoff):
                    raise ValueError("FX pair or instant mismatch")
                fx = value(rate, "rate")
                if fx <= 0 or timestamp(rate["known_at"]) != cutoff:
                    raise ValueError("positive contemporaneous FX required")
            cap = price * shares / fx
            profit = value(row, "parent_profit") if row.get("parent_profit") is not None else None
            pe = cap / profit if profit is not None and profit > 0 else None
            output.update(
                pe=str(pe) if pe is not None else None,
                pe_status="ok" if pe is not None else "missing or nonpositive earnings",
                historical_pe=historical_pe(row, pe, period, cutoff),
            )
            assets, debt, minority = (
                value(row, k) for k in ("non_operating_assets", "debt", "minority_interest")
            )
            if min(assets, debt, minority) < 0:
                raise ValueError("EV bridge amounts must be nonnegative")
            bridge = assets - debt - minority
            market_ev = cap - bridge
            last_fcff = value(row, "annual_fcff") if row.get("annual_fcff") is not None else None
            output.update(
                market_ev=str(market_ev),
                reporting_currency=currency,
                trailing_fcff_yield=str(last_fcff / market_ev)
                if last_fcff is not None and market_ev > 0
                else None,
                fcff_status="missing" if last_fcff is None else "negative" if last_fcff < 0 else "reported",
            )
            if not isinstance(row.get("scenarios"), dict) or set(row["scenarios"]) != set(CASES):
                raise ValueError("expected bear, base and bull scenarios")
            cases = {}
            for case in CASES:
                scenario = row["scenarios"][case]
                raw = scenario["fcff"]
                if not isinstance(raw, list) or len(raw) != 3:
                    raise ValueError("three annual FCFF amounts required")
                flows = [value({"fcff": x}, "fcff") for x in raw]
                wacc, growth = value(scenario, "wacc"), value(scenario, "terminal_growth")
                ev, per_share = dcf(flows, wacc, growth, bridge, shares)
                _, stressed = dcf(flows, wacc + Decimal(".01"), growth, bridge, shares)
                fair = per_share * fx
                cases[case] = dict(
                    ev=str(ev),
                    fair_price=str(fair),
                    currency=quote_ccy,
                    wacc_plus_100bp_price=str(stressed * fx) if stressed > 0 else None,
                    margin=str(1 - price / fair) if fair > 0 else None,
                )
            prices = [Decimal(cases[c]["fair_price"]) for c in CASES]
            if prices != sorted(prices) or min(prices) <= 0:
                raise ValueError("nonpositive or unordered scenario equity values")
            output.update(cases=cases, margin=cases["base"]["margin"])
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
            output["reason"] = str(exc)
    return sorted(
        result,
        key=lambda r: (
            r["margin"] is None,
            -Decimal(r["margin"]) if r["margin"] else 0,
            r["exchange"],
            r["code"],
        ),
    )
