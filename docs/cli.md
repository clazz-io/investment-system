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

这是决策实验室，不是下单系统或收益预测器。当前版本不支持实时行情、券商 API、自动下单、自动财务/估值抓取和 Web 前端。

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

```bash
$PYTHON -m investment_ledger prepare-decisions \
  --db "$LEDGER_DB" --universe-id UNIVERSE_ID \
  --as-of 2026-08-10 --next-session 2026-08-11 \
  --rules config/rules-v1.json \
  --out /absolute/path/to/decision-context.json

$PYTHON -m investment_ledger freeze-decisions \
  --db "$LEDGER_DB" --file /absolute/path/to/decision-packet.json \
  --received-at 2026-08-10T20:00:00+08:00
```

结构化决策包必须来自同日上下文和当时可用证据。缺失决策不会事后补写；由成交反推的`execution-derived-intent`只用于校准审计，不能冒充盘前计划。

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

## 数据边界

本仓库不附带真实历史样本。克隆后只包含合成演示数据；真实账户需另行安全迁移。
`import-statement` 主要提取现金流、融资费用和公司行动，不能代替成交明细导入。
不同导出版本的列名不保证全部兼容，例如“业务日期/业务标志名称”不能直接当作
上述成交 CSV 的已支持列。先按真实业务语义核对再适配，不可只改表头后宣称对平。

## 数据安全

`data/private/ledger.sqlite3`包含完整成交和账户信息，不进入 Git。原始文件中的股东账号、资金账号和流水序号不得暴露在公开审计详情或报告中。数据库可能保留原始源路径、业务数据及内部账户 ID；不得把内部数据库当作已脱敏数据。对外分享报告时须删除账户 ID、绝对金额和原始流水。
