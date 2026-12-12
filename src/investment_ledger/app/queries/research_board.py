"""Compare research coverage and evidence gaps, never investment attractiveness."""
from ...company_products import company_report
from ...industry_profiles import load_industry_profiles
from ...indicator_reviews import STANCES
from ...issuer_review import baseline, matches_baseline, scenario_template
from ...macro_data import _as_of, series_as_of
from ...macro_models import load_indicator_registry
from ...research_strategy import edition_at
from .industries import REPORTS
from .research import indicator_progress


ACTIONS = {
    "conflict": "核对相反来源的范围与期间",
    "mixed_scope": "分开核对不同样本的范围与期间",
    "challenges": "复查反例及受影响的公司",
    "changed": "按新规则重新核对",
    "stale": "补最新期间或记录仍未披露",
    "unverified": "对照原文核验",
    "inconclusive": "补充独立交叉验证",
    "missing": "取得首份原文",
    "supports": "按期复查",
}
ORDER = {status: i for i, status in enumerate(ACTIONS)}


def account_progress(conn, symbol, cutoff, industry=None):
    result = company_report(conn, symbol, cutoff)
    status = result["status"]
    financials = baseline(conn, symbol, cutoff)
    form = None
    current = result["annual"][-1] if result["annual"] else {}
    if result["period_end"] and status == "no_verified_accounts":
        status = "unverified"
    if financials["status"] == "verified" and current:
        if not matches_baseline(financials, result):
            status = "mismatch"
        elif industry and status == "reconciled":
            form = scenario_template(industry, financials, result)
    return dict(symbol=symbol, status=status, period_end=result["period_end"], baseline=financials,
                scenario_template=form, notes=result["notes"],
                product_gap=current.get("product_gap"), disclosure=current.get("disclosure"),
                statement_gap=current.get("statement_gap"),
                statements=len(result["annual"]), comparable=(result["comparison"] or {}).get("status") == "comparable")


def _macro_context(conn, sid, cutoff, definitions):
    definition = definitions[sid]
    observations = series_as_of(conn, sid, cutoff)
    latest = observations[-1] if observations else None
    basis = {
        "CN_CNY_USD": "人民币元/美元 · 中间价",
        "US_10Y_REAL_YIELD": "% · 实际收益率",
        "CN_FIXED_ASSET_INVESTMENT": "% · 不含农户，累计同比",
        "CN_INDUSTRIAL_PRODUCTION": "% · 规上工业当月实际同比",
    }.get(sid, "% · 当月同比")
    return dict(name=definition.name, unit=definition.unit,
                value=latest.value if latest else None, basis=basis,
                period_end=latest.period_end if latest else None,
                status=latest.verification_status if latest else "missing")


def _queue(sectors):
    tasks = []
    for key, sector in sectors.items():
        for sid, sub in sector["segments"].items():
            for check in sub["checks"]:
                tasks.append(dict(industry=key, sector=sector["name"], segment=sid, name=sub["name"],
                                  indicator=check["indicator"], status=check["status"], source=check["source"],
                                  due=check["review_due"], action=ACTIONS[check["status"]]))
    tasks.sort(key=lambda r: (ORDER[r["status"]], r["due"] or ""))
    return dict(tasks=tasks, reviewed=sum(t["status"] in STANCES for t in tasks))


def review_summary(conn, as_of):
    """The account home page needs only review statuses, not company and industry reports."""
    edition = edition_at(as_of) or {}
    return _queue({
        key: dict(name=spec["sector"], segments=indicator_progress(conn, key, as_of))
        for key, spec in edition.get("industries", {}).items()
    })


def research_board(conn, as_of, *, industry=None, industry_report=None):
    cutoff = _as_of(as_of).isoformat()
    edition = edition_at(cutoff) or {}
    registry = load_industry_profiles()
    definitions = load_indicator_registry().definitions
    sectors, accounts, macro = {}, {}, {}
    for key, sector in edition.get("industries", {}).items():
        if industry and industry != key:
            continue
        profile = registry.resolve(sector["profile"])
        report = industry_report if industry and industry_report is not None else REPORTS[key](conn, cutoff)
        progress = report.get("reviews") or indicator_progress(conn, key, cutoff)
        segments = {sid: dict(sub) for sid, sub in progress.items()}
        for sid, sub in segments.items():
            sub["companies"] = []
            sub["reviewed"] = sum(c["status"] in STANCES for c in sub["checks"])
            for symbol, target in sector["segments"][sid]["targets"].items():
                if symbol not in accounts:
                    accounts[symbol] = account_progress(conn, symbol, cutoff, key)
                sub["companies"].append(dict(accounts[symbol], name=target["name"], scope=target["scope"],
                                             version=target["version"]))
        context = {}
        for series_id, question in sector.get("macro", {}).items():
            if series_id not in macro:
                macro[series_id] = _macro_context(conn, series_id, cutoff, definitions)
            context[series_id] = dict(macro[series_id], question=question)
        series = {code: {k: health[k] for k in ("status", "latest_period", "review_due", "collection")}
                  for code, health in report["series"].items()}
        sectors[key] = dict(
            name=sector["sector"], version=sector["version"], question=sector["question"],
            review_rule=sector["review_rule"], segments=segments, macro=context,
            valuation=sector.get("valuation"), risk_checks=list(profile.risk_checks),
            profile=profile.name, topic=sector.get("topic"), data_cutoff=report["data_cutoff"],
            series=series, verified_series=sum(s["status"] == "verified" for s in series.values()),
            reviewed_filings=sum(c["verification_status"] == "verified" for c in report.get("filings", [])),
            missing=report["missing"], report_hash=report["inputs_hash"],
        )
    return dict(
        as_of=cutoff, effective_at=edition.get("effective_at"), industries=sectors,
        segment_count=sum(len(s["segments"]) for s in sectors.values()),
        company_count=len(accounts), reconciled=sum(a["status"] == "reconciled" for a in accounts.values()),
        baselines=sum(a["baseline"]["status"] == "verified" for a in accounts.values()),
        pipeline=edition.get("pipeline", []), **_queue(sectors),
    )


def attach_local_topics(conn, board, topics):
    """HTML only. Never mutate shared catalog objects or return private notes in the public read model."""
    local = {}
    for key, sector in board["industries"].items():
        topic = topics.get(sector["topic"])
        if not topic:
            continue
        groups = {sub["name"]: sub for sub in sector["segments"].values()}
        sector["unmapped"] = []
        for company in topic["companies"]:
            group = groups.get(company["group"])
            if group is None:
                sector["unmapped"].append(company["name"])
                continue
            progress = account_progress(conn, company["code"], board["as_of"], key)
            local[company["code"]] = progress
            group.setdefault("watch", []).append(dict(progress, name=company["name"], due=company["due"],
                                                      priority=company["priority"], scope=company["question"]))
    board["local_count"] = len(local)
    board["local_baselines"] = sum(a["baseline"]["status"] == "verified" for a in local.values())
    board["local_reconciled"] = sum(a["status"] == "reconciled" for a in local.values())
