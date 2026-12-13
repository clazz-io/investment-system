# R0/R1 最终验收记录

2026-12-13 · 开发者自验通过。独立最终签收、原验收包复跑和真实账户验收待完成。

|版本|定位|
|---|---|
|上一轮基准|`9fb25c4c319db5e10a1c0ea2fc0482d851afe630`|
|最终代码与测试提交 SHA|[8626dd15b2be6df744e64cf1bc718b50f944a762](https://github.com/clazz-io/investment-system/commit/8626dd15b2be6df744e64cf1bc718b50f944a762)|
|交付分支|`codex/r0-r1-remediation`，上述实现后只追加接口文档和报告|
|含报告的交付 SHA|在该分支执行 `git log -1 --format=%H -- docs/acceptance/R0-R1-Final-Acceptance.md`，并与 `git rev-parse HEAD` 和 [PR](https://github.com/clazz-io/investment-system/pulls?q=head%3Acodex%2Fr0-r1-remediation) 的 head 核对。报告不能在自身内容中预写自身提交哈希|
|远程验证|[本分支 Actions](https://github.com/clazz-io/investment-system/actions?query=branch%3Acodex%2Fr0-r1-remediation)，按交付 SHA 分别查 push 与 pull_request。下表仅统计本地实跑|

## 开发验证

|macOS 环境|发现|通过|失败或错误|跳过|用时|
|---|---:|---:|---:|---:|---:|
|3.11.15 完整|730|730|0|0|25.334 s|
|3.12.16 完整|730|730|0|0|23.356 s|
|3.13.12 完整|730|730|0|0|25.042 s|
|3.11 核心|730|667|0|63|21.093 s|
|3.12 核心|730|667|0|63|19.362 s|
|3.13 核心|730|667|0|63|21.141 s|
|3.13 完整环境的专项子集|96|96|0|0|9.168 s|

各环境重复运行同一套测试，专项不累加。核心安装缺少可选 Web 依赖，对应 63 项在三套完整安装均实际运行。基准 675 项保留，本轮新增 55 项，依赖 24、交易日历 12、队列 12、逻辑展示 7。原测试和 CI 配置没有改动。

[六个同输入反例](R0-R1-Remediation-Report.md#同输入复验)在基准均出现断言失败，在新代码均通过。单独解出 src 会因缺少策略配置导致初始化失败，复现命令已改为完整导出基准且复跑确认。自审另发现旧日历首次导入丢失独立来源、仅改当前股数导致期间 PE 误失效，均先复现再修复。受影响的 15 个 Python 文件通过 Ruff 0.17.7 的 E4、E7、E9、F 检查和编译。初检的类型判断写法和未使用导入已修复。分批暂存后执行 Repository Guard、空白检查及差异审阅。

## 条款对照

所有“通过”均为合成测试或静态核对。用例名称可在 [tests](../../tests) 下定位。发布合同见[开发设计](../core-loop-development-design.md)，接口见[CLI 文档](../cli.md)。

|任务|结果与实测依据|范围|
|---|---|---|
|T00|通过。核对基准、工作区、v7 表结构和读写路由，独立分支修复|保留已有未跟踪材料|
|T01|通过。`test_cockpit_security` 的直接请求、会话隔离、伪代理头、CSRF、异常输入、禁用开关。新增队列、公司详情负例及 `test_agent_cannot_review_or_impersonate`|本机、remote、demo。未部署真实代理|
|T02|通过。`test_cockpit_migration` 验空库、旧表和缺列、升级失败原子回滚、旧备份恢复后再升级、外置缺件拒绝|沿用 v7，未改真实库|
|T03|通过。`test_cross_pool_and_two_levels`、`test_same_interval_and_code_reuse` 检查公司共享、A/H 证据及有效区间|合成映射|
|T04|通过。`test_pool_convert_and_binding`、`test_partial_cards_and_seal` 检查转换、封条和旧卡|未导入私人池|
|T05|通过。`test_parallel_thesis_cannot_hide_challenge_in_other_pool`、`test_thesis_display` 保留主逻辑、反例和撤销前后状态|判断由人工形成|
|T06|通过。`test_revoked_fact_does_not_resurrect`、`test_ttm_requires_four_matching_quarters`、口径冲突及原件检查|未验真实报表|
|T07|通过。`test_cockpit_math`、`test_valuation_dependencies` 检查 L1 两层 PE、现金借还、三情景、桥、敏感性与局部降级|R1 现有 FCFF 模型|
|T08|通过。`test_atomic_run_and_no_client_results`、`test_parallel_retry_single_audit_and_payload_conflict`、`test_snapshot_head_changes_between_preview_and_confirmation`|零写入预览、确认重算、回滚、同键并发与异参拒绝|
|T09a|通过。`test_session_coverage`、`test_half_day_and_directional_fx` 检查 A/H 日历、收盘及 FX|仅 HK-R 研究层|
|T10a|通过。`test_frozen_context_and_incomplete_account` 检查所有已知持仓、未映射行、净值与权重未知、冻结导出及账本零写入|不授予交易资格|
|T11|通过。`test_pages_and_history`、`test_opportunity_page_discerns_partial_market_gaps` 检查公司、机会和历史数据展示|本轮 HTTP 与模板验证|
|T12a|通过。`test_review_counts`、`test_pages_and_history` 检查今日链接、账户切换、筛选与历史|未做新一轮真机视觉验收|
|T15a|通过。`test_explicit_correction_rebase_and_new_valuation`、`test_thesis_feedback_blocks_only_dependent_scenarios` 核对人工导入、反馈重基和待复核|无自动采集与自动判断|
|T16|本地通过。合成账本与驾驶舱演练、两库恢复、旧结果重放、回归与两份报告|远端按 PR 检查，独立签收另记|

## 独立手算与历史核对

- 合成 A/H 同权各 100 股，期间加权 200 股，普通股利润 200。EPS 为 1。A 价 20，H 价 11 港元，1 元兑 1.1 港元，折算 10 元。两证券 PE 各为 20 和 10。集团市值为 3000，混合 PE 为 15。H 价升到 22 港元后，同刻完整新输入的集团 PE 为 20。旧值仍为 15 并标待复核。只缺 H 当前股数时 A 仍为 20，集团未知。
- 经营现金 100 减资本开支 50，加借入现金 20，偿还本金和调整均有明确零值。FCFE 为 70，收益率为 70/3000。基准情景年 FCFF 200，WACC 10%，零增长，永续现值 2000，权益桥净额零，每股 10。市场 EV 为 3000。预期来自手算。
- 交易日历反例在旧版保存为可用，新版拒绝。人工队列单卡标题由 0 / 0 变成 1 / 1。关键证据撤销后原判断保留，新增撤销原因和复核提示。六个对照断言及完整链路见[修复报告](R0-R1-Remediation-Report.md)。
- 对照原截止的版本引用、输入快照、结果、哈希和核验状态。旧版生成的合成研究库用新程序 `research-check` 通过，含 4 份 run 和 1 份上下文。新库恢复前后两次检查结果逐字节相同，研究库 3 份原件、4 份估值、1 份上下文，账本库无研究结果。恢复后再次导出，`context_hash` 一致。两库完整性、外键和审计均通过。
- 账本回归覆盖 `test_portfolio`、`test_replay`、`test_risk`、`test_household_export`。审计故障注入后版本、引用、回执、审计表计数均未变。研究导出没有新增交易、决策快照或账本研究回执。

## 可复现检查

在新虚拟环境、仓库根目录执行。核心矩阵另在独立环境用 `python -m pip install -e .`。Ruff 仅用于本次自审，不加入运行时依赖。

```bash
python -m pip install -e '.[web,dev]'
python -m unittest discover -s tests -v
python -m unittest tests.test_cockpit_security tests.test_cockpit_migration \
  tests.test_cockpit_math tests.test_cockpit_loop tests.test_valuation_dependencies \
  tests.test_session_coverage tests.test_thesis_display tests.test_review_counts -v
python -m compileall -q src tests scripts
git diff --name-only 9fb25c4 HEAD -- '*.py' | xargs ruff check --isolated --select E4,E7,E9,F
python scripts/check_repository.py
git diff --check 9fb25c4 HEAD
python scripts/demo.py
```

双库演练只在临时目录生成合成数据。备份与恢复均走备份脚本，新目标不可覆盖原库。使用配套版本的程序和模型规则。v7 不原地降级，需要回滚时在新位置恢复升级前配套备份，核对后续追加记录并验证。

```bash
set -e
D="$(mktemp -d)/cockpit"
python scripts/cockpit_demo.py --out "$D"
for name in account research; do
  db="$D/$name.sqlite3"
  target="$D/$name-restored.sqlite3"
  ledger research migration-check --db "$db"
  ledger research research-check --db "$db" > "$D/$name-before.json"
  python scripts/backup_db.py "$db" "$D/$name.bundle" --bundle
  python scripts/backup_db.py "$D/$name.bundle" "$target" --restore
  ledger init --db "$target"
  ledger validate --db "$target" --json
  ledger research research-check --db "$target" > "$D/$name-after.json"
  cmp "$D/$name-before.json" "$D/$name-after.json"
done
review=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["review"])' "$D/summary.json")
ledger research context-export --db "$D/research-restored.sqlite3" --review "$review" --output "$D/restored.json"
python - "$D" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
def frozen(name):
    return json.loads((root / name).read_text())["context_hash"]
assert frozen("context.json") == frozen("restored.json")
PY
```

按[本机演练](../cli.md#r1-本机演练)启动只读 Web，核对公司、今日、复核与历史入口。临时库、原件、令牌和导出文件均不纳入 Git。

## 结论与未验收项

本次开发验证未发现未解决的 P0/P1。原验收评审 `Investment-Cockpit-R0-R1-Acceptance-Review-9fb25c4.md` 和证据包 `Investment-Cockpit-R0-R1-Acceptance-Evidence-9fb25c4.zip` 均未取得。重建反例不能替代原包或独立签收。未验真实账户、真实市场数据、实际投资判断、外部代理或生产部署。未启动 R2/R3 的组合会计、自动采集、经营兑现和决策归因。本轮止于开发交付与 PR，后续进入独立验收和实际使用验证。
