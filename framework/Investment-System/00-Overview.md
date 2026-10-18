---
title: 投资体系总览
category: overview
tags: [investment/system, overview, decision-flow]
aliases: [Investment System Overview, 体系总览]
related: "[operating-manual](operating-manual.md), [investment-framework](investment-framework.md), [regime-triggers](decision/regime-triggers.md), [stock-analysis-protocol](decision/stock-analysis-protocol.md), [value-chain-scorecard](decision/value-chain-scorecard.md), [valuation-models](decision/valuation-models.md), [cycle-scorecard](decision/cycle-scorecard.md), [stock-checklist](decision/stock-checklist.md), [daily-trading-plan](execution/daily-trading-plan.md), [market-crowding-gate](execution/market-crowding-gate.md), [portfolio-rebalancing](execution/portfolio-rebalancing.md), [rotation-rebalance](execution/rotation-rebalance.md), [watchlist-to-position](execution/watchlist-to-position.md), [review-to-rules-loop](feedback/review-to-rules-loop.md), [weekly](review/weekly.md), [00-Overview](../Market-Framework/00-Overview.md)"
updated: 2026-08-11
---

# 投资体系总览

> 从"想法"到"入账 / 记录"的完整闭环。
> 实际执行先看 [投资操作系统总控手册](operating-manual.md)，本文件只保留体系总览。

---

## 决策闭环（一张图）

```
┌────────────────────────────────────────────────────────────────┐
│                                                                │
│   ① 组合/市场/账户 ──▶ ② 板块状态 ──▶ ③ 来源/目标独立判定       │
│   portfolio + market     regime          source/target              │
│                                              │                       │
│                                              ▼                       │
│                                    ④ 个股筛选 ──▶ ⑤ 仓位/R预算     │
│                                     stock/         portfolio/        │
│                                              │                       │
│                                              ▼                       │
│                                        ⑥ 分段执行                   │
│                                         execution/                   │
│        ▲                                                 │     │
│        │                                                 ▼     │
│        │                                         ⑦ Trade-Journal│
│        │                                                 │     │
│        │       ⑨ 规则演化 ◀── ⑧ 定期复盘 ◀──────────────┘     │
│        │        feedback/        review/                       │
│        └────────────────┘                                      │
│                                                                │
└────────────────────────────────────────────────────────────────┘
```

**反馈闭环的本质**：复盘 → 定位误差来源 → 更新规则 → 下一笔交易用新规则 → 再复盘。

---

## 唯一执行顺序

每次从“想交易”到“是否执行”，只按这个顺序走：

1. **组合/市场/账户许可**：[总控手册](operating-manual.md)、[组合再平衡与回撤协议](execution/portfolio-rebalancing.md)、[投资驾驶舱](../../docs/journal.md)、DSA 夜报 / 市场框架、[每日交易作战单](execution/daily-trading-plan.md) 和 [市场拥挤与去杠杆闸口](execution/market-crowding-gate.md)共同确认组合、账户与市场是否允许新增风险。
2. **板块状态**：按 [板块状态判定协议](decision/regime-triggers.md) 确认每个相关板块的 `sector_state`；完整评分只保留在该协议和证据卡中。
3. **来源/目标独立判定**：涉及板块切换时，填写 [调仓决策卡](../../templates/rotation-decision-card.md)，来源的减仓理由与目标的买入理由分别成立；涉及主升浪核心仓时先看 [强主线持仓卡](../../templates/strong-mainline-holding-card.md)。
4. **个股分类、前置评分卡、估值与检查**：目标先过 [闸口 0](decision/stock-analysis-protocol.md)；每个标的在选择估值模型前填写 `value_chain_trigger` 和理由，`required` 或 `unverified` 时完成 [价值链评分卡](decision/value-chain-scorecard.md)，周期股完成 [周期评分卡](decision/cycle-scorecard.md)；再选择 [valuation_model](decision/valuation-models.md)、完成 [7 闸口](decision/stock-checklist.md) 和 A/B/C/D 分类。来自观察池的标的先走 [观察池到建仓执行规则](execution/watchlist-to-position.md)。
5. **仓位/R预算**：基础R依次乘账户、回撤、拥挤和压力乘数，再与动态上限、类型上限和组合额度取最小允许仓位。
6. **分段执行**：按 [双向调仓执行协议](execution/rotation-rebalance.md) 先处理来源、回现金并复核，再做目标试错或三段建仓；非调仓交易使用 [下单前决策卡](../../templates/pre-trade-decision-card.md)。
7. [单笔交易记录](../../templates/trade-template.md)：记录决策驱动、心理状态、执行计划。
8. [统一投资账本](../../docs/cli.md)：导入成交、重建持仓、检查风险并冻结规则版本与输入哈希。
9. [周复盘](review/weekly.md)：每周做持仓优化和仓位计划。
10. [复盘到规则闭环](feedback/review-to-rules-loop.md) + [月复盘](review/monthly.md) + [规则演化](feedback/rules-evolution.md)：用足够证据决定是否改规则。

组合回撤/压力红灯、市场无主线、账户红灯或拥挤红灯时，来源只按独立风险理由减仓或风控退出，目标新增风险为 0；不得把来源卖出所得直接换成目标仓位。

---

## 四种 Alpha 的分解

每一笔盈亏，都可以拆成：

| 来源 | 解释 | 对应体系模块 |
|---|---|---|
| **β**（市场贝塔）| 市场本身涨跌 | 择时无关 |
| **行业 α** | 选对行业 | decision/macro-checklist |
| **选股 α** | 在行业里选对个股 | decision/stock-checklist |
| **择时 α** | 买入 / 卖出点位 | execution/timing-rules |

**每次复盘必须做归因**：如果只靠 β 赚钱，你没能力；如果选股 α 常年为负，你不该选股只该买指数。

这个分解放在 [weekly](review/weekly.md) 里强制执行。

---

## 每次买入前，必须过的 3 层

总原则先看 [投资框架总纲](investment-framework.md)：先分类，再估值；仓位由风险与确定性决定，不由信心和成本价决定。

```
第 1 层：市场状态允许吗？
        └─ 组合回撤和压力状态是否允许新增风险？[portfolio-rebalancing](execution/portfolio-rebalancing.md)
        └─ 查 [00-Overview](../Market-Framework/00-Overview.md) 六层结构
        └─ 当前处于哪个商业周期 + 流动性阶段？
        └─ 当前 A 股主线正在给哪种稀缺性定价？[investment-framework#1.5、A 股主线轮动底层逻辑](investment-framework.md)
        └─ 危机信号是否出现？[crisis-playbook](../Market-Framework/dynamics/crisis-playbook.md)
        └─ 拥挤与去杠杆是否允许新增风险？[market-crowding-gate](execution/market-crowding-gate.md)

第 2 层：板块状态与来源/目标是否独立成立？
        └─ 按 [regime-triggers](decision/regime-triggers.md) 确认来源和目标各自的 `sector_state`
        └─ 涉及切换时，按 [rotation-rebalance](execution/rotation-rebalance.md) 填写 [调仓决策卡](../../templates/rotation-decision-card.md)
        └─ 卖出理由不自动构成买入理由；无主线/红灯只允许处理来源风险

第 3 层：这个标的本身过关吗？
        └─ 先走 [stock-analysis-protocol](decision/stock-analysis-protocol.md) 的闸口 0
        └─ 先判断 value_chain_trigger；required 或 unverified 时完成 [value-chain-scorecard](decision/value-chain-scorecard.md)
        └─ 指定 [valuation-models](decision/valuation-models.md) 的 valuation_model 并完成三情景
        └─ 周期股完成 [cycle-scorecard](decision/cycle-scorecard.md)
        └─ 走完 [stock-checklist](decision/stock-checklist.md) 的 7 个闸口
        └─ 完成 A/B/C/D 分类，优先 A 类核心和 ETF
        └─ 若来自观察池，必须走 [watchlist-to-position](execution/watchlist-to-position.md)
        └─ 任何一个 ✗ 都停下

第 4 层：仓位、组合风险、止损定好了吗？
        └─ 目标仓位 ≤ 多少？
        └─ 基础R乘账户/回撤/拥挤/压力乘数后，再与类型、组合额度取最小值
        └─ 止损位 / 离场条件写下来了吗？
        └─ 组合整体敞口是否超限？
```

Phase 1.5 已把四层纳入总控手册：交易前一晚看市场/夜报和拥挤闸口，周末更新组合回撤、压力和战略偏离，收盘后更新板块状态，盘中下单前看最终风险预算与退出条件。价值链评分、分类估值、周期评分、组合再平衡和板块轮动参数均处于 Testing；组合对冲工具仍留到后续阶段。

---

## 每笔交易的四段生命周期

每一笔交易对应 [trade-template](../../templates/trade-template.md) 的四段：

### ① Pre-Trade（下单前）
- Why：为什么是现在 / 这个标的 / 这个仓位
- Exit Conditions：什么情况下我会卖（正面 + 负面）
- Framework Modules：引用了哪些 [Market-Framework](../Market-Framework/README.md) 概念
- Emotional Check：我现在是不是 FOMO？

### ② During-Trade（持仓中）
- 每月回看：Thesis 是否仍成立？
- 关键新闻 / 数据变化时更新

### ③ Post-Trade（卖出后）
- 实际持有时长 vs 预期
- 最终 P&L
- 归因：β / 行业 / 选股 / 择时 各贡献多少

### ④ Lessons（经验提炼）
- 我该加一条什么规则？
- 我该删 / 改一条什么规则？
- 这次暴露了什么偏差（FOMO / 锚定 / 损失厌恶 / 确认偏差）？

---

## 复盘频率

| 频率 | 关注 | 产出 |
|---|---|---|
| 每笔结束 | 这笔的四段 | Trade-Journal 单文件完整 |
| 每日 | 当日交易许可、红线变化、主线切换、强情绪冲动 | [daily-trading-plan](execution/daily-trading-plan.md) + Trade-Journal 当日作战单 |
| 每周 | 本周交易 + 回撤/压力 + 配置偏离 + 市场变化 | [weekly](review/weekly.md) 一页 |
| 每月 | 月度归因 + 战略再平衡 + 规则执行率 | [monthly](review/monthly.md) |
| 每季 | β / 行业 / 选股 / 择时 α 分解 | review/quarterly |
| 每年 | 规则总体有效性 + 下年调整 | review/annual + feedback/rules-evolution |

当前强制执行"每日作战单 + 每笔 + 每周 + 每月"，季度和年度等数据量足够再做。

机器验证使用 [Investment Ledger](../../docs/cli.md)。SQLite 保存不可变流水、点时分类、规则版本和回放结果；任何不完整期初状态、缺失分类或未成熟前瞻窗口都必须降级，不得进入正式绩效结论。

---

## AI 在这个体系里的角色

**不是决策者，是"流程守护 + 模式发现"**：

| AI 能做 | AI 不能做 |
|---|---|
| 检查清单是否都过了 | 替你做买卖决定 |
| 读 Trade-Journal 找重复错误 | 预测明天涨跌 |
| 归因分析（算 β / α 分解）| 告诉你该重仓哪只 |
| 追问"这次是不是 FOMO" | 替你承担 P&L |
| 引用 Market-Framework 佐证 / 反驳你的 thesis | 无中生有给你信心 |

---

## 进入下一步

- 如果你要先校准总原则 → [投资框架总纲](investment-framework.md)
- 如果你要执行当天交易流程 → [投资操作系统总控手册](operating-manual.md)
- 如果你还没个股清单 → [stock-checklist](decision/stock-checklist.md)
- 如果你在研究科技股的控制力、价值捕获或关键依赖 → [value-chain-scorecard](decision/value-chain-scorecard.md)
- 如果你要确定个股估值模型 → [valuation-models](decision/valuation-models.md)
- 如果你在研究周期股 → [cycle-scorecard](decision/cycle-scorecard.md)
- 如果你要做周末组合检查 → [portfolio-rebalancing](execution/portfolio-rebalancing.md)
- 如果你准备做第一次周复盘 → [weekly](review/weekly.md)
- 如果你准备补录一笔交易 → [trade-template](../../templates/trade-template.md)

---

## 导航

- 🏠 返回：[README](README.md)
- 🧭 投资框架总纲：[investment-framework](investment-framework.md)
- 🔗 价值链控制力与依赖评分卡：[value-chain-scorecard](decision/value-chain-scorecard.md)
- 📚 市场认知：[00-Overview](../Market-Framework/00-Overview.md)
- 📝 交易日志：[README](../../docs/journal.md)

#investment/system #overview
