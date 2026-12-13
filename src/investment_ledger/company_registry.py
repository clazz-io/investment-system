"""Issuer and listing mapping projections. Economic intervals are half open."""

from .research_store import stamp
from .listing_identity import AMERICA, class_and_currency

MODEL = dict(
    model="fcff-rolling",
    version=1,
    price_basis="nominal",
    cashflow_type="FCFF",
    tax_basis="after_operating_tax",
    forecast_basis="rolling_12_months_from_valuation_at",
    industries=["ordinary_nonfinancial"],
    currencies=["CNY", "HKD"],
    rule="close-verified-v1",
    formula="three annual flows + Y3*(1+g)/(WACC-g); WACC>g, WACC>0; equity / shares",
    required=["annual or verified TTM facts", "approved class rights", "close", "FX when needed"],
    metrics=dict(
        security_pe_basic="price / ordinary EPS",
        issuer_blended_pe="sum(class_price * class_shares / fx) / ordinary profit",
        gross_margin="1-cost/revenue",
        cash_after_capex="CFO-capex (proxy)",
        fcfe="CFO after cash interest - capex + cash borrowing - principal paid + explicit adjustments",
    ),
    max_age_days=7,
    market_policy="verified close through valuation; FX quote per base; class shares at measurement; no execution",
    result="PE annual or TTM, margin, upside, TV share, WACC +/-100bp, g +/-50bp",
)


# These definitions describe observations for a human reviewer. They do not
# authorize automatic thesis changes or a historical threshold backtest.
METRIC_DEFINITIONS = dict(
    version=1,
    definitions={
        key: dict(
            formula=MODEL["metrics"][key],
            unit=unit,
            scope="consolidated",
            period_type="annual",
            comparison_basis="reported_level",
            limitation=limit,
            source="verified consolidated annual facts",
        )
        for key, unit, limit in [
            ("gross_margin", "ratio", "requires positive revenue and reported cost"),
            ("cash_after_capex", "amount", "cash proxy, not FCFF"),
            ("fcfe", "amount", "cash borrowing and principal, interest policy required"),
        ]
    },
)


def check_metric(h, contract, scope):
    from .research_store import amount

    definition = contract.get(h.get("metric_id"))
    if not definition:
        raise ValueError("unknown hypothesis metric")
    if (
        any(h.get(k) != definition[k] for k in ("scope", "period_type", "comparison_basis"))
        or scope != definition["scope"]
        or h.get("threshold_unit") != definition["unit"]
        or h.get("operator") not in ("lt", "le", "gt", "ge")
        or type(h.get("confirmation_count")) is not int
        or not 1 <= h["confirmation_count"] <= 100
        or h.get("review_cadence") not in ("quarterly", "semiannual", "annual")
        or (definition["unit"] == "amount" and h.get("currency") not in MODEL["currencies"])
        or (definition["unit"] == "ratio" and h.get("currency") is not None)
    ):
        raise ValueError("incomparable hypothesis metric")
    amount(h["threshold"])
    if "expected_low" in h or "expected_high" in h:
        if amount(h.get("expected_low")) > amount(h.get("expected_high")):
            raise ValueError("invalid expected range")


def mappings(book, at, provisional=False):
    at = stamp(at)
    for row in book.rows("security_mapping"):
        d = row["data"]
        if d["status"] not in (("verified", "unverified") if provisional else ("verified",)):
            continue
        if d["valid_from"] <= at and (not d["valid_to"] or at < d["valid_to"]):
            yield dict(d, mapping_ref=row["ref"])


def validate_intervals(rows):
    groups = {}
    for r in rows:
        if r["status"] not in ("verified", "unverified"):
            continue
        for key in (r["security_id"], (r["exchange"], r["code"])):
            groups.setdefault(key, []).append(r)
    for group in groups.values():
        group.sort(key=lambda d: d["valid_from"])
        for a, b in zip(group, group[1:], strict=False):
            if not a["valid_to"] or a["valid_to"] > b["valid_from"]:
                raise ValueError("overlapping security intervals")


def identity(book, p):
    from .financial_facts import evidence
    from .opportunities import security
    from .research_store import digest, text

    base = book.get("company", text(p, "company_id"))
    changes = p["mappings"]
    if not isinstance(changes, list) or not 1 <= len(changes) <= 32:
        raise ValueError("expected mapping revisions")
    proof = evidence(book, text(p, "evidence_id"))
    cid = p["company_id"]
    profile = dict(
        name=text(p, "name"),
        business=text(p, "business"),
        industry=text(p, "industry"),
        status="verified",
        previous_hash=base["ref"]["content_hash"],
        proof=proof,
        reason=text(p, "reason"),
    )
    plan = (
        [("company", cid, profile)]
        if any(base["data"].get(k) != v for k, v in profile.items() if k not in ("previous_hash", "reason"))
        else []
    )
    rows = {m["ref"]["object_id"]: m["data"] for m in book.rows("security_mapping")}
    changed = set()
    for change in changes:
        mid = change.get("mapping_id")
        old = rows.get(mid)
        if mid is not None and (not old or mid in changed):
            raise ValueError("unknown or repeated mapping")
        ex, code = security(change)
        sid = change.get("security_id")
        if old and (sid, ex, code) != (old["security_id"], old["exchange"], old["code"]):
            raise ValueError("use a new mapping segment")
        if not old and sid and not any(d["security_id"] == sid for d in rows.values()):
            raise ValueError("unknown security")
        start = stamp(change["valid_from"])
        end = stamp(change["valid_to"]) if change.get("valid_to") else None
        if end and end <= start:
            raise ValueError("invalid interval")
        status = change["status"]
        if status not in ("verified", "revoked", "rejected"):
            raise ValueError("invalid identity status")
        if (
            old
            and old["company_id"] != cid
            and old["status"] == "verified"
            and not p.get("reassignment_reason")
        ):
            raise ValueError("explicit identity reassignment required")
        d = dict(
            company_id=cid,
            security_id=sid or digest([book.store, "listing", ex, code, start])[:32],
            exchange=ex,
            code=code,
            valid_from=start,
            valid_to=end,
            quote_ccy=change.get("quote_ccy", "USD" if ex in AMERICA else "HKD" if ex == "HKEX" else "CNY"),
            share_class=text(change, "share_class"),
            economic_rights=text(change, "economic_rights"),
            proof=proof,
            status=status,
            reason=text(p, "reason"),
            reassignment_reason=p.get("reassignment_reason"),
        )
        class_and_currency(ex, d["share_class"], d["quote_ccy"])
        rows[mid or len(rows)] = d
        changed.add(mid)
        plan.append(("security_mapping", mid, d))
    validate_intervals(rows.values())
    return plan


def listing(book, sid, at):
    from .financial_facts import check_proof

    found = [m for m in mappings(book, at) if m["security_id"] == sid]
    if len(found) != 1:
        raise ValueError("unverified or ambiguous security")
    m = found[0]
    company = book.get("company", m["company_id"])
    for obj in (company["data"], m):
        check_proof(book, obj["proof"])
    return dict(m, company_ref=company["ref"], company=company["data"])


def _evidence_issue(book, proof, error):
    """Explain a failed check without substituting a new proof or exposing raw errors."""
    ref = proof["subject_ref"]
    issue = dict(evidence_id=ref["object_id"], version=ref["version"])
    code = str(error)
    if code != "evidence_unverified":
        reason = {
            "missing_or_corrupt_original": "original_unavailable",
            "filing superseded": "filing_superseded",
            "missing or damaged filing": "filing_unavailable",
            "document changed": "filing_changed",
        }.get(code, "evidence_unavailable")
        return dict(issue, reason=reason)

    outcome, decision = book.decision(ref)
    latest = book.get("evidence", ref["object_id"], False)
    if latest and latest["ref"] != ref:
        return dict(
            issue,
            reason="revised",
            cited_verification=outcome,
            latest_version=latest["ref"]["version"],
            latest_verification=book.decision(latest["ref"])[0],
        )
    if outcome != "verified":
        return dict(issue, reason=outcome)
    if decision != proof["verification_ref"]:
        return dict(issue, reason="verification_changed")
    return dict(issue, reason="evidence_unavailable")


def viewpoints(book, cid, *, history=False):
    """Only company history needs display details. Keep frozen portfolio inputs unchanged."""
    from .financial_facts import check_proof

    rows = book.rows("thesis", cid, history=history)
    # Book orders visible revisions by recording time and append sequence, including ties.
    latest = {r["ref"]["object_id"]: r["ref"] for r in rows} if history else {}
    items = []
    for row in rows:
        d = row["data"]
        issues = []
        if d["status"] in ("falsified", "challenged"):
            issues.append("material_counterexample")
        if d.get("review_due") and d["review_due"] < book.at[:10]:
            issues.append("overdue")
        proofs = d.get("proofs", [])
        evidence_issues = []
        for proof in proofs:
            try:
                check_proof(book, proof)
            except ValueError as error:
                issues.append("evidence_unverified")
                if history:
                    evidence_issues.append(_evidence_issue(book, proof, error))
        view = dict(row, issues=issues, excluded="closed" if d["status"] == "closed" else None)
        if history:
            current = latest[row["ref"]["object_id"]] == row["ref"]
            status = "available" if proofs else "missing"
            view.update(
                is_current=current,
                evidence_status="unavailable" if evidence_issues else status,
                evidence_issues=evidence_issues,
                needs_review=current and not view["excluded"] and bool(issues),
            )
        items.append(view)
    return items


def thesis_plan(book, p):
    from datetime import date

    from .financial_facts import evidence
    from .research_store import text

    cid = text(p, "company_id")
    company = book.get("company", cid)
    key = p.get("thesis_id")
    old = book.get("thesis", key) if key else None
    if old and (old["data"]["company_id"] != cid or p.get("base_version") != old["ref"]["version"]):
        raise ValueError("version_conflict")
    status = p["status"]
    if status not in ("draft", "active_unverified", "supported", "challenged", "falsified", "closed"):
        raise ValueError("invalid thesis status")
    if old and old["data"]["status"] in ("closed", "falsified") and not p.get("reopen_reason"):
        raise ValueError("reopen_reason required")
    keys = set()
    definition = None
    for h in p["hypotheses"]:
        if {"metric_id", "threshold", "operator", "threshold_unit", "confirmation_count",
            "expected_low", "expected_high"} & h.keys():
            definition = book.get("metric_definition", "annual")
            if (
                definition["data"] != METRIC_DEFINITIONS
                or stamp(p["formed_at"]) < definition["recorded_at"]
            ):
                raise ValueError("metric_definition_unavailable")
            check_metric(h, definition["data"]["definitions"], p["scope"])
        k = text(h, "key")
        if k in keys:
            raise ValueError("duplicate hypothesis")
        keys.add(k)
        for field in ("claim", "falsifier", "materiality"):
            text(h, field)
    if not keys or type(p["horizon_months"]) is not int or not 1 <= p["horizon_months"] <= 600:
        raise ValueError("invalid hypotheses or horizon")
    formed = stamp(p["formed_at"])
    due = date.fromisoformat(text(p, "review_due"))
    if formed > book.at or due.isoformat() <= formed[:10]:
        raise ValueError("cutoff_violation")
    proofs = []
    for source in p["sources"]:
        if source["stance"] not in ("support", "challenge", "uncertain") or source["key"] not in keys:
            raise ValueError("invalid evidence stance or hypothesis")
        proof = evidence(book, source["id"])
        if any(book.exact(r)["recorded_at"] > formed for r in proof.values()):
            raise ValueError("cutoff_violation")
        proofs.append(proof)
    if old and book.exact(old["ref"])["recorded_at"] > formed:
        raise ValueError("cutoff_violation")
    if status != "draft" and (not proofs or company["data"]["status"] != "verified"):
        raise ValueError("missing approved proof or identity")
    for k in ("reason", "headline", "scope", "risks", "drivers"):
        text(p, k)
    if status == "supported" and not any(s["stance"] == "support" for s in p["sources"]):
        raise ValueError("supporting evidence required")
    if status in ("challenged", "falsified") and not any(s["stance"] == "challenge" for s in p["sources"]):
        raise ValueError("counterevidence required")
    return (
        "thesis",
        key,
        dict(
            p,
            formed_at=formed,
            proofs=proofs,
            metric_definition_ref=definition and definition["ref"],
            company_ref=company["ref"],
            supersedes=old and old["ref"],
        ),
    )


def feedback(book, p):
    from .financial_facts import evidence
    from .research_store import text

    item = book.get("item", text(p, "item_id"))
    d = item["data"]
    base = d["base"]
    if p.get("rebase_ref") is not None:
        updated = p["rebase_ref"]
        if (
            updated["object_type"] != "thesis"
            or updated["object_id"] != base["object_id"]
            or not book.current(updated)
            or not text(p, "rebase_reason")
        ):
            raise ValueError("invalid explicit rebase")
        base = updated
    if p["item_version"] != item["ref"]["version"] or not book.current(base):
        raise ValueError("version_conflict: rebase explicitly")
    proof = evidence(book, d["proof"]["subject_ref"]["object_id"])
    if proof != d["proof"]:
        raise ValueError("review evidence changed")
    outcome = p["outcome"]
    previous = book.get("feedback", p["item_id"], False)
    if outcome not in (
        "confirmed_support",
        "confirmed_challenge",
        "irrelevant",
        "insufficient_evidence",
        "needs_followup",
        "correction",
    ):
        raise ValueError("invalid outcome")
    if outcome == "correction" and not previous:
        raise ValueError("missing previous decision")
    if previous and p.get("previous_decision") != previous["ref"]:
        raise ValueError("explicit previous_decision required")
    decision = dict(
        item=item["ref"],
        base=base,
        rebase_reason=p.get("rebase_reason"),
        proof=proof,
        outcome=outcome,
        company_id=d["company_id"],
        note=text(p, "note"),
        supersedes=previous and previous["ref"],
    )
    plan = []
    if outcome in ("confirmed_support", "confirmed_challenge", "correction"):
        new = thesis_plan(book, p["revision"])
        if new[1] != base["object_id"] or proof not in new[2]["proofs"]:
            raise ValueError("wrong thesis or missing feedback evidence")
        if (
            outcome == "confirmed_support"
            and new[2]["status"] != "supported"
            or outcome == "confirmed_challenge"
            and new[2]["status"] not in ("challenged", "falsified")
        ):
            raise ValueError("judgment conflicts with feedback")
        plan.append(new)
        decision["result_version"] = base["version"] + 1
    return plan + [("feedback", p["item_id"], decision)]
