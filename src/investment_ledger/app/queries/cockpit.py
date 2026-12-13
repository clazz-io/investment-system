"""Recorded-state read projections shared by the CLI and authenticated local Web."""

from datetime import datetime, timedelta
from decimal import Decimal

from ...cockpit_history import SHANGHAI, active_rule_id_at, end_of_day
from ...company_registry import MODEL, listing, mappings, viewpoints
from ...db import account_reference
from ...financial_facts import check_proof
from ...holding_research import instrument_key
from ...research_pools import queue
from ...research_store import dec, digest, library, refs, stamp
from ..calendar import register_utc_clock
from . import portfolios
from .health import _reference_trading_day


def filings(book):
    register_utc_clock(book.conn)
    return [
        dict(r)
        for r in book.conn.execute(
            """SELECT d.document_id, d.subject_id, d.version, d.content_sha256, d.created_at,
                      NOT EXISTS (SELECT 1 FROM documents n
                                  WHERE n.kind=d.kind AND n.document_key=d.document_key
                                  AND n.version>d.version AND utc_instant(n.created_at)<=?) AS current
               FROM documents d WHERE d.kind='issuer_baseline' AND utc_instant(d.created_at)<=?
               ORDER BY utc_instant(d.created_at), d.document_id""",
            (book.at, book.at),
        )
    ]


def filing_check(book, document_id):
    """Read-only arithmetic on an archived consolidated card, never a run or approval."""
    from decimal import localcontext

    from ...financial_facts import document
    from ...issuer_review import validate_baseline
    from ...research_store import amount, original, text
    from ...valuation_records import operating_metrics

    if not any(d["document_id"] == document_id for d in filings(book)):
        raise ValueError("missing issuer filing at cutoff")
    card, ref = document(book, document_id)
    if card.get("kind") != "issuer_baseline" or card.get("verification_status") != "verified":
        raise ValueError("unverified filing")
    validate_baseline(card)
    original(book.conn, card["raw_sha256"])
    for row in book.rows("evidence", history=True):
        if row["data"].get("document_ref") == ref and book.decision(row["ref"])[0] in (
            "revoked",
            "conflict",
            "rejected",
        ):
            raise ValueError("filing evidence requires review")
    with localcontext() as ctx:
        ctx.prec = 64
        cash, margin = operating_metrics({k: amount(v) for k, v in card["current"].items()})
    return dict(
        formal=False,
        status="filing_arithmetic_only",
        document_ref=ref,
        symbol=text(card, "symbol"),
        period_end=card["period_end"],
        currency=card["currency"],
        source=text(card, "source_url"),
        locator=text(card, "locator"),
        original_sha256=card["raw_sha256"],
        basis=card["basis"],
        limitations=card["limits"],
        inputs=card["current"],
        metrics=dict(cash_after_capex=dec(cash), gross_margin=dec(margin) if margin is not None else None),
        missing={"gross_margin": "zero_revenue"} if margin is None else {},
    )


def snapshots_expired(book, data):
    return bool(
        data["result"].get("cases") or data["result"]["metrics"].get("security_pe_basic")
    ) and datetime.fromisoformat(book.at) - datetime.fromisoformat(data["valuation_at"]) > timedelta(
        days=MODEL["max_age_days"]
    )


def valuation_rows(book, cid=None):
    rows = []
    for row in book.rows("run", cid):
        data = row["data"]
        approval = book.get("approval", row["ref"]["object_id"])
        issues = []
        if approval["data"]["outcome"] != "reviewed":
            issues.append(approval["data"]["outcome"])
        if snapshots_expired(book, data):
            issues.append("market_context_stale")
        if data["historical"]:
            issues.append("historical")
        snapshots = {k: book.exact(v)["data"] for k, v in data["snapshots"].items()}
        if any(not book.current(r) for r in refs([data, snapshots])):
            issues.append("dependency_changed")
        f = snapshots["financial"]
        fresh = [
            r for r in book.rows("facts", data["company_id"]) if r["data"]["period_end"] >= f["period_end"]
        ]
        if any(
            r["ref"] not in [i["fact_ref"] for i in f["inputs"]]
            and book.decision(r["ref"])[0] not in ("rejected", "revoked")
            for r in fresh
        ):
            issues.append("new_financial_data")
        for a in f["inputs"]:
            try:
                check_proof(book, a["evidence"])
                for q in a.get("quarters", []):
                    check_proof(book, q)
            except ValueError:
                issues.append("evidence_unavailable")
        for q in snapshots["market"]["quotes"].values():
            try:
                check_proof(book, q["quote"]["proof"])
            except ValueError:
                issues.append("market_evidence_unavailable")
        if any(
            r["data"]["security_id"] == data["security_id"] and r["data"]["quote_at"] > data["valuation_at"]
            for r in book.rows("market", data["company_id"])
        ):
            issues.append("new_market_data")
        try:
            listing(book, data["security_id"], data["valuation_at"])
        except ValueError:
            issues.append("identity_unavailable")
        if data["analysis_level"] == "L2":
            views = viewpoints(book, data["company_id"])
            active = [r for r in views if not r["excluded"] and r["data"]["status"] != "draft"]
            if data["conflicts"] or any(
                r["issues"] or r["ref"] not in [data["primary_thesis_ref"], *data["related_thesis_refs"]]
                for r in active
            ):
                issues.append("thesis_review_required")
        rows.append(
            dict(
                row,
                review=approval,
                assumptions=snapshots.get("assumptions"),
                limitations=sorted(set(issues)),
                valuation_review_required=bool(issues),
                usable=not issues,
            )
        )
    return rows


def company(book, sid):
    m = next((m for m in mappings(book, book.at, True) if m["security_id"] == sid), None)
    if not m:
        raise ValueError("unknown or revoked listing")
    cid = m["company_id"]
    try:
        listing(book, sid, book.at)
        status = "verified"
    except ValueError:
        status = "unverified"
    history = book.rows("facts", cid, True)
    for row in history:
        row["verification"], row["verification_ref"] = book.decision(row["ref"])
    theses = viewpoints(book, cid, history=True)
    items = book.rows("item", cid)
    evidence_ids = {
        r["object_id"] for r in refs([history, theses, items, m]) if r["object_type"] == "evidence"
    }
    history.sort(key=lambda r: r["recorded_at"])
    return dict(
        as_of=book.at,
        company_id=cid,
        profile=book.get("company", cid),
        identity_status=status,
        security=m,
        listings=[r for r in mappings(book, book.at, True) if r["company_id"] == cid],
        theses=[r for r in theses if r["is_current"]],
        thesis_history=theses,
        facts=history,
        valuations=valuation_rows(book, cid),
        items=items,
        feedback=book.rows("feedback", cid, True),
        evidence=[
            dict(r, verification=book.decision(r["ref"])[0])
            for r in book.rows("evidence", history=True)
            if r["ref"]["object_id"] in evidence_ids
        ],
    )


def opportunities(book, query="", unique=False, order="pool", page=1):
    if not 1 <= page <= 10000 or order not in ("pool", "industry", "date", "pe"):
        raise ValueError("invalid list filter")
    cards = queue(book.conn, datetime.fromisoformat(book.at))
    directory = {r["security_id"]: r for r in mappings(book, book.at, True)}
    members = {
        (r["pool"], r["version"], r["exchange"], r["code"]): r
        for r in book.conn.execute("SELECT * FROM research_members WHERE recorded_at<=?", (book.at,))
    }
    result = []
    seen = set()
    for c in cards:
        if query.casefold() not in " ".join(c[k] for k in ("pool", "code", "name", "exchange")).casefold():
            continue
        member = members.get((c["pool"], c["version"], c["exchange"], c["code"]))
        sid = member["security_id"] if member else None
        if unique and sid and sid in seen:
            continue
        seen.add(sid)
        m = directory.get(sid)
        cid = m["company_id"] if m else None
        profile = book.get("company", cid)["data"] if cid else {}
        issues = []
        if m:
            try:
                listing(book, sid, book.at)
            except ValueError:
                issues.append("identity_unverified")
        else:
            issues.append("identity_unavailable")
        views = viewpoints(book, cid) if cid else []
        if any(r["issues"] for r in views if not r["excluded"]):
            issues.append("thesis_review_required")
        runs = [r for r in valuation_rows(book, cid) if r["data"]["security_id"] == sid] if cid else []
        latest = {}
        for r in runs:
            if not r["data"]["historical"]:
                latest[r["data"]["analysis_level"]] = r
        valid = [r for r in latest.values() if r["usable"]]
        if not valid:
            issues.append("no_current_valuation")
        pe = next(
            (
                r["data"]["result"]["metrics"]["security_pe_basic"]
                for r in valid
                if r["data"]["result"]["metrics"]["security_pe_basic"] is not None
            ),
            None,
        )
        result.append(
            dict(
                c,
                security_id=sid if m else None,
                company_id=cid,
                industry=profile.get("industry"),
                research_stage=member["stage"] if member else None,
                theses=views,
                runs=list(latest.values()),
                limitations=issues,
                pe=pe,
                valuation_at=max((r["data"]["valuation_at"] for r in valid), default=""),
            )
        )
    if order == "industry":
        result.sort(key=lambda r: r["industry"] or "")
    if order == "pe":
        result.sort(key=lambda r: Decimal(r["pe"]) if r["pe"] is not None else Decimal("Infinity"))
    if order == "date":
        result.sort(key=lambda r: r["valuation_at"], reverse=True)
    return dict(as_of=book.at, total=len(result), page=page, cards=result[(page - 1) * 50 : page * 50])


def ledger_input(ledger, account, at):
    register_utc_clock(ledger)
    instant = datetime.fromisoformat(at).astimezone(SHANGHAI)
    day = instant.date()
    if instant < end_of_day(day):
        day -= timedelta(days=1)
    end = stamp(end_of_day(day))
    store = library(ledger)
    acct = ledger.execute(
        "SELECT account_ref,base_currency FROM accounts WHERE account_id=? AND utc_instant(created_at)<=?",
        (account, at),
    ).fetchone()
    if not acct:
        raise ValueError("unknown account")
    ref = acct[0] or account_reference(account)
    gaps = []
    snap = ledger.execute(
        """SELECT s.*,b.imported_at FROM account_snapshots s
         JOIN import_batches b ON b.batch_id=s.source_batch_id AND s.account_id=b.account_id
         WHERE s.account_id=? AND s.as_of_date<=? AND utc_instant(b.imported_at)<=?
         ORDER BY s.as_of_date DESC LIMIT 1""",
        (account, day.isoformat(), at),
    ).fetchone()
    rows = []
    raw = []
    frozen_rule = None
    snapshot_data = None
    risk = nav = rule = snap_ref = None
    date = None
    if not snap:
        gaps.append("snapshot_missing")
    else:
        date = snap["as_of_date"]
        raw = [
            dict(r)
            for r in ledger.execute(
                """SELECT p.symbol,p.quantity,p.verification_status,i.exchange,p.market_value,p.source_batch_id
            FROM account_snapshot_positions p LEFT JOIN instruments i ON i.symbol=p.symbol
            WHERE p.account_id=? AND p.as_of_date=? ORDER BY p.symbol""",
                (account, date),
            )
        ]
        snapshot_data = dict(
            date=date,
            received_at=snap["imported_at"],
            positions=raw,
            balances={
                k: snap[k]
                for k in ("net_asset", "cash", "debt", "stock_market_value", "verification_status")
            },
        )
        snap_ref = dict(
            store_id=store,
            object_type="ledger_snapshot",
            object_id=ref + "-" + date,
            version=1,
            content_hash=digest(snapshot_data),
        )
        if date < _reference_trading_day(ledger, day).isoformat():
            gaps.append("snapshot_stale")
        if acct["base_currency"] != "CNY" or any(
            r["exchange"] not in ("SH", "SZ", "BJ", "SSE", "SZSE", "BSE") for r in raw
        ):
            gaps.append("unsupported_account_coverage")
        if (
            snap["verification_status"] != "verified"
            or any(snap[k] is None for k in ("cash", "debt", "net_asset", "stock_market_value"))
            or any(r["verification_status"] != "verified" for r in raw)
        ):
            gaps.append("unverified_account")
        bound = active_rule_id_at(ledger, "risk", end)
        rule_row = ledger.execute(
            """SELECT rule_id,rules_json FROM rule_versions WHERE utc_instant(created_at)<=?
          AND (? IS NULL OR rule_id=?) ORDER BY utc_instant(created_at) DESC,rule_id LIMIT 1""",
            (end, bound, bound),
        ).fetchone()
        if rule_row:
            frozen_rule = rule_row[1]
            rule = dict(
                store_id=store,
                object_type="risk_rule",
                object_id=rule_row[0],
                version=1,
                content_hash=digest(rule_row[1].encode()),
            )
        if not gaps:
            if any(r["market_value"] is None for r in raw) or (
                sum(Decimal(r["market_value"]) for r in raw) != Decimal(snap["stock_market_value"])
                or Decimal(snap["cash"]) + Decimal(snap["stock_market_value"]) - Decimal(snap["debt"])
                != Decimal(snap["net_asset"])
            ):
                gaps.append("unreconciled_account")
        if not gaps:
            h = portfolios.holdings_at(ledger, account, day)
            if h.snapshot_date != date or h.status not in ("verified", "rebuilt") or h.reasons:
                gaps.append("unknown_or_retrospective")
            else:
                rows = list(portfolios.positions(ledger, account, day, holdings=h)[1])
                if (
                    any(r.weight_status != "ok" or r.price_status != "ok" for r in rows)
                    or {r.symbol for r in rows} != {r["symbol"] for r in raw}
                    or Decimal(snap["net_asset"]) <= 0
                ):
                    gaps.append("incomplete_marks")
                else:
                    if sum(r.market_value for r in rows) != Decimal(snap["stock_market_value"]):
                        gaps.append("statement_mark_mismatch")
                    value = portfolios.risk_view(ledger, account, day, holdings=h)
                    if not gaps and value and value.reliable_for_execution:
                        risk = value.status
                    nav = None if gaps else snap["net_asset"]
    # Keep the actual statement frozen. A later reconstruction is separate
    # and can be shown only when every contributing batch was already visible.
    reconstructed = False
    if snap and date < day.isoformat() and "snapshot_stale" in gaps and "unverified_account" not in gaps:
        unknown = any(
            ledger.execute(
                f"SELECT 1 FROM {table} e LEFT JOIN import_batches b ON b.batch_id=e.{batch} "
                f"WHERE e.account_id=? AND {key}>? AND {key}<=? AND "
                "(utc_instant(b.imported_at) IS NULL OR utc_instant(b.imported_at)>?) LIMIT 1",
                (account, date, day.isoformat(), at),
            ).fetchone()
            for table, batch, key in (
                ("trades", "batch_id", "e.trade_date"),
                ("corporate_actions", "source_batch_id", "e.action_date"),
                ("cash_events", "batch_id", "substr(e.event_at,1,10)"),
            )
        )
        if not unknown:
            h = portfolios.holdings_at(ledger, account, day)
            if h.status == "rebuilt" and h.snapshot_date == date and not h.reasons:
                raw = [
                    dict(
                        symbol=symbol,
                        quantity=dec(position.quantity),
                        exchange=ledger.execute(
                            "SELECT exchange FROM instruments WHERE symbol=?", (symbol,)
                        ).fetchone()[0],
                    )
                    for symbol, position in sorted(h.positions.items())
                ]
                reconstructed = True
                gaps.append("reconstructed_not_reconciled")
    weights = {r.symbol: dec(r.weight) for r in rows if r.weight is not None} if not gaps else {}
    items = [
        dict(
            symbol=r["symbol"],
            quantity=r["quantity"],
            exchange=r["exchange"],
            weight=weights.get(r["symbol"]),
        )
        for r in raw
    ]
    return dict(
        ledger_store=store,
        reconstructed=reconstructed,
        account_ref=ref,
        snapshot_data=snapshot_data,
        frozen_rule=frozen_rule,
        snapshot_date=date,
        ledger_cutoff=end,
        snapshot_ref=snap_ref,
        risk_rule_ref=rule,
        nav=nav,
        risk_status=risk or "unknown",
        positions=items,
        limitations=gaps,
    )


def portfolio(book, ledger, account, primary, historical=False):
    data = ledger_input(ledger, account, book.at)
    total = covered = 0
    at = data["ledger_cutoff"]
    directory = {(m["exchange"], m["code"]): m for m in mappings(book, at)}
    for row in data["positions"]:
        total += 1
        row.update(
            security_id=None,
            valuation_refs=[],
            applicable_theses=[],
            primary_thesis_ref=None,
            limitations=[],
        )
        try:
            key = instrument_key(row["symbol"], row["exchange"])
            m = listing(book, directory[key]["security_id"], at)
        except (KeyError, ValueError):
            row["limitations"].append("identity_unverified")
            continue
        sid = m["security_id"]
        cid = m["company_id"]
        views = viewpoints(book, cid)
        row.update(security_id=sid, company_id=cid, identity=m, applicable_theses=views)
        if any(v["issues"] for v in views if not v["excluded"]):
            row["limitations"].append("material_counterexample_or_review")
        runs = [
            r
            for r in valuation_rows(book, cid)
            if r["data"]["security_id"] == sid and not r["data"]["historical"]
        ]
        latest = {}
        for r in runs:
            latest[r["data"]["analysis_level"]] = r
        if "L2" not in latest:
            row["limitations"].append("no_L2")
        selected = primary.get(sid)
        if selected and not any(v["ref"] == selected and not v["excluded"] for v in views):
            raise ValueError("invalid selected thesis")
        row["primary_thesis_ref"] = selected or latest.get("L2", {}).get("data", {}).get(
            "primary_thesis_ref"
        )
        if not row["primary_thesis_ref"]:
            row["limitations"].append("primary_thesis_missing")
        if selected and latest.get("L2") and latest["L2"]["data"]["primary_thesis_ref"] != selected:
            row["limitations"].append("different_primary_thesis")
        row["open_reviews"] = [
            r["ref"]
            for r in manual(book)
            if r["data"]["company_id"] == cid
            and (not r["decision"] or r["decision"]["data"]["outcome"] == "needs_followup")
        ]
        if row["open_reviews"]:
            row["limitations"].append("unresolved_review")
        row["valuations"] = list(latest.values())
        for r in latest.values():
            if r["usable"]:
                row["valuation_refs"].append(r["ref"])
            else:
                row["limitations"].append("valuation_review_required")
        if not row["valuation_refs"]:
            row["limitations"].append("valuation_missing")
        else:
            covered += 1
    return dict(
        data,
        research_store=book.store,
        research_cutoff=book.at,
        historical=historical,
        coverage=dict(known_positions=total if data["snapshot_ref"] else None, valuation_covered=covered),
        status="partial",
        comparison=None,
        execution_authorized=False,
    )


def context(book, review_id):
    row = book.get("portfolio", review_id)
    pending = list(refs(row))
    frozen = {}
    while pending:
        ref = pending.pop()
        k = digest(ref)
        if k in frozen or ref["object_type"] in ("risk_rule", "ledger_snapshot", "document"):
            continue
        frozen[k] = book.exact(ref)
        pending.extend(refs(frozen[k]["data"]))
    body = dict(schema_version=1, review=row, dependencies=frozen, execution_authorized=False)
    return dict(body, context_hash=digest(body))


def manual(book):
    active = list(mappings(book, book.at))
    return [
        dict(
            r,
            decision=book.get("feedback", r["ref"]["object_id"], False),
            security_id=next(
                (m["security_id"] for m in active if m["company_id"] == r["data"]["company_id"]), None
            ),
        )
        for r in book.rows("item")
    ]


def cockpit(book, ledger, account=None):
    register_utc_clock(ledger)
    accounts = {
        r["account_ref"] or account_reference(r["account_id"]): r["account_id"]
        for r in ledger.execute(
            "SELECT * FROM accounts WHERE utc_instant(created_at)<=? ORDER BY account_id", (book.at,)
        )
    }
    if account is None and len(accounts) == 1:
        account = next(iter(accounts.values()))
    selected = portfolio(book, ledger, account, {}) if account else None
    history = [
        r
        for r in book.rows("portfolio")
        if selected
        and r["data"]["account_ref"] == selected["account_ref"]
        and r["data"]["ledger_store"] == selected["ledger_store"]
    ]
    return dict(
        as_of=book.at,
        accounts=list(accounts),
        portfolio=selected,
        history=history,
        pending=[
            r
            for r in manual(book)
            if not r["decision"] or r["decision"]["data"]["outcome"] == "needs_followup"
        ],
        changes=[v for v in book.rows("thesis") if v["data"]["status"] in ("challenged", "falsified")],
        opportunities=opportunities(book, unique=True)["cards"][:5],
        monitoring_status="incomplete",
    )
