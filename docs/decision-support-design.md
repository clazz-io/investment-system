# 决策支持系统设计（宏观 · 政策 · 行业 · 价格）

> 配套文档：[设计审查与缺口登记](design-review.md)、[Web 端设计](web-design.md)。
> 本文设计的是账本之上的一层“世界状态 + 推演”能力：把
> [Market-Framework](../framework/Market-Framework/00-Overview.md)、
> [板块状态协议](../framework/Investment-System/decision/regime-triggers.md)、
> [DSI 模型](../framework/Theme-Playbook/identification/dsi-model.md)
> 从 Markdown 规则变成可计算、可复核、可回放的状态机。
>
> 本文不构成投资建议，也不承诺预测精度。它设计的是“如何把假设、证据、传导和证伪条件
> 写清楚”，而不是“如何算出明天的价格”。

## 0. 摘要

### 0.0 当前实现状态（2026-10-25）

本设计文档包含目标架构，但仓库当前已经落地了 **P0 板块状态机** 和 **P1 宏观基座**：

| 能力 | 当前状态 | 代码/配置 |
|---|---|---|
| 中国宏观、美国国债/美元/信用、大宗商品序列 | 已实现注册表与点时导入 | `config/macro-indicators-v1.json`、`macro_models.py`、`macro_data.py` |
| 变换、特征、合成指标 | 已实现并保留状态、缺失、输入哈希 | `macro_features.py`、`config/macro-rules-v1.json` |
| 中国宏观、全球利率、A 股/美股机制状态 | 已实现规则化状态输出；A 股与美股输入路径分开 | `macro_states.py` |
| 政策事件、传导边、情景 | 已实现证据分层和只读情景；传导仍需经验验证 | `macro_transmission.py`、`config/macro-transmission-v1.json` |
| 行业/公司上下文、贸易摩擦暴露 | 已实现证据桥接和风险上限提示 | `micro_context.py` |
| 宏观读模型与 Web/CLI | 已实现只读接口 | `app/queries/macro.py`、`cli.py`、`web/app.py` |
| 点时回放与样本外规则质量 | 已实现；不输出收益证明 | `macro_evaluation.py` |
| ETF 流量、完整价格隐含、概率校准、宏观驾驶舱写入口 | 未实现 | 后续 P2–P4 |

因此，本文中的目标 SQL、UI 线框和 P2–P4 路线仍是设计，不代表已经存在同名表或自动化能力。当前实现以 schema v5 和测试覆盖的 Python 接口为准。

### 0.1 一句话定位

**一个把宏观、政策、行业和价格推演成“条件情景 + 证据卡 + 价格区间”的决策支持层；
它输出状态、路径、概率/置信度和证伪条件，不输出单点预测，也不自动下单。**

### 0.2 与现有系统的关系

```text
现有：账本 → 风控 → 冻结决策 → 四轨对照 → 评分 → 规则实验
新增：世界状态 → 推演 → 证据卡 → 情景卡 → 持仓复核 → 判断登记
连接：推演结果以 decision_snapshots 的证据形式进入冻结/评分/回放
```

- 账本、风控、冻结、评分、回放的语义不变。
- 新增的分析层不直接改仓位，只提供证据、状态、情景和复核问题。
- 所有推演结果带 `as_of`、`known_at`、`model_version`、`inputs_hash`、`weights_version`，可回放。

| 你关心的问题 | 对应设计 |
|---|---|
| 行情方向 | 5.2 行情方向、5.6 情景传播、6.1 周报 |
| 政策方向 | 4.5 政策事件、5.3 反应函数、5.7 贡献分解 |
| 行业方向 | 4.7 板块分类、5.4 板块状态机、4.6 ETF 流量 |
| 价格 | 5.5 价格推演、4.9 价格隐含、6.2 情景卡 |
| 指标叠加与权重 | 4.4 晴雨表、5.7 贡献分解、7.3 权重稳定性 |

### 0.3 不做什么

- 不做单点预测（“三个月后指数 3,800 点”）。
- 不做没有校准样本的精确概率（“65% 概率”）。
- 不做自动下单、自动调仓、自动批准。
- 不做 Bloomberg 终端式的全市场覆盖。
- 不让 LLM 直接生成权重和最终结论。
- 不把政策公告当成政策效果。
- 不用一套 PE 估所有行业。

## 1. 问题定义

### 1.1 从“记录”到“推演”

现有系统回答“我做了什么、是否符合纪律、结果如何”。新层要回答：

1. **现在是什么状态？** 增长、通胀、流动性、风险偏好；政策偏松/偏紧；行业在哪个阶段。
2. **可能往哪走？** 哪几条路径自洽，触发条件是什么，概率/置信度多少。
3. **对价格意味着什么？** 不是目标价，而是区间和“当前价格隐含了什么”。
4. **什么情况下我错了？** 证伪条件、路标、复核日期。
5. **对持仓意味着什么？** 哪些 thesis 被支持、哪些被矛盾、哪些证据过期。

### 1.2 四种推导

| 类型 | 输入 | 输出 | 可验证性 |
|---|---|---|---|
| **聚合** | 多个指标、流量、事件 | 晴雨表、扩散指数、贡献分解 | 权重可审计、可回放 |
| **分类** | 聚合值、阈值、连续确认 | 宏观象限、板块六状态、政策立场 | 规则可单测、状态可回放 |
| **传导** | 图结构、冲击、时滞、弹性 | 路径、受影响节点、价格区间 | 路径可解释、区间可评估 |
| **决策** | 状态、情景、持仓 | 权限、候选排序、复核队列 | 决策影响可追踪 |

这四层不要混成一个总分。**状态用规则，排序用评分，解释用叙事。**

### 1.3 三层架构

| 层 | 内容 | 能否覆盖下层 | 例子 |
|---|---|---|---|
| **硬规则** | 账户红线、仓位上限、板块状态谓词、退潮/反转确认 | 不能 | 红灯禁止新增权益风险 |
| **软评分** | 晴雨表、五维分数、ETF 流量、政策催化 | 只能调整置信度/排序 | 流动性 -0.4、增长 +0.2 |
| **叙事** | 政策解读、情景故事、LLM 摘要 | 只能解释，不能改状态 | “这次不一样” |

**软评分不能推翻硬规则，叙事不能推翻软评分。** 这条守住了，系统才不会变成“AI 说什么就是什么”。

### 1.4 三个时钟

| 时钟 | 跨度 | 数据频率 | 复核节奏 | 不能做什么 |
|---|---|---|---|---|
| 宏观/政策 | 1–6 个月 | 月/季/事件 | 月度 | 不用日线波动改宏观判断 |
| 行业 | 1–8 周 | 周/日 | 周度 | 不用单日涨跌确认板块状态 |
| 价格/交易 | 日–周 | 日/盘中 | 每日 | 不用宏观观点替代止损 |
| 持仓 thesis | 1–12 个月 | 周/月 | 周/月 | 不用成本价改变 thesis |

### 1.5 设计原则

1. **证据先于推演。** 没有来源、日期、`known_at` 的数据，不进入推演。
2. **状态先于评分。** 先判断“在哪个状态”，再谈“打多少分”。
3. **硬规则先于软评分。** 红灯不被加权分数覆盖。
4. **权重是假设。** 每个权重集有版本、有假设、有评估，不静默调整。
5. **缺失是状态。** 缺数据就 `incomplete`，不静默重分配权重。
6. **as-of 而非修订后。** 只用当时已知的数据回放。
7. **可拆解。** 每个结论能显示输入、权重、贡献、缺失和证伪条件。
8. **分开时钟。** 宏观、行业、价格、持仓各有自己的 horizon。
9. **没有校准就不给精确概率。** 用低/中/高或区间。
10. **人工确认政策与叙事。** LLM 可以做抽取和摘要，不能做最终判断。

## 2. 总体架构

```text
┌──────────────────────────────────────────────────────────────────┐
│ 数据源：官方统计 / 央行 / 交易所 / 商品 / ETF / 政策文件 / 人工录入 │
└───────────────────────────────┬──────────────────────────────────┘
                                │ 采集、校验、vintage、来源
┌───────────────────────────────▼──────────────────────────────────┐
│ 分析数据层  analysis_*                                            │
│  series / observations / releases / transforms / features         │
│  composites / policy_events / etf_flows / sector_states           │
│  instrument_exposures / price_implied / inference_runs / calls    │
└───────────────────────────────┬──────────────────────────────────┘
                                │ 只读查询 + 规则/权重
┌───────────────────────────────▼──────────────────────────────────┐
│ 推演引擎                                                          │
│  聚合（晴雨表） → 分类（状态机） → 传导（情景图） → 价格（区间）    │
└───────────────────────────────┬──────────────────────────────────┘
                                │ 证据卡 / 情景卡 / 判断
┌───────────────────────────────▼──────────────────────────────────┐
│ 决策接口                                                          │
│  decision_snapshots（market/sector/theme/policy 证据）             │
│  prepare_decision_context → freeze → score → replay               │
└───────────────────────────────┬──────────────────────────────────┘
                                │ 只读 DTO
┌───────────────────────────────▼──────────────────────────────────┐
│ UI：宏观驾驶舱 / 板块板 / 政策台 / 情景实验室 / 持仓复核 / 回放     │
└──────────────────────────────────────────────────────────────────┘
```

## 3. 领域模型

### 3.1 核心对象

| 对象 | 含义 | 关键字段 | 生命周期 |
|---|---|---|---|
| **Series** | 一条可观测的时间序列 | 频率、单位、来源、季调、发布滞后 | 长期 |
| **Observation** | 某期的值，带修订 | period、value、published_at、known_at、revision | 追加，不覆盖 |
| **Release** | 发布事件 | 计划时间、实际时间、重要性、预期/实际 | 一次性 |
| **Transform** | 序列变换 | yoy、mom、z-score、percentile、spread | 版本化 |
| **Feature** | 某 as-of 的特征值 | value、z、percentile、direction、sample_size | 可重算 |
| **Composite** | 晴雨表/合成指标 | 组件、权重、缺失策略 | 版本化 |
| **Policy Event** | 政策事件 | 发布者、方向、力度、范围、阶段 | 事件驱动 |
| **Sector State** | 板块状态 | 五维分数、六状态、连续确认 | 每日 |
| **Inference Run** | 一次推演记录 | 输入、输出、贡献、缺失、版本 | 不可变 |
| **Call** | 可证伪的判断 | 主张、方向、horizon、置信度、证伪条件 | 开→评→结 |
| **Scenario** | 条件情景 | 触发、假设、观点、路标、证伪 | 版本化 |
| **Weight Set** | 权重集 | 权重、约束、版本、状态 | 版本化 |
| **Exposure** | 持仓的因子暴露 | 因子、暴露值、单位、来源 | 定期更新 |

### 3.2 状态机

三套状态机，规则不同，不要混：

**宏观象限**（月度）：

```text
增长↑/↓ × 通胀↑/↓ × 流动性宽/紧 × 风险偏好 on/off
  → 复苏 / 过热 / 滞胀 / 衰退 / 泡沫 / 危机
```

**板块状态**（每日收盘，直接实现
[regime-triggers.md](../framework/Investment-System/decision/regime-triggers.md)）：

| token | 中文 | 含义 |
|---|---|---|
| `main_uptrend` | 主升 | 上升阶段，可持有/按权限加仓 |
| `high_divergence` | 高位分歧 | 停止追高，管理机动仓 |
| `retreat_confirmed` | 退潮确认 | 减弱票/补涨/主题/机动仓 |
| `bottom_watch` | 底部观察 | 只研究，不建观察底仓 |
| `reversal_trial` | 反转试错 | 仅 0.20R，名义仓位 ≤2% |
| `reversal_confirmed` | 反转确认 | 可按普通 0.40R 分批，不自动获得增强 |

```text
main_uptrend / high_divergence / retreat_confirmed /
bottom_watch / reversal_trial / reversal_confirmed
```

**主题阶段**（周度，直接实现
[DSI 模型](../framework/Theme-Playbook/identification/dsi-model.md)）：

```text
阶段 1 政策/事件 → 2 首批验证 → 3 扩散 → 4 共识 → 5 泡沫 → 6-7 崩塌
```

三套状态机的共同要求：

- 输入必须有 `as_of`、`known_at`、来源。
- 连续确认次数、降级规则、缺失数据冻结必须显式。
- 状态变化必须写证据卡，不能只写“变了”。
- 同一 as-of 只能输出一个状态，禁止并列标签。

### 3.3 证据卡

每张证据卡是一个不可变记录，至少包含：

```json
{
  "card_id": "card_01J...",
  "as_of": "2026-10-18",
  "known_at": "2026-10-18T16:00:00+08:00",
  "subject_type": "sector",
  "subject_id": "semiconductor",
  "signal_type": "sector_state",
  "state": "main_uptrend",
  "state_label": "主升",
  "previous_state": "high_divergence",
  "consecutive_closes": 3,
  "scores": {
    "relative_strength": 2,
    "breadth": 2,
    "leadership": 2,
    "flows": 1,
    "fundamentals": 2
  },
  "evidence": [
    {"dimension": "relative_strength", "value": "+5.2%", "window": "20d", "source": "market_prices", "known_at": "..."},
    {"dimension": "breadth", "value": "68%", "window": "20d", "source": "market_prices", "known_at": "..."}
  ],
  "missing": [],
  "inputs_hash": "sha256:...",
  "model_version": "sector-state-v1",
  "invalidation": ["相对强弱 20 日转负", "龙头批量破位"]
}
```

### 3.4 情景卡

```json
{
  "scenario_id": "sc_01J...",
  "name": "流动性收紧 + 增长放缓",
  "as_of": "2026-10-18",
  "horizon": "3m",
  "confidence": "medium",
  "triggers": ["US10Y > 4.5%", "DXY > 108", "HY OAS > 500bp", "China PMI < 49"],
  "assumptions": ["Fed 不降息", "中国财政前置但信用未起"],
  "views": {
    "market": {"direction": "risk_off", "index_range": "-8%~-15%"},
    "policy": {"stance": "hawkish_hold", "instruments": ["no_cut", "qt"]},
    "industry": {"favored": ["defensive", "dividend"], "avoid": ["cyclical", "high_beta"]},
    "price": {"copper": "7500-8500", "oil": "70-85", "gold": "2300-2600"}
  },
  "signposts": ["HY OAS", "DXY", "China credit impulse", "earnings revisions"],
  "invalidation": ["US10Y < 3.8%", "HY OAS < 350bp"],
  "created_by": "local",
  "inputs_hash": "sha256:..."
}
```

### 3.5 推理运行

每次推演都写一条 `inference_run`，记录：

- `kind`：macro_state / sector_state / policy_stance / scenario / price_implied。
- `as_of`、`known_at`。
- `model_version`、`weights_version`。
- `inputs_json`：序列、特征、事件、来源。
- `outputs_json`：状态、分数、区间、置信度。
- `contributions_json`：每个组件的权重 × 标准化值 = 贡献。
- `missing_json`：缺什么、影响哪个结论。
- `confidence`：低/中/高，或有校准的概率。

### 3.6 权重集

```json
{
  "weight_set_id": "ws_macro_v1",
  "scope": "macro_state",
  "weights": {
    "growth": "0.25",
    "inflation": "0.20",
    "liquidity": "0.30",
    "risk_appetite": "0.25"
  },
  "constraints": {
    "sum": "1",
    "max_single": "0.40",
    "min_single": "0.05",
    "policy_cap": "0.15",
    "flow_cap": "0.15"
  },
  "version": "2026-10",
  "status": "active",
  "note": "框架权重 + 等权混合；每月只评估，不自动调整"
}
```

### 3.7 判断登记

每个可证伪的判断都登记为 `call`：

```text
主张：未来 3 个月 A 股风险偏好下行
方向：down
horizon：3m
置信度：medium
证据：HY OAS、DXY、盈利修正、北向/ETF 流量
证伪：US10Y < 3.8% 且 HY OAS < 350bp
复核日：2027-01-18
决策影响：降低高 beta 仓位、暂停周期加仓
结果：hit / miss / void
```

## 4. 数据层

### 4.1 序列与 vintage

**最重要的规则：观测值追加写，不覆盖。**

| 字段 | 含义 |
|---|---|
| `series_id` | 稳定 ID，例如 `US_10Y`、`CN_PMI_MFG` |
| `scope_type` / `scope_id` | region / sector / symbol / market / commodity |
| `category` | growth / inflation / liquidity / policy / commodity / market / flow |
| `frequency` | D / W / M / Q |
| `unit` | %, bp, index, CNY, USD/ton |
| `seasonal_adjustment` | SA / NSA / NA |
| `source` / `source_url` / `license` | 来源与许可 |
| `publication_lag_days` | 发布滞后 |
| `revision_policy` | none / occasional / regular |

观测值：

| 字段 | 含义 |
|---|---|
| `period_end` | 数据期 |
| `revision` | 修订号，0 为初值 |
| `value` | 值，字符串存 Decimal |
| `published_at` | 官方发布时间 |
| `known_at` | 系统可获取时间 |
| `status` | verified / unverified / missing |

**as-of 查询**：只取 `known_at <= as_of` 的记录，按 `period_end, revision` 取每期最新修订；
不能拿今天修订后的值回放昨天的判断。

```python
def latest_known(conn, series_id: str, as_of: str):
    rows = conn.execute(
        """SELECT period_end, revision, value, known_at
           FROM analysis_observations
           WHERE series_id = ? AND known_at <= ?
           ORDER BY period_end, revision""",
        (series_id, as_of),
    )
    latest = {}
    for row in rows:
        latest[row["period_end"]] = row   # 后到的修订覆盖前值，但必须 known_at <= as_of
    return [latest[key] for key in sorted(latest)]
```

仓库实现还额外要求 `source_record_id`、`source_name`、内容哈希和验证状态；同一来源记录重复导入必须幂等，内容变化必须拒绝。日期型 `as_of` 按 UTC 当日结束处理，避免把当天晚些时候已知的数据误判为不可见。


### 4.2 发布日历

- `scheduled_at`、`actual_at`、`importance`、`consensus`、`actual`、`surprise`。
- 用途：数据健康、事件风险、政策推演的时间窗口。
- 没有 consensus 时，`surprise` 标 `unknown`，不编造。

### 4.3 变换与特征

允许的变换（每个都有版本和窗口）：

- `level`：原值。
- `yoy` / `mom` / `qoq`：同比/环比。
- `zscore`：滚动窗口标准化。
- `percentile`：滚动窗口分位。
- `spread`：两条序列之差，例如 10Y-2Y。
- `ratio`：两条序列之比，例如 copper/gold。
- `real`：名义利率 - 通胀预期。
- `diffusion`：一组序列中改善的比例。

特征快照必须记录：`window`、`sample_size`、`inputs_hash`、`known_at`、`status`。
缺失或样本不足时，`status=missing/unverified`，不返回 0。

### 4.4 晴雨表

晴雨表是“聚合”层，不是“预测”层。三类方法：

| 方法 | 公式 | 优点 | 缺点 |
|---|---|---|---|
| 加权 z-score | `Σ w_i * z_i` | 可解释、可分解 | 对权重敏感 |
| 扩散指数 | `改善数 / 总数` | 稳健、抗异常值 | 丢失幅度信息 |
| 排序合成 | `Σ w_i * rank_i` | 抗分布假设 | 粒度粗 |

默认：**等权 + 扩散/ z-score 混合**，显示每个组件的贡献。
缺失策略默认 `fail`：任一关键组件缺失 → `incomplete`，不静默重分配权重。
如果允许 `renormalize`，必须在 `inference_run.missing_json` 里记录“重分配了哪些权重”。

当前全球利率综合指标的计算版本为 2。每个非零权重分量先按观察日期对齐原始输入，再在查询时已知且已核验的共同日期上计算总体均值、标准差和当期 z 分数，最后按配置权重求和。窗口包括当期及此前全部可见共同日期。样本不足两期、方差为零或目标期缺失时，按该指标既定的缺失策略处理；输出保存采样日期、各分量的分数、贡献及缺口。已冻结的版本 1 保留原数值和版本。月、季、年增幅按指标频率定位日历基期，缺少目标基期时输出对应期间的缺口。

### 4.5 政策事件

政策不是连续序列，是事件。字段见 3.1 与 DDL。

关键枚举：

- `category`：monetary / fiscal / industrial / trade / regulatory。
- `direction`：supportive / restrictive / neutral / unclear。
- `stage`：announcement / consultation / decision / implementation / effect。
- `surprise`：expected / unexpected / unknown。

评分规则：

- `announcement` 最多 1 分（催化存在，但未落地）。
- `decision` / `implementation` 可以到 1–2 分，取决于是否有订单/价格/盈利数据验证。
- `effect` 必须有数据确认，才能给 2 分。
- 同一政策不重复计权；有传闻和正式文件时，只认正式文件。
- `decay_days` 到期后，事件不再计入，但保留审计。

### 4.6 ETF 流量

**先分清两种数据：**

| 类型 | 来源 | 含义 | 用法 |
|---|---|---|---|
| **真申赎** | 基金公司/交易所申赎清单 | 份额变化 × NAV | 可作为资金流输入 |
| **行情估算** | 行情商按成交方向估算 | 大单净额等 | 只能作为情绪参考，不叫“资金流入” |

字段：

- `shares`、`nav`、`close`、`aum`。
- `net_flow = Δshares × NAV`。
- `flow_ratio = net_flow / AUM`。
- `z = (flow_ratio - mean) / std`，窗口 20/60 日。
- `method`：primary / estimated。
- `status`：verified / unverified / missing。

陷阱：

- 新发 ETF 的初始 AUM 不是二级市场买入。
- 份额拆分、分红、基金合并会扭曲流量。
- ETF-of-ETF 会重复计算。
- 做市商库存、套利流不一定代表方向性观点。
- 数据延迟和披露口径变化。

用法：作为板块“资金与成交”维度的一个输入，权重上限建议 1/3；
流量是确认，不是起因。

### 4.7 板块与分类

- `analysis_sectors`：板块元数据，支持父子层级。
- `analysis_sector_members`：板块 → 标的，带 `valid_from/valid_to`，避免用未来成分回放。
- 基准指数必须固定，不能为了分数好看临时换基准。
- 板块成员和基准必须先写入 `instruments`（symbol、exchange、name），否则 `market_prices`
  和 `analysis_sector_members` 的外键不满足；可以在板块导入时自动补齐。
- ETF 也可以作为板块成员；但要在 `instrument_classifications.asset_type` 里标清楚。
- 宽度和龙头结构需要板块成员的完整价格覆盖；覆盖不足时把缺失标的写入 `missing_json`，
  状态不得升级为主升/反转确认。

### 4.8 持仓暴露

`analysis_instrument_exposures` 的因子示例：

| 因子 | 单位 | 来源 | 说明 |
|---|---|---|---|
| `growth_beta` | beta | 回归/人工 | 对增长意外的敏感度 |
| `inflation_beta` | beta | 回归/人工 | 对通胀意外的敏感度 |
| `rate_beta` | beta | 回归/人工 | 对利率的敏感度 |
| `usd_beta` | beta | 回归/人工 | 对美元的敏感度 |
| `commodity_beta` | beta | 回归/人工 | 对商品价格的敏感度 |
| `china_revenue_pct` | % | 年报/人工 | 中国收入占比 |
| `export_revenue_pct` | % | 年报/人工 | 出口收入占比 |
| `policy_support` | 0/1/2 | 人工 | 政策支持程度 |

第一版**人工标注**，不要假装自动。每个暴露带 `confidence` 和 `source`；
没有数据就标 `unverified`，不填 0。

### 4.9 价格隐含

`analysis_price_implied` 的核心不是“目标价”，而是“当前价格隐含了什么”。

股票：

```text
price = EPS × PE
implied_pe = price / EPS
implied_growth = 使 price = EPS × (1+g)^n × exit_pe / (1+r)^n 的 g
```

商品：

```text
price = 边际成本 × (1 + 稀缺溢价)
implied_premium = price / 边际成本 - 1
```

宏观价格：

```text
CPI/PPI nowcast = 环比动能 + 基数效应 + 领先指标
```

输出：`implied_json` + `model_id` + `inputs_hash` + `known_at`。
模型必须按分类选择，不能用一套 PE 估所有行业。

## 5. 推演引擎

### 5.1 宏观状态

**输入**：

- 增长：PMI、ISM、OECD CLI、韩国出口、铜价、工业增加值。
- 通胀：CPI、PPI、PCE、油价、CRB、工资。
- 流动性：US 10Y 实际利率、DXY、Fed 资产负债表、HY OAS、中国 DR007、M1、社融。
- 风险偏好：VIX、MOVE、HY OAS、USDJPY、EM 流量、A 股成交/宽度。

**输出**：

- 四维状态：增长↑/↓、通胀↑/↓、流动性宽/紧、风险偏好 on/off。
- 三大曲线：10Y-2Y、HY OAS、美元流动性。
- 宏观象限：复苏/过热/滞胀/衰退/泡沫/危机。
- 置信度：低/中/高。
- 证据：每个维度的组件、权重、贡献、缺失。

**规则**（示例，参数需校准）：

```text
if growth < 0 and inflation < 0 and liquidity < 0:
    state = "衰退/收紧"  → 防御
elif growth > 0 and inflation > 0 and liquidity < 0:
    state = "过热"      → 商品/价值
elif growth > 0 and inflation < 0 and liquidity > 0:
    state = "复苏"      → 风险资产
elif growth < 0 and inflation > 0:
    state = "滞胀"      → 黄金/现金
```

### 5.2 行情方向

行情方向不是“看多/看空”，而是“在当前状态和情景下，风险资产的上行/下行路径与区间”。

**输入**：

- 宏观四维 + 三大曲线（5.1）。
- 估值：指数 PE/PB 分位、ERP、股债性价比。
- 盈利：EPS 修正广度、工业利润、PMI 新订单。
- 资金：成交额、融资余额、北向/ETF 流量、新发基金。
- 情绪：VIX/MOVE、涨跌家数、涨停/跌停、拥挤度。

**输出**：

- `risk_posture`：`risk_on` / `neutral` / `risk_off` / `unknown`。
- `direction_bias`：`up` / `down` / `range` / `unknown`。
- `index_range`：EPS 区间 × PE 区间，给出 low / mid / high。
- `path`：base / bull / bear + 触发条件 + 路标。
- `confidence`：低 / 中 / 高。

**规则**（示例，需校准）：

| 状态 | 行情倾向 | 含义 |
|---|---|---|
| 流动性收紧 + 盈利下修 | `risk_off` | 反弹是减仓窗口，不是反转 |
| 流动性宽松 + 盈利企稳 | `risk_on` | 回调是加仓窗口 |
| 流动性宽松 + 盈利未起 | `range` | 结构性行情，指数空间有限 |
| 流动性收紧 + 盈利仍强 | `range` / `up` | 盈利对抗估值，波动加大 |
| 信用利差飙升 + 美元荒 | `risk_off` | 现金/美债优先 |

**价格映射**：

```text
index_low  = EPS_bear × PE_bear
index_mid  = EPS_base × PE_base
index_high = EPS_bull × PE_bull
```

不给单点；给出区间和“当前价格隐含的 EPS/PE”。

**证伪**：信用利差、DXY、盈利修正、成交量、宽度。任一反向，降置信度或切换情景。

### 5.3 政策方向

政策推演分三部分：

**A. 反应函数**（规则表；以下是模板，阈值、工具和时滞需按国家/时期校准，不能直接当预测）：

| 区域 | 条件 | 倾向 | 工具 | 时滞 |
|---|---|---|---|---|
| US | 核心通胀 > 3% 且失业率 < 4.2% | 鹰派维持/加息 | 利率、QT、指引 | 1–3M |
| US | 失业率 > 4.5% 且通胀 < 2.5% | 鸽派 | 降息、停止 QT | 1–3M |
| CN | 增长 < 潜在且信用收缩 | 宽松 | 降准、降息、信贷 | 1–3M |
| CN | 汇率贬值压力 + 资本外流 | 约束宽松 | 数量工具、宏观审慎 | 即时 |
| CN | 产业升级 + 外部限制 | 产业政策加码 | 补贴、采购、税收 | 3–12M |

**B. 政策日历**：FOMC、政治局会议、中央经济工作会议、两会、国常会、发改委/工信部发布会。

**C. 政策事件**：公告、征求意见、决定、执行、见效五阶段。

输出：

```json
{
  "region": "CN",
  "stance": "easing_biased",
  "instruments": ["RRR_cut", "credit_support"],
  "timing": "next 1-2 months",
  "confidence": "medium",
  "constraints": ["FX", "bank NIM"],
  "invalidation": ["CPI > 3%", "CNY depreciation > 5%"],
  "affected_sectors": ["infrastructure", "banks", "property_chain"]
}
```

### 5.4 行业方向

**A. 板块状态机**（直接实现协议）：

- 五维：相对强弱、宽度、龙头结构、资金与成交、基本面与催化。
- 每维 0/1/2 分。
- 六状态 + 连续确认 + 降级规则。
- 关键数据缺失时，不能确认主升/反转确认；只能底部观察或合法的反转试错。

**B. 基本面 nowcast**：

- 订单、库存、价格、产能利用率、出口、资本开支。
- 用 `analysis_series` 存，`scope_type=sector`。
- 缺失时 `incomplete`，不填 0。

**C. 产业链利润迁移**：

```text
上游 → 中游 → 下游：谁在拿利润？
量增 / 价升 / 成本下降 / 政策补贴
```

**D. 拥挤度**：

- 成交额分位、换手率、融资余额、ETF 流量、估值分位、基金重仓。
- 拥挤不是卖出信号，是“降低新增风险”的信号。

**状态机伪代码**（简化；完整分支以协议为准）：

```python
def next_sector_state(prev, scores, missing, streak):
    total = sum(scores.values())
    key_missing = bool(missing & KEY_DIMENSIONS)

    # 1. 上升阶段先检查退潮
    if prev in {"main_uptrend", "high_divergence"}:
        if logic_invalidated or liquidity_squeeze or structure_broken:
            return "retreat_confirmed", 1
        if scores["relative_strength"] == 0 and scores["leadership"] == 0:
            return "retreat_confirmed", 1
        if total <= 4:
            streak["low"] += 1
            if streak["low"] >= 2:
                return "retreat_confirmed", 2
        else:
            streak["low"] = 0

        # 2. 高位分歧只能继续分歧，直到主升谓词连续 3 个收盘重获
        if prev == "high_divergence":
            return "high_divergence", streak["high"] + 1

        # 3. 主升的降级优先于原始分数
        if total <= 7 or width_or_flow_deteriorated:
            return "high_divergence", 1

        # 4. 主升确认
        if main_predicates(scores) and not key_missing:
            streak["main"] += 1
            if streak["main"] >= 3:
                return "main_uptrend", 3
        else:
            streak["main"] = 0
        return "high_divergence", 1

    # 5. 弱势恢复阶段
    if reversal_confirmed_predicates(scores) and not key_missing:
        streak["reversal_confirmed"] += 1
        if streak["reversal_confirmed"] >= 3:
            return "reversal_confirmed", 3
    else:
        streak["reversal_confirmed"] = 0

    if reversal_trial_predicates(scores) and not key_missing:
        streak["reversal_trial"] += 1
        if streak["reversal_trial"] >= 2:
            return "reversal_trial", 2
    else:
        streak["reversal_trial"] = 0

    return "bottom_watch", 1
```

关键点：

- `key_missing` 为真时，禁止 `main_uptrend` 和 `reversal_confirmed`；只能 `bottom_watch`
  或合法的 `reversal_trial`。
- `streak` 必须持久化；不能只用当天分数。
- `logic_invalidated`、`liquidity_squeeze`、`structure_broken` 是人工/规则输入，
  必须在证据卡里写明依据。
- 同一 `as_of` 只输出一个状态。

**输出**：

```json
{
  "sector_id": "copper",
  "state": "main_uptrend",
  "state_label": "主升",
  "scores": {"relative_strength": 2, "breadth": 2, "leadership": 2, "flows": 1, "fundamentals": 2},
  "profit_migration": "上游矿端 > 冶炼",
  "crowding": "medium",
  "missing": [],
  "invalidation": ["TC/RC 回升", "库存连续累库", "美元突破 110"]
}
```

### 5.5 价格推演

**股票**：

```text
base：EPS 增速 g1、退出 PE p1 → 区间 [EPS0*(1+g1)*p1*0.9, ...*1.1]
bull：g2、p2
bear：g3、p3
```

例：当前价 10.80、EPS 0.60 → PE 18x。
base：EPS 0.66、PE 16x → 10.56；bear：EPS 0.54、PE 13x → 7.02；
bull：EPS 0.72、PE 20x → 14.40。给出区间，不四舍五入成“目标价 10.5”。

同时算“当前价格隐含的 g 和 p”，与你的情景对比。
如果当前价格已经隐含了 bull 情景，那么“看多”没有预期差。

**商品**：

```text
成本曲线分位 + 库存天数 + 闲置产能 + 期限结构 + 美元
→ 区间 + 当前价格隐含的稀缺溢价
```

**宏观价格**：

```text
CPI/PPI nowcast：环比动能 + 基数效应 + 领先指标
→ 区间 + 超预期/低于预期的情景
```

**技术面**：

- 均线、支撑/阻力、宽度、成交量。
- 只作为风险管理和入场节奏，不作为价格预测。
- 技术位触发止损/减仓，不改变宏观/行业判断。

### 5.6 情景传播

用一张静态图，不要做复杂的一般均衡模型。

```text
节点：政策利率、DXY、US10Y、中国信用、PMI、铜、油、盈利、估值、指数、行业、持仓
边：方向、时滞、弹性范围、置信度、来源
```

传播规则：

```text
impact(target) = Σ impact(source) × sign × elasticity × lag_weight
```

- `elasticity` 用区间（低/中/高），输出价格区间。
- `lag_weight` 用简单衰减，不假装精确。
- 每条边必须有来源或假设；没有来源的边标 `unverified`。
- 传播结果必须显示路径，不能只给一个总分。

### 5.7 解释与贡献分解

任何合成值都要能拆：

```text
composite = Σ w_i × z_i
contribution_i = w_i × z_i
```

UI 用瀑布图/贡献条显示“谁在拉高、谁在拖累”。
状态机用谓词表显示“哪条通过、哪条失败”。

### 5.8 缺失与置信度

- 缺失：`missing_json` 列出具体序列、日期、影响。
- 置信度：低/中/高，除非有校准样本，否则不给百分比。
- 如果给概率：必须记录校准方法、样本量、Brier 分数。
- 缺失关键组件时，状态只能是 `unknown`/`incomplete`，不能是绿色。

## 6. 输出

### 6.1 周度简报

一页，最多 7 条：

```text
1. 宏观：增长 / 通胀 / 流动性 / 风险偏好，各一句话 + 证据
2. 三大曲线：区间 + 方向 + 预警
3. 政策：立场 + 工具 + 时间窗口
4. 板块：主升 / 退潮 / 反转候选，各 3-5 个
5. 主题：阶段 2-3 的观察池
6. 持仓：3-5 个矛盾/过期项
7. 情景：base/bull/bear + 触发 + 路标
```

每条都带 `as_of`、`known_at`、来源、缺失项、证伪条件。

### 6.2 情景卡

见 3.4。至少三张：base / bull / bear。
不确定时，写“无法判断”，不要凑三张。

### 6.3 持仓复核队列

按严重度排序：

| 严重度 | 触发 | 动作 |
|---|---|---|
| P0 | thesis 证伪条件触发 | 立即复核，考虑降风险 |
| P1 | 板块退潮确认 / 宏观假设反向 | 本周复核 |
| P2 | 估值透支 / 拥挤 | 停止加仓，设定复核日 |
| P3 | 证据过期 / 数据缺失 | 补数据 |

每条输出“问题”，不输出“卖出”：

```text
“你的黄金仓位假设实际利率下行；当前 US10Y 实际利率上行 40bp，
DXY 六个月新高。这个假设还成立吗？”
```

### 6.4 方向候选

```text
宏观象限 → 板块状态 → 主题阶段 → 候选池
```

输出排名 + 理由 + 风险 + 证伪条件。
不输出“买入”，只输出“值得研究/等待触发/暂不参与”。

### 6.5 与冻结/评分/回放的连接

- 推演结果写入 `decision_snapshots`：
  - `scope_type = market | sector | theme | commodity | policy`
  - `signal_type = macro_state | sector_state | policy_stance | theme_stage | price_implied`
  - `payload` 扩展：`status`、`value`、`threshold`、`unit`、`reason_codes`、`metrics`、`missing_fields`、`confidence`、`invalidation`、`as_of`、`known_at`。
- `prepare_decision_context` 纳入：
  - 所有 `market` 证据；
  - 与候选标的相关 `sector` 证据；
  - 与持仓相关的 `theme`/`commodity` 证据。
- `freeze_decisions` 引用证据 ID；冻结后不可改。
- `score_week` 增加“状态合规”检查：是否在退潮板块加仓、是否违反宏观权限。
- `replay` 用 `known_at <= as_of` 重放当时的状态和证据。

## 7. 评估

仓库当前已实现的评估边界是“状态可得性 + 规则样本内/样本外稳定性”，不是收益回测。`replay_state` 会阻断 `known_at` 晚于目标时点的特征；`RuleQualityReport` 会记录训练/测试窗口、覆盖率、缺失数、误报、漏报、失效区间、基准线和输入哈希。任何 `unstable`、`incomplete` 或 `blocked` 结果都不能进入实盘权限。

### 7.1 判断登记

每个 `call` 必须有：

- 主张（可证伪）。
- 方向（up/down/range/neutral）。
- horizon。
- 置信度（低/中/高，或校准概率）。
- 证据 ID。
- 证伪条件。
- 复核日。
- 决策影响。

### 7.2 指标

| 指标 | 用途 | 注意 |
|---|---|---|
| 方向命中率 | 方向判断 | 分 horizon、分资产 |
| Brier 分数 | 概率校准 | 需要概率，不只是方向 |
| 区间覆盖率 | 价格区间 | 区间太宽会虚高 |
| 领先时间 | 判断早晚 | 早但不准没有意义 |
| 决策影响 | 是否改变动作 | 没影响的判断要删 |
| 权重稳定性 | 权重扰动 ±20% 后状态/排名翻转率 | 翻转高说明脆弱 |

### 7.3 权重稳定性

- 对每个权重集做 ±20% 扰动。
- 记录状态/排名的翻转率。
- 翻转率 > 30% 时，标记“权重敏感”，不允许用于实盘权限。
- 不要为了降低翻转率而过度平滑；宁可承认不确定。

### 7.4 决策影响

- 每次判断记录“它改变了什么”：仓位、权限、候选、复核。
- 如果一条判断从未改变任何动作，考虑删除或降级为“观察”。
- 不要用 P&L 单独评价宏观判断；用“过程 + 结果”两层。

### 7.5 复盘节奏

| 频率 | 内容 | 是否改规则 |
|---|---|---|
| 每日 | 更新状态、检查路标 | 否 |
| 每周 | 简报、持仓复核、情景更新 | 否 |
| 每月 | 判断命中/证伪、决策影响 | 只在有证据时 |
| 每季 | 权重/模型评估 | 需要版本化 |
| 每年 | 框架复盘 | 需要书面理由 |

## 8. UI

### 8.1 页面

| 页面 | 内容 | 优先级 |
|---|---|---|
| 宏观驾驶舱 | 四维状态、三大曲线、政策面板、商品板、情景卡、数据健康 | P1 |
| 板块板 | 六状态、五维分数、迁移、证据、流量、基本面 | P0 |
| 政策台 | 日历、事件、阶段、反应函数、影响板块 | P1 |
| 情景实验室 | 选冲击、看传播、价格区间、保存/冻结 | P2 |
| 持仓复核 | thesis、暴露、矛盾、复核队列 | P1 |
| 回放 | 选 as-of，看看当时知道什么 | P2 |
| 数据健康 | 发布日历、陈旧、修订、缺失 | P1 |
| 评估 | 判断、命中、Brier、权重稳定性 | P2 |

### 8.2 宏观驾驶舱线框

```text
┌ 宏观驾驶舱  2026-10-18  as-of 10-17  known-at 10-18 08:00 ─────────────┐
│ 增长  +0.3  ↑     通胀  +0.6  ↑     流动性 -0.4 ↓     风险偏好 -0.2 ↓  │
│ [组件贡献条]      [组件贡献条]      [组件贡献条]      [组件贡献条]      │
├───────────────────────────────────────────────────────────────────────┤
│ 三大曲线：10Y-2Y +35bp 平坦 │ HY OAS 410bp 正常 │ 美元流动性 收紧       │
├───────────────────────────────────────────────────────────────────────┤
│ 政策：CN 偏松（降准>降息）· US 鹰派维持 · 下次窗口 11-05              │
├───────────────────────────────────────────────────────────────────────┤
│ 情景：base 软着陆（高）│ bull 再通胀（中）│ bear 信用事件（中）            │
│ 未校准前只给置信度排序，不给百分比                                      │
├───────────────────────────────────────────────────────────────────────┤
│ 路标：HY OAS · DXY · 中国信用脉冲 · 盈利修正 · 成交宽度                │
└───────────────────────────────────────────────────────────────────────┘
```

### 8.3 板块板线框

```text
┌ 板块板  2026-10-18 收盘 ──────────────────────────────────────────────┐
│ 板块      状态        五维分数       迁移        拥挤    缺失           │
│ 半导体    主升        2/2/2/1/2      ↑ 3日      中      —              │
│ 铜        主升        2/2/2/1/2      →          高      ETF流量滞后     │
│ 银行      高位分歧    1/1/2/1/1      ↓ 1日      低      —              │
│ 地产链    退潮确认    0/0/0/1/0      ↓ 2日      低      —              │
│ 黄金      反转试错    1/1/1/1/1      ↑ 2日      中      实际利率缺失    │
└───────────────────────────────────────────────────────────────────────┘
```

### 8.4 图表规范

- 每张图必须显示 `as-of`、`known_at`、来源。
- 缺失用灰色虚线，不用 0。
- 不用双 Y 轴混淆量纲。
- 贡献分解优先于总分。
- 状态迁移用时间轴，不用雷达图。
- 不用红绿表示“好坏”，只表示“方向/状态”，并配文字。

## 9. 数据模型（schema 增量）

> 表名统一 `analysis_` 前缀；作为独立 schema 组，版本号由迁移顺序决定。
> 所有写操作走应用层单写入；迁移前自动备份。

| 阶段 | 表 |
|---|---|
| P0 | `analysis_sectors`、`analysis_sector_members`、`analysis_sector_states`、`analysis_inference_runs`、`analysis_weight_sets`、`analysis_calls` |
| P1 | `analysis_series`、`analysis_observations`、`analysis_releases`、`analysis_transforms`、`analysis_features`、`analysis_composites`、`analysis_composite_values` |
| P2 | `analysis_policy_events`、`analysis_policy_calendar`、`analysis_policy_rules`、`analysis_etf_flows`、`analysis_instrument_exposures` |
| P3 | `analysis_scenarios`、`analysis_price_implied`、`analysis_call_reviews` |

### 9.1 核心与宏观表（P0–P1）

```sql
CREATE TABLE IF NOT EXISTS analysis_series (
    series_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    scope_type TEXT NOT NULL,          -- region | sector | symbol | market | commodity
    scope_id TEXT,
    category TEXT NOT NULL,            -- growth | inflation | liquidity | policy | commodity | market | flow
    frequency TEXT NOT NULL,           -- D | W | M | Q
    unit TEXT NOT NULL,
    seasonal_adjustment TEXT,          -- SA | NSA | NA
    source TEXT NOT NULL,
    source_url TEXT,
    license TEXT,
    publication_lag_days INTEGER,
    revision_policy TEXT,
    status TEXT NOT NULL CHECK(status IN ('active', 'deprecated')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_observations (
    series_id TEXT NOT NULL REFERENCES analysis_series(series_id),
    period_end TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    value TEXT,
    published_at TEXT,
    known_at TEXT NOT NULL,
    source_release_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('verified', 'unverified', 'missing')),
    note TEXT,
    PRIMARY KEY(series_id, period_end, revision)
);

CREATE TABLE IF NOT EXISTS analysis_releases (
    release_id TEXT PRIMARY KEY,
    series_id TEXT NOT NULL REFERENCES analysis_series(series_id),
    period_end TEXT NOT NULL,
    scheduled_at TEXT,
    actual_at TEXT,
    importance TEXT CHECK(importance IN ('high', 'medium', 'low')),
    consensus TEXT,
    actual TEXT,
    surprise TEXT,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_transforms (
    transform_id TEXT PRIMARY KEY,
    series_id TEXT NOT NULL REFERENCES analysis_series(series_id),
    method TEXT NOT NULL,              -- level | yoy | mom | zscore | percentile | spread | ratio | real | diffusion
    params_json TEXT NOT NULL,
    window INTEGER,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_features (
    feature_id TEXT PRIMARY KEY,
    transform_id TEXT NOT NULL REFERENCES analysis_transforms(transform_id),
    as_of TEXT NOT NULL,
    value TEXT,
    zscore TEXT,
    percentile TEXT,
    direction TEXT CHECK(direction IN ('up', 'down', 'flat', 'unknown')),
    sample_size INTEGER,
    inputs_hash TEXT NOT NULL,
    known_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('verified', 'unverified', 'missing')),
    UNIQUE(transform_id, as_of)
);

CREATE TABLE IF NOT EXISTS analysis_composites (
    composite_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id TEXT,
    category TEXT NOT NULL,
    method TEXT NOT NULL,              -- weighted_z | diffusion | rank
    components_json TEXT NOT NULL,
    weights_json TEXT NOT NULL,
    missing_policy TEXT NOT NULL,      -- fail | renormalize
    version TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_composite_values (
    composite_id TEXT NOT NULL REFERENCES analysis_composites(composite_id),
    as_of TEXT NOT NULL,
    value TEXT,
    status TEXT NOT NULL CHECK(status IN ('verified', 'unverified', 'incomplete')),
    contributions_json TEXT NOT NULL,
    missing_json TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    known_at TEXT NOT NULL,
    PRIMARY KEY(composite_id, as_of)
);

CREATE TABLE IF NOT EXISTS analysis_sectors (
    sector_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    parent_id TEXT,
    taxonomy_version TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL CHECK(status IN ('active', 'deprecated'))
);

CREATE TABLE IF NOT EXISTS analysis_sector_members (
    sector_id TEXT NOT NULL REFERENCES analysis_sectors(sector_id),
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    weight TEXT,
    source TEXT NOT NULL,
    PRIMARY KEY(sector_id, symbol, valid_from)
);

CREATE TABLE IF NOT EXISTS analysis_sector_states (
    sector_id TEXT NOT NULL REFERENCES analysis_sectors(sector_id),
    as_of TEXT NOT NULL,
    benchmark_id TEXT NOT NULL,
    previous_state TEXT CHECK(previous_state IN (
        'main_uptrend', 'high_divergence', 'retreat_confirmed',
        'bottom_watch', 'reversal_trial', 'reversal_confirmed'
    )),
    state TEXT NOT NULL CHECK(state IN (
        'main_uptrend', 'high_divergence', 'retreat_confirmed',
        'bottom_watch', 'reversal_trial', 'reversal_confirmed'
    )),
    consecutive_closes INTEGER NOT NULL CHECK(consecutive_closes >= 0),
    scores_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    missing_json TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    model_version TEXT NOT NULL,
    known_at TEXT NOT NULL,
    PRIMARY KEY(sector_id, as_of)
);

CREATE TABLE IF NOT EXISTS analysis_inference_runs (
    run_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,                -- macro_state | sector_state | policy_stance | scenario | price_implied
    as_of TEXT NOT NULL,
    known_at TEXT NOT NULL,
    model_version TEXT NOT NULL,
    weights_version TEXT,
    inputs_json TEXT NOT NULL,
    outputs_json TEXT NOT NULL,
    contributions_json TEXT NOT NULL,
    missing_json TEXT NOT NULL,
    confidence TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_weight_sets (
    weight_set_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    scope TEXT NOT NULL,
    weights_json TEXT NOT NULL,
    constraints_json TEXT NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft', 'active', 'retired')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS analysis_calls (
    call_id TEXT PRIMARY KEY,
    subject_type TEXT NOT NULL,        -- market | sector | theme | commodity | policy | price
    subject_id TEXT,
    claim TEXT NOT NULL,
    direction TEXT CHECK(direction IN ('up', 'down', 'range', 'neutral', 'unknown')),
    horizon TEXT NOT NULL,
    confidence TEXT CHECK(confidence IN ('low', 'medium', 'high')),
    evidence_json TEXT NOT NULL,
    invalidation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    review_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('open', 'hit', 'miss', 'void', 'review')),
    outcome_json TEXT,
    decision_impact TEXT
);
```

### 9.2 政策、流量与暴露（P2）

```sql
CREATE TABLE IF NOT EXISTS analysis_policy_events (
    event_id TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    document_id TEXT,
    title TEXT NOT NULL,
    url TEXT,
    category TEXT NOT NULL,            -- monetary | fiscal | industrial | trade | regulatory
    direction TEXT NOT NULL CHECK(direction IN ('supportive', 'restrictive', 'neutral', 'unclear')),
    magnitude INTEGER CHECK(magnitude BETWEEN 1 AND 3),
    scope_type TEXT NOT NULL,          -- market | sector | theme | commodity
    scope_id TEXT,
    stage TEXT NOT NULL CHECK(stage IN ('announcement', 'consultation', 'decision', 'implementation', 'effect')),
    surprise TEXT CHECK(surprise IN ('expected', 'unexpected', 'unknown')),
    announced_at TEXT NOT NULL,
    effective_at TEXT,
    known_at TEXT NOT NULL,
    expires_at TEXT,
    decay_days INTEGER,
    verification_status TEXT NOT NULL CHECK(verification_status IN ('verified', 'unverified')),
    source_text_hash TEXT
);

CREATE TABLE IF NOT EXISTS analysis_policy_calendar (
    event_id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    category TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    importance TEXT NOT NULL CHECK(importance IN ('high', 'medium', 'low')),
    description TEXT NOT NULL,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_policy_rules (
    rule_id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    domain TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    stance TEXT NOT NULL,
    instruments_json TEXT NOT NULL,
    lag_days INTEGER,
    confidence TEXT,
    version TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active', 'retired'))
);

CREATE TABLE IF NOT EXISTS analysis_etf_flows (
    etf_symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    shares TEXT,
    nav TEXT,
    close TEXT,
    aum TEXT,
    net_flow TEXT,
    flow_ratio TEXT,
    source TEXT NOT NULL,
    method TEXT NOT NULL CHECK(method IN ('primary', 'estimated')),
    known_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('verified', 'unverified', 'missing')),
    PRIMARY KEY(etf_symbol, trade_date, source)
);

CREATE TABLE IF NOT EXISTS analysis_instrument_exposures (
    symbol TEXT NOT NULL REFERENCES instruments(symbol),
    factor_id TEXT NOT NULL,
    exposure TEXT NOT NULL,
    unit TEXT NOT NULL,
    confidence TEXT,
    source TEXT NOT NULL,
    as_of TEXT NOT NULL,
    PRIMARY KEY(symbol, factor_id, as_of)
);
```

### 9.3 情景、价格与评估（P3）

```sql
CREATE TABLE IF NOT EXISTS analysis_scenarios (
    scenario_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    as_of TEXT NOT NULL,
    horizon TEXT NOT NULL,
    confidence TEXT,
    triggers_json TEXT NOT NULL,
    assumptions_json TEXT NOT NULL,
    views_json TEXT NOT NULL,
    signposts_json TEXT NOT NULL,
    invalidation_json TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    model_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_price_implied (
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    as_of TEXT NOT NULL,
    price TEXT NOT NULL,
    model_id TEXT NOT NULL,
    implied_json TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    known_at TEXT NOT NULL,
    PRIMARY KEY(subject_type, subject_id, as_of, model_id)
);

CREATE TABLE IF NOT EXISTS analysis_call_reviews (
    call_id TEXT NOT NULL REFERENCES analysis_calls(call_id),
    reviewed_at TEXT NOT NULL,
    status TEXT NOT NULL,
    outcome_json TEXT NOT NULL,
    notes TEXT,
    PRIMARY KEY(call_id, reviewed_at)
);
```

### 9.4 与现有表的接口

- `decision_snapshots.scope_type` 扩展：`market` / `sector` / `theme` / `commodity` / `policy`。
- `decision_snapshots.payload` 扩展字段：`confidence`、`invalidation`、`as_of`、`known_at`、`contributions`。
- 需要修改 `decisions.py` 的 `_PAYLOAD_FIELDS` 和 `_normalized_evidence` 的 `scope_type` 枚举；
  这是代码变更，不是表结构变更。
- `prepare_decision_context` 的查询需要包含 `market` 证据和相关 `sector` 证据；
  具体匹配规则见 6.5。
- 不改变 `decision_orders`、`comparison_*`、`weekly_scorecards` 的语义。

## 10. 实施路线

| 阶段 | 范围 | 交付 | 人日 | 验收 |
|---|---|---|---|---|
| **P0** | 板块状态机 + 证据卡 + 推理运行 + 判断登记 | `analysis_sectors`、`analysis_sector_members`、`analysis_sector_states`、`analysis_inference_runs`、`analysis_weight_sets`、`analysis_calls` | 7–10 | 六状态可单测；缺失能冻结；证据卡可回放 |
| **P1** | 宏观序列 + vintage + 发布日历 + 三个晴雨表 + 三大曲线 | `analysis_series/observations/releases/transforms/features/composites`；数据健康 | 15–20 | as-of 查询正确；缺失不填 0；贡献可分解 |
| **P2** | 政策事件/日历/反应函数 + ETF 流量 + 板块基本面 | `analysis_policy_*`、`analysis_etf_flows` | 10–15 | 公告≠效果；流量口径分离；政策阶段可追踪 |
| **P3** | 情景卡 + 传导图 + 价格隐含 + 持仓暴露 + 复核队列 | `analysis_scenarios`、`analysis_price_implied`、`analysis_instrument_exposures` | 15–20 | 情景可传播；价格区间可评估；持仓矛盾可列 |
| **P4** | UI 驾驶舱 + 回放 + 评估 | Web 只读页面 + `analysis_call_reviews` | 15–20 | 首屏 5 分钟能看完；回放不偷看未来 |

合计约 **62–85 人日**；P0 可在 1–2 周内交付，先解决“板块方向”这个最贴近持仓的问题。

### 10.1 P0 的具体步骤

1. 建 `analysis_sectors` / `analysis_sector_members`，先覆盖持仓 + 观察池，不追求全市场。
2. 从 `market_prices` 算相对强弱、宽度、龙头结构、成交；基本面和催化人工打分。
3. 实现六状态机 + 连续确认 + 降级；用合成序列覆盖主升→分歧→退潮、底部→试错→确认。
4. 每日收盘生成 `analysis_sector_states` 和证据卡；缺失项写入 `missing_json`。
5. 把板块证据写入 `decision_snapshots`，在 `prepare_decision_context` 里可见。
   这依赖一个独立的 `RecordEvidence` 用例；如果先做 CLI，先加 `ledger record-evidence` 命令。
6. 每日收盘后运行：`ledger analyze sectors --as-of YYYY-MM-DD`；没有调度器时手动跑，
   但必须把运行时间和输入哈希写进 `analysis_inference_runs`。
7. 做一张只读板块板，先不接宏观数据。

### 10.2 P0 测试用例

| 场景 | 输入 | 期望 |
|---|---|---|
| 主升确认 | 连续 3 个收盘满足全部主升谓词 | 第 3 个收盘输出主升 |
| 主升→分歧 | 总分 5–7，或宽度/资金从 2 降到 1 | 高位分歧 |
| 分歧→退潮 | 总分 ≤4 连续 2 个收盘 | 退潮确认 |
| 退潮防抖 | 单日总分反弹到 8 | 不得直接回主升 |
| 底部→试错 | 3 维改善、总分 ≥6 连续 2 个收盘 | 反转试错 |
| 底部→确认 | 全部确认谓词连续 3 个收盘 | 反转确认 |
| 数据缺失 | 关键输入缺失 | 禁止主升/反转确认，状态不升级 |
| 基准变更 | 中途换基准 | 拒绝，要求新证据卡 |

## 11. 风险与非目标

### 11.1 风险

| 风险 | 后果 | 缓解 |
|---|---|---|
| 数据修订/前视偏差 | 回放全错 | vintage + known_at + as-of 查询 |
| 权重过拟合 | 样本内好看，样本外失效 | 等权优先、walk-forward、稳定性检验 |
| 指标过多 | 分析瘫痪 | 15–20 个核心序列，先做三大曲线 |
| 叙事谬误 | 故事替代证据 | 每个 call 必须有证伪条件 |
| 政策误判 | 把公告当效果 | 阶段 + 验证 + 人工确认 |
| ETF 流量误读 | 把估算当申赎 | `method` 字段 + 口径分离 |
| 价格假精确 | 目标价误导 | 区间 + 隐含预期 + 概率校准 |
| 时间黑洞 | 做成 Bloomberg-lite | P0 先板块，限制范围 |
| 与现有定位冲突 | 变成“预测系统” | 明确输出状态/情景/证据，不承诺收益 |

### 11.2 非目标

- 不做实时行情、Level-2、分钟级。
- 不做自动下单、自动调仓。
- 不做多租户、公开分享。
- 不做全市场、全资产覆盖。
- 不做机器学习黑箱。
- 不做没有校准的概率。
- 不做“AI 直接给结论”。

## 12. 待确认

1. **决策周期**：日/周/月？决定数据频率和简报节奏。
2. **市场范围**：A 股为主，还是 A/H/美/商品/汇率全要？建议先 A 股 + 美债/美元/铜/油。
3. **数据源**：Wind/Choice/Bloomberg/Mysteel，还是免费源 + 手工 CSV？
4. **输出偏好**：方向判断，还是情景 + 区间 + 触发条件？建议后者。
5. **持仓梳理**：自动打分，还是人工 thesis + 系统提示矛盾？建议后者。
6. **维护意愿**：是否愿意维护板块分类、政策事件、人工基本面分数？
7. **Web 顺序**：先做只读板块板，还是等宏观数据一起做？

## 13. 与现有文档的关系

- [设计审查](design-review.md)：本文是“数据健康、证据链、审计主体”缺口的延伸。
- [Web 端设计](web-design.md)：本文的页面复用其应用层、读模型、认证和审计；新增“宏观/板块/情景”读模型。
- [Market-Framework](../framework/Market-Framework/00-Overview.md)：本文把六层结构、三大曲线、六种状态变成数据与规则。
- [板块状态协议](../framework/Investment-System/decision/regime-triggers.md)：本文的第一个 P0 模块直接实现它。
- [DSI 模型](../framework/Theme-Playbook/identification/dsi-model.md)：主题阶段跟踪的规则来源。
- [投资框架总纲](../framework/Investment-System/investment-framework.md)：分类、估值、主线判断的上位规则。
