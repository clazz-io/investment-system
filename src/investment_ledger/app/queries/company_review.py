"""Read-only company review at Book.at. Saved runs keep their exact dependencies."""

import operator
from datetime import date, timedelta
from decimal import Decimal, localcontext
from itertools import groupby

from ...company_registry import METRIC_DEFINITIONS, check_metric
from ...financial_facts import check_proof, financial_snapshot
from ...research_store import dec
from ...valuation_dependencies import FACTS, required
from ...valuation_records import fcfe, operating_metrics

_OPERATORS = {"lt": operator.lt, "le": operator.le, "gt": operator.gt, "ge": operator.ge}


def _source(book, proof, **detail):
    ref = proof["subject_ref"]
    evidence = book.exact(ref)["data"]
    try:
        check_proof(book, proof)
        available = True
    except ValueError:
        available = False
    return dict(
        ref=ref,
        source=evidence["source"],
        original_locator=evidence["locator"],
        verification=book.decision(ref)[0],
        verification_ref=proof["verification_ref"],
        available=available,
        **detail,
    )


def _fact_source(book, row):
    data = row["data"]
    return _source(
        book,
        data["proof"],
        locator=data["locator"],
        fact_ref=row["ref"],
        fact_verification=row["verification"],
        fact_verification_ref=row["verification_ref"],
    )


def _thesis(book, row):
    data = row["data"]
    return dict(
        ref=row["ref"],
        headline=data["headline"],
        status=data["status"],
        reason=data["reason"],
        drivers=data["drivers"],
        risks=data["risks"],
        review_due=data["review_due"],
        scope=data["scope"],
        horizon_months=data["horizon_months"],
        issues=row["issues"],
        sources=[
            _source(book, proof, stance=s["stance"], hypothesis=s["key"])
            for s, proof in zip(data["sources"], data["proofs"], strict=True)
        ],
    )


def _valuation(row):
    data = row["data"]
    prices = {k: case["fair_price"] for k, case in data["result"].get("cases", {}).items()}
    states = [row["metric_status"][f"cases.{k}.fair_price"] for k in prices]
    # An unrelated PE limitation must not disqualify an otherwise usable range.
    limits = sorted({v for state in states for v in state["limitations"]}) if prices else row["limitations"]
    return dict(
        run_ref=row["ref"],
        level=data["analysis_level"],
        approval=row["review"]["data"]["outcome"],
        currency=data["identity"]["quote_ccy"],
        prices=prices,
        limitations=limits,
        usable=all(s["usable"] for s in states) if states else row["usable"],
        as_of=data["as_of"],
        valuation_at=data["valuation_at"],
        recorded_at=row["recorded_at"],
        selection_reason=(row["assumptions"] or {}).get("selection_reason"),
        invalidation=(row["assumptions"] or {}).get("invalidation"),
    )


def _period(book, cid, period_type, end, rows):
    """Use the same field resolution, proof checks and arithmetic as a valuation."""
    try:
        snap = financial_snapshot(book, cid, end, period_type)
    except ValueError as error:
        if str(error) != "incomparable reporting bases":
            raise
        snap = dict(values={}, basis=None, limitations={"report": "incomparable"})
    basis = snap["basis"]
    currency, start, standard, revision, policy = basis or [None] * 5
    nums = {k: Decimal(v) for k, v in snap["values"].items()}
    cash, margin = operating_metrics(nums)
    free = fcfe(
        nums.get("operating_cash"),
        nums.get("capex"),
        nums.get("debt_cash_proceeds"),
        nums.get("debt_principal_cash_repaid"),
        nums.get("adjustments"),
        policy,
        nums.get("cash_interest_paid"),
    )
    return dict(
        period_type=period_type,
        period_start=start,
        period_end=end,
        currency=currency,
        accounting_standard=standard,
        revision_basis=revision,
        policy=policy,
        metrics=dict(cash_after_capex=cash, gross_margin=margin, fcfe=free),
        snapshot=snap,
        providers=[(r["data"], _fact_source(book, r)) for r in rows],
    )


def _observation(period, h):
    snapshot = period["snapshot"]
    metric = h["metric_id"]
    value = period["metrics"][metric]
    fields = required(metric, snapshot) if snapshot["basis"] else FACTS[metric]
    missing = [k for k in fields if k not in snapshot["values"]]
    limits = {snapshot["limitations"].get(k, "missing") for k in missing}
    if "report" in snapshot["limitations"]:
        limits = {snapshot["limitations"]["report"]}
    sources = []
    for data, source in period["providers"]:
        supplied = set(data["values"])
        if supplied.isdisjoint(fields):
            continue
        rejected = source["fact_verification"] in ("rejected", "revoked")
        if rejected and supplied.isdisjoint(missing):
            continue
        sources.append(source)
        if rejected:
            limits.add(source["fact_verification"])
        elif not source["available"]:
            limits.add("evidence_unavailable")
        elif data["scope"] != h["scope"] or data.get("metric_version") != METRIC_DEFINITIONS["version"]:
            limits.add("incomparable")
    if h.get("currency") and period["currency"] and period["currency"] != h["currency"]:
        limits.add("currency_mismatch")
    if value is None and not limits:
        if metric == "gross_margin" and snapshot["values"].get("revenue") == "0":
            limits.add("zero_revenue")
        elif metric == "fcfe" and period["policy"] not in ("operating", "financing"):
            limits.add("interest_policy")
        else:
            limits.add("missing")
    if limits:
        value = None
    comparison = None
    if value is not None and "expected_low" in h:
        low, high = Decimal(h["expected_low"]), Decimal(h["expected_high"])
        comparison = "below" if value < low else "above" if value > high else "within"
    return dict(
        range_position=comparison,
        period_start=period["period_start"],
        period_end=period["period_end"],
        currency=period["currency"],
        accounting_standard=period["accounting_standard"],
        revision_basis=period["revision_basis"],
        policy=period["policy"],
        sources=sources,
        missing=missing,
        limitations=sorted(limits),
        value=dec(value) if value is not None else None,
        hit=_OPERATORS[h["operator"]](value, Decimal(h["threshold"])) if value is not None else None,
    )


def _streak(observations):
    """Only count uninterrupted comparable years ending in the latest disclosed period."""
    count = 0
    previous = None
    for obs in observations:
        if obs["hit"] is None:
            return count or None, "unknown"
        if previous:
            if date.fromisoformat(obs["period_end"]) + timedelta(days=1) != date.fromisoformat(
                previous["period_start"]
            ):
                return count, "period_gap"
            if any(
                obs[k] != previous[k]
                for k in ("currency", "accounting_standard", "revision_basis", "policy")
            ):
                return count, "incomparable"
        if not obs["hit"]:
            return count, "not_hit"
        previous = obs
        count += 1
    return count or None, "history_end"


def _track(book, row, h, annual):
    data = row["data"]
    ref = data.get("metric_definition_ref")
    result = dict(
        thesis_ref=row["ref"],
        headline=data["headline"],
        current=row["is_current"],
        review_due=data["review_due"],
        formed_at=data["formed_at"],
        hypothesis=h,
        metric_definition_ref=ref,
        streak=None,
        stop_reason=None,
        observations=[],
        limitations=[],
    )
    if not h.get("metric_id"):
        return dict(result, limitations=["qualitative"])
    if not ref or book.exact(ref)["data"] != METRIC_DEFINITIONS:
        return dict(result, limitations=["definition_unavailable"])
    try:
        check_metric(h, METRIC_DEFINITIONS["definitions"], data["scope"])
    except ValueError:
        return dict(result, limitations=["incomparable"])
    if not annual:
        return dict(result, limitations=["no_annual_facts"])
    observations = [_observation(p, h) for p in reversed(annual)]
    streak, reason = _streak(observations)
    return dict(result, observations=observations, streak=streak, stop_reason=reason)


def _version(row, fields, reason, sources):
    ref = row["ref"]
    return dict(
        key=f"{ref['object_id']}-{ref['version']}",
        ref=ref,
        recorded_at=row["recorded_at"],
        fields=fields,
        reason=reason,
        sources=sources,
    )


def _thesis_version(book, row, feedback):
    d = row["data"]
    fields = {
        k: d[k] for k in ("headline", "status", "drivers", "risks", "scope", "horizon_months", "review_due")
    }
    for h in d["hypotheses"]:
        fields[h["key"] + " · 原预期"] = h["claim"]
        fields[h["key"] + " · 证伪条件"] = h["falsifier"]
        if h.get("metric_id"):
            fields[h["key"] + " · 阈值"] = {
                k: h.get(k)
                for k in (
                    "metric_id",
                    "operator",
                    "threshold",
                    "threshold_unit",
                    "currency",
                    "confirmation_count",
                    "review_cadence",
                    "expected_low",
                    "expected_high",
                )
            }
    notes = [f["data"]["note"] for f in feedback if f["data"].get("result_thesis_ref") == row["ref"]]
    return _version(row, fields, " · ".join([d["reason"], *notes]), _thesis(book, row)["sources"])


def _report_version(p):
    fields = {
        k: p[k] for k in ("period_start", "currency", "accounting_standard", "revision_basis", "policy")
    }
    fields.update(p["snapshot"]["values"])
    if p["period_type"] == "annual":
        fields.update({k: dec(v) if v is not None else None for k, v in p["metrics"].items()})
    return dict(
        key=p["period_end"],
        period_end=p["period_end"],
        fields=fields,
        reason=" · ".join(d["reason"] for d, _ in p["providers"] if isinstance(d.get("reason"), str)),
        limitations=p["snapshot"]["limitations"],
        sources=[s for _, s in p["providers"]],
    )


def _fact_version(book, row):
    d = row["data"]
    fields = {k: d[k] for k in ("currency", "accounting_standard", "revision_basis", "policy", "locator")}
    fields.update(d["values"], verification=row["verification"])
    return _version(row, fields, d.get("reason"), [_fact_source(book, row)])


def _run_version(book, row):
    d = row["data"]
    financial = book.exact(d["snapshots"]["financial"])["data"]
    quotes = book.exact(d["snapshots"]["market"])["data"]["quotes"]
    fields = dict(
        period_end=financial["period_end"],
        period_type=financial["period_type"],
        currency=financial["currency"],
        quote_ccy=d["identity"]["quote_ccy"],
        verification=row["review"]["data"]["outcome"],
        valuation_at=d["valuation_at"],
        as_of=d["as_of"],
        **d["result"]["metrics"],
    )
    sources = [
        _source(
            book,
            i["evidence"],
            fact_ref=i["fact_ref"],
            locator=book.exact(i["fact_ref"])["data"]["locator"],
        )
        for i in financial["inputs"]
        if i["status"] == "verified"
    ]
    for sid, quote in quotes.items():
        q = quote["quote"]
        if sid == d["security_id"]:
            fields.update(price=q["price"], fx=quote["fx"])
        sources.append(_source(book, q["proof"], locator=q["price_locator"]))
    notes = [row["review"]["data"]["note"]]
    if a := row["assumptions"]:
        primary = book.exact(d["primary_thesis_ref"])
        fields["primary"] = dict(ref=primary["ref"], headline=primary["data"]["headline"])
        fields["bridge_net"] = d["result"]["bridge_net"]
        fields.update({k: a[k] for k in ("selection_reason", "operating_drivers", "risk", "invalidation")})
        notes.extend([a["historical_difference"], a["rationale"]])
        for case, inputs in a["cases"].items():
            fields[f"cases.{case}.fair_price"] = d["result"]["cases"][case]["fair_price"]
            fields[f"cases.{case}.FCFF"] = " / ".join(inputs["fcff"])
            fields[f"cases.{case}.WACC"] = inputs["wacc"]
            fields[f"cases.{case}.g"] = inputs["g"]
            fields[f"cases.{case}.依据"] = inputs["rationale"]
    return dict(
        _version(row, fields, " · ".join(notes), sources),
        historical=d["historical"],
        valuation_at=d["valuation_at"],
        limitations=row["limitations"],
    )


def _group(kind, key, title, versions):
    eligible = [v for v in versions if not v.get("historical")]
    return dict(
        kind=kind,
        key=key,
        title=title,
        versions=versions,
        left=eligible[-2]["key"] if len(eligible) >= 2 else None,
        right=eligible[-1]["key"] if eligible else None,
    )


def _series(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["ref"]["object_id"], []).append(row)
    return groups


def _period_key(row):
    return row["data"]["period_type"], row["data"]["period_end"]


def company_review(book, profile):
    """Project only the selected listing's runs and the issuer's as-of history."""
    if profile["as_of"] != book.at:
        raise ValueError("company review cutoff mismatch")
    sid = profile["security"]["security_id"]
    runs = [r for r in profile["valuations"] if r["data"]["security_id"] == sid]
    latest = {r["data"]["analysis_level"]: r for r in runs if not r["data"]["historical"]}
    current = latest.get("L2") or latest.get("L1")
    valuation = _valuation(current) if current else None
    histories = _series(profile["thesis_history"])
    pinned = head = None
    if valuation and valuation["level"] == "L2" and valuation["approval"] == "reviewed":
        ref = current["data"]["primary_thesis_ref"]
        chain = histories[ref["object_id"]]
        pinned = next(r for r in chain if r["ref"] == ref)
        head = chain[-1]
    active = [r for r in profile["theses"] if not r["excluded"] and r["data"]["status"] != "draft"]
    counterexamples = [
        _thesis(book, r)
        for r in active
        if "material_counterexample" in r["issues"]
        or any(s["stance"] == "challenge" for s in r["data"]["sources"])
        or any(issue["reason"] == "conflict" for issue in r["evidence_issues"])
    ]
    groups = [
        _group(
            "thesis",
            "thesis-" + key,
            rows[-1]["data"]["headline"],
            [_thesis_version(book, r, profile["feedback"]) for r in rows],
        )
        for key, rows in histories.items()
        if len(rows) > 1
    ]
    series = _series(profile["facts"])
    periods = {}
    with localcontext() as ctx:
        ctx.prec = 64
        heads = sorted((rows[-1] for rows in series.values()), key=_period_key)
        for (kind, end), rows in groupby(heads, key=_period_key):
            period = _period(book, profile["company_id"], kind, end, rows)
            periods.setdefault(kind, []).append(period)
        tracked = ([pinned] if pinned else []) + [r for r in active if r != pinned]
        tracking = [
            _track(book, r, h, periods.get("annual", [])) for r in tracked for h in r["data"]["hypotheses"]
        ]
    for kind, reports in periods.items():
        if len(reports) > 1:
            groups.append(
                _group("financial", "reports-" + kind, kind, [_report_version(p) for p in reports])
            )
    for key, rows in series.items():
        if len(rows) > 1:
            groups.append(
                _group(
                    "revision",
                    "facts-" + key,
                    rows[-1]["data"]["period_end"],
                    [_fact_version(book, r) for r in rows],
                )
            )
    for level in ("L2", "L1"):
        saved = [r for r in runs if r["data"]["analysis_level"] == level]
        if len(saved) > 1:
            groups.append(
                _group("valuation", "runs-" + level, level, [_run_version(book, r) for r in saved])
            )
    return dict(
        primary=_thesis(book, pinned) if pinned else None,
        latest_primary=_thesis(book, head) if head else None,
        counterexamples=counterexamples,
        tracking=tracking,
        valuation=valuation,
        comparisons=groups,
    )
