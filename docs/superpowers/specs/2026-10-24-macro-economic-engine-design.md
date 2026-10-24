# 宏观经济与微观传导引擎设计

> 设计日期：2026-10-24
>
> 本文是投资账本、板块状态机和行业模板之上的宏观与微观分析引擎规格。
> 它定义可回放的事实、指标、状态、传导和验证边界，不承诺预测收益，也不生成自动交易指令。

## 1. 目标

为现有投资系统增加一套可靠的宏观经济与微观经营分析基座，能够在同一套点时数据和证据约束下回答：

1. 中国增长、通胀、信用、流动性和政策处于什么状态；
2. 美联储、美债收益率曲线、实际利率、美元和全球信用条件如何变化；
3. 大宗商品、汇率、利率和政策如何通过供需、价格、库存、订单和资本开支传导到行业；
4. 行业状态是否已经传导到公司的收入、利润率、现金流和估值隐含预期；
5. 当前 A 股或美股行情主要由盈利、利率、政策、流动性、主题还是交易拥挤驱动；
6. 某个判断在什么条件下成立、何时失效、历史样本外是否得到验证。

引擎的核心产物是**可追溯的状态、证据、情景和传导链**，不是“确定性预测”或买卖信号。

## 2. 范围

### 2.1 第一阶段覆盖范围

第一阶段只覆盖：

- A 股作为主要权益市场；
- 中国宏观指标；
- 美联储与美国国债市场；
- 美元指数与全球美元流动性；
- 原油、铜、黄金等核心大宗商品；
- 持仓、观察池和已登记行业的微观经营指标。

第一阶段不追求全市场、全资产和分钟级数据，优先保证时间语义、来源和回放正确。

### 2.2 后续扩展

后续可增加港股、欧洲、日本、更多商品、信用债、ETF 真实申赎、政策文本解析和更细的公司行动。
扩展必须复用本规格的序列、发布、点时和证据接口，不能另建第二套时间或事实口径。

## 3. 设计原则

### 3.1 事实、变换、状态和结论分离

```text
原始事实 → 指标变换 → 宏观状态 → 传导假设 → 行业状态 → 公司判断 → 估值/组合约束
```

每一层都保留输入哈希、版本、来源和数据质量。任何一层不得把上一层的缺失默认转换成已验证。

### 3.2 点时优先

历史判断只能使用当时已经发布且系统已经获取的数据。所有分析查询必须支持 `as_of`，并约束：

```text
known_at <= as_of
published_at <= known_at
```

数据修订采用追加记录，不覆盖历史版本。

### 3.3 不把相关性冒充经济规律

规则库中的传导关系分为：

- `accounting_identity`：定义恒等式，例如实际利率或利差；
- `economic_hypothesis`：有理论依据但需要验证的关系；
- `empirical_rule`：经过指定样本、样本外和稳定性测试的关系；
- `manual_assumption`：人工输入，必须标记未验证。

只有 `empirical_rule` 才能进入历史表现统计；任何关系都不能直接获得买入权限。

### 3.4 A 股与美股分层

共同经济变量使用共同数据层，但市场定价模型分开：

```text
美股：盈利预期 + 实际利率 + 回购 + 机构仓位 + 估值
A股：政策 + 国内流动性 + 主题 + 资金行为 + 板块状态 + 盈利兑现 + 估值
```

A 股的政策、主题和资金行为可以暂时覆盖基本面，但必须被标记为价格驱动或基本面背离，不得伪装成盈利驱动。

### 3.5 只收紧，不放宽

宏观或行业模块可以输出 `blocked`、`unverified`、降低置信度或收紧风险预算，但不能覆盖既有账户、单票、行业、产业链和盈利驱动上限。

## 4. 总体架构

```text
数据源适配器
  ├─ 官方统计/央行/财政部/美联储/财政部国债
  ├─ 交易所/行情/商品/ETF/公司公告
  └─ 手工 CSV/人工证据
          ↓
原始事实与点时版本层
  ├─ series
  ├─ observations
  ├─ releases
  └─ source health
          ↓
指标语义与变换层
  ├─ yoy/mom/qoq
  ├─ spread/ratio/real
  ├─ z-score/percentile/diffusion
  └─ feature snapshots
          ↓
状态与合成层
  ├─ ChinaMacroState
  ├─ GlobalRatesLiquidityState
  ├─ PolicyState
  ├─ MarketMechanismState
  └─ composites
          ↓
传导与情景层
  ├─ macro → sector edges
  ├─ sector → company evidence
  ├─ price-implied expectations
  └─ scenario propagation
          ↓
决策上下文
  ├─ macro evidence cards
  ├─ sector state and industry profile
  ├─ company/valuation context
  ├─ portfolio exposures
  └─ replay/evaluation
```

应用层和 Web 只消费只读 DTO，不能自行拼接 SQL 或复制计算逻辑。

## 5. 数据模型

### 5.1 `analysis_series`

定义一条序列，不保存具体观测值：

| 字段 | 语义 |
|---|---|
| `series_id` | 稳定机器 ID，例如 `CN_CPI_HEADLINE`, `US_10Y`, `DXY` |
| `name` | 展示名称 |
| `scope_type/scope_id` | region、market、sector、symbol、commodity |
| `category` | growth、inflation、liquidity、policy、commodity、market、flow |
| `frequency` | D、W、M、Q、event |
| `unit` | percent、bp、index、CNY、USD、USD/ton 等 |
| `seasonal_adjustment` | SA、NSA、NA |
| `source` | 来源标识 |
| `source_url` | 可选来源地址 |
| `license` | 使用许可 |
| `publication_lag_days` | 典型发布滞后 |
| `revision_policy` | none、occasional、regular |
| `verification_status` | verified、unverified、deprecated |
| `definition_sha256` | 定义哈希 |

### 5.2 `analysis_observations`

观测值只追加，不覆盖：

| 字段 | 语义 |
|---|---|
| `observation_id` | 稳定 ID |
| `series_id` | 所属序列 |
| `period_start/period_end` | 数据期间 |
| `revision` | 修订号，0 为初值 |
| `value` | 十进制字符串 |
| `published_at` | 官方发布时间，带时区 |
| `known_at` | 系统实际可用时间，带时区 |
| `source_record_id` | 来源记录 ID |
| `verification_status` | verified、unverified、missing |
| `content_sha256` | 原始记录哈希 |

查询函数必须提供：

```python
latest_known(series_id, as_of)
```

并保证每个 `period_end` 只返回 `known_at <= as_of` 条件下的最新可见修订。

### 5.3 `analysis_releases`

发布日历用于区分数据期和市场可见时间：

```text
release_id
series_id
period_end
scheduled_at
actual_at
importance
consensus
actual
surprise
known_at
status
```

没有共识预期时，`surprise` 必须是 `unknown`，不能自行补值。

### 5.4 `analysis_transforms` 与 `analysis_features`

变换定义版本化：

```text
transform_id
transform_type
input_series_ids
parameters_json
version
```

特征快照保存计算结果：

```text
feature_id
transform_id
as_of
known_at
value
z_score
percentile
direction
sample_size
status
inputs_hash
```

缺失、样本不足、数据过期时返回 `missing` 或 `unverified`，不得返回数值 0。

### 5.5 `analysis_composites`

合成指标是聚合层，不是预测器。第一阶段支持：

- 加权 z-score；
- 扩散指数；
- 排序合成。

每个合成指标保存：

```text
composite_id
component_ids
weights
missing_policy
version
inputs_hash
contribution_json
status
```

默认缺失策略为 `fail`。若允许 `renormalize`，必须明确记录被重新分配的权重。

### 5.6 `analysis_policy_events`

政策作为事件而非连续数据：

```text
event_id
category              # monetary/fiscal/industrial/trade/regulatory
issuer
direction             # supportive/restrictive/neutral/unclear
stage                 # rumor/consultation/announcement/decision/implementation/effect
announced_at
effective_at
decay_days
expected_status       # expected/unexpected/unknown
affected_sectors
evidence_json
verification_status
known_at
```

政策公告最多只能作为催化证据；只有执行和效果数据才能提升行业判断置信度。同一政策事件不得重复计权。

## 6. 第一批指标注册表

### 6.1 中国宏观

```text
CN_CPI_HEADLINE
CN_CPI_CORE
CN_PPI
CN_PMI_MANUFACTURING
CN_INDUSTRIAL_PRODUCTION
CN_RETAIL_SALES
CN_FIXED_ASSET_INVESTMENT
CN_M1
CN_M2
CN_SOCIAL_FINANCING
CN_CREDIT_IMPULSE
CN_DR007
CN_LPR
CN_MLF
CN_CNY_USD
CN_PROPERTY_SALES
```

### 6.2 美国与全球

```text
US_FED_FUNDS
US_SOFR
US_2Y
US_5Y
US_10Y
US_30Y
US_2S10S
US_10S30S
US_10Y_REAL_YIELD
US_10Y_BREAKEVEN
US_DXY
US_FED_BALANCE_SHEET
US_HY_OAS
US_VIX
US_MOVE
WTI_CRUDE
COPPER
GOLD
```

第一阶段数据导入优先支持已脱敏的 CSV/JSON 和可替换的数据适配器。数据源接入不是领域逻辑，不能让某个商业数据商成为核心运行依赖。

## 7. 状态机

### 7.1 中国宏观状态

四个独立维度：

```text
growth       improving / stable / deteriorating
inflation    rising / stable / falling
liquidity    loose / neutral / tight
credit       expanding / stable / contracting
```

组合状态为：

```text
recovery
overheating
stagflation
recession
liquidity_driven
deleveraging
unknown
```

组合状态必须同时返回组件贡献、缺失项、置信度和版本，不能只返回一个标签。

### 7.2 全球利率与流动性状态

独立判断：

```text
fed_policy       easing / neutral / tightening / uncertain
yield_curve      steepening / flat / inversion / bull_steepening / bear_steepening
real_yield       falling / stable / rising
usd_liquidity    easing / neutral / tightening
credit_stress    low / medium / high / unknown
```

美债收益率变化必须拆解为：政策预期、实际利率、通胀预期、期限溢价和财政供给压力，不能仅根据 10Y 的涨跌判定风险偏好。

### 7.3 市场定价机制状态

A 股和美股使用不同权重，但共享状态分类：

```text
earnings_driven
rate_valuation_driven
policy_driven
liquidity_driven
theme_driven
crowding_driven
mixed
unknown
```

A 股额外输出基本面与价格背离：

```text
fundamentals_up_price_up
fundamentals_flat_price_up
fundamentals_up_price_flat
fundamentals_down_price_up
fundamentals_down_price_down
unknown
```

## 8. 传导图与微观层

### 8.1 传导边

每条传导边必须是配置化、可解释、可验证的对象：

```text
edge_id
source_feature
target_feature
sign                  # positive/negative/conditional
lag_window
applicable_market
applicable_regime
mechanism
required_evidence
validation_status
version
```

示例：

```text
US_10Y_REAL_YIELD ↑
→ technology_growth_valuation_pressure ↑
→ A股高久期成长估值压力 ↑
```

但该边必须标记为条件关系，因为盈利上修、政策催化或风险偏好可能抵消利率压力。

### 8.2 行业传导

行业层必须继续使用现有行业模板和板块状态机，宏观引擎只提供额外证据，不覆盖行业自身的订单、价格、库存、竞争和现金流证据。

### 8.3 公司经营层

公司层重点采集：

- 收入、销量、订单和价格；
- 毛利率、经营现金流和自由现金流；
- 库存、产能利用率和资本开支；
- 客户集中度、供应链和地区敞口；
- 研发兑现、现金续航和债务；
- 贸易摩擦及出口依赖。

宏观变量只有在公司层出现对应经营证据时，才能提高公司判断置信度。

### 8.4 价格隐含预期

价格模块只计算市场已经隐含了什么：

```text
implied_growth
implied_margin
implied_pe
implied_rate_sensitivity
```

输出区间、假设、输入哈希和数据状态，不输出单一目标价，不以市场价格反推基本面已经发生改善。

## 9. 情景与决策接口

情景由条件、路径、路标和证伪条件组成：

```text
scenario_id
name
trigger_conditions
assumptions
transmission_path
expected_sector_effects
company_evidence_to_watch
invalidation_conditions
status
known_at
inputs_hash
```

示例：

```text
情景：美国通胀回落但增长保持韧性
条件：核心通胀下降、非农未明显恶化、10Y实际利率回落
传导：降息预期 → 全球流动性改善 → 高久期成长估值修复
证伪：实际利率继续上升或信用利差快速扩大
```

宏观输出进入 `decision_snapshots` 或决策上下文时必须保留：

- 状态和版本；
- 关键证据；
- 缺失与过期数据；
- 传导链；
- 置信度；
- 证伪条件；
- `inputs_hash` 与 `known_at`。

宏观状态不能直接将订单权限改为 `allowed`，也不能放宽组合红灯和仓位上限。

## 10. 可靠性与验证

### 10.1 必须通过的测试

1. `as_of` 查询不会读取未来数据；
2. 修订值按 `known_at` 正确回放；
3. 时区、交易日和发布时间一致；
4. 缺失、过期和未验证数据不会被当成 0 或已验证；
5. 合成指标贡献可加总并能定位缺失组件；
6. 政策公告不会被重复计权；
7. A 股与美股使用正确的市场机制权重；
8. 传导边在不适用的市场或状态下不会生效；
9. 样本内与样本外标签不混淆；
10. 规则版本和输入哈希可以重放同一判断。

### 10.2 规律验证

每个候选规律至少要有：

- 理论机制说明；
- 历史样本定义；
- 样本外或 walk-forward 测试；
- 反例与失效阶段；
- 简单基准比较；
- 稳定性和敏感性测试；
- 最后验证日期。

没有上述证据时，只能称为 `economic_hypothesis`，不能称为已验证规律。

## 11. 失败与降级

统一使用以下状态：

```text
ready
unverified
incomplete
stale
blocked
unknown
```

降级规则：

- 关键数据缺失：状态为 `incomplete`，禁止升级宏观或行业状态；
- 关键数据过期：状态为 `stale`，禁止生成新的估值标签；
- 来源未验证：结论保留但标记 `unverified`；
- 传导关系无样本外验证：标记 `economic_hypothesis`；
- 数据时间无法证明：禁止进入 forward 决策样本；
- 计算异常或输入冲突：`blocked`，不得静默修复。

## 12. 与现有仓库的集成边界

复用现有：

- `analysis_*` 板块状态、推理运行和判断登记；
- `decision_snapshots` 的证据快照；
- 行业模板层；
- 应用服务层、只读查询、数据健康和审计；
- 组合风险上限和回放引擎。

不修改：

- 既有交易账本的会计口径；
- 组合红灯、单票、行业、产业链和盈利驱动上限；
- 自动下单或自动调仓；
- 现有 `risk.py` 的权限语义。

AI 的职责仅限于：

- 从结构化结果生成摘要；
- 提出待核查问题；
- 协助整理政策和公司材料；
- 生成候选假设供回测。

AI 不能成为数据真值、指标计算器、风险闸门或最终交易授权者。

## 13. 实施阶段

### P0：宏观数据基座

- 指标注册表；
- 序列、观测、修订和发布日历；
- `known_at`/`published_at` 约束；
- CSV/JSON 导入和数据健康；
- as-of 查询和哈希。

### P1：宏观状态与美债模块

- 中国增长、通胀、流动性、信用状态；
- 美债曲线、实际利率、美元和信用压力；
- 宏观状态机与贡献分解。

### P2：政策与传导模块

- 政策事件生命周期；
- 宏观到行业的传导边；
- 商品、汇率、利率到板块的条件关系；
- 情景卡。

### P3：微观经营与估值模块

- 公司经营证据；
- 行业专属指标；
- 价格隐含预期；
- A股/美股定价机制；
- 持仓因子暴露。

### P4：回放、评估与界面

- 宏观驾驶舱；
- 传导图；
- 情景实验室；
- 历史回放；
- 规律稳定性和规则自迭代。

每个阶段都必须能独立测试和降级运行，不允许先做 UI 再补时间语义。

## 14. 验收标准

引擎达到第一版验收时必须满足：

1. 可以导入并查询中国宏观、美债、美元和核心商品序列；
2. 可以按历史 `as_of` 返回当时可见数据；
3. 修订、缺失、过期和未验证状态可区分；
4. 可以计算基础变换和贡献可分解的合成指标；
5. 可以输出中国宏观状态与全球利率流动性状态；
6. 可以区分 A股和美股的市场定价机制；
7. 可以输出至少一条带滞后、条件和验证状态的传导链；
8. 可以把宏观证据加入决策上下文，但不能自动生成买入权限；
9. 可以用合成数据完成无未来函数回放；
10. 所有判断均能追溯到来源、版本、输入哈希和证伪条件。

## 15. 非目标

- 不做实时 Level-2 或分钟级预测；
- 不做自动交易、自动调仓或自动提高仓位；
- 不把宏观状态直接转换为股票推荐；
- 不做无校准的概率预测；
- 不使用黑箱模型替代经济机制；
- 不承诺宏观判断或股票策略收益；
- 不在第一阶段覆盖全部国家、全部行业和全部资产。
