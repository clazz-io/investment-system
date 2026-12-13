"""Read registered documents, bind exact bytes and normalize only selected facts."""

import json
from datetime import date, datetime, time, timedelta

from .cockpit_history import SHANGHAI
from .research_store import amount, dec, digest, original, stamp, text

METRICS = (
    "revenue",
    "cost",
    "operating_cash",
    "capex",
    "ordinary_profit",
    "weighted_basic_shares",
    "cash_interest_paid",
    "debt_cash_proceeds",
    "debt_principal_cash_repaid",
    "adjustments",
    "non_operating_assets",
    "debt",
    "minority",
    "other_senior_claims",
)
BRIDGE = METRICS[-4:]


def document(book, docid):
    r = book.conn.execute("SELECT * FROM documents WHERE document_id=?", (docid,)).fetchone()
    if (
        not r
        or stamp(r["created_at"]) > book.at
        or digest(r["content_markdown"].encode()) != r["content_sha256"]
    ):
        raise ValueError("missing or damaged filing")
    card = json.loads(r["content_markdown"])
    for version, at in book.conn.execute(
        "SELECT version,created_at FROM documents WHERE kind=? AND document_key=?",
        (r["kind"], r["document_key"]),
    ):
        if version > r["version"] and stamp(at) <= book.at:
            raise ValueError("filing superseded")
    ref = dict(
        store_id=book.store,
        object_type="document",
        object_id=docid,
        version=r["version"],
        content_hash=r["content_sha256"],
    )
    return card, ref


def source(book, p, raw):
    proof = None
    if "document_id" in p:
        card, proof = document(book, p["document_id"])
        p = dict(p, locator=card["locator"], source=card["source_url"])
        if card["raw_sha256"] != digest(raw):
            raise ValueError("filing bytes mismatch")
    if not raw or ("published_on" in p) == ("published_at" in p):
        raise ValueError("original and a single publication boundary required")
    if "published_on" in p:
        day = date.fromisoformat(p["published_on"]) + timedelta(days=1)
        when = stamp(datetime.combine(day, time.min, SHANGHAI))
    else:
        when = stamp(p["published_at"])
    known = stamp(p["known_at"])
    if not when <= known <= book.at:
        raise ValueError("cutoff_violation")
    old = book.get("evidence", p["evidence_id"]) if "evidence_id" in p else None
    return (
        "evidence",
        p.get("evidence_id"),
        dict(
            source=text(p, "source"),
            locator=text(p, "locator"),
            original_sha256=digest(raw),
            document_ref=proof,
            known_at=known,
            available_from=when,
            time_precision="date" if "published_on" in p else "instant",
            supersedes=old and old["ref"],
        ),
    )


def check_proof(book, proof):
    r = proof["subject_ref"]
    if proof != book.approved(r):
        raise ValueError("evidence_unverified")
    d = book.exact(r)["data"]
    if d["original_sha256"] not in book.verified_bytes:
        original(book.conn, d["original_sha256"])
        book.verified_bytes.add(d["original_sha256"])
    doc = d["document_ref"]
    if doc and document(book, doc["object_id"])[1] != doc:
        raise ValueError("document changed")
    return d


def evidence(book, oid):
    proof = book.approved(book.get("evidence", oid)["ref"])
    check_proof(book, proof)
    return proof


def verify_plan(book, p):
    kind = p["kind"]
    if kind not in ("evidence", "facts", "market") or p["outcome"] not in (
        "verified",
        "rejected",
        "revoked",
        "conflict",
    ):
        raise ValueError("invalid verification")
    subject = book.get(kind, p["id"])
    r = subject["ref"]
    if p["version"] != r["version"]:
        raise ValueError("version_conflict")
    d = subject["data"]
    if p["outcome"] == "verified":
        if kind == "evidence":
            original(book.conn, d["original_sha256"])
            if d["document_ref"]:
                document(book, d["document_ref"]["object_id"])
        else:
            check_proof(book, d["proof"])
            if kind == "market":
                from .market_sessions import check_sessions

                check_sessions(book, d)
    return (
        "verification",
        digest(r),
        dict(
            subject_ref=r,
            outcome=p["outcome"],
            reason=text(p, "reason"),
            supersedes_ref=book.decision(r)[1],
        ),
    )


def facts(book, p):
    from .company_registry import mappings

    cid = text(p, "company_id")
    company = book.get("company", cid)
    proof = evidence(book, p["evidence_id"])
    ev = check_proof(book, proof)
    start, end = date.fromisoformat(p["period_start"]), date.fromisoformat(p["period_end"])
    if not 363 <= (end - start).days <= 366 or p["period_type"] not in ("annual", "ttm"):
        raise ValueError("full fiscal or trailing year required")
    if (
        end.isoformat() > ev["known_at"][:10]
        or p["scope"] != "consolidated"
        or p["currency"] not in ("CNY", "HKD", "USD")
    ):
        raise ValueError("incomparable period, scope or currency")
    values = dict(p.get("values", {}))
    if ev["document_ref"]:
        card, _ = document(book, ev["document_ref"]["object_id"])
        if card.get("kind") != "issuer_baseline" or card["verification_status"] != "verified":
            raise ValueError("only verified consolidated baseline supported")
        from .holding_research import instrument_key

        suffix = card["symbol"].split(".")[-1]
        target = instrument_key(card["symbol"], suffix)
        if not any(
            (m["exchange"], m["code"]) == target for m in mappings(book, book.at) if m["company_id"] == cid
        ):
            raise ValueError("issuer mismatch")
        if (
            card["period_end"] != end.isoformat()
            or p["currency"] != card["currency"]
            or p["period_type"] != "annual"
            or values
        ):
            raise ValueError("incompatible filing")
        values = card["current"]
        if amount(p["multiplier"]) != 1 or start.month != 1 or start.day != 1:
            raise ValueError("issuer baseline uses full yuan and calendar year")
    if not values or not set(values) <= set(METRICS):
        raise ValueError("unknown or empty metrics")
    mult = amount(p["multiplier"])
    if mult not in (1, 1000, 10000, 1000000, 100000000):
        raise ValueError("unsupported multiplier")
    norm = {}
    for k, v in values.items():
        n = amount(v)
        if (
            k == "weighted_basic_shares"
            and n <= 0
            or k not in ("operating_cash", "ordinary_profit", "adjustments")
            and n < 0
        ):
            raise ValueError("invalid sign or shares")
        norm[k] = dec(n if k == "weighted_basic_shares" else n * mult)
    quarters = []
    if p["period_type"] == "ttm":
        parts = p.get("quarters", [])
        if (
            len(parts) != 4
            or p.get("ttm_basis") != "four_comparable_quarters"
            or not set(values) <= {"ordinary_profit", "weighted_basic_shares"}
        ):
            raise ValueError("missing comparable TTM periods")
        expected = start
        profit = 0
        for q in parts:
            last = date.fromisoformat(q["period_end"])
            if (
                q["period_start"] != expected.isoformat()
                or not 87 <= (last - expected).days <= 93
                or q["period_type"] != "quarter"
                or any(
                    q[k] != p[k]
                    for k in (
                        "currency",
                        "scope",
                        "accounting_standard",
                        "revision_basis",
                        "company_id",
                        "multiplier",
                    )
                )
            ):
                raise ValueError("incomparable TTM quarter")
            expected = last + timedelta(days=1)
            proof_q = evidence(book, q["evidence_id"])
            if check_proof(book, proof_q)["known_at"][:10] < last.isoformat():
                raise ValueError("cutoff_violation")
            text(q, "locator")
            quarters.append(proof_q)
            profit += amount(q["ordinary_profit"])
        if last != end or profit != amount(values["ordinary_profit"]):
            raise ValueError("TTM sum mismatch")
    for k in ("accounting_standard", "policy", "revision_basis", "locator"):
        text(p, k)
    d = dict(
        p,
        quarter_proofs=quarters,
        values=norm,
        disclosed=values,
        proof=proof,
        company_ref=company["ref"],
        metric_version=1,
    )
    if p.get("facts_id"):
        old = book.get("facts", p["facts_id"])
        if any(
            old["data"][k] != d[k]
            for k in ("company_id", "period_start", "period_end", "period_type", "scope", "currency")
        ):
            raise ValueError("revision changes series")
        d["supersedes"] = old["ref"]
    return ("facts", p.get("facts_id"), d)


def financial_snapshot(book, cid, period, period_type):
    rows = []
    for row in book.rows("facts", cid):
        d = row["data"]
        if d["period_end"] != period or d["period_type"] != period_type:
            continue
        status, decision = book.decision(row["ref"])
        if status in ("rejected", "revoked"):
            continue
        try:
            check_proof(book, d["proof"])
            for q in d.get("quarter_proofs", []):
                check_proof(book, q)
        except ValueError:
            status = "unverified"
        rows.append((row, status, decision))
    # Resolve scope conflicts at field level before choosing the common report
    # basis. Do not let a pending row set the currency of verified facts.
    bases = {}
    for row, status, _ in rows:
        if status == "verified":
            d = row["data"]
            basis = tuple(d[k] for k in (
                "currency", "period_start", "accounting_standard", "revision_basis", "policy"
            ))
            for key in d["values"]:
                bases.setdefault(key, set()).add(basis)
    limits = {k: "incomparable" for k, choices in bases.items() if len(choices) > 1}
    candidates = {next(iter(v)) for v in bases.values() if len(v) == 1}
    if len(candidates) > 1:
        raise ValueError("incomparable reporting bases")
    basis = next(iter(candidates), None)
    values, inputs = {}, []
    for r, status, decision in rows:
        d = r["data"]
        inputs.append(
            dict(
                quarters=d.get("quarter_proofs", []),
                fact_ref=r["ref"],
                verification_ref=decision,
                evidence=d["proof"],
                status=status,
            )
        )
        for k, v in d["values"].items():
            if limits.get(k) == "incomparable":
                continue
            if status != "verified":
                limits[k] = status
            elif k in values and values[k] != v:
                limits[k] = "conflict"
            else:
                values[k] = v
    for k in limits:
        values.pop(k, None)
    return dict(
        company_id=cid,
        period_end=period,
        period_type=period_type,
        inputs=inputs,
        values=values,
        limitations=limits,
        currency=basis[0] if basis else None,
        basis=list(basis) if basis else None,
    )
