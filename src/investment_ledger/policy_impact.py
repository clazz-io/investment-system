"""Point-in-time research on an ad valorem trade measure, separate from investment decisions."""

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from .app import audit
from .app.ports import Actor
from .app.uow import write_unit
from .company_products import required_text
from .grid import number
from .ids import sha256_bytes, sha256_file, stable_id
from .macro_models import canonical_observation_hash

MODEL = "trade-product-impact-v1"
KIND = "trade_policy_judgment"
CN = timezone(timedelta(hours=8))


def day(value):
    return date.fromisoformat(value)


def fraction(value):
    rate = number(value)
    if rate > 1:
        raise ValueError("expected a fraction between 0 and 1")
    return rate


def verify_sources(sources, directory, cutoff, symbol):
    if not isinstance(sources, dict) or not sources:
        raise ValueError("missing evidence")
    root = Path(directory).resolve(strict=True)
    for s in sources.values():
        published = day(s["published"])
        if published > cutoff or s["owner"] not in ("policy", symbol):
            raise ValueError("future or cross-company evidence")
        required_text(s, "locator")
        url = urlsplit(s["url"])
        if url.scheme != "https" or not url.hostname:
            raise ValueError("expected a public HTTPS disclosure")
        if url.hostname == "static.cninfo.com.cn" and f"/finalpage/{published}/" not in url.path:
            raise ValueError("publication date differs from disclosure URL")
        name = required_text(s, "file")
        path = (root / name).resolve(strict=True)
        if (
            Path(name).name != name
            or path.parent != root
            or not path.is_file()
            or sha256_file(path) != s["sha256"]
        ):
            raise ValueError("original evidence path or digest mismatch")


def source(sources, key, owner):
    item = sources.get(key)
    if not item or item["owner"] != owner:
        raise ValueError("missing source for requested issuer or policy")
    return item


def measure_row(row, sources, symbol):
    ref = source(sources, row["source"], symbol)
    start, end = day(row["start"]), day(row["end"])
    if not start <= end <= day(ref["published"]):
        raise ValueError("invalid accounting period for source")
    product = required_text(row, "product")
    scope = required_text(row, "scope") if "scope" in row else None
    basis = required_text(row, "basis")
    if row.get("currency") != "CNY":
        raise ValueError("expected comparable CNY yuan")
    revenue = number(row["revenue"])
    cost = number(row["cost"]) if row.get("cost") is not None else None
    gross = revenue - cost if cost is not None else None
    return (product, basis, scope, start, end), {
        "revenue": revenue,
        "cost": cost,
        "gross": gross,
        "gross_margin": gross / revenue if revenue and gross is not None else None,
    }


def freeze_judgment(conn, case, originals, clock):
    symbol = required_text(case, "symbol")
    event_id = required_text(case, "event_id")
    event = conn.execute("SELECT * FROM analysis_policy_events WHERE event_id=?", (event_id,)).fetchone()
    if (
        not event
        or event["category"] != "trade"
        or event["verification_status"] != "verified"
        or not event["announced_at"]
        or not event["effective_at"]
    ):
        raise ValueError("expected a verified trade event")
    cutoff = day(case["cutoff"])
    now = clock.now()
    if (
        cutoff > now.astimezone(CN).date()
        or datetime.fromisoformat(event["announced_at"]).astimezone(CN).date() != cutoff
    ):
        raise ValueError("freeze must use announcement day")
    terms = json.loads(event["evidence_json"])
    sources = case["sources"]
    verify_sources(sources, originals, cutoff, symbol)
    for item in ("notice", "rate_schedule"):
        if source(sources, terms[item], "policy")["sha256"] != terms[item + "_sha256"]:
            raise ValueError("wrong event evidence")
    effective = datetime.fromisoformat(event["effective_at"]).astimezone(CN).date()
    if (
        terms["instrument"] not in ("deposit", "duty")
        or not terms["codes"]
        or not all(re.fullmatch(r"\d{8}", x) for x in terms["codes"])
        or not terms["origin"]
        or not terms["description"]
    ):
        raise ValueError("invalid customs scope")
    rates = {fraction(r) for r in terms["rates"]}
    if (
        not rates
        or min(rates) != fraction(terms["rate_low"])
        or max(rates) != fraction(terms["rate_high"])
        or effective < cutoff
    ):
        raise ValueError("invalid effective date or rate range")
    if terms.get("end_exclusive") is not None and day(terms["end_exclusive"]) <= effective:
        raise ValueError("invalid end date")
    baseline_keys = [measure_row(row, sources, symbol)[0] for row in case["baseline"]]
    if len(baseline_keys) != len(set(baseline_keys)):
        raise ValueError("duplicate baseline observation")
    channels = case["channels"]
    if set(channels) != {"import_cost", "domestic_substitution"}:
        raise ValueError("record both economic channels")
    for node in channels.values():
        for field in ("product", "hypothesis", "test", "gaps"):
            required_text(node, field)
        source(sources, node["source"], symbol)
    exposure = case["customs_exposure"]
    if exposure is not None:
        source(sources, exposure["source"], symbol)
        if exposure["origin"] != terms["origin"] or exposure["code"] not in terms["codes"]:
            raise ValueError("unmatched historical customs exposure")
        number(exposure["value_cny"])
        if day(exposure["period_end"]) > day(sources[exposure["source"]]["published"]):
            raise ValueError("future exposure")
    body = dict(
        model=MODEL,
        **{
            k: case[k]
            for k in ("symbol", "event_id", "cutoff", "sources", "baseline", "channels", "customs_exposure")
        },
        terms=terms,
        effective=str(effective),
        event_receipt=event["content_sha256"],
        reconstruction=True,
    )
    stored = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = sha256_bytes(stored.encode())
    key = stable_id("trade-judgment", symbol, event_id)
    with write_unit(conn):
        old = conn.execute(
            "SELECT content_sha256,created_at FROM documents WHERE document_id=?", (key,)
        ).fetchone()
        if old and old[0] != digest:
            raise ValueError("frozen judgment conflict")
        if not old:
            conn.execute(
                "INSERT INTO documents(document_id,kind,document_key,version,content_markdown,content_sha256,created_at,created_by,subject_type,subject_id) VALUES(?,?,?,0,?,?,?,'research-policy','company',?)",
                (key, KIND, key, stored, digest, now.isoformat(), symbol),
            )
            audit.record(
                conn,
                actor=Actor("research-policy"),
                action="research.policy.freeze",
                subject_type="company",
                subject_id=symbol,
                occurred_at=now.isoformat(),
                detail={"document": key, "sha256": digest},
            )
    return dict(freeze_id=key, receipt=digest, recorded_at=old[1] if old else now.isoformat(), judgment=body)


def load_frozen(conn, key):
    row = conn.execute(
        "SELECT content_markdown,content_sha256 FROM documents WHERE document_id=? AND kind=?", (key, KIND)
    ).fetchone()
    if not row or sha256_bytes(row[0].encode()) != row[1]:
        raise ValueError("missing or altered frozen judgment")
    return json.loads(row[0]), row[1]


def period_relation(start, end, effective, expires):
    if end < effective:
        return "pre_effective"
    if expires and start >= expires:
        return "after_window"
    if start < effective or (expires and end >= expires):
        return "mixed"
    return "within_window"


def group_attribution_status(evidence, financial_periods, policy_products, effective, expires):
    # Legacy scope is a free-text source label. Only an explicit consolidated
    # disclosure can describe a group total; component amounts are never added.
    if evidence["scope"] != "consolidated":
        return "scope_not_consolidated"
    products = evidence.get("policy_products")
    if not isinstance(products, list) or not all(isinstance(p, str) for p in products):
        return "policy_products_unverified"
    if set(products) != policy_products:
        return "policy_products_mismatch"
    start, end = evidence.get("start"), evidence["end"]
    if (evidence.get("statement_basis"), start, end) not in financial_periods:
        return "consolidated_statement_period_unmatched"
    if period_relation(day(start), day(end), effective, expires) != "within_window":
        return "outside_or_mixed_policy_window"
    return "group_total"


def review_attributions(frozen, attributions, sources, rows, effective, expires):
    periods = {(r["basis"], r["start"], r["end"]) for r in rows if r.get("scope") == "consolidated"}
    products = {channel["product"] for channel in frozen["channels"].values()}
    checks = []
    amounts = []
    seen = set()
    for index, evidence in enumerate(attributions):
        metric = evidence["metric"]
        receipt = canonical_observation_hash(evidence)
        if metric not in ("cost", "gross", "value") or receipt in seen:
            raise ValueError("unknown metric or duplicate direct disclosure")
        seen.add(receipt)
        ref = source(sources, evidence["source"], frozen["symbol"])
        end = day(evidence["end"])
        if (
            evidence["event_id"] != frozen["event_id"]
            or evidence["basis"] != "issuer_quantified_policy_effect"
            or not effective <= end <= day(ref["published"])
            or (evidence.get("start") is not None and day(evidence["start"]) > end)
        ):
            raise ValueError("need event-specific issuer attribution for a relevant reporting period")
        required_text(evidence, "locator")
        required_text(evidence, "scope")
        amounts.append(number(evidence["delta_cny"], signed=True))
        status = group_attribution_status(evidence, periods, products, effective, expires)
        checks.append(dict(disclosure_index=index, metric=metric, status=status))

    eligible = [attributions[c["disclosure_index"]] for c in checks if c["status"] == "group_total"]
    windows = {(e["start"], e["end"]) for e in eligible}
    statement_bases = {e["statement_basis"] for e in eligible}
    counts = Counter(e["metric"] for e in eligible)
    group = {}
    for check in checks:
        if check["status"] == "group_total":
            if len(windows) > 1:
                check["status"] = "multiple_group_periods"
            elif len(statement_bases) > 1:
                check["status"] = "multiple_statement_bases"
            elif counts[check["metric"]] > 1:
                check["status"] = "ambiguous_group_amount"
            else:
                group[check["metric"]] = amounts[check["disclosure_index"]]
    result = dict(
        attribution="not_identified_from_operating_observations",
        attributable_cost_cny=group.get("cost"),
        attributable_gross_cny=group.get("gross"),
        attributable_value_cny=group.get("value"),
    )
    if checks:
        result.update(attribution="issuer_quantified" if group else "issuer_quantified_scoped_only",
                      attribution_checks=checks, group_attribution_period=None)
    if group:
        start, end = next(iter(windows))
        result["group_attribution_period"] = dict(start=start, end=end)
        result["group_statement_basis"] = next(iter(statement_bases))
    return result


def review_judgment(frozen, observations, originals, as_of):
    symbol = frozen["symbol"]
    cutoff, effective, end_day = map(day, (frozen["cutoff"], frozen["effective"], as_of))
    if (
        observations["symbol"] != symbol
        or not isinstance(observations["event_ids"], list)
        or frozen["event_id"] not in observations["event_ids"]
        or end_day < cutoff
    ):
        raise ValueError("wrong company or review date")
    sources = observations["sources"]
    verify_sources(sources, originals, end_day, symbol)
    if any(day(s["published"]) <= cutoff for s in sources.values()):
        raise ValueError("review requires subsequently published evidence")
    expires = day(frozen["terms"]["end_exclusive"]) if frozen["terms"].get("end_exclusive") else None
    successor = observations.get("supersession")
    if successor:
        ref = source(sources, successor["source"], "policy")
        new_start = day(successor["effective"])
        if (
            successor["replaces_event_id"] != frozen["event_id"]
            or new_start <= effective
            or day(ref["published"]) > new_start
        ):
            raise ValueError("invalid superseding measure")
        expires = min(new_start, expires) if expires else new_start
    baseline = dict(measure_row(r, frozen["sources"], symbol) for r in frozen["baseline"])
    rows = []
    seen = set()
    for item in observations["financials"]:
        identity, current = measure_row(item, sources, symbol)
        if identity in seen:
            raise ValueError("duplicate follow-up observation")
        seen.add(identity)
        product, basis, scope, start, end = identity
        # Match the same fiscal calendar dates in the previous year, with identical reporting boundaries.
        prior = next(
            (
                v
                for (p, b, reporting_scope, s, e), v in baseline.items()
                if (p, b, reporting_scope) == (product, basis, scope)
                and (s.year + 1, s.month, s.day, e.year + 1, e.month, e.day)
                == (start.year, start.month, start.day, end.year, end.month, end.day)
            ),
            None,
        )
        changes = {
            k: v - prior[k] if prior and v is not None and prior[k] is not None else None
            for k, v in current.items()
        }
        rows.append(
            dict(
                **item,
                observed=current,
                delta_yoy=changes,
                period_relation=period_relation(start, end, effective, expires),
            )
        )
    signals = []
    for item in observations["signals"]:
        ref = source(sources, item["source"], symbol)
        if item["channel"] not in frozen["channels"] or day(item["end"]) > day(ref["published"]):
            raise ValueError("invalid follow-up evidence")
        required_text(item, "finding")
        signals.append(item)
    attributions = observations.get("attributions", [])
    return dict(
        as_of=as_of,
        end_exclusive_as_reviewed=str(expires) if expires else None,
        symbol=symbol,
        event_id=frozen["event_id"],
        input_hash=canonical_observation_hash(observations),
        financials=rows,
        signals=signals,
        sources=sources,
        direct_disclosures=attributions,
        disclosed_exposure_at_freeze=frozen["customs_exposure"],
        **review_attributions(frozen, attributions, sources, rows, effective, expires),
    )


def conditional_value(frozen, scenario):
    """Finite incremental cash flows. Hypothetical customs batches, not an issuer exposure estimate."""
    terms = frozen["terms"]
    if (
        scenario["symbol"] != frozen["symbol"]
        or scenario["event_id"] != frozen["event_id"]
        or terms["instrument"] != "duty"
    ):
        raise ValueError("requires matching issuer and definitive duties; a deposit is not an expense")
    if (
        scenario.get("goods_meet_description") is not True
        or scenario["origin"] != terms["origin"]
        or scenario["code"] not in terms["codes"]
    ):
        raise ValueError("import outside policy scope")
    rate = fraction(scenario["rate"])
    if rate not in {fraction(r) for r in terms["rates"]}:
        raise ValueError("rate not in the published schedule")
    discount = fraction(scenario["discount_rate"])
    tax = fraction(scenario["cash_tax_rate"])
    margin = fraction(scenario["substitute_gross_margin"])
    burden = fraction(scenario["importer_burden"])
    recovery = fraction(scenario["price_recovery"])
    anchor = day(frozen["cutoff"])
    effective = day(frozen["effective"])
    expiry = day(terms["end_exclusive"]) if terms.get("end_exclusive") else None
    prior_date, inventory, ev, result = anchor, Decimal(0), Decimal(0), []
    for period in scenario["periods"]:
        payment = day(period["date"])
        value = number(period["customs_value_cny"])
        sales = number(period["incremental_domestic_sales_cny"])
        if payment <= prior_date or (
            (value or sales) and (payment < effective or expiry and payment >= expiry)
        ):
            raise ValueError("cash flows must be ordered; imports must fall within duty window")
        duty = value * rate
        added_cost = duty * burden
        cogs = (inventory + added_cost) * fraction(period["fraction_sold"])
        closing = inventory + added_cost - cogs
        extra_revenue = sales + cogs * recovery
        delta_cogs = sales * (1 - margin) + cogs
        gross = extra_revenue - delta_cogs
        reinvestment = number(period["other_net_reinvestment_cny"], signed=True)
        ebit = gross - number(period["incremental_opex_cny"])
        fcff = ebit * (1 - tax) - (closing - inventory) - reinvestment
        pv = fcff / (1 + discount) ** (Decimal((payment - anchor).days) / 365)
        ev += pv
        result.append(
            dict(
                date=str(payment),
                duty=duty,
                incremental_revenue=extra_revenue,
                incremental_cost=delta_cogs,
                incremental_gross=gross,
                incremental_ebit=ebit,
                inventory_carry=closing,
                incremental_fcff=fcff,
                pv=pv,
            )
        )
        prior_date, inventory = payment, closing
    if not result or inventory:
        raise ValueError("finite scenario must include inventory liquidation")
    return dict(
        symbol=frozen["symbol"],
        event_id=frozen["event_id"],
        input_hash=canonical_observation_hash(scenario),
        basis="conditional_only",
        anchor=str(anchor),
        periods=result,
        incremental_enterprise_value_cny=ev,
        terminal_value_cny=0,
    )
