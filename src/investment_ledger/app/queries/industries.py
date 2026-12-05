"""Offline industry evidence cards with explicit report and observation cutoffs."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
import json

from ...config_paths import CONFIG_DIR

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
    anniversary = date(end.year-1, end.month, min(end.day, monthrange(end.year-1, end.month)[1]))
    by_date = {r["period_end"]: r for r in history if r["verification_status"] == "verified"}
    changes = {}
    for key, day in (("previous_period", previous_day), ("year_ago", anniversary)):
        old = by_date.get(str(day))
        if old is None:
            changes[key] = None
            continue
        diff = Decimal(latest["value"]) - Decimal(old["value"])
        denominator = Decimal(old["value"])
        changes[key] = dict(base_period=old["period_end"], difference=str(diff),
                            percent=str(round(diff * 100 / denominator, 3)) if denominator else None)
    return changes


def industry_base(conn, industry, series, as_of):
    states = {sid: source_health(conn, sid, as_of) for sid in series}
    for health in states.values():
        health["change"] = differences(health)
    profile = resolve_industry_profile(load_industry_profiles(), industry, None)
    periods = [s["latest_period"] for s in states.values() if s["latest_period"]]
    cutoff = _as_of(as_of)
    references = json.loads((CONFIG_DIR / "research-companies-v1.json").read_text(encoding="utf-8"))
    references = [r for r in references if r["industry"] == ("aluminum" if industry == "有色" else "grid")
                  and _as_of(r["known_at"]) <= cutoff]
    return dict(company_disclosures=references, as_of=cutoff.isoformat(), data_cutoff=max(periods, default=None),
                template=profile.profile_id, template_hash=profile.template_sha256, series=states)


def aluminum_report(conn, as_of, scenario=None):
    report = industry_base(conn, "有色", ("CN_NBS_AL_A00", "CN_SHFE_AL_STOCK", "CN_JYG_ALUMINA_BULLETIN"), as_of)
    report.update(model_version="aluminum-research-v1", status="incomplete",
                  evidence={
                      "供需": "unknown：价格和交割库库存可观测，季节性、区域迁移及终端消费尚待核对",
                      "成本与利润": "unknown：区域氧化铝月均价与全国铝锭旬价的期间和税基尚未对齐",
                      "供给纪律": "unknown：缺运行产能、检修与新增投产证据",
                      "需求结构": "unknown：缺下游订单、开工及出口分解"},
                  missing=["同口径铝销售价及氧化铝采购价", "购电价与耗电", "阳极采购价及单耗",
                           "其他成本与折旧边界", "公司产销与套保", "区域库存迁移与终端需求"],
                  observed_margin=margin({}),
                  company_review={"云铝股份": ["外购和内部供应氧化铝", "内部交易抵消", "电价、合金加工及实际销量"],
                                  "神火股份": ["新疆与云南电源分别核对", "煤炭板块、阳极自供及内部结算",
                                               "销量、套保和资本开支"]})
    report["observations"] = []
    for sid, health in report["series"].items():
        item = health["latest"]
        if item and health["status"] == "verified":
            report["observations"].append(dict(series_id=sid, value=item["value"], unit=item["unit"],
                period_end=item["period_end"], change=health["change"], source_url=item["source_url"]))
    if scenario is not None:
        report["scenario"] = margin(scenario)
    report["inputs_hash"] = canonical_observation_hash(report)
    return report
