"""Local form adapter. Only the valuation-run command calculates or saves a run."""

from ..company_registry import MODEL, listing, mappings, viewpoints
from ..financial_facts import BRIDGE, financial_snapshot
from ..opportunities import CASES
from ..research_store import Book, amount, digest, stamp, text
from ..valuation_records import localday

_NOTES = {
    "selection_reason": "选择主逻辑的依据",
    "operating_drivers": "经营驱动",
    "rationale": "FCFF 推导依据",
    "historical_difference": "与历史事实的差异",
    "capital_structure": "资本结构与折现依据",
    "lease_policy": "租赁处理",
    "risk": "主要风险",
    "invalidation": "假设失效条件",
}
_CASES = {"bear": "悲观", "base": "基准", "bull": "乐观"}
_BRIDGE = {
    "non_operating_assets": "加回非经营资产",
    "debt": "扣除债务",
    "minority": "扣除少数股东权益",
    "other_senior_claims": "扣除其他优先索偿权",
}


def _source(book, security, run_id):
    cid = listing(book, security, book.at)["company_id"]
    if run_id is None or run_id == "":
        return cid, None
    if not isinstance(run_id, str):
        raise ValueError("估值版本无效")
    data = book.get("run", run_id)["data"]
    if data["security_id"] != security or data["company_id"] != cid:
        raise ValueError("估值版本与所选证券或公司不符")
    return cid, data


def _theses(book, cid):
    # The selector identifies a particular revision. Never follow a changed head.
    return {
        digest(row["ref"]): row
        for row in viewpoints(book, cid)
        if row["data"]["status"] == "supported" and not row["issues"]
    }


def _period_key(report):
    return digest([report[k] for k in ("company_id", "period_type", "period_end", "currency")])


def _reports(book, cid, selected=None):
    seen = set()
    for row in reversed(book.rows("facts", cid)):
        data = row["data"]
        key = _period_key(data)
        if key in seen or (selected is not None and selected != key):
            continue
        seen.add(key)
        try:
            report = financial_snapshot(book, cid, data["period_end"], data["period_type"])
        except ValueError as exc:
            if str(exc) != "incomparable reporting bases":
                raise
            report = None
        period = {k: data[k] for k in ("period_type", "period_end", "currency")}
        if report and report["values"] and key == _period_key(report):
            amounts = {k: report["values"].get(k) for k in BRIDGE}
            yield dict(period, value=key, amounts=amounts)
        elif selected is None:
            yield dict(period, value="")


def _prefill(book, data):
    if not data:
        return {"analysis_level": "L1"}
    refs = data["snapshots"]
    financial = book.exact(refs["financial"])["data"]
    fields = dict(
        analysis_level=data["analysis_level"],
        valuation_at=data["valuation_at"],
        period=_period_key(financial),
        review_note=data["request"]["review_note"],
    )
    if data["analysis_level"] == "L2":
        a = book.exact(refs["assumptions"])["data"]
        fields.update(primary_thesis=digest(data["primary_thesis_ref"]), formed_at=a["formed_at"])
        fields.update({key: a[key] for key in _NOTES})
        for key, case in a["cases"].items():
            for year, flow in enumerate(case["fcff"], 1):
                fields[f"{key}_fcff_{year}"] = flow
            for name in ("wacc", "g", "rationale"):
                fields[f"{key}_{name}"] = case[name]
        for item in a["bridge"]:
            for name in ("value_basis", "amount", "rationale", "sensitivity"):
                fields[f"{item['claim_or_asset_id']}_{name}"] = item[name]
    return fields


def valuation_options(book: Book, security: str, run_id: str | None = None) -> dict:
    """Supply editable scalars from one frozen run and choices visible at this cutoff."""
    try:
        cid, data = _source(book, security, run_id)
    except ValueError:
        # A directory entry can outlive its proof. Keep the evidence editor accessible.
        if run_id or not any(m["security_id"] == security for m in mappings(book, book.at)):
            raise
        return dict(fields={}, unavailable="证券身份依据不可用，请先核对原件与核验记录。")
    fields = _prefill(book, data)
    periods = sorted(_reports(book, cid), key=lambda p: p["period_end"], reverse=True)
    theses = _theses(book, cid)
    warnings = []
    if data and not any(p["value"] == fields["period"] for p in periods):
        fields.pop("period")
        warnings.append("原财报期或币种已不可用，请重新选择并核对所有金额。")
    if "primary_thesis" in fields and fields["primary_thesis"] not in theses:
        fields.pop("primary_thesis")
        warnings.append("原主逻辑版本已不可用，请重新选择并复核假设。")
    times = {
        row["data"][key]
        for row in book.rows("market", cid)
        if row["data"]["security_id"] == security and book.decision(row["ref"])[0] == "verified"
        for key in ("quote_at", "coverage_until")
    }
    return dict(
        fields=fields,
        as_of=book.at,
        warnings=warnings,
        periods=periods,
        theses=[
            dict(
                value=key,
                headline=r["data"]["headline"],
                version=r["ref"]["version"],
                horizon=r["data"]["horizon_months"],
                recorded_at=r["recorded_at"],
            )
            for key, r in theses.items()
        ],
        times=sorted(times, reverse=True),
        notes=_NOTES,
        cases=_CASES,
        bridge=_BRIDGE,
    )


def _required(fields, key, label):
    try:
        return text(fields, key)
    except ValueError as exc:
        raise ValueError(f"请填写{label}，最多 16384 个字符") from exc


def _number(fields, key, label):
    value = _required(fields, key, label).strip()
    try:
        amount(value)
    except ValueError as exc:
        raise ValueError(f"{label}须为十进制数，请勿填写百分号、千位分隔符或科学记数法") from exc
    return value


def _instant(fields, key, label):
    try:
        return stamp(text(fields, key).strip())
    except ValueError as exc:
        raise ValueError(f"请填写带时区的{label}") from exc


def _bridge_item(fields, report, day, key):
    label = _BRIDGE[key]
    basis = fields.get(key + "_value_basis")
    observed = report["amounts"][key]
    if observed is None or basis not in ("book_proxy", "estimated_economic"):
        raise ValueError(f"{label}缺少核验值或计量依据")
    name = key + "_amount"
    if basis == "book_proxy" and fields.get(name, "") == "":
        value = observed
    else:
        value = _number(fields, name, label + "金额")
    if basis == "book_proxy" and amount(value) != amount(observed):
        raise ValueError(f"{label}的账面代理金额与核验值不符")
    return dict(
        claim_or_asset_id=key,
        value_basis=basis,
        amount=value,
        currency=report["currency"],
        measurement_date=day,
        scope="consolidated",
        included_in_fcff=False,
        approved=True,
        direction="add" if key == "non_operating_assets" else "subtract",
        rationale=_required(fields, key + "_rationale", label + "的计量理由"),
        sensitivity=_required(fields, key + "_sensitivity", label + "的敏感性说明"),
    )


def _case(fields, key):
    label = _CASES[key] + "情景"
    return dict(
        fcff=[_number(fields, f"{key}_fcff_{year}", f"{label}第 {year} 年 FCFF") for year in (1, 2, 3)],
        wacc=_number(fields, key + "_wacc", label + " WACC"),
        g=_number(fields, key + "_g", label + "永续增长率"),
        rationale=_required(fields, key + "_rationale", label + "依据"),
    )


def valuation_payload(book: Book, fields: dict[str, str]) -> dict:
    """Build the command input from scalar edits. No client refs, results or cutoff."""
    sid = text(fields, "security")
    cid, _ = _source(book, sid, fields.get("run_id"))
    at = _instant(fields, "valuation_at", "估值计量时间")
    if at > book.at or listing(book, sid, at)["company_id"] != cid:
        raise ValueError("计量时间超出截止时间或证券归属已变化")
    report = next(_reports(book, cid, _required(fields, "period", "财报期")), None)
    if not report:
        raise ValueError("请选择有可用核验事实的财报期")
    day = localday(at).isoformat()
    if day < report["period_end"]:
        raise ValueError("计量日不能早于财报期末")
    level = text(fields, "analysis_level")
    p = dict(
        security_id=sid,
        as_of=book.at,
        analysis_level=level,
        valuation_at=at,
        period_type=report["period_type"],
        period_end=report["period_end"],
        review_note=_required(fields, "review_note", "审核说明"),
    )
    if level == "L1":
        return p
    if level != "L2":
        raise ValueError("请选择 L1 或 L2")
    primary = _theses(book, cid).get(_required(fields, "primary_thesis", "主逻辑版本"))
    if not primary:
        raise ValueError("请重新选择有证据支持且可用的主逻辑版本")
    formed = _instant(fields, "formed_at", "假设形成时间")
    if not at <= formed <= book.at:
        raise ValueError("假设形成时间应在计量时间与研究截止之间")
    confirmations = ("terminal_normalized", "ordinary_equity_positive", "bridge_approved")
    if any(fields.get(k) != "yes" for k in confirmations):
        raise ValueError("请逐项确认终值、普通股权益及权益桥")
    ccy = report["currency"]
    assumptions = {k: MODEL[k] for k in ("forecast_basis", "price_basis", "tax_basis", "cashflow_type")}
    assumptions.update({key: _required(fields, key, label) for key, label in _NOTES.items()})
    assumptions.update(
        formed_at=formed,
        model_currency=ccy,
        discount_basis=dict(
            currency=ccy,
            price_basis=MODEL["price_basis"],
            wacc_tax_basis="after_tax",
            rate_convention="effective_annual",
        ),
        terminal_normalized=True,
        ordinary_equity_positive=True,
        bridge=[_bridge_item(fields, report, day, k) for k in BRIDGE],
        cases={key: _case(fields, key) for key in CASES},
    )
    return dict(p, primary_thesis_ref=primary["ref"], assumptions=assumptions)
