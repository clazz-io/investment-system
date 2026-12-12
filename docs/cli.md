# Investment Ledger

本地、可审计的投资账本与组合验证工具。SQLite 是唯一计算事实源；CSV、JSON 和 Markdown 是可再生报告。

## 能力边界

当前版本支持：

- 广发成交 CSV 和历史标准化账本导入。
- 重复文件幂等导入与整批失败回滚。
- 现金、融资、还款卖出、T+1和持仓不足处理。
- 单票、行业、产业链、盈利驱动及账户红线检查。
- `actual`、`no_leverage`、`red_gate`、`full_rules`四场景回放。
- `actual`、`filtered`、`shadow`、`hold`四轨周度决策对照。
- 冻结股票池、盘后决策、纪律评分和受控规则实验。
- 完整5/10/20日窗口事件研究。
- CSV、JSON、Markdown审计报告。
- schema v3：交易日历、审计哈希链、作业与文档表；版本化迁移（v2 升级前自动备份）。
- schema v4 / 决策支持 P0：板块六状态机、五维评分、证据卡、推理运行与判断登记
  （`import-sectors` / `analyze-sectors`），见下文「板块状态分析」。
- 应用服务层（`src/investment_ledger/app/`）：字节输入导入、服务器时钟冻结决策、独立证据录入、数据健康与仪表盘读模型。
- 可选 `[web]` extra：本机只读控制台（`ledger web`），见下文「Web 控制台」。

## 驾驶舱中的日期与复算

按上海日期查询持仓时，系统从最近一份日终快照起算，只应用快照次日至查询日的已入账交易、现金事件和公司行动。持仓接口返回起始快照日和 `holdings_status`。卖清显示空仓；交易无法对平时显示资料不足。补入历史成交后可以修正当时的账面数量。缺同期核验快照、行情过期或关键输入缺少可见时间时，风险接口会关闭 `reliable_for_execution`。历史板块判断、复核状态和风险所用行情、分类只取截止前可见的版本。首页、组合页和板块页均支持 `?as_of=YYYY-MM-DD`。

规则回放把盘中判定与收盘估值分别计算。已注明日期的期初持仓按日终状态解释，日期必须早于回放窗口。盘中采用当时可见的历史价格及已发生的成交，日终估值可随补录行情另建运行版本。新编号包含算法版本和实际采用的行情、分类、期初状态。旧归档若缺当时期初价格，收益率保留缺口。

## 宏观基座与点时查询（schema v6）

宏观数据按“数据期、发布时间、系统获知时间”分开保存。观测值只追加不覆盖；历史回放只允许使用 `known_at <= as_of` 的值，并按每个数据期选择当时已知的最新修订。`published_at > known_at`、未来 `known_at`、单位不一致或未知序列都会被拒绝。

特征与复合指标按业务日和知悉时点分别留存。对同一时点重试可复用相同输入，输入变更须以新的知悉时间登记。已有 v5 数据库使用 `ledger init --db <文件>` 升级；系统先备份文件，再保留每条旧记录实际留存的知悉时间。旧版曾被覆盖的结果只能从当时的独立备份寻找。截止时尚无可见记录的历史查询始终报告缺失；复核晚到原因时，可用较晚截止时点读取该版本的 `known_at`。

宏观状态会标记每个分项的数据期和有效截止日。日频采用下一工作日（周一到周五），周频下一周，月频和季频取下一期末，再加指标注册表的发布滞后天数。超过该日缺少新数据时，状态与市场机制显示未知、低置信；日频规则暂未细分各地法定节假日。旧版状态缺少计算有效期所需的元数据，读模型提示时效未经核实。

首阶段注册表在 [`config/macro-indicators-v1.json`](../config/macro-indicators-v1.json)，覆盖中国增长/通胀/信用/流动性/政策、美国国债名义收益率与实际收益率/通胀预期/曲线、DXY、HY OAS、VIX/MOVE、原油、铜、黄金等。美债不能只看 10Y：名义利率、实际利率和通胀预期要分开；曲线描述期限结构，不能单独推出股票买卖结论。

```bash
# 查看注册序列及来源状态
$PYTHON -m investment_ledger macro list --db "$LEDGER_DB" --json

# 查看某条序列在历史时点可见的最新值
$PYTHON -m investment_ledger macro latest --db "$LEDGER_DB" \
  --series US_10Y --as-of 2026-10-20 --json

# 查看中国/全球状态、传导假设与情景
$PYTHON -m investment_ledger macro state --db "$LEDGER_DB" --as-of 2026-10-20 --json
$PYTHON -m investment_ledger macro transmission --db "$LEDGER_DB" \
  --market A_SHARE --as-of 2026-10-20 --json
$PYTHON -m investment_ledger macro scenarios --db "$LEDGER_DB" --json
```

状态输出只描述证据支持的状态：`ready`、`unverified`、`incomplete`、`blocked`、`unknown`。宏观状态、政策公告和情景不会产生订单权限，也不能放宽单票、行业、产业链或盈利驱动红线。

A 股与美股使用共同的经济变量，但分开定价机制：A 股额外关注政策、国内流动性、主题、资金行为和板块状态；美股额外关注盈利预期、实际利率、回购、机构仓位和估值。两者不能共用一套“宏观利好=个股便宜”的规则。

回放与规则评估的 Python 接口为 `replay_state`、`walk_forward_rule` 和 `evaluate_rule_stability`，保存窗口、规则版本、输入哈希、覆盖率、缺失数、误报/漏报和失效区间。样本外稳定性只证明规则在给定样本上的分类/方向稳定性，不证明投资收益；缺少 `known_at` 或样本不足时会阻断评估。

这是决策实验室，不是下单系统或收益预测器。当前版本不支持实时行情、券商 API、自动下单、自动财务/估值抓取。Web 控制台是只读仪表盘，不含写操作与实时行情。

## 运行环境

核心只依赖 Python 3.11+ 标准库；支持 macOS/Linux，Windows 使用 WSL2。
所有命令在仓库根目录执行，先按 [README](../README.md) 安装并激活虚拟环境：

```bash
export PYTHON=python
export LEDGER_DB=data/private/ledger.sqlite3
```

查看命令：

```bash
$PYTHON -m investment_ledger --help
```

## 行业模板查询

行业模板是点时分类后的证据契约。它根据行业别名和 `stock_type` 返回需要核查的行业前景、个股经营质量、风险项和估值模型候选；它不抓取行情、不计算 PE/PB/PEG、不判断行业强弱，也不产生买入或仓位许可。

该命令不需要 `--db`，可以在没有实盘数据的环境运行：

```bash
$PYTHON -m investment_ledger industry-profile --list --json
$PYTHON -m investment_ledger industry-profile \
  --industry AI --stock-type growth --json
```

查询结果包含 `status`、`reason_codes`、`profile_id`、
`valuation_candidates`、`required_evidence`、`template_version` 和
`template_sha256`。六个首批模板及别名保存在
[`config/industry-profiles-v1.json`](../config/industry-profiles-v1.json)。
若行业未知或行业模板与股票分类不兼容，命令返回 JSON 错误载荷并以非零状态退出；系统不会静默选择相近行业模板。

```bash
$PYTHON -m investment_ledger industry-profile \
  --industry 银行 --stock-type growth --json
# status: incompatible_stock_type；不能进入估值候选
```

模板输出的“行业前景强”不等于“个股基本面强”，估值候选也不等于最终估值模型。仍须完成实时数据核查、历史分位、三情景和现有交易闸口。

## 标准流程

### 1. 初始化

```bash
$PYTHON -m investment_ledger init --db "$LEDGER_DB"
```

### 2. 导入成交

历史标准化账本：

```bash
$PYTHON -m investment_ledger import \
  --db "$LEDGER_DB" \
  --account gf-credit \
  --broker legacy \
  --file /absolute/path/to/trade-ledger.csv
```

广发 CSV：

```bash
$PYTHON -m investment_ledger import \
  --db "$LEDGER_DB" \
  --account gf-credit \
  --broker gf \
  --file /absolute/path/to/gf-trades.csv
```

广发适配器接受：成交日期、成交时间、证券代码、证券名称、业务名称、成交数量、成交价格、清算金额。关键字段缺失时整批失败。

### 3. 导入行情和点时分类

```bash
$PYTHON -m investment_ledger import-prices \
  --db "$LEDGER_DB" \
  --file /absolute/path/to/prices.csv

$PYTHON -m investment_ledger classify \
  --db "$LEDGER_DB" \
  --file /absolute/path/to/classifications.csv
```

分类文件必须包含：

```text
symbol,valid_from,valid_to,stock_type,framework_bucket,industry,industry_chain,profit_driver,trade_risk,verification_status,source
```

不得用未来分类覆盖历史日期；未核查记录填`verification_status=unverified`。

### 4. 重建持仓

期初状态示例：

```json
{
  "cash": "2000000",
  "debt": "0",
  "as_of_date": "2026-07-17",
  "state_verified": true,
  "positions": {
    "600000": {
      "name": "浦发银行",
      "quantity": "1000",
      "average_cost": "10.50",
      "lots": [
        {"acquired_date": "2026-07-01", "quantity": "1000"}
      ]
    }
  }
}
```

```bash
$PYTHON -m investment_ledger rebuild \
  --db "$LEDGER_DB" \
  --account gf-credit \
  --from 2026-07-18 \
  --as-of 2026-07-31 \
  --initial-state /absolute/path/to/opening-state.json \
  --out /absolute/path/to/rebuilt-state.json
```

`actual_fidelity_complete=false`表示期初持仓或流水不足，该状态不得用于正式组合绩效。
`state_verified`必须显式为`true`，且实际成交全部可完整重放，才会得到`actual_fidelity_complete=true`；字段缺失按未核实处理。期初账户核验与期初估值价格覆盖在报告中分别披露。

### 5. 风险检查

```bash
$PYTHON -m investment_ledger risk-check \
  --db "$LEDGER_DB" \
  --state /absolute/path/to/rebuilt-state.json \
  --as-of 2026-07-31 \
  --rules config/rules-v1.json \
  --out /absolute/path/to/risk.json
```

只有`reliable_for_execution=true`时，风险快照才可进入实盘下单前检查。红灯永远不能被数据不完整降级为黄灯。
当前`rules-v1`按普通个股8%、行业20%、产业链25%、盈利驱动30%执行，不自动启用核心现金流等例外；例外资格没有点时证据时按普通上限处理。

### 6. 四场景回放

```bash
$PYTHON -m investment_ledger replay \
  --db "$LEDGER_DB" \
  --account gf-credit \
  --from 2026-07-18 \
  --to 2026-10-18 \
  --rules config/rules-v1.json \
  --initial-state /absolute/path/to/opening-state.json \
  --sample-label out_of_sample \
  --out /absolute/path/to/report-dir
```

固定输出：`run-summary.json`、`scenario-summary.csv`、`daily-equity.csv`、`replay-events.csv`、`risk-snapshots.csv`、`report.md`。

### 7. 完整窗口事件研究

```bash
$PYTHON -m investment_ledger event-study \
  --db "$LEDGER_DB" \
  --account gf-credit \
  --from 2026-07-18 \
  --to 2026-10-18 \
  --out /absolute/path/to/event-study
```

5/10/20日结果只有拥有完整后续交易窗口才成熟。`pending`不进入均值、胜率、MAE或MFE。

## 周度决策对照

### 1. 导入账户事实

先导入券商对账单中的现金流、融资费用和明确公司行动，再导入持仓快照。没有可核验的账户汇总时不得传`--summary`，系统会保留`unverified`和`missing_account_summary`，不会从个股权重反推净资产。

```bash
$PYTHON -m investment_ledger import-statement \
  --db "$LEDGER_DB" --account gf-credit-history --broker gf \
  --file /absolute/path/to/statement.csv

$PYTHON -m investment_ledger import-holdings \
  --db "$LEDGER_DB" --account gf-credit-history --broker gf \
  --file /absolute/path/to/holdings.csv --as-of 2026-08-08
```

### 2. 周末冻结股票池

```bash
$PYTHON -m investment_ledger freeze-universe \
  --db "$LEDGER_DB" --account gf-credit-history \
  --week-start 2026-08-10 --cutoff 2026-08-08T23:59:59+08:00 \
  --holdings-as-of 2026-08-08 \
  --watchlist /absolute/path/to/watchlist-review.md \
  --config config/comparison-v1.json
```

过期观察池成员只保留审计记录并标记`stale_watchlist`，不获得买入资格；当前持仓仍进入退出/持有决策范围，但未核验状态不因此升级。

### 3. 每个收盘后冻结次日决策

冻结使用已核验的上交所交易日历。CSV 包含 `exchange,trade_date,is_open`，交易日填 1，休市日填 0。请覆盖决策日之后至目标交易日的每个自然日。缺日期或来源待核实时仍可准备研究上下文，输出 `calendar_unverified`，有效冻结须等到下一交易日可核实。

```bash
$PYTHON -m investment_ledger import-calendar \
  --db "$LEDGER_DB" --file /absolute/path/to/verified-sessions.csv \
  --source official-exchange-calendar --verification-status verified

$PYTHON -m investment_ledger prepare-decisions \
  --db "$LEDGER_DB" --universe-id UNIVERSE_ID \
  --as-of 2026-08-10 --next-session 2026-08-11 \
  --rules config/rules-v1.json \
  --out /absolute/path/to/decision-context.json

$PYTHON -m investment_ledger freeze-decisions \
  --db "$LEDGER_DB" --file /absolute/path/to/decision-packet.json
```

系统按本机接收时间与下一交易日北京时间 09:15 判迟。兼容参数 `--received-at` 只记录客户端声明的时间，历史补录无法取得当时有效的决策槽。股票池、持仓日和所选规则必须在证据截止时可用。结构化决策包必须来自同日上下文和当时可用证据。缺失决策不会事后补写；由成交反推的`execution-derived-intent`只用于校准审计，不能冒充盘前计划。

### 4. 比较并评分

`--trading-dates`必须显式列出交易日，系统不自行猜测节假日。校准数据使用`backfill_unverified`；只有在截止前冻结的真实盘后决策才使用`forward`。

```bash
$PYTHON -m investment_ledger compare \
  --db "$LEDGER_DB" --account gf-credit-history \
  --from 2026-08-03 --to 2026-08-07 --opening-snapshot 2026-08-02 \
  --universe-id UNIVERSE_ID --rules config/rules-v1.json \
  --config config/comparison-v1.json --sample-label backfill_unverified \
  --trading-dates 2026-08-03,2026-08-04,2026-08-05,2026-08-06,2026-08-07

$PYTHON -m investment_ledger weekly-score \
  --db "$LEDGER_DB" --run-id RUN_ID --scoring config/scoring-v1.json \
  --out /absolute/path/to/report-dir \
  --journal /absolute/path/to/YYYY-MM-DD-weekly-comparison.md
```

报告固定发布七个文件，并以评分配置哈希绑定结果。行情、期初净资产、账户汇总、决策或成交证据不足时，仅相关结论显示`not comparable`；系统不填补收益、归因或执行分。

### 5. 月度规则实验

```bash
$PYTHON -m investment_ledger evolve \
  --db "$LEDGER_DB" --through 2026-08-31 \
  --scoring config/scoring-v1.json \
  --out /absolute/path/to/evolution.json
```

规则实验只生成观察、候选和测试证据。晋级与最终采用都需人工批准，命令不会自动修改`config/rules-v*.json`。

### 6. 校验与失败语义

```bash
$PYTHON -m investment_ledger validate --json --db "$LEDGER_DB"
```

命令以JSON输出操作结果；失败时返回非零状态且不打印成功JSON。缺失或过期证据一律显式标为未核查，并关闭受影响的买入、绩效或归因结论。

## 验证

```bash
PYTHONPATH=src $PYTHON -m unittest discover -s tests -v
$PYTHON -m investment_ledger validate --db "$LEDGER_DB"
```

## 板块状态分析（决策支持 P0）

按 [板块状态判定协议](../framework/Investment-System/decision/regime-triggers.md) 与
[决策支持系统设计](decision-support-design.md) P0 实现。每个板块每日收盘只输出一个
六状态结论（主升/高位分歧/退潮确认/底部观察/反转试错/反转确认），五维分数
（相对强弱/宽度/龙头/资金成交/基本面）中前四维由 `market_prices` 计算，基本面必须
人工输入（缺数据不是 1 分）；关键数据缺失阻断主升与反转确认，但永不单独触发退潮。

```bash
# 1. 注册板块与成员（成员的行情先经 import-prices 导入）
$PYTHON -m investment_ledger import-sectors --db "$LEDGER_DB" \
  --sectors sectors.csv --members members.csv \
  --taxonomy-version v1 --source manual --valid-from 2026-01-01

# 2. 每日收盘后运行（fundamentals 为人工 JSON：{"sector_id": 0|1|2}）
echo '{"semiconductor": 1}' > fundamentals.json
$PYTHON -m investment_ledger analyze-sectors --db "$LEDGER_DB" \
  --as-of 2026-10-16 --fundamentals fundamentals.json
# 周复盘升级反转确认→主升时加 --weekly-review
```

- sectors.csv 列：`sector_id,name,parent_id,benchmark_id,description`；members.csv 列：
  `sector_id,symbol,name,weight`。基准是成员列表形式的板块（等权），首次建卡固定，
  中途换基准会被拒绝并要求新建证据卡。
- 每次运行写入 `analysis_sector_states`（含 streaks/证据/缺失/inputs_hash）、
  `analysis_inference_runs`（可回放）与 `decision_snapshots`（scope=sector 的证据，
  进入决策上下文）；全部操作进审计哈希链。
- 资金成交维度为成交量代理（5 日/20 日均量比）；无 ETF 申赎数据时该维度上限 1 分，
  证据中记录 `volume_proxy_no_etf_flow_data`。
- `ledger web` 的「板块板」页面与 `/api/v1/sectors` 提供只读视图。

## Web 控制台

可选组件，核心包不安装任何第三方依赖；安装后可启动本机只读控制台：

```bash
python -m pip install -e '.[web]'
ledger web --db "$LEDGER_DB" --host 127.0.0.1 --port 8787
```

- 首次启动在数据库同目录生成权限 0600 的 `web-token` 文件，登录时使用其中的一次性
  bootstrap token；`--rotate-token` 轮换。
- 默认只绑 loopback；绑定非 loopback 必须显式 `--allow-remote` 并由反向代理/隧道终止
  TLS，不要直接暴露到公网。
- 页面：今日（数据健康 + 权限结论 + 待办 + 持仓）、数据健康、组合与风险；金额一律
  十进制字符串，缺失状态显式渲染，不做第二套计算。
- API（`/api/v1`，会话 + CSRF）：`meta`、`dashboard`、`data-health`、
  `accounts/{ref}/positions`、`accounts/{ref}/risk`、`validation`、`audit`、
  `audit/verify`，以及只读宏观的 `macro/series`、`macro/series/{id}`、`macro/state`、
  `macro/transmission`、`macro/scenarios`；`{ref}` 是 `acc_<hash8>` 不透明引用，不是券商账号。
- `--read-only` 以只读连接打开现有账本并校验表及版本。文件缺失或结构不兼容时启动失败，需要新库或迁移时使用 `ledger init --db` 并指定路径。Web 登录令牌和会话密钥仍按鉴权流程管理。
- `--demo-db` 在每页顶部显示 SYNTHETIC 横幅，可与 `--read-only` 同时使用。`/healthz` 无需登录，供运维探活。
- 远程访问推荐 Tailscale/WireGuard 或 SSH 隧道 + 反代 TLS，参见
  [Web 端设计](web-design.md) §12。

## 数据边界

本仓库不附带真实历史样本。克隆后只包含合成演示数据；真实账户需另行安全迁移。
`import-statement` 主要提取现金流、融资费用和公司行动，不能代替成交明细导入。
不同导出版本的列名不保证全部兼容，例如“业务日期/业务标志名称”不能直接当作
上述成交 CSV 的已支持列。先按真实业务语义核对再适配，不可只改表头后宣称对平。

## 数据安全

`data/private/ledger.sqlite3`包含完整成交和账户信息，不进入 Git。原始文件中的股东账号、资金账号和流水序号不得暴露在公开审计详情或报告中。数据库可能保留原始源路径、业务数据及内部账户 ID；不得把内部数据库当作已脱敏数据。对外分享报告时须删除账户 ID、绝对金额和原始流水。

# 回测与数据审计

运行确定性的合成完整框架回测：

```bash
python -m investment_ledger backtest synthetic --out /tmp/framework-backtest
```

运行私有账本的只读数据就绪审计：

```bash
python -m investment_ledger backtest audit-ledger \
  --db data/private/ledger.sqlite3 \
  --out data/private/reports/backtest-audit
```

`synthetic` 会比较 B0/B1/B2/B3/B4/FULL 六个策略臂，并输出 `backtest.json` 和 `backtest.md`。`audit-ledger` 只输出聚合计数、schema 版本和问题代码；出现点时数据、核验起点或生存者偏差阻断时，不能把结果解释为真实市场体系回测。

收盘信号的截止时间是交易日北京时间 15:00。旧输入中只有日期的 `known_at` 按该日收盘处理，带时分秒的输入须注明时区。缺少持仓行情的策略会记录 `DATA_MISSING_HELD_BAR`，保留之前的日记录并停止计算收益指标。完整运行的策略在每个收盘日检查现金、股票总暴露和各盈利驱动组的硬约束；同一项连续两天越限，`rule_violations` 计两次。

`input-audit` 会把持仓和对账单导入临时数据库副本，自动迁移副本所需的 schema，并在副本上检查能否进入完整回测；正式数据库保持只读：

```bash
python -m investment_ledger backtest input-audit \
  --db data/private/ledger.sqlite3 \
  --holdings /path/to/holdings.csv \
  --as-of 2026-01-09 \
  --statement /path/to/statement.csv \
  --out data/private/reports/backtest-input-audit
```

## 公司研究工作流

### M1 · 本地公司研究池

研究池按完整快照导入。使用 UTF-8 JSON，把个人文件保存在私有目录。以下示例全部为合成数据。
首次试用可在仓库根目录创建临时库。导入已有研究库前，建议用 `scripts/backup_db.py` 备份。

```sh
DB="$(mktemp -d)/research.sqlite3"
POOL_FILE=examples/synthetic/research/pool.json
ledger init --db "$DB"
```

最小输入示例如下。

```json
{"pool":"synthetic","version":1,"source":"fixture A","members":[
  {"exchange":"SZSE","code":"000001","name":"合成公司","group":"reserve","stage":"draft"}
]}
```

```sh
ledger research pool-import --db "$DB" --input "$POOL_FILE"
# 核对预览后将返回的 receipt 赋给 REVIEWED_RECEIPT。
ledger research pool-import --db "$DB" --input "$POOL_FILE" --confirm "$REVIEWED_RECEIPT"
ledger research pool-queue --db "$DB"
```

核对预览中的池名、来源、版本、交易所、补齐前导零的代码和每张卡后，把预览的 receipt
用于确认。交易所接受 SSE、SZSE、BSE、HKEX。分组使用 core、watch 或 reserve。stage 表示工作进度，
可选 draft、discovery、research、review。复核阶段必须填写 thesis（投资逻辑）及 falsifier
（可观察的证伪条件）。可选 rank 为池内唯一的正整数，数字越小越优先。可在有 rank 时附加 priority_tier（S、A 或 B）。维护公司卡时，提交同名池的更高版本和全部成员。
用 `--as-of` 加带时区的时间戳查看当时已导入的最新版本，省略的成员仍可在旧版本时点查询。
预览只读。确认时重新计算摘要，首次写入会创建研究池专用表。导入不改变交易标的、冻结股票池或账户状态。
本地 Web「产业研究 → 公司研究队列」按池和研究顺序展示。原 Markdown 入口仍可使用。
股票池只表达研究范围，价格、估值、港股通资格需另行取证。

### M2 · 通用估值比较

从仓库根目录运行以下合成示例，或在本地 Web「公司研究队列 → 比较估值情景」粘贴同一 JSON。
登录后的 JSON 接口为 POST /api/v1/research/opportunities。

```sh
ledger research opportunities --input examples/synthetic/research/scenarios.json
```

输入使用同一财政年结、报价时点和稀释股数口径。所有金额用完整货币单位，股数用股，利率用小数，财务数值用十进制字符串。
source、locator、known_at 指向报表或假设底稿。每份报价和汇率也要给出来源、定位和时间。
三个情景各给未来三年年末 FCFF、WACC 和永续增长率。企业价值等于三期现金流现值加第三年末永续价值现值。
加上非经营资产，扣除债务和少数股东权益，除以稀释股数，再换算到报价币种。
安全边际为 1 − 市价 / 每股价值。按基准安全边际降序排列，同时列出 WACC 上调 100 个基点的结果。
比较输出保留原始输入。负的中间年度现金流可参与折现；终值现金流非正、权益价值非正或情景倒置会阻断排序。
尾随市盈率仅用于正利润。可选 annual_fcff 计算尾随企业自由现金流收益率。
annual_pe 使用同一财年末、独立年度的可比市盈率（同样附 source、locator、known_at），至少五个有效样本才给出经验分位。
比较的可靠性取决于使用者核对源文件、单位、报表范围和预测口径。程序校验结构和计算。
本入口使用独立三年假设。已有 `sector-valuation` 使用报表回执和行业驱动，两者不能混用输入。
Web 表单和 API 只做本次计算，不保存输入。合成示例含一条缺债务的记录，用于验证阻断排序。

### M3 · 持仓复核

```sh
ledger research holding-review --db "$LEDGER" --research-db "$DB" --account "$ACCOUNT" --input "$SCENARIOS"
```

用 `--db` 指定账本，`--account` 填写账本账户 ID。研究池在同一库时省略 `--research-db`。两个库都以只读方式打开。
情景的 `as_of` 必须覆盖研究池实际登记时间。固定日期的合成情景不能看到今天才导入的卡片。
日内请求使用上海时区最近一个已经结束的账本日，输出账本日和快照日。已知持仓使用现有持仓及风控查询。
按交易所和代码关联 M1 卡片。报告展示可观测的仓位权重、风险分组暴露、未覆盖持仓，
以及可比候选和持仓的基准安全边际差（百分点差的十进制表示）。风险分组可能重叠。
快照过期、持仓不完整或标识冲突时，身份标为 unknown，停止计算候选差额。缺研究卡或估值依据的持仓会单列原因。
港股比较另需同一时点 CNY 至 HKD 的 rate，
以及带 source、locator、known_at、at、session 和 actions_reconciled 的 market_checks。
其中 session 应为 open，actions_reconciled 应为布尔值 true。缺少核对时不计算机会成本。

### M4 · 本地采集与人工复核

以下操作针对显式指定的本地库。要复现示例，使用 M1 预览并确认导入 examples/synthetic/research/pool.json。
给卡片添加 watch_metric、watch_direction（up 或 down）和 falsifier，可以在指标同方向变化时提示复核。

```sh
ledger research collect --db "$DB" --input examples/synthetic/research/announcement.json
ledger research review-items --db "$DB"
ledger research review-original --db "$DB" --id "$ITEM_ID"
ledger research review-item --db "$DB" --id "$ITEM_ID" --outcome acknowledged --note "已核对原文第二行"
```

本地公告使用 source 和 event_id 标识来源版本，locator 指向原件位置。kind 取 filing、industry 或 announcement。
以 exchange + code 指定证券，或用 theme 指明受影响的研究池。body 保存原文，独立的
`metric volume units 100 -> 85` 行明确同口径前后值、单位、方向和位置。普通叙述留给人读。
命中项保存收件时已知的卡片版本、原假设、证伪条件、命中依据、发布时间、收件时间及原文哈希。
主题关联表示需要审阅的传导假设，实际因果与影响大小由研究员核实。复核以本地操作人身份记录，
同一来源版本或同一处理的重试幂等。更正正文需使用新版本标识。没有匹配卡片的原件也保留在本地收件表。
每次采集只匹配当时已存在的研究卡。

已有 research refresh 或 ingest 生成的 verified 观测可直接接入，
`ledger research collect-series --db "$DB" --series "$SERIES" --theme "$POOL"`。
按观测 ID 和主题拾取未处理记录，保留来源、定位和原观测哈希。复核原文入口展示该观测的确定性摘录。
源 HTML/XML 仍由已有刷新归档管理。人工事项仅在本地生成，审核结论留在审核表。
在本机「产业研究 → 公告与指标复核」查看命中项和原文。`review-items` 与 `review-original` 支持带时区的 `--as-of`。
结论通过命令行追加，已登记事项无法再次改判。演示或远程模式隐藏研究池、复核队列及原文。
