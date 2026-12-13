"""Translate scalar inputs into existing local commands. No arbitrary command or JSON passthrough."""

from ..company_registry import METRIC_DEFINITIONS, listing, mappings
from ..financial_facts import METRICS, check_proof
from ..research_store import text
from .valuation_form import valuation_payload

ACTIONS = {
    "evidence-import": "登记原件",
    "verify": "人工核验",
    "facts-import": "登记年度财务事实",
    "market-import": "登记收盘证据",
    "thesis-import": "保存投资逻辑",
    "review-open": "发起人工复核",
    "feedback": "提交复核判断",
    "valuation-run": "保存估值",
    "valuation-review": "调整估值审核意见",
    "holding-review": "保存持仓复核",
}


def _required(fields, names):
    return {key: text(fields, key).strip() for key in names.split()}


def _owned(book, kind, oid, cid):
    row = book.get(kind, oid)
    if row["data"].get("company_id") != cid:
        raise ValueError("所选对象与公司不匹配")
    return row


def _prior(book, cid, fields, oid):
    old = _owned(book, "thesis", oid, cid)
    if old["ref"]["version"] != int(text(fields, "base_version")):
        raise ValueError("version_conflict")
    return old


def _hypothesis(fields, key):
    h = dict(_required(fields, "claim falsifier materiality"), key=key)
    metric = fields.get("metric_id")
    if fields.get("expected_low") or fields.get("expected_high"):
        if not metric:
            raise ValueError("预期区间需要选择量化观察项")
        h.update(_required(fields, "expected_low expected_high"))
    if metric:
        definition = METRIC_DEFINITIONS["definitions"][metric]
        h.update(
            _required(fields, "threshold operator review_cadence"),
            metric_id=metric,
            threshold_unit=definition["unit"],
            confirmation_count=int(text(fields, "confirmation_count")),
            scope="consolidated",
            period_type="annual",
            comparison_basis="reported_level",
        )
        if definition["unit"] == "amount":
            h["currency"] = text(fields, "currency")
    return h


def _thesis(book, fields, cid, old=None):
    p = _required(fields, "headline risks drivers status review_due reason")
    p.update(
        company_id=cid,
        formed_at=book.at,
        horizon_months=int(text(fields, "horizon_months")),
        scope="consolidated",
    )
    key = fields.get("key") or "core"
    hypotheses, sources = [], []
    if old:
        p.update(thesis_id=old["ref"]["object_id"], base_version=old["ref"]["version"])
        hypotheses = [h for h in old["data"]["hypotheses"] if h["key"] != key]
        for source, proof in zip(old["data"]["sources"], old["data"]["proofs"], strict=True):
            if source["key"] != key or (
                fields.get("replace_sources") != "yes" and source["id"] != fields.get("evidence_id")
            ):
                check_proof(book, proof)
                sources.append(source)
    if fields.get("reopen_reason"):
        p["reopen_reason"] = text(fields, "reopen_reason")
    hypotheses.append(_hypothesis(fields, key))
    sources.append(dict(key=key, id=text(fields, "evidence_id"), stance=text(fields, "stance")))
    return dict(p, hypotheses=hypotheses, sources=sources)


def _feedback(book, fields, cid):
    item = _owned(book, "item", text(fields, "item_id"), cid)
    base = item["data"]["base"]
    old = _prior(book, cid, fields, base["object_id"])
    p = dict(_required(fields, "item_id outcome note"), item_version=item["ref"]["version"])
    previous = book.get("feedback", p["item_id"], False)
    if int(fields.get("previous_version") or 0) != (previous["ref"]["version"] if previous else 0):
        raise ValueError("version_conflict")
    if previous:
        p["previous_decision"] = previous["ref"]
    if old["ref"] != base:
        p.update(rebase_ref=old["ref"], rebase_reason=text(fields, "rebase_reason"))
    outcome = p["outcome"]
    if outcome in ("confirmed_support", "confirmed_challenge", "correction"):
        current = old["data"]
        status = {"confirmed_challenge": "challenged", "confirmed_support": "supported"}.get(
            outcome, fields.get("corrected_status")
        )
        if status not in ("challenged", "supported", "falsified"):
            raise ValueError("请选择更正后的判断")
        key = fields.get("key") or current["hypotheses"][0]["key"]
        revision = {
            k: current[k]
            for k in ("company_id", "headline", "horizon_months", "scope", "drivers", "risks", "hypotheses")
        }
        # Do not silently bind a replacement version of any retained evidence.
        for proof in current["proofs"]:
            check_proof(book, proof)
        sources = list(current["sources"])
        proof_id = item["data"]["proof"]["subject_ref"]["object_id"]
        sources = [s for s in sources if (s["key"], s["id"]) != (key, proof_id)]
        sources.append(
            dict(key=key, id=proof_id, stance="support" if status == "supported" else "challenge")
        )
        revision.update(
            thesis_id=base["object_id"],
            base_version=old["ref"]["version"],
            status=status,
            reason=p["note"],
            sources=sources,
            formed_at=book.at,
            review_due=text(fields, "review_due"),
        )
        if fields.get("reopen_reason"):
            revision["reopen_reason"] = text(fields, "reopen_reason")
        p["revision"] = revision
    return p


def _market(book, fields, company):
    if fields.get("checked") != "yes":
        raise ValueError("请先核对停牌、公司行动、权利及稀释")
    p = _required(
        fields,
        "evidence_id quote_at coverage_until price session calendar_version "
        "calendar_locator action_locator share_locator price_locator",
    )
    counts = {}
    for part in mappings(book, book.at):
        sid = part["security_id"]
        if part["company_id"] == company["company_id"] and fields.get("shares_" + sid):
            counts[sid] = fields["shares_" + sid]
    p.update(
        security_id=company["security_id"],
        currency=company["quote_ccy"],
        known_at=book.at,
        class_shares=counts,
        quote_type="close",
        adjustment_basis="unadjusted",
        suspended=False,
        rights_checked=True,
        dilution="no_potential_dilution",
        action_coverage="reconciled",
    )
    if fields.get("rate"):
        p["fx"] = dict(
            _required(fields, "rate rate_at"),
            base="CNY",
            quote="HKD",
            locator=text(fields, "fx_locator"),
            known_at=book.at,
        )
    if fields.get("market_id"):
        p["market_id"] = text(fields, "market_id")
    return p


def payload(book, fields, resolve_account):
    action = fields["action"]
    if action not in ACTIONS or fields.keys() & {
        "actor",
        "principal",
        "computed_result",
        "recorded_at",
        "as_of",
        "historical",
        "confirmation_digest",
        "expected_heads",
        "account_id",
        "raw",
        "ticket",
        "digest",
    }:
        raise ValueError("无效的工作台操作或参数")
    if action == "holding-review":
        return dict(
            account=resolve_account(text(fields, "account")), as_of=book.at, historical=False, primary={}
        )
    if action == "evidence-import":
        boundary = "published_at" if fields.get("published_at") else "published_on"
        if all(fields.get(k) for k in ("published_at", "published_on")):
            raise ValueError("请选择一种发布时间精度")
        return dict(_required(fields, "source locator " + boundary), known_at=book.at)
    if action == "verify":
        p = _required(fields, "kind id outcome reason")
        if p["kind"] not in {"evidence", "market", "facts"}:
            raise ValueError("核验对象不受支持")
        if p["kind"] != "evidence":
            cid = listing(book, text(fields, "security"), book.at)["company_id"]
            _owned(book, p["kind"], p["id"], cid)
        return dict(p, version=int(text(fields, "version")))
    if action == "valuation-run":
        return valuation_payload(book, fields)
    company = listing(book, text(fields, "security"), book.at)
    cid = company["company_id"]
    if action == "market-import":
        return _market(book, fields, company)
    if action == "facts-import":
        p = _required(
            fields,
            "evidence_id period_start period_end currency multiplier policy "
            "revision_basis accounting_standard locator",
        )
        if p["policy"] not in ("operating", "financing"):
            raise ValueError("请核对利息分类")
        if fields.get("facts_id"):
            p["facts_id"] = text(fields, "facts_id")
        return dict(
            p,
            company_id=cid,
            scope="consolidated",
            period_type="annual",
            values={k: fields[k] for k in METRICS if fields.get(k)},
        )
    if action == "thesis-import":
        oid = fields.get("thesis_id")
        return _thesis(book, fields, cid, _prior(book, cid, fields, oid) if oid else None)
    if action == "review-open":
        p = _required(fields, "thesis_id evidence_id locator reason")
        _owned(book, "thesis", p["thesis_id"], cid)
        return p
    if action == "feedback":
        return _feedback(book, fields, cid)
    if action == "valuation-review":
        p = _required(fields, "run_id outcome note")
        if _owned(book, "run", p["run_id"], cid)["data"]["security_id"] != company["security_id"]:
            raise ValueError("请核对估值所属证券")
        return p
    raise ValueError("无效操作")
