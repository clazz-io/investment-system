"""Annual product accounting and retail-market evidence, both in their disclosed scopes."""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
import re

from .grid import number
from .ids import stable_id
from .macro_data import _as_of
from .macro_models import canonical_observation_hash


FIELDS = ("revenue", "cost", "gross_profit")
DRIVERS = {"revenue": ("volume", "price", "mix"), "cost": ("volume", "materials_and_mix")}
MARKET_METRICS = {"own_share_pct", "peer_share_pct", "market_retail_cny", "births_10k"}
KINDS = ("company_accounts", "company_market", "valuation_interim", "valuation_quarter", "product_ytd",
         "issuer_baseline")


def required_text(obj, field):
    value = obj.get(field)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"missing or invalid {field}")
    return value


def pair(row):
    if not isinstance(row, dict):
        raise ValueError("expected a revenue and cost row")
    r, c = (number(row.get(k), signed=True) for k in ("revenue", "cost"))
    return dict(revenue=r, cost=c, gross_profit=r - c)


def product_amounts(row):
    if isinstance(row, dict) and "gross_profit" in row:
        revenue = number(row.get("revenue"), signed=True)
        gross = number(row["gross_profit"], signed=True)
        if "cost" in row and number(row["cost"], signed=True) != revenue - gross:
            raise ValueError("product gross profit disagrees with revenue less cost")
        return {"revenue": revenue, "cost": revenue - gross, "gross_profit": gross}
    return pair(row)


def check_company_card(card, raw, now):
    symbol = required_text(card, "symbol")
    if not re.fullmatch(r"[0-9]{6}\.(?:SZ|SH|BJ)|[0-9]{5}\.HK", symbol):
        raise ValueError("invalid exchange-qualified symbol")
    required_text(card, "locator")
    url = required_text(card, "source_url")
    pdf = re.fullmatch(r"https://static\.cninfo\.com\.cn/finalpage/(\d{4}-\d{2}-\d{2})/\d+\.pdf", url, re.I)
    hk = re.fullmatch(
        r"https://www1?\.hkexnews\.hk/listedco/listconews/sehk/(\d{4})/(\d{4})/(\d{8})\d+(?:_[ce])?\.pdf",
        url,
        re.I,
    )
    nbs = re.fullmatch(r"https://www\.stats\.gov\.cn/sj/zxfb/(\d{6})/t(\d{8})_\d+\.html", url)
    if pdf or hk:
        if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
            raise ValueError("expected complete disclosure PDF")
        published = date.fromisoformat(pdf[1] if pdf else hk[3])
    elif nbs and card["kind"] == "company_market" and b"<html" in raw[:8192].lower():
        published = date.fromisoformat(nbs[2])
    else:
        raise ValueError("unsupported official source or original format")
    period = date.fromisoformat(required_text(card, "period_end"))
    endpoints = {"valuation_interim": (6, 30), "valuation_quarter": (9, 30), "product_ytd": (9, 30)}
    if (
        period.isoformat() != card["period_end"]
        or (period.month, period.day) != endpoints.get(card["kind"], (12, 31))
        or not period <= published <= now.date()
    ):
        raise ValueError("unexpected or unpublished statement period")
    if card["kind"] == "issuer_baseline":
        from .issuer_review import validate_baseline
        return validate_baseline(card)
    if card["kind"] in ("valuation_quarter", "product_ytd"):
        from .integrated_dairy import check_filing

        check_filing(card)
        return stable_id(card["kind"], symbol, period.isoformat())
    if card["kind"] == "valuation_interim":
        from .valuation import check_interim

        check_interim(card)
        return stable_id("valuation-interim", symbol, period.isoformat())
    if card["kind"] == "company_market":
        metric = required_text(card, "metric")
        if metric not in MARKET_METRICS:
            raise ValueError("unsupported market metric")
        dimensions = [
            required_text(card, k) for k in ("subject", "category", "geography", "channel", "panel")
        ]
        for key in ("value", "prior_value"):
            if key == "prior_value" and card.get(key) is None:
                continue
            value = number(card.get(key))
            if metric.endswith("_pct") and value > 100:
                raise ValueError("share must be within 0..100")
        return stable_id("market", symbol, metric, *dimensions, period.isoformat())
    if card.get("currency") != "CNY":
        raise ValueError("annual accounts require CNY yuan")
    required_text(card, "basis")
    scope = card.get("product_scope", "main")
    if scope not in ("main", "consolidated", "contracts"):
        raise ValueError("unsupported product scope")
    pair(card.get("consolidated"))
    if scope == "main":
        pair(card.get("main"))
        pair(card.get("other_business"))
    elif "main" in card or "other_business" in card:
        raise ValueError("consolidated product scope cannot include a main/other split")
    rows = card.get("products")
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing product rows")
    seen = set()
    for row in rows:
        product_amounts(row)
        name = required_text(row, "product")
        if name in seen:
            raise ValueError("duplicate product")
        seen.add(name)
        if "volume" in row:
            number(row["volume"])
            required_text(row, "volume_unit")
        if "volume_basis" in row:
            required_text(row, "volume_basis")
        if "volume_yoy_pct" in row:
            number(row["volume_yoy_pct"], signed=True)
        for side, keys in DRIVERS.items():
            allocated = row.get(side + "_drivers", {})
            if not isinstance(allocated, dict) or allocated.keys() - set(keys):
                raise ValueError("unsupported driver")
            for v in allocated.values():
                number(v, signed=True)
    missing = card.get("undisclosed", {})
    if not isinstance(missing, dict) or not all(
        isinstance(scope, str) and isinstance(fields, list) and all(isinstance(f, str) and f for f in fields)
        for scope, fields in missing.items()
    ):
        raise ValueError("expected undisclosed fields grouped by scope")
    for key in ("gaps", "notes"):
        if not isinstance(card.get(key, []), list) or not all(isinstance(x, str) for x in card.get(key, [])):
            raise ValueError(f"invalid {key}")
    if "disclosure" in card or scope == "contracts":
        annual(card)  # Validate supplementary evidence before registering a revision.
    return stable_id("annual-products", symbol, period.isoformat())


def _disclosure(card, products, target, gap):
    """Check a second published total without treating a residual as an observed cost."""
    scope = card.get("product_scope", "main")
    if "disclosure" not in card and scope != "contracts":
        return None
    evidence = card.get("disclosure")
    if not isinstance(evidence, dict):
        raise ValueError("expected a disclosure with an original table locator")
    kind = required_text(evidence, "kind")
    locator = required_text(evidence, "locator")
    check = dict(kind=kind, locator=locator)
    if kind == "inventory_write_down" and scope == "consolidated":
        # Positive for expense, negative for reversal. Never allocate to a product.
        if set(evidence) != {"kind", "locator", "amount"}:
            raise ValueError("expected only the signed charge or reversal")
        amount = number(evidence["amount"], signed=True)
        return dict(check, amount=amount, before_adjustment=gap.copy())
    if kind == "rounded_wan" and scope == "consolidated":
        # The original table has two decimals in ten-thousand yuan (one step = 100 yuan).
        if set(evidence) != {"kind", "locator", "total_wan"}:
            raise ValueError("expected reported total in ten-thousand yuan")
        total_wan = evidence["total_wan"]
        if not isinstance(total_wan, dict) or set(total_wan) != {"revenue", "cost"}:
            raise ValueError("expected only revenue and cost in the original unit")
        rounded_total = pair(total_wan)
        for key in ("revenue", "cost"):
            shown = rounded_total[key] * 10000
            expected = target[key].quantize(Decimal("1E2"), rounding=ROUND_HALF_UP)
            if (any(row[key] % 100 for row in products.values())
                    or shown != expected or target[key] + gap[key] != shown):
                raise ValueError("detail or reported total disagrees at disclosure precision")
        return dict(check, total_wan=rounded_total, step_cny="100")
    if kind == "contracts" and scope == "contracts":
        if set(evidence) != {"kind", "locator", "total", "lease_revenue"}:
            raise ValueError("expected contract totals and independently disclosed lease revenue")
        if not isinstance(evidence["total"], dict) or set(evidence["total"]) != {"revenue", "cost"}:
            raise ValueError("expected only contract revenue and cost")
        total = pair(evidence["total"])
        rent = number(evidence["lease_revenue"])
        if rent <= 0 or total["revenue"] + rent != target["revenue"] or any(
            total[k] != target[k] + gap[k] for k in FIELDS
        ):
            raise ValueError("contract details or separate revenue do not tie")
        return dict(check, total=total, lease_revenue=rent, cost_outside_table=-gap["cost"], lease_cost=None)
    if kind == "unpaired" and scope == "main":
        if set(evidence) != {"kind", "locator", "product", "revenue", "regions"}:
            raise ValueError("expected separate revenue and regional cross-check")
        label = required_text(evidence, "product")
        revenue = number(evidence["revenue"])
        regions = evidence["regions"]
        if (not isinstance(regions, dict) or len(regions) < 2 or label in products or revenue <= 0
                or revenue != -gap["revenue"] or gap["cost"] != 0
                or any(sum(pair(r)[k] for r in regions.values()) != target[k] for k in FIELDS)):
            raise ValueError("independent totals do not match the main business")
        return dict(check, product=label, revenue=revenue, cost=None, regions=regions)
    raise ValueError("unexpected disclosure type or scope")


def annual(card):
    products = {r["product"]: product_amounts(r) for r in card["products"]}
    group = pair(card["consolidated"])
    main = other = statement_gap = None
    target = group
    if card.get("product_scope", "main") == "main":
        main, other = pair(card["main"]), pair(card["other_business"])
        target = main
        statement_gap = {k: main[k] + other[k] - group[k] for k in FIELDS}
    product_gap = {k: sum(p[k] for p in products.values()) - target[k] for k in FIELDS}
    disclosure = _disclosure(card, products, target, product_gap)
    if disclosure and disclosure["kind"] == "unpaired" and any(statement_gap.values()):
        raise ValueError("independent totals require a reconciled main/other split")
    if disclosure and disclosure["kind"] == "inventory_write_down":
        product_gap["cost"] += disclosure["amount"]
        product_gap["gross_profit"] -= disclosure["amount"]
    ok = not any(product_gap.values()) and not any((statement_gap or {}).values())
    return dict(
        period_end=card["period_end"],
        products=products,
        main=main,
        other_business=other,
        consolidated=group,
        product_gap=product_gap,
        statement_gap=statement_gap,
        reconciled=ok,
        **({"disclosure": disclosure} if disclosure else {}),
    )


def delta(a, b):
    return {k: a[k] - b[k] for k in FIELDS}


def percentage(n, d):
    return round(n * 100 / d, 2) if d > 0 else None


def compare_volume(current_row, prior_row):
    """Compare two observations of the same product in adjacent annual reports."""
    current = number(current_row["volume"]) if current_row.get("volume") is not None else None
    prior = number(prior_row["volume"]) if prior_row.get("volume") is not None else None
    unit, prior_unit = current_row.get("volume_unit"), prior_row.get("volume_unit")
    basis, prior_basis = current_row.get("volume_basis"), prior_row.get("volume_basis")
    disclosed = current_row.get("volume_yoy_pct")
    reported = number(disclosed, signed=True) if disclosed is not None else None
    reasons = []
    if current is None or prior is None:
        reasons.append("missing_volume")
    if not unit or not prior_unit:
        reasons.append("unit_unknown")
    elif unit != prior_unit:
        reasons.append("unit_mismatch")
    if not basis or not prior_basis:
        reasons.append("scope_unknown")
    elif basis != prior_basis:
        reasons.append("scope_mismatch")
    if prior == 0:
        reasons.append("zero_base")

    raw = None
    if current is not None and prior is not None and unit and unit == prior_unit:
        raw = percentage(current - prior, prior)
    matches = raw == reported if raw is not None and reported is not None else None
    consistent = matches if not reasons else None
    if matches is False:
        reasons.append("reported_rate_differs")
    if "unit_mismatch" in reasons or "scope_mismatch" in reasons:
        status = "incomparable"
    elif consistent is False:
        status = "conflict"
    elif reasons:
        status = "unknown"
    else:
        status = "comparable"
    return dict(
        current=current, prior=prior, unit=unit, prior_unit=prior_unit,
        current_basis=basis, prior_basis=prior_basis, raw_table_pct=raw,
        reported_pct=reported, raw_matches_reported=matches,
        calculated_pct=raw if status == "comparable" else None, consistent=consistent,
        status=status, reasons=reasons,
    )


def attribution(change, effects, *, fields_complete, components_complete=True):
    explained = sum((amount for amount in effects.values() if amount is not None), Decimal(0))
    residual = change - explained
    return dict(change=change, effects=effects, explained=explained, residual=residual,
                fields_complete=fields_complete, complete=fields_complete and components_complete and residual == 0)


def performance(current, prior):
    a, b = annual(current), annual(prior)
    if not a["reconciled"] or not b["reconciled"]:
        return {"status": "unreconciled"}
    if (
        current["symbol"] != prior["symbol"]
        or any(x.get("disclosure", {}).get("kind") == "inventory_write_down" for x in (a, b))
        or current.get("product_scope", "main") != prior.get("product_scope", "main")
        or current["basis"] != prior["basis"]
        or int(current["period_end"][:4]) - int(prior["period_end"][:4]) != 1
    ):
        return {"status": "incomparable"}
    scope = current.get("product_scope", "main")
    previous = b["products"]
    prior_rows = {r["product"]: r for r in prior["products"]}
    rows = {}
    for row in current["products"]:
        name = row["product"]
        values = a["products"][name]
        item = dict(
            revenue_share_pct=percentage(values["revenue"], a[scope]["revenue"]),
            gross_profit_share_pct=percentage(values["gross_profit"], a[scope]["gross_profit"]),
            gross_margin_pct=percentage(values["gross_profit"], values["revenue"]),
        )
        prev_row = prior_rows.get(name, {})
        if "volume" in row or "volume" in prev_row or "volume_yoy_pct" in row:
            item["volume"] = compare_volume(row, prev_row)
        rows[name] = item
        if name not in previous:
            item["delta"] = None
            continue
        change = delta(values, previous[name])
        item["delta"] = change
        for side, keys in DRIVERS.items():
            drivers = {k: number(v, signed=True) for k, v in row.get(side + "_drivers", {}).items()}
            item[side + "_bridge"] = attribution(
                change[side], {k: drivers.get(k) for k in keys}, fields_complete=set(drivers) == set(keys)
            )
        rev = item["revenue_bridge"]["effects"]
        cost = item["cost_bridge"]["effects"]
        gross = {
            "volume": rev["volume"] - cost["volume"] if None not in (rev["volume"], cost["volume"]) else None,
            "selling_price": rev["price"],
            "revenue_mix": rev["mix"],
            "materials_and_cost_mix": -cost["materials_and_mix"]
            if cost["materials_and_mix"] is not None
            else None,
        }
        item["gross_profit_bridge"] = dict(
            effects=gross, residual=change["gross_profit"] - sum(v for v in gross.values() if v is not None)
        )
        # When reviewed unit coverage is stable, algebra can recover volume vs unit revenue, never pure price vs mix.
        volume = item.get("volume")
        if (
            not row.get("revenue_drivers")
            and volume
            and volume["prior"]
            and volume["current"]
            and volume["status"] == "comparable"
        ):
            effect = (
                (volume["current"] - volume["prior"]) * previous[name]["revenue"] / volume["prior"]
            ).quantize(Decimal("0.01"))
            item["derived_revenue_bridge"] = {
                "volume_at_prior_unit_revenue": effect,
                "price_and_mix_combined": change["revenue"] - effect,
            }
    allocated = {}
    for driver in DRIVERS["revenue"]:
        found = [
            r["revenue_bridge"]["effects"][driver]
            for r in rows.values()
            if "revenue_bridge" in r and r["revenue_bridge"]["effects"][driver] is not None
        ]
        allocated[driver] = sum(found) if found else None
    scope_change = delta(a[scope], b[scope])
    # A new or disappearing label may be a reclassification. Its contribution to the
    # category sum is observable, but its economic year-over-year change is unknown.
    unmatched = {}
    for name in sorted(rows.keys() - previous.keys()):
        unmatched[name] = dict(presence="current_only", scope_contribution=a["products"][name]["revenue"])
    for name in sorted(previous.keys() - rows.keys()):
        unmatched[name] = dict(presence="prior_only", scope_contribution=-previous[name]["revenue"])
    product_bridges = {k: r["revenue_bridge"] for k, r in rows.items() if "revenue_bridge" in r}
    fields_complete = not unmatched and all(v["fields_complete"] for v in product_bridges.values())
    components_complete = all(v["complete"] for v in product_bridges.values())
    scope_bridge = attribution(scope_change["revenue"], allocated, fields_complete=fields_complete,
                               components_complete=components_complete)
    scope_bridge["product_residuals"] = {k: v["residual"] for k, v in product_bridges.items()}
    scope_bridge["unmatched_products"] = unmatched

    group_change = delta(a["consolidated"], b["consolidated"])
    other_change = delta(a["other_business"], b["other_business"]) if scope == "main" else None
    group_bridge = scope_bridge
    if other_change is not None:
        other = other_change["revenue"]
        group_bridge = dict(
            scope_bridge,
            **attribution(group_change["revenue"], allocated, fields_complete=fields_complete and other == 0,
                          components_complete=components_complete),
            other_business_residual=other,
        )
    result = {
        "status": "comparable",
        "products": rows,
        "prior_only": sorted(previous.keys() - rows.keys()),
        "main_delta": scope_change if scope == "main" else None,
        "consolidated_revenue_bridge": group_bridge,
        "other_business_delta": other_change,
        "consolidated_delta": group_change,
    }
    if scope == "main":
        result["main_revenue_bridge"] = scope_bridge
    return result


def market_evidence(cards):
    # Geography, product, channel and panel must all match for market size × share.
    scopes = {}
    for c in cards:
        scope = tuple(c[k] for k in ("category", "geography", "channel", "panel"))
        scopes.setdefault(scope, []).append(c)
    result = []
    for scope, observations in sorted(scopes.items()):
        sizes = [c for c in observations if c["metric"] == "market_retail_cny"]
        for c in observations:
            value = number(c["value"])
            prior = number(c["prior_value"]) if c.get("prior_value") is not None else None
            row = dict(
                subject=c["subject"],
                metric=c["metric"],
                scope=list(scope),
                value=value,
                prior=prior,
                change=value - prior if prior is not None else None,
                retail_bridge=None,
            )
            if c["metric"] == "own_share_pct" and prior is not None:
                row["break_even_market_change_pct"] = round((prior / value - 1) * 100, 2) if value else None
                if len(sizes) == 1 and sizes[0].get("prior_value") is not None:
                    m0, m1 = number(sizes[0]["prior_value"]), number(sizes[0]["value"])
                    row["retail_bridge"] = {
                        "market_effect": (m1 - m0) * prior / 100,
                        "share_effect": m1 * (value - prior) / 100,
                    }
            result.append(row)
    return result


def company_report(conn, symbol, as_of, period=None):
    cutoff = _as_of(as_of).isoformat()
    latest = {}
    for row in conn.execute(
        "SELECT * FROM documents WHERE kind IN ('company_accounts','company_market') "
        "AND subject_id=? AND created_at<=? ORDER BY document_key, version",
        (symbol, cutoff),
    ):
        c = json.loads(row["content_markdown"])
        latest[row["document_key"]] = dict(
            c, revision=row["version"], known_at=row["created_at"], receipt=row["content_sha256"]
        )
    accounts = {c["period_end"]: c for c in latest.values() if c["kind"] == "company_accounts"}
    end = period or max(accounts, default=None)
    report = dict(
        model_version="company-products-v2",
        symbol=symbol,
        as_of=cutoff,
        period_end=end,
        status="no_verified_accounts",
        annual=[],
        comparison=None,
        market=[],
        sources=[],
        gaps=[],
        notes=[],
    )
    if end is None:
        return report
    end_date = date.fromisoformat(end)
    if (end_date.month, end_date.day) != (12, 31):
        raise ValueError("expected December year-end")
    prior_end = f"{end_date.year - 1:04d}-12-31"
    candidates = [c for c in latest.values() if c["period_end"] == end or c["period_end"] == prior_end]
    report["sources"] = [
        {
            k: c[k]
            for k in (
                "period_end",
                "kind",
                "locator",
                "source_url",
                "raw_sha256",
                "known_at",
                "receipt",
                "revision",
                "verification_status",
            )
        }
        for c in candidates
    ]
    inputs = {"symbol": symbol, "period": end, "receipts": [c["receipt"] for c in candidates]}
    # Valuation consumes the unchanged accounting facts; keep the original input fingerprint.
    report["accounting_inputs_hash"] = canonical_observation_hash(dict(model="company-products-v1", **inputs))
    report["inputs_hash"] = canonical_observation_hash(dict(model=report["model_version"], **inputs))
    current = accounts.get(end)
    if not current or current["verification_status"] != "verified":
        return report
    prior = accounts.get(prior_end)
    report["annual"] = [annual(current)]
    if prior and prior["verification_status"] == "verified":
        report["annual"].insert(0, annual(prior))
        report["comparison"] = performance(current, prior)
    report["status"] = "reconciled" if all(x["reconciled"] for x in report["annual"]) else "unreconciled"
    markets = [
        c for c in candidates if c["kind"] == "company_market" and c["verification_status"] == "verified"
    ]

    def series_key(c):
        return tuple(c[k] for k in ("metric", "subject", "category", "geography", "channel", "panel"))

    previous_values = {series_key(c): c["value"] for c in markets if c["period_end"] == prior_end}
    current_market = [
        dict(c, prior_value=c.get("prior_value", previous_values.get(series_key(c))))
        for c in markets
        if c["period_end"] == end
    ]
    report["market"] = market_evidence(current_market)
    report.update(
        gaps=current.get("gaps", []),
        notes=current.get("notes", []),
        undisclosed={
            scope: {k: None for k in keys} for scope, keys in current.get("undisclosed", {}).items()
        },
    )
    # Exact money amounts remain decimal strings at the JSON boundary.
    return json.loads(json.dumps(report, default=str))
