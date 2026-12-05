"""Offline industry evidence cards with explicit report and observation cutoffs."""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
import json

from ...config_paths import CONFIG_DIR

from ...research_strategy import INDUSTRIES, edition_at, matches_company, strategy
from ...aluminum import margin
from ...industry_profiles import load_industry_profiles, resolve_industry_profile
from ...macro_data import _as_of
from ...macro_models import canonical_observation_hash
from .research import source_health


def differences(health):
    history = health["history"]
    if not history or health["conflicts"]:
        return {}
    latest = history[-1]
    if latest["verification_status"] != "verified":
        return {}
    end = date.fromisoformat(latest["period_end"])
    previous_day = date.fromisoformat(latest["period_start"]) - timedelta(days=1)
    if latest["series_id"] == "CN_SHFE_AL_STOCK":
        previous_day = end - timedelta(days=7)
    if latest["series_id"] in ("CN_NEA_GRID_YTD", "CN_JYG_ALUMINA_BULLETIN"):
        previous_day = None
    anniversary = date(end.year - 1, end.month, min(end.day, monthrange(end.year - 1, end.month)[1]))
    by_date = {r["period_end"]: r for r in history if r["verification_status"] == "verified"}
    changes = {}
    for key, day in (("previous_period", previous_day), ("year_ago", anniversary)):
        old = by_date.get(str(day))
        if old is None:
            changes[key] = None
            continue
        diff = Decimal(latest["value"]) - Decimal(old["value"])
        denominator = Decimal(old["value"])
        changes[key] = dict(
            base_period=old["period_end"],
            difference=str(diff),
            percent=str(round(diff * 100 / denominator, 3)) if denominator else None,
        )
    return changes


def industry_base(conn, industry, series, as_of):
    states = {sid: source_health(conn, sid, as_of) for sid in series}
    for health in states.values():
        health["change"] = differences(health)
    profile = resolve_industry_profile(load_industry_profiles(), INDUSTRIES[industry]["profile"], None)
    periods = [s["latest_period"] for s in states.values() if s["latest_period"]]
    cutoff = _as_of(as_of)
    references = json.loads((CONFIG_DIR / "research-companies-v1.json").read_text(encoding="utf-8"))
    references = [r for r in references if r["industry"] == industry and _as_of(r["known_at"]) <= cutoff]
    return dict(
        company_disclosures=references,
        as_of=cutoff.isoformat(),
        data_cutoff=max(periods, default=None),
        template=profile.profile_id,
        template_hash=profile.template_sha256,
        series=states,
    )


def aluminum_report(conn, as_of, scenario=None):
    report = industry_base(
        conn, "aluminum", ("CN_NBS_AL_A00", "CN_SHFE_AL_STOCK", "CN_JYG_ALUMINA_BULLETIN"), as_of
    )
    report.update(
        model_version="aluminum-research-v1",
        status="incomplete",
        evidence={
            "供需": "unknown：价格和交割库库存可观测，季节性、区域迁移及终端消费尚待核对",
            "成本与利润": "unknown：区域氧化铝月均价与全国铝锭旬价的期间和税基尚未对齐",
            "供给纪律": "unknown：缺运行产能、检修与新增投产证据",
            "需求结构": "unknown：缺下游订单、开工及出口分解",
        },
        missing=[
            "同口径铝销售价及氧化铝采购价",
            "购电价与耗电",
            "阳极采购价及单耗",
            "其他成本与折旧边界",
            "公司产销与套保",
            "区域库存迁移与终端需求",
        ],
        observed_margin=margin({}),
        company_review={
            "云铝股份": ["外购和内部供应氧化铝", "内部交易抵消", "电价、合金加工及实际销量"],
            "神火股份": ["新疆与云南电源分别核对", "煤炭板块、阳极自供及内部结算", "销量、套保和资本开支"],
        },
    )
    report["observations"] = []
    for sid, health in report["series"].items():
        item = health["latest"]
        if item and health["status"] == "verified":
            report["observations"].append(
                dict(
                    series_id=sid,
                    value=item["value"],
                    unit=item["unit"],
                    period_end=item["period_end"],
                    change=health["change"],
                    source_url=item["source_url"],
                )
            )
    if scenario is not None:
        report["scenario"] = margin(scenario)
    price = report["series"]["CN_NBS_AL_A00"]
    inventory = report["series"]["CN_SHFE_AL_STOCK"]
    if price["status"] == "verified" and inventory["status"] == "verified":
        p = price["change"].get("previous_period")
        i = inventory["change"].get("previous_period")
        if p and i:
            report["evidence"]["供需"] = (
                f"unknown：铝锭旬均价截至 {price['latest_period']} 较前旬变动 {p['difference']} 元/吨；"
                f"交割库截至 {inventory['latest_period']} 较前周变动 {i['difference']} 吨。"
                "时间窗口与库存覆盖范围不同，需核对出入库迁移、季节性及下游开工。"
            )
    return finish_report(report, "aluminum")


def filing_history(conn, industry, cutoff):
    kind = INDUSTRIES[industry]["filing_kind"]
    rows = conn.execute(
        "SELECT document_key, version, content_markdown, created_at, content_sha256 "
        "FROM documents WHERE kind=? AND created_at<=? ORDER BY document_key, version",
        (kind, cutoff),
    )
    latest = {}
    for row in rows:
        card = dict(
            json.loads(row["content_markdown"]),
            revision=row["version"],
            known_at=row["created_at"],
            inputs_hash=row["content_sha256"],
        )
        latest[row["document_key"]] = card
    edition = edition_at(cutoff)
    cards = [
        card
        for card in latest.values()
        if card.get("industry", "grid") == industry
        and (not edition or matches_company(industry, card["symbol"], edition["industries"]))
    ]
    return sorted(cards, key=lambda c: (c["period_end"], c["symbol"], c["kind"]))


def grid_report(conn, as_of):
    from ...grid import quality, lot_summary

    report = industry_base(conn, "grid", ("CN_NEA_GRID_YTD", "CN_WITS_HS850421_EXPORT"), as_of)
    cards = filing_history(conn, "grid", report["as_of"])
    verified = [c for c in cards if c["verification_status"] == "verified"]
    for card in verified:
        if card["kind"] == "financial":
            card["quality"] = quality(card["metrics"])
    report.update(
        model_version="grid-equipment-research-v1",
        status="incomplete",
        filings=cards,
        procurement_sample=lot_summary(verified),
        evidence={
            "国内需求": "累计电网工程投资只展示官方可见期；项目计划、公司订单和实际投资分列。",
            "出口": "HS 850421 仅覆盖一类液体介质变压器；金额同时受数量、规格和币价影响。",
            "中标与履约": f"核对到 {sum(c['kind'] == 'procurement' for c in verified)} 条采购阶段记录。须追踪合同、交货及验收。",
            "盈利与现金": f"有 {sum(c['kind'] == 'financial' for c in verified)} 份可复算财务比较，毛利、应收与经营现金流分别核对。",
            "市场相对表现": "未接入同期板块与科技基准，无法验证相对涨跌或归因。",
        },
        missing=[
            "全市场逐包覆盖与数量规格",
            "月度出口全量及数量",
            "订单至签约交付与收入的逐项匹配",
            "分部级季度毛利和回款",
            "板块及基准收益序列",
        ],
        company_review={
            "三星电气": ["智能计量、配电与医疗服务分部", "海外履约及回款"],
            "海兴电力": ["分包合同、交付验收及现金转化"],
            "华明装备": ["分接开关与检修、境内外销售"],
            "盛弘股份": ["工业配套电源、电能质量与储能 PCS 分业务核对"],
        },
    )
    periods = [c["period_end"] for c in verified]
    if report["data_cutoff"]:
        periods.append(report["data_cutoff"])
    report["data_cutoff"] = max(periods, default=None)
    return finish_report(report, "grid")


def finish_report(report, industry, *, segment_id=None, target_symbol=None):
    # Re-fetch attempts do not change the economic inputs or a frozen card.
    inputs = {
        "as_of": report["as_of"],
        "template_hash": report["template_hash"],
        "model_version": report["model_version"],
        "company_disclosures": report["company_disclosures"],
        "scenario": report.get("scenario"),
        "filings": [c["inputs_hash"] for c in report.get("filings", [])],
        "series": {
            sid: {
                "status": health["status"],
                "observations": [r["observation_hash"] for r in health["history"]],
            }
            for sid, health in report["series"].items()
        },
    }
    edition = edition_at(report["as_of"])
    if edition and industry in edition["industries"]:
        paths = []
        for segment, sub in edition["industries"][industry]["segments"].items():
            if segment_id and segment != segment_id:
                continue
            for symbol in sub["targets"]:
                if target_symbol and symbol != target_symbol:
                    continue
                paths.append(strategy(industry, segment, symbol, as_of=report["as_of"]))
        report["strategies"] = paths
        inputs["strategy_hashes"] = [p["rules_hash"] for p in paths]
    if "company_analysis" in report:
        inputs["company_inputs_hash"] = report["company_analysis"]["inputs_hash"]
    report["inputs_hash"] = canonical_observation_hash(inputs)
    report["evidence_card"] = {
        "as_of_date": report["as_of"][:10],
        "available_at": report["as_of"],
        "scope_type": "sector",
        "scope_id": industry,
        "signal_type": "fundamental_research",
        "source": report["model_version"],
        "verification_status": "unverified",
        "payload": {
            "status": report["status"],
            "inputs_hash": report["inputs_hash"],
            "model_version": report["model_version"],
            "missing_fields": report["missing"],
        },
    }
    return report


def consumer_report(conn, as_of, *, segment=None, symbol=None):
    from ...consumer import annual_comparisons

    report = industry_base(conn, "consumer", (), as_of)
    if segment or symbol:
        strategy("consumer", segment, symbol, as_of=as_of)
    cards = [
        c
        for c in filing_history(conn, "consumer", report["as_of"])
        if (not segment or c["segment"] == segment) and (not symbol or c["symbol"] == symbol)
    ]
    report["company_disclosures"] = [
        r
        for r in report["company_disclosures"]
        if (not segment or r.get("segment") == segment) and (not symbol or r["symbol"] == symbol)
    ]
    verified = [c for c in cards if c["verification_status"] == "verified"]
    comparisons = annual_comparisons(verified)
    facts = {}
    latest = {}
    for row in comparisons:
        latest[row["symbol"], row["product"], row["metric"]] = row
    for (company, product, _), row in latest.items():
        change = f"同比 {row['percent']}%" if row["percent"] is not None else "同比不可计算"
        facts[f"{company} {product} · {row['name']}"] = (
            f"{row['period']}，{row['current'] or '缺失'} {row['unit']}，{change}。"
        )
    for company, product in sorted({(k[0], k[1]) for k in latest}):
        differences = [
            latest[company, product, metric]["difference"]
            for metric in ("product_output_t", "product_sales_t", "product_stock_t")
        ]
        if all(d is not None and Decimal(d) < 0 for d in differences):
            facts[f"{company} {product} · 需求假设复核"] = (
                "产量、销量和厂内库存均同比减少，去库与减产同时出现。需用零售销量与渠道库存验证需求。"
            )
    facts["终端需求"] = "公司销量覆盖对渠道和直营客户的销售，缺终端零售量与渠道库存，无法验证消费者购买变化。"
    facts["现金口径"] = "经营活动现金流量净额覆盖合并集团，无法单独归因于某一产品。"
    report.update(
        model_version="consumer-research-v1",
        status="incomplete",
        data_cutoff=max((c["period_end"] for c in verified), default=None),
        filings=cards,
        annual_comparisons=comparisons,
        evidence=facts,
        missing=["同口径终端零售销量", "经销商及零售商期末库存", "产品级经营现金流"],
        company_review={},
    )
    if symbol:
        from ...company_products import company_report

        company = company_report(conn, symbol, report["as_of"])
        if company["annual"]:
            report["company_analysis"] = company
            report["data_cutoff"] = max(report["data_cutoff"] or "", company["period_end"])
    return finish_report(report, "consumer", segment_id=segment, target_symbol=symbol)


REPORTS = {"aluminum": aluminum_report, "grid": grid_report, "consumer": consumer_report}
