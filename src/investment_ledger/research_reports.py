"""Render the same offline research projection for human review."""

from .macro_models import load_research_registry
from .research_sources import SOURCES


def markdown(report, title):
    lines = [
        f"# {title}",
        "",
        f"查询截止 {report['as_of']}。最新观测期 {report['data_cutoff'] or '缺失'}。",
        "",
        "## 公开数据与变化",
        "",
        "| 指标 | 数据期 | 数值 | 上期差额 | 同比差额 | 健康状态 |",
        "|---|---|---:|---:|---:|---|",
    ]
    if not report["series"]:
        lines = lines[:3]
    definitions = load_research_registry().definitions
    for sid, health in report["series"].items():
        latest = health["latest"] or {}
        changes = health["change"]
        name = definitions[sid].name
        deltas = [
            (changes.get(key) or {}).get("difference", "缺基期") for key in ("previous_period", "year_ago")
        ]
        lines.append(
            f"| {name} | {latest.get('period_end', '—')} | {latest.get('value', '—')} "
            f"{definitions[sid].unit} | {deltas[0]} | {deltas[1]} | {health['status']} |"
        )
    for sid, health in report["series"].items():
        definition = definitions[sid]
        lines.extend(["", f"### {definition.name}", "", SOURCES[sid].basis, ""])
        for item in health["history"]:
            lines.append(
                f"- {item['period_end']} · {item['value']} {item['unit']} · "
                f"{item['verification_status']} · [引自{definition.source}网站]({item['source_url']})"
            )
        if not health["history"]:
            lines.append("未取得可用观测。")
    for path in report.get("strategies", []):
        sub = path["segment"]
        target = path["target"]
        lines.extend(
            [
                "",
                f"### {path['name']} v{path['version']} → {sub['name']} v{sub['version']} → "
                f"{target['name']}（{target['symbol']}）v{target['version']}",
                "",
                path["question"],
                "行业长期跟踪：" + "、".join(path["tracking"]),
                path["review_rule"],
                "",
                sub["hypothesis"],
                "",
                "复核条件：" + sub["challenge"],
                "",
                "标的口径：" + target["scope"],
                "",
            ]
        )
        for indicator, basis, frequency, source in sub["indicators"]:
            lines.append(f"- {indicator} · {basis} · {frequency} · {source}")
        lines.append(f"- 规则指纹：{path['rules_hash']}")
    lines.extend(["", "## 经营证据与复核", ""])
    for subject, evidence in report["evidence"].items():
        lines.append(f"- **{subject}**　{evidence}")
    if "observed_margin" in report:
        lines.append("- 实际吨铝利润代理缺少同期间、同税基和成本边界一致的必要输入。")
    if "scenario" in report:
        result = report["scenario"]
        lines.append(
            f"- 显式情景（{result['status']}）：成本 {result['cost']}，价差 {result['spread']} 元/吨。"
        )
    for card in report.get("filings", []):
        lines.extend(
            [
                "",
                f"### {card['symbol']} · {card['period_end']}",
                "",
                f"{card['verification_status']} · [公司原文，{card['locator']}]({card['source_url']})",
                "",
            ]
        )
        if card["kind"] == "procurement":
            lines.append(
                f"{card['batch']}，{card['category']}，{card['lot']}。阶段 {card['stage']}，"
                f"金额 {card.get('amount') or '未披露'} 元。主体口径：{card['awardee_scope']}。"
            )
        elif card["kind"] == "financial":
            names = {
                "revenue": "营业收入",
                "cost_of_sales": "营业成本",
                "operating_cashflow": "经营现金流净额",
                "receivables": "应收账款",
                "orders": "订单额",
            }
            for metric, pair in card["metrics"].items():
                base = "上年末" if pair["basis"] == "prior_year_end" else "上年同期"
                lines.append(f"- {names[metric]} {pair['current']} 元，{base} {pair['comparable']} 元。")
            quality = card.get("quality", {})
            if "gross_margin_pp" in quality.get("change", {}):
                lines.append(f"- 同口径毛利率变动 {quality['change']['gross_margin_pp']} 个百分点。")
    comparisons = report.get("annual_comparisons", [])
    if comparisons:
        lines.extend(
            [
                "",
                "## 同口径年度比较",
                "",
                "| 公司 / 产品 | 年度 | 指标 | 当年 | 上年 | 单位 | 同比 |",
                "|---|---|---|---:|---:|---|---:|",
            ]
        )
        for row in comparisons:
            pct = "缺基数" if row["percent"] is None else row["percent"] + "%"
            lines.append(
                f"| {row['symbol']} / {row['product']} | {row['period'][:4]} | {row['name']} | "
                f"{row['current'] or '缺失'} | {row['comparable'] or '缺失'} | {row['unit']} | {pct} |"
            )
    for item in report["company_disclosures"]:
        lines.append(
            f"- **{item['name']}**　{item['period']} 披露：{item['scope']} [公司公告]({item['source']})"
        )
    for company, fields in report["company_review"].items():
        lines.append(f"- {company} 待复核：{'、'.join(fields)}。")
    lines.extend(
        [
            "",
            "缺口：" + "；".join(report["missing"]) + "。",
            "",
            f"模型 `{report['model_version']}` · 输入指纹 `{report['inputs_hash']}`",
            "",
        ]
    )
    return "\n".join(lines)
