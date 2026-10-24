# 设计审查与缺口登记

> **实现状态修订（2026-10-25）**：下文保留 2026-10-18 的历史审查证据与原始缺口编号；本节之后的状态覆盖表优先于旧的“现状”描述。当前 schema 为 v5，应用层、只读 Web、数据健康、板块 P0 和宏观 P1 已在代码中落地。

> 审查日期：2026-10-18。基线：`main` @ `260485c`，27 张表、18 个 CLI 子命令、
> 约 13k 行 Python、269 项测试全部通过、核心零第三方运行时依赖。
> 本文只审查设计与工程边界，不评价策略有效性，也不读取 `data/private/` 中的真实账户数据。

## 0.1 当前状态覆盖表

| 原缺口 | 当前状态 | 仍需补的部分 |
|---|---|---|
| A1/A2 应用层与字节输入 | 已部分解决：`app/commands`、`app/queries`、CLI/Web 适配器已分层 | Web 写入、上传预览/大小限制和全部写用例仍未开放 |
| B1/B2 读模型与 JSON 错误 | 已解决首阶段：仪表盘、健康、校验、板块、宏观读模型及稳定错误码 | 分页、ETag、完整 API 契约版本化仍待补 |
| C1/C2 交易日历与服务器时钟 | 已实现交易日历表、`Clock` 端口和服务器接收时间 | 多市场会话、调度器仍待补 |
| E1 数据健康 | 已实现账户/行情/分类/导入及宏观序列、来源、发布、样本和回放阻断检查 | 差异处理队列和三源对账仍待补 |
| F2 Web 安全基线 | 已实现 loopback 默认、令牌会话、CSRF、Host 校验和只读路由 | 远程部署/TLS/写入安全仍待补 |
| 宏观 P1 | 已实现 schema v5、点时序列、变换、状态、传导、情景、微观上下文和评估 | ETF 流量、价格隐含、概率校准和宏观驾驶舱仍未实现 |

旧表中的“未实现”描述是审查时点的基线，不应覆盖上述当前状态；若两者冲突，以代码、测试和本覆盖表为准。

## 0. 结论摘要

1. **账本与证据链的设计质量高于一般个人项目。** 单一事实源、内容哈希、幂等导入、
   冻结后不可变、缺失即降级、单写入主机，这些不是装饰，而是已经落到表结构和锁里。
2. **真正的缺口不在计算，而在“应用层”。** 领域函数质量不错，但只有 CLI 和文件
   这一种调用方式；没有稳定的读模型、JSON 契约、主体身份、服务器权威时间和
   数据健康汇总。直接做 Web，会逼着前端重写一遍计算，正好违反
   [架构文档](architecture.md#L31) 自己定下的规则。
3. **Web 端不是“把 Markdown 报告搬到浏览器”。** 它的价值在于把每日/每周的纪律
   流程变成可执行界面：先看数据健康和权限，再做决策并冻结证据，最后看对照与复盘；
   每一个数字都能追溯到一个运行 ID 和一组哈希。
4. **有几处必须先补的前置缺口：** 应用服务层、读模型与契约、服务器权威时间、
   交易日历、数据健康、审计主体，以及一个会直接影响净资产的 `rebuild` 现金事件
   缺口。它们在本文 [第 3 节](#3-缺口分级) 中定义，在
   [Web 端设计](web-design.md) 中给出对应方案。
5. **不建议在 Web 里做实时行情、券商下单或“自动决策”。** 这不是当前系统的能力边界，
   也不是它可信的原因。

## 1. 审查基线

| 项目 | 现状 | 对 Web 的含义 |
|---|---|---|
| 运行形态 | `ledger <command> --db ...`，stdout 文本/JSON，产物写文件 | 需要进程内可调用的用例层 |
| 事实源 | SQLite（WAL），单写入主机 | Web 必须服从单写入，不做多主 |
| 表结构 | 27 张表，`schema_version=2` | 新增 Web 表会推到 v3，需要真正的迁移机制 |
| 依赖 | 运行时零第三方依赖 | Web 依赖应做 optional extra，不能污染核心 |
| 时间 | 日期为交易所本地日，时间戳带偏移 | 缺日历、缺服务器时钟、缺知识时间 |
| 身份 | 无用户表；`approved_by` 只是自由文本 | 写操作无法追责，审批无法验证 |
| 报告 | Markdown/CSV/JSON，原子发布、代际目录 | 可被 Web 索引和下载，但需防路径穿越 |
| 测试 | 269 项，覆盖领域与 CLI | 缺 API、并发、迁移、安全测试 |

审查方法：沿“输入 → 校验 → 事实表 → 计算 → 证据 → 报告”走读全部核心模块；
对每个写命令检查事务、锁、幂等和失败语义；对每个读路径检查是否已有可复用的查询；
最后按“做 Web 前必须补 / v1 前应补 / 可延后”分级。未做运行时压测，未在真实账户库上执行写操作。

## 2. 应保留、不应在 Web 化时破坏的设计资产

- **单一事实源。** SQLite 是计算事实源，CSV/JSON/Markdown 是输入、证据包或可再生报告
  （[architecture.md](architecture.md#L15)）。Web 不能引入第二套持仓或收益口径。
- **内容哈希即身份。** 导入批次、股票池冻结、决策包、比较运行都以内容哈希去重
  （例如 [importers.py:300](../src/investment_ledger/importers.py#L300)、
  [universe.py:341](../src/investment_ledger/universe.py#L341)、
  [decisions.py:475](../src/investment_ledger/decisions.py#L475)）。Web 的幂等键应直接复用它。
- **冻结即不可变。** 决策批次有 `input_sha256`/`output_sha256`，替代关系用
  `supersedes_batch_id` 表达，而不是原地修改。UI 只能追加新版本。
- **缺失即降级。** `unverified`、`incomplete`、`not comparable`、`pending`、
  `stale_watchlist`、`late` 是显式状态，不是空值。红灯不会因为数据缺失被降成黄灯
  （[cli.py:708](../src/investment_ledger/cli.py#L708) 起）。
- **单写入与文件锁。** 比较、评分、冻结、规则实验都使用 `flock`
  （[locks.py:13](../src/investment_ledger/locks.py#L13)），避免跨表不变量被并发破坏。
- **报告的原子发布。** 周报用代际目录 + 符号链接指针切换，避免半套文件
  （[comparison_reports.py:1194](../src/investment_ledger/comparison_reports.py#L1194)）。
- **隐私护栏。** 报告会清洗 `account_id` 和敏感键
  （[comparison_reports.py:90](../src/investment_ledger/comparison_reports.py#L90)），
  提交前有 Git 索引检查（[check_repository.py](../scripts/check_repository.py)）。
  Web 必须继承这套默认脱敏，而不是另起一套。

## 3. 缺口分级

| 级别 | 定义 | 处理原则 |
|---|---|---|
| **P0** | 不做就会导致 Web 重复实现计算、写入不可审计或时间可伪造 | 做 UI 之前必须补 |
| **P1** | 影响 v1 的可用性、正确性或可运维性 | v1 发布前应补 |
| **P2** | 可以迭代，不阻塞 v1 | 排入后续里程碑 |

## 4. 缺口登记

### 4.1 应用边界与写入路径

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| A1 | 业务流程写在 CLI 调度里，没有可复用的用例层 | [cli.py:635](../src/investment_ledger/cli.py#L635) 的 `_execute` 负责规则持久化、截止时间、状态保真、报告落盘 | Web 只能 shell out 解析 stdout，或复制一份流程 | P0 |
| A2 | 写命令以文件路径为输入、以文件为输出 | `--initial-state`、`--file`、`--out` 遍布 CLI；`import_batches.source_path` 存绝对路径（[db.py:62](../src/investment_ledger/db.py#L62)） | 上传流、临时文件、绝对路径泄露都难处理 | P0 |
| A3 | 写路径没有统一串行化 | 导入、持仓、对账单只靠 SQLite 事务；`connect` 只设外键与 WAL，没有 `busy_timeout`（[db.py:465](../src/investment_ledger/db.py#L465)）；`flock` 只在比较/评分/冻结/实验/股票池（[locks.py:13](../src/investment_ledger/locks.py#L13)） | 并发导入与冻结可能交错或直接报 `database is locked` | P1 |
| A4 | 迁移是单函数里的幂等 `ALTER`/重建表，没有版本化步骤 | [db.py:498](../src/investment_ledger/db.py#L498) 同时处理 v1→v2、表重建和回填 | 加 Web 表风险高，无迁移前备份、无回滚 | P1 |
| A5 | 规则文件是“当前规则”，数据库只追加 `rule_versions` | [cli.py:409](../src/investment_ledger/cli.py#L409) 的 `_persist_rules` | UI 无法回答“现在生效的是哪一版、谁批准的” | P2 |

### 4.2 读模型与接口契约

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| B1 | 没有通用读模型，只有周报专用的组装函数 | [comparison_reports.py:152](../src/investment_ledger/comparison_reports.py#L152) 的 `_load_report_data` | 仪表盘、持仓、暴露、决策历史都要前端写 SQL | P0 |
| B2 | 没有稳定的 JSON 契约与错误码 | 有的命令打印 `batch_id=... rows=...`，有的打印 ad-hoc JSON；失败只打印 `error: ...` | Web 无法可靠解析错误，无法做契约测试 | P0 |
| B3 | 金额与日期的序列化没有统一约定 | 数据库用 TEXT 存 Decimal；CLI 用 `str`，报告用 CSV 字符串 | 前端容易转 float，比较出现精度差 | P1 |
| B4 | 没有分页、过滤、`ETag`、`If-Match`、幂等键约定 | CLI 无列表命令；报告目录只按运行 ID 取 | 列表不可翻页，重复提交语义不清 | P1 |
| B5 | 报告没有数据库索引；事件研究只写 CSV | [event_study.py:51](../src/investment_ledger/event_study.py#L51) | Web 无法按周/按标的检索历史报告和事件研究 | P2 |

### 4.3 时间与市场语义

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| C1 | 没有交易日历，截止时间硬编码 | 比较要求显式 `--trading-dates`；`prepare-decisions` 固定 `T15:00:00+08:00`（[cli.py:769](../src/investment_ledger/cli.py#L769)） | 节假日、半日市、下一交易日全靠人填，Web 无法自动化 | P0 |
| C2 | 服务器时间不是权威 | `freeze-decisions --received-at` 由调用方传入（[cli.py:789](../src/investment_ledger/cli.py#L789)） | 可回填时间以规避 `late`，Web 必须改为服务器时钟 | P0 |
| C3 | 知识时间缺失 | `market_prices` 只有 `trade_date`/`source`（[db.py:152](../src/investment_ledger/db.py#L152)）；分类只有 `valid_from`/`valid_to`（[db.py:133](../src/investment_ledger/db.py#L133)） | 历史数据可后补，无法证明“当时可见”，点时可回放性不完整 | P1 |
| C4 | 两套样本标签语义 | 回放用 `in_sample/out_of_sample`（[db.py:192](../src/investment_ledger/db.py#L192)），比较用 `backfill_unverified/forward`（[db.py:359](../src/investment_ledger/db.py#L359)） | 筛选、图表、导出会混用，误导样本质量 | P1 |
| C5 | 没有调度与到期提醒 | 冻结窗口靠人记；只有冻结时判断 `late` | 错过截止只能补录为 `late`，Web 应主动提醒 | P1 |
| C6 | 导入时间戳是本地 naive 时间，证据可用时间可省略 | 成交与对账单用 `datetime.combine(...).isoformat()` 生成无偏移时间（[importers.py:107](../src/investment_ledger/importers.py#L107)、[statements.py:129](../src/investment_ledger/statements.py#L129)）；证据缺 `available_at` 时默认等于截止时间（[decisions.py:163](../src/investment_ledger/decisions.py#L163)） | 排序、跨时区比较和“当时可见”证明都会失真 | P1 |

### 4.4 证据与决策

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| D1 | 证据没有独立录入入口 | `decision_snapshots` 只由 `freeze_decision_packet` 从决策包的 `evidence` 写入（[decisions.py:537](../src/investment_ledger/decisions.py#L537)） | 首次使用存在“先有证据才能准备、先冻结才能有证据”的循环 | P1 |
| D2 | 闸口覆盖不完整 | 冻结只强制 `account_gate`、`classification_gate`、`risk_exit_gate`（[decisions.py:367](../src/investment_ledger/decisions.py#L367)）；市场/拥挤/回撤/压力没有结构化录入 | 评分里的 `market_gate`/`crowding` 只能靠自由文本，无法验证 | P1 |
| D3 | 原始决策包没有留存 | `decision_batches` 只存输入/输出哈希与 `generation_json`（[db.py:303](../src/investment_ledger/db.py#L303)） | 无法字节级重放“当时提交了什么” | P1 |
| D4 | 决策状态机有未实现的枚举 | 允许 `draft/ready/late/superseded/invalid/running/success/failed/incomplete`（[db.py:308](../src/investment_ledger/db.py#L308)），实际只写 `ready/late/superseded` | UI 会显示永远不出现的状态 | P2 |
| D5 | 规则引擎只覆盖扁平上限 | `config/rules-v1.json` 只有 9 个字段；例外、主线增强、自然漂移、拥挤、回撤乘数、R 预算未进 `risk.py`；`risk_budget_r` 仅存储 | UI 若画成“自动通过”就是虚假合规 | P1 |
| D6 | 规则实验的审批生命周期没有命令入口 | `start_experiment_testing` 与 `record_experiment_decision` 已实现（[evolution.py:1470](../src/investment_ledger/evolution.py#L1470)），但 CLI 只有 `evolve` | 实验无法从候选推进到测试/采用，只能写代码或改库 | P1 |
| D7 | 不可变性靠约定，没有数据库约束 | `decision_snapshots` 用 `ON CONFLICT DO NOTHING`，批次状态可被 `UPDATE` 成 `superseded`；没有 append-only 触发器 | 一次误操作或脚本即可改历史证据 | P2 |
| D8 | 日志/决策卡与成交、决策批次没有结构化关联 | `trades` 只有 `trade_class`/`framework_permission` 标签（[db.py:96](../src/investment_ledger/db.py#L96)）；卡片是 `data/private/journal/` 下的 Markdown | 无法从一笔成交跳到当时的卡片，也无法统计“有卡率/按计划执行率” | P1 |

### 4.5 数据质量与对账

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| E1 | 数据健康不可见 | `validate` 只查结构、外键、少数跨表不变量（[cli.py:468](../src/investment_ledger/cli.py#L468)）；不汇总缺价、分类过期、快照陈旧、导入失败 | Web 首屏无法回答“现在能不能信这些数” | P0 |
| E2 | 对账结果不可查询 | 持仓导入有 NAV 恒等式校验（[holdings.py:158](../src/investment_ledger/holdings.py#L158)）；比较结束时有收盘对账（[comparison.py:1157](../src/investment_ledger/comparison.py#L1157)），但只降级为 `incomplete` | 差异存在却不可检索、不可分配处理人 | P1 |
| E3 | 基准定义不稳定 | 基准 = 合格股票池等权（[comparison.py:499](../src/investment_ledger/comparison.py#L499)） | 股票池随持仓和观察池变化，跨周不可比，也不是指数 | P1 |
| E4 | 融资利息未建模 | `financing_daily_rate: null`（[comparison-v1.json](../config/comparison-v1.json)）；遇到债务直接标 `financing_rate_unfrozen`（[comparison.py:800](../src/investment_ledger/comparison.py#L800)） | `filtered`/`hold` 轨道在融资状态下不可比 | P1 |
| E5 | 公司行动、币种、资产类型覆盖窄 | 公司行动只有 `action_date`（[db.py:246](../src/investment_ledger/db.py#L246)）；`base_currency` 写入但从未被读取（[db.py:54](../src/investment_ledger/db.py#L54)）；`asset_type` 默认 `equity`；持仓只认上海/深圳（[holdings.py:19](../src/investment_ledger/holdings.py#L19)） | 分红税、ETF、可转债、港股无法正确估值 | P2 |
| E6 | 券商 CSV 只接受 UTF-8-sig，且无大小限制 | [importers.py:256](../src/investment_ledger/importers.py#L256)、[holdings.py:102](../src/investment_ledger/holdings.py#L102) | GBK 导出整批失败；超大文件可能拖垮进程 | P1 |
| E7 | `rebuild` 只重放成交，不应用现金事件 | [operations.py:40](../src/investment_ledger/operations.py#L40) 只查询 `trades`；`cash_events` 在比较的 actual 轨道才会被应用（[comparison.py:708](../src/investment_ledger/comparison.py#L708)） | 有出入金/融资利息时，`rebuild` 的现金与净资产错误，风险检查随之失真 | P0 |

### 4.6 安全、运维与可观测

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| F1 | 没有主体身份与操作审计 | 没有用户/令牌表；`approved_by` 无认证（[db.py:456](../src/investment_ledger/db.py#L456)） | Web 的冻结、批准、覆盖无法追责 | P0 |
| F2 | 没有 HTTP 安全基线 | 现有脱敏只在报告层；`source_path` 是绝对路径；没有 CSRF/XSS/上传/路径穿越设计 | 本地服务被恶意网页或局域网设备利用 | P0 |
| F3 | 备份是手动步骤，迁移前不自动备份 | [backup_db.py](../scripts/backup_db.py) 需人工调用；[db.py:498](../src/investment_ledger/db.py#L498) 迁移不先备份 | Web 写操作增加损坏面，恢复无保障 | P1 |
| F4 | 没有结构化日志、请求 ID、慢查询与健康检查 | CLI 只有 `print`/`stderr` | 线上问题只能靠猜 | P1 |
| F5 | 没有部署与远程访问方案 | 仓库明确“不包含 Web 前端”（[README.md:62](../README.md#L62)） | 手机访问、TLS、反向代理都要从零设计 | P2 |

### 4.7 测试与工程

| ID | 缺口 | 证据 | 影响 | 级别 |
|---|---|---|---|---|
| G1 | 没有 API、契约、并发、迁移和安全测试 | 269 项测试集中在领域与 CLI | Web 层回归无护栏 | P1 |
| G2 | 没有 lint/type/format 配置 | [pyproject.toml](../pyproject.toml) 只有构建与包信息 | 前端接入后接口漂移更难发现 | P2 |
| G3 | 单文件偏大，热路径有 N+1 查询 | `scoring.py` 约 1.9k 行、`evolution.py` 约 1.7k 行；价格逐日逐票查询 | 改动风险高；股票池大时首屏慢 | P2 |

## 5. 六个关键缺口

### 5.1 A1 + A2：没有应用服务层，Web 只能“包 CLI”

当前 `_execute` 是一个 260 行的 `if/elif`，同时承担参数校验、规则持久化、截止时间推导、
状态保真判断和文件落盘。领域函数本身大多是可复用的，但它们的入参是
`sqlite3.Connection` 加 `Path`，出参有的是 dataclass，有的是打印文本。

这带来两个坏选择：

- **Shell out 调 CLI。** 解析 `batch_id=... rows=...` 这种文本，错误只剩一个字符串，
  无法拿到结构化原因；并发、超时、临时文件都不受控。
- **在 Web 里重写一遍。** 把 `evaluate_portfolio`、`run_comparison`、`score_week`
  的逻辑复制到路由里。这正是 [architecture.md:31](architecture.md#L31) 禁止的。

正确做法是增加一层**应用服务**：函数式用例，显式接收字节、时钟、主体和配置，
返回 DTO，自己管理事务与锁；CLI 和 Web 都是它的适配器。这一层不需要重写领域算法，
只需要把“读文件、拼路径、打印”从流程里剥离。具体拆分见
[Web 端设计的应用层](web-design.md#6-应用服务层)。

### 5.2 B1 + B2：没有读模型，也没有契约

现在唯一成型的“读模型”是周报的 `_load_report_data`，它服务一个固定页面；
仪表盘需要的“最新已核实快照 + 风险 + 到期事项 + 数据健康”没有查询函数。
如果前端直接连 SQLite 或自己拼 SQL，会出现三个口径：报告、API、页面各算一遍。

建议把读模型定义成一组 DTO（`Dashboard`、`PositionRow`、`RiskSnapshot`、
`DataHealth`、`DecisionBatchSummary`），由 `app/queries/` 用只读连接组装；
报告渲染和 API 都消费同一组 DTO。JSON 契约从第一天就版本化（`/api/v1`），
金额一律十进制字符串，日期 `YYYY-MM-DD`，时间戳带偏移，错误用 `problem+json`。

### 5.3 C1 + C2 + C3 + C6：时间不是权威的

系统里同时存在多种时间：交易所业务日、带偏移的时间戳、用户传入的“收到时间”。
目前业务日靠人填 `--trading-dates`，决策截止硬编码 15:00，`received_at` 由调用方给；
导入的成交时间还是无偏移的本地时间，证据可以省略 `available_at` 而被默认为截止时间。
这在单人 CLI 下可以接受，在 Web 下不行：浏览器可以伪造时间，节假日会算错下一交易日，
历史行情后补会让“当时可见”变得不可证明。

最小修复不是引入复杂时钟服务，而是三件事：

1. `Clock` 端口：所有“现在”从服务器取，`received_at` 只由服务器写；
2. `exchange_calendar` 表 + 会话时间：下一交易日、决策截止、执行截止由日历计算，
   允许人工覆盖但必须留审计；
3. `known_at`/`ingested_at` 可空列：历史行留空即视为“知识时间未知”，
   点时查询遇到空值就标 `unverified`，不假装它当时可见。

### 5.4 D1 + D2：证据链有断点

`prepare_decision_context` 会读取 `decision_snapshots` 里的账户闸口、分类闸口、
风险退出闸口，但数据库里没有独立的“录入证据”命令；证据只能随决策包一起提交。
首次使用时，上下文里全是 `missing_evidence`，用户不知道该在哪里补。

同时，框架里的市场闸口、拥挤闸口、回撤状态、压力状态没有结构化模型，
评分代码却会读取 `market_gate`、`crowding_red` 这类 reason code。结果就是：
**能自动验证的只有三个闸口，其余靠自由文本。** 而且闸口只对 `buy/add` 和
`risk_exit` 生效；`trim/exit/hold` 可以在证据为空时通过冻结，这与“先证据后动作”的直觉不一致。

Web 应该把“证据”做成一等资源：`POST /evidence` 录入带 `available_at` 的闸口快照，
决策台在准备阶段就能显示“缺哪一项、由谁补、补了之后哪个订单会解锁”。
这不会让未实现的规则变成自动通过，反而能把“人工判定”显式记录下来。

### 5.5 E1 + E2 + E7：数据健康没有汇总，也没有可操作的对账

现有校验是“点状”的：持仓导入校验 NAV 恒等式，比较结束校验收盘现金/持仓，
`validate` 校验结构、外键、证据截止时间和评分边界。它们都 fail-closed，这是优点；
但没有一个地方汇总“当前哪些数据不可信、影响哪些结论、下一步补什么”。

Web 首屏最有价值的不是净值曲线，而是一条**数据健康条**：
行情覆盖到哪一天、哪些持仓缺价、哪些分类未核实、哪天的快照没对平、
哪些导入失败、哪些决策缺失。每个问题都要有 code、主体、影响范围和处理入口。
这需要一个新的 `DataHealthService`，但它只读现有表，不引入新事实源。

另一个更隐蔽的断点是 `rebuild`：它只重放成交，不应用 `cash_events`，而比较的
`actual` 轨道会应用。两者对同一个账户会给出不同的现金和净资产。合成库复现：
初始现金 0，1 月 2 日入金 1000，`rebuild` 返回现金 0，且
`actual_fidelity_complete=true`。修复方式要么让 `rebuild` 按时间顺序同时应用
现金事件与公司行动，要么在存在现金事件时明确标记 `actual_fidelity_complete=false`，
不能默认忽略。

### 5.6 F1 + F2：没有主体，也没有 HTTP 安全基线

`rule_experiments.approved_by` 是一个自由文本字段，没有任何认证；
决策冻结、规则晋级、股票池冻结都不记录“谁做的”。在单人 CLI 下这不是问题，
在 Web 下，“谁在什么时候点了冻结”是审计链的一部分。

同时，HTTP 层会引入新的攻击面：CSRF、DNS rebinding、XSS（Markdown 日志）、
路径穿越（报告下载）、恶意 CSV、超大上传。现有报告脱敏只处理 `account_id`
和敏感键，不处理绝对路径、文件名和日志。

建议：单用户令牌 + 会话 Cookie（`HttpOnly`、`SameSite=Strict`）、
`Host` 校验、双提交 CSRF、Jinja2 自动转义、禁止客户端传路径、
上传大小与行数上限、导出 CSV 公式注入防护、`audit_log` 哈希链。
远程访问只通过反向代理或隧道，不直接暴露。

## 6. Web 解决不了的领域缺口

以下问题不是界面能补的，必须先在领域层决定“做还是不做”。Web 只能诚实地显示
“未实现/需人工”，不能把它画成绿色。

### 6.1 框架规则与机器实现

| 框架规则 | 机器现状 | Web 应如何呈现 |
|---|---|---|
| 账户/单票/行业/链/驱动红线 | `config/rules-v1.json` + `risk.py` 的扁平上限；现金与杠杆红线有实现 | 可自动显示 |
| 核心现金流例外、主线增强、自然漂移 | 无资格证据模型，一律按普通上限 | 标“需人工判定”，不显示自动通过 |
| 市场/拥挤/回撤/压力闸口 | 无结构化数据；评分只读 reason code | 只做证据录入与状态展示 |
| R 预算、压力止损、低开应对 | 字段已存储，冻结会校验，评分会检查；`risk.py` 不据此计算允许仓位 | 显示“已记录/已校验”，不显示“已满足全部规则” |
| 四闸口、7 闸口、A/B/C/D | 决策包可带 evidence/gate，但不是每单必填 | 显示缺失项，人工确认后冻结 |
| 每日作战单、下单前卡、持仓卡 | Markdown 模板，无结构化与成交关联（D8） | 结构化录入 + 关联到成交/决策 |
| 周复盘、月度规则实验 | 评分卡与实验有数据结构；审批无命令入口（D6） | 展示 + 人工批准，不自动晋级 |

### 6.2 数据与市场能力

| 领域缺口 | 现状 | 建议 |
|---|---|---|
| 交易日历 | 无表，靠 `--trading-dates` | v1 前补表；先支持 CSV 导入与人工覆盖 |
| 规则例外与增强 | 只有扁平上限 | 明确“人工闸口 + 证据”，不要假装自动 |
| 拥挤/市场/回撤/压力闸口 | 无结构化模型 | 先做证据录入，再谈自动判定 |
| 融资利息 | 利率为空，直接不完整 | 导入券商利息流水，或明确只做“不含利息”的比较 |
| 基准 | 合格池等权 | 加 `benchmark_series`，冻结进 manifest |
| 多币种/ETF/可转债 | 固定 CNY、按 equity | 明确 v1 只支持 A 股股票，其他拒绝并给 code |
| 三源对账 | 点状校验 | 做独立对账报告，差异可查询、可关闭 |
| 调度 | 无 | 先做到期提醒，再考虑自动运行 |

## 7. 修复顺序建议

### 阶段 0：做 UI 之前（P0）

1. 修正 `rebuild` 的现金事件缺口，或在有现金事件时强制 `actual_fidelity_complete=false`。
2. 抽出 `app/` 用例层，CLI 改为薄适配器；保持现有测试全绿。
3. 把文件入参改成字节 + 逻辑文件名；上传走临时存储，绝对路径不入库、不出 API。
4. 定义 `/api/v1` 的错误码、金额/日期编码、幂等键和 `ETag`。
5. 建 `Clock`、`exchange_calendar`、服务器 `received_at`。
6. 建 `DataHealthService` 和首屏需要的读模型。
7. 建 `audit_log`（哈希链）和主体标识；所有写操作先过审计。

### 阶段 1：v1 之前（P1）

8. 迁移机制版本化，迁移前自动备份。
9. 证据录入 API 与闸口表单；决策包原文留存。
10. 导入预览/提交两阶段；编码与大小限制；三源对账报告。
11. 任务队列、SSE、结构化日志、健康检查。
12. API 契约、并发、迁移、安全测试。

### 阶段 2：可以延后（P2）

13. 报告索引、事件研究入库、规则激活指针、状态机收敛。
14. 基准序列、融资利息、公司行动扩展、多币种。
15. lint/type、拆分大文件、查询性能基准。

**为什么不能先做 UI：** 一旦页面先上线，前端会自然长出第二套计算和第二个口径；
之后再抽服务层，等于在已有用户习惯上做一次无声的口径迁移。这个仓库最贵的资产是
“数字可追溯”，而追溯性只能在写入路径上建立，不能靠界面补。

## 8. 审查边界与未验证项

- 未在真实账户数据库上执行写操作，未做并发压测和长时间运行测试。
- 未验证券商实际导出的编码；E6 的“GBK 会失败”是按代码行为推断，需用真实样本确认。
- 未评估 `evolution.py` 的统计有效性；本文只审查其接口与写入语义。
- 未检查 GitHub Actions 的实际运行结果；本地 269 项测试在 Python 3.13 下通过。
- 本文不构成投资建议，也不证明任何策略或回测有效。
