"""R1 annual/TTM research and end-of-session rolling FCFF. No network or writes."""

from datetime import datetime
from decimal import Decimal as D

from .cockpit_history import SHANGHAI
from .listing_identity import model_gap
from .company_registry import METRIC_DEFINITIONS, MODEL, listing, mappings, viewpoints
from .financial_facts import BRIDGE, check_proof, evidence, financial_snapshot
from .market_sessions import check_sessions, coverage, exchange_zone
from .opportunities import CASES, dcf
from .research_store import amount, dec, stamp, text


def operating_metrics(nums):
    cfo, capex = nums.get("operating_cash"), nums.get("capex")
    cash = cfo - capex if None not in (cfo, capex) else None
    margin = 1 - nums["cost"] / nums["revenue"] if nums.get("revenue") and "cost" in nums else None
    return cash, margin


def fcfe(cfo, capex, proceeds, repaid, adjustments, interest_class, interest):
    if None in (cfo, capex, proceeds, repaid, adjustments):
        return None
    if interest_class == "financing" and interest is not None:
        cfo -= interest
    elif interest_class != "operating":
        return None
    return cfo - capex + proceeds - repaid + adjustments


def pe(price, profit, weighted, market_cap):
    if profit is None or profit <= 0:
        return None, None
    return (
        price * weighted / profit if price and weighted and weighted > 0 else None,
        D(market_cap) / profit if market_cap and market_cap > 0 else None,
    )


def bridge(items, values, currency, day):
    if len(items) != 4 or {x["claim_or_asset_id"] for x in items} != set(BRIDGE):
        raise ValueError("incomplete or duplicate bridge")
    net = D(0)
    for x in items:
        k = x["claim_or_asset_id"]
        sign = 1 if k == "non_operating_assets" else -1
        n = amount(x["amount"])
        basis = x["value_basis"]
        text(x, "rationale")
        text(x, "sensitivity")
        if (
            x["currency"] != currency
            or x["scope"] != "consolidated"
            or x["measurement_date"] != day
            or x["included_in_fcff"] is not False
            or x["approved"] is not True
            or n < 0
            or x["direction"] != ("add" if sign == 1 else "subtract")
            or basis not in ("book_proxy", "estimated_economic")
            or k not in values
            or basis == "book_proxy"
            and n != D(values[k])
        ):
            raise ValueError(f"invalid BridgeItem: {k}")
        net += sign * n
    return net


def case(x, net, shares, price, fx):
    if set(x) != {"fcff", "wacc", "g", "rationale"}:
        raise ValueError("unsupported_basis: scenarios must inherit the common model basis")
    text(x, "rationale")
    if not isinstance(x["fcff"], list) or len(x["fcff"]) != 3 or shares <= 0 or price <= 0 or fx <= 0:
        raise ValueError("three future flows, positive price, FX and shares required")
    flows = list(map(amount, x["fcff"]))
    rate, g = amount(x["wacc"]), amount(x["g"])
    ev, unit = dcf(flows, rate, g, net, shares)
    tv = flows[-1] * (1 + g) / (rate - g) / (1 + rate) ** 3
    fair = unit * fx if unit > 0 and ev > 0 else None
    sens = {}
    for key, dr, dg in [
        ("wacc+100bp", ".01", "0"),
        ("wacc-100bp", "-.01", "0"),
        ("g+50bp", "0", ".005"),
        ("g-50bp", "0", "-.005"),
    ]:
        try:
            value, p = dcf(flows, rate + D(dr), g + D(dg), net, shares)
            if p <= 0 or value <= 0:
                raise ValueError("distress")
            sens[key] = dict(price=dec(p * fx))
        except ValueError as e:
            sens[key] = dict(price=None, reason=str(e))
    return dict(
        operating_ev=dec(ev),
        ordinary_equity=dec(ev + net),
        fair_price=dec(fair) if fair else None,
        margin=dec(1 - price / fair) if fair else None,
        upside=dec(fair / price - 1) if fair else None,
        terminal_share=dec(tv / ev) if ev > 0 else None,
        sensitivity=sens,
        limitation="terminal extrapolation from Y3" if fair else "distress_valuation_required",
    )


def localday(t):
    return datetime.fromisoformat(t).astimezone(SHANGHAI).date()


def market_plan(book, p):
    sid = p["security_id"]
    at = stamp(p["quote_at"])
    known = stamp(p["known_at"])
    through = stamp(p["coverage_until"])
    proof = evidence(book, p["evidence_id"])
    ev = check_proof(book, proof)
    listing_info = listing(book, sid, at)
    if reason := model_gap(listing_info):
        raise ValueError("unsupported_model: " + reason)
    day = localday(at)
    if (
        not at <= through <= known <= book.at
        or ev["known_at"] > known
        or day.weekday() > 4
        or p["currency"] != listing_info["quote_ccy"]
        or p["quote_type"] != "close"
        or p["adjustment_basis"] != "unadjusted"
        or p["session"] not in ("full", "half")
        or p["action_coverage"] != "reconciled"
        or p["suspended"] is not False
        or p["rights_checked"] is not True
        or p["dilution"] != "no_potential_dilution"
        or amount(p["price"]) <= 0
    ):
        raise ValueError("incomplete_market_context")
    clock = datetime.fromisoformat(at).astimezone(exchange_zone(listing_info["exchange"]))
    expected_hour = 12 if p["session"] == "half" else 16 if listing_info["exchange"] == "HKEX" else 15
    if (
        clock.hour != expected_hour
        or clock.minute > 10
        or (p["session"] == "half" and listing_info["exchange"] != "HKEX")
    ):
        raise ValueError("close time conflicts with session")
    for k in ("calendar_version", "calendar_locator", "action_locator", "share_locator", "price_locator"):
        text(p, k)
    if "calendar_evidence" in p or "calendar_hash" in p:
        raise ValueError("calendar evidence is server resolved")
    p = dict(p, calendar_evidence=coverage(book, listing_info["exchange"], p))
    if p.get("fx") is not None:
        fx = p["fx"]
        if (
            not stamp(fx["rate_at"]) <= stamp(fx["known_at"]) <= known
            or amount(fx["rate"]) <= 0
            or localday(stamp(fx["rate_at"])) != day
            or {fx["base"], fx["quote"]} != {"CNY", "HKD"}
            or not text(fx, "locator")
        ):
            raise ValueError("invalid FX")
    if p.get("ledger_quote"):
        from .app.calendar import register_utc_clock
        from .holding_research import instrument_key

        register_utc_clock(book.conn)
        link = p["ledger_quote"]
        row = book.conn.execute(
            """SELECT m.*,i.exchange FROM market_prices m JOIN instruments i USING(symbol)
          WHERE symbol=? AND trade_date=? AND adjustment=? AND utc_instant(ingested_at)<=?""",
            (link["symbol"], day.isoformat(), link["adjustment"], book.at),
        ).fetchone()
        if (
            not row
            or instrument_key(row["symbol"], row["exchange"])
            != (listing_info["exchange"], listing_info["code"])
            or row["adjustment"] not in ("none", "raw", "unadjusted")
            or amount(row["close"]) != amount(p["price"])
        ):
            raise ValueError("ledger quote mismatch")
        from .research_store import digest

        p = dict(p, ledger_quote_hash=digest(dict(row)))
    if not isinstance(p["class_shares"], dict) or any(amount(n) <= 0 for n in p["class_shares"].values()):
        raise ValueError("invalid share count")
    old = book.get("market", p["market_id"]) if "market_id" in p else None
    if old and (old["data"]["security_id"] != sid or old["data"]["quote_at"] != at):
        raise ValueError("market revision changes identity")
    return (
        "market",
        p.get("market_id"),
        dict(
            p,
            company_id=listing_info["company_id"],
            quote_at=at,
            known_at=known,
            coverage_until=through,
            proof=proof,
            mapping_ref=listing_info["mapping_ref"],
        ),
    )


def latest_quote(book, m, at):
    rows = [
        r
        for r in book.rows("market", m["company_id"])
        if r["data"]["security_id"] == m["security_id"] and r["data"]["quote_at"] <= at
    ]
    if not rows:
        raise ValueError("missing close")
    latest = max(r["data"]["quote_at"] for r in rows)
    selected = [r for r in rows if r["data"]["quote_at"] == latest]
    if len(selected) != 1:
        raise ValueError("conflicting close")
    return selected[0]


def market(book, m, at, currency, *, legacy=False):
    r = latest_quote(book, m, at)
    d = r["data"]
    check_proof(book, d["proof"])
    approval = book.approved(r["ref"])
    if d["mapping_ref"] != m["mapping_ref"] or d["coverage_until"] < at:
        raise ValueError("market coverage stale")
    if not legacy:
        check_sessions(book, d)
    fx = D(1)
    if m["quote_ccy"] != currency:
        f = d.get("fx")
        if not f or stamp(f["rate_at"]) > at:
            raise ValueError("missing suitable FX")
        fx = amount(f["rate"]) if f["base"] == currency else 1 / amount(f["rate"])
    return dict(approval=approval, quote=d, fx=dec(fx))


def conflicting_shares(counts, observed):
    """A partial witness can contradict an allocation, but cannot complete one."""
    return any(k not in counts or amount(counts[k]) != amount(v) for k, v in observed.items())


def calculate(book, p, *, legacy=False):
    """Legacy selection is exclusively for replaying runs predating policy 2."""
    at = stamp(p["valuation_at"])
    if at > book.at or p["period_end"] > localday(at).isoformat():
        raise ValueError("cutoff_violation")
    level = p["analysis_level"]
    if level not in ("L1", "L2"):
        raise ValueError("unsupported_model")
    sid = text(p, "security_id")
    m = listing(book, sid, at)
    if reason := model_gap(m):
        raise ValueError("unsupported_model: " + reason)
    cid = m["company_id"]
    snap = financial_snapshot(book, cid, p["period_end"], p["period_type"])
    values = snap["values"]
    if not values:
        raise ValueError("no verified financial facts")
    ccy = snap["currency"]
    if ccy not in MODEL["currencies"]:
        raise ValueError("unsupported_model: reporting currency")
    model = book.get("model", "fcff-rolling")
    definition = book.get("metric_definition", "annual")
    if model["data"] != MODEL or definition["data"] != METRIC_DEFINITIONS:
        raise ValueError("model_version_unavailable")
    ctx = {}
    gaps = {}
    listings = [x for x in mappings(book, at, provisional=not legacy) if x["company_id"] == cid]
    equal_rights = True
    for part in listings:
        k = part["security_id"]
        try:
            if part["economic_rights"] != "equal_ordinary":
                raise ValueError("unsupported rights")
            identity = listing(book, k, at)
            if reason := model_gap(identity):
                raise ValueError("unsupported_model: " + reason)
        except ValueError as e:
            equal_rights = False
            gaps[k] = str(e)
            continue
        try:
            ctx[k] = market(book, identity, at, ccy, legacy=legacy)
        except ValueError as e:
            gaps[k] = str(e)
    selected = ctx.get(sid)
    shares = price = fx = cap = None
    classes = {x["security_id"] for x in listings}
    if selected:
        counts = selected["quote"]["class_shares"]
        complete = set(counts) == classes and all(
            x["economic_rights"] == "equal_ordinary" for x in listings
        )
        # The price / EPS calculation needs period weights, never today's class counts.
        allow_price = complete if legacy else equal_rights
        if allow_price:
            price = amount(selected["quote"]["price"])
            fx = D(selected["fx"])
        if not complete or (not legacy and not equal_rights):
            gaps[sid] = "unknown rights or missing class shares"
        elif not legacy and any(
            conflicting_shares(counts, q["quote"]["class_shares"]) for q in ctx.values()
        ):
            gaps[sid] = "conflicting class shares"
        else:
            shares = sum(map(amount, counts.values()))
            if set(ctx) == classes and all(
                v["quote"]["class_shares"] == counts
                if legacy
                else set(v["quote"]["class_shares"]) == classes
                for v in ctx.values()
            ):
                cap = sum(
                    amount(v["quote"]["price"]) * amount(counts[k]) / D(v["fx"]) for k, v in ctx.items()
                )
            elif not legacy and set(ctx) == classes:
                gaps[sid] = "missing class shares"
    nums = {k: D(v) for k, v in values.items()}
    sec, group = pe(
        price / fx if price else None, nums.get("ordinary_profit"), nums.get("weighted_basic_shares"), cap
    )
    cash, margin = operating_metrics(nums)
    free = fcfe(
        nums.get("operating_cash"),
        nums.get("capex"),
        nums.get("debt_cash_proceeds"),
        nums.get("debt_principal_cash_repaid"),
        nums.get("adjustments"),
        snap["basis"][-1],
        nums.get("cash_interest_paid"),
    )
    metrics = {
        "security_pe_basic": sec,
        "issuer_blended_pe": group,
        "cash_after_capex": cash,
        "gross_margin": margin,
        "fcfe": free,
    }
    if not legacy:
        metrics.update(issuer_market_cap=cap, fcfe_yield=free / cap if cap and free is not None else None)
    result = dict(
        financial_currency=ccy,
        metrics={k: dec(v) if v is not None else None for k, v in metrics.items()},
        period_type=p["period_type"],
        market_gaps=gaps,
        missing={k: "missing or incomparable inputs" for k, v in metrics.items() if v is None},
    )
    manifest = dict(
        security_id=sid,
        company_id=cid,
        identity=m,
        model_ref=model["ref"],
        metric_definition_ref=definition["ref"],
        analysis_level=level,
        as_of=book.at,
        valuation_at=at,
        analysis_mode="recorded_state",
        historical=p.get("historical", False),
    )
    snapshots = dict(financial=snap, market=dict(quotes=ctx, valuation_at=at, policy=model["ref"]))
    if not legacy:
        manifest["dependency_policy"] = 2
        snapshots["market"]["listings"] = {x["security_id"]: x["mapping_ref"] for x in listings}
        from .valuation_dependencies import missing_reasons

        result["missing"] = missing_reasons(snap, result, sid, selected is not None, equal_rights)
    if level == "L1" and "assumptions" in p:
        raise ValueError("L1 does not accept forecasts")
    if level == "L1":
        if all(v is None for v in metrics.values()):
            raise ValueError("no usable L1 indicator")
    else:
        if not price or not shares or m["company"]["industry"] not in MODEL["industries"] or cash is None:
            raise ValueError("unsupported_model or incomplete_market_context")
        a = p["assumptions"]
        expected = {k: MODEL[k] for k in ("forecast_basis", "price_basis", "tax_basis", "cashflow_type")}
        commentary = (
            "rationale",
            "historical_difference",
            "invalidation",
            "capital_structure",
            "risk",
            "selection_reason",
            "operating_drivers",
            "lease_policy",
        )
        if (
            set(a)
            != set(expected)
            | set(commentary)
            | {
                "model_currency",
                "discount_basis",
                "formed_at",
                "terminal_normalized",
                "ordinary_equity_positive",
                "bridge",
                "cases",
            }
            or set(a["cases"]) != set(CASES)
            or any(a.get(k) != v for k, v in expected.items())
            or a.get("model_currency") != ccy
            or a.get("discount_basis")
            != dict(
                currency=ccy,
                price_basis="nominal",
                wacc_tax_basis="after_tax",
                rate_convention="effective_annual",
            )
            or a.get("terminal_normalized") is not True
            or a.get("ordinary_equity_positive") is not True
        ):
            raise ValueError("unsupported_basis: FCFF, currency, nominal, tax or terminal conditions")
        for k in commentary:
            text(a, k)
        views = viewpoints(book, cid)
        primary = next((r for r in views if r["ref"] == p["primary_thesis_ref"]), None)
        if not primary or primary["data"]["status"] != "supported" or primary["issues"]:
            raise ValueError("explicit supported primary thesis required")
        relevant = [r for r in views if not r["excluded"] and r["data"]["status"] != "draft"]
        formed = stamp(a["formed_at"])
        if (
            not max(
                [
                    at,
                    model["recorded_at"],
                    book.exact(m["mapping_ref"])["recorded_at"],
                    *(
                        book.exact(q["approval"]["verification_ref"])["recorded_at"]
                        for k, q in ctx.items()
                        if legacy or k == sid
                    ),
                    *(r["recorded_at"] for r in relevant),
                    *(
                        book.exact(i["verification_ref"])["recorded_at"]
                        for i in snap["inputs"]
                        if i["verification_ref"]
                        and (
                            legacy
                            or (
                                i["status"] == "verified"
                                and set(book.exact(i["fact_ref"])["data"]["values"])
                                & {*BRIDGE, "capex", "operating_cash"}
                            )
                        )
                    ),
                ]
            )
            <= formed
            <= book.at
        ):
            raise ValueError("cutoff_violation")
        conflicts = [r["ref"] for r in relevant if r["issues"]]
        manifest.update(
            primary_thesis_ref=primary["ref"],
            related_thesis_refs=[r["ref"] for r in relevant if r != primary],
            excluded=[r["ref"] for r in views if r["excluded"]],
            conflicts=conflicts,
        )
        net = bridge(a["bridge"], values, ccy, localday(at).isoformat())
        if not legacy:
            result["metrics"]["market_ev"] = dec(cap - net) if cap is not None else None
            if cap is None:
                result["missing"]["market_ev"] = result["missing"]["issuer_market_cap"]
        cases = {k: case(a["cases"][k], net, shares, price, fx) for k in CASES}
        prices = [D(v["fair_price"]) for v in cases.values() if v["fair_price"] is not None]
        result.update(
            cases=cases,
            bridge_net=dec(net),
            bridge_sources={
                k: [
                    i
                    for i in snap["inputs"]
                    if i["status"] == "verified" and k in book.exact(i["fact_ref"])["data"]["values"]
                ]
                for k in BRIDGE
            },
            conflicts=conflicts,
            bridge_differences={
                x["claim_or_asset_id"]: dec(amount(x["amount"]) - nums[x["claim_or_asset_id"]])
                for x in a["bridge"]
            },
        )
        if len(prices) != 3 or sorted(prices) != prices:
            result["blocked"] = "distress or inverted scenarios"
        snapshots["assumptions"] = a
    return manifest, snapshots, result
