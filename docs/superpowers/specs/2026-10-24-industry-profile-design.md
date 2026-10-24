# 行业模板层设计

## 1. 目标

为现有投资决策系统增加一层可版本化的行业模板，使“行业前景分析”和“个股估值分析”使用与行业经济属性相匹配的证据契约，同时继续遵守以下边界：

- 行业景气不能直接推出个股便宜或买入许可。
- 股票必须先完成点时分类，再解析行业模板，最后选择个股主估值模型。
- 数据缺失必须显式降级为 `unverified` 或 `blocked`，不能用模板默认值填补事实。
- 行业模板只定义检查项、适用模型和降级规则，不产生目标价、买卖指令或仓位放宽。
- 不新增实时行情、财务抓取或预测数据源；第一阶段只结构化“应该核查什么”。

## 2. 当前上下文

仓库已经有：

- `instrument_classifications` 中的点时股票分类、行业、产业链和盈利驱动；
- `framework/Investment-System/decision/valuation-models.md` 中的七类估值模型；
- 周期分析评分卡、科技产业链控制力与依赖评分卡；
- `src/investment_ledger/analysis.py` 中的板块登记、板块状态机和证据记录；
- `analysis_*` 表用于保存板块状态、推理运行和可证伪判断。

当前缺口是：行业名称只是分类字段，尚未形成统一的行业经营指标、行业前景证据、适用估值模型和数据时效契约。行业分析因此仍主要依靠人工文档，程序不能回答“该行业至少缺哪些证据”。

## 3. 设计原则

### 3.1 行业模板不是股票分类

行业模板描述行业的经济结构；股票分类描述某家公司在该行业中的投资属性。相同行业的公司仍可以分别属于价值、周期、稳定成长、科技成长、主题或困境反转。模板可以给出估值模型候选，但调用方必须显式选择最终主模型。

### 3.2 赛道、公司、估值三条结论独立

行业模板输出的字段分成三组：

1. `industry_outlook`：需求、价格、供给、政策和竞争等行业层证据；
2. `company_evidence`：收入、利润率、现金流、订单、客户、研发和资产负债等公司层证据；
3. `valuation_candidates`：与经济属性匹配的估值模型候选及其必需补充项。

程序不得把第一组的正面结果自动复制到第二组或第三组。

### 3.3 模板只收紧，不放宽

模板可以要求更多证据、降低置信度或阻断估值结论，但不能覆盖账户红灯、板块退潮、贸易摩擦限制、单票/行业/产业链/盈利驱动上限，也不能把未核查转换为已验证。

### 3.4 点时和版本化

模板文件带 `schema_version` 和 `profile_version`。分析结果保存模板版本和模板哈希，确保历史复盘时能知道当时使用的检查契约。第一阶段不新增数据库表；模板快照通过已有分析运行或决策证据的 JSON 载荷保存，未接入持久化的调用只用于查询。

## 4. 行业模板结构

配置文件：`config/industry-profiles-v1.json`。

顶层字段：

```json
{
  "schema_version": "1",
  "profiles": [
    {
      "profile_id": "technology_growth",
      "profile_version": "1",
      "name": "科技成长",
      "aliases": ["AI", "半导体", "通信", "机器人"],
      "stock_types": ["growth", "theme"],
      "valuation_models": ["technology_growth", "theme"],
      "outlook": {},
      "company_evidence": {},
      "risk_checks": {},
      "freshness_days": {},
      "degradation": {}
    }
  ]
}
```

`stock_types` 使用现有分类字段的规范值：`value`、`stable_growth`、`growth`、`cycle`、`theme`、`turnaround`。模板可以兼容别名，但不得修改历史分类值。

每个部分的语义如下：

### 4.1 `outlook`

定义行业前景必须核查的维度，不存储当前值：

- `drivers`：需求、价格/价差、政策、资本开支、库存、渗透率等驱动；
- `leading_indicators`：可提前观察的行业指标；
- `cycle_required`：是否必须完成周期评分卡；
- `competition_checks`：产能、份额、价格竞争和替代风险。

### 4.2 `company_evidence`

定义个股必须核查的经营指标：

- `growth`：收入、利润、订单或销量增速；
- `quality`：毛利率、ROE/ROIC、经营现金流、自由现金流；
- `capital_intensity`：资本开支、折旧、产能利用率、营运资金；
- `customer_and_supply_chain`：客户集中度、地区敞口、供应商依赖；
- `special_metrics`：行业专属指标。

### 4.3 `valuation_models`

给出模型候选、必需输入和禁止替代项。运行时将其作为 `valuation_candidates` 输出。例如：

- 周期资源：正常化利润、PB、EV/EBITDA、产品价格中枢；
- 科技成长：Forward PE、PEG、PS/EV/Revenue、订单与研发兑现；
- 银行金融：PB-ROE、净息差、不良率、拨备覆盖率；
- 医药：按成熟产品、研发期或困境反转选择不同模型，不把全行业统一套 PE。

### 4.4 `risk_checks`

定义贸易摩擦、客户集中、回款、治理、资产负债、现金续航和技术依赖等必查风险。模板只声明检查要求，具体风险等级仍由现有风控和人工证据判定。

### 4.5 `freshness_days`

定义不同证据的建议有效期，例如价格与交易拥挤为短期、财报为季度、行业供需为周/月。超过有效期返回过期状态，不自动沿用旧结论。

### 4.6 `degradation`

定义缺失证据的处理：

- `warn`：可以继续整理证据，但结论必须标记 `unverified`；
- `block_valuation`：禁止生成估值标签；
- `block_trade`：禁止进入买入闸口。

## 5. 首批模板

第一阶段固定六个 profile，避免一开始按所有二级行业无限拆分：

| profile_id | 覆盖方向 | 主要估值候选 | 特殊前置 |
|---|---|---|---|
| `technology_growth` | AI、半导体、通信、机器人、智能驾驶 | `technology_growth` / `theme` | 价值链控制力与关键依赖 |
| `cyclical_resources` | 煤炭、有色、油气、化工、航运 | `cyclical` | 周期分析与正常化利润 |
| `power_equipment` | 电网设备、变压器、储能、自动化 | `stable_growth` / `technology_growth` / `cyclical` | 订单、回款、资本开支和电网投资周期 |
| `pharma_healthcare` | 创新药、器械、CXO、医疗服务 | `stable_growth` / `technology_growth` / `turnaround` | 研发阶段、商业化、现金续航和监管 |
| `consumer_stable` | 食品饮料、家电、零售和消费服务 | `value_dividend` / `stable_growth` | 需求、价格、渠道库存和品牌/渠道壁垒 |
| `bank_financial` | 银行及主要金融机构 | `bank_financial` / `value_dividend` | PB-ROE、资产质量、资本和分红 |

profile 的 `aliases` 只用于解析，不改变点时分类字段。无法映射的行业返回 `unknown`，不允许静默使用最相近模板。

## 6. 运行时接口

新增模块：`src/investment_ledger/industry_profiles.py`。

纯函数接口：

```python
load_industry_profiles(path: Path | None = None) -> IndustryProfileRegistry
resolve_industry_profile(registry, industry: str, stock_type: str | None) -> ProfileResolution
required_industry_evidence(resolution) -> EvidenceRequirements
evaluate_evidence_status(resolution, supplied: Mapping[str, Evidence]) -> EvidenceStatus
```

约束：

- 输入为空、行业未知、股票类型不匹配时返回结构化状态，不抛出可被误认为“通过”的默认结果；
- 解析结果包含 profile 版本、哈希、候选估值模型、行业证据要求、个股证据要求和阻断原因；
- `evaluate_evidence_status` 只检查存在性、核查状态和时效，不判断证据内容的真假或预测收益；
- 返回值使用现有项目的 JSON 可序列化字典/数据类风格，不引入第三方运行时依赖；
- 不改变现有 `risk.py` 的仓位计算，不自动写入交易或持仓。

## 7. CLI 接口

新增只读命令：

```bash
ledger industry-profile --industry technology --stock-type growth --json
ledger industry-profile --list
```

命令只展示模板和当前缺口，不抓取行情、不调用外部 API、不输出个股推荐。未知行业以非零退出码返回，JSON 中包含机器可读的 `status` 和 `reason_codes`。

## 8. 测试策略

新增 `tests/test_industry_profiles.py`，至少覆盖：

1. JSON 模板结构、唯一 profile ID、必填字段和别名唯一性；
2. 六个首批模板可以解析；
3. 行业别名能解析到正确 profile，未知行业不会静默回退；
4. 股票类型与模板不匹配时返回 `unverified` 或 `blocked`；
5. 证据缺失、过期和已核查三种状态；
6. `technology_growth` 和 `cyclical_resources` 的强制前置检查不混淆；
7. CLI 的列表、JSON、错误码和不产生副作用；
8. 既有 269 项测试以及当前工作区已有测试全部继续通过。

## 9. 不在本阶段实现

- 实时行情、财务、行业数据抓取；
- 自动计算 PE、PB、PEG、历史分位或目标价；
- 自动判定行业“强/中/弱”；
- 自动把行业状态传导为买入、卖出或加仓；
- 行业内全部细分行业、ETF 和港股适配；
- Web 写操作和数据库 schema 扩展。

这些能力后续应在数据源、点时证据和回放测试齐备后单独设计，不能在模板层偷偷实现。

## 10. 验收标准

- 六个行业模板已版本化并可通过 CLI 查询；
- 任意模板解析结果都能明确区分行业前景要求、个股证据要求和估值候选；
- 未知行业或关键证据缺失时不会生成“便宜”“合理”或买入许可；
- 模块不改变既有仓位上限和风险状态机；
- 新测试与现有全量测试通过；
- 文档说明模板是证据契约，不是投资建议或自动估值器。
