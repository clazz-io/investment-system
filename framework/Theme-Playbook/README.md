---
title: 主题投资手册 Theme Playbook
tags: [investment/theme, playbook, rotation, sector]
aliases: [Theme Playbook, 主题投资, 赛道投资]
created: 2026-04-19
updated: 2026-06-04
---

# 主题投资手册 Theme Playbook

> 捕捉局部大行情（半导体 2021 / 新能源 2021 / 高股息 2022 / AI 2023-2025）的方法论。
> **本手册只适用于纯主题/DSI 实验田，不是主战场**。已有业绩、现金流和 PEG 验证的成长股，先走 [投资框架总纲](../Investment-System/investment-framework.md) 的真成长框架。

---

## 🔴 开卷必读：这是实验田

**在打开任何后续文件之前，先内化这一条**：

> 主题派和价值派是**两种不同学科**，混用 = 两头输。
> 本手册的全部规则只适用于**独立的纯主题实验仓位**：运行上限 10-15%，历史绝对红线 20%。
> 绝不允许用主题派逻辑去合理化总纲主组合的动作。

**两本账分仓铁律** → [two-book-rule](discipline/two-book-rule.md)（Phase 1 必读）

---

## 与其他模块的关系

```
┌─────────────────────────────────────────────────────┐
│       Market-Framework（认知层，两派共用）            │
│       - 六层结构 / 三大曲线 / crisis-playbook         │
└───────────────┬───────────────────┬─────────────────┘
                │                   │
                ▼                   ▼
┌──────────────────────┐  ┌──────────────────────────┐
│  Investment-System    │  │  Theme-Playbook (本模块) │
│  总纲主组合 85-90%    │  │  纯主题实验田 ≤ 10-15%    │
│  - 总纲 + 闸口0 + 7闸口│ │  - DSI 7 阶段 + ETF 为主  │
│  - 季度-年度持有       │  │  - 6-18 月持有            │
│  - 现金流 / PEG / 反转│  │  - 硬止盈止损             │
└──────────────────────┘  └──────────────────────────┘
                │                   │
                └────────┬──────────┘
                         ▼
              Trade-Journal（交易数据，两派共用）
              但 tag 必须标明：value / theme
```

**共享**：认知层（Market-Framework）+ 数据层（Trade-Journal）
**分离**：决策层（两套完全不同的规则）

---

## 目录结构

```
Theme-Playbook/
├── README.md                          ← 你在这里
├── 00-Overview.md                     ← 体系总览 + DSI 模型一页纸
│
├── identification/                    ← 识别：这是不是真主题
│   ├── dsi-model.md                  ✅ 7 阶段扩散模型（核心）
│   ├── signal-antennas.md            ⏳ 4 根天线 + 监控源
│   ├── theme-dna.md                  ⏳ 真主题 4 要素
│   └── historical-themes.md          ⏳ 2015-2025 主题谱
│
├── entry-exit/                        ← 何时进 / 何时出
│   ├── entry-rules.md                ⏳ 阶段 2-3 进入规则
│   ├── exit-signals.md               ⏳ 8 类退出信号
│   ├── position-sizing.md            ⏳ 主题内仓位分配
│   └── stop-loss.md                  ⏳ 主题派硬止损
│
├── execution/                         ← 怎么下单
│   ├── instruments.md                ⏳ ETF / 龙头 / 期权选择
│   ├── timing-rules.md               ⏳ 分批建仓规则
│   └── rotation.md                   ⏳ 主题间切换
│
├── monitoring/                        ← 监控
│   └── theme-monitoring.md           ✅ 周度监控表模板
│
├── review/                            ← 复盘
│   ├── post-theme-review.md          ⏳ 单主题事后复盘
│   └── attribution.md                ⏳ 主题派归因
│
└── discipline/                        ← 🔴 纪律与护栏
    ├── two-book-rule.md              ✅ 两本账分仓铁律（必读）
    ├── common-failures.md            ⏳ 10 大失败模式
    └── self-check.md                 ⏳ 切换风险自检
```

**✅ = Phase 1 已完成（4 个）**
**⏳ = Phase 2 待补（跑 1-2 个主题周期后再写）**

---

## Phase 1 的 4 个核心文件

按阅读顺序：

1. **[two-book-rule](discipline/two-book-rule.md)** —— 🔴 **最先读**。不理解护栏就不要开始。
2. **[00-Overview](00-Overview.md)** —— 体系全景 + DSI 模型一页纸
3. **[dsi-model](identification/dsi-model.md)** —— 灵魂文件，主题派全部决策的轴
4. **[theme-monitoring](monitoring/theme-monitoring.md)** —— 实操工具，每周一次

读完这 4 个文件 ≈ 2 小时。**Phase 1 只做到这一步就够**。

---

## Phase 1 操作启动步骤

### Step 1（本周）：读透 4 个文件 + 建立监控表
- 按上面顺序读
- 在 `data/private/journal/2026/04/` 建一份 `2026-theme-monitor.md`（基于模板）
- 初始化 **3-5 个候选主题**（如 AI 基建 / 半导体国产替代 / 创新药出海 / 机器人 / 黄金链）

### Step 2（未来 4 周）：每周扫一次
- 周末 15 分钟，更新每个主题的 DSI 阶段 + 4 根天线
- **不做任何交易**
- 观察哪个主题在"推进"（阶段往前走）、哪个在"空转"

### Step 3（4 周后）：决定是否进场
- 只进入**阶段 2 尾 / 阶段 3 头**的主题
- 从主题实验田仓位里划出 3-5%（不是满仓）
- 用 ETF 而不是个股
- 进场时在 Trade-Journal 用 **theme 标签** 记录

### Step 4（每笔之后）：用 post-theme-review（外部或待建资料，未随仓库提供）（Phase 2 文件，先用 trade-template 替代）

---

## 核心纪律（全手册提炼 7 条）

1. **运行上限 15%**，历史仓位涨破 20% 必须减回 15% 以下
2. **进入只在 DSI 阶段 2-3**，阶段 4 开始只减不加，阶段 5 退出
3. **工具优先 ETF**，龙头次之，**二线禁止**
4. **硬止损**：单主题 -15% 强制重评，-20% 清仓
5. **绝不**从总纲主组合搬钱入主题实验田
6. **每笔主题交易必须标 `theme` 标签**（Trade-Journal）
7. **3-5 年后用真实数据判断**：胜率 > 50% 保留 / < 50% 关闭

---

## 关于这个手册的诚实声明

这个框架**不是**用来让你"变成主题派"。它是：

- ✅ 给你一个**可验证**的主题派方法论（跑完能判断自己适不适合）
- ✅ 用**硬规则**保护价值派主战场不被侵蚀
- ✅ 满足你的**好奇心**，同时不让好奇心毁掉你的组合

**如果 3-5 年后数据显示**：
- 你在主题派的胜率 > 50% + 收益 > 主组合 → 只能继续保留实验田；是否扩容必须重写投资总纲，不得自动扩大到 30%
- 你在主题派的胜率 < 40% → **关闭实验田**，回归 100% 价值派
- 两者接近 → 继续小仓位跑，但别扩大

**数据说了算，直觉不说话**。

---

## 导航

- 🏠 父目录：[Strategy](../README.md)
- 📚 认知层：[README](../Market-Framework/README.md)
- 📋 价值派体系：[README](../Investment-System/README.md)
- 📝 交易记录：[README](../../docs/journal.md)

#investment/theme #playbook
