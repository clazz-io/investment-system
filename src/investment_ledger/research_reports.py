"""Render the same offline research projection for human review."""

from .macro_models import load_research_registry
from .research_sources import SOURCES


REVIEW_LABELS = {
    "mixed_scope": "口径待拆分",
    "conflict": "来源冲突", "challenges": "有反例", "changed": "规则已更新", "stale": "已到复核日",
    "unverified": "待核验", "inconclusive": "证据不足", "missing": "待取证", "supports": "有支持材料",
}


def disclosure_summary(check):
    """State exactly which reconciliation succeeded, independently of valuation eligibility."""
    if check["kind"] == "contracts":
        return ("合同表一致，成本待拆",
                f"合同分项合计与合同表相符。另有经营租赁收入 {check['lease_revenue']} 元，"
                f"合并成本减合同表成本为 {check['cost_outside_table']} 元。该差额不能认定为租赁成本。")
    if check["kind"] == "rounded_wan":
        return ("披露精度一致", "分项之和等于万元表合计。元表四舍五入至 0.01 万元后与其一致，保留原始元差额。")
    if check["kind"] == "unpaired":
        return ("分项成本未单列",
                f"主营收入与成本分别加总相符，分地区表也相符。{check['product']}收入 {check['revenue']} 元，"
                "未单列对应成本，保留为空。")
    return ("存货调整单列", f"合并成本含原文列示的存货撇减或拨回 {check['amount']} 元。负数表示拨回，未分摊到产品。")


def review_lines(segments):
    lines = []
    for sub in segments.values():
        lines.extend(["", f"### {sub['name']}", "", sub["hypothesis"], "", f"复核条件　{sub['challenge']}", ""])
        for row in sub["checks"]:
            lines.append(f"- {row['indicator']} · {REVIEW_LABELS[row['status']]} · {row['basis']} · "
                         f"{row['frequency']} · {row['source']}")
            for item in row["receipts"]:
                lines.append(f"  - {item['period_end']} · {item['scope']} · {item['finding']} · "
                             f"{item['verification_status']} · {item['locator']} · {item['source_url']} · "
                             f"复核日 {item['review_due']} · 修订 {item['revision']}")
    return lines


def overview_markdown(board):
    lines = ["# 行业研究与复核", "", f"截至 {board['as_of']} · {len(board['industries'])} 个行业 · "
             f"{board['segment_count']} 个细分板块 · {board['company_count']} 家目录公司",
             f"合并报表已核对 {board['baselines']} 家，产品勾稽通过 {board['reconciled']} 家。",
             f"有效期内已复核 {board['reviewed']}/{len(board['tasks'])} 项。复核进度不代表投资价值。"]
    for sector in board["industries"].values():
        lines.extend(["", f"## {sector['name']}", "", sector["question"], sector["review_rule"]])
        for item in sector["macro"].values():
            lines.append(f"- {item['name']} · {item['period_end'] or '缺失'} · {item['question']}")
        if sector["valuation"]:
            lines.append(sector["valuation"])
        lines.append("风险复核　" + "、".join(sector["risk_checks"]))
        lines.extend(review_lines(sector["segments"]))
        for sub in sector["segments"].values():
            for company in sub["companies"]:
                lines.append(f"- {company['name']} · {company['scope']} · 产品年报 "
                             f"{company['period_end'] or '缺失'} · {company['status']}")
                if company["disclosure"]:
                    lines.append("  - " + disclosure_summary(company["disclosure"])[1])
    if board["pipeline"]:
        lines.extend(["", "## 预研方向", ""])
        for row in board["pipeline"]:
            lines.append(f"- {row['name']} · {row['question']} · {row['source']} · {row['entry']}")
    return "\n".join(lines)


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
    lines.extend(review_lines(report.get("reviews", {})))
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
    if report.get("company_analysis"):
        lines.extend(["", company_markdown(report["company_analysis"])])
    return "\n".join(lines)


def company_markdown(report):
    from decimal import Decimal

    def yi(x):
        return "缺失" if x is None else f"{Decimal(x) / 10**8:,.2f}"

    def pct(x):
        return "缺失" if x is None else f"{x}%"

    lines = [
        f"# {report['symbol']} 公司产品分析",
        "",
        f"产品表会计期 {report['period_end'] or '缺失'}，查询截止 {report['as_of']}。金额表以亿元人民币显示，勾稽使用原始元数。",
        "",
    ]
    base = report.get("baseline", {})
    if base.get("status") == "verified":
        lines.extend([f"## {base['period_end']} 合并报表", "",
                      "| 期间 | 营收 | 成本 | 毛利率 | 经营净现金 | 购建支出 | 扣除支出后 |",
                      "|---|---:|---:|---:|---:|---:|---:|"])
        for label, row in [("本年", base["current"]), ("上年比较数", base["prior"])]:
            lines.append(f"| {label} | {yi(row['revenue'])} | {yi(row['cost'])} | {pct(row['gross_margin_pct'])} | "
                         f"{yi(row['operating_cash'])} | {yi(row['capex'])} | {yi(row['cash_after_capex'])} |")
        lines.extend(["", f"[{base['locator']}]({base['source_url']}) · {base['basis']}。{base['limits']}", ""])
    lines.append("## 产品及报表勾稽")
    for a in report["annual"]:
        lines.extend(
            ["", f"### {a['period_end']}", "", "| 口径 | 收入 | 成本 | 毛利 |", "|---|---:|---:|---:|"]
        )
        check = a.get("disclosure")
        supplemental = []
        if check and check["kind"] == "inventory_write_down":
            supplemental.append(("存货撇减或拨回（集团调整）",
                                 dict(revenue=None, cost=check["amount"], gross_profit=-Decimal(check["amount"]))))
        elif check and check["kind"] == "unpaired":
            supplemental.append((check["product"], dict(revenue=check["revenue"], cost=None, gross_profit=None)))
        elif check and check["kind"] == "contracts":
            supplemental.append(("合同表合计", check["total"]))
            supplemental.append(("另列经营租赁", dict(revenue=check["lease_revenue"], cost=None, gross_profit=None)))
        for name, r in [
            *a["products"].items(),
            *supplemental,
            ("主营业务合计", a["main"]),
            ("其他业务", a["other_business"]),
            ("合并营业收入及成本", a["consolidated"]),
        ]:
            if r is None:
                continue
            revenue = "不适用" if r["revenue"] is None else yi(r["revenue"])
            lines.append(f"| {name} | {revenue} | {yi(r['cost'])} | {yi(r['gross_profit'])} |")
        lines.append("")
        if check:
            label, explanation = disclosure_summary(check)
            lines.extend([f"- {label} · {check['locator']}。{explanation}"])
        target = "主营" if a["main"] is not None else "合并"
        detail = "产品合计"
        if check and check["kind"] == "inventory_write_down":
            detail = "含存货调整的合计"
        if check and check["kind"] == "unpaired":
            detail = "仅已配对的产品合计"
        if check and check["kind"] == "contracts":
            detail = "合同表合计"
        for name, k in [
            (f"{detail}减{target}", "product_gap"),
            ("主营及其他业务减合并", "statement_gap"),
        ]:
            d = a[k]
            if d is None:
                continue
            lines.append(
                f"- {name}的差额（元）：收入 {d['revenue']}，成本 {d['cost']}，毛利 {d['gross_profit']}。"
            )
    cmp = report["comparison"] or {}
    if cmp.get("status") == "comparable":
        target = "主营" if cmp["main_delta"] is not None else "合并"
        lines.extend(
            [
                "",
                "## 各产品对变动的贡献",
                "",
                f"| 产品 | 本期{target}收入占比 | 本期{target}毛利占比 | 收入增减 | 成本增减 | 毛利增减 |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for name, r in cmp["products"].items():
            d = r["delta"] or {}
            lines.append(
                f"| {name} | {pct(r['revenue_share_pct'])} | {pct(r['gross_profit_share_pct'])} | {yi(d.get('revenue'))} | {yi(d.get('cost'))} | {yi(d.get('gross_profit'))} |"
            )
        for title, k in [
            ("主营业务", "main_delta"),
            ("其他业务", "other_business_delta"),
            ("合并营业口径", "consolidated_delta"),
        ]:
            r = cmp[k]
            if r is None:
                continue
            lines.append(
                f"| {title} | — | — | {yi(r['revenue'])} | {yi(r['cost'])} | {yi(r['gross_profit'])} |"
            )
        lines.extend(
            [
                "",
                "## 收入与成本的变动原因",
                "",
                "已解释金额为年报已量化因素之和。未解释残差等于收入增减减去已解释金额。未披露的因素显示为缺失，残差可能包含披露取整。",
                "",
                "| 产品 | 销量对收入（亿元） | 售价对收入（亿元） | 结构对收入（亿元） | 已解释收入（元） | 未解释残差（元） | 销量对成本（亿元） | 材料与结构对成本（亿元） | 成本剩余（元） |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for name, r in cmp["products"].items():
            if not r["delta"]:
                continue
            rev, cost = r["revenue_bridge"], r["cost_bridge"]
            x, y = rev["effects"], cost["effects"]
            lines.append(
                f"| {name} | {yi(x['volume'])} | {yi(x['price'])} | {yi(x['mix'])} | {rev['explained']} | {rev['residual']} | {yi(y['volume'])} | {yi(y['materials_and_mix'])} | {cost['residual']} |"
            )
        mb = cmp.get("main_revenue_bridge") or cmp["consolidated_revenue_bridge"]
        fx = mb["effects"]
        lines.append(
            f"| {target}合计（已披露项） | {yi(fx['volume'])} | {yi(fx['price'])} | {yi(fx['mix'])} | {mb['explained']} | {mb['residual']} | — | — | — |"
        )
        lines.append("")
        for name, scope_item in mb["unmatched_products"].items():
            side = "仅本期列示" if scope_item["presence"] == "current_only" else "仅上期列示"
            lines.append(f"- {name}（{side}）计入待解释残差的列示差额为 {scope_item['scope_contribution']} 元。")
        if cmp["main_delta"] is not None:
            group = cmp["consolidated_revenue_bridge"]
            lines.append(f"- 合并口径收入变动 {group['change']} 元，已解释 {group['explained']} 元，"
                         f"未解释残差 {group['residual']} 元，其中其他业务变动 {group['other_business_residual']} 元。")
        lines.extend(
            [
                "",
                "### 毛利变动拆解",
                "",
                "销售结构与材料及成本结构的合计影响分别保留，未披露的成本明细不再细拆。",
                "",
                "| 产品 | 销量净影响 | 售价 | 收入端结构 | 材料及成本端结构 | 剩余（元） |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for name, r in cmp["products"].items():
            if "gross_profit_bridge" in r:
                g = r["gross_profit_bridge"]
                x = g["effects"]
                lines.append(
                    f"| {name} | {yi(x['volume'])} | {yi(x['selling_price'])} | {yi(x['revenue_mix'])} | {yi(x['materials_and_cost_mix'])} | {g['residual']} |"
                )
        lines.append("")
        for name, r in cmp["products"].items():
            derived = r.get("derived_revenue_bridge")
            if derived:
                lines.append(
                    f"- {name} 收入复算：按基期单位收入计算，销量影响 {yi(derived['volume_at_prior_unit_revenue'])} 亿元，单位收入（含价格及结构）影响 {yi(derived['price_and_mix_combined'])} 亿元。"
                )
        lines.append("")
        for name, r in cmp["products"].items():
            v = r.get("volume")
            if v:
                current = "缺失" if v["current"] is None else f"{v['current']} {v['unit']}"
                prior = "缺失" if v["prior"] is None else f"{v['prior']} {v['prior_unit']}"
                lines.append(
                    f"- {name}本期销量 {current}，上期原表 {prior}。原表算术增幅 {pct(v['raw_table_pct'])}，"
                    f"公司披露同比 {pct(v['reported_pct'])}，同口径同比 {pct(v['calculated_pct'])}。"
                    f"本期业务范围 {v['current_basis'] or '未核实'}，上期业务范围 {v['prior_basis'] or '未核实'}。"
                )
    else:
        lines.append("缺少已核对的相邻可比年报或勾稽存在差额，暂不做同比归因。")
    lines.extend(
        ["", "## 市场需求与竞争", "", "市场指标单列，零售额变化与公司确认收入之间还需渠道和结算证据。"]
    )
    labels = {
        "own_share_pct": "本公司零售额份额（%）",
        "peer_share_pct": "竞对份额（%）",
        "market_retail_cny": "市场零售额（元）",
        "births_10k": "出生人口（万人）",
    }
    for m in report["market"]:
        lines.append(
            f"- {m['subject']}，{labels[m['metric']]}：上期 {m['prior'] if m['prior'] is not None else '缺失'}，本期 {m['value']}。口径：{' / '.join(m['scope'])}。"
        )
        if "break_even_market_change_pct" in m and m["break_even_market_change_pct"] is not None:
            lines.append(
                f"  按两期份额反推，市场零售额变化 {m['break_even_market_change_pct']}% 时公司零售额约持平。此值为敏感性计算。"
            )
        if m["metric"] == "own_share_pct":
            bridge = m["retail_bridge"]
            lines.append(
                f"  市场规模影响 {yi(bridge['market_effect'])} 亿元，份额影响 {yi(bridge['share_effect'])} 亿元（零售额口径）。"
                if bridge
                else "  缺同口径两年市场零售额，需求与份额各自的金额留空。"
            )
    lines += ["", "## 复核说明与缺口", ""] + ["- " + s for s in [*report["notes"], *report["gaps"]]]
    for name, fields in report.get("undisclosed", {}).items():
        lines.append(f"- {name}：{'、'.join(fields)}未单列，所有字段为 null。")
    lines += ["", "## 原始依据", ""] + [
        f"- [{s['period_end']} · {s['locator']}]({s['source_url']}) · {s['verification_status']} · SHA-256 `{s['raw_sha256']}`"
        for s in report["sources"]
    ]
    return "\n".join(lines)
