"""Explicit, local-only, single-account snapshot for the offline reader.

Build from a field allowlist. Never serialize the source ledger, raw evidence, credentials,
unrelated accounts, input manifests, or execution permissions.
"""

from ...db import account_reference
from .cockpit import portfolio
from .holding_health import holding_health
from .research_view import portfolio_history, read_view


def _number(value):
    return None if value is None else str(value)


def _figure(run, key):
    status = run["metric_status"][key]
    return dict(
        key=key, value=_number(status["value"]), usable=status["usable"], reasons=status["limitations"]
    )


def _thesis(row, primary):
    d = row["data"]
    return dict(
        title=d["headline"],
        status=d["status"],
        version=row["ref"]["version"],
        issues=row["issues"],
        boundVersion=primary["version"]
        if primary and row["ref"]["object_id"] == primary["object_id"]
        else None,
        drivers=d["drivers"],
        risks=d["risks"],
        due=d.get("review_due"),
        conditions=[dict(claim=h["claim"], falsifier=h["falsifier"]) for h in d["hypotheses"]],
    )


def _position(row, levels, balances):
    identity = row.get("identity") or {}
    company = identity.get("company", {})
    level = levels.get(row["symbol"], {})
    runs = {r["data"]["analysis_level"]: r for r in row.get("valuations", [])}
    l1, l2 = runs.get("L1"), runs.get("L2")
    financial = l1 or l2
    return dict(
        symbol=row["symbol"],
        name=company.get("name"),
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
                price=_figure(l2, f"cases.{case}.fair_price"),
                margin=_figure(l2, f"cases.{case}.margin"),
            )
            for case in ("bear", "base", "bull")
        ]
        if l2
        else [],
        theses=[
            _thesis(v, row.get("primary_thesis_ref")) for v in row["applicable_theses"] if not v["excluded"]
        ],
    )


def _freeze(row):
    d = row["data"]
    positions = []
    for p in d["positions"]:
        ref = p.get("primary_thesis_ref")
        bound = next((t["data"] for t in p.get("applicable_theses", []) if t["ref"] == ref), None)
        positions.append(
            dict(
                symbol=p["symbol"],
                thesisStatus=bound["status"] if bound else None,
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


def mobile_snapshot(book, ledger, account, balances=False):
    """No new calculations. Preserve R1.1's state at the explicit research cutoff."""
    book = read_view(book)
    selected = portfolio(book, ledger, account, {})
    history, total, baseline = portfolio_history(book, selected, 1)
    health = holding_health(book, selected, baseline)
    coverage = health["coverage"]
    return dict(
        schemaVersion=1,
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
        positions=[_position(p, health["levels"], balances) for p in selected["positions"]],
        historyTotal=total,
        history=[_freeze(r) for r in reversed(history)],
    )
