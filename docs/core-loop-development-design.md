# 投资驾驶舱：现有缺口治理与核心闭环开发设计

> **文档类型**：详细技术设计 / 开发任务书 / 验收规范
> **版本**：v1.1 · 2026-12-12 · 文档复核修订 · 待开发与运行验收
> **项目**：`clazz-io/investment-system`
> **代码基线**：`7bdd18030b0f04ed1c05bdf4a33d98a5124adf92`
> **上轮基线**：`06f21cb40b12ac45d50d1e63a04616c274ffac4d`
> **建议仓库路径**：`docs/core-loop-development-design.md`
> **上位约束**：《投资驾驶舱：总体架构、产品定位与演进纲领》 (`docs/architecture-charter.md`)

本文提供整体开发目标及分期交付契约，包括范围、模型、接口、数据迁移、算法、测试和验收。v1.1 修正了分期门槛、时间与版本引用、估值口径、确认事务及恢复范围；实施范围以 §0.1 的发布合同为准，不能将远期能力一并解释为首版必交。所有新增表名、接口名、阈值与状态为目标设计，不代表基线代码已经实现。执行者先检出并核对当前主干；若基线已变更，补充差异分析后再实施。不得为了符合本文的示例命名重写已经满足契约的模块。优先复用，禁止平行重建。

## 0. 实施摘要

本轮不是新增一批彼此独立的功能，而是完成已有 M1—M4 的纵向整合。核心验收是一家公司的证据、投资逻辑、估值、持仓复核与后续公告能够形成可重复使用的闭环。

**实施顺序**：

| 工作包 | 优先级 | 内容 | 出口 |
| --- | --- | --- | --- |
| W0 | P0 | 远程隐私边界、入口与输入安全 | 禁止私人研究通过审计或其他接口旁路读取 |
| W1 | P1（先行基座） | 统一数据库迁移、事实源、公司/证券身份、股票池迁移 | 旧数据可查，跨主题共享身份，不改账本 |
| W2 | P1 | 独立投资逻辑及指标契约、财务证据读取桥接 | 同一事实只录一次，可绑定逻辑版本 |
| W3 | P1 | 估值标准化、正式估值记录、多维机会比较 | 有依据的估值可重现，可区分草案与正式结果 |
| W4 | P1，分 R1/R2 | R1 港股研究及持仓可见；R2 多币种组合、机会成本 | 风险及数据不可靠时正确阻断；不自动扩大交易资格 |
| W5 | P1 | 今日决策、统一公司详情、持仓复核 Web | 无须手工拼 JSON 才能查看已登记研究结果 |
| W6 | 自动化 P2；手工反馈 R1 必需 | 公告发现、抽取、重要性过滤；复用 R1 人工反馈服务 | 增量产生可复核的待办，人工确认形成新版本 |
| W7 | 发布门槛 | 真实场景验收、回归、安全与迁移验证 | 合成及实际资料测试、可回滚与明确未完成项 |

依赖关系：W0 可先独立发布；W1 → W2 → W3 → W4/W5。手工证据复核、逻辑修订及估值待复核标记属于首个闭环，不依赖自动采集。W6 的自动发现、抽取和匹配在核心契约稳定后接入同一服务。W7 贯穿各发布，按当次实际纳入的范围验收。

### 0.1 分期发布合同：明确什么算完成

| 发布 | 必须交付 | 本次出口 | 后续能力与降级 |
| --- | --- | --- | --- |
| R0 边界修复 | T00、T01；集中运行模式授权、审计隐私隔离 | 直接端点隐私负例通过；既有本机功能可用 | 不等待领域重构；安全修复可有明确记录的兼容性变更 |
| R1 人工公司研究闭环 | T02–T08 的最小字段与一种适用 L2 模型；T09a 的 HK-R；T10a 全持仓可见；T11、T12a；T15a 手工反馈 | 至少一家 A 股和一家港股能复用证据、确认逻辑、保存可用 L1 / 适用 L2、查看公司与持仓关联；手工导入新原件后能修订逻辑并使依赖估值待复核；历史输入可重现 | 不要求自动抓取、全账户多币种净值、净回报替换建议、what-if。已知港股等未覆盖持仓仍列出；总 NAV / 权重不可靠则为空，不能用已覆盖 A 股或 CNY 分项冒充全账户 |
| R2 组合复核 | T09b HK-P、T10b 同期限净回报及风险模拟、T12b 组合界面 | 明确支持范围内的多币种净值、费用、机会成本和风险结果经对账及反例验证 | 账本会计升级与真实账户验收单独登记；HK-E 不自动随之开放 |
| R3 增量自动化 | T13、T14、T15b；至少一种合法可用来源 | 自动发现 / 提取 / 匹配接入已验收的手工反馈路径；重复、迟到、修订、故障正确处理 | 不要求全市场覆盖；监控不足明确显示，离线人工路径持续可用 |

T16 是每次发布均执行的门槛，不是一个必须等待所有远期任务完成的大任务。五年月度分位、反向 DCF、日内行情、新增 L3 模型为按需求启用的增强项；已有功能保持可用，但它们不阻塞 R1。R1 的“完成”仅指公司研究与人工复核闭环；R2、R3 及决策归因 / 经营兑现复盘不得随 R1 一并宣称完成。

本机首版允许 CLI 完成预览与确认，Web 完成日常阅读与证据定位。新增 schema 按各发布实际使用的对象进入下一次统一迁移，不要求一次预建所有远期空表。无可用来源或身份无法核验时记录未验收项，不能以填充演示值换取出口通过。

---

## 1. 基线现状与问题追踪

### 1.1 已审查事实

基线提交 M1—M4 新增 21 个文件的变更记录，共新增 1,957 行（无删除），CI `48967960369` 报告成功。仓库现有 Python/SQLite 模块化单体、可选 Web、CLI、证据库、风险及回放机制继续保留。当前数据库 `SCHEMA_VERSION` 为 `6`。

| ID | 已知缺口 | 代码依据与影响 | 工作包 |
| --- | --- | --- | --- |
| G01 | 远程隐私旁路 | `web/app.py` 隐藏私人研究路由，但 `/api/v1/audit` 返回未过滤明细；`research.review` 记录用户意见 | W0 |
| G02 | 数据表生命周期分散 | `research_pools.save()`、`research_cycle.schema()` 动态建表/改表，不属于统一 schema v6 校验范围 | W1 |
| G03 | 公司档案和逻辑分散 | `research_pools.py` 仅池内去重，逻辑、证伪及观察指标附属于池成员 | W1/W2 |
| G04 | 财报与估值割裂 | `opportunities.compare()` 独立 JSON，来源字符串不等于已核验证据，无回执绑定和正式估值版本 | W2/W3 |
| G05 | 单维度估值排序 | `opportunities.py` 按基准安全边际排序，PE 分位只是少量年度观测；未表达经营质量与可信度 | W3 |
| G06 | 组合复核不完整 | `holding_research.py` 以最大基准安全边际候选作差；存在研究卡即可参与，未把逻辑、税费、持有期及风险纳入比较 | W4 |
| G07 | 港股边界不一致 | `decision_gap()` 依赖输入声明 session/action；`universe._supported_exchange()` 仍拒绝港股 | W4 |
| G08 | 产品入口分散 | 新增研究池、估值、复核页；首页和组合页未连上新闭环，持仓复核仅 CLI | W5 |
| G09 | 公告抽取与关联过于简单 | `research_cycle.changes()` 依赖 `metric ...` 预格式化行；仅名称与方向匹配，主题批量产生待办；后入池未回查 | W2/W6 |
| G10 | 复核不反馈逻辑 | `decide()` 仅支持 acknowledged/dismissed，且原结论不可修订；未产生逻辑与估值的新版本 | W6 |
| G11 | 实盘验收未证明 | 当前有合成测试及 CI，但未独立验证真实账本、真实公告和实际使用路径 | W7 |

本表中的缺口是评审时可由源码定位的现状，并非推断系统已经导致实际投资损失或泄露。仓库元数据为 Public，README 声称 Private；应由所有者明确可见性和历史审查，开发任务不得擅自修改仓库权限。

### 1.2 现有能力复用清单

| 现有模块 | 保留职责 | 新设计的接入方式 |
| --- | --- | --- |
| `db.py`, `app/uow.py`, `app/audit.py` | 初始化、迁移、事务、审计链 | 统一承载新增研究表、事务和完整性检查 |
| `research_pools.py` | JSON 预览、去重、确认摘要、历史池版本 | 兼容旧输入和读结果，逐步委托公司/逻辑服务 |
| `company_products.py`, `issuer_review.py` | 财报原文卡、分项勾稽、合并基准 | 通过只读事实适配器生成标准化财务事实，不重新录入原表 |
| `valuation.py`, `integrated_dairy.py` | 深度估值和特定行业模型 | 适配统一 Valuation 输入/结果契约，保留现有算法与测试 |
| `opportunities.py` | 通用三年 FCFF DCF 计算 | 分离纯计算与正式估值编排；保留独立实验入口 |
| `research_cycle.py`, `research_refresh.py` | 收件箱、来源更新、公告归档及复核 | 增加事实契约、关联服务、版本反馈；不复制收件管道 |
| `macro_data.py`, `research_strategy.py`, `research_reports.py` | 点时观测、行业规则及报告 | 提供宏观行业证据；不直接修改个股状态 |
| `app/queries/portfolios.py`, `risk.py`, `holding_research.py` | 账本读模型、风控、研究对照 | 组合复核应用层复用，不建立新账本 |
| `universe.py`, `decisions.py`, `replay.py` | 主池冻结、交易纪律及回放 | 研究只提供候审上下文；交易资格保持原硬边界 |
| `web/app.py`, `web/deps.py`, `web/templates/` | 本机展示、会话与请求边界 | 调用统一应用服务，逐步补产品读模型及受限写入 |
| `household_export.py` | 证券汇总快照与签名 | 保留现有独立契约；研究扩展不得改变其会计含义 |

---

## 2. 目标架构、范围与部署

### 2.1 总体数据流

```mermaid
flowchart TD
    SRC[公告 / 财报 / 行情 / 行业数据] --> EV[原始证据与核验]
    EV --> FACT[统一财务与经营事实]
    FACT --> VAL[估值服务]
    POOL[研究池] --> CO[统一公司 / 证券]
    CO --> TH[投资逻辑与假设]
    TH --> VAL
    EV --> REV[事件关联 / 待复核]
    REV --> HUMAN[人工确认]
    HUMAN --> TH
    HUMAN --> FACT
    VAL --> COMP[机会比较]
    ACC[现有真实账本 / 风控] --> PR[持仓复核]
    COMP --> PR
    TH --> PR
    PR --> HOME[今日 / 公司 / 持仓详情]
    PR --> FREEZE[人工提交现有决策流程]
```

核心写路径只允许通过应用服务；UI、CLI 和 Agent 调用同一服务。领域函数保持无网络、无 Web 依赖、输入输出确定。查询服务可以组合多个已有只读模块，但不得进行隐式写入、采集或修改交易状态。

### 2.2 部署与数据库策略（ADR-001）

延续 SQLite 本地存储，不拆微服务。支持两种部署：

- **同库模式**：指定的 SQLite 同时存放账本与研究数据；研究写事务只写研究表和审计。读取账户时按账户和截止时点隔离。适合个人单机。
- **独立研究库模式**：研究事实、逻辑、估值和复核写入明确指定的研究库；账户账本通过 `--db` 或应用配置只读连接。既有 `--research-db` 继续支持。对跨库引用保存逻辑库标识、不可变快照 ID 与摘要，不采用跨库外键，不尝试跨库双写。研究、账户两个库的读事务均需固定，报告标明各自截止时间和来源。若不能对齐，输出不完整状态。

新增研究表统一随 schema 迁移创建，空库中研究表为空不构成研究数据错误。账本完整性检查与研究覆盖率检查分离；独立研究库不强制导入真实账户。所有数据库写入遵守原有单写入主机与锁策略，备份使用 `scripts/backup_db.py`。文件系统路径、账户 ID 和私有内容不进入公开日志或 Git。

### 2.3 建议模块组织

具体文件名可按仓库风格微调，须在提交说明中列出映射。建议将新的应用服务归入现有 `app/commands`、`app/queries`，复用现有领域文件，不将所有逻辑堆入 Web 路由。

```text
src/investment_ledger/
  db.py                       # 统一 schema 迁移、结构校验
  research_pools.py           # 兼容旧研究池契约，转接统一身份
  company_registry.py         # 公司、证券、映射、身份事件
  thesis.py                   # 假设、状态及版本规则
  financial_facts.py          # 事实契约、单位/期间/证据适配
  opportunities.py           # 通用纯估值计算与独立比较
  valuation_records.py       # 估值运行契约与持久化
  holding_research.py        # 持仓复核与对照计算
  research_cycle.py          # 收件、匹配、复核、反馈
  market_context.py          # 行情、FX、市场日历、公司行动证据适配
  app/commands/              # company/thesis/valuation/review 等用例
  app/queries/               # company detail / opportunities / review / today
  web/                       # 仅交互、会话、投影，不复写计算
```

以上不是必须逐个新建的文件列表。若模块可以通过小规模重构复用，则优先复用；不增加不必要的基础框架。核心依赖不引入 LLM SDK、消息队列或向量数据库；外部模型与采集适配器通过可选端口接入。

---

## 3. 通用契约：身份、时间、数值、来源与错误

本节为所有工作包共享的实现约束。先定义并测试契约，再扩展业务。后文逻辑表省略的共通字段、VersionRef 和核验决定仍按本节实现；写 DDL 时必须列入对应 PK/FK/CHECK 和索引，不能把示意字段表当成可直接执行的最终 DDL。

### 3.1 标识与时间语义

- `company_id`：系统生成的稳定不可变 ID，不由公司中文名或单一证券代码推断；允许更名。公司合并、拆分为显式身份事件，保留历史关联。
- `security_id`：由受控证券身份分配；自然键为交易所、标准证券代码和有效区间。SSE/SZSE/BSE 六位，HKEX 五位。规范化只是格式校验，不能证明证券真实存在、所属交易所或上市状态。
- `account_id`：沿用账本 ID，不从页面展示名推断；远程使用受控账号引用，不暴露原始 ID。
- `evidence_id`、`fact_id`、`thesis_id`、`valuation_id` 等为稳定内部 ID；每次修订用新版本号或新记录。幂等使用规范化 JSON 摘要 + 业务唯一键，而非临时文件路径。

| 时间字段 | 含义 | 规则 |
| --- | --- | --- |
| `period_start/end` | 指标经济期间或财务基准 | 区分时点、期间、累计、单季、TTM；不可混用 |
| `published_at` / `published_on` | 公开发布时间或仅日期 | 不虚构精确时分；日期证据保守标识 |
| `quote_at` | 行情实际发生时点 | 来源行情时间，不等于接收时点 |
| `recorded_at` | 系统实际接收、写入时点 | 服务器时钟生成，UTC；不能由导入方回填为过去 |
| `known_at` | 来源内容可被使用的已证实时点 | 不等于核验批准时点；正式历史重放还需检查原件 / 事实 / 核验决定各自的 recorded_at 与可见性 |
| `formed_at` | 人工预测或逻辑实际形成时点 | 不早于其依赖证据可用时点，不得晚于提交时点 |
| `as_of` | 本次分析的信息截止时点 | 限制证据及审批可见性；历史序列的 observation_at 是另一维度，见 §3.1.1 |
| `valuation_at` | 估值计量日/时点 | 决定现金流折现起点，与财务期间分离 |

时间戳以带时区 ISO 8601 输入，内部使用既有 `utc_instant()` 规范化到固定微秒精度 UTC；日期仍为市场或财务本地日期。采用明确交易所时区与交易日历；自然日查询使用上海/香港约定的日终，再映射 UTC。不能把仅日期的值当作当日开盘前已知。实际 UI 历史查询可把未来时点拒绝或明确标记为情景，不允许未来事实进入当前报告。

### 3.1.1 历史重放与事后重建必须分开

`analysis_mode` 首版固定支持 `recorded_state`：按本系统实际收录并完成相应审核的状态重放。正式判断要求依赖链中的原件、事实版本、指标 / 模型 / 规则版本及相关核验决定均在 `as_of` 之前已记录且可用。若 12 月 10 日导入原件、12 月 12 日才核验，12 月 11 日查询只能看到未核验状态，不能借用今天的 verified。

verification_ref 和核验状态属于查询 / 快照投影选择的外部审核信息，不纳入被核验原件或事实的 content_hash；VerificationDecision 单向引用不可变 subject。FinancialSnapshot、ThesisVersion 及 run 分别冻结 subject_ref 和 verification_ref，避免循环引用。核验状态变化不改变 subject 字节或内容摘要。

核验采用追加 `VerificationDecision`：`decision_id`、被核验的 `VersionRef`、`outcome`、`reason`、`actor`、`recorded_at`、`supersedes_ref`。查询由截止前最后一个适用决定推导状态；拒绝、撤销、更正同样按决定时点生效。事实原文不因核验变化被覆盖。仅有日期的公开披露使用来源时区的保守可用边界（默认次日 00:00，等价于不假定当日盘中可用），保存 `time_precision=date`；有更精确证据才使用精确时间。

按月历史分位另用显式 `analysis_mode=public_information_reconstruction`：`as_of` 是本次重建的资料截止，`observation_at` 是每个历史样本的经济时点。允许今天收录的原始历史资料参与重建，但必须证明该版本在相应 observation_at 前已公开；当前已核验、原件与发布时间均可追溯。后续财报 / 重述不得回灌其公开之前的样本。只有当前重述版本、缺旧原件或发布时间不可靠时，该样本不可用。

事后重建输出必须标注“事后重建的公开信息统计”，保存 `constructed_at`、来源版本与缺样本原因。它不进入“当时系统已经知道”的正式回放，不覆盖旧快照，也不能证明历史策略真实可执行。R1 可仅提供已可靠采集的样本，不为凑满五年补造数据。重建模式不得成为关闭全局 recorded_at 校验的开关。

### 3.1.2 所有冻结引用使用同一不可变契约

`VersionRef = {store_id, object_type, object_id, version, content_hash}`。若对象 ID 已唯一指向不可变内容，也须显式声明此语义；不能把稳定业务 ID 当作不可变版本。跨库必须有 store_id，同库可由服务补齐。公司 / 证券映射、逻辑、证据、核验决定、指标定义、假设、行情、财务快照、规则及模型的正式引用均遵守此契约。关联集合纳入父对象摘要并在确认时封存；封存后不允许新增、删除或替换成员。

业务列表允许按 as_of 解析最新可见版本；正式保存时必须把解析结果固定成 VersionRef。页面可以另列“当前新版本”或“有更新”提示，不能借此改变保存对象的输入。原件 SHA 校验只证明字节一致，不单独证明出处真实；审计 hash 也不代表原始判断正确。

### 3.1.3 命令回执、幂等与并发

写命令统一携带 `command_type`、业务 payload、`expected_heads`、`idempotency_key`、`confirmation_digest`；principal 来自受信执行上下文。`expected_heads` 固定本次必须保持不变的对象头版本；有意使用历史版本时明确标记，不能声称为当前最新。

复用或补齐同库 `CommandReceipt`，对 `(principal_scope, command_type, idempotency_key)` 建唯一约束；scope 包含选定账户 / 研究库及权限域。同键同 payload_hash 返回原持久结果；同键不同摘要返回 `idempotency_conflict`。回执、业务对象及业务审计在同一事务提交；断连后重试不新增一份业务或审计。命令事务使用既有单写锁，并在写事务内重校对象头与唯一键；可采用 BEGIN IMMEDIATE 或现有等效 UoW，遇到竞争按有界重试 / 冲突处理，不能只做无锁的“先查后写”。

摘要带 `canonicalization_version`：UTF-8、对象键稳定排序；Decimal 规范化为不带指数的十进制串（披露精度另存）；UTC 固定格式；语义有序列表保持顺序，集合按已定义键排序。拒绝重复 JSON 键和非有限数。不对原文 bytes 做业务规范化，原文保留独立字节 hash。确认摘要覆盖输入、模式、解析后的 VersionRef、候选快照内容与权限 / 账户上下文，不包含尚未分配的数据库 ID 或服务器提交时间。旧回执和旧池 receipt 继续按原协议验证，不能因新算法重写。

新建的快照包装、run 和确认回执可以在输入 as_of 之后保存；其记录真实 recorded_at，并且不能出现在早于该 recorded_at 的历史列表。输入截止、估值日期与报告创建日期分别展示。今天基于过去输入做的新分析不等于当时已经作出的决策；历史列表同时受记录形成时点约束。

### 3.2 金额与计量规则

金额、股数、比率均以 Decimal 或受控整数表示，输入使用十进制字符串；不接受 NaN、Infinity、布尔值伪装数值及超出合理计算范围的指数。每项携带币种、单位、乘数和 scope。人民币万元、港元百万元等先按披露精度规范化，再保存原值和转换依据。展示层负责四舍五入，排序与校验使用原精度；不得用四舍五入后的 0 替代非零或未知值。

财务事实明确 `consolidated`、`parent`、`segment`、`product` 等范围。分产品营业成本不能直接当作公司全口径经营成本。对来源披露精度、未单列成本、合并范围变化及重述记录独立限制。零值需有来源；缺失值为 null 并带原因。不同货币相加前必须具备适用汇率和明确计量时点。

### 3.3 证据状态与可用性

统一采用两条独立状态轴：

- 核验状态：`unverified` / `verified` / `rejected` / `conflict`。
- 当前可用性：`available` / `missing` / `stale` / `incomparable` / `not_yet_known` / `unsupported`。

`verified` 表示对具体证据及口径完成核对，不表示结论正确；`available` 表示符合当次使用约束。人工输入预测保持 `assumption` 身份，不能标为财务事实。新版本否定旧证据时，历史查询仍返回当时可见的旧版本；当前查询不应在新版本尚未核验时悄悄回滚到更有利的旧值。

### 3.4 服务错误与操作边界

| 错误/状态码（建议） | 处理 |
| --- | --- |
| `invalid_input` | 格式、单位、字段或范围错误；明确字段位置；无写入 |
| `version_conflict` | 并发版本或确认摘要不匹配；重新预览；无写入 |
| `idempotency_conflict` | 同一主体 / 命令 / 幂等键对应不同请求；拒绝，不能复用另一请求结果 |
| `evidence_unverified` | 可保存候审草案，不能生成正式估值或确认事实 |
| `cutoff_violation` | 输入在截止后才知道；历史计算拒绝或明确降级 |
| `unsupported_model` | 特殊商业模式不适用；仅展示可用的快速指标 |
| `incomplete_market_context` | 缺日历、价格、股数、FX 或公司行动；相应指标留空 |
| `risk_blocked` | 原风控规则禁止模拟晋级或执行；不影响纯研究查看 |
| `not_available_in_remote_mode` | 对外一致返回 404 或受控 403，不暴露私有对象存在性 |

应用异常映射到现有 `AppError` 契约；JSON API 返回明确问题详情及关联请求 ID。CLI 返回非零退出码和可读错误，不输出敏感路径或堆栈给远程客户端。关键读接口允许部分行返回错误原因，不能因为一家缺数据导致所有公司不可查；写接口必须原子完成或整体回滚。操作者由 CLI 的本机身份或服务端会话 principal 解析，payload 的 actor 仅可作为审计附注，不能决定权限；授权范围来自服务器配置及账户 scope。

---

## 4. W0：隐私与安全边界修复（P0）

### 4.1 已知问题与修复方案

基线 `web/app.py` 的 `local_research_cutoff()` 会限制私人研究页面，但 `/api/v1/audit` 仍调用 `audit_queries.tail()`，返回包含 `detail` 的审计记录。新增审计事件把私人池名、来源和人工复核意见放在 detail 中。因此远程已登录用户可能通过审计接口读到按设计应隐藏的私人研究。这是认证后的访问范围不一致，不是已证实的未认证泄露。

修复采用**服务端显式允许列表**，不是页面隐藏或按少数事件字符串过滤。将运行模式纳入请求授权及投影：

| 路由类别 | local_private 实例，已登录 | remote_restricted 实例，已登录 | demo 隔离实例 |
| --- | --- | --- | --- |
| 登录、静态资源、最小健康检查 | 允许 | 允许必要接口 | 允许 |
| 显式批准的账户聚合只读视图 | 允许 | 默认只允许聚合字段；需按账户范围授权 | 仅合成库 |
| 持仓明细/组合、公司研究及私人股票池 | 允许 | 默认拒绝，除非另有经过验收的专用脱敏投影 | 不读真实数据 |
| 原始证据、研究意见、估值输入、研究池及复核 | 允许 | 拒绝 | 不读真实数据 |
| `/api/v1/audit` 明细、审计校验细节 | 允许 | 拒绝；需要时独立提供不含事件内容的健康摘要 | 仅合成数据 |
| 写入、导入、Agent 执行及权限变更 | 显式批准并审计 | 拒绝 | 仅隔离的合成测试路径或拒绝 |

上述列是服务端启动 profile，不按请求来源 IP 判断用户身份。受限远程实例对所有连接一律受限，包括 localhost 和代理转发请求；IP、Host、Origin、代理头、payload actor 均不能提升为私有权限。需要同时提供本机私有和远程聚合功能时，使用分开的实例 / 受控路由面及独立凭证；账户范围由服务端 principal/capability 解析。Agent 接口只暴露候审能力；同一 OS 账户若本来可操作完整 CLI / SQLite，属于受信本机环境，不声称能隔离该账户下的恶意进程。

远程既有功能如果必须保留，需要逐个声明允许的字段、数据来源和授权范围。不能为了保留旧路由而默认允许。以独立投影构造返回 DTO，不从完整响应删除若干敏感字段。对所有账户引用、错误文本、模板、API、报告文件、搜索及缓存执行同一边界。默认远程不传持仓明细；如既有部署确有需求，单独 ADR 审批并验收。家庭中控依旧消费签名聚合快照，不读取账本原件。

### 4.2 实现要点

1. 审查 `create_app()` 和 `require_session()` 的全部路由；新增一个集中模式授权检查，在业务查询之前运行，拒绝未登记路由。已验证的公共静态资源允许通过，不开放任意文件读取。
2. 保留现有认证、Host 校验、SameSite 及 Origin 检查。新增敏感 POST 必须有真正的防跨站请求验证（表单隐藏 token 或 `X-CSRF-Token` 与会话绑定），不能以 cookie 本身当作请求方主动提交的 token。已有只读计算 POST 也应统一限制来源与体积。
3. 远程启动时必须明确启用并配置受信主机、TLS 终止/可信代理与批准的账户视图；不直接暴露本机服务到公网。代理头仅接受可信代理，HTTPS cookie Secure 配置与本机开发兼容。密钥和启动 token 不入 Git。
4. 对 JSON、上传、正文和计算请求增加大小、条目数量、嵌套深度及计算时间预算。建议初始上限：估值比较 2 MiB、100 家；池导入 5 MiB、1000 成员；公告原文按既有来源限制与适配器定义。上限是可配置的工程起点，不是投资规则。
5. 估值预览默认不落库、不记录原始私人请求体。模板保留转义，外部来源文字视为数据；不执行其中的 HTML/脚本或提示词。敏感响应 `Cache-Control: no-store`。
6. README 中仓库可见性表述与真实配置不一致：交付检查项记录元数据和人工确认，不擅自将 Public 改 Private 或反向操作。扫描历史公开文件中的私有数据风险须由所有者授权；不能声称没有泄露，仅因为当前树没有 `data/private`。

### 4.3 P0 验收

- 本机登录可查询自己的研究池、复核及审计明细；未登录请求无数据。
- 启用 remote_restricted 后，包括 localhost 或伪造代理头的请求在内，直接访问研究路由、审计 API、报告、历史接口及错误请求均不能返回植入的私人哨兵字符串（池名、意见、账户标签、原始路径）。测试必须直接请求端点，而非只检查导航是否隐藏。
- 远程只读允许列表外的新路由默认不可访问；未知账号无法读取其他账号。Demo 只读合成数据库，不能使用真实库作为演示数据源。
- 估值计算/导入/人工复核的输入过大、重复 JSON 键、非有限数、缺 CSRF 的敏感写请求被拒绝，现有本机登录和合法请求仍通过。
- 不改变真实仓位、现金、融资、交易权限。发布前 `scripts/check_repository.py` 和隐私检查通过。

---

## 5. W1：统一数据库、公司/证券身份与股票池

### 5.1 目标模型与表设计

目标数据库版本建议从 schema v6 升至 v7；若实施时主干已采用其他版本，则追加下一版本，不抢占已使用编号。以下为逻辑 schema；具体 SQLite DDL 必须通过统一迁移生成，启用外键、必要 CHECK 和唯一约束。金额字段采用规范化 Decimal 文本；JSON 字段仅用于复杂输入、证据引用或模型扩展，不把核心关系全部塞入 JSON。

| 表（建议名） | 主要字段 | 主键、约束及用途 |
| --- | --- | --- |
| `research_company` | `company_id`, `created_at` | 公司稳定 ID；不保存可覆盖的经营事实 |
| `research_company_version` | `company_id`, `version`, `legal_name`, `display_name`, `business_summary`, `industry_profile`, `known_at`, `recorded_at`, `effective_at`, `evidence_ref`, `verification_ref`, `status` | PK(company_id,version)；历史身份与业务描述 |
| `research_security` | `security_id`, `exchange`, `code`, `created_at` | 稳定证券 ID；代码格式与交易所匹配待核验 |
| `research_security_version` | `mapping_id`, `security_id`, `version`, `company_id`, `quote_ccy`, `share_class`, `economic_rights`, `valid_from/to`, `known_at`, `recorded_at`, `status`, `evidence_ref` | PK(mapping_id,version)；mapping_id 表示一个有效区间片段的稳定身份；同一时点自然键不能重复占用 |
| `research_instrument_link` | `ledger_identity`, `account_scope`（必要时）, `ledger_symbol`, `security_id`, `version`, `known_at`, `recorded_at`, `status`, `evidence_ref` | 保留原账本证券；不改写 instruments；歧义时待复核 |
| `research_pool_versions` | 沿用 `pool`, `version`, `source`, `recorded_at`, `receipt` | 保留原历史与摘要 |
| `research_pool_membership` | `pool`, `pool_version`, `security_id`, `rank`, `tier`, `group`, `stage`, `reason`, `review_due`, `legacy_card_ref` | PK(pool,pool_version,security_id)；排序可每池不同；不再持有财务或逻辑主数据 |
| `research_pool_thesis_link` | `pool`, `pool_version`, `security_id`, `thesis_id`, `thesis_version`, `thesis_hash`, `selection_reason` | 复合 FK 固定逻辑版本；可引用多个逻辑；当前版本另由读模型解析 |
| `research_migration_issue` | `issue_id`, `kind`, `legacy_ref`, `details`, `recorded_at`, `resolution_ref` | 历史歧义、未映射及冲突的候审记录，解决过程追加而非覆盖 |

`research_security` 自然键有效区间约束不能只依赖 SQLite UNIQUE 对 NULL 的语义。经济有效区间统一为 `[valid_from, valid_to)`，空 valid_to 表示无已知结束；version / recorded_at 表示系统何时知道这份映射。先按 as_of 为每个 mapping_id 取最新可见版本（包括撤销 / 拒绝标记），再判定可用性；最新版本撤销 / 拒绝时该片段不生效，不回退旧版，恢复须显式追加新版本。随后按经济时点选择 `[valid_from, valid_to)` 片段；同一 security_id 的片段和不同证券对同一代码的占用均不得在当前投影中重叠。一个证券可有多个连续的 mapping_id 片段，不能只取该证券最新一行而丢失过去经济期间。更正同片段追加版本，可保留相同经济区间；真实的属性变化通过原片段的关闭版本及新片段在同一事务中衔接，不 UPDATE 旧版。代码重用则在同一事务中关闭旧证券映射并为新证券建立新片段。VersionRef 引用 object_type=security_mapping、object_id=mapping_id 和版本；所有历史行之间不做朴素区间排斥。事务内查重、必要触发器及完整性验证使用同一解析函数。旧代码映射无法证实时保留 unverified；同一证券不能自动登记为可交易 instruments。

### 5.2 股票池与公司档案关系

```mermaid
erDiagram
  RESEARCH_COMPANY ||--o{ RESEARCH_COMPANY_VERSION : revises
  RESEARCH_COMPANY ||--o{ RESEARCH_SECURITY_VERSION : linked
  RESEARCH_SECURITY ||--o{ RESEARCH_SECURITY_VERSION : revises
  RESEARCH_SECURITY ||--o{ RESEARCH_POOL_MEMBERSHIP : belongs
  RESEARCH_POOL_VERSIONS ||--o{ RESEARCH_POOL_MEMBERSHIP : snapshots
  RESEARCH_POOL_MEMBERSHIP ||--o{ RESEARCH_POOL_THESIS_LINK : selects
  RESEARCH_THESIS ||--o{ RESEARCH_POOL_THESIS_LINK : referenced
```

股票池研究阶段建议为 `discovery`、`screening`、`research`、`candidate_review`、`archived`，用于工作流与资源分配。旧状态映射明确为 `draft → discovery`（另保留 legacy_stage=draft 与未核验标记）、`discovery → discovery`、`research → research`、`review → candidate_review`；不自动生成 screening 结论或交易资格。持仓与交易资格不属于该状态机。S/A/B 是研究优先级，保留原有 rank/group，可按主题独立设置；不能自动晋级为买入区。

### 5.3 迁移和兼容（ADR-002）

迁移必须处理尚未创建可选研究表的空 v6 库，以及已包含 v6 研究池/收件箱的库。基线旧表：`research_pool_versions`、`research_pool_cards`、`research_inbox`、`research_review_items`、`research_review_decisions`。

步骤：

1. 读取实际 schema，生成迁移预检查报告：版本、存在表、行数、外键、重复键、触发器、校验摘要、未知历史变体；不默认表全部存在。
2. 取得维护锁并暂停相关写入，通过 SQLite Backup API 创建一致性备份（不覆盖原备份），记录备份与待迁移库的逻辑摘要一致；同时按 §11.4.1 保存引用原件及版本 manifest。旧库只读验收，实际迁移持续持有原单写锁；若期间状态变化，重新预检查和备份。
3. 在受控事务中建立统一研究 schema，将动态创建/改表移出业务写路径。所有旧研究表及摘要作为历史保留；如需重命名或扩列，显式迁移并验证。新 schema 空库与升级库的结构必须一致。
4. 对每个旧池成员规范化代码，创建未核验证券和待确认公司身份；若多池同一代码映射一致则共享证券，不能因中文名相同就合并经营主体。A/H 对应关系需要显式证据。
5. 将旧池逻辑文本、证伪、观察指标转为独立逻辑草案，并保留池版本、原始 card 和 receipt。完全相同的逻辑可共用草案；相互矛盾的逻辑保留独立 ID 和迁移复核任务，不自动选择“最后一条”为真。旧逻辑缺失不伪造。
6. 对历史 `as_of` 查询采用兼容读路径：迁移前时间可读取旧不可变快照；新对象的录入时间使用实际迁移时间，不倒填 `recorded_at`。历史旧记录仍显示其原收录时点。切换点之后统一由新模型查询；重复迁移不能生成重复对象。
7. 原 Markdown 专题先保持可读；新增转换工具 `pool-convert` 生成新 JSON 预览，由人工确认后导入。保留原文件，不自动覆盖原有池，不把专题直接加入主交易冻结池。对旧 Markdown 与已导入的新池显示来源及是否已转入，避免双份维护。
8. 旧公告收件和已复核记录保持原义，不把原 acknowledged/dismissed 重新解释为支持/证伪。新增版本通过关联旧 item 实现。旧 `pool-queue` 输出兼容必要字段；保留 `opportunities`、`holding-review --input` 作为旧接口/实验路径。
9. 迁移后验证前后行数、原回执摘要、审计链、SQLite `integrity_check`、`foreign_key_check`；失败时回滚事务并保留备份及原因。若数据库升级已提交但业务验收失败，恢复迁移前备份（停止写入后，避免丢失新写入；有新增记录则先导出再执行人工恢复），不做破坏性的随意降级脚本。

### 5.4 完整性与审计升级

现有审计链主要校验审计记录本身；新研究对象应进一步校验内容与关联。对不可变对象版本保存规范化内容摘要，验证外键、引用存在性、历史版本顺序、同一版本成员完整性。旧池 `receipt` 不重新计算覆盖；用迁移映射和独立摘要关联新对象。新增不可变集合还须防止向已封存版本追加成员（仅禁止 UPDATE/DELETE 不够）；可使用事务内构建 → 封存事件、应用约束与触发器，最终版本摘要验证成员集。

统一 `validate_schema` 检查核心表、版本、必要列和索引，`validate` / 研究专用完整性命令检查语义一致性。不强制空研究库拥有财报或账户。检查错误不得把合法的“没有研究数据”误报为数据库损坏。

### 5.5 导入契约与验收

继续支持现有 `ledger research pool-import --input FILE --confirm SHA256`。新版 JSON 可增加 `schema_version`、`membership`、`thesis_refs` 与明确的来源；旧版仍可预览。新增公司/证券映射冲突由预览输出，要求人工选择或保持未知。确认摘要覆盖全部候选内容和映射版本；提交时重新计算并检查预期版本，防止预览后修改。重复确认返回相同已导入结果，不新增业务或审计记录。

验收：同一只证券加入两个主题池，仅有一个有效证券身份和可共享公司档案；池排名各自保留；旧版本任意时点可查；错误合并、重复代码、代码重用、A/H 未核验映射都正确降级；导入及迁移不改变 `instruments`、`trades`、`universe_members` 或 `decision_snapshots` 的原有语义与内容。

---

## 6. W2：投资逻辑中心与财务事实桥接

### 6.1 投资逻辑数据模型

投资逻辑是独立于股票池的研究对象。它不是单个字符串，而是一组可证伪的投资假设和有时点的判断。可以先实现最小的版本化结构，不需要复杂知识图谱。

| 表（建议名） | 关键字段与语义 |
| --- | --- |
| `research_thesis` | `thesis_id`, `company_id`, `created_at`, `kind`（成长/周期/价值/反转/其他） |
| `research_thesis_version` | `thesis_id`, `version`, `headline`, `summary`, `horizon_months`, `business_drivers`, `risks`, `status`, `formed_at`, `recorded_at`, `review_due`, `supersedes`, `reason`, `content_hash`, `actor` |
| `research_hypothesis` | `thesis_id`, `thesis_version`, `hypothesis_key`, `claim`, `scope`, `metric_id`, `operator`, `threshold`, `threshold_unit`, `comparison_basis`, `window`, `confirmation_count`, `review_cadence`, `falsifier`, `materiality` |
| `research_thesis_evidence` | `thesis_id`, `thesis_version`, `hypothesis_key`, `evidence_ref` / `fact_ref`（VersionRef）, `verification_ref`, `stance`, `rationale`, `recorded_at` |
| `research_thesis_review` | `review_id`, `thesis_id`, `base_version`, `review_item_id`, `assessment`, `note`, `actor`, `formed_at`, `recorded_at`, `result_version` |

组合主键为 thesis + version；每个 hypothesis_key 在对应版本中唯一。证据关联使用不可变 ID，支持正反两方与不确定结论。`evidence` 关联不是认定真实性；只有被核验且时点可用的事实进入正式判断依据。未结构化的证伪条件可保留人工文本，但不能自动产生“证伪”结论。

建议状态：`draft`、`active_unverified`、`supported`、`challenged`、`falsified`、`closed`。`needs_review` 作为派生待办标志，不能因为自动触发事件就改写当前正式逻辑。`stale` 为查询时计算的可用性，而非覆盖历史的状态。人可以创建新版本重新评价；旧版本不删除、不改写。对 falsified/closed 的恢复须新逻辑或显式重新立论，保留原反例及批准理由。

### 6.1.1 多条投资逻辑的选择与反例覆盖

公司没有从全部 Thesis 自动推导的唯一“真观点”。L2 估值显式选择 `primary_thesis_ref`，可附 `related_thesis_refs`；每个引用固定版本、业务范围、研究期限与选择理由。不得用最近更新时间或最大安全边际自动挑选最有利逻辑。已核验 L1 指标可以没有 Thesis。

PortfolioReview 展示同公司在本次期限与业务范围内适用的全部活跃逻辑、重大反例及未完成核验；主逻辑只是当前分析入口。相关逻辑的重大 challenged / falsified / conflict 会使候选比较受限或转待审，不能通过换主题池绕过。与本次范围不相关或已关闭的旧逻辑不永久阻断新研究，但排除理由与版本应记录。不再新增平行的投资案例 / 知识图谱实体。

### 6.2 指标契约：把方向匹配升级为可验证假设

定义 `research_metric_definition`（或现有指标注册表扩展）的版本化契约：

```json
{
  "metric_id": "operating_cashflow_yoy",
  "definition_version": 1,
  "label": "经营现金流同比",
  "unit": "ratio",
  "period_type": "year_to_date",
  "scope_type": "consolidated",
  "comparison_basis": "same_fiscal_period_prior_year",
  "formula": "(current-prior)/prior",
  "limitations": ["prior<=0时同比百分比不可解释，保留绝对变化"],
  "source_priority": ["audited_annual", "reviewed_interim", "filed_quarterly"]
}
```

示例假设（合成，仅用于说明，阈值需人审批）：

```json
{
  "hypothesis_key": "cash_conversion",
  "claim": "收入增长应持续转换为经营现金流",
  "metric_id": "operating_cashflow_yoy",
  "scope": {"level": "consolidated"},
  "operator": "lt",
  "threshold": "-0.20",
  "threshold_unit": "ratio",
  "comparison_basis": "same_fiscal_period_prior_year",
  "window": "quarterly_ytd",
  "confirmation_count": 2,
  "review_cadence": "quarterly",
  "materiality": "high",
  "falsifier": "可比期间连续两次恶化且非短期营运资本扰动时，需要重新验证"
}
```

阈值和连续次数只触发候审，不自动宣告逻辑成立/失效。指标语义、行业范围、期间、单位、币种、公司及业务 scope 必须匹配；无可比基数不计算同比。定性事件如客户流失、监管处罚、会计重述可通过 `event_type` 和人工规则触发复核，无须伪造数值阈值。支持多个假设和指标；原 `watch_metric/watch_direction` 迁移为未验证的方向观察，不自动视为证伪规则。

### 6.3 财务证据与标准事实

基线已存在 `documents`、财报卡和原文归档。**不另建一套财报数据库，也不重复保存同一个已核验原件。** 新增统一的事实读/写契约，把现有财报卡转为可追溯的标准事实或只读投影。

| 对象 | 关键字段 |
| --- | --- |
| EvidenceRef | `evidence_id`, `version`, `content_hash`, `source_kind`, `document_ref`（VersionRef）, `receipt_sha256`, `original_sha256`, `source_url`, `locator`, `period`, `published_at/on`, `known_at`, `recorded_at`, `verification_ref`；verification_status 按截止派生 |
| FinancialFact | `fact_id`, `version`, `content_hash`, `company_id`, `metric_id`, `metric_version`, `period_start/end`, `period_type`, `scope_key`, `currency`, `unit`, `value`, `precision`, `evidence_ref`, `verification_ref`, `formula_version`, `derived_from`（VersionRef 集合）, `status`, `known_at`, `recorded_at`, `supersedes_ref` |
| FinancialSnapshot | `snapshot_id`, `company_id`, `cutoff`, `analysis_mode`, `basis`, `fact_refs` / `verification_refs`（VersionRef 集合）, `quality_summary`, `limitations`, `content_hash`；预览可仅返回尚未落库的 manifest |

优先通过 `documents` 及已有卡片返回回执、报告期、原文及勾稽结果；若需要新增标准事实持久化，保存引用、单位转换和推导，不复制不可变原文。已披露和推导事实区分 `reported` / `derived`；推导事实必须引用输入及公式版本。`FinancialSnapshot` 是某次正式估值的事实集合，可独立重现；不是第二套可以手工编辑的真相。

以下为目标指标目录。R1 只实现所选 L1 指标及一种适用 L2 模型所需的字段与公式；其余明确为未支持或缺失，不构成 R1 的额外门槛。任何未披露值均不得默认为 0：

| 类别 | 首批标准指标 | 口径要求 |
| --- | --- | --- |
| 利润 | revenue、gross_profit、operating_profit、parent_profit、normalized_parent_profit | 正常化利润需明确调整明细与人工审核 |
| 现金流 | operating_cash_flow、capex、depreciation_amortization、change_in_operating_wc、cash_tax、cash_interest_paid、debt_cash_proceeds、debt_principal_cash_repaid | 保留准则版本、现金流分类及租赁政策；方向、期间明确；非现金债务变化不混入现金借还款 |
| 资产负债 | cash、restricted_cash、non_operating_assets、interest_bearing_debt、lease_liability、minority_interest、invested_capital | 受限现金、租赁、少数股权不重复计入 |
| 股东与股数 | shares_outstanding、weighted_avg_diluted_shares、share_class_count、cash_dividends、net_share_change | 期末股数与期间 EPS 分母区分 |
| 衍生质量 | gross_margin、operating_margin、cash_after_capex、fcff、fcfe、roic、cash_conversion | 公式、输入、不可计算原因可查看 |

对现有 `issuer_baseline` 可以读取合并收入、成本、经营现金流、披露资本开支；对 `company_accounts` 读取分项收入成本及勾稽状态。需要补充净利润、股数、债务、现金、少数权益等时新增对应可核对证据卡或适配已存在的估值资料。不能因为旧卡被标 verified 就假定其包含全部字段。

### 6.4 财务读取与归一化算法

```python
# 伪代码：应用层编排，不代表当前已有函数
snapshot = financial_fact_service.resolve(
    company_id=company_id,
    as_of=cutoff,
    requested_metrics=valuation_required_metrics,
    reporting_basis=basis,
)
for fact in snapshot.facts:
    assert fact.recorded_at <= cutoff and fact.known_at <= cutoff
    assert fact.metric_version_is_supported
    assert fact.period_and_scope_are_compatible
    assert fact.evidence_is_resolvable
    assert fact.verification_decision.recorded_at <= cutoff
    assert all(ref.version_is_visible_at(cutoff) for ref in fact.dependency_refs)
```

选取时按公司、指标、期间、业务范围、币种和修订版本分组；只读当时可见的最新版本。对同一范围出现多个冲突来源，不能按最后导入覆盖；先记录冲突并保留候审。对重述的同期比较使用同一披露口径，并标注重述。单季由可比累计值相减时，必须来自相同财年、主体范围、单位与重述口径，计算依据可重放。

财务指标计算前绑定 `accounting_standard`、适用准则版本及企业实际现金流分类政策。原始披露值不改写；规范化派生值保留输入引用与调整项。现金利息、股利、租赁、并购及税款的分类不能只凭项目名推断。政策不明仅阻断依赖指标，仍可展示原始报表。

- `cash_after_capex = reported_CFO - cash_capex` 是披露口径的现金余量代理，标明现金利息、股利与租赁是否已包含；不同分类不能直接横比，不能默认等于 FCFF/FCFE。
- `FCFF = EBIT × (1 - operating_tax_rate) + D&A - cash_capex - increase_in_operating_NWC + explicit_adjustments`。适用非金融经营口径，经营税与合并范围一致，不把融资利息税盾同时算入现金流和 WACC。负 EBIT 不自动产生可即时兑现的退税；亏损抵扣与税款时差需明确假设。租赁、新增使用权资产、非现金费用及营运资本范围随模型版本固定。
- `FCFE = CFO_after_cash_interest - cash_capex + debt_cash_proceeds - debt_principal_cash_repaid + explicit_adjustments`。已含现金利息的 CFO 不重复扣；利息列在融资项时先按证据归一化。净借款是新增借款减偿还本金的现金流，**不是 Δ(有息债务−现金)，也不直接等于债务账面余额变化**。汇兑、并表、非现金债转股不算现金借款。普通股、少数股东、优先股及租赁范围按对应模型明确调整；资料不足则该指标为空。
- `ROIC = NOPAT / average_invested_capital`，经营税、期间及投入资本范围对应；分母非正或缺失则不可算。若采用期末资本代理，使用不同方法标签，不静默代替平均资本。

FCFE 的融资流量定义参见 [Damodaran 原始推导](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/AppldCF/derivn/ch11deriv.html)。现金流分类应遵循企业适用准则及版本；[IFRS IAS 7 官方说明](https://www.ifrs.org/issued-standards/list-of-standards/ias-7-statement-of-cash-flows.html/)记载了分类要求的修订，不能永久硬编码某一年分类。这里定义软件契约，不自动为企业选择适用会计准则。

部分缺失只阻断依赖该字段的指标。分项无法精确勾稽不阻断已核验的合并层快速指标；仅阻断依赖这些分项的归因或 L3 模型。对于未单列、舍入差异和合并范围不匹配，复用 `company_products.py` 的现有勾稽限制。

### 6.5 标准事实来源校验与落库权限

正式核验事实必须能够定位已有原始回执及证据版本；独立 JSON 的 `source/locator/known_at` 仅是声明，允许作为草案输入，不自动视为已核验。AI 抽取输出记录模型/提示版本、输入原件 hash 和字段定位，必须经确定性检查及人工确认。采集程序不得自己写 `verified` 规避审核，已有明确可复核的官方确定性解析器可按照现有契约自动验收结构及来源，但仍区分原文核验与投资结论。

若采用本地外部文件导入，确认操作绑定实际字节摘要、证据 ID 和待导入版本；无法证明原始公告真伪时标明限制。源授权、网络故障及解析变化都要显式记录，不能把未取到数据说成未披露。

### 6.6 服务接口及验收

建议应用服务：`get_company_profile`、`create_thesis_draft`、`confirm_thesis_version`、`review_thesis`、`resolve_financial_snapshot`（纯读，返回 manifest）及 `confirm_research_bundle`（原子保存，见 §7.3）。命令携带 `actor`、`request_id`、`expected_version`、`idempotency_key`；重要确认绑定草案摘要。查询接口支持 `as_of`，返回可见版本、证据、反例及缺失原因。

验收：同一公司在两池中复用同一逻辑版本及财务快照；已核验的合并收入、成本、现金流不再重新录入；未核验字符串来源不能生成正式事实；财报跨期、不同币种、未知股数、累计/单季错用均被测试覆盖；历史截止之前的补录不可见；缺少分项仅阻断依赖它的计算。

---

## 7. W3：通用估值与机会比较

### 7.1 设计目标与估值分层

W3 复用现有 `opportunities.py` 的纯 DCF 计算，接入 W2 标准财务事实，增加假设版本、正式估值记录和多维比较。保留已有行业模型及乳业深度模型，不再实现第三套不兼容的财务输入体系。

| 级别 | 模型及输出 | 正式计算的最低要求 |
| --- | --- | --- |
| L1 | 年度/TTM/正常化 PE、适用 FCF 收益率、EV/EBITDA、ROIC；历史分位按需 | 标的身份、期间及相关指标证据；依赖价格 / FX 的指标才要求对应报价；可保存已核验指标，不要求三情景、WACC 或 Thesis；各项独立降级 |
| L2 | R1：一种适用三情景模型与敏感性；R2：持有回报；反向估值按需 | 统一事实快照、可追溯假设、适用模型、股数、权益桥接、报价及所需 FX；不强迫 L1 补齐 L2 字段 |
| L3 | 分业务三表模型、周期正常化或特殊行业模型 | 同一事实契约，附行业专门的证据与勾稽要求 |

金融机构、负权益、复杂股权结构或持续负终端现金流等不适用通用 FCFF 时，标记 `unsupported_model` 或 `distress_valuation_required`；允许单独的适用模型扩展，但不得以缺字段的 0 或强行正终值生成虚假安全边际。周期公司使用正常化盈利与现金流情景；不得自动将景气峰值外推为永续水平。

### 7.2 估值记录与版本

| 表（建议名） | 字段与约束 |
| --- | --- |
| `research_assumption_set` | `assumption_id`, `version`, `company_id`, `primary_thesis_ref` / `related_thesis_refs`, `financial_snapshot_id`, `formed_at`, `recorded_at`, `actor`, `model_id/version`, `assumptions_json`, `rationale`, `invalidation`, `status`, `content_hash`；每版不可变 |
| `research_valuation_run` | `valuation_id`, `security_id`, `company_id`, `financial_snapshot_id`, `assumption_id/version`, `primary_thesis_ref` / `related_thesis_refs`（VersionRef；L1 可空）, `as_of`, `valuation_at`, `recorded_at`, `model_id/version`, `market_context_ref`, `input_hash`, `result_hash`, `inputs_json`, `results_json`, `analysis_level`, `computation_status`, `actor`, `supersedes`；保存精确运行输入及结果；L1 的 assumption_ref 可空 |
| `research_valuation_review` | `valuation_id`, `review_version`, `outcome`, `note`, `actor`, `recorded_at`, `evidence_refs`；人工确认/撤回以新事件记录 |

每份 run 带 `analysis_level`。L1 正式指标要求对应事实、公式、价格及核验可用，不要求未来假设或三情景；其可信度仍来自被引用的核验决定。L2/L3 的正式情景估值还要求适用模型、明确假设及人工确认；可并列 L1 研究指标，但不能凭一个正式 PE 就进入 L2 机会成本候选。

不可变 run 仅保存产生时的 `computation_status=draft/blocked/computed`。审核为追加 review 事件，当前界面按查询截止派生 `reviewed/rejected`；不能为了改状态 UPDATE 已封存 run。`stale/superseded/incomparable` 也由依赖与截止计算。reviewed 不代表预测兑现。旧 run 永不被新价格覆盖；重新计算形成新 run。

模型注册表至少保存模型 ID、版本、适用行业、输入字段、币种、公式说明、数值边界及结果契约。模型升级不修改旧版本输入；若旧模型已不可执行，历史页面仍显示原结果和校验摘要，重算返回明确 `model_version_unavailable`，不能悄悄使用最新版替代。

### 7.3 统一估值编排流程

```mermaid
sequenceDiagram
    participant UI as CLI / 本机 Web
    participant A as ValuationService
    participant I as 事实与市场读取
    participant D as 纯估值模型
    participant S as ResearchStore
    UI->>A: 预览证券、截止、模型、假设
    A->>I: 读取证据、核验版本和市场数据
    I-->>A: 输入 manifest 与候选快照
    A->>D: 按固定版本计算
    D-->>A: 结果、限制及敏感性
    A-->>UI: 预览摘要和缺口
    UI->>A: 确认摘要与幂等键
    A->>A: 权限、版本和结果复核
    A->>S: 原子提交快照、结果、审核、审计及回执
    A-->>UI: 持久化引用
```

估值预览无写入、无隐式网络请求，返回 `PreviewBundle = {schema_version, analysis_mode, input_manifest, candidate_snapshots, computed_result, expected_heads, confirmation_digest}`。已有快照使用 VersionRef；新解析的财务 / 市场候选快照只存在内存，用内容 hash 标识，不返回伪装已落库的 ID。GET / preview 前后业务表和审计表行数不变。

确认复用 §3.1.3 命令协议，在同一研究库事务中校验权限、回执、摘要、依赖头、证据和核验时点；按绑定输入重新执行确定性计算，不能相信客户端传回的 computed_result。随后原子保存 / 复用候选快照、run、审核、业务审计和命令回执。依赖变化返回 version_conflict；失败整体回滚；重复确认返回原 ID。真实文件如需归档，先在事务外完成内容寻址存放和字节校验，再提交引用；事务内不联网，失败只可能留下可清理的未引用原件。

确认后的回执给出预览摘要到持久 VersionRef 的对应关系，服务器新 ID / 提交时间不改变已确认的计算输入。有意引用历史快照可保存为历史分析，但不得混入当前候选比较；其保存时间不能倒填成过去。

旧的 `ledger research opportunities --input FILE` 和 `/api/v1/research/opportunities` 保留独立情景实验语义，默认标注 `draft / unbound`，不因输入格式通过就进入正式研究池排序。现有 `sector-valuation` 和乳业估值输出通过适配器映射到统一结果契约，不丢失其专有明细。

### 7.4 数学、时间与权益桥接

#### 7.4.1 相对估值及历史分位

- 分开发行人和证券口径：`issuer_blended_pe_ttm = total_equity_market_cap / profit_attributable_to_ordinary_ttm`；`security_pe_ttm_basic/diluted = security_price / compatible_EPS_ttm_in_quote_currency`。证券卡使用对应证券 PE，集团混合 PE 单列。年度、TTM、预测、正常化及基本 / 稀释口径分列；分母非正、TTM 不足四个可比季度且不能由年度与累计推导、盈利权利或币种不明时，对应指标留空。证券 PE 的定义见 [HKEX 股票 FAQ](https://www.hkex.com.hk/global/exchange/faq/products/securities/equity-securites?sc_lang=en)。
- `market_EV = total_equity_market_cap + debt_claim_value + minority_claim_value + other_claim_value - non_operating_asset_value`；调整项采用 §7.4.2 的 BridgeItem 计量，租赁与 EBITDA / 现金流口径一致。市场 EV 与 DCF 运营 EV 分开命名；股数和币种匹配。
- `FCFF_yield = trailing_FCFF / market_EV`；`FCFE_yield = trailing_FCFE / total_equity_market_cap`。分子分母不可交叉，分母非正留空。负现金流可展示真实负值。
- A/H 同权股份的集团总市值使用各股类价格 × 各自实际在外股数，经同币种汇总；不能用一个市场的价格乘全部股数。证券 PE 使用对应价格与同权 EPS，不能把集团混合 PE 复制给 A/H 两端。EPS 期间加权股数、拆股调整与估值日实际股数分别保存；股数变化时价格 / EPS 与总市值 / 利润可以不同，不强行混用分母使其相等。
- 单股内在价值按经济权利分配普通股权益并采用明确的潜在稀释处理策略，再换成报价币种。一侧股价缺失只阻断依赖全部股类市值的指标；另一侧证券 PE 如证据完整仍可展示。身份、盈利权利、优先股、期权、可转债等覆盖不明时，阻断依赖其分配的正式每股估值，不假定不存在。
- 历史估值分位定义 `count(sample<=current)/n`，采样频率固定，返回样本数量、起止日期、有效率及方法版本。保留旧五个年度 PE 样本作为 `annual_sample_percentile`；新增五年按月采样（目标 60 个、建议至少 48 个有效月度观察才展示“近五年月度分位”，不足时标注短样本，不输出同名正式指标）。按 §3.1.1 明确选择 recorded_state 或 public_information_reconstruction；每个 observation_at 使用当时公开的对应版本利润、股数和价格，不用今天的 TTM 回算历史。初次补录可生成有重建标记的统计，但不能出现在过去的真实决策记录。复权价格与股本变化口径统一；上市不足五年明确实际跨度。未实现或无可靠数据时缺项，不阻塞 R1。

#### 7.4.2 通用 FCFF DCF

统一将估值日作为现金流折现起点，不把财报期末默认当成估值日。显式预测包含现金流金额和现金流日期或明确的剩余年度分数。若估值时点在财年中，已发生期间现金流不能再次计入未来 FCFF；使用剩余期间预测及后续完整年度，或明确采用从估值日开始的滚动 12 个月模型。两种口径不得混用。

首版通用模型仅接受 `cashflow_type=FCFF`、`price_basis=nominal`、`tax_basis=after_operating_tax`。model_currency、现金流货币、WACC 和终值 g 的货币基础一致；WACC 与 g 为同一名义口径的有效年率，WACC 为相应税后资本成本。保存参数评估日、来源或人工理由、资本结构与风险假设。不能按上市地直接选择 WACC，也不能用最后一次 FX 换算补救前面名义 / 实际或币种混用。未支持的实际口径返回 unsupported_basis；未来若增加实际模型，需明确通胀与全链条转换。依据见 [Damodaran Chapter 5 §8–9](https://pages.stern.nyu.edu/~adamodar/New_Home_Page/AppldCF/derivn/ch5deriv.html)。

```text
EV = Σ FCFF_i / (1 + WACC)^t_i + TV / (1 + WACC)^t_terminal
TV = FCFF_next / (WACC - g)
Equity = EV + non_operating_assets - debt - minority - other_senior_claims
PerShare = class_allocated_equity / eligible_outstanding_shares
MarginOfSafety = 1 - market_price / fair_value
Upside = fair_value / market_price - 1
```

`t_i` 自 `valuation_at` 到现金流发生日期，采用明确约定的日计数（首版可用实际天数/365 或整年滚动模型；同一次比较统一）；终值以最后显式现金流日为锚。不能用安全边际直接代替上涨空间。若企业价值或普通股权益非正，保留有符号的诊断残值，普通股每股估值置空，采用既有 distress 处理原则。所有金额先在模型计价币种完成计算，再换算到报价币种。

终值需满足 `WACC > g`、`WACC > 0`、`g > -1`，并有可持续正的正常化 FCFF。首版可保留当前以第三年 FCFF 推导下一年终值的模型，但必须明确这是外推假设，显示终值占 EV 比例；不能把异常第三年现金流自动视为可持续水平。进阶 L2/L3 支持 `terminal_Nopat × (1 - g/terminal_ROIC)` 等稳态再投资约束，所需参数不足时保持旧模型类型或降级，而不伪造 ROIC。

权益桥接使用独立 `BridgeItem`：`claim_or_asset_id`、业务范围、金额 / 币种、计量日、`value_basis=market/estimated_economic/book_proxy`、事实 / 假设 VersionRef、调整方向、是否已计入 FCFF、理由及敏感性。原财报账面值不能因为字段同名就变成已核验市场价值。合并 FCFF 已覆盖的子公司资产不能再次加回；少数股东权益按相同合并范围扣除。经营必需现金、受限现金与非经营可用现金分开，不能无条件把全部现金加回。

少数权益、债务或非经营资产采用账面代理时，必须人工批准、标注局限及敏感性；无可靠估计时允许降级。期权、认股权证、可转债等按声明支持的方法处理；权利价值扣除与股数稀释不得随意双算，可转债的债务与转换后权益也不能重复计量。首版未支持的结构继续 unsupported，不新增完整期权平台。既定非正运营 EV / 普通股权益的保守边界保留，诊断不进入普通安全边际排序。权益范围说明参见 [Damodaran 每股价值桥接](https://pages.stern.nyu.edu/adamodar/New_Home_Page/littlebook/valuepershare.htm)。

预测参数记录经营驱动、利润率、税、资本开支、营运资本和再投资的依据。用户手动输入 FCFF 可用于 L2，但需附推导说明及与历史事实的差异；并列展示假设来源、WACC 与增长率敏感性、终值贡献。敏感性至少包含 WACC ±100bp 和 g ±50bp（不合法组合返回空及原因），再支持关键经营驱动扰动。高终值依赖应作为风险提示，不以单一固定百分比自动否决。

### 7.5 三情景、预期回报与反向估值

建议输入契约（纯合成、数字仅用于说明结构）：

```json
{
  "schema_version": 1,
  "security_id": "synthetic-security-001",
  "financial_snapshot_id": "synthetic-snapshot-001",
  "primary_thesis_ref": {"object_type": "thesis", "object_id": "synthetic-thesis-001", "version": 2, "content_hash": "synthetic-placeholder"},
  "valuation_at": "2026-12-11T08:00:00Z",
  "as_of": "2026-12-11T09:00:00Z",
  "model": {"id": "fcff-rolling", "version": 1},
  "forecast_basis": "rolling_12_months_from_valuation_at",
  "cashflow_type": "FCFF",
  "model_currency": "CNY",
  "price_basis": "nominal",
  "tax_basis": "after_operating_tax",
  "discount_basis": {"currency": "CNY", "price_basis": "nominal", "wacc_tax_basis": "after_tax", "rate_convention": "effective_annual"},
  "assumption_formed_at": "2026-12-11T08:30:00Z",
  "cases": {
    "bear": {"fcff": ["80", "75", "85"], "wacc": "0.12", "g": "0.01", "rationale": "synthetic"},
    "base": {"fcff": ["100", "110", "120"], "wacc": "0.10", "g": "0.02", "rationale": "synthetic"},
    "bull": {"fcff": ["110", "130", "145"], "wacc": "0.09", "g": "0.025", "rationale": "synthetic"}
  }
}
```

实际输入还需绑定不可变市场上下文及财务快照、模型货币、权益桥接、各股类分配、预测失效条件。API 以结构化 `required_fields` / `missing` 列表引导填写，不要求一次手写完整 JSON。不能为满足三情景而任意生成乐观或悲观数字。情景倒置或无经济含义时拒绝正式排序，保留诊断；不提供未经校准的精确情景概率，除非用户显式给出有依据的权重并标为主观假设。

条件持有回报独立于 DCF 安全边际，R2 使用；R1 不强制填报。输入明确起止日期、初始数量、账户本位币、公司行动及分配处理策略。简单式仅适用于期间**无追加外部本金，且股份数量与现金去向可追踪**的情景。以同一初始投资单位计算：

```text
TerminalWealth_base = q_H × exit_price_H × FX_H
                      + terminal_value_of_net_distributions_base
                      - exit_cost_base
TotalReturn_H = TerminalWealth_base / initial_outlay_base - 1
AnnualizedEquivalent = (1 + TotalReturn_H)^(1/H) - 1
```

`q_H` 为拆合股后期末数量；新买入方案 initial_outlay_base 包含买入与换汇成本，既有持仓机会成本采用 §8.4 的共同当前资本锚点。H>0、起始资本>0；终值财富为负时仍可显示诊断损失，但不输出无实数意义的简单等效年化。单股入场价 / 退出价之比只适用于股份未变或已经按同一初始份额归一化的特例；不得同时使用包含分红再投资的复权收益与额外现金分红。

分配逐笔记录日期、税后金额、货币与去向。未再投资且留在外币账户至期末，用情景期末 FX；收款即换成本位币，则用该期情景 FX，后续现金利息是否为零显式说明。不要用今天 FX 替代未来路径。退出价格须为持有期末价值 / 倍数假设，不能直接把今天 DCF 公允价值当作三年目标价。回购影响已进入股数或每股增长时，不再加作持有人收到的现金。

供股 / 配股需要追加外部本金时返回 additional_capital_model_required，或由另行验收的完整资金流模型处理；仅把追加现金列入分子不能修复简单回报率。按日期计算的 IRR 属于不同模型，须处理无解 / 多解，不能把简单年化冒充 IRR。缺退出、股数变化、分配或必要未来 FX 假设时回报留空。结果只称“条件情景回报”。

反向 DCF 为按需增强；首次实现只解一个有明确业务含义的参数（例如正常化现金流或未来三年增长率），其他参数固定，给出搜索区间与求解残差；没有单调区间、无解或多解时返回限制。目的在于揭示市场价格需要何种假设，而不是从价格倒推出确定的未来增长率。

### 7.6 多维机会比较

默认不计算单一总分。查询结果按研究优先级、证据状态分区，可切换排序指标；正式比较与初筛区隔离。

| 维度 | 输出 | 降级规则 |
| --- | --- | --- |
| 经营质量 | ROIC、利润率、现金转化、负债及资产质量 | 缺证据显示未知，不按零扣分 |
| 成长 | 正常化盈利/每股 FCF、驱动与可持续性 | 不可比期间不算增长 |
| 估值 | 各类 PE/收益率、历史分位、三情景、敏感性 | 估值无效只显示可用 L1 指标 |
| 可信度 | 事实、假设、冲突、来源、更新时间 | 草案不进入正式估值区 |
| 组合适配 | 持有期限、相关敞口、风险与机会成本 | 账户未知只做研究比较，不给组合结论 |

默认“估值吸引力”排序可以按基准安全边际，但同时展示悲观情景、证据状态和估值日期，不再命名为综合投资优先级。若以后引入综合评分，必须单独版本化、可解释、经过验证，明确未知项与硬门槛，不允许随意重分配缺失权重。

### 7.7 估值验收与反例

以下数字均为合成算例，隔离验证口径，不代表任何公司预测或市场报价。

| 用例 | 合成输入 | 必须结果 |
| --- | --- | --- |
| FCFE 净借款 | 已扣现金利息 CFO=100，capex=50，新借款现金=20，还本=0，无其他调整 | FCFE=70；即使现金增加70、净债务变化为−50，也不能算成0 |
| 非现金负债变动 | 只有债务汇兑账面增加20，无借还款现金 | 净借款现金流为0 |
| CFO 分类 | 同一经济事项，利息分别在经营 / 融资现金流列示 | 归一化后 FCFE 一致，利息只扣一次 |
| A/H 两层 PE | 同权各100股，期间股数不变，同币种价格20 / 10，普通股 TTM 利润200 | A证券PE=20，H证券PE=10，集团混合PE=15 |
| 折现率口径 | 人民币名义税后 FCFF，WACC 标为港元或实际口径 | 拒绝正式计算并指出字段冲突 |
| 桥接计量 | 合并运营EV=200，少数权益经济估计80、账面20，无其他调整 | 经济估计普通股权益120；账面代理若批准为180，明确标代理和60的差异 |
| 拆股 | 初始1股×100，一拆二后2股×50，无费用和分配 | 总回报0%，不能−50% |
| 现金分红 | 初始100，合成期末价90，税后分红10，无费用 | 总回报0%，不再加复权收益 |
| 外汇路径 | 本币价格不变、无分配 / 费用，期末每单位报价币可换本位币减少10% | 本位币回报−10% |
| 追加本金 | 配股需期中追加资金，完整资金流模型未实现 | 相关回报为空并说明原因 |
| 当前机会成本 | 仅历史成本不同；当前资本、未来情景和费用相同，本例无成本相关税费 | 未来比较相同，历史盈亏不同 |

上述回报类算例随 R2 启用；R1 对未支持项正确降级，不伪造通过。

- 使用已登记财报自动读取合并基准与可用指标；输入事实的来源回执能点击或通过 CLI 复查，无需重复录入。
- 三年恒定 FCFF=10、WACC=10%、g=0、无权益调整时 EV=100；10 股每股价值=10。价格 8 时安全边际 20%、上涨空间 25%，二者不能混淆。以 Decimal 独立复算。不同折现日期另设手算样本。
- 负的中间期 FCFF 合法；非正终值、非正权益、WACC≤g、缺股数、币种错误、无效股类权益、情景倒置均不会进入正式安全边际排序。
- TTM、年度、预测、正常化 PE 分开；五年度样本不会被标为五年月度分位；分位样本泄漏、缺季度、重述口径变化均通过反例。
- 同一 run 的输入、输出摘要及模型版本可复现，财报/逻辑更新后生成新版本；旧记录可查。CLI/Web 返回相同结果。

---

## 8. W4：市场上下文、港股支持与组合复核

### 8.1 港股分层支持，禁止一次性解除交易限制

目前 `universe.py` 的主交易资格仍拒绝港股。先实现研究层与组合风险层，待真实业务覆盖验收后才扩展执行路径。**不得只删除 `unsupported_exchange_v1` 就宣告支持港股。**

| 支持层 | 本轮目标 | 开放条件 |
| --- | --- | --- |
| HK-R（Research） | R1：证券身份、报价、FX、股类及估值研究 | 标识/币种/时点和股数来源校验 |
| HK-P（Portfolio） | R2：声明支持范围内的多币种持仓、净值、敞口与机会成本 | 对账、市场日历、价格、公司行动、汇率均可审计 |
| HK-E（Execution support） | 后续独立提案：主池冻结、资格、费用、决策与回放 | 独立端到端验收；人工批准后才启用；永不自动下单 |

W4 按 §0.1 分交付：R1 完成声明范围内 HK-R 及全持仓缺口展示，R2 才验收 HK-P。HK-E 只登记独立开放条件，不是 R1–R3 的隐含开发任务，现有禁止执行状态保持。真实券商对账、结算或公司行动证据不齐时，只能声明已核验的研究能力，不能用合成测试冒充完整组合或实盘支持。

### 8.2 MarketContext 与交易日历

| 结构 | 关键字段 |
| --- | --- |
| `QuoteObservation` | `security_id`, `quote_at`, `recorded_at`, `known_at`, `price`, `currency`, `quote_type`（close/intraday）, `session_id`, `adjustment_basis`, `source_ref`, `verification_status` |
| `FxObservation` | `base_ccy`, `quote_ccy`, `rate`, `rate_at`, `rate_type`, `known_at`, `recorded_at`, `source_ref`, `verification_status` |
| `MarketSession` | `exchange`, `local_trade_date`, `open/close`, `session_intervals`, `status`, `calendar_version`, `source_ref`, `known_at`, `recorded_at` |
| `CorporateActionCoverage` | `security_id`, `coverage_start/end`, `event_refs`, `reconciled_at`, `coverage_status`, `source_ref` |
| `MarketContextSnapshot` | `context_id`, `as_of`, `valuation_at`, `quote_refs`, `fx_refs`, `calendar_refs`, `action_coverage_refs`, `policy_version`, `status`, `input_hash` |

下述市场结构均须有不可变 observation / version ID、content_hash 及可按 cutoff 解析的 verification_ref；status 是当次可用性投影，不能省略来源核验时间。复用已有 `market_prices`、`exchange_calendar`、公司行动和 FX 观测，新增适配器或缺字段迁移，不另存重复价格事实。交易日由经过核验的 SSE/SZSE/HKEX 交易所日历及适用渠道日历判定；港股通资格与香港市场是否开市是不同问题。日期、半日市、休市、停牌、午间休市与渠道限制分别处理。对未知日历不得自动按工作日判开市。

定义三个独立时点：`quote_at <= known_at/recorded_at <= as_of`（特殊来源的时间关系需解释）；FX 同样在 cutoff 前可见。不同证券可以采用同一观察基准下的最近已完成交易时段，不要求时间精确到同一微秒。估值比较标明跨市场收盘差及 FX 定价方式；使用收盘价做长期研究时不要求当前市场为 open。

建议初始策略（版本化工程参数，须以真实数据适配后确认）：

| 场景 | 可接受数据 | 不可接受情形 |
| --- | --- | --- |
| 日终研究 | 各自市场最近已完成且已核验的收盘价；FX 按其来源日历选择 cutoff 前最近应发布的一期 | 价或 FX 晚于 cutoff；错过应有发布 / 交易时段且未说明；因周末没有新定盘而伪造当天 FX |
| 日内研究（可选） | 明确来源和延迟，建议价与 FX 最大时差 15 分钟 | 不同市场错开且无可比说明；延迟/行情类型未知 |
| 组合净值 | 与账本快照估值时点一致的行情和 FX，转换币种明确 | 以当日研究价改写历史净值；无法核对币种或 FX |
| 决策执行辅助 | 已核验适用交易日历、渠道资格、公司行动、费用及账户权限 | 仅凭输入 `session=open` 或 `actions_reconciled=true` |

FX 方向统一定义 `quote_currency units per 1 base_currency`；CNY→HKD 乘该汇率，HKD→CNY 除以该汇率。涉及汇率双边报价或成交成本时明确买卖方向、点差和费用。没有有效 FX 时禁止汇总不同币种，不可默认为 1。停牌价格可作为带日期的参考估值，但不代表可执行。

### 8.3 多币种账户风险与估值

账本仍为资产、现金、负债、成交和持仓事实源。针对港股补齐：各币种现金/融资余额、证券报价及持仓币种、交易与结算日期、股息税费、公司行动、汇率及账户基准币种。

组合复核读取账本已核验快照，不用研究报价偷偷替换真实账户净值。若既有账本仍只可靠支持 CNY 汇总，则首先创建明确的只读多币种研究投影；如需升级账本 schema 或重建会计口径，单独审查迁移及对账，确保原签名家庭快照继续兼容。不能将港币金额直接加进人民币资产。

组合基准币种下：

```text
MV_base_i = quantity_i × quote_price_i × FX(quote_ccy -> base_ccy)
NAV_base = Σ MV_base + Σ Cash_base + other_verified_assets - Σ verified_liabilities_base
Weight_i = MV_base_i / NAV_base
GrossEquityExposure = Σ |equity_MV_base_i| / NAV_base
```

仅在完整资产、负债、现金和估值时点已核对且 NAV>0 时计算权重。部分币种缺失时保持总净值/权重未知，展示已知分项和覆盖率，不把缺资产、融资或现金当成 0。风险分组可能重叠，不应声称相加等于全部组合。汇率风险按证券计价、实际经营暴露和货币负债分别列示；公司收入货币与报价币种不是同一概念。

新增会计支持必须验证公司行动（现金分红、送股/拆合股、供股/配股、退市等）、跨币种现金流、融资利息、交易费用、结算滞后与现金入出。没有可靠来源的事件标记不完整；保持老回放及纪律评分语义，不能用新增研究结果填补会计缺失。

### 8.4 PortfolioReview：从个股比较到组合判断

| 对象 | 关键字段 |
| --- | --- |
| `research_portfolio_review` | `review_id`, `ledger_identity`, `account_ref`, `account_snapshot_ref/hash`, `ledger_cutoff`, `research_cutoff`, `market_context_ref`, `risk_rule_ref/hash`, `policy_version`, `recorded_at`, `input_hash`, `status`, `coverage_summary` |
| `research_portfolio_review_position` | `review_id`, `security_id`（未识别可空）, `ledger_symbol`, `quantity`, `weight`, `primary_thesis_ref`, `applicable_thesis_refs`, `unresolved_conflict_refs`, `valuation_ref`, `review_status`, `limitations`, `risk_exposure`, `comparison_refs` |
| `research_portfolio_comparison` | `review_id`, `holding_security_id`, `candidate_security_id`, `holding_valuation_ref`, `candidate_valuation_ref`, `horizon`, `cost_assumptions`, `return_scenarios`, `risk_before/after`, `status`, `limitations` |

正式复核保存账本与研究快照 VersionRef，而不是第二套持仓事实源。同库模式用同一个只读事务组装；双库分别固定只读事务，manifest 保存两个逻辑库标识、输入摘要及截止，不声称跨库原子一致。无法证明所需输入可对齐则 incomplete；确认时检查研究依赖头与账本快照标识，变更后重试或明确保存历史分析。

`holding-review` 默认只读预览，返回 manifest、覆盖率、限制和 confirmation_digest；提供 CLI `holding-review ... --confirm DIGEST`（或等价 confirm 命令）原子保存 PortfolioReview、引用、比较结果、审计与命令回执。GET 只能读已保存记录或明确标注的临时结果；临时结果无持久 review_id。R1 可保存不含完整机会成本的部分复核，但不得伪称账户数据完整；R2 才开放通过验收的组合比较。Web 确认 POST 可后置，CLI 保存路径不能省略。现有 `holding_research --input` 继续为草案，不改变真实账本。

复核步骤：

1. 显式选择账户、研究截止、最近已完成的可靠账本日；日内账本未完结时不得冒充实时持仓。取用 `holdings_at()`、`positions()`、`risk_view()` 或升级后的多币种对应服务。交易日参考使用对应市场与账户覆盖，不一律以 SSE 日历推断港股快照新鲜度。
2. 全量遍历已知持仓，而不是只遍历估值 JSON。匹配统一证券身份；未识别、未覆盖、重复映射独立列明，不隐藏数量和可用数据。研究卡缺失不影响账本事实展示。
3. 依 §6.1.1 显式绑定主逻辑，同时展示全部适用逻辑、反例、待复核事件及最新可用估值；没有正式 L2 时仅显示 L1 或缺口。过期或已被否定的依赖不能静默参加正式比较。
4. 候选必须处于 `candidate_review`（或经人工指定的等价阶段），存在适用且已复核的逻辑和估值、有效行情及研究期限。仅为 draft、证伪、重大冲突待审或证据不足的公司可显示研究线索，不进入正式机会成本候选。该门槛不是交易许可。
5. R2 机会比较以复核当时同一份资本、同持有期和同本位币为起点，比较继续持有与替换的期末财富 / 净回报。明确资本锚点是当前标记价值或可变现价值，两方案保持一致；历史买入成本只用于历史盈亏或依法与成本相关的税费，不直接做未来回报分母。替换方案计入卖旧、换汇、买新、期末退出的费用 / 税 / 滑点与剩余现金；继续持有不虚构再次买入费。默认以当前标记价值为共同资本锚点，卖旧费用仅在替换现金流扣一次；若选择净可变现价值，已在资本锚点扣除的费用不得再次扣，费用记录标明计入位置。成本不明则 incomplete。按相同共同驱动或明确配对的情景列出回报差，不把两家公司同名 bear/base/bull 当作统计联合事件。可展示多个候选，不只选最大安全边际。
6. 对用户显式提出的替换额度，将步骤 5 的数量、实际交易现金流与剩余现金交给现有风险引擎，在不可变复制状态上做 what-if：交易费用、可用现金/融资、整手限制（如适用）、行业集中度、币种敞口、压力情景、原风控规则。研究模型不得自动决定替换额度。缺实际执行费用、风险输入或追加本金模型时，模拟标为 incomplete。历史成本改变但当前资本、情景和适用费用不变时，未来机会比较应不变。
7. 若账户硬红线、行情陈旧、仓位不完整、权限未知，仍可浏览纯个股研究，但禁止给出可执行的组合结论。真实交易权限只由现有执行域管理。

### 8.4.1 研究上下文导出与既有决策的衔接

R1 提供 `ResearchContextExport`，从已保存的 PortfolioReview 或适用研究记录生成只读导出，包含 schema/version、context_hash、generated_at、输入 cutoff、公司 / 证券映射、主 / 相关逻辑、事实与核验、估值、账本快照及风险规则的 VersionRef，以及覆盖率和限制。缺少账户或估值时保留空值与原因，不能让导出比来源更完整。导出按冻结引用读取，不重新选最新版本；该上下文用于人工复核，不是交易授权。

建议 CLI `research context-export --review ID --output FILE`。用户可以在既有决策流程支持的备注 / 证据字段中引用 context_hash；如当前冻结协议不支持外部引用，先保留本地导出和人工记录，不强行改写 decision_snapshots。R1 不建设绩效归因或自动改判系统；经营兑现 / 预测偏差与真实决策归因列为后续演进，需独立定义观察窗、基准与因果限制。

### 8.5 组合预期回报与压力测试

组合回报展示覆盖率与情景。仅在资产、负债、现金、权重及所需估值假设齐全时，才可展示完整组合条件回报；否则展示已覆盖部分的敞口和贡献（不得称为整体预期回报）。存在杠杆时，收益相对净资产的计算需包含融资利息及负债变化，不能简单用股票权重乘回报再把现金和债务忽略。以同一个持有期和本位币比较，汇率变化纳入情景。不同证券的情景相关性需说明；将所有个股乐观情景相加仅为极端条件测试，不是概率预测。

R2 首次提供压力测试时采用明确的用户输入（如行业下跌、汇率变化、融资成本变化），复用已有风险评估，输出压力前后 NAV、现金比例、股票/净值比例及越线原因，不声称测得统计意义上的 VaR。风险变化不改变真实持仓。

### 8.6 港股与组合验收

- 周六提供伪造 `session=open` 的输入，不会被核验为真实交易时段；非交易日仍允许使用最近合法收盘数据进行长期研究。缺日历、停牌、半日市、港股通关闭等分别覆盖。
- 用合成账户验证 1 HKD=0.9 CNY、港股市值 1,000 HKD、人民币现金 200、负债 100 CNY：仅在无其他资产负债且全部已核验时，NAV=1,000 CNY、持仓权重=90%。删除 FX 后权重和总净值为空，不得变成 1,100。
- 对同一真实账本快照，旧会计、对账及签名汇总结果不因研究导入而改变。A 股已有冻结、回放及风控结果保持兼容。
- 每只已知持仓在复核页有且只有一条身份明确的主记录（歧义另列）；无估值持仓可见；不完整账本不产生候选替换结论；草案或被证伪的逻辑不能进入正式候选比较。
- 港股执行开关默认关闭；只有经过市场日历、渠道资格、币种现金、手续费、公司行动、融资、成交回放、冻结及真实对账的完整测试后，才能另行审议开放。若未达到，应在发布说明中明确“研究/组合部分支持，交易资格仍关闭”。

---

## 9. W5：统一公司详情、研究队列与今日决策

### 9.1 页面与交互设计

不优先引入新前端框架。复用现有 FastAPI + Jinja + 静态 CSS，读取统一应用 DTO；现有页面逐步改造，不新增多个相似的“总览”。本机可先保持 CLI 为正式写入入口，页面至少能直接读取已持久化结果，不要求日常使用手工拼接 JSON。远程模式按 W0 批准的只读投影运行。

| 入口 | 必需内容 | 交互 |
| --- | --- | --- |
| 今日 `/` | 账户风险与数据日期、重要基本面变化、持仓待复核、候选估值、风险提示 | 直接跳到公司/逻辑/证据；可切换账户与历史截止；无变化时明确无重要事项或监控覆盖不足 |
| 股票池 `/research/pools` | 池、分级、研究阶段、共享公司档案、最新逻辑及估值覆盖 | 筛选、搜索、去重视图、跳转公司；显示源版本；导入仍可 CLI 预览确认 |
| 公司详情 `/research/companies/{security_id}` | 公司身份、其他上市证券、商业模式、逻辑、财务质量、估值、公告、历史版本 | 查看原证据、比较版本、打开估值草案；身份/股类未验证醒目显示 |
| 机会 `/research/opportunities` | 已核验 L1 指标、研究等级、可用 L2 三情景与可信度、估值缺口 | 默认已保存记录，支持按指标/行业/日期排序；保留独立 JSON 实验作为高级入口 |
| 持仓 `/portfolio` 或账户子页 | 全量已知持仓、风险与数据时点、逻辑状态、估值覆盖、候选比较 | 查看未覆盖原因、情景对照；显式模拟替换，不触发交易 |
| 公告复核 `/research/reviews` | 受影响逻辑、重要性、原文及事实、是否需估值更新 | 合并重复事项；人工确认、排除、修订；历史可查看 |
| 行业与宏观 | 现有框架、指标及数据复核 | 保留原功能；由公司详情引用；不把“已复核条数”当作投资信号 |

### 9.2 首页读模型

```json
{
  "as_of": "2026-12-12T08:00:00Z",
  "account": {"reference": "synthetic", "snapshot_date": null, "risk_status": "unknown"},
  "coverage": {"holding_count": null, "thesis_covered": 0, "valuation_covered": 0, "status": "unknown"},
  "material_changes": [],
  "holding_reviews": [],
  "opportunities": [],
  "data_gaps": [{"code": "snapshot_missing", "action": "导入并核对账本"}],
  "monitoring_status": "incomplete"
}
```

`material_changes` 为空且监控范围未建立时，文案必须为“监控覆盖不足，尚无法判断是否有重要变化”，不能显示“暂无重大变化”。真实无持仓与持仓未知也要明确区分。首页优先展示阻断、受挑战逻辑和重大事项，再展示研究机会；原数据健康区保持入口但不主导整个页面。

页面只展示适当精度及单位，详细页保留来源、截止时点、限制和原始 Decimal。0% 安全边际、0 元现金流是真实值，不因模板 truthiness 被显示为“不可用”。HTML 中不应暴露内部文件路径、私有 token 或不必要的原始请求 JSON。大型研究池及复核列表采用分页与查询条件，避免每次请求全量计算所有财报。

### 9.3 统一 API / CLI 契约

以下为建议命名。合法且符合新权限边界的现有 CLI/API 保持兼容或提供废弃周期；原越权远程字段或旁路访问必须关闭，安全修复优先于旧行为兼容，发布说明列出替代的受限 DTO 和迁移方式。新增本机写入口（如实施）必须具有服务端鉴权、CSRF、确认摘要、事务和审计；初版可只开放 CLI 写入，不能只在页面加一个无法持久化的按钮。

| 用例 | 建议 CLI | 建议本机 API |
| --- | --- | --- |
| 公司列表/详情 | `research company-profile --db DB --security ID --as-of T` | GET `/api/v1/research/company-profiles/{security_id}` |
| 身份候审与确认 | `research identity-review --db DB --input FILE [--confirm HASH]` | 首版 CLI 即可 |
| 股票池导入 | 保留 `research pool-import`、`pool-queue` | GET `/api/v1/research/pools`；写入口可后置 |
| Markdown 转换 | `research pool-convert --input FILE --output JSON` | 不需要 |
| 投资逻辑查看/修订 | `research thesis --db DB --id ID --as-of T`；`thesis-import --input FILE [--confirm HASH]` | GET `/api/v1/research/theses/{id}`；POST 草案/确认后置 |
| 财务快照 | `research financial-snapshot --db DB --company ID --as-of T`，默认纯读 manifest | GET `/api/v1/research/financial-snapshots`；首次候选由估值 / 复核确认时原子保存 |
| 正式估值预览/确认 | `research valuation-run --db DB --input FILE [--confirm HASH]` | POST `/api/v1/research/valuations/preview`；确认写入可后置 |
| 查看估值与比较 | `research valuation-list --db DB --as-of T`；`opportunity-list` | GET `/api/v1/research/valuations`；GET `/api/v1/research/opportunity-list` |
| 持仓复核 | `research holding-review --db LEDGER --research-db DB --account ID --as-of T [--confirm DIGEST]`；默认预览，确认保存；`--input` 为旧草案 | GET `/api/v1/research/portfolio-review`（本机纯读）；POST confirm 可后置 |
| 替换情景 | `research portfolio-stress --db LEDGER --research-db DB --input FILE` | POST `/api/v1/research/portfolio-stress/preview` |
| 公告/复核 | 保留 `collect`、`collect-series`、`review-items`、`review-original`；扩展 `review-item` 版本反馈 | GET `/api/v1/research/reviews`；确认写入可后置 |
| 研究上下文导出 | `research context-export --review ID --output FILE`，仅本机私有文件 | 不新增远程下载权限 |
| 今日摘要 | `research cockpit --db LEDGER --research-db DB --account ID --as-of T` | GET `/api/v1/research/cockpit` |

所有读接口默认不写库，包含 `as_of`、数据时点、来源版本和状态；分页接口有稳定排序与可选过滤。输出 DTO 的金额为 Decimal 字符串，未知值为 null，限制可机器读取。对本机、远程和演示应用同一授权层，远程不会自动获得新增 API。CLI 及 Web 使用同一用例；禁止模板独立实现估值或风控计算。

### 9.4 页面验收

在本机启动 `ledger web`，用户无需在页面手工粘贴估值 JSON 即可从股票池进入公司详情、查看已核验财务与已保存估值，再查看持仓复核及新公告。页面明确指出未覆盖的持仓与原因；通过账户切换和历史查询证明不会混用数据。真实缺失、零值、旧估值、来源冲突、停牌、风险阻断、研究库空、账本空均有合理展示。

现有认证、审计、研究报告和历史查询回归通过；普通桌面与窄屏能完成阅读、筛选和定位证据。开发者提交至少一组纯合成场景的截图或自动页面验收记录，不提交个人账户截图。真实本机验证仅保留本地验收结果。

---

## 10. W6：公告与基本面变化的增量自动化

### 10.1 目标：减少研究负担，而不是增加消息量

本章的自动发现、提取、匹配属于 R3。§10.5 的人工核验、修订和依赖估值待复核服务在 R1 的 T15a 先实现：用户导入原件、人工选择公司 / 逻辑并录入有定位的候审事实即可完成反馈。R3 仅替换前段资料发现与排程，不复制审核服务，也不能作为人工闭环的前置条件。

当前 `research_cycle.py` 已具备收件箱、幂等、审计、原文摘要、方向匹配与人工复核。将其扩展为明确的分阶段管道，而不是重建第二个收件箱。自动化按投资逻辑关联与影响程度排序；重要性不足的材料可归档，不占据高优先级队列。

```mermaid
flowchart TD
  D[发现公告 / 官方序列更新] --> A[原件归档与来源识别]
  A --> X[确定性解析 / Agent 抽取草案]
  X --> V{身份、期间、单位、原文可校验?}
  V -->|否| Q[待核验 / 解析错误 / 冲突]
  V -->|是| M[匹配公司、业务、假设与指标]
  M --> I{重要性或显式事件规则命中?}
  I -->|否| L[归档 / 低优先级]
  I -->|是| R[合并复核事项]
  Q --> R
  R --> H[人工确认 / 修订 / 排除]
  H --> T[逻辑或证据版本]
  T --> E[标记依赖估值待复核]
```

### 10.2 采集与事实提取契约

首批来源优先现有官方公开序列、巨潮资讯/交易所及港交所披露渠道、公司投资者关系页面。具体 API、数据授权、访问限制和发布时间在实施时验证；不得假设存在公开无限量 API，不承诺全量自动抓取。离线原文导入作为正式可用的后备路径。仅研究公开资料；不将私人账户信息发送给外部模型。对不支持 PDF 表格解析等情况明确保留人工流程。

| 对象 | 字段与要求 |
| --- | --- |
| `SourceEvent` | `source_id`, `external_id`, `revision`, `company/security/theme refs`, `kind`, `published_at/on`, `received_at`, `original_ref/hash`, `url`, `parser_version`, `ingestion_status` |
| `ExtractionDraft` | `event_id`, `extractor_id/version`, `prompt_version`（可选）, `schema_version`, `facts`, `warnings`, `original_hash`, `created_at`, `status` |
| `ExtractedFact` | `metric_id/version`, `value`, `unit`, `currency`, `period_start/end`, `period_type`, `scope`, `locator`, `quote_excerpt`, `comparable_prior_ref`, `confidence_label`, `verification_status` |
| `ReviewItemVersion` | `review_item_id`, `version`, `event_refs`, `company_id`, `thesis_id/version`, `hypothesis_key`, `fact_refs`, `match_reason`, `materiality`, `status`, `created_at`, `content_hash` |
| `ReviewDecision` | `item_id`, `decision_version`, `base_item_version`, `outcome`, `note`, `actor`, `recorded_at`, `result_fact/thesis_version`, `supersedes` |

原始事件不可覆盖；同来源、同外部 ID 的不同内容必须显式修订或进入冲突，不静默替换。哈希区分原件字节与规范化 JSON 摘要。若材料仅是外部转述，保留原始来源限制。当前 `metric ...` 文本格式继续作为合成测试/兼容导入，但不作为真实原文抽取标准。

Agent 的输入为受控来源原件或摘录，输出严格 JSON schema。不得依据模型生成“看似合理”的页码、利润或来源；`null` 和不确定原因是合法输出。解析器与模型均不可直接写正式逻辑、账户或交易规则。模型可选，核心流程支持人工提取和确定性解析；调用成本、超时、重试、版本、失败及隐私均受应用层约束。

### 10.3 幂等、回查与调度

采集去重键建议为来源 + 外部 ID + 修订标识，并核验原件 hash；同一公告跨渠道转载可通过正式公告 ID 或原件哈希关联，保留所有来源，不把转载作为新事实。事件接收与任务生成可同事务处理；如分步骤执行，则用可恢复任务状态及幂等键防止半完成。每条复核关联键至少包含事件修订、逻辑版本、假设和事实范围，防止跨池复制任务。

支持后加入公司或新逻辑的显式回查：在指定最近窗口（默认建议 90 天，可配置）对已归档事件重新匹配，生成 `backfill` 任务，记录实际发现与关联时点，不冒充当时已处理。历史已经复核的同一事件/逻辑不会重复产生任务；新版本或新事实可触发更新。迟到与更正观测继续采用基线 `refresh_events` 的不可变 ID 反连接策略，不能仅凭时间 watermark 跳过迟到数据。

R3 首次自动化提供本地 CLI 定时入口和可重复执行批次，使用操作系统调度（用户显式配置）即可；不引入常驻分布式调度系统。记录每次运行的来源范围、成功/失败数、最后成功时间、游标或可用批次及限制。使用退避、访问频率限制、失败重试上限；单一来源失败不阻断其他来源，不把失败冒充“没有更新”。在确认自动化稳定前默认 dry-run/候审模式。

### 10.4 重要性过滤算法

自动规则只生成“值得复核”的理由，不宣告投资逻辑真假。顺序：

1. **范围匹配**：事件对应同一经营主体、证券或经人工批准的行业传导边；主题名相同不等于所有公司受影响。业务 scope、指标定义版本和期间相容才进行数值比较。
2. **事实匹配**：区分实际值、预测值、一次性事件、公告修订、重述、管理层意向。订单公告不是收入，中标也不是合同履约；不同期间累计与单季不可直接比较。
3. **触发条件**：使用假设定义的绝对变化、同比/环比、阈值、连续次数或事件类型。基数非正、数据冲突或范围不一致时转人工，不计算假精确变化。没有阈值的旧方向规则仅给候审信号。
4. **影响程度**：标为 high / medium / low / unknown，附原因；优先重大财务重述、公司行动、经营变化、已定义证伪指标、持仓逻辑受挑战或影响估值参数的事件。不得以股价涨跌替代事实。Unknown 不自动丢弃，可在单独待核验区展示。
5. **合并与通知**：同一公司同一假设的多条相近事实汇总为复核事项，原证据仍保留；只有实质新证据、新反例或重要性升级才再次提示。低影响事项可按周汇总。持仓优先和候选优先只影响队列顺序，不影响事实核验。

对于已有宏观数据，`collect-series` 仅关联已知传导边或明确假设；累计值跨月比较、同比率变化、不同年份基数必须按指标定义处理，不能只比较任意相邻数字方向。迟到修订若改变既有判断，应生成新复核版本，而非覆盖历史。

### 10.5 人工复核、逻辑更新与估值失效

保留原 acknowledged/dismissed 语义，新增可版本化结果：`confirmed_support`、`confirmed_challenge`、`insufficient_evidence`、`irrelevant`、`needs_followup`、`correction`。人工确认事实与确认投资逻辑是两项不同操作。系统允许新版本修正旧复核（注明原因），不能直接 UPDATE 原审核意见。

```text
pending -> in_review -> reviewed / dismissed / followup
reviewed -> correction_version (追加，不覆盖)
```

复核服务先校验 item 原版本、证据哈希、当前逻辑版本、操作者和截止时间；若逻辑已被新版本替代，要求人工重基或关联历史，不自动把旧意见覆盖新逻辑。确认某条事实后，可选择支持/挑战某假设，或仅归档。需要更新逻辑时，创建新 ThesisVersion，记录变化原因、依赖证据、证伪条件和后续复核日。对涉及估值依赖的变化，派生 `valuation_review_required`，保留旧估值并标明不能当作最新正式比较；人工重新确认假设后生成新估值。

投资逻辑变化、复核决定和审计在同一研究库事务中完成；独立研究库与账本仍不跨库写入。Agent 无权选择最终 `supported/falsified`、改持仓或交易资格。可用的通知机制只发送用户授权范围内的必要摘要；私人观点、持仓、账户信息默认不出本机。

### 10.6 自动化验收

至少包含以下可重放样本：一份真实公开财报或公司公告、一个官方宏观/行业观测、一个正面变化、一个反例、一个重复转载、一个更正公告、一个不相干主题、一个单位或期间错误、一个缺原文位置、一个跨主题公司、一条迟到观测、一次后入池回查。真实样本仅保留本地原件和核验结果；Git 内使用明确标记的合成输入，不提交私人资料。

核心行为：重复事件不新增重复任务；同一经营主体跨多个池共享事件；来源修订不会抹掉旧判断；不匹配或范围冲突不产生自动证伪；重大反例优先展示；人工审核后能看到新逻辑版本与旧估值待复核标志；没有采集覆盖不能提示“无重大变化”。故障重试、断网、半事务、恶意原文指令与异常模型输出均有测试。

---

## 11. W7：实施计划、验收与发布

### 11.1 开发任务拆分及依赖

下表是建议的 PR / 任务粒度；每个任务须包含代码、回归、说明和明确不做的内容。优先以小提交形成可运行、可回滚的版本，不要求一次提交全部方案。除安全边界外，不因任务名称包含“P1”就跳过必要基座。

| Task | 交付内容与发布 | 依赖 | 可独立验收的结果 |
| --- | --- | --- | --- |
| T00 | 基线、路由、schema、既有测试及差异登记 | 无 | 记录真实 HEAD、支持范围和既有失败 |
| T01 | R0：运行 profile、审计隐私、远程投影及输入限制 | T00 | 直接端点与伪造代理头负例通过，可独立发布 |
| T02 | R1：本次对象的统一迁移、旧表兼容、完整性和恢复 | T00 | 空 v6 和含旧表库可升级；原件与库可完整恢复 |
| T03 | R1：公司 / 证券注册、时态映射及 A/H 人工关联 | T02 | 跨池共享，合法修订可查，未知不强合并 |
| T04 | R1：旧 JSON / Markdown 与池关系 | T03 | 预览、确认、回查不改交易池 |
| T05 | R1：Thesis / Hypothesis、多逻辑选择及指标契约 | T03/T04 | 共享版本、反例不隐藏，旧方向规则保留限制 |
| T06 | R1：最小财务适配、版本引用和核验事件 | T03/T05 | 已有证据复用，局部缺失不阻断其他指标 |
| T07 | R1：适用 L1 与一种 L2 模型、市场输入与口径 | T06 | DCF / FCFE / 股类 / 日期反例通过；原模型可用 |
| T08 | R1：PreviewBundle、命令回执、正式指标 / 情景 run | T05/T07 | 预览零写入，确认原子且幂等，旧输入可复现 |
| T09a | R1：HK-R 身份、日历、报价 / FX / 股类研究上下文 | T03/T07 | A/H 研究可用或明确缺口，不扩张账户权限 |
| T09b | R2：HK-P 多币种账户投影与会计对账 | T09a | 支持范围内总 NAV / 权重正确；不齐则未知 |
| T10a | R1：全已知持仓列示、逻辑 / 估值关联、复核保存和上下文导出 | T08/T09a | 未识别 / 未估值持仓可见，部分结果不会冒充完整组合 |
| T10b | R2：同资本 / 期限净回报比较、费用与风险 what-if | T10a/T09b | 当前资本锚点正确，模拟不写账本，风险可阻断 |
| T11 | R1：公司详情、股票池与机会列表 | T04/T06/T08 | 阅读已保存指标和估值不需要手拼 JSON |
| T12a | R1：今日与持仓阅读、历史 / 账户切换 | T10a/T11/T01 | 显示真实覆盖率与限制；远程规则一致 |
| T12b | R2：组合比较与风险模拟界面 | T10b/T12a | 仅展示已验收范围内的结果 |
| T15a | R1：手工导入 / 关联证据、人工反馈、新逻辑与估值待复核 | T05/T06/T08 | 不依赖自动采集即可闭环；旧记录不改写 |
| T13 | R3：来源适配、候审抽取、原件归档 | T05/T06/T01 | 至少一种合法真实来源可用，失败可见 |
| T14 | R3：逻辑匹配、重要性、去重、迟到与回查 | T13/T05 | 反例 / 重复 / 口径错误不误触发最终判断 |
| T15b | R3：自动流程接入既有人工审核和通知策略 | T14/T15a/T08 | 不另建审核链，不绕过人工确认 |
| T16 | 每次发布：相关回归、场景验收、文档与恢复记录 | 本发布纳入的任务 | 逐项列已实现 / 已验收 / 未验收，不用整体“完成”覆盖缺口 |

T09a 与 T09b 是研究和组合支持，均不包括自动开放 HK-E。修改会计、回放或执行资格需单独 ADR 与相应对账测试；执行支持不因 R1–R3 发布自动启用。五年月度分位、反向 DCF、日内研究和新增 L3 模型按独立需求接入，不增加隐含依赖。

### 11.2 自动化测试矩阵

本矩阵按发布启用：R0 运行 SEC；R1 运行领域、时点、手工反馈、页面及相关回归；R2 增加完整 PORT / HK-P 和回报算例；R3 增加自动 EVT。未来能力未启用时，验收其正确降级，不要求先实现全部能力。

| ID | 场景 | 关键断言 | 关联 |
| --- | --- | --- | --- |
| SEC-01 | 未登录、远程、Demo、本机四类路由测试 | 无权限不得读取私人哨兵；远程审计无旁路 | T01 |
| SEC-02 | 直接 API 请求、历史/错误/缓存路径 | 不泄露池名、意见、账号或文件路径 | T01 |
| SEC-03 | 跨站请求、超大 JSON、NaN、重复键、异常精度 | 明确拒绝；无隐式写入 | T01/T07 |
| MIG-01 | v6 无研究表、全部旧表、历史可选列变体 | 迁移一致，原始记录/回执未被改写 | T02 |
| MIG-02 | 迁移中断、备份恢复、并发写入、重跑 | 事务回滚或可恢复；无重复对象、无锁错误遗留 | T02 |
| MIG-03 | 试图改写/追加封存成员、篡改关联 | 内容摘要或完整性校验失败 | T02/T04 |
| ID-01 | 同证券多主题、同名不同公司、A/H 未确认 | 正确共享/区分身份；不自动注册交易标的 | T03/T04 |
| TH-01 | 多假设、冲突证据、证伪、人工修订 | 旧版本仍可查；自动任务不改正式逻辑 | T05/T15a/T15b |
| PIT-01 | 披露较早、实际补录较晚 | 历史截止不可见新事实、逻辑或估值 | T05/T06/T08 |
| PIT-02 | 时区、日终、未来查询、修订、迟到资料 | 可见性一致；不倒填知悉时间 | T06/T09a/T09b/T14 |
| FACT-01 | 已登记财报映射、年度/TTM/单季、重述 | 可追溯，单位和口径正确，不重复录入 | T06 |
| FACT-02 | 现金流负值、零值、未知字段、分项舍入差 | 正确展示和局部降级，分项不误当合并 | T06/T11 |
| VAL-01 | 已知数学基准与日期折现 | EV、权益、每股、两类百分比和敏感性独立复算 | T07 |
| VAL-02 | 缺股数、非正终值、困境、不可适用模型 | 不生成虚假公允价值，不参与正式比较 | T07/T08 |
| VAL-03 | A/H 多股类、FX 正反向、租赁与少数股权 | 集团市值、权益分配及单位一致，不重复扣除 | T07/T09a/T09b |
| VAL-04 | 旧五年度样本、近五年月度样本、错误历史时点 | 分位标签及样本范围真实，无未来利润泄漏 | T08 |
| VAL-05 | 草案来源、假设未确认、依赖被修订、重复提交 | 草案与正式隔离；内容绑定；不可重写；重复幂等 | T08 |
| PORT-01 | 账本缺失、旧快照、账户不同、证券映射歧义 | 不伪造身份或权重；不可给可执行比较 | T10a/T10b |
| PORT-02 | 多币种现金/债务、FX 缺失、持仓未覆盖 | 本位币汇总正确；全部已知持仓可见 | T09a/T09b/T10a/T10b |
| PORT-03 | 草案公司、逻辑证伪、不同期限及风险红线 | 不进入正式候选；what-if 不修改真实账本 | T10a/T10b |
| HK-01 | 周六伪造开市、港股与 A 股休市差、半日市 | 基于核验日历，收盘研究与执行资格分离 | T09a/T09b |
| HK-02 | 港股通未验证、停牌、费用和公司行动缺失 | 执行资格保持关闭/阻断 | T09a/T09b/T10a/T10b |
| UI-01 | 首页、公司、池、机会、持仓、复核页面串联 | 已保存记录可直接查；无手工 JSON 拼接 | T11/T12a/T12b |
| UI-02 | 0、null、草案、旧估值、无监控覆盖 | 不混淆零与未知；文案不虚报无变化 | T11/T12a/T12b |
| EVT-01 | 重复、修订、跨渠道转载、主题扩散、后入池回查 | 幂等、正确关联、无历史覆盖 | T13/T14 |
| EVT-02 | 单位/期间不匹配、方向命中但不重大、原文注入 | 不误报证伪，不执行不可信指令 | T13/T14 |
| EVT-03 | 重大反例、人工更新、并发版本、审计失败 | 新逻辑版本及估值待复核，事务完整 | T15a/T15b |
| PIT-03 | 10点导入、14点核验、15点撤销 | 12点仍未核验，14:30可见当时核验，当前已撤销 | T06/T08 |
| PIT-04 | 今天补录多年原始公告 | 可生成带标记重建统计；不能回灌真实历史重放 | 历史分位增强 |
| REF-01 | 事实 / 核验 / 指标 / 身份版本变动 | 旧 manifest 不变；当前提示过期，坏引用不替换 | T02/T06/T08 |
| CMD-01 | 并发同键、断连重试、同键异参 | 单结果和单业务审计；异参拒绝，无跨账户复用 | T08/T10a/T15a |
| PRE-01 | GET / preview、审计失败、确认中断 | 预览零写；正式 bundle 全有或全无 | T08/T10a |
| ID-02 | 同区间合法更正、代码重用 | 更正成功，历史可重放，不同身份当时占码不重叠 | T03 |
| SEC-04 | 受限实例下 localhost / 伪造代理头 | 不晋级私有权限，兼容承诺不恢复旁路 | T01 |
| BAK-01 | 仅 DB 恢复与完整原件恢复 | 前者报告缺件；后者校验引用并重现历史结果 | T02/T16 |
| TH-02 | 同公司一条支持、一条相关重大反例 | 切池不隐藏反例，不相关旧闭合逻辑不永久阻断 | T05/T10a |
| L1-01 | 有利润 / EPS 和价格，缺 FCFF / WACC | 可保存已核验 PE，L2 明确缺失 | T07/T08/T11 |
| CTX-01 | 导出冻结研究上下文 | 固定 VersionRef 与缺口；不写决策或交易表 | T10a |
| REG-01 | 原账本、导入、回放、规则、家庭签名导出 | 原有软件及业务语义不变 | 所有任务 |
| E2E-01 | 已核验公司从入池到估值：R1 持仓关联，R2 正式组合比较 | 各阶段引用共享事实/版本，可复现 | T16 |
| E2E-02 | 新财报反例从收件到人工修订、估值重新评估 | 真正形成反馈闭环，不仅增加复核条数 | T16 |

要求增加正常路径和负例；不能只将预期错误改成通过而不验证业务语义。单元测试应独立验证公式；集成测试走真实事务与公开 CLI；Web 测试验证权限及一致性；端到端使用合成数据及本地核对的真实公开资料。新测试不得依赖网络、真实个人数据库或固定机器路径。对于访问外部来源的适配器，使用受控合成响应测试，真实访问作为单独人工验收。

### 11.3 纵向端到端验收脚本（目标操作流程）

以下步骤为开发完成后的验收协议，不是基线已存在的命令承诺；实际命令以完成后的 CLI 文档为准。所有写入首先指向测试副本或独立研究库。

**场景 A：R1 公司研究与人工反馈**

1. 建立合成研究库和合成账户，导入同一证券的两个研究池版本；确认只产生一个证券身份，原账本不变。
2. 选定一份已核验公开公司财报（建议优先选择已有 `company_accounts` 与 `issuer_baseline` 的公司），复用原证据获取合并指标。补缺字段必须来自原始披露，不生成伪造财务数据。
3. 创建可证伪逻辑并确认版本；保存可用 L1。再选适用公司，提交明确期限的三情景 L2 假设，预览后原子保存；缺 L2 输入的其他公司仍能显示已核验 L1。
4. 查询公司、股票池及持仓复核：全部已知持仓可见，关联可用逻辑 / 估值，未覆盖或未知不隐藏。确认保存部分复核并导出研究上下文，不要求此时已支持完整组合比较；R2 再扩展同资本 / 期限比较。
5. 手工导入下一份真实披露或明确合成反例，人工定位事实、选择相关逻辑形成候审任务；确认后产生新 ThesisVersion，依赖估值待复核。重新确认假设并保存新 run。此步骤不依赖自动抓取 / 自动匹配。
6. 用反例发生前的 `as_of` 重放历史：必须只看到旧逻辑、旧事实、旧估值及当时风险。新研究从始至终不产生交易或改变真实仓位。

**场景 B：R1 的 HK-R 与 R2 的 HK-P 分别验收**

1. 选择有可核对证券身份及公开财报的港股公司；可优先选择已有乳业研究证据的港股，或从港股消费池选择一家公司。
2. 读取财务披露币种与报价币种，核对在外股数、公司行动、有效收盘价和 FX；若需要进行 A/H 多股类集团估值，另用已核对股类案例验证。
3. R1：未支持完整多币种时保留港股持仓行和缺口，总 NAV / 权重未知。R2：在合成 CNY/HKD 证券、现金 / 负债账户验证本位币净值、费用、敞口与压力；删除一条 FX / 公司行动证据后相关结果正确降级。
4. 非交易日查看最近合法收盘估值；同时确认未获得渠道资格、交易日历和对账证据时，不能进入港股执行流程。

**场景 C：R0 / R1 起持续验收产品与隐私**

1. 从 Web 首页查看持仓变化、重要公告、机会与覆盖缺口，进入公司详情查来源；不需要在页面粘贴 JSON 才能读取现有估值。
2. 本机登录查看私人复核意见；使用远程模式与经过授权的远程账号尝试直接读取相同审计、证据、研究路由，应被拒绝或仅返回批准聚合。
3. 模拟来源故障、重复采集、空研究库、空真实账户和过期估值，确认首页文案和风险状态正确，不声称数据完整。

**场景 D：R3 自动化接入**

在已通过场景 A 的同一人工审核服务上，接入一种核验来源，完成自动发现、候审抽取、范围匹配、去重和重要性排序；重复事件不重复任务，更正 / 迟到产生新版本，恶意原文不改变工具权限。人工确认后仍走 T15a 的事务与依赖失效规则。来源失败和覆盖不足必须可见，不能显示已全面监控。

真实公司验收需要经核对的公开证据与实际运行环境；真实账户验收只在用户授权的本机环境进行。无真实账户或无法核验的能力必须保留未验收状态。不得用私人数据作为提交到 Git 的测试样本。

### 11.4 发布与运维步骤

1. 确认 Git 工作区干净、真实基线及分支；阅读 `AGENTS.md`、`CONTRIBUTING.md`、本纲领和设计文档；记录可能不一致的既有规则。
2. 在临时独立库复现旧测试与当前行为；新增失败反例再实现；每个任务通过相应测试后才能合并。
3. 执行现有仓库规定的测试（Python 3.11—3.13、Linux/macOS，核心和可选 Web 环境），并运行原合成演练：

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python scripts/demo.py
# Web / dev extras 按当前 pyproject.toml 安装后再跑 Web 回归。
# 提交前先 stage 需要提交的代码和通用文档，再执行：
python scripts/check_repository.py
git diff --cached --stat
git diff --cached
```

4. 对迁移前测试副本执行备份、升级、恢复和重新升级演练。运行原 `ledger validate --db DB --json` 与新研究完整性校验；确认外键、SQLite 完整性、审计链及关键数据摘要。
5. 按 §0.1 对本发布对应的 A/B/C/D 子场景验收，保存范围、测试摘要、失败原因及已核验能力列表。真实资料归档和个人截图不提交；公开仓库只使用合成示例。
6. 按任务逐步发布，保留禁用新功能的显式配置。旧 CLI 与旧页面在迁移期可继续工作；文档标明实验、正式和未支持入口。
7. 实际启用前用户在本机停写并备份，先在副本试升级并核对结果。任何影响会计或隐私的失败立即停止启用相关能力。恢复不得覆盖未经备份的新写入；由用户确认恢复范围。

### 11.4.1 数据库、原件及版本的完整恢复

继续通过 SQLite Backup API / 既有脚本生成数据库一致性快照；在该快照上枚举已引用的内容寻址原件，生成私有 `BackupManifest`，记录库身份、schema、数据库摘要、每份原件归档键和字节 hash、必要模型 / 规则 / 配置版本与备份完成标记。复制这些不可变原件并逐个核对，不把一个正在变化的目录当作完整备份。原件归档先写完整字节再提交 DB 引用，备份期间暂停原件垃圾清理。双库记录两个快照与截止，若用于同一次 PortfolioReview，必须包含它所引用的具体版本或输入封存内容。

恢复检查 manifest 和原件 bytes，再恢复数据库并验证 schema、外键、审计、封存成员及证据引用；至少重现一份历史估值和一份已保存复核。只有 SQLite integrity_check 成功不算完整恢复。缺原件、旧模型不可执行或摘要不符须分别报告，不能悄悄替换；可展示已保存结果不等于可重新计算。恢复前的新写入先独立导出与核对，不用旧备份静默覆盖。备份、原文与私有配置留在受控本地存储，密钥按既有私有备份流程保管，不进 Git 或通用交付包。

### 11.5 性能、运行稳定性与观测建议

作为个人单机产品，首版不追求毫秒级实时行情。建议以合成 300 家研究公司、多个主题池、至少 3 年财务记录及 10,000 个收件事件作为负载样本；记录机器环境与实测数据。首页和主要列表应读取预先保存的投影/估值记录并分页，不在每次访问时重跑所有模型或联网。可采用本地 warm-query P95 不高于 2 秒作为初始体验目标，未达到先定位 SQL 与重复计算；该目标不是已测指标，不得通过跳过证据验证来达成。

记录来源采集成功/失败、任务去重率、复核重要性、估值过期覆盖、持仓缺口、查询耗时、迁移结果与错误码；私人数据日志仅本地保存，默认不发送外部监控。候审队列允许积压但不能丢失证据；必要时限制并发，失败可重试。不为尚未实测的规模引入消息队列或分布式部署。

---

## 12. 风险登记、开放问题与决策边界

| 风险 / 未确认事项 | 处理原则 | 发布约束 |
| --- | --- | --- |
| 真实研究库 schema 和数据覆盖可能不同于基线 | 先检查实际库并备份；迁移兼容已发现变体，未知变体阻断 | 不直接对真实库试错 |
| 公告接口及行情/FX 授权未核验 | 确认合法来源、访问频率和许可；保留手动导入 | 不声称已自动覆盖全部市场 |
| 公司/证券及 A/H 映射证据缺失 | 显式待审，不按名称合并 | 不生成错误的集团估值 |
| 财务字段未全部披露或会计口径不同 | 逐字段标缺失或不可比，保留合并可用部分 | 不补零或倒挤成已披露事实 |
| 估值假设无法验证、行业模型不适用 | 草案、情景限制、适用模型及人工确认 | 不用基准估值排序代替投资判断 |
| 港股多币种会计与交易支持不足 | 先研究、再组合、最后独立审查执行 | 未验收前交易资格关闭 |
| 私人研究远程隔离 | W0 先发布，明确白名单及测试 | 不以登录或隐藏页面代替权限 |
| 仓库 Public 与文档 Private 不一致 | 由所有者明确预期并审查历史 | 未授权不改可见性，不上传个人池 |
| Agent 提取错漏及成本 | 可核对原件、结构校验、人工确认、限额和失败记录 | 不让模型自动审批或使用私有账本 |
| 系统复杂度再次扩张 | 按架构纲领评审新增需求，先纵向场景 | 不把文档中的远期模型逐个新建为必需功能 |

### 12.1 本文主动确定的默认方案

采用模块化单体；schema 追加下一未占用版本并按发布迁移；本机 CLI 承载正式确认，Web 优先查询；同库 / 独立研究库均支持；L1 正式指标可独立成立，L2 适用模型和 L3 按对应契约；R1 人工闭环、R2 组合、R3 自动化；不做单一综合评分；港股执行资格默认关闭。月度历史样本覆盖阈值、日内 FX 时差、回查窗口、输入体积和性能目标为初始工程建议，均需在开发时按真实数据适配验证并版本化，不应被误解为已批准的交易参数。

尚待确认的实际部署、数据供应商、真实账本范围、费用和税务适用口径、公司股类映射及人工审批人等，由实施时在本地证据基础上明确；无法确认时降级或阻断，而不是假定默认值。不得扩大范围为自动交易或实盘风险放宽。

## 13. 交付清单与开发代理执行规范

每个任务合并时交付：

- 代码、必要的版本化 schema 与配置、CLI/API/页面变更及兼容说明。
- 独立公式测试、失败反例、事务/权限/时点回归、端到端证据及 CI 记录。
- 数据迁移预检查、备份/恢复步骤、已知限制、能力状态表。
- 文档更新：`docs/architecture.md`、`docs/cli.md`、`docs/local-data.md`、`docs/verification.md` 或相关现有文档；不为相同概念重复创建多份长期互相冲突的文档。

建议在 `AGENTS.md` 增加一条开发约束：所有中等以上改动必须遵循 `docs/architecture-charter.md`，当前整合迭代按 `docs/core-loop-development-design.md` 和任务验收执行。与旧设计冲突时先记录 ADR，不静默改变账户、风险及历史语义。

### 13.1 可直接交给 Codex 的执行指令

```text
以 docs/architecture-charter.md 为上位约束，以
 docs/core-loop-development-design.md 为本轮开发设计。
先检查当前 main、AGENTS.md、schema、CI 与旧测试，确认与评审基线的差异。
先按 §0.1 确定本次发布；默认从 R0/R1 推进，不把 R2/R3 和按需增强加入首版隐含范围。
R1 的 T15a 手工反馈不依赖 T13/T14；全持仓可见，未支持的总量正确降级。
对实际改变的业务行为先确定有意义的正常与失败断言；复用现有代码，不创建平行系统。
新增持久化对象必须纳入统一迁移和完整性校验；保留历史、回执、时点和隐私边界。
只使用合成测试数据提交 Git，真实资料与个人数据在本机保管。
严禁自动交易、扩大交易资格、改变真实账本、伪造财务事实或覆盖历史。
每个工作包给出实现路径、测试结果、实际验收、未完成项及回滚方案。
如果真实来源、币种、股类、日历或账户数据无法核验，明确降级并记录阻断。
按本发布启用的 A/B/C/D 子场景及测试矩阵验收；未纳入能力明确列后续。
不能以模块数量、CI 成功或 R1 完成宣称 R2/R3、实盘及完整决策复盘全部完成。
未经用户授权不推送、修改仓库可见性或对实盘库执行迁移。
```

## 14. 源码依据与审查边界

v1.1 是文档复核后的目标契约，保留原代码评审基线。本次重新抽查了固定提交的 web/app.py、web/deps.py、db.py、opportunities.py、holding_research.py、research_pools.py 与 AGENTS.md，确认相关边界描述；没有把本次文档复核扩大成最新主干的完整重新验收。

工程依据：[SQLite 事务](https://www.sqlite.org/lang_transaction.html)、[SQLite 隔离](https://www.sqlite.org/isolation.html)、[SQLite Backup API](https://www.sqlite.org/backup.html)、[OWASP CSRF 防护](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)。数据库快照与权限原则以这些基础语义为约束；VersionRef、发布切片、恢复 manifest 等是本项目设计选择，不是外部标准强制规定。


以下链接固定在评审提交，便于后续开发者核对本文涉及的现状；具体实现时应再检查当时 HEAD。

- [基线提交 7bdd180](https://github.com/clazz-io/investment-system/commit/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92)、[上一轮 06f21cb](https://github.com/clazz-io/investment-system/commit/06f21cb40b12ac45d50d1e63a04616c274ffac4d)、[CI 48967960369](https://github.com/clazz-io/investment-system/actions/runs/48967960369)。
- [research_pools.py：旧池、动态建表与历史读路径](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/research_pools.py)、[db.py：现有统一 schema](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/db.py)。
- [company_products.py：财务证据与勾稽](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/company_products.py)、[issuer_review.py：合并基准与行业情景](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/issuer_review.py)、[valuation.py：深度估值](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/valuation.py)。
- [opportunities.py：独立 JSON 比较及 DCF](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/opportunities.py)、[holding_research.py：持仓关联与市场检查](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/holding_research.py)、[universe.py：交易资格边界](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/universe.py)。
- [research_cycle.py：收件与人工复核](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/research_cycle.py)、[web/app.py：路由及审计接口](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/web/app.py)、[app/audit.py：审计返回明细](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/src/investment_ledger/app/audit.py)。
- [test_research_boundaries.py](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/tests/test_research_boundaries.py)、[test_research_cycle.py](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/tests/test_research_cycle.py)、[test_research_pools.py](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/tests/test_research_pools.py)、[CLI 文档](https://github.com/clazz-io/investment-system/blob/7bdd18030b0f04ed1c05bdf4a33d98a5124adf92/docs/cli.md)。

原评审确认基线 CI 报告通过，但没有独立运行全套测试，也未访问本地真实数据库。本文件为开发设计，未执行代码变更、迁移、部署或仓库权限修改。当前源数据供应、真实持仓、自动化覆盖、港股执行完整性仍需实施和验收，不能以本设计替代运行证据。

**本轮最终交付标准：不是多建一组投研模块，而是完成一条可持续使用、可信、可复现、对真实决策有帮助的纵向闭环。**
