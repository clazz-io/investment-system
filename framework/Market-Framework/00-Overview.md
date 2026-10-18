---
title: 金融市场逻辑总览
category: overview
tags: [investment/framework, macro, overview]
aliases: [Overview, 总览, 框架总图]
related: "[yield-curve](core/yield-curve.md), [liquidity-cascade](core/liquidity-cascade.md), [credit-cycle](core/credit-cycle.md), [usd-liquidity](core/usd-liquidity.md), [inflation-deflation](core/inflation-deflation.md), [business-cycle](core/business-cycle.md), [crisis-playbook](dynamics/crisis-playbook.md)"
updated: 2026-04-18
---

# 金融市场逻辑总览

> 这是进入整个框架的地图。具体概念在各子模块展开。

---

## 核心命题

> **价格 = 基本面预期 × 流动性环境 × 风险偏好 × 反身性扰动**

金融市场是一个**多层嵌套、充满反馈、由不同参与者博弈**的复杂系统。它不是简单的因果链条，而是一个自我强化 / 自我毁灭的反身性系统。

---

## 六层结构（从底到顶）

```
┌─────────────────────────────────────────────────────┐
│  ⑥ 实体经济层                                          │
│     增长 / 通胀 / 就业 / 预期                          │
│        ↕                                              │
│  ⑤ 政策层                                             │
│     央行 / 财政 / 监管 / 贸易                          │
│        ↓                                              │
│  ④ 流动性瀑布                                          │
│     央行准备金 → 银行体系 → 影子银行 → 资产价格        │
│        ↓                                              │
│  ③ 三大核心曲线 / 周期                                 │
│     收益率曲线 · 信用周期 · 美元流动性周期              │
│        ↓                                              │
│  ② 七大市场（横向传导）                                 │
│     短融 ↔ 债 ↔ 股 ↔ 外汇 ↔ 商品 ↔ 衍生品 ↔ 资本业务  │
│        ↓                                              │
│  ① 反馈环 + 参与者博弈                                  │
│     反身性 · 金融条件 · 波动率螺旋                      │
│     央行 / 机构 / 对冲基金 / 散户 / 企业               │
│        ↺ 回馈实体经济                                  │
└─────────────────────────────────────────────────────┘
```

---

## 模块索引

### 🔹 核心机制 core/

| 概念 | 文件 | 为什么重要 |
|---|---|---|
| 流动性瀑布 | [liquidity-cascade](core/liquidity-cascade.md) | 解释为何"央行放水"不必然推高资产价格 |
| 收益率曲线 | [yield-curve](core/yield-curve.md) | 所有资产定价的锚；倒挂预警衰退 |
| 信用周期 | [credit-cycle](core/credit-cycle.md) | 比股市更早转折的领先指标 |
| 美元流动性 | [usd-liquidity](core/usd-liquidity.md) | 全球金融中枢，EM 危机根源 |
| 通胀 / 通缩 | [inflation-deflation](core/inflation-deflation.md) | 决定央行方向与资产定价底色 |
| 商业周期 | [business-cycle](core/business-cycle.md) | 定位当前阶段，避免"用错时钟" |

### 🔹 七大市场 markets/

| 市场 | 文件 | 定位 |
|---|---|---|
| 短期金融 | [short-term](markets/short-term.md) | 央行操作 → 短期利率形成 |
| 债券 | [bonds](markets/bonds.md) | 无风险利率 + 信用利差 |
| 股票 | [equity](markets/equity.md) | 估值 = 盈利预期 / 折现率 |
| 外汇 | [fx](markets/fx.md) | 汇率 = 利差 + 贸易 + 避险 |
| 商品 | [commodities](markets/commodities.md) | 供需 + 金融属性（货币化）|
| 衍生品 | [derivatives](markets/derivatives.md) | 对冲与投机，反作用于现货 |
| 资本市场业务 | [capital-markets](markets/capital-markets.md) | IPO / 并购 / LBO 周期 |

### 🔹 系统动力学 dynamics/

| 概念 | 文件 |
|---|---|
| 索罗斯反身性 | [reflexivity](dynamics/reflexivity.md) |
| 三大反馈环 | [feedback-loops](dynamics/feedback-loops.md) |
| 达里奥债务周期 | [debt-cycle](dynamics/debt-cycle.md) |
| 风险溢价分解 | [risk-premium](dynamics/risk-premium.md) |
| 危机应对手册 | [crisis-playbook](dynamics/crisis-playbook.md) |

### 🔹 参与者 actors/

| 主体 | 文件 |
|---|---|
| 央行 | [central-banks](actors/central-banks.md) |
| 机构 | [institutions](actors/institutions.md) |
| 散户与企业 | [retail-corporate](actors/retail-corporate.md) |

### 🔹 历史案例 cases/

| 案例 | 文件 | 危机类型 |
|---|---|---|
| 2008 GFC | [2008-gfc](cases/2008-gfc.md) | 偿付危机 + 流动性传染 |
| 2020 新冠崩盘 | [2020-covid](cases/2020-covid.md) | 外生流动性危机 |
| 2022 英国养老金 | [2022-uk-pension](cases/2022-uk-pension.md) | 强制交易危机 |

> 遇到新事件时，先对照 [crisis-playbook](dynamics/crisis-playbook.md) 识别类型，再用上述案例做类比。

---

## 使用原则（给 AI 的思维指令）

### 1. 价格是结果，不是起点
不要从"XX 股票涨了 10%"开始分析，而要从"流动性/政策/预期发生了什么变化"开始。

### 2. 至少考虑两个市场的联动
单一市场的分析都是不完整的。讨论股市必须看利率，讨论汇率必须看商品，讨论债券必须看央行。

### 3. 关注反馈环，而非单向因果
原因 → 结果是教科书思维。现实是 原因 ⇄ 结果 的相互强化 / 抵消。参见 [feedback-loops](dynamics/feedback-loops.md) 和 [reflexivity](dynamics/reflexivity.md)。

### 4. 先定位周期阶段，再谈配置
不同阶段的"便宜"和"便宜的陷阱"是不同的。参见 [debt-cycle](dynamics/debt-cycle.md)。

### 5. 美元流动性是全球中枢
任何全球资产分析都要问一句：此刻美元流动性是扩张还是收缩？参见 [usd-liquidity](core/usd-liquidity.md)。

### 6. 情绪与波动率是放大器
极端乐观和极端恐惧是反向指标。VIX、融资余额、IPO 热度、散户开户数都是参考。

### 7. 货币政策有传导极限
零利率下限、流动性陷阱、预期自我强化的通缩——常规工具会失效，需要看非常规工具（QE、YCC、财政货币化）。参见 [central-banks](actors/central-banks.md)。

---

## 三大曲线 / 周期的"心电图"

这是观察市场健康度的三个最重要仪表：

### ① 收益率曲线（10Y-2Y 利差）→ [yield-curve](core/yield-curve.md)
- 陡峭化（>150bp）：经济扩张中
- 正常（50-150bp）：中性
- 平坦（0-50bp）：紧缩中后期
- **倒挂（<0）：12-18 个月衰退预警**

### ② 信用利差（高收益债 OAS）→ [credit-cycle](core/credit-cycle.md)
- < 300bp：风险偏好亢奋
- 300-500bp：正常
- 500-800bp：紧张
- \> 800bp：恐慌/危机

### ③ 美元流动性 → [usd-liquidity](core/usd-liquidity.md)
- DXY 上行 + 美联储缩表 → 全球风险资产承压
- DXY 下行 + 美联储扩表 → 全球风险资产狂欢

**三者同向恶化**（曲线倒挂 + 利差扩大 + 美元飙升）→ 系统性风险临近。

---

## 七大市场的相互传导（速查）

```
货币政策 ──▶ 短融 ──▶ 债券 ──▶ 股市
                    │          ▲
                    │          │ 折现率
                    └──────────┘
                    
财政政策 ──▶ 债券供给 ──▶ 收益率 ──▶ 估值

贸易政策 ──▶ 汇率 ──▶ 输入型通胀 ──▶ 货币政策（循环）

大宗 ◀── 美元 ◀── 利差 ◀── 利率 ◀── 央行
  │                                      ▲
  └──────────── 通胀 ─────────────────────┘

衍生品 ◀─反作用─▶ 现货（波动率螺旋）
```

---

## 常见的系统状态

| 状态 | 触发条件 | 资产表现 |
|---|---|---|
| **复苏** | 增长↑ 通胀↓ 流动性宽 | 股票（周期+成长）> 商品 > 债 |
| **过热** | 增长↑ 通胀↑ 流动性收 | 商品 > 股票 > 现金 > 债 |
| **滞胀** | 增长↓ 通胀↑ | 黄金 > 现金 > 商品 > 股票 > 债 |
| **衰退** | 增长↓ 通胀↓ 央行转鸽 | 债 > 黄金 > 股票（防御）> 商品 |
| **泡沫** | 流动性极宽 + 反身性 + 情绪亢奋 | 风险资产狂欢（终将破灭）|
| **危机** | 信用利差飙升 + 美元荒 + 流动性螺旋 | 现金&美债为王 |

---

## 一句话总结

> **金融市场是央行货币 + 市场情绪 + 实体经济 三方博弈的复杂自适应系统。读懂流动性瀑布、三大曲线、反馈环，比追逐任何热点都重要。**

---

## 导航

- 🏠 返回：[README](README.md)
- 📚 术语：[glossary](glossary.md)

#investment/framework #macro #overview
