"""Explicit, local-only, single-account snapshot for the offline reader.

Build from a field allowlist. Never serialize the source ledger, raw evidence, credentials,
unrelated accounts, input manifests, or execution permissions.
"""

import re

from ...company_registry import listing, viewpoints
from ...research_store import digest
from ...db import account_reference
from .cockpit import _current_runs, company, portfolio
from .company_review import _thesis as thesis_review
from .holding_health import _levels, holding_health
from .research_view import portfolio_history, read_view


def _number(value):
    return None if value is None else str(value)


def _figure(run, key):
    status = run["metric_status"][key]
    return dict(
        key=key, value=_number(status["value"]), usable=status["usable"], reasons=status["limitations"]
    )


def _key(book, kind, oid):
    return digest([book.store, kind, oid])[:32] if oid else None


def _ref(ref):
    if not ref:
        return None
    return dict(
        id=digest([ref["store_id"], ref["object_type"], ref["object_id"]])[:32], version=ref["version"]
    )


def _source(book, row, clean):
    evidence = book.exact(row["ref"])["data"]

    return dict(
        ref=_ref(row["ref"]),
        source=clean(row["source"]),
        availableFrom=evidence["available_from"],
        knownAt=evidence["known_at"],
        locator=clean(row.get("locator") or row["original_locator"]),
        verification=row["verification"],
        available=row["available"],
        stance=row.get("stance"),
        hypothesis=row.get("hypothesis"),
    )


def _observations(book, profile, ref, clean):
    for track in profile["review"]["tracking"]:
        if track["thesis_ref"] != ref or not track["hypothesis"].get("metric_id"):
            continue
        h = track["hypothesis"]
        latest = next(iter(track["observations"]), {})
        yield dict(
            claim=h["claim"],
            metric=h["metric_id"],
            expectedLow=h.get("expected_low"),
            expectedHigh=h.get("expected_high"),
            period=latest.get("period_end"),
            value=latest.get("value"),
            currency=latest.get("currency"),
            comparison=latest.get("range_position"),
            limitations=track["limitations"] + latest.get("limitations", []),
            sources=[_source(book, s, clean) for s in latest.get("sources", [])],
        )


def _thesis(book, profile, row, primary, clean):
    ref, d = row["ref"], row["data"]
    matched = primary and ref["object_id"] == primary["object_id"]
    pinned = book.exact(primary)["data"] if matched else None
    feedback = next(
        (
            r["data"]["note"]
            for r in reversed(profile["feedback"])
            if r["data"].get("result_thesis_ref") == ref
        ),
        None,
    )
    return dict(
        ref=_ref(ref),
        title=d["headline"],
        status=d["status"],
        version=ref["version"],
        issues=row["issues"],
        boundVersion=primary["version"] if matched else None,
        original=dict(
            title=pinned["headline"],
            reason=clean(pinned["reason"]),
            claims=[h["claim"] for h in pinned["hypotheses"]],
        )
        if pinned
        else None,
        reason=clean(d["reason"]),
        feedback=clean(feedback) if feedback else None,
        sources=[_source(book, s, clean) for s in thesis_review(book, row)["sources"]],
        observations=list(_observations(book, profile, ref, clean)),
        drivers=d["drivers"],
        risks=d["risks"],
        due=d.get("review_due"),
        conditions=[dict(claim=h["claim"], falsifier=h["falsifier"]) for h in d["hypotheses"]],
    )


def _quote(book, run):
    if not run or not run["data"]["snapshots"].get("market"):
        return None
    data = run["data"]
    market = book.exact(data["snapshots"]["market"])["data"]
    q = market["quotes"].get(data["security_id"], {}).get("quote")
    if q and q["currency"] == data["identity"]["quote_ccy"]:
        return dict(price=_number(q["price"]), at=q["quote_at"])
    return None


def _context(book, run):
    if not run:
        return None
    d = run["data"]
    facts = book.exact(d["snapshots"]["financial"])["data"]
    basis = facts.get("basis")
    return dict(
        run=_ref(run["ref"]),
        primary=_ref(d.get("primary_thesis_ref")),
        related=[_ref(r) for r in d.get("related_thesis_refs", [])],
        periodType=facts["period_type"],
        periodEnd=facts["period_end"],
        currency=facts.get("currency"),
        standard=basis[2] if basis else None,
        quote=_quote(book, run),
        limitations=run["limitations"],
        reason=(run.get("assumptions") or {}).get("selection_reason"),
    )


def _watch(book, sid):
    """Only explicitly selected listings, checked at the research cutoff."""
    m = listing(book, sid, book.at)
    cid = m["company_id"]
    runs = _current_runs(book, cid, sid)
    row = dict(
        identity=m,
        security_id=sid,
        company_id=cid,
        symbol=m["code"] + "." + {"SSE": "SH", "SZSE": "SZ", "HKEX": "HK", "BSE": "BJ"}.get(m["exchange"], m["exchange"]),
        applicable_theses=viewpoints(book, cid),
        valuations=list(runs.values()),
        primary_thesis_ref=runs.get("L2", {}).get("data", {}).get("primary_thesis_ref"),
        limitations=[],
        quantity=None,
    )
    if any(v["issues"] for v in row["applicable_theses"] if not v["excluded"]):
        row["limitations"].append("material_counterexample_or_review")
    return row


def _position(book, row, level, balances, profile, clean):
    identity = row.get("identity") or {}
    company = identity.get("company", {})
    runs = {r["data"]["analysis_level"]: r for r in row.get("valuations", [])}
    l1, l2 = runs.get("L1"), runs.get("L2")
    financial = l1 or l2
    return dict(
        symbol=row["symbol"],
        name=company.get("name"),
        companyId=_key(book, "company", row.get("company_id")),
        securityId=_key(book, "security", row.get("security_id")),
        metricsContext=_context(book, l1),
        scenarioContext=_context(book, l2),
        shareClass=identity.get("share_class"),
        market=identity.get("exchange") or row.get("exchange"),
        currency=identity.get("quote_ccy"),
        quantity=_number(row["quantity"]) if balances else None,
        weight=_number(row.get("weight")) if balances else None,
        limitations=row["limitations"],
        financial=level.get("financial_verified"),
        l1=level.get("l1", "unknown"),
        l2=level.get("l2", "unknown"),
        l1At=l1["data"]["valuation_at"] if l1 else None,
        l2At=l2["data"]["valuation_at"] if l2 else None,
        financialCurrency=financial["data"]["result"]["financial_currency"] if financial else None,
        figures=[
            _figure(l1, k)
            for k in ("security_pe_basic", "issuer_blended_pe", "gross_margin", "cash_after_capex", "fcfe")
        ]
        if l1
        else [],
        scenarios=[
            dict(
                key=case,
                rationale=((l2.get("assumptions") or {}).get("cases") or {}).get(case, {}).get("rationale"),
                price=_figure(l2, f"cases.{case}.fair_price"),
                margin=_figure(l2, f"cases.{case}.margin"),
            )
            for case in ("bear", "base", "bull")
        ]
        if l2
        else [],
        theses=[
            _thesis(book, profile, v, row.get("primary_thesis_ref"), clean)
            for v in row["applicable_theses"]
            if not v["excluded"]
        ],
    )


def _freeze(row, clean):
    d = row["data"]
    positions = []
    for p in d["positions"]:
        ref = p.get("primary_thesis_ref")
        bound = next((t["data"] for t in p.get("applicable_theses", []) if t["ref"] == ref), None)
        positions.append(
            dict(
                symbol=p["symbol"],
                thesisStatus=bound["status"] if bound else None,
                thesisTitle=bound["headline"] if bound else None,
                thesisReason=clean(bound["reason"]) if bound and bound.get("reason") else None,
                primary=_ref(ref),
                boundVersion=ref["version"] if ref else None,
                limitations=p["limitations"],
            )
        )
    return dict(
        recordedAt=row["recorded_at"],
        cutoff=d["research_cutoff"],
        snapshotDate=d["snapshot_date"],
        limitations=d["limitations"],
        positions=positions,
    )


def _legacy(data):
    """Allow existing phones to request the original, smaller projection."""
    for k in ("accountScope", "generatedAt", "watchlist", "researchAsOf", "holdingsAsOf"):
        data.pop(k)
    for p in data["priorities"]:
        for k in ("companyId", "issueId", "securityIds"):
            p.pop(k)
    for p in data["positions"]:
        for k in ("companyId", "securityId", "shareClass", "metricsContext", "scenarioContext"):
            p.pop(k)
        for t in p["theses"]:
            for k in ("ref", "original", "reason", "feedback", "sources", "observations"):
                t.pop(k)
        for case in p["scenarios"]:
            case.pop("rationale")
    for f in data["history"]:
        for p in f["positions"]:
            for k in ("thesisTitle", "thesisReason", "primary"):
                p.pop(k)
    return data


def mobile_snapshot(book, ledger, account, balances=False, tracked=(), *, version=2, generated_at):
    """No new calculations. Preserve R1.1's state at the explicit research cutoff."""
    if version not in (1, 2) or (tracked and version == 1):
        raise ValueError("tracking listings requires mobile snapshot v2")
    book = read_view(book)
    selected = portfolio(book, ledger, account, {})
    history, total, baseline = portfolio_history(book, selected, 1)
    health = holding_health(book, selected, baseline)
    coverage = health["coverage"]
    held = {r["security_id"] for r in selected["positions"]}
    watch = [_watch(book, sid) for sid in dict.fromkeys(tracked) if sid not in held]
    profiles = {}
    account_token = re.compile(r"(?<!\w)" + re.escape(account) + r"(?!\w)")

    def clean(text):
        # Research text remains private. Omit local paths and credentials in source metadata.
        if re.search(r"(?i)(?:file:|(?:^|\s)(?:/|~/|[a-z]:[\\/])|https?://\S*[@?#])", text):
            return "含私有定位，请回桌面查看"
        return account_token.sub("[账户]", text)

    def project(row, holding):
        cid = row.get("company_id")
        if cid and cid not in profiles:
            profiles[cid] = company(book, row["security_id"])
            if profiles[cid]["company_id"] != cid:
                raise ValueError("security issuer changed since ledger cutoff")
        level = health["levels"].get(row["symbol"], {}) if holding else _levels(row)
        return _position(book, row, level, holding and balances, profiles.get(cid), clean)

    scope = digest([selected["ledger_store"], book.store, account])
    result = dict(
        schemaVersion=version,
        accountScope=scope,
        generatedAt=generated_at,
        researchAsOf=book.at,
        holdingsAsOf=selected["snapshot_date"],
        accountRef=account_reference(account),
        asOf=book.at,
        snapshotDate=selected["snapshot_date"],
        state=health["state"],
        ledgerCutoff=selected["ledger_cutoff"],
        limitations=selected["limitations"],
        includesBalances=balances,
        nav=_number(selected["nav"]) if balances else None,
        coverage=dict(
            known=coverage["known_positions"],
            identity=coverage["identity_verified"],
            financial=coverage["financial_verified"],
            l1=coverage["l1_usable"],
            l2=coverage["l2_usable"],
            revalue=coverage["revaluation_required"],
            margin=coverage["margin_refresh"],
        ),
        priorities=[
            dict(
                name=p["name"],
                companyId=_key(book, "company", p["company_id"]),
                securityIds=[_key(book, "security", s["security_id"]) for s in p["securities"]],
                issueId=digest(
                    [
                        scope,
                        p["company_id"],
                        sorted(p["actions"]),
                        p["issues"],
                        p["manual_reasons"],
                        sorted(s["security_id"] for s in p["securities"]),
                    ]
                )[:32],
                symbols=[s["symbol"] for s in p["securities"]],
                actions=p["actions"],
                changes=[
                    dict(
                        kind=c["kind"],
                        before=None if c["before"] is None else str(c["before"]),
                        after=None if c["after"] is None else str(c["after"]),
                        symbols=c.get("symbols", []),
                        title=c.get("headline"),
                    )
                    for c in p["changes"]
                ],
                notes=list(
                    dict.fromkeys(
                        [*p["manual_reasons"], *(i.get("note") or i["reason"] for i in p["issues"])]
                    )
                ),
            )
            for p in health["priorities"]
        ],
        positions=[project(p, True) for p in selected["positions"]],
        watchlist=[project(p, False) for p in watch] if tracked else None,
        historyTotal=total,
        history=[_freeze(r, clean) for r in reversed(history)],
    )

    if version == 1:
        return _legacy(result)
    result["snapshotId"] = digest(result)
    return result
