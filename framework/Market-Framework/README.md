---
title: 金融市场逻辑框架
tags: [investment/framework, macro, reference]
aliases: [Market Framework, 投资框架, 金融市场框架]
created: 2026-04-18
updated: 2026-04-18
---

# 金融市场逻辑框架 Market Framework

> 金融市场运行逻辑的模块化知识库。
> 设计为**人类查阅友好 + AI 上下文加载友好**的双用途资产。

---

## 🚀 快速入口

- 📖 **入门先读** → [总览地图](00-Overview.md)
- 🔍 **查术语** → [术语表](glossary.md)
- 🎯 **看完整目录** → 见下方"目录结构"

---

## 目录结构

```
Market-Framework/
├── README.md                  ← 你在这里
├── 00-Overview.md             ← 总览地图（必读）
│
├── core/                      ← 核心机制（高频调用）
│   ├── yield-curve.md         ✅ 收益率曲线
│   ├── liquidity-cascade.md   ✅ 流动性四层瀑布
│   ├── credit-cycle.md        ✅ 信用周期
│   ├── usd-liquidity.md       ✅ 美元流动性周期
│   ├── inflation-deflation.md ✅ 通胀与通缩
│   └── business-cycle.md      ✅ 商业周期
│
├── markets/                   ← 七大市场传导
│   ├── short-term.md          ✅ 短期金融市场
│   ├── bonds.md               ✅ 债券市场
│   ├── equity.md              ✅ 股票市场
│   ├── fx.md                  ✅ 外汇市场
│   ├── commodities.md         ✅ 大宗商品
│   ├── derivatives.md         ✅ 金融衍生品
│   └── capital-markets.md     ✅ 资本市场业务
│
├── dynamics/                  ← 系统动力学
│   ├── reflexivity.md         ✅ 索罗斯反身性
│   ├── feedback-loops.md      ✅ 三大反馈环
│   ├── debt-cycle.md          ✅ 达里奥债务周期
│   ├── risk-premium.md        ✅ 风险溢价分解
│   └── crisis-playbook.md     ✅ 危机应对手册
│
├── actors/                    ← 参与者行为
│   ├── central-banks.md       ✅ 央行
│   ├── institutions.md        ✅ 机构
│   └── retail-corporate.md    ✅ 散户与企业
│
├── cases/                     ← 历史案例库
│   ├── 2008-gfc.md            ✅ 全球金融危机
│   ├── 2020-covid.md          ✅ 新冠市场崩盘
│   └── 2022-uk-pension.md     ✅ 英国养老金危机
│
└── glossary.md                ✅ 术语表
```

**✅ = 已完成**，**⏳ = 待补充**

---

## 给 AI 的使用协议

> 本节专为 Claude、ChatGPT 等 AI 助手加载本框架时参考。

### 加载策略（按需读取，不要一次性全加载）

| 场景 | 需加载文件 |
|---|---|
| 任何对话开头 | [README](README.md) + [00-Overview](00-Overview.md) |
| 宏观择时 / 周期定位 | `core/` 全部（尤其 [business-cycle](core/business-cycle.md) + [inflation-deflation](core/inflation-deflation.md)） |
| 讨论具体资产 | 对应 `markets/` 文件 |
| 解释市场异动 / 危机成因 | [crisis-playbook](dynamics/crisis-playbook.md) 先定类型 + 相关 `cases/` |
| 讨论资金流向 | `actors/` 相关文件 |
| 查术语 | [glossary](glossary.md) |

### 回答规范

1. **引用溯源**：使用框架概念时，用 `文件名（外部或待建资料，未随仓库提供）` 标注来源
2. **案例权威**：涉及历史事件时，从 `cases/` 调取，不凭记忆胡编
3. **明确边界**：框架未覆盖的问题，说"框架外..."，不假装权威
4. **多市场联动**：任何分析必须考虑**至少 2 个市场**的传导
5. **区分事实与判断**：概念与机制是事实，预测是判断，需给条件而非结论

### 核心原则（必须内化）

> **价格 = 基本面预期 × 流动性环境 × 风险偏好 × 反身性扰动**

- 价格是**结果**，不是分析起点
- 关注**反馈环**，而不是单向因果
- 先定位**周期阶段**，再谈资产配置
- **美元流动性**是全球金融中枢，不能忽略
- **情绪与波动率**是放大器，极端值是反向指标

---

## 文件模板规范

新建概念文件时，必须遵循以下结构（便于 AI 稳定提取信息）：

```markdown
---
title: {概念名}
category: core | markets | dynamics | actors | cases
tags: [investment/framework, ...]
related: 相关概念1（外部或待建资料，未随仓库提供）, 相关概念2（外部或待建资料，未随仓库提供）
updated: YYYY-MM-DD
---

# {概念名}

## 定义
一句话说清楚是什么。

## 核心逻辑
为什么这样运行，驱动力是什么。

## 关键指标
可观测的数据点，附阈值。

## 形态与含义（如适用）
不同状态对应的信号。

## 历史案例
至少 2-3 个真实案例。

## 与其他概念的关系
显式列出相关的 wikilinks（外部或待建资料，未随仓库提供）。

## 常见误区
容易被误解的地方。
```

参考样板：[yield-curve](core/yield-curve.md)

---

## 使用场景

### 🤖 给 Claude Code 用
对话时直接说"参考 [00-Overview](00-Overview.md)"或拖拽文件，Claude 会按需读取。

### 🧠 给 ChatGPT Custom GPT 用
打包整个 `Market-Framework/` 上传为 Knowledge Files，Instructions 中粘贴本 README 的"使用协议"部分。

### 📚 自己查阅
Obsidian 打开本 vault，利用 `双链（外部或待建资料，未随仓库提供）` 和图谱视图穿梭。

---

## 维护原则

- **底层逻辑稳定**：核心机制多年不变，不要频繁改
- **案例库持续补充**：重大事件发生后补入 `cases/`
- **频繁更新 updated 字段**：修改后同步 frontmatter
- **版本控制**：本仓库的通用框架通过 Git 管理，私人交易资料保存在忽略目录中

---

## 关联

- 父目录：[投资策略](../README.md)
- 相关：A 股研究（外部或待建资料，未随仓库提供）、美股研究（外部或待建资料，未随仓库提供）
- 交易复盘：README（外部或待建资料，未随仓库提供）

#investment/framework #macro
