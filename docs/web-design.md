# Web 端设计

> R0 / R1 运行以 [当前 CLI 与授权说明](cli.md#r0-运行边界) 和 [架构决策](architecture.md#r0--r1-实施决策) 为准。下文为早期设计。新实例只绑定回环，远程无私人研究、明细或审计权限，Web 不升级已有数据库。

> 配套文档：[设计审查与缺口登记](design-review.md)。本文假设读者已了解账本、回放、
> 四轨对照与冻结决策的基本流程。所有设计都受一条硬约束：**Web 不得重算收益、风控或评分**，
> 只能调用 `src/investment_ledger/` 里的同一套领域逻辑（[architecture.md:31](architecture.md#L31)）。

## 1. 一句话定位

**一个本地优先、证据优先的投资纪律控制台：先看数据健康和权限，再做决策并冻结证据，
最后看对照与复盘；每个数字都能追溯到一个运行 ID 和一组哈希。**

它不是行情终端，不是下单系统，也不是“AI 选股”界面。

## 2. 目标与非目标

### 2.1 目标

| 目标 | 可验证的结果 |
|---|---|
| 把每日/每周流程变成可执行界面 | 打开首页就知道“今天能不能进攻、缺什么数据、有什么到期” |
| 消灭第二套口径 | 页面、API、Markdown 报告都消费同一组 DTO |
| 让证据链可操作 | 证据可单独录入、可被决策引用、冻结后不可改 |
| 让缺失可见 | 每个数字旁边能显示来源、截止日、核实状态 |
| 单机可运行 | 一条命令启动，不依赖外部数据库、消息队列或云服务 |
| 手机可查看 | 只读仪表盘和决策复核在移动端可用 |

### 2.2 非目标（v1 明确不做）

- 券商 API、自动下单、算法交易。
- 实时行情推送、Level-2、分钟级 K 线。
- 多租户、团队协作、公开分享链接。
- 自动生成投资建议或自动批准决策。
- 在浏览器里重算净值、回撤、评分或风控。
- 编辑已冻结的决策、证据、报告。
- 自动补齐缺失数据或“修好”对账差异。

## 3. 设计原则

1. **适配器，不是第二实现。** 路由只做参数校验、权限、序列化和审计；计算全部下沉到应用层和领域层。
2. **单一事实源。** SQLite 仍是唯一计算事实源；文件是导出物、上传暂存或证据附件，不产生第二套持仓。
3. **单写入。** 一个进程、一个写队列、一个 `flock`；读可以并发，写必须串行。
4. **不可变优先。** 冻结、批准、报告一经生成即不可改；修正通过新版本 + `supersedes` 表达。
5. **缺失是一等状态。** `unknown`、`unverified`、`incomplete`、`not_comparable`、`late` 要显式渲染，不能用 0、空白或绿色代替。
6. **服务器时间是权威。** 浏览器时间只作为“客户端声明”记录，不参与 `late` 判定。
7. **默认脱敏。** 账户号、绝对路径、原始文件名不出 API；显示名来自本地配置，URL 用不透明 ID。
8. **可追溯。** 每个写操作进审计哈希链；每个数字带 `source`/`run_id`/`as_of` 元数据。

## 4. 关键决策

| ADR | 决策 | 理由 | 代价 |
|---|---|---|---|
| ADR-01 | 单用户、本地优先，不做多租户 | 数据极度敏感；当前锁与迁移都是单机假设 | 远程访问要额外一层隧道/反代 |
| ADR-02 | Web 是适配器，计算只在 Python 领域层 | 避免收益/风控出现第二套口径 | 需要先抽应用服务层（M0） |
| ADR-03 | 服务端渲染 + HTMX 起步，同时提供 `/api/v1` | 页面以表格/表单为主；不需要 Node 构建链；离线可用 | 复杂交互不如 SPA 顺滑 |
| ADR-04 | 单进程、单写入队列、`--workers 1` | SQLite 单写、现有 `flock` 和跨表不变量 | 长任务不能水平扩展（也不需要） |
| ADR-05 | SQLite 是事实源，文件只做导出/暂存 | 与现有架构一致；报告仍可归档 | 需要报告索引表 |
| ADR-06 | 冻结不可变，修正=新版本 | 与 `supersedes_batch_id` 一致 | UI 要多一步“替换”流程 |
| ADR-07 | 缺失状态独立于数值 | 现有 `unverified/incomplete` 语义必须保留 | 组件和样式更复杂 |
| ADR-08 | 服务器时钟权威，客户端时间只记录 | 防止回填 `received_at` 规避 `late` | 需要 `Clock` 端口与测试时钟 |
| ADR-09 | 令牌 + 会话 Cookie，默认只绑 loopback | 防止 DNS rebinding/CSRF；本地也要有基本门槛 | 首次使用多一步登录 |
| ADR-10 | 不引入 Node，不引 CDN | 隐私、离线、供应链最小化 | 图表库需 vendored，前端写法更朴素 |

## 5. 目标架构

```text
┌──────────────────────────────────────────────────────────────┐
│ 浏览器（同一台机器 / 隧道内的手机）                            │
│  Jinja2 页面 + HTMX + ECharts(vendored) + 少量原生 JS          │
└───────────────────────────┬──────────────────────────────────┘
                            │ HTTP(S) loopback / 反代
┌───────────────────────────▼──────────────────────────────────┐
│ Web 适配器  src/investment_ledger/web/                        │
│  路由 · 模板 · 静态资源 · 会话/CSRF · 限流 · 脱敏 · 请求 ID     │
└───────────────────────────┬──────────────────────────────────┘
                            │ 只调用应用层
┌───────────────────────────▼──────────────────────────────────┐
│ 应用层  src/investment_ledger/app/                            │
│  commands（写用例） · queries（读模型） · jobs（后台任务）      │
│  ports（Clock/Id/FileStore/Audit） · errors（稳定错误码）       │
└───────────────────────────┬──────────────────────────────────┘
                            │ 复用现有函数，不复制算法
┌───────────────────────────▼──────────────────────────────────┐
│ 领域层  src/investment_ledger/（现有模块）                     │
│  portfolio · risk · replay · comparison · scoring · decisions  │
│  universe · evolution · statements · holdings · prices         │
└───────────────────────────┬──────────────────────────────────┘
                            │ sqlite3（WAL，单写）
┌───────────────────────────▼──────────────────────────────────┐
│ SQLite 事实源  +  报告目录（generation + symlink 指针）         │
└──────────────────────────────────────────────────────────────┘
         ▲                                   ▲
         │ 同一应用层                          │ 只读
   CLI 适配器（保留全部命令）            备份/只读副本/测试夹具
```

### 5.1 分层规则

- `web/` 可以 import `app/`；只允许从 `domain/` 导入类型与常量，不直接调用领域计算。
  `app/` 可以 import `domain/`；`domain/` 不得 import 上层。
- `web/` 不得直接写 SQL，不得直接调用 `run_comparison`、`score_week`、`evaluate_portfolio` 等写/算函数；统一走 `app/`。
- `app/` 不得 import `fastapi`、`jinja2` 或任何 Web 框架；保持可被 CLI、脚本、测试直接调用。
- `domain/` 保持零第三方依赖；Web 依赖只出现在 `web/` 和 optional extra 中。
- `cli.py` 退化为适配器：解析参数、读文件、调用 `app/`、打印结果。现有命令名与输出尽量不变。

### 5.2 部署形态

| 形态 | 绑定 | 认证 | 用途 |
|---|---|---|---|
| A. 本机 | `127.0.0.1:8787` | 令牌登录 + 会话 Cookie | 默认；日常使用 |
| B. 手机/远程 | 仍绑 loopback，经 Tailscale/WireGuard 或 SSH 隧道 | 令牌 + TLS（隧道/反代终止） | 查看仪表盘、复核决策 |
| C. 只读副本 | `127.0.0.1:8788`，`--read-only` | 令牌 | 另一台机器看备份，不写 |
| D. 公网 | **不支持** | — | 数据敏感，且无多租户隔离 |

## 6. 应用服务层

### 6.1 目录

```text
src/investment_ledger/
  app/
    __init__.py
    errors.py            # AppError(code, message, details, http_status)
    ports.py             # Clock, IdGenerator, FileStore, AuditSink
    uow.py               # write_unit: flock + BEGIN IMMEDIATE + commit/rollback
    dto.py               # 读模型 dataclass + to_json
    commands/
      imports.py         # trades/prices/classifications/holdings/statements
      universes.py       # freeze universe
      decisions.py       # prepare context / freeze / supersede
      evidence.py        # 新增：独立证据录入
      comparisons.py
      scoring.py
      experiments.py     # start testing / record decision
      documents.py       # 日志、作战单、决策卡版本
      maintenance.py     # backup / validate / migrate
    queries/
      dashboard.py
      portfolios.py
      risks.py
      health.py
      decisions.py
      runs.py
      reports.py
      audit.py
    jobs/
      runner.py          # 单 worker 线程 + 队列 + 进度
      handlers.py
  web/
    __init__.py
    app.py               # create_app()，内部才 import fastapi
    deps.py              # 连接、会话、csrf、actor
    security.py
    routes/
      pages.py
      api_meta.py
      api_portfolios.py
      api_imports.py
      api_decisions.py
      api_runs.py
      api_reports.py
      api_admin.py
    templates/
    static/
  db_migrations/
    __init__.py
    v3.py
```

`ledger web` 在命令内部懒加载 `web.app`，因此未安装 `[web]` extra 时核心包仍可导入、测试和运行。

### 6.2 用例清单

| 用例 | 输入 | 输出 | 锁/事务 | 复用的领域函数 |
|---|---|---|---|---|
| `ImportTrades` | 上传字节、账户、券商 | `ImportResult` | 写单元 | `importers.import_trades` |
| `ImportPrices` | 上传字节 | 插入数 | 写单元 | `prices.import_prices` |
| `ImportClassifications` | 上传字节 | 插入数 | 写单元 | `classifications.import_classifications` |
| `ImportHoldings` | 持仓字节、汇总字节、as_of | `HoldingsImportResult` | 写单元 | `holdings.import_holdings` |
| `ImportStatement` | 对账单字节、账户 | `StatementImportResult` | 写单元 | `statements.import_statement` |
| `FreezeUniverse` | week_start、cutoff、watchlist 文本 | `UniverseFreezeResult` | 写单元 | `universe.freeze_universe` |
| `PrepareDecisionContext` | universe_id、as_of、next_session | 上下文 DTO | 只读 | `decisions.prepare_decision_context` |
| `FreezeDecision` | packet 字节、服务器时间 | `DecisionFreezeResult` | 写单元 | `decisions.freeze_decision_packet` |
| `RecordEvidence` | scope、signal、payload、available_at | `snapshot_id` | 写单元 | 新增（复用投影/校验） |
| `RunComparison` | 账户、区间、宇宙、规则、成本 | `job_id` → `ComparisonResult` | 写单元 | `comparison.run_comparison` |
| `ScoreWeek` | run_id、scoring | `job_id` → 评分 | 写单元 | `scoring.score_week` |
| `EvaluateEvolution` | through、scoring | `job_id` → 结果 | 写单元 | `evolution.evaluate_rule_evolution` |
| `StartExperimentTesting` | experiment_id | 状态 | 写单元 | `evolution.start_experiment_testing` |
| `RecordExperimentDecision` | experiment_id、decision、note | 状态 | 写单元 | `evolution.record_experiment_decision` |
| `WriteEventStudy` | 账户、区间 | `job_id` → 文件 | 写单元 | `event_study.write_event_study` |
| `PublishReports` | run_id、scoring | artifact 列表 | 写单元 | `comparison_reports.write_comparison_reports` |
| `UpsertDocument` | kind、key、markdown | `document_id` | 写单元 | 新增 |
| `CreateBackup` | 目标名 | `job_id` → 备份路径 | 独占锁 | `scripts/backup_db.py` 的逻辑提取 |

### 6.3 领域函数的最小改造

不重写算法，只把“路径”和“打印”从领域函数里剥离。改造保持默认行为，CLI 现有测试不变。

| 现有函数 | 现状 | 改造 |
|---|---|---|
| `freeze_decision_packet(conn, packet_path, received_at)` | 内部读文件 | 增加 `packet_bytes: bytes` 版本；路径版本作为薄包装 |
| `freeze_universe(..., watchlist_path)` | 内部读 Markdown | 改为 `watchlist_bytes, source_name`；路径版本包装 |
| `import_trades(conn, account, broker, path)` | 内部读 CSV、算哈希、存绝对路径 | 改为 `ImportSource(name, data)`；`source_name` 入库，绝对路径只留在本地日志 |
| `import_holdings` / `import_statement` / `import_prices` / `import_classifications` | 同上 | 同上 |
| `write_run_reports` / `write_comparison_reports` | 读 + 渲染 + 发布耦合 | 拆出 `build_run_report(conn, run_id)` / `build_comparison_report(...)` 返回模型；写文件只做发布 |
| `write_event_study` | 读 + 计算 + 写 CSV 耦合 | 拆出 `build_event_study(...)` 返回行；`write_event_study` 负责落盘 |
| `run_comparison` / `score_week` / `freeze_*` | 自己 `BEGIN IMMEDIATE`/`commit` | 增加 `manage_transaction: bool = True`；应用层传 `False`，由 `write_unit` 统一提交，保证审计与业务同事务 |

### 6.4 写单元

```python
# app/uow.py
from contextlib import contextmanager

@contextmanager
def write_unit(conn, *, lock_timeout: float = 10.0):
    with exclusive_lock(database_lock_path(conn), lock_timeout):
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()
```

约定：

- 所有写用例必须经过 `write_unit`；领域函数在 `manage_transaction=False` 下不得自行 `BEGIN`/`COMMIT`。
- 审计记录与业务变更在同一事务内提交；审计失败则整个写操作回滚。
- 长任务（比较、评分、实验）不在 HTTP 请求里执行，交给 `jobs.runner`；worker 内部仍走 `write_unit`。
- 读请求使用独立连接并执行 `PRAGMA query_only = ON`，避免误写。

### 6.5 用例骨架

```python
# app/commands/decisions.py
@dataclass(frozen=True)
class FreezeDecisionCommand:
    packet_bytes: bytes
    actor: Actor
    client_prepared_at: datetime | None = None

@dataclass(frozen=True)
class FreezeDecisionResult:
    batch_id: str
    status: str
    verification_status: str
    received_at: datetime
    output_sha256: str
    warnings: tuple[str, ...]

def freeze_decision(conn, clock, audit, cmd: FreezeDecisionCommand) -> FreezeDecisionResult:
    received_at = clock.now()                      # 服务器权威时间
    with write_unit(conn):
        result = domain.freeze_decision_packet(
            conn, cmd.packet_bytes, received_at.isoformat(), manage_transaction=False
        )
        audit.record(
            conn,
            actor=cmd.actor,
            action="decision.freeze",
            subject_type="decision_batch",
            subject_id=result.batch_id,
            detail={
                "received_at": received_at.isoformat(),
                "client_prepared_at": None if cmd.client_prepared_at is None else cmd.client_prepared_at.isoformat(),
                "output_sha256": result.output_sha256,
            },
        )
    return FreezeDecisionResult(
        batch_id=result.batch_id,
        status=result.status,
        verification_status=result.verification_status,
        received_at=received_at,
        output_sha256=result.output_sha256,
        warnings=(),
    )
```

关键点：`received_at` 不再来自请求体；客户端只能提交 `client_prepared_at`，用于审计对照。

## 7. 读模型与数据健康

### 7.1 DTO

```python
@dataclass(frozen=True)
class Dashboard:
    as_of: str
    health: DataHealth
    account: AccountPermission
    due: tuple[DueItem, ...]
    positions: tuple[PositionRow, ...]
    equity: tuple[EquityPoint, ...]
    links: Mapping[str, str]

@dataclass(frozen=True)
class DataHealth:
    status: Literal["green", "yellow", "red", "unknown"]
    blocking: tuple[HealthIssue, ...]
    warnings: tuple[HealthIssue, ...]
    checked_at: datetime

@dataclass(frozen=True)
class HealthIssue:
    code: str                 # price_stale, classification_unverified, ...
    severity: Literal["info", "warning", "blocking"]
    subject_type: str         # account, symbol, run, import
    subject_id: str
    detail: str               # 人类可读，不含账户号/绝对路径
    affects: tuple[str, ...]  # risk_check, comparison, scorecard
    remediation: str          # 下一步动作，链接到页面
```

序列化统一走 `app/dto.py`：

- `Decimal` → 字符串，保留原始精度；
- `date` → `YYYY-MM-DD`；
- `datetime` → 带偏移的 RFC 3339；
- `None` → `null`，不得变成 `0` 或 `""`；
- 枚举 → 稳定的小写 token。

### 7.2 查询模块

| 查询 | 主要表 | 说明 |
|---|---|---|
| `dashboard()` | `account_snapshots`、`account_snapshot_positions`、`comparison_daily_portfolios`、`decision_active_slots`、`universe_snapshots` | 首屏；组合权限、到期事项、净值序列 |
| `positions(account, as_of)` | `account_snapshot_positions`、`market_prices`、`instrument_classifications` | 持仓 + 缺价/未核实标记 |
| `risk(account, as_of)` | 复用 `risk.evaluate_portfolio` + 快照状态 | 不在 SQL 里重算风控 |
| `exposure(account, as_of, by)` | 快照 + 分类 | 单票/行业/产业链/驱动 |
| `data_health(account)` | 多表 | 见 7.4 |
| `decision_batches(from, to, status)` | `decision_batches`、`decision_orders` | 游标分页 |
| `comparison_runs(...)` | `comparison_runs`、`comparison_daily_portfolios`、`weekly_scorecards` | 列表 + 详情 |
| `report_index(...)` | `report_artifacts` | 下载与校验 |
| `audit_tail(...)` | `audit_log` | 只读，验证哈希链 |

报告渲染复用 `build_comparison_report()` 返回的模型；HTML、JSON、Markdown 三种输出共享同一份数据，避免“网页和报告不一致”。

### 7.3 权限状态

`active_attack` 只有四种值，且由服务端计算：

| 值 | 条件 | UI |
|---|---|---|
| `allowed` | 账户绿、市场/拥挤/回撤闸口均绿且已核实 | 绿色“可进攻”，显示允许的类型 |
| `conditional` | 存在黄灯或未核实项，但无红灯 | 琥珀色“有条件”，列出限制 |
| `blocked` | 任一红灯（账户/回撤/压力/拥挤/市场无主线） | 红色“只允许降风险” |
| `unknown` | 关键证据缺失，无法判定 | 灰色“先补数据”，不显示绿色 |

红灯永远不能被“数据缺失”降级为黄灯；`unknown` 也不等于安全。

### 7.4 数据健康码

`DataHealthService` 只读现有表，不新建事实源。它把分散在报告和校验里的 reason code 汇总成 UI 词汇：

| code | 含义 | 默认严重度 | 影响 |
|---|---|---|---|
| `snapshot_missing` | 没有可用账户快照 | blocking | 风险、比较 |
| `snapshot_unverified` | 快照未对平/未核实 | blocking | 风险、比较 |
| `snapshot_stale` | 快照早于最近完整交易日 | warning | 风险 |
| `price_missing` | 持仓缺当日价格 | blocking | 风险、比较 |
| `price_stale` | 行情早于最近交易日 | warning | 风险、比较 |
| `classification_missing` | 持仓无时点分类 | blocking | 风险、宇宙 |
| `classification_unverified` | 分类未核实 | warning | 风险、宇宙 |
| `classification_expired` | 分类有效期已过 | warning | 风险 |
| `closing_reconciliation_mismatch` | 收盘现金/持仓对不上 | blocking | 比较、评分 |
| `import_failed` | 导入批次失败 | warning | 全部 |
| `cash_event_unapplied` | 存在未应用的现金事件（rebuild） | blocking | 风险 |
| `financing_rate_unfrozen` | 有利率缺失的融资余额 | warning | 比较 |
| `benchmark_missing` | 基准价格不全 | warning | 评分 |
| `universe_missing` | 本周未冻结股票池 | blocking | 决策 |
| `universe_stale_watchlist` | 观察池过期 | warning | 决策 |
| `decision_missing` | 当日无冻结决策 | warning | 评分 |
| `decision_late` | 决策包晚于执行截止 | warning | 评分 |
| `evidence_after_cutoff` | 证据可用时间晚于截止 | blocking | 决策 |
| `calendar_unverified` | 交易日历未核实 | warning | 调度 |

每条问题都要能回答三个问题：**影响哪个结论、下一步做什么、做完后哪个状态会变绿。**

## 8. 数据模型增量（schema v3）

### 8.1 新表

```sql
-- 交易日历：先支持 CSV 导入和人工覆盖，再考虑自动同步
CREATE TABLE IF NOT EXISTS exchange_calendar (
    exchange TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    is_open INTEGER NOT NULL CHECK(is_open IN (0, 1)),
    session_open_at TEXT,
    session_close_at TEXT,
    source TEXT NOT NULL,
    verification_status TEXT NOT NULL
        CHECK(verification_status IN ('verified', 'unverified')),
    PRIMARY KEY(exchange, trade_date)
);

-- 上传暂存：只存相对路径，绝不把绝对路径返回给客户端
CREATE TABLE IF NOT EXISTS ingest_uploads (
    upload_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    original_name TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    relative_path TEXT NOT NULL,   -- 相对 data/private/uploads/
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_by TEXT NOT NULL
);

-- 后台作业：比较/评分/实验/备份/报告
CREATE TABLE IF NOT EXISTS job_runs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK(status IN ('queued', 'running', 'success', 'failed', 'cancelled')),
    params_json TEXT NOT NULL,
    result_json TEXT,
    error_code TEXT,
    error_detail TEXT,
    requested_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

-- 审计哈希链：追加写，不更新
CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id TEXT NOT NULL UNIQUE,
    occurred_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT,
    request_id TEXT,
    detail_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);

-- 文档版本：每日作战单、决策卡、周复盘、观察池
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    document_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    content_markdown TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    subject_type TEXT,               -- trade | decision_batch | week | account
    subject_id TEXT,
    supersedes_document_id TEXT REFERENCES documents(document_id),
    UNIQUE(kind, document_key, version),
    UNIQUE(kind, document_key, content_sha256)
);

CREATE INDEX IF NOT EXISTS idx_documents_subject
    ON documents(subject_type, subject_id);

-- 报告索引：文件仍由报告发布器写，数据库只记相对路径与哈希
CREATE TABLE IF NOT EXISTS report_artifacts (
    artifact_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    run_id TEXT,
    file_name TEXT NOT NULL,
    relative_path TEXT NOT NULL,   -- 相对 --report-root
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(kind, run_id, file_name, sha256)
);

-- 规则激活指针：文件是内容，数据库记“哪一版在生效、谁激活”
CREATE TABLE IF NOT EXISTS active_rules (
    scope TEXT PRIMARY KEY,           -- risk | comparison | scoring
    rule_id TEXT NOT NULL,
    activated_at TEXT NOT NULL,
    activated_by TEXT NOT NULL,
    note TEXT
);

-- 远程/多设备令牌（仅形态 B 需要）
CREATE TABLE IF NOT EXISTS api_tokens (
    token_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    token_sha256 TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
```

### 8.2 列增量

```sql
ALTER TABLE accounts ADD COLUMN display_name TEXT;
ALTER TABLE accounts ADD COLUMN account_ref TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_ref ON accounts(account_ref);
ALTER TABLE import_batches ADD COLUMN source_name TEXT;
ALTER TABLE market_prices ADD COLUMN ingested_at TEXT;
ALTER TABLE instrument_classifications ADD COLUMN known_at TEXT;
ALTER TABLE decision_batches ADD COLUMN packet_json TEXT;
ALTER TABLE decision_batches ADD COLUMN decided_by TEXT;
ALTER TABLE corporate_actions ADD COLUMN announced_at TEXT;
ALTER TABLE corporate_actions ADD COLUMN ex_date TEXT;
ALTER TABLE corporate_actions ADD COLUMN pay_date TEXT;
```

历史行处理：

- `account_ref` 迁移时按 `acc_` + `sha256(account_id)[:8]` 回填（派生值，不改变历史事实）；
  之后保持不变，URL 与审计都用它。
- `display_name` 为空 → 显示 `account_ref`，不回填猜测。
- `source_name` 为空 → 只显示哈希，不显示旧绝对路径。
- `ingested_at`/`known_at` 为空 → 视为“知识时间未知”；点时查询标 `unverified`，不假装当时可见。
- `packet_json` 为空 → 历史批次显示“原始包未留存”，不补造。
- 不重写历史哈希、不删除旧列；旧绝对路径留在库里供本机审计，但**永不出 API**。
- 新导入的 `source_path` 写 `upload://<upload_id>` 或仓库相对路径，真实原始文件名放
  `source_name`；这样既保留审计线索，又不再扩散本机绝对路径。

### 8.3 迁移策略

```text
启动
  → 读取 schema_version
  → 若为 v2：获取独占锁
  → 备份到 data/private/backups/pre-v3-<UTC时间>.sqlite3
  → PRAGMA integrity_check
  → 按序执行 v3 步骤（每步一个事务）
  → 写入 schema_migrations(version=3, checksum, applied_at)
  → 校验 REQUIRED_TABLES 与新列
  → 启动服务
失败
  → 回滚当前步骤
  → 保留备份并拒绝启动
  → 日志给出恢复命令（不打印绝对路径给浏览器）
```

要求：

- 新增 `schema_migrations` 表；`initialize()` 只负责“检测 + 调用迁移器”。
- 迁移步骤可重入；重复启动不重复备份、不重复执行。
- 测试覆盖：v2 夹具 → v3；中断后重试；备份失败拒绝启动；迁移后旧 CLI 命令仍通过。
- 备份使用 `scripts/backup_db.py` 的 SQLite Backup API 逻辑，不直接复制 WAL 主文件。

## 9. HTTP API

### 9.1 约定

| 项 | 约定 |
|---|---|
| Base | `/api/v1` |
| 编码 | `application/json; charset=utf-8`；错误 `application/problem+json` |
| 金额 | 十进制字符串，例如 `"12345.67"`；禁止 JSON number |
| 日期 | `YYYY-MM-DD`（交易所本地日） |
| 时间 | RFC 3339 带偏移，例如 `2026-10-18T12:01:03+08:00`；存储用 UTC 亦可，但必须带偏移 |
| ID | 不透明前缀：`run_`、`batch_`、`universe_`、`job_`、`doc_`、`acc_` |
| 分页 | `?limit=50&cursor=<opaque>`；响应含 `next_cursor`；默认 50，最大 200 |
| 过滤/排序 | 只接受 allowlist 字段；未知字段返回 400 `unsupported_filter` |
| 幂等 | 写接口接受 `Idempotency-Key`；映射到内容哈希；重复请求返回同一结果 |
| 并发 | 读支持 `ETag`/`If-None-Match`；文档更新支持 `If-Match` |
| 请求 ID | 响应头 `X-Request-Id`；错误体也带 `request_id` |
| 缓存 | 私有数据 `Cache-Control: no-store` |

### 9.2 认证与会话

```text
首次启动
  ledger web --db data/private/ledger.sqlite3 --host 127.0.0.1 --port 8787
  → 打印一次性 bootstrap token（只打印一次，同时写入权限 0600 的本地文件）

登录
  POST /api/v1/session  {"token": "..."}
  → Set-Cookie: ledger_session=<signed>; HttpOnly; SameSite=Strict; Path=/
  → 返回 CSRF token（同时写入非 HttpOnly 的 ledger_csrf Cookie）

后续请求
  Cookie: ledger_session=...
  X-CSRF-Token: ...（仅非 GET）
  Origin/Host 校验：只接受配置的 host:port
```

- 默认只绑 loopback；绑定非 loopback 必须显式 `--allow-remote`，且要求 TLS 由反代/隧道终止。
- 登录失败按 IP + 全局双维度限流；令牌只存哈希。
- 会话签名密钥从 `LEDGER_WEB_SECRET` 读取；未设置时生成并保存在 `data/private/web-secret`（0600）。
- 所有写操作记录 `actor`（`local` 或令牌 label）和 `request_id`。

### 9.3 错误码

| HTTP | code 示例 | 场景 |
|---|---|---|
| 400 | `invalid_request`、`unsupported_filter`、`invalid_decimal` | 参数/编码错误 |
| 401 | `unauthenticated` | 无会话/令牌 |
| 403 | `csrf_failed`、`forbidden_origin` | CSRF/来源校验失败 |
| 404 | `not_found` | 资源不存在 |
| 409 | `conflicting_universe_freeze`、`conflicting_active_decision_batch`、`duplicate_import` | 内容冲突/幂等冲突 |
| 412 | `precondition_failed` | `If-Match` 不匹配 |
| 413 | `upload_too_large` | 超过大小限制 |
| 415 | `unsupported_media_type` | 非 CSV/JSON |
| 422 | `validation_failed` | 业务校验失败，`fields` 给出明细 |
| 429 | `rate_limited` | 登录/上传过频 |
| 500 | `internal_error` | 未预期异常，详情只进日志 |
| 503 | `database_busy`、`read_only` | 锁超时/只读模式 |

错误体：

```json
{
  "type": "https://ledger.local/problems/validation_failed",
  "title": "决策包校验失败",
  "status": 422,
  "code": "validation_failed",
  "detail": "orders[0] missing keys: risk_budget_r, stress_stop_price",
  "fields": [{"path": "orders[0].risk_budget_r", "reason": "missing"}],
  "request_id": "req_01J..."
}
```

### 9.4 端点

阶段：M1 只读驾驶舱；M2 导入与股票池；M3 决策台；M4 复盘与实验。

#### 读

| 方法 | 路径 | 用途 | 阶段 |
|---|---|---|---|
| GET | `/api/v1/meta` | 版本、schema、账户列表、当前规则、数据截止日 | M1 |
| GET | `/api/v1/dashboard?account=` | 首屏聚合 | M1 |
| GET | `/api/v1/accounts/{account}/snapshots` | 快照列表 | M1 |
| GET | `/api/v1/accounts/{account}/snapshot?as_of=` | 单日快照 + 持仓 | M1 |
| GET | `/api/v1/accounts/{account}/positions?as_of=` | 持仓 + 缺价/分类状态 | M1 |
| GET | `/api/v1/accounts/{account}/risk?as_of=` | 风险快照（复用 `evaluate_portfolio`） | M1 |
| GET | `/api/v1/accounts/{account}/exposure?as_of=&by=` | 暴露聚合 | M1 |
| GET | `/api/v1/accounts/{account}/performance?from=&to=` | 净值/回撤序列 | M1 |
| GET | `/api/v1/data-health?account=` | 数据健康 | M1 |
| GET | `/api/v1/instruments/{symbol}` | 分类、行情、成交档案 | M2 |
| GET | `/api/v1/universes` | 周股票池列表 | M2 |
| GET | `/api/v1/universes/{id}` | 成员、排除原因、哈希 | M2 |
| GET | `/api/v1/decision-context?universe_id=&as_of=&next_session=` | 只读上下文 | M3 |
| GET | `/api/v1/decision-batches?from=&to=&status=` | 决策历史 | M3 |
| GET | `/api/v1/decision-batches/{id}` | 批次 + 订单 + 证据 | M3 |
| GET | `/api/v1/comparisons` | 四轨运行列表 | M4 |
| GET | `/api/v1/comparisons/{run_id}` | 运行摘要 | M4 |
| GET | `/api/v1/comparisons/{run_id}/daily?track=` | 日序列 | M4 |
| GET | `/api/v1/comparisons/{run_id}/events?track=` | 事件流（分页） | M4 |
| GET | `/api/v1/scorecards?run_id=` | 评分卡 | M4 |
| GET | `/api/v1/experiments?status=` | 规则实验 | M4 |
| GET | `/api/v1/reports?kind=&run_id=` | 报告索引 | M4 |
| GET | `/api/v1/reports/{artifact_id}` | 下载（Markdown / CSV / JSON） | M4 |
| GET | `/api/v1/validation` | 结构化校验结果 | M1 |
| GET | `/api/v1/audit?from=&to=` | 审计尾链 | M3 |
| GET | `/api/v1/jobs/{job_id}` | 作业状态 | M3 |
| GET | `/api/v1/jobs/{job_id}/events` | SSE 进度 | M3 |

路径里的 `{account}` 是 `acc_<hash8>` 形式的不透明引用，**不是券商账号**；券商账号只在导入
时作为输入，不进入 URL、日志或响应。账户显示名来自 `accounts.display_name`，为空时显示引用。

#### 写

| 方法 | 路径 | 用途 | 阶段 |
|---|---|---|---|
| POST | `/api/v1/session` | 登录换会话 | M1 |
| POST | `/api/v1/uploads` | 上传文件，返回 `upload_id` + 预览 | M2 |
| POST | `/api/v1/imports/trades` | 提交成交导入 | M2 |
| POST | `/api/v1/imports/prices` | 提交行情导入 | M2 |
| POST | `/api/v1/imports/classifications` | 提交分类导入 | M2 |
| POST | `/api/v1/imports/holdings` | 提交持仓 + 账户汇总 | M2 |
| POST | `/api/v1/imports/statements` | 提交对账单 | M2 |
| POST | `/api/v1/universes` | 冻结周股票池 | M2 |
| POST | `/api/v1/evidence` | 录入闸口/证据 | M3 |
| POST | `/api/v1/decision-batches/preview` | 规范化 + 校验，返回预览哈希与警告（不写入） | M3 |
| POST | `/api/v1/decision-batches` | 冻结决策（服务器时间） | M3 |
| POST | `/api/v1/decision-batches/{id}/supersede` | 替换当日决策 | M3 |
| POST | `/api/v1/comparisons` | 启动比较作业 | M4 |
| POST | `/api/v1/scorecards` | 启动评分作业 | M4 |
| POST | `/api/v1/experiments/{id}/testing` | 进入测试 | M4 |
| POST | `/api/v1/experiments/{id}/decision` | 记录批准/拒绝 | M4 |
| POST | `/api/v1/documents` | 新建文档版本 | M3 |
| POST | `/api/v1/backups` | 启动备份作业 | M4 |

补充约定：

- 比较作业默认从 `exchange_calendar` 推导交易日；允许显式 `trading_dates` 覆盖，
  但必须带 `calendar_override=true` 并写入审计。节假日不猜。
- 观察池仍以 Markdown 作为冻结输入（保持现有解析器与哈希语义），页面提供结构化编辑：
  服务端先解析并返回 `members`、`ambiguous`、`ignored`，用户确认后再序列化为 canonical
  Markdown；写回前展示内容哈希，避免正则解析的隐性歧义。
- 决策冻结前必须先调用 `/preview`；确认框里的哈希来自预览，冻结响应返回最终
  `output_sha256`。如果两者不一致，说明期间上下文或证据变了，必须重新预览。

### 9.5 示例

**Dashboard**

```json
{
  "as_of": "2026-10-16",
  "health": {
    "status": "yellow",
    "blocking": [],
    "warnings": [
      {"code": "price_stale", "subject_type": "symbol", "subject_id": "600000",
       "detail": "行情截至 2026-10-15", "affects": ["risk_check"], "remediation": "导入 10-16 行情"}
    ]
  },
  "account": {
    "ref": "acc_7f3a91c2",
    "display_name": "信用账户",
    "net_asset": "2345678.90",
    "cash_ratio": "0.123",
    "stock_to_nav": "0.931",
    "status": "green",
    "reliable_for_execution": true
  },
  "permissions": {
    "active_attack": "conditional",
    "reasons": ["market_gate_unverified"]
  },
  "due": [
    {"kind": "decision_batch", "as_of": "2026-10-19",
     "deadline": "2026-10-19T09:15:00+08:00", "status": "missing"}
  ]
}
```

**上传预览**

```json
POST /api/v1/uploads?kind=trades
Content-Type: multipart/form-data

{
  "upload_id": "upl_01J...",
  "sha256": "9f2c...",
  "original_name": "trades-2026-10.csv",
  "detected_encoding": "utf-8-sig",
  "rows": 128,
  "preview": [{"row": 2, "trade_date": "2026-10-08", "symbol": "600000", "action": "cash_buy", "quantity": "1000"}],
  "errors": [],
  "warnings": [{"code": "duplicate_file_sha256", "detail": "该文件已成功导入过"}]
}
```

**冻结决策**

```json
POST /api/v1/decision-batches
Idempotency-Key: 0b9e...（客户端 UUID，可省略；服务端另以 output_sha256 去重）
Content-Type: application/json

{
  "packet": { "schema_version": 1, "...": "..." },
  "client_prepared_at": "2026-10-18T20:00:00+08:00"
}
```

```json
201 Created
{
  "batch_id": "dec_01J...",
  "status": "ready",
  "verification_status": "verified",
  "received_at": "2026-10-18T12:01:03Z",
  "output_sha256": "3f2a...",
  "warnings": []
}
```

晚于截止：

```json
201 Created
{
  "batch_id": "dec_01J...",
  "status": "late",
  "verification_status": "unverified",
  "warnings": [{"code": "late_packet", "detail": "服务器接收时间晚于执行截止"}]
}
```

冲突：

```json
409 Conflict
{
  "code": "conflicting_active_decision_batch",
  "detail": "2026-10-19 的 actual 轨道已有生效批次",
  "request_id": "req_01J..."
}
```

**作业**

```json
POST /api/v1/comparisons
202 Accepted
{"job_id": "job_01J...", "status": "queued", "links": {"self": "/api/v1/jobs/job_01J..."}}
```

```json
GET /api/v1/jobs/job_01J...
{
  "job_id": "job_01J...",
  "kind": "comparison",
  "status": "running",
  "progress": {"stage": "prices", "done": 120, "total": 300},
  "created_at": "2026-10-18T12:02:00Z",
  "started_at": "2026-10-18T12:02:01Z"
}
```

SSE：

```text
event: progress
data: {"stage":"prices","done":180,"total":300}

event: done
data: {"run_id":"cmp_01J...","status":"success"}
```

## 10. 前端设计

### 10.1 技术选择

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| Jinja2 + HTMX + 少量 JS | 无 Node、无构建、SSR 快、表单/表格自然 | 复杂交互弱 | **v1 采用** |
| React/Vite SPA | 交互强、生态好 | 引入 Node 与构建链、首屏重、离线复杂 | 以后需要时再加 |
| 纯 stdlib `http.server` | 零依赖 | 模板/表单/上传/安全都要手写 | 不采用 |

图表用 ECharts，**vendored 到 `web/static/vendor/`**，保留其 LICENSE 与版本号，不走 CDN；
字体用系统字体，不引外部资源。所有 JS 放静态文件，模板不写内联脚本，便于 CSP 收紧。

### 10.2 信息架构

```text
/                         今日
/portfolio                组合与风险
/portfolio/{account}      账户详情
/research/watchlist       观察池
/research/instruments     标的档案
/decisions                决策台
/decisions/history        决策历史
/comparisons              四轨对照
/reviews                  周报与评分
/reviews/experiments      规则实验
/data                     数据健康
/data/imports             导入批次
/settings                 账户/规则/日历/令牌/备份
```

### 10.3 页面线框

**今日**

```text
┌──────────────────────────────────────────────────────────────────────┐
│ 投资账本   今日  组合  研究  决策  复盘  数据  设置     2026-10-18 周日 16:34 │
├──────────────────────────────────────────────────────────────────────┤
│ ⚠ 数据健康 黄：600000 行情截至 10-15；账户快照 10-16 已核实；1 个导入失败     │
│   [查看 2 个待处理项]                                                  │
├──────────────────────────────────┬───────────────────────────────────┤
│ 账户权限                          │ 今日待办                           │
│ 现金/净值   12.3%   ● 绿          │ [ ] 冻结 10-19 决策（截止 09:15）  │
│ 股票/净值   0.93x   ● 绿          │ [ ] 复核 3 个未核实分类             │
│ 单票最大    7.1%    ▲ 黄          │ [ ] 处理 1 个失败导入               │
│ 结论：可进攻（有条件）             │                                   │
├──────────────────────────────────┴───────────────────────────────────┤
│ 净值与回撤（近 20 个交易日）          暴露（行业 / 产业链 / 驱动）        │
│ [折线图 + 回撤阴影]                  [堆叠条形图 + 表格]                │
├──────────────────────────────────────────────────────────────────────┤
│ 持仓 8 · 现金 2 · 融资 1                              [查看全部]        │
│ 代码   名称   数量    成本    现价    市值      权重   状态              │
│ 600000 浦发   10,000  10.50   10.80   108,000   4.6%   ⚠ 行情滞后       │
│ 000001 平安   20,000  11.20   11.35   227,000   9.7%   ✓ 已核实         │
└──────────────────────────────────────────────────────────────────────┘
```

**决策台**

```text
第 1 步 上下文（只读）        第 2 步 订单与证据           第 3 步 冻结
┌──────────────────────────────────────────────────────────────────────┐
│ 2026-10-19 决策包    宇宙 2026-10-13 · 规则 v1 · 截止 10-18 15:00       │
│ 证据缺失：account_gate、600000.classification_gate                      │
│ [打开上下文] [复制哈希]                                                 │
├──────────────────────────────────────────────────────────────────────┤
│ 订单                                                                   │
│ 轨道   动作  标的    目标权重  最大权重  R预算  压力止损  失效条件         │
│ actual 买入  600000  5.0%      6.0%      0.5R   9.80      跌破年线        │
│ [+ 添加订单]                                                            │
├──────────────────────────────────────────────────────────────────────┤
│ 校验                                                                   │
│ ✗ 买入必须填写 risk_budget_r / stress_stop_price / max_open_gap_pct     │
│ ✓ 所有证据 available_at <= cutoff                                      │
│ ✓ 标的不在冻结宇宙之外                                                  │
├──────────────────────────────────────────────────────────────────────┤
│ 冻结后不可修改。预览哈希：3f2a91c2…（冻结后写回最终 output_sha256）        │
│ [ 冻结决策 ]  需输入 3f2a91c2 确认                                       │
└──────────────────────────────────────────────────────────────────────┘
```

**数据健康**

```text
┌ 数据健康 ─────────────────────────────────────────────────────────────┐
│ 账户 gf-credit（信用账户）    快照 2026-10-16 已核实        ● 可用      │
│ 成交 1,284 笔                 最近 2026-10-16               ✓          │
│ 行情 287 / 300 只             最近 2026-10-16               ⚠ 13 只滞后 │
│ 分类 282 / 300 已核实         18 只未核实                    ⚠          │
│ 收盘对账                      10-16 现金/持仓一致            ✓          │
│ 导入批次                      1 个失败                       ⚠ [查看]   │
├ 建议动作 ─────────────────────────────────────────────────────────────┤
│ 1. 导入 13 只滞后行情（影响风险检查）        [去导入]                   │
│ 2. 复核 18 只未核实分类（影响股票池与风控）  [去复核]                   │
│ 3. 重试 1 个失败导入                         [查看批次]                 │
└──────────────────────────────────────────────────────────────────────┘
```

### 10.4 组件与交互规则

| 规则 | 做法 |
|---|---|
| 缺失状态 | `unknown` 灰色虚线框 + 问号；`unverified` 琥珀色描边；`blocked` 红色；不显示 0 代替 |
| 冻结确认 | 禁用按钮 → 输入输出哈希前 8 位 → 显示影响摘要 → 提交；禁止乐观更新 |
| 截止倒计时 | 服务端渲染 `deadline`，前端只做倒计时；过期后按钮变为“补录（late）”并解释后果 |
| 双时区 | 默认北京时间；用户本地不同则并列显示，例如 `09:15 CST / 01:15 UTC` |
| 数字 | `font-variant-numeric: tabular-nums`；金额右对齐；百分比 1 位小数；不在表格里做四舍五入入库 |
| 颜色 | 红/绿只用于“状态”，不用于涨跌；涨跌用符号与文字，避免色盲与语义混淆 |
| 追溯 | 每个卡片右上角有“来源”按钮，打开抽屉显示 `run_id`、`as_of`、`rule_id`、哈希 |
| 文档关联 | 成交、决策批次、周复盘都能跳到关联的决策卡/日志；没有关联时显式显示“未记录” |
| 危险操作 | 备份、迁移、删除草稿需二次确认；删除只允许未冻结草稿 |
| 键盘 | `/` 聚焦搜索，`g d` 今日，`g p` 组合，`?` 快捷键；表格支持 j/k 移动 |
| 空状态 | 区分“没有数据”和“数据未核实”，给出下一步链接 |
| 错误 | 页面顶部显示 `request_id` 与可复制的错误码；不显示堆栈或绝对路径 |

### 10.5 视觉规范

```css
:root {
  --bg: #ffffff;
  --surface: #f6f8fa;
  --text: #1f2328;
  --muted: #656d76;
  --border: #d0d7de;
  --ok: #1a7f37;
  --warn: #9a6700;
  --danger: #cf222e;
  --unknown: #6e7781;
  --accent: #0969da;
  --radius: 6px;
  --row: 32px;
}
```

- 中文优先，数字与代码用等宽字体栈；正文 14px，表格 13px，标题 20/16px。
- 表格紧凑、表头吸顶、列可隐藏；移动端卡片化。
- 深色模式作为 P2，不阻塞 v1。
- 对比度至少 4.5:1；状态不能只靠颜色，必须同时有图标和文字。
- 表格有 `caption`/`aria-label`；焦点可见；对话框焦点陷阱与 Esc 关闭。
- 不使用大面积渐变、阴影和动画；冻结/提交只用 150ms 的状态过渡。

### 10.6 移动端

v1 移动端只读：今日、组合、决策历史、报告下载。
冻结、导入、迁移在移动端隐藏或要求“桌面端完成”，避免误触。
PWA（离线缓存 shell、添加到主屏）作为 M5 可选项；不缓存 API 数据。

## 11. 安全与隐私

### 11.1 威胁模型

| 威胁 | 场景 | 控制 |
|---|---|---|
| 本地恶意网页 CSRF/DNS rebinding | 浏览器访问了恶意站点，向 `127.0.0.1:8787` 发请求 | `Host` 校验、`Origin` 校验、`SameSite=Strict`、CSRF token、默认需登录 |
| 局域网窃听/未授权访问 | 绑定 `0.0.0.0` | 默认只绑 loopback；远程必须隧道/反代 + TLS |
| 恶意 CSV | 公式注入、超大文件、异常编码、路径字段 | 大小/行数上限、编码白名单、字段白名单、导出转义、上传目录隔离 |
| XSS | 日志/观察池 Markdown 含脚本 | Jinja2 自动转义；Markdown 渲染禁用原始 HTML；CSP |
| 路径穿越 | 报告下载/上传文件名 | 客户端不传路径；artifact_id 查库；解析后校验在报告根目录内 |
| 数据泄露 | 截图、日志、错误体、URL | 默认脱敏；日志不含金额/账户；URL 用不透明 ID；演示模式全合成 |
| 供应链 | 第三方包/前端 CDN | 核心零依赖；Web 依赖锁定版本；静态资源 vendored；无 CDN |
| 设备丢失 | 笔记本未加密 | 依赖全盘加密；令牌可吊销；会话短期有效 |

### 11.2 脱敏规则

| 数据 | API/页面 | 日志 | 报告 |
|---|---|---|---|
| 券商账户号 | 不返回；用 `acc_<hash8>` + `display_name` | 不记录 | 报告已替换为 `[redacted-account]` |
| 绝对路径 | 不返回；只返回 `source_name` + `sha256` | 只记录相对路径 | 不出现 |
| 原始文件名 | 可显示清洗后的 basename | 可记录哈希 | 不出现 |
| 金额 | 返回精确字符串 | 不记录 | 按现有报告规则 |
| 证券名称/代码 | 返回 | 可记录代码 | 可返回 |

### 11.3 上传与导出

- 上传：仅允许 `.csv`、`.json`、`.md`；最大 20 MB；CSV 最大 200,000 行；拒绝 NUL 字节与压缩包。
- 编码：优先 `utf-8-sig`；检测到 GB18030 时提示确认，不静默转换；其他编码直接 415。
- 存储：`data/private/uploads/<upload_id>`，随机名，权限 0600，过期 24 小时清理。
- 导出 CSV：UTF-8 BOM；以 `= + - @` 开头的单元格前置 `'`；文件名只保留安全字符。
- 报告下载：按 `artifact_id` 查 `report_artifacts`，把 `relative_path` 拼到 `--report-root` 后
  `resolve()`，必须仍在根目录内；`Content-Disposition: attachment`；`X-Content-Type-Options: nosniff`。

### 11.4 安全响应头

```text
Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: no-referrer
Permissions-Policy: geolocation=(), camera=(), microphone=()
Cache-Control: no-store
```

## 12. 运维与部署

### 12.1 启动

```bash
python -m pip install -e '.[web]'
ledger web --db data/private/ledger.sqlite3 --host 127.0.0.1 --port 8787
```

启动顺序：

1. 检查 Python 版本与 `[web]` 依赖。
2. 打开数据库；`PRAGMA foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout=5000`。
3. 检查 `schema_version`；需要迁移则先备份、再迁移、再校验。
4. 获取写锁；启动单 worker 作业线程。
5. 绑定 loopback；打印 URL 与一次性 token。
6. 注册优雅关闭：停止接收请求 → 等待当前作业 → 关闭连接。

### 12.2 命令与开关

| 开关 | 作用 |
|---|---|
| `--db` | 数据库路径（必填） |
| `--host` / `--port` | 默认 `127.0.0.1:8787` |
| `--read-only` | 只读模式；隐藏所有写入口，拒绝写 API |
| `--allow-remote` | 允许非 loopback 绑定；必须配合 TLS 反代 |
| `--base-path` | 反代子路径，例如 `/ledger` |
| `--report-root` | 报告根目录，默认 `data/private/reports`；下载只允许此目录内 |
| `--no-jobs` | 只读部署不启动作业线程 |
| `--demo-db` | 使用指定的 `data/demo` 合成库，只读，页面顶部固定显示 `SYNTHETIC` 横幅 |
| `--rotate-token` | 轮换 bootstrap token 与本地令牌文件 |
| `--log-format json` | 结构化日志 |

### 12.3 依赖

```toml
[project.optional-dependencies]
web = [
  "fastapi>=0.115,<1",
  "uvicorn[standard]>=0.30,<1",
  "jinja2>=3.1,<4",
  "itsdangerous>=2.2,<3",
  "python-multipart>=0.0.9,<1",
]
dev = [
  "httpx>=0.27,<1",
  "ruff>=0.6",
  "mypy>=1.10",
]
```

核心 CI 不安装 `[web]`，继续验证“零第三方运行时依赖”；另加一个 web job 安装 extras 跑 API 测试。

### 12.4 反向代理与远程访问

推荐顺序：

1. **Tailscale/WireGuard** 组网，服务仍绑 `127.0.0.1`，手机通过隧道访问。
2. **Caddy/Nginx** 反代 + TLS，绑定 `127.0.0.1:8787`，只暴露反代端口。
3. **SSH 端口转发**，临时使用。

不要在公网直接暴露 8787；不要关闭 `Host` 校验；不要把令牌写进 URL。

### 12.5 备份与恢复

- 每日或每次迁移前自动备份；备份文件用 `backup_db.py` 的 API，不用 `cp`。
- 备份命名含 UTC 时间与 schema 版本；保留最近 N 份，旧份归档。
- 恢复流程写成脚本并在合成库上演练；恢复后跑 `validate` 和 `data-health`。
- 备份不加密时，至少放在全盘加密卷；远程传输走加密通道。

### 12.6 可观测性

- JSON 日志字段：`ts`、`level`、`request_id`、`actor`、`method`、`path`、`status`、`duration_ms`、`error_code`。
- 不记录金额、账户号、绝对路径、请求体。
- 慢查询阈值 100ms；慢请求阈值 1s。
- `/healthz` 返回 `{status, schema_version, db_ok, read_only, jobs_running}`；不返回路径。
- `audit_log` 提供 `/api/v1/audit` 只读尾链，并支持 `verify` 检查哈希链。

## 13. 性能与容量

| 指标 | 目标（本机） |
|---|---|
| 今日页 P95 | < 300 ms |
| 持仓/风险页 P95 | < 500 ms |
| 周报生成 | < 5 s（300 只、1 年） |
| 四轨比较（1 年、300 只） | < 30 s，后台作业 |
| 数据库规模 | 10 万成交、300 只、5 年行情，< 1 GB |

做法：

- 批量取价：`WHERE symbol IN (...) AND trade_date BETWEEN ? AND ?`，避免逐票逐日查询。
- 索引：`trades(account_id, trade_date)`、`market_prices(symbol, trade_date)`、`comparison_daily_portfolios(run_id, track, trade_date)`、`decision_batches(as_of_date, status)`、`audit_log(occurred_at)`。
- 列表强制分页；图表按日聚合，不下发原始逐笔。
- `ETag` 用规范化 JSON 哈希；`If-None-Match` 返回 304。
- 读连接 `PRAGMA query_only=ON`；写连接单例 + 队列。
- 不在请求线程里跑比较/评分；作业进度写内存队列 + `job_runs`。

## 14. 测试策略

| 层 | 内容 | 工具 |
|---|---|---|
| 领域 | 现有 269 项保持不变；新增现金事件重建、点时查询 | `unittest` |
| 应用 | 每个用例的成功/失败/幂等/锁冲突 | `unittest` + 合成库夹具 |
| 契约 | OpenAPI 快照、错误码、金额/日期编码、分页 | `schemas` + golden JSON |
| API | 认证、CSRF、Host、权限、404/409/422、下载 | `httpx.ASGITransport` |
| 并发 | 两线程同时冻结同一周/同一日；一个成功一个 409 | `threading` |
| 迁移 | v2 夹具 → v3；中断重试；备份失败拒绝启动 | 临时目录 |
| 安全 | 路径穿越、XSS、CSV 注入、上传超限、日志脱敏 | 负向用例 |
| E2E | 合成演示全流程（可选） | Playwright |

约束：

- 测试只用 `examples/synthetic/` 和临时目录，不读 `data/private/`。
- 黄金文件中的金额是字符串，禁止浮点。
- 每个写用例至少一个“失败后数据库无部分写入”的断言。
- 审计链测试：篡改任意一条 `detail_json` 后 `verify` 必须失败。

## 15. 实施路线

| 里程碑 | 范围 | 主要交付 | 人日 | 验收 |
|---|---|---|---|---|
| M0 应用层与契约 | 抽 `app/`、`Clock`、`write_unit`、DTO、错误码、迁移器 | CLI 行为不变；应用层单测 | 5–7 | 现有 269 项全绿；新增用例测试；无 Web 依赖 |
| M1 只读驾驶舱 | 今日、组合、风险、数据健康、校验 | SSR 页面 + `/api/v1` 读接口 | 6–8 | 首屏能回答“能不能进攻/缺什么”；P95 < 300ms |
| M2 导入与股票池 | 上传预览/提交、观察池编辑、冻结、导入批次 | 两阶段导入 + 股票池页 | 6–8 | 重复文件幂等；冲突 409；观察池过期可见 |
| M3 决策台 | 上下文、订单/证据表单、冻结、替换、作业/SSE | 决策台 + 审计 | 7–9 | 服务器时间权威；哈希确认；并发只成功一个 |
| M4 复盘与实验 | 四轨对照、评分卡、报告、实验审批、备份 | 图表 + 报告索引 | 6–8 | 页面/JSON/Markdown 同源；可下载校验 |
| M5 加固 | 远程访问、令牌轮换、CSP、恢复演练、移动只读 | 安全与运维文档 | 4–6 | 安全负向用例通过；恢复演练成功 |

合计约 **34–46 人日**（单人，含测试与文档）。如果只做“本机只读驾驶舱”，M0+M1 约 11–15 人日即可交付第一版。

### 15.1 建议的第一刀

先做 **M0 + M1**，不要碰写操作：

1. 把 `app/queries/dashboard.py` 和 `data_health.py` 写出来，用合成库测试。
2. 用 Jinja2 渲染今日页，数据全部来自 DTO。
3. 加 `/api/v1/dashboard` 和 `/api/v1/data-health`，用契约测试锁住字段。
4. 观察一周：如果首屏能替代“每天早上翻报告”，再进入 M2。

这样即使后续暂停，也不会留下一个半成品的写入口。

## 16. 明确不做

- 不做券商下单、委托回报、撤单。
- 不做实时行情、推送、分钟线。
- 不做多人协作、评论、分享链接。
- 不做自动决策、自动批准、自动改规则。
- 不在浏览器里实现第二套计算。
- 不编辑冻结数据，不静默修复缺失。
- 不把 Web 作为公网服务部署。

## 17. 待确认问题

以下问题会改变设计，建议在 M0 前定：

1. **访问范围**：只本机，还是手机/另一台电脑也要看？决定认证、TLS、只读模式。
2. **用户数**：严格单人，还是家人也会用？多人会推翻“单写入 + 无权限模型”的简化。
3. **行情来源**：继续手工 CSV，还是接数据 API？接 API 会引入调度、凭据、点时与限流。
4. **Markdown 的地位**：Obsidian 工作流是否必须保留？决定 `documents` 表与文件谁为主。
5. **前端构建链**：是否接受 Node/Vite？不接受就按本文的 SSR + HTMX。
6. **移动端**：只需要看，还是也要冻结？后者需要更强的确认与审计。
7. **数据迁移**：是否接受 v3 新表与列增量？如果不接受，Web 只能做只读展示。

## 18. 与现有文档的关系

- [架构与边界](architecture.md)：本文是其“演进方向”的具体化，不改变既有边界。
- [CLI 手册](cli.md)：Web 不替代 CLI；两者共用应用层，CLI 仍是自动化与排障入口。
- [私有数据与迁移](local-data.md)：Web 的备份、恢复、脱敏必须遵守同一套规则。
- [设计审查](design-review.md)：本文的每个 P0/P1 缺口都能在审查表里找到对应条目。
- [决策支持系统设计](decision-support-design.md)：本文之上的宏观/政策/行业/价格推演层，复用本文的应用层、读模型与认证。
