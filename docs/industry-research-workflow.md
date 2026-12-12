# 从行业研究框架到公司验证

## 三级研究路径

| 层级 | 先回答的问题 | 进入下一层前应具备的内容 |
|---|---|---|
| 行业版本 | 什么驱动需求、供给、盈利与现金？什么证据会改变判断？ | 明确适用范围、核心问题、长期观察维度、复核原则及版本 |
| 细分板块版本 | 在这个商业模式里，哪些指标能验证或挑战经营假设？ | 明确业务边界、支持条件、反例，以及每项指标的单位、期间、更新频率和来源。相似名称但经济含义不同的指标分别定义 |
| 标的版本 | 公司哪些产品、渠道和报表项目能对应上述指标？ | 确认主体、业务口径和可比期间，逐项记录原文、位置、知悉时间和缺失字段。公司跨板块经营时分别建映射 |

父级说明研究方向。子板块负责指标和验证口径。公司观察应能回指具体业务和已核对的来源。只有足够证据时，报告才描述假设获得何种支持；若证据相互冲突、期间不匹配或仅有代理指标，保留限制并指出还需取什么数。

## 研究总览与边界

[第五版目录](../config/research-strategies-v5.json)包含四个行业、八个细分板块和 25 项复核指标。前三个行业沿用八家目录公司。产品年报勾稽按证券代码去重，一期勾稽通过仍可能缺少可比年度。指标复核、经营披露、官方序列和公司年报各自计数，互相不能替代。

| 行业 | 研究单元 | 系统可从本库读取 | 仍需复核 |
|---|---|---|---|
| 有色金属 | 电解铝 | 3 条官方序列、产品年报、显式成本情景 | 同期同税基成本、自供与外购、库存迁移。情景价差不能替代实际利润 |
| 电力设备 | 电网设备 | 2 条官方序列、逐包采购与经营财务披露 | 逐项核对签约、交付、验收和收款 |
| 消费 | 乳制品 | 年度产销存、产品财报勾稽、公司证据检索 | 同渠道终端动销、营运资金和再投资 |
| 消费电子 | 精密制造、光学与视觉、AI 眼镜与可穿戴、端侧 AI 芯片与模组、全球化消费品牌 | 分组指标与原文复核，在本机按专题分组映射公司和产品年报 | 从终端销量核对至量产、单位盈利和实际回款。公司名单和初筛数据不进入版本化目录 |

只读 Web 的 `/research` 和 `GET /api/v1/research/overview` 按截止时点选取目录。详情页展示指标定义、来源、公司核验状态、估值前提和风险检查。网页中的日期按上海日末解析。原有 CLI 及行业 JSON 接口的纯日期表示 UTC 日末，跨入口比对请传相同带时区时刻。首次生效前总览无目录，原有三份报告保留早期数据查询能力。

[本机专题](journal.md)仅在本地非演示 HTML 中按目录指定的专题代号和完整分组名匹配。HTML 总览将专题与目录的进度合计并列出两组分项，目录 API 单独计数，未匹配项在总览提示。通用风险模板提供当前检查项。预研方向仅有问题、取数来源、反例和准入条件，单列在总览。宏观指标链接指向相同截止时刻的观测，需另核实新鲜度和传导路径。

## 指标复核与修订

1. 在详情页查看板块和指标名，或查询策略。复制[空白复核卡](../templates/industry-indicator-review.json)到私有目录，按单项、单一范围、单一原件填写。
2. `industry` 和 `segment` 使用规则中的代号，`indicator` 使用完整指标名。`scope` 固定样本、区域、业务范围、单位及可比口径，报告期末单列 `period_end`。原文填写公开 HTTPS 链接、页码或表格位置和原始 PDF 或 HTML 的 SHA-256。填写带时区的发布时间 `published_at`，仅有发布日期时改用 `published_on`，二者只能填一项。保留原件，录入时只保存摘要和指纹。
3. `finding` 写出原文事实、可比基数和限制。缺失不补零。`stance` 填写人工判断 `supports`、`challenges` 或 `inconclusive`。`review_due` 按披露节奏填写下次核对日期。无来源时保留待取证。只有核对过原文才传 `--reviewed`。程序校验字段、时间、文件格式与哈希，无法替人验证网页归属和文字解读。
4. 用明确指定的独立研究库登记。行业、板块、指标、期间、范围和来源链接共同标识回执。相同修订重复提交不覆盖数据。更正相同记录追加 `--revision 1`，此后依次递增。新来源或新期间从 0 开始。事实可见时间采用实际登记时刻，历史查询不会提前看到更正。

```sh
ledger research strategy electronics --segment optics
ledger research filing --db DB --card REVIEW.json --original ORIGINAL.pdf --reviewed
ledger research overview --db DB --as-of "$CUTOFF" --format markdown
ledger research report electronics --segment optics --db DB --as-of "$CUTOFF" --format markdown
```

复核清单按范围各自取最新期间，再对照各来源的可见修订。规则指纹变化、同口径冲突、不同范围的方向相反、未经核验或到复核日均需重查。多个来源以最早复核日为准，上海时间到期当日即提示。有效复核包含反例和结论不明，不计作胜率或买入信号。原有行业报告的固定缺口列出模型无法自行回答的问题，人工核对进度单列，不能改写已冻结的公司报告。

每周优先核对有冲突、出现反例、到期的材料。财报期按公司、产品和同口径期间勾稽，检查营运资金及现金流，再核对[分类与估值前提](../framework/Investment-System/decision/stock-analysis-protocol.md)。涉及交易时仍须执行[七闸口](../framework/Investment-System/decision/stock-checklist.md)和[组合风险上限](../framework/Investment-System/portfolio/risk-limits.md)。复核不会创建交易许可、升级观察阶段或自动冻结证据。

## 更新公开数据

在独立研究库显式刷新。用 `--series` 单选或多次指定。联网预览不写库、不留文件，正式刷新前先备份。以下命令中的备份文件名须未使用过。

```sh
ledger research refresh --db data/private/research.sqlite3 --dry-run
python scripts/backup_db.py data/private/research.sqlite3 data/private/backups/research-before-refresh.sqlite3
ledger research refresh --db data/private/research.sqlite3 --archive data/private/research-originals
```

- 逐项查看 `results`。已收录项标为 `duplicate`。失败、冲突、需人工补充的项目各自列出，其他来源仍继续。保留旧值以及原有到期时间。同一期间的数值变化需复核原件并追加修订。网页查询只读，不触发采集。
- 行业序列包括国家统计局 A00 旬价、上期所最近周五库存、能源局电网投资和 WITS 上年单一税号出口。嘉峪关氧化铝公告需用 `--bulletin` 提供对应原文网址。电网数据只有图片时，按原有 `research ingest` 流程保存官方图片并人工核对。表中没有投资额就保留缺失。
- 宏观背景按原表列名和单位核对。核心 CPI、PPI、规上工业增加值和社零取当月同比，固定资产投资取不含农户的累计同比。美国财政部取十年期实际收益率。外汇局中间价由每百美元折算到每美元，原表无发布时间时仅以接收时刻控制可见性，保留待核验。刷新取最新可解析一期，短样本无法支持趋势或因果判断。
- 每周检查反例、过期项和新公告。财报按新期间登记，原文复核需另行确认。程序不会自动延长有效期、生成正向结论或更改观察池。

## 合并报表与行业估值

合并报表卡用 `issuer_baseline`，沿用公司年报的证券代码、年末、币种、原件哈希、网址和页码。填明购建支出口径 `basis` 和限制 `limits`。本期 `current` 和上年比较数 `prior` 分别填写收入、成本、经营净现金和购建支出。可单独登记 `revenues` 和 `costs`，即使两组都加总相符，缺少成对的产品明细时仍然不能判作产品勾稽通过。经营净现金减购建支出只用于检查现金覆盖情况。[合成卡片和计算回归](../tests/test_issuer_review.py)

网页在合并报表下展示可用的空白模板。也可执行以下两步。先生成绑定两份回执的文件，补足每种情景的假设、依据及失效条件后再测算。新版本需要重新核对。消费电子仅按本机可见且已匹配到研究板块的专题公司使用。

```sh
ledger research sector-valuation INDUSTRY --symbol SYMBOL --db DB --as-of YYYY-MM-DD --template
ledger research sector-valuation INDUSTRY --symbol SYMBOL --db DB --as-of YYYY-MM-DD --assumptions INPUT.json
```

- 输入人民币元和小数比率，所有数值用十进制字符串。`formed_at` 为带时区的实际形成时间，必须在两份回执可见后、查询截止前。三种情景均需给出 `rationale` 和 `invalidation`。
- 铝业以对外销量乘同税基吨价差，再加其他业务毛利。电网以已签约金额乘当期交付确认比例，再加其他收入。乳业与消费电子以同口径销量乘净单价，再加其他收入。后三类使用对应的综合毛利率。
- 第一年毛利扣经营费用后，按正营业利润计税，加回非现金费用，再扣购建支出和营运资金增量。第二年起使用显式给出的正常化企业自由现金流。公式为 `EV = (FCFF₁ + FCFF₂ / (WACC − g)) / (1 + WACC)`。若正常化现金流非正，企业价值留空。折现率须大于永续增长率。该简化模型没有股权桥接，乳业详细模型仍单列。

## 版本与复核

在新的 `config/research-strategies-vN.json` 中追加整套目录快照，保留前版文件。每版设独立生效时间。在修改行业假设、子板块口径或公司映射时，分别递增对应层级的版本号。当前 CLI 的历史查询按截止时间选择已生效的目录快照，绑定所选研究路径的规则指纹。证据修订依靠新的回执版本及实际接收时间。这样可分别复核“当时怎么研究”和“当时知道什么”。

跟踪频率用于下一次取数与复核。公开序列可批量刷新，公司卡片和研判由研究者复核后登记。原文暂缺、来源不可核实或统计口径变更时，在报告中记录缺口；跨公司、跨产品及跨期间的数值分别处理。更换研究规则时保留合成反例，验证不完整证据、相反证据和历史截止查询。

## 消费 → 乳制品 → 伊利股份

从消费行业的量价、渠道库存及现金质量问题出发，乳业先核对产品产量、销量、厂内期末库存和单位收入，再寻找同口径零售及经销商库存。伊利的产品表提供液体乳数据，合并现金流只能回答集团层面的问题。报告用两年原文计算年度同比；产品平均单位收入等于产品主营收入除以公司产品销量，随产品结构变化。缺少前一年、分母为零、上年现金流为负时，保留可计算的绝对变化，并明确同比百分比无法解释。

```sh
ledger research strategy consumer
ledger research strategy consumer --segment dairy
ledger research strategy consumer --segment dairy --symbol 600887.SH
ledger research report consumer --segment dairy --symbol 600887.SH --db research.sqlite3 --as-of 2026-12-05T05:25:30+00:00 --format markdown
```

若厂内库存、产量与销量同时下降，报告触发减产复核。零售动销与渠道库存缺失时，终端需求方向保留未知。季度及月度跟踪项只表示研究计划，本例使用 2024、2025 两份完整年度报告。

## 公司级产品分析

在单独的公开研究库中，通过原有 `ledger research filing` 逐份导入核对过的年报或市场资料。公司级命令按证券代码选择主体，可用于其他以人民币披露、12 月结年的内地和香港上市公司。现有消费标的报告会在同一研究库内附上该公司的最新可见分析。历史查询按实际登记时间与修订选取证据。

```sh
ledger research filing --db research.sqlite3 --card annual.json --original annual.pdf --reviewed
ledger research company --symbol 600887.SH --db research.sqlite3 --period 2025-12-31 --as-of YYYY-MM-DD --format markdown
```

### 分项与合并口径的差额

先查年报附注和合并利润表，使用原文同时列出的收入与成本分组。只有分组层面能够核对时，在 `basis` 中注明分组，在 `undisclosed` 中列出未提供的单项。可在年度产品卡增加 `disclosure`，须填写 `kind` 和原表定位 `locator`。修订时追加新回执，原有年度卡不回填。

| kind | 适用的 product_scope | 核对条件和限制 |
|---|---|---|
| `inventory_write_down` | `consolidated` | 按销售成本附注填带符号的 `amount`，费用为正、拨回为负。合并层面只计一次。分项及独立调整必须精确合计，保留未调整差额。单品利润归因和逐产品估值不分摊该项 |
| `rounded_wan` | `consolidated` | 仅适用原表为万元、保留两位小数的披露。产品行换算为元，`total_wan` 保留原表万元合计。逐行检查列示精度、合计和合并表四舍五入结果。保留原始元级差额 |
| `contracts` | `contracts` | 产品合计与合同表 `total` 的收入、成本均相同，另有原文列示的 `lease_revenue` 补足收入差。合并成本减合同表成本只表示范围外余额，租赁成本单列为空 |
| `unpaired` | `main` | 用 `product` 和 `revenue` 标明未单列成本的收入，另用 `regions` 独立核对主营收入、成本。缺失成本保持为空 |

只有精确勾稽并通过合并基准检查后才提供行业估值模板。原表精度相符、合同表合计相符或分地区交叉验证，均不会消除仍存在的元级差额。[合成表及反例](../tests/test_disclosure_checks.py)

### 登记与检索公司证据

消费研究按行业、子行业、证券代码和年报期末定位公司。以下示例先按指定研究截止时刻生成草案，再将同一份分析及来源登记到证据账本。登记之后按代码、子行业、年报期末任意组合检索。只读驾驶舱也提供 `GET /api/v1/research/evidence`，支持相同的筛选条件。

```sh
ledger research report consumer --db research.sqlite3 --segment dairy --symbol 600887.SH --period 2025-12-31 --as-of "$analysis_at"
ledger research evidence-freeze --db research.sqlite3 --segment dairy --symbol 600887.SH --period 2025-12-31 --as-of "$analysis_at"
ledger research evidence --db research.sqlite3 --industry consumer --segment dairy --symbol 600887.SH --period 2025-12-31 --as-of "$lookup_at"
```

`analysis_at` 是筛选当时可见财报和策略版本的时间，`lookup_at` 是查阅已登记卡片的时间，均可传带时区的时间戳。查阅截止早于登记时刻时，结果为空。相同输入和分析时点重复登记返回原编号，修订资料可以形成新版本。历史行业卡保留原归属。缺少所选报告期的已核验公司材料时，报告列出缺口。

**财报卡**使用 `kind=company_accounts`，填写证券代码、原文 URL、原文 SHA-256、页码、期末日期、`currency=CNY` 和覆盖口径 `basis`。每行 `products` 记录可追溯、彼此互斥的产品名称及收入、成本。以元为单位使用十进制字符串。独立从报表读取 `main`（主营）、`other_business`（其他业务）、`consolidated`（合并营业收入与对应成本），不能用倒挤数代替披露值。产品合计与主营的差额、主营加其他业务与合并的差额均以元展示。任一检查未平即阻断同比归因。未经披露的子类指标在 `undisclosed` 中按子类列名，输出值为 null。

若产品表覆盖全部合并收入，可填 `product_scope=consolidated`，只录入独立披露的合并收入和对应成本，产品直接加回合并报表。这种口径下产品收入和毛利占比的分母均为合并数。若原表披露产品收入和毛利，可用 `gross_profit` 录入毛利，由系统计算产品成本。两期产品覆盖层级变更时暂停同比归因。

公司披露量、价、结构金额时写入 `revenue_drivers`；成本端单列销量与材料及结构合计。差额保留到元。当缺少管理层分解、前后年销量单位及覆盖范围经核对一致时，可在两年填相同的 `volume_basis`，由基期单位收入乘销量增量计算销量影响，剩余列作单位收入变化（含价格及结构）。新出现或消失的产品行保留在各年报告中，缺少可比基数的行不填同比。毛利等于收入减成本；净利润还需要产品费用及其他项目的分摊证据。

**市场卡**使用 `kind=company_market`，证券代码标识研究对象，`subject` 标识数据主体。按同年、品类、地区、渠道、调查面板记录市场零售额、公司或竞对零售额份额，也可记录出生人口作为需求背景。两期同口径市场金额和份额齐全时，按“先市场、后份额”的次序分解零售额变化：市场规模增量乘基期份额，本期市场规模乘份额增量。交互项包含在后者中。缺少可比市场规模时，只报告份额变动和零售额持平所对应的市场变动阈值。不同价位和面板的竞对指标单独列示，零售额分解不会加入出厂收入归因。

可运行的合成输入与反例见 [公司产品回归测试](../tests/test_company_products.py)。

销量报告分别保存原表算术增幅、公司披露同比与经核对的同比。两年原表有实物量、单位相同且基数为正时可以复算算术增幅。经核对的同比还要求两期明确标注相同的业务范围 `volume_basis`，有披露同比时还须与复算值一致。经营卡的 `product_sales_t` 按吨录入，可附 `volume_basis` 和 `volume_yoy_pct`。每期收入归因保留实际变化、已披露因素之和及未解释残差，产品分类增减和其他业务变动可追溯到合计。因素取值缺失与已披露为零分别展示。

## 乳业公司三表与估值

`research-strategies-v3.json` 将中国飞鹤纳入消费行业的乳制品目录，沿用通用年度产品勾稽，再从经复核的六月合并三表建立期初余额。模型使用人民币元和小数形式的比率。假设文件绑定公司、期末、参数形成时间以及悲观、基准、乐观三个情景。两份证据的登记版本必须在查询截止时可见。示例字段和独立折现校验见 [合成回归](../tests/test_valuation.py)。

```sh
ledger research strategy consumer --segment dairy --symbol 06186.HK
ledger research filing --db research.sqlite3 --card interim.json --original interim.pdf --reviewed
ledger research valuation --db research.sqlite3 --symbol 06186.HK --assumptions assumptions.json --as-of YYYY-MM-DD
```

上一完整年度的产品收入与情景中的各产品增长率、毛利率决定全年经营规模。第一段预测用全年预测减去已披露的上半年合并收入与毛利。四个后续年度依次滚动营运资本、生产资产、牛群资产、现金和权益。资本化租赁采用续接资产和维持同额融资的简化假设。每期检查资产负债平衡、现金变动及从现金流表还原的企业自由现金流（FCFF）。

按六月末为计量日折现下半年及以后各期 FCFF。永续现金流以投入资本回报率和长期增长率决定再投资。报告分别列明经营企业价值、闲置资金、债务、租赁、少数股东和流通在外普通股数。少数股东价值可按账面值的一定倍数估计。固定其他假设逐项上调及下调，敏感度按每股价值的绝对变化排序。情景超出边界会返回不可计算，缺数据须补原始凭证。模型仅作研究测算。

两套乳业模型共用企业价值到普通股的计算。若经营企业价值或调整后的普通股权益为零或负数，结果以 `distress_valuation_required` 标记，保存有符号的桥接净额 `equity_bridge_residual_cny`，普通股价值和每股值留空。替代终值独立检查同一条件。基准情景缺每股值时，敏感度无法排名；只有某个扰动触及边界时，保留另一方向可计算的结果。

### 伊利综合乳业模型

乳业目录第 4 版为伊利登记九月末模型。运行入口为 `ledger research valuation --symbol 600887.SH --db research.sqlite3 --assumptions assumptions.json --as-of YYYY-MM-DD`。需要上年年报的主营产品及其他业务勾稽、当年合并三季报（`valuation_quarter`）和两年同期按产品披露的九个月经营数据（`product_ytd`）。各卡引用自己的公告和原件哈希，采用同一证券标识。更正卡遵循现有版本及截止时间机制。

首期是四季度。逐产品用上年全年减去上年前三季，再乘以同季增长假设。此后按完整年度预测。产品毛利、存货需求及资本开支按产品参数计算，合并费用按收入分配。首期营运资本分摊依赖过去十二个月收入权重。产品现金贡献可以加回合并 FCFF，集团融资、非经营资产、少数权益和股份数在公司层面处理。财务公司的利息收入单独对待。年度卡中未披露的子产品指标随估值返回空值。合成输入、季节性手算和凭证重放示例见[测试](../tests/test_integrated_dairy.py)。

### 贸易措施按公告日冻结与复核

研究库中的贸易政策事件可连接到具体公司。先用 `record_policy_event` 登记公告、税率表摘要和贸易条款，再运行以下命令。登记字段及可直接运行的合成案例见[政策传导测试](../tests/test_policy_impact.py)。公告日的证据截止按北京时间计算，实际登记时间另行保存。来源卡由研究者核对原文、发布日期、公司、产品口径及定位后录入。系统核验原件摘要。

```sh
ledger research policy-freeze --db research.sqlite3 --input case.json --originals originals/
ledger research policy-review --db research.sqlite3 --freeze-id ID --input review.json --originals originals/ --as-of YYYY-MM-DD
ledger research policy-stress --db research.sqlite3 --freeze-id ID --input scenario.json
```

每家公司对每次公告保留一份不可改写的判断，初裁与终裁分别登记。后续报告按同公司、同产品、同财务口径和同期起止日期计算变化。仅有经营观察时，政策归因金额保留空值。公司明确量化影响时，可单独登记带期间、范围与原文定位的归因证据。

政策复核中的 `attributable_cost_cny`、`attributable_gross_cny` 和 `attributable_value_cny` 表示发行人明确量化的集团合并影响。录入集团金额时，需核对以下几项。

- 归因披露和对应的集团报表行均填 `scope="consolidated"`。归因披露的 `statement_basis` 对应报表行的 `basis`，`start` 和 `end` 与报表行一致，整段期间落在本次政策的有效窗口内。
- 归因披露的 `policy_products` 列出来源确认覆盖的全部受影响产品口径，与本次冻结传导渠道中的 `product` 集合一致。原文仅量化了单个分部或部分产品时，保留原文标注的 `scope` 和金额。
- 复核结果的 `direct_disclosures` 保存逐条披露，`attribution_checks` 按下标给出每条的处理结果。不同分部保留各自金额。出现多报告期、多报表口径或同一指标有多个集团金额时，相应集团归因留空；单一集团金额带有报告期间和报表口径。历史自由文本范围继续作为披露明细，缺少集团口径依据的金额留空。

条件估值计算有限期增量企业价值，逐期录入假定的受税进口完税基数、成本承担和转嫁、存货结转、国产替代收入及其他净再投资。可抵扣进口增值税按无永久成本处理，净占款可列入其他净再投资。初裁保证金独立于终裁税费；此模型仅对正式税款计算经营增量。终值取零，结果可以独立复算。
