"""Reviewed consolidated baselines and explicit, conditional enterprise-value scenarios."""
from decimal import Decimal
import json

from .grid import number
from .ids import stable_id
from .macro_data import _as_of
from .macro_models import canonical_observation_hash


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("provide the source basis and disclosure limits")


def validate_baseline(card):
    if card.get("currency") != "CNY":
        raise ValueError("use CNY yuan for both consolidated periods")
    for name in ("basis", "limits"):
        _text(card.get(name))
    for year in ("current", "prior"):
        data = card.get(year)
        if not isinstance(data, dict) or set(data) != {"revenue", "cost", "operating_cash", "capex"}:
            raise ValueError("expected consolidated revenue, cost, operating cash and disclosed capex")
        for key, value in data.items():
            number(value, signed=key == "operating_cash")
    for field in ("revenues", "costs"):
        if field not in card:
            continue
        items = card[field]
        if not isinstance(items, dict) or len(items) < 2:
            raise ValueError("supply independently disclosed detail")
        for name, value in items.items():
            _text(name)
            number(value)
    return stable_id("issuer-baseline", card["symbol"], card["period_end"])


def baseline(conn, symbol, as_of, period=None):
    rows = conn.execute(
        "SELECT content_markdown,version,created_at,content_sha256 FROM documents "
        "WHERE kind='issuer_baseline' AND subject_id=? AND created_at<=? ORDER BY version",
        (symbol, _as_of(as_of).isoformat()),
    )
    filings = {}
    for row in rows:
        item = json.loads(row["content_markdown"])
        filings[item["period_end"]] = dict(item, revision=row["version"], recorded_at=row["created_at"],
                                            receipt=row["content_sha256"])
    card = filings.get(period or max(filings, default=None))
    if not card or card["verification_status"] != "verified":
        return {"status": "unverified" if card else "missing"}
    for name in ("current", "prior"):
        data = card[name]
        revenue = Decimal(data["revenue"])
        gross = revenue - Decimal(data["cost"])
        data["gross_margin_pct"] = str(round(gross * 100 / revenue, 2)) if revenue else None
        data["cash_after_capex"] = str(Decimal(data["operating_cash"]) - Decimal(data["capex"]))
    gaps = {}
    for field in ("revenue", "cost"):
        items = card.get(field + "s")
        gaps[field] = (str(sum(map(Decimal, items.values())) - Decimal(card["current"][field]))
                       if items else None)
    return dict(card, status="verified", detail_gaps=gaps)


def matches_baseline(base, annual):
    return (bool(annual["annual"]) and annual["period_end"] == base["period_end"]
            and all(Decimal(base["current"][k]) == Decimal(annual["annual"][-1]["consolidated"][k])
                    for k in ("revenue", "cost")))


def scenario_template(industry, base, annual):
    if base["status"] != "verified" or annual["status"] != "reconciled" or not matches_baseline(base, annual):
        raise ValueError("resolve product and consolidated accounts first")
    product = next(s for s in annual["sources"] if s["kind"] == "company_accounts"
                   and s["period_end"] == base["period_end"])
    drivers = {
        "aluminum": ("sold_tonnes", "price_per_tonne", "cost_per_tonne", "other_gross"),
        "grid": ("contracted_orders", "delivery_fraction", "other_revenue", "gross_margin"),
        "consumer": ("units_sold", "net_unit_price", "other_revenue", "gross_margin"),
        "electronics": ("units_sold", "net_unit_price", "other_revenue", "gross_margin"),
    }
    fields = (*drivers[industry], "operating_expenses", "tax_rate", "noncash", "capex",
              "working_capital_increase", "normalized_year_two_fcff", "wacc", "terminal_growth")
    return dict(symbol=base["symbol"], industry=industry, period_end=base["period_end"], currency="CNY",
                receipt=base["receipt"], product_receipt=product["receipt"], formed_at="", basis="",
                cases={name: dict(rationale="", invalidation="", **dict.fromkeys(fields))
                       for name in ("downside", "base", "upside")})


def scenario_value(conn, symbol, industry, as_of, assumptions, *, topics=None, template=False):
    """One explicit forecast year followed by a normalized perpetual FCFF. No default prices."""
    from .research_strategy import edition_at
    from .company_products import company_report

    cutoff = _as_of(as_of)
    sectors = (edition_at(cutoff) or {}).get("industries", {})
    if industry not in sectors:
        raise ValueError("unknown industry at cutoff")
    base = baseline(conn, symbol, cutoff)
    if base["status"] != "verified":
        raise ValueError("needs a verified consolidated baseline")
    annual = company_report(conn, symbol, cutoff)
    form = scenario_template(industry, base, annual)
    sector = sectors[industry]
    groups = {sub["name"] for sub in sector["segments"].values()}
    watch = (topics or {}).get(sector.get("topic"), {}).get("companies", [])
    catalog = {k for k, s in sectors.items() if any(symbol in sub["targets"] for sub in s["segments"].values())}
    if industry not in catalog and (catalog or not any(c["code"] == symbol and c["group"] in groups for c in watch)):
        raise ValueError("issuer outside selected industry")
    product = next(s for s in annual["sources"] if s["kind"] == "company_accounts"
                   and s["period_end"] == base["period_end"])
    if template:
        return form
    bound = ("symbol", "industry", "period_end", "currency", "receipt", "product_receipt")
    if not isinstance(assumptions, dict) or any(assumptions.get(k) != form[k] for k in bound):
        raise ValueError("bind assumptions to the issuer, industry, CNY and exact baseline")
    _text(assumptions.get("basis"))
    stamp = assumptions.get("formed_at")
    known = max(_as_of(base["recorded_at"]), _as_of(product["known_at"]))
    if not isinstance(stamp, str) or len(stamp) <= 10 or not known <= _as_of(stamp) <= cutoff:
        raise ValueError("use a formation instant after the source receipt and no later than cutoff")
    cases = assumptions.get("cases")
    if not isinstance(cases, dict) or set(cases) != {"downside", "base", "upside"}:
        raise ValueError("provide three explicit scenarios")
    results = {}
    for name, case in cases.items():
        if not isinstance(case, dict) or set(case) != set(form["cases"][name]):
            raise ValueError("expected the fields for this sector")
        _text(case.get("rationale"))
        _text(case.get("invalidation"))

        def amount(key, signed=False):
            return number(case.get(key), signed=signed)

        if industry == "aluminum":
            gross = amount("sold_tonnes") * (amount("price_per_tonne") - amount("cost_per_tonne")) + amount("other_gross", True)
        else:
            if industry == "grid":
                conversion = amount("delivery_fraction")
                if conversion > 1:
                    raise ValueError("invalid order conversion")
                revenue = amount("contracted_orders") * conversion + amount("other_revenue")
            else:
                revenue = amount("units_sold") * amount("net_unit_price") + amount("other_revenue")
            margin = amount("gross_margin", True)
            if margin > 1:
                raise ValueError("gross margin exceeds revenue")
            gross = revenue * margin
        ebit = gross - amount("operating_expenses")
        tax, wacc, growth = amount("tax_rate"), amount("wacc"), amount("terminal_growth", True)
        if not (tax <= 1 and 0 < wacc < 1 and -1 < growth < wacc):
            raise ValueError("invalid tax, discount or terminal rate")
        fcff = (ebit - max(ebit, 0) * tax + amount("noncash") - amount("capex")
                - amount("working_capital_increase", True))
        normalized = amount("normalized_year_two_fcff", True)
        # Never use a loss year or a cycle peak automatically as terminal cash flow.
        ev = (fcff + normalized / (wacc - growth)) / (1 + wacc) if normalized > 0 else None
        results[name] = dict(gross_profit=str(gross), operating_profit=str(ebit), fcff=str(fcff),
                             enterprise_value_cny=str(round(ev, 2)) if ev is not None else None,
                             status="conditional" if ev is not None else "no_positive_terminal_cashflow")
    return dict(symbol=symbol, industry=industry, as_of=cutoff.isoformat(), cases=results,
                model_version="sector-fcff-v1", assumptions=assumptions,
                inputs_hash=canonical_observation_hash(dict(model="sector-fcff-v1", assumptions=assumptions)))
