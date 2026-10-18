---
title: 单笔交易记录模板
category: template
tags: [trade-journal, template]
aliases: [Trade Template, 交易模板]
related: "[operating-manual](../framework/Investment-System/operating-manual.md), [valuation-models](../framework/Investment-System/decision/valuation-models.md), [value-chain-scorecard](../framework/Investment-System/decision/value-chain-scorecard.md), [cycle-scorecard](../framework/Investment-System/decision/cycle-scorecard.md), [stock-checklist](../framework/Investment-System/decision/stock-checklist.md), [pre-trade](../framework/Investment-System/execution/pre-trade.md), [portfolio-rebalancing](../framework/Investment-System/execution/portfolio-rebalancing.md), [strong-mainline-holding-card](strong-mainline-holding-card.md), [rotation-decision-card](rotation-decision-card.md), [weekly](../framework/Investment-System/review/weekly.md), [mistakes-log](../framework/Investment-System/feedback/mistakes-log.md), [biases](../framework/Investment-System/feedback/biases.md), [rules-evolution](../framework/Investment-System/feedback/rules-evolution.md)"
updated: 2026-08-11
---

# 单笔交易记录模板

> **每一笔买入 / 卖出都创建一个文件**：`data/private/journal/2026/MM/YYYY-MM-DD-TICKER-action.md`
> 例：`2026/04/2026-04-18-NVDA-buy.md`

> **四段结构**对应交易的四个生命周期：Pre-Trade → During-Trade → Post-Trade → Lessons
> Pre-Trade 下单当天完成，After 三段随时间填充。

---

## 使用方法

复制以下所有 `##` 之后的内容到新交易文件里，按段填写。

**重要**：Pre-Trade 段**必须在下单之前或当天写完**，不能事后补编故事。
After 几段可以慢慢来，但 Post-Trade 归因必须在卖出后 7 天内做完。

---

## 元数据（文件开头）

下面是虚构的格式示例，不是实际成交。金额、股数、灯号与日期必须按当时证据填写，不能直接沿用。

```markdown
---
title: 2026-04-18 NVDA Buy
ticker: NVDA
action: buy                 # buy / sell / add / trim / close
date: 2026-04-18
price: 900.50
shares: 50
position_pct: 8             # 占总组合百分比
holding_target: 12-24M      # 预期持有时长
status: open                # open / closed

# style 与 framework_bucket 必填：决定本笔适用哪套规则
style: value                # value | theme；theme 仅用于纯 DSI/叙事实验田
framework_bucket: true_growth # high_dividend | true_growth | contrarian_wrongkill | contrarian_turnaround | theme_dsi | cash
trade_type: main_uptrend      # main_uptrend | catch_up_rebound | commodity_cycle | wrongkill | turnaround | high_dividend | risk_control
stock_class:                  # value_dividend | bank_financial | stable_growth | technology_growth | cyclical | theme | turnaround
valuation_model:
industry_cycle:              # 收缩 | 筑底 | 筑底待核查 | 复苏 | 扩张 | 过热 | 下行 | N/A
setup_id: main_uptrend-v1      # 同类策略的稳定标识，用于累计样本和计算期望
traffic_light: green          # green | yellow | red；来自下单前决策卡
account_light: green          # green | yellow | red
crowding_light: green        # green | yellow | red；数据未核查时逐项写明缺失数据/来源/日期并强制为 yellow
drawdown_state: unverified   # normal | yellow | orange | red | unverified
stress_state: unverified     # green | yellow | red | unverified
rebalance_type:              # strategic | risk | tactical | none
external_cashflow_separated:
discipline_score:            # 0-100；卖出后或周复盘时填写
decision_card:               # 可链接到本笔 pre-trade-decision-card
holding_card:                # 主升浪核心仓卖出/减仓时，链接 strong-mainline-holding-card
rotation_card:               # 调仓时链接 rotation-decision-card
source_sector_state:         # 主升 | 高位分歧 | 退潮确认 | 底部观察 | 反转试错 | 反转确认
target_sector_state:         # 主升 | 高位分歧 | 退潮确认 | 底部观察 | 反转试错 | 反转确认
rotation_stage: none         # none | source_only | probe | confirm | retest | continuation | exit
funding_source:              # pre_day_cash_confirmed_stage | reviewed_source_sale_proceeds | other
pre_day_cash_amount:         # 每个目标单独 confirm / retest / continuation 段均填写本段既有现金金额；否则 N/A
pre_day_cash_as_of:          # 每个目标单独 confirm / retest / continuation 段均填写；否则 N/A
decision_driver:             # 计划内条件 / 临盘行情 / 风控 / 情绪触发 / 低位反弹冲动
emotion_state:                # 冷静 / 焦虑 / 怕踏空 / 想扳回 / 想做T / 不甘心 / 低位安全错觉
rule_trigger:                 # 触发了哪条规则或哪项红线
mainline_enhancement: false  # true 仅表示组合暴露使用增强权限，单票仍不得主动超过8%
natural_drift: false         # true 仅限强主线赢家因上涨超过8%
risk_budget_pct: 0.40        # 绿灯 probe 0.20、确认三段合计0.40；已核查黄灯 probe 0.10、确认三段合计0.20；未核查强制黄灯仅 probe 0.10 且<=2%；红灯0
account_multiplier:
drawdown_multiplier:
crowding_multiplier:
stress_multiplier:
final_risk_budget_pct:       # 基础R × 账户 × 回撤 × 拥挤 × 压力乘数
planned_stop_pct:            # 计划退出幅度
stress_stop_pct:             # 用于仓位计算，覆盖T+1和跳空风险
initial_r_amount:            # 本笔初始风险金额
stress_loss_contribution:    # 核心现金流底仓填写：仓位×压力跌幅，必须≤净资产3%
book: main                  # main（总纲主组合）| experiment（纯主题实验田）
theme_name:                 # 仅 style=theme 时填写，如：ai-infra / semi-cn / gold
dsi_stage:                  # 仅 style=theme 时填写，如：2 / 2-3 / 3

tags: [trade, buy, us-stock, "#value"]    # 价值派用 #value；主题派用 #theme + #theme-{name}
related: "[stock-checklist](../framework/Investment-System/decision/stock-checklist.md)"
---
```

**style 字段用法**：
- `value`：走 [投资框架总纲](../framework/Investment-System/investment-framework.md) + 闸口 0 + 7 闸口
- `theme`：仅限纯 DSI/叙事实验田，走 [dsi-model](../framework/Theme-Playbook/identification/dsi-model.md) + **必须**额外填写 `theme_name` 和 `dsi_stage`
- 有业绩、现金流和分类估值验证的 AI/半导体/机器人龙头，优先标为 `value` + `framework_bucket: true_growth`，不要自动标成 `theme`

**tags 规则**（月末归因必需）：
- 价值派：`#value` + 地区标签（`#us-stock` / `#hk-stock` / `#a-share`）
- 主题派：`#theme` + `#theme-{主题名}`（如 `#theme-ai-infra`）
- 两派都必须有 `#trade` + `#buy` / `#sell`

---

## ① Pre-Trade（下单前 / 当天必填）

### 0. 下单前决策卡（必填）

先填 [下单前决策卡](pre-trade-decision-card.md)，再决定是否下单。

- 交易类型：主升浪核心 / 补涨反弹 / 周期资源 / 错杀 / 困境反转 / 高股息 / 风控卖出
- 四闸口通过数：__ / 4
- 市场拥挤灯号：绿 / 黄 / 红；分数 __ / 8；黄灯来源：已核查黄 / 未核查强制黄
- 决策灯号：绿灯 / 黄灯 / 红灯
- 股票分类 / `valuation_model`：
- 价值链评分卡：`value_chain_trigger` / 触发或不触发理由 / `evidence_cutoff_date` / 截止日后更新触发事件 / `value_chain_classification` / `critical_dependency`（未触发填 `not_required` 及理由）：
- `valuation_impact` / `trade_friction_handoff` / 3、6、12 个月中断情景（触发时）：
- `industry_cycle`（非周期填N/A）：
- 悲观 / 基准 / 乐观三情景是否完成：是 / 否
- `drawdown_state` / `stress_state` / `rebalance_type`：
- 是否触碰组合红线：是 / 否
- 允许最大仓位：__%
- 实际计划仓位：__%
- 基础R/情景风险预算：`0.10R` / `0.20R` / `0.40R` / `0.50R` / `0R` / 核心现金流情景预算；账户/回撤/拥挤/压力乘数：__ / __ / __ / __；最终R：__；压力止损 __%；预算允许仓位 __%
- 是否使用主线增强/自然漂移：否 / 主线增强 / 自然漂移
- 8 行清单是否写完：是 / 否
- 若涉及主升浪核心仓卖出/减仓，强主线持仓卡灯号：绿 / 黄 / 红 / 不适用
- 是否属于调仓：是 / 否；若是，来源和目标是否分别成立：是 / 否；调仓卡：
- 拥挤黄灯：已核查黄将其他合法`probe`从`0.20R`减半至`0.10R`、确认三段合计从`0.40R`减半至`0.20R`，不得主线增强；未核查强制黄仅合法反转试错`0.10R`、名义仓位`<=2%`探针，禁止确认、分批调仓和增强。
- 若为目标单独`confirm` / `retest` / `continuation`，目标是否已反转确认且全部闸口通过：是 / 否；本段现金是否在当前交易日前已持有：是 / 否；本段既有现金金额：__；截至日期：__；来源字段：`N/A` / 适用（同日或正常卖出所得必须等待一个完整收盘复核）
- 红灯处理：组合回撤 / 压力 / 账户 / 无主线 / 行为 / 拥挤红灯时目标股票、权益 ETF、行业 ETF 新增风险为`0R`；仅独立、可验证的来源降风险/退出、偿还融资、降低集中度或已记录货基/逆回购可执行，现金等价物不是目标进入，四闸口或理由不得覆盖。

### Thesis（一段话）
用 5 句话内说清：**我为什么现在买这个标的、这个仓位**。
> 写不清楚 = 没想清楚 = 不该买。

### 决策驱动与心理状态（必填）

- 触发我想交易的直接原因：
- 这是计划内动作，还是临盘冲动：
- 我真正想解决的问题：赚主升浪 / 降风险 / 追回卖飞 / 扳回亏损 / 做T / 搏低位反弹 / 其他
- 当前情绪：冷静 / 焦虑 / 怕踏空 / 恐高 / 想扳回 / 想做T / 不甘心 / 低位安全错觉
- 当前是否是主线高位震荡 / 退潮且无明确新主线：
- 如果是低位反弹，是否有连续 2-3 天强于指数、龙头放量转强、独立逻辑三项证据：
- 如果这笔亏损，我会不会后悔自己没有按系统执行：
- 如果这笔赚钱但违纪，我是否仍愿意给低纪律分：

### Market Context（市场背景）
对照 [市场框架](../framework/Market-Framework/00-Overview.md)：
- 当前市场状态：（复苏 / 扩张 / 过热 / 滞胀 / 衰退 / 泡沫 / 危机）
- 这个状态利好 / 中性 / 不利此标的？
- 引用的框架模块：...（外部或待建资料，未随仓库提供）

### 决策清单（根据 style 选其一）

---

#### 🏛️ 【if style = value】7 闸口清单

对照 [stock-checklist](../framework/Investment-System/decision/stock-checklist.md)：

- [ ] **闸口 0 数据核查与分类**：
  - 数据日期 / 来源：
  - 股票分类：
  - `valuation_model`：
  - `value_chain_trigger` / 触发或不触发理由：
  - `evidence_cutoff_date` / 截止日后是否发生更新触发事件：
  - 触发时的 `value_chain_classification` / `critical_dependency`：
  - 触发时的 `valuation_impact` / `trade_friction_handoff` / 3、6、12 个月中断情景：
  - `industry_cycle`（周期股必填）：
  - 贸易/地缘风险等级：
- [ ] **闸口 1 估值**：
  - 当前主估值指标 / 辅助指标：
  - 3年 / 5年 / 10年历史分位：
  - 悲观 / 基准 / 乐观三情景：
  - 关键预测 / 失效条件：
- [ ] **闸口 2 基本面可验证**：
  - 最近 4 季营收增速趋势：
  - 利润率趋势：
  - 现金流情况：
- [ ] **闸口 3 壁垒真实性**：
  - 壁垒类型（网络 / 规模 / 转换成本 / 专利 / 品牌）：
  - 过去 3 年验证：
  - AI 时代是否仍成立：
- [ ] **闸口 4 竞争格局**：
  - 行业前 5 名 + 份额：
  - 本标的位置：
  - 未来 3 年格局变化预判：
- [ ] **闸口 5 管理层**：
  - 历史 guidance 兑现率：
  - 关键高管稳定性：
  - 资本配置记录：
- [ ] **闸口 6 资产负债表**：
  - 净负债 / EBITDA = __
  - 利息覆盖率 = __
  - 现金 vs 短期到期债务：
- [ ] **闸口 7 退出条件**（四类都要写）：
  - 达到目标：
  - 逻辑证伪：
  - 宏观转向：
  - 止损：

**全 ✓ 才下单。任一 ⚠ 或 ✗ 不买；组合回撤、压力、账户、无主线、行为或拥挤红灯时，目标股票、权益 ETF、行业 ETF 风险为0，只可独立降风险、退出、偿还、降低集中度或记录后配置真实现金等价物，绝不以理由或四闸口重开目标风险。**

---

#### 🎯 【if style = theme】DSI 进入清单

对照 [dsi-model](../framework/Theme-Playbook/identification/dsi-model.md)：

- [ ] **DSI 阶段定位**：当前阶段 = ___（必须是 2 尾 / 3 头才进入）
  - 判断依据（3 句话）：
- [ ] **4 根天线评分**：
  - 🌐 政策原文：✅ / ⚠️ / ✗，说明：
  - 🏭 产业链数据（龙头 Guidance / 订单）：✅ / ⚠️ / ✗，说明：
  - 📊 估值分位（行业指数 PE/PS 10 年分位）：__%（要求 < 60%）
  - 📈 领涨标的（龙头涨幅 / 二线跟涨情况）：✅ / ⚠️ / ✗，说明：
  - **亮数 ≥ 3/4 才进入**
- [ ] **工具选择**：ETF（首选）/ 龙头个股（若选，7 闸口必须全过）/ 二线（🔴 禁止）
- [ ] **阶段 5 已出现？** [ ] 无 / [ ] 有 → 🔴 不进
  - PPT 公司涨停？卖方一致看多？基金密集发行？
- [ ] **退出条件（必写）**：
  - 估值分位 > 85% 退出价 / 区间：
  - 阶段 5 信号 ≥ 2 个 → 72h 内减仓 50%
  - 止损：主题仓位 -15% 重评 / -20% 清仓
  - 时间止损：持有超 __ 月仍未到阶段 4 则退

**铁律**：DSI ≥ 4、亮数 < 3、估值 > 70% 任一 → 不进。

---

### 🔴 Position Sizing（仓位，总纲硬约束检查）

- **本笔 style**：value / theme
- **总纲配置桶**：high_dividend / true_growth / contrarian_wrongkill / contrarian_turnaround / theme_dsi / cash
- **目标仓位**：__% 组合
- **本次建仓**：__%（是否分批？剩余条件？）
- **组合状态**：`drawdown_state` __；`stress_state` __；`rebalance_type` __
- **风险乘数**：账户 __ × 回撤 __ × 拥挤 __ × 压力 __ = __

#### 若 style = value
- [ ] 普通单只主动配置≤8%，核心现金流例外≤15%：✓ / ✗
- [ ] 是否具备主线增强权限：是 / 否
- [ ] 单产业链合计：__%（常态25% / 增强30% / 漂移硬上限35%）
- [ ] 同行业合计：__%（常态20% / 增强25% / 漂移硬上限30%）
- [ ] 同一盈利驱动因子合计：__%（常态30% / 绝对硬上限35%）
- [ ] 当前交易权限仓位上限：__%
- [ ] 波段/主题/反转风险预算允许仓位：__%；最终取类型、组合余额、最终R预算、当前交易权限四者最小值
- [ ] 核心现金流情景允许仓位：__%；用3% / 不低于20%的压力跌幅计算，再与类型、组合余额、当前交易权限取最小值
- [ ] 若为贸易/地缘中风险，单票≤6%；高风险≤5%；极高风险≤3%

#### 若 style = theme（🔴 硬约束，参见 [two-book-rule](../framework/Theme-Playbook/discipline/two-book-rule.md)）
- [ ] 纯主题实验田当前仓位：__%（运行上限 15%，历史绝对红线 20%）
- [ ] 本笔加仓后：__%（新增后必须 ≤ 15%）
- [ ] 本笔资金来源：外部新钱 / 主题池卖出 / **🔴 主组合搬钱（绝对禁止）**
- [ ] 7 天冷静期已走完？（是 / 否）
- [ ] 同一主题历史累计建仓：__%（单主题上限 10%）

### Emotional Check（情绪自查）
- 我现在是不是 FOMO？（别人都在买 / 最近涨太多追高）
- 我是不是被新闻 / 大 V 推销？
- 我是不是在"赌一把"？
- 如果这笔明天跌 20%，我会 panic 还是 calm？

---

## ② During-Trade（持仓中，每月至少回看一次）

### 第 1 次月度检查（YYYY-MM-DD）
- 当前价格：__
- 浮动盈亏：__%
- Thesis 是否仍成立？✓ / ⚠ / ✗
- 关键变化（财报 / 新闻 / 行业）：
- 是否需要调整仓位？为什么 / 为什么不？
- 持有期最大有利波动 MFE：__%
- 持有期最大不利波动 MAE：__%

### 第 2 次月度检查（YYYY-MM-DD）
（同上）

### 第 3 次...
（同上）

---

## ③ Post-Trade（卖出后 7 天内必填）

### 交易结果
- 买入日期 / 价格：
- 卖出日期 / 价格：
- 实际持有时长：vs 预期：
- 最终 P&L：$__（__%）
- 初始风险 R：$__；最终结果：__R
- 持有期 MFE：__R；MAE：__R

### Alpha 归因分解

| 来源 | 贡献 P&L | 备注 |
|---|---|---|
| **β（市场）** | | 同期 S&P 500 / 行业指数 / 大盘收益 |
| **行业 α** | | 行业指数 − 大盘 |
| **选股 α** | | 本标的 − 行业指数 |
| **择时 α** | | 实际买卖点 vs 同期持有 |
| **合计** | | 必须等于实际 P&L |

**这是最核心的归因**：帮你分清"赚到的是什么钱"。

### 卖出原因
- 四类退出条件哪个触发？
- 是原计划的退出，还是临时改主意？
- 如果临时改主意，是因为信息更新了（合理）还是情绪变了（危险）？

---

## ④ Lessons（卖出后或持仓 6 个月做一次）

### 这笔交易的成功之处
- 哪些判断被市场证实了？
- 哪些规则执行得好？

### 这笔交易的失误
- 哪个闸口事后看应该拦住我 / 应该不该拦住我？
- 有没有决策偏差？（FOMO / 锚定 / 损失厌恶 / 确认偏差 / ...）
- 如果重来一次，我会怎么做？

### 规则更新建议
- 新规则（待加入 [rules-evolution](../framework/Investment-System/feedback/rules-evolution.md)）：
- 应该修改的规则：
- 应该删除 / 放宽的规则：

### 偏差清单更新
本次暴露的偏差（加入 [biases](../framework/Investment-System/feedback/biases.md)）：
- [ ] FOMO
- [ ] 锚定
- [ ] 损失厌恶
- [ ] 确认偏差
- [ ] 过度自信
- [ ] 从众
- [ ] 低位安全错觉
- [ ] 其他：

---

## 示例（填充后的一段参考）

```markdown
Thesis: 示例公司订单、利润与经营现金流同步改善，竞争优势仍可核查。
valuation_model: technology_growth；已核查当前指标和历史分位，并完成悲观、基准、乐观三情景。
仓位由类型上限、组合余额、乘数调整后的最终R预算和当前交易权限共同决定，按计划分批执行。

[x] 闸口 1：基准情景估值合理；悲观情景显示安全边际不足时，等待价格或盈利改善，不用行业平均PE替代个股结论。
...
```

---

## 元规则

- **诚实 > 完美**：Pre-Trade 段填不满 = 这笔不该做。
- **时间戳重要**：事后编故事 = 毁掉反馈数据。
- **连续 10 笔交易**之后，AI 可以开始识别你的模式（哪类 thesis 容易错、哪个闸口常被绕过、哪个情绪常出现）。
- **一年后回看**：这些文件会变成你最有价值的个人财富数据库。

---

## 导航

- 🏠 交易日志主页：[README](../README.md)
- 📋 选股清单：[stock-checklist](../framework/Investment-System/decision/stock-checklist.md)
- 🔁 周复盘：[weekly](../framework/Investment-System/review/weekly.md)

#trade-journal #template
