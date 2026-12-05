"""Render the same offline research projection for human review."""
from .macro_models import load_indicator_registry
from .research_sources import SOURCES


def markdown(report, title):
    lines = [f"# {title}", "", f"查询截止 {report['as_of']}。最新观测期 {report['data_cutoff'] or '缺失'}。"
             f" 各序列截止日见下表。", "", "## 公开数据与变化", "",
             "| 指标 | 数据期 | 数值 | 上期差额 | 同比差额 | 健康状态 |",
             "|---|---|---:|---:|---:|---|"]
    definitions = load_indicator_registry().definitions
    for sid, health in report["series"].items():
        latest = health["latest"] or {}
        changes = health["change"]
        name = definitions[sid].name
        deltas = [(changes.get(key) or {}).get("difference", "缺基期") for key in ("previous_period","year_ago")]
        lines.append(f"| {name} | {latest.get('period_end','—')} | {latest.get('value','—')} "
                     f"{definitions[sid].unit} | {deltas[0]} | {deltas[1]} | {health['status']} |")
    for sid, health in report["series"].items():
        definition = definitions[sid]
        lines.extend(["", f"### {definition.name}", "", SOURCES[sid].basis, ""])
        for item in health["history"]:
            lines.append(f"- {item['period_end']} · {item['value']} {item['unit']} · "
                         f"{item['verification_status']} · [引自{definition.source}网站]({item['source_url']})")
        if not health["history"]:
            lines.append("未取得可用观测。")
    lines.extend(["", "## 经营证据与复核", ""])
    for subject, evidence in report["evidence"].items():
        lines.append(f"- **{subject}**　{evidence}")
    if "observed_margin" in report:
        lines.append("- 实际吨铝利润代理缺少同期间、同税基和成本边界一致的必要输入。")
    if "scenario" in report:
        result = report["scenario"]
        lines.append(f"- 显式情景（{result['status']}）：成本 {result['cost']}，价差 {result['spread']} 元/吨。")
    for item in report["company_disclosures"]:
        lines.append(f"- **{item['name']}**　{item['period']} 披露：{item['scope']} [公司公告]({item['source']})")
    for company, fields in report["company_review"].items():
        lines.append(f"- {company} 待复核：{'、'.join(fields)}。")
    lines.extend(["", "缺口：" + "；".join(report["missing"]) + "。", "",
                  f"模型 `{report['model_version']}` · 输入指纹 `{report['inputs_hash']}`", ""])
    return "\n".join(lines)
