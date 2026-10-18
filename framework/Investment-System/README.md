---
title: 投资体系 Investment System
tags: [investment/system, portfolio, hedging, review]
aliases: [Investment System, 投资体系, 交易体系]
created: 2026-04-18
updated: 2026-08-11
---

# 投资体系 Investment System

> **Market-Framework 是"如何看懂市场"；Investment-System 是"如何做决策、管仓位、闭环迭代"。**
> 前者是认知，后者是行动。

---

## 唯一执行入口

先读 [投资操作系统总控手册](operating-manual.md)。

它负责回答：

- 每天、每周、每月分别做什么。
- 当前能不能交易，什么情况禁止交易。
- 交易前必须记录哪些原因和心理状态。
- 周复盘、月复盘、错误台账、规则演化如何闭环。

其他文件是展开规则或复制模板；如果口径冲突，以 [operating-manual](operating-manual.md) 为准。

---

## 为什么要有这个体系

单凭"看懂市场"不等于能赚钱。真实的 P&L 由四件事决定：

1. **选对标的**（Selection α）
2. **仓位配得对**（Sizing）
3. **时点不离谱**（Timing）
4. **错了能止损 / 对了能拿住**（Discipline）

Market-Framework 只解决第 1 点的认知前提。后三点必须靠**体系化规则 + 交易记录反馈**才能稳定。

---

## 目录结构

```
Investment-System/
├── README.md                    ← 你在这里
├── operating-manual.md          ✅ 唯一执行入口 + 闭环口径
├── 00-Overview.md               ← 体系总览 + 决策流程
├── investment-framework.md      ✅ 投资框架总纲（哑铃/四象限/困境反转）
│
├── decision/                    ← 决策前：要不要买
│   ├── stock-analysis-protocol.md ✅ 股票分析强制协议（闸口 0）
│   ├── valuation-models.md      ✅ 七类分类估值唯一入口
│   ├── value-chain-scorecard.md ✅ 科技价值链控制力与依赖评分卡（Testing）
│   ├── cycle-scorecard.md       ✅ 周期分析评分卡（Testing）
│   ├── stock-checklist.md       ✅ 个股 7 闸口清单
│   ├── macro-checklist.md       ⏳ 宏观定位清单
│   ├── regime-triggers.md       ✅ 板块状态判定协议
│   └── watchlist.md             ✅ 观察池管理
│
├── portfolio/                   ← 组合：多少、怎么配
│   ├── position-sizing.md       ⏳ 高级仓位模型（基础R预算已写入 risk-limits）
│   ├── risk-limits.md           ✅ 风险上限（单股/行业/国家）
│   ├── target-allocation.md     ✅ 总纲目标配置结构
│   ├── allocation.md            ⏳ 战略配置（股债金现金比例）
│
├── hedging/                     ← 对冲：怎么保命
│   ├── when-to-hedge.md         ⏳ 何时启动对冲
│   ├── instruments.md           ⏳ 工具选择（PUT / VIX / 反向 ETF / 现金）
│   └── tail-risk.md             ⏳ 尾部风险永久对冲
│
├── execution/                   ← 执行：下单与纪律
│   ├── ai-assistant.md          ✅ AI 投资助理操作规程
│   ├── daily-trading-plan.md    ✅ 每日交易作战单规则
│   ├── market-crowding-gate.md  ✅ 市场拥挤与去杠杆闸口（Testing）
│   ├── portfolio-rebalancing.md ✅ 组合再平衡/回撤/压力协议（Testing）
│   ├── pre-trade.md             ✅ 下单前最后检查
│   ├── rotation-rebalance.md    ✅ 双向调仓执行协议（Testing）
│   ├── watchlist-to-position.md ✅ 观察池到建仓执行规则
│   ├── post-trade.md            ⏳ 下单后监控
│   └── timing-rules.md          ⏳ 分批买卖规则
│
├── review/                      ← 复盘：定期回看
│   ├── weekly.md                ✅ 周复盘模板
│   ├── monthly.md               ✅ 月度收益与体系复盘模板
│   ├── quarterly.md             ⏳ 季度归因
│   └── annual.md                ⏳ 年度总结 + 规则调整
│
└── feedback/                    ← 反馈：把教训变成规则
    ├── mistakes-log.md          ✅ 错误分类归档
    ├── biases.md                ✅ 自我偏差清单
    ├── review-to-rules-loop.md  ✅ 周复盘到规则升级闭环
    └── rules-evolution.md       ✅ 规则演化记录
```

**✅ = 当前可用**
**⏳ = 后续补充**

配套数据：[Trade-Journal](../../docs/journal.md)（每笔交易的原始记录）
配套模板：[调仓决策卡](../../templates/rotation-decision-card.md)，用于来源/目标双证据、A/B/C/D 分类、R预算和分段执行记录。

---

## Phase 1.5 目标（接下来 4 周）

体系框架已经搭好。当前只做一条主线：**按总控手册执行、记录真实交易、用周/月复盘校验规则**。

### 本周动作

1. **看**：读完 [operating-manual](operating-manual.md) + [00-Overview](00-Overview.md)
2. **日**：交易前一晚用 [daily-trading-plan](execution/daily-trading-plan.md) 写次日作战单
3. **闸**：用 [market-crowding-gate](execution/market-crowding-gate.md) 判断市场宽度、杠杆、主线拥挤和外部冲击
4. **研/估**：每个标的先填 `value_chain_trigger` 和理由，`required` 或 `unverified` 时完成 [value-chain-scorecard](decision/value-chain-scorecard.md)；周期股填 [cycle-scorecard](decision/cycle-scorecard.md)，再选择 [valuation-model](decision/valuation-models.md)
5. **判**：每次下单前用 [pre-trade-decision-card](../../templates/pre-trade-decision-card.md) 判定绿灯 / 黄灯 / 红灯；读取组合回撤与压力状态后计算最终R预算
6. **持**：主升浪核心仓用 [strong-mainline-holding-card](../../templates/strong-mainline-holding-card.md) 判断能不能卖
7. **记**：用 [trade-template](../../templates/trade-template.md) 记录每笔真实交易，包括决策驱动、R、MAE和MFE
8. **转**：观察池标的先走 [watchlist-to-position](execution/watchlist-to-position.md)，不能用观察底仓替代研究
9. **调**：板块切换先看 [regime-triggers](decision/regime-triggers.md)，再用 [rotation-decision-card](../../templates/rotation-decision-card.md) 分别判定来源与目标；按 [rotation-rebalance](execution/rotation-rebalance.md) 回现金、试错或分段执行。无主线或红灯只处理来源风险。
10. **复盘**：周末用 [portfolio-rebalancing](execution/portfolio-rebalancing.md) 计算回撤、压力和配置偏离，再完成 [weekly](review/weekly.md)；月末用 [monthly](review/monthly.md) 做收益、纪律、策略期望和战略再平衡归因

### 判断成功的标准

4 周后能回答：
- 最近 1 个月做了几笔交易？β / 选股 / 择时 各贡献多少？
- 哪个"闸口"被我绕过去过？结果如何？
- 每日作战单完成率是多少？有没有盘中做计划外新增买入？
- 决策卡完成率、红灯交易次数、按计划执行率分别是多少？
- 强主线持仓卡完成率、强主线未转红清仓次数分别是多少？
- 观察底仓买入、FOMO 追直线拉升、低位反弹交易是否降到 0？
- 哪个错误重复出现，是否达到写入 [规则演化记录](feedback/rules-evolution.md) 的条件？

---

## Phase 2 / 3 先别急

当前 Phase 1.5 已经具备价值链评分、分类估值、周期评分、R/情景风险预算、组合回撤/压力测试、战略再平衡和板块分批轮动；新参数均处于 Testing，接下来只做真实记录收集。
Phase 2（1-3个月）：用足够的真实样本校准这些已启用规则，并评估组合层面对冲工具。
Phase 3（3-6 个月）：新增季度归因和年度规则审计。

**过早完整 = 过早僵化**。先用 Phase 1 跑一轮再说。

---

## 与其他模块的关系

- **认知输入**：[00-Overview](../Market-Framework/00-Overview.md) — 所有决策的市场认知基础
- **数据记录**：[README](../../docs/journal.md) — 原始交易流水
- **个股研究**：README（外部或待建资料，未随仓库提供）、README（外部或待建资料，未随仓库提供）
- **复盘归档**：README（外部或待建资料，未随仓库提供）

---

## 核心原则

核心总纲见 [investment-framework](investment-framework.md)。

1. **先记录，再优化**：没有数据的反思只是感觉。
2. **少而精**：一个常用清单胜过十个漂亮模板。
3. **规则写下来**：脑子里的纪律不是纪律。
4. **错误比盈利更有价值**：赚钱可能是运气，亏钱一定有原因。
5. **AI 的角色是质检员，不是决策者**：清单由我执行，AI 负责追问"你真的过了第 3 条吗"。

---

## 导航

- 🏠 父目录：[Strategy](../README.md)
- 🧩 总控手册：[operating-manual](operating-manual.md)
- 📖 体系总览：[00-Overview](00-Overview.md)
- 🧭 投资框架总纲：[investment-framework](investment-framework.md)
- 🔗 价值链控制力与依赖评分卡：[value-chain-scorecard](decision/value-chain-scorecard.md)
- 📐 分类估值模型：[valuation-models](decision/valuation-models.md)
- 🔄 周期分析评分卡：[cycle-scorecard](decision/cycle-scorecard.md)
- ⚖️ 组合再平衡协议：[portfolio-rebalancing](execution/portfolio-rebalancing.md)
- 🚦 下单前最后检查：[pre-trade](execution/pre-trade.md)
- 📚 市场认知：[README](../Market-Framework/README.md)
- 📝 交易日志：[README](../../docs/journal.md)

#investment/system #portfolio #review
