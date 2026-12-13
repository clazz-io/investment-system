# R0/R1 缺陷修复报告

2026-12-13 · 分支 `codex/r0-r1-remediation` · 基准 `9fb25c4c319db5e10a1c0ea2fc0482d851afe630` · 最终实现 `8626dd15b2be6df744e64cf1bc718b50f944a762`

两个 P1、两个 P2 和一个 P3 均通过开发者合成回归。下文的“通过”仅指所列反例和契约。详见[最终验收记录](R0-R1-Final-Acceptance.md)。

依据为任务原文、[架构纲领](../architecture-charter.md)、[开发设计](../core-loop-development-design.md)和实际基线。未取得 `Investment-Cockpit-R0-R1-Acceptance-Review-9fb25c4.md` 或 `Investment-Cockpit-R0-R1-Acceptance-Evidence-9fb25c4.zip`。按题述重建合成反例，没有执行原验收包，也没有访问真实账户。下文 Python 文件相对 `src/investment_ledger/`，测试相对仓库根目录。

## 同输入复验

在当前分支、已安装 Web 测试依赖的虚拟环境运行。用同一套新测试分别加载基准和修复实现，不改工作区。基准 6 项断言失败，修复版 6 项通过。基准失败是此对照的预期结果。

```bash
old=$(mktemp -d)
git archive 9fb25c4c319db5e10a1c0ea2fc0482d851afe630 | tar -x -C "$old"
compare_runs() {
  PYTHONPATH="$1:." python -m unittest -v \
    tests.test_valuation_dependencies.Dependencies.test_other_class_update_and_recorded_state \
    tests.test_valuation_dependencies.Dependencies.test_conflicting_close_blocks_old_and_new_pe \
    tests.test_session_coverage.SessionCoverage.test_closed_dates_cannot_override_verified_open_day \
    tests.test_valuation_dependencies.Dependencies.test_missing_other_class_count_preserves_security_pe \
    tests.test_review_counts.ReviewPages.test_review_open_counts_the_visible_manual_card \
    tests.test_thesis_display.ThesisDisplay.test_revocation_next_to_saved_judgment_and_before_cutoff
}
compare_runs "$old/src"
compare_runs src
```

## P1-01 · 旧估值错误地继续可用

**通过。** 以 A/H 同权样本保存两层 PE。新增并核验 H 报价使折算价从 10 变为 20，另起一例在 A 同刻新增冲突报价。修复前两例旧 run 都是 `usable=true, limitations=[]`。修复后原集团 PE 仍为 15，两例均需复核。前一例 A 证券 PE 仍可用，补齐同刻覆盖再预览集团 PE 为 20。后一例证券 PE 和混合 PE 均受影响，毛利率仍可用。

原查询只检查原对象版本和目标证券晚于估值计量时点的报价，漏掉其他股类、新 ID 和同刻冲突。`valuation_dependencies.py` 按截止重查股类、权利、各证券最新报价、核验、证据、日历、财务字段、模型、假设与相关逻辑。`valuation_records.py` 为预览和读取共用报价选择。`app/queries/cockpit.py` 分离原数值、逐项状态和整份复核信号，机会排序只用有效证券 PE。`research_recovery.py` 按冻结策略重放，检查清单、快照和摘要。

[依赖回归](../../tests/test_valuation_dependencies.py)还覆盖同证券新报价待核验和核验后、FX 修正及撤销、跨公司无关更新、新股类、模型变动、事实和权利修订、逻辑反馈、到期、旧截止和不可变引用。剩余边界是同刻多个可见报价保守报冲突，需人工厘清来源。整份待复核结果不进入持仓复核的有效估值。

## P1-02 · 手填休市覆盖了开市证据

**通过。** 用 `import-calendar` 登记周一核验开市，提交周五收盘价及包含周一的 `closed_dates`，沿 `market-import → verify → valuation-run → valuation-list` 分别预览、确认和读取。旧版接受完整链路，另用固定时钟复验得到 `True [] 20`。修复版导入即报 `conflicting intervening calendar session`，没有形成该正式结果。有效周末和已核验休市可跑完整链路。

原逻辑信任请求列表，仅核对报价日。`market_sessions.py` 逐日按交易所时区比对本地收盘，已核验的工作日休市才可跨越。缺失、未核验、多源冲突和到达下一次实际收盘均阻断。HKEX 半日市 12:00 本地收盘时，03:59:59 UTC 可用，04:00:00 起失效。无相反记录的普通周末按周末处理。`app/calendar.py` 在原导入事务中追加 v7 研究版本。同来源更正保留历史，首次导入也保留旧索引中的独立来源。`financial_facts.py`、`valuation_records.py`、`app/commands/cockpit.py` 在人工核验、估值和确认时复查，防止预览后输入变化。

[交易日历回归](../../tests/test_session_coverage.py)覆盖跨市场、半日边界、同源修订、异源冲突、核验前后和历史重放。`test_calendar_revision_reaches_cli_api_and_web` 比较相同保存结果的 CLI、GET 和公司页，并拒绝 POST。R1 正式保存只经 CLI，未为测试增开写权限。旧索引没有收录时点，无法还原启用版本记录前已被覆盖的日历，见[架构记录](../architecture.md#r1-修订--冻结结果与当前适用性)。

## P2-01 · 证券 PE 误依赖全部当前股数

**通过。** 保留同权映射、价格、归普通股利润和期间加权股数，仅从 A 报价的股数清单去掉 H 当前股数。旧版两项 PE 均为空，修复后 A 为 20，集团 PE、市值为空并标明股数缺口。若权利不等则拒绝统一 EPS。已核验的纯当前股数更正保留相同收盘及期间 EPS 的适用性。

原代码把价格、FX 和全部股数放入同一条件。`valuation_records.py` 分开报价、加权 EPS 与集团分摊。`financial_facts.py` 隔离字段冲突。`valuation_dependencies.py` 和 `app/commands/cockpit.py` 生成逐项状态及版本引用。`web/app.py`、`web/templates/cockpit_macros.html` 展示缺口和当前可用性。旧策略仅用于复算已经保存的旧结果，新增策略只适用于新确认。

### 指标依赖矩阵

所有行共用截止时点、主体与目标证券身份、模型和指标定义。正式可用还受审核与历史标记约束。读取 `metric_status` 的 `value / usable / limitations / fields / dependencies`。缺值返回 null，数值用十进制字符串，冻结来源可沿 VersionRef 查到对象、核验和证据。

|输出|额外必需输入|局部降级示例|
|---|---|---|
|证券基本 PE|同权、本证券收盘及必要 FX、正普通股利润、期间加权基本股数|缺 H 当前股数不拦 A。缺加权数则无证券 PE|
|集团市值|完整同权股类、可核对的各类当前数量、每类同期收盘及必要 FX|任何一类数量冲突、过期、汇率缺失即未知|
|集团混合 PE|集团市值、正普通股利润|无期间加权数仍可得，利润非正则未知|
|毛利率、经营现金减资本开支|分别用收入及成本、经营现金及资本开支|收入为零不出比率，行情冲突不影响现金|
|FCFE、FCFE 收益率|现金减资本开支加现金借入减偿还本金加调整，融资分类另扣现金利息。收益率另需市值|缺市值只影响收益率，净借款不取负债余额变动|
|L2 市场 EV|集团市值减经审核的权益桥净调整|缺其他股类价格时，仍可保留不依赖该价格的经营情景|
|L2 经营 EV、终值占比、普通股权益|经营现金与资本开支、相关逻辑、预测与折现假设。普通股权益再加权益桥|逻辑失效不阻断独立 L1。权益桥逐项检查范围、方向和计量日|
|L2 每股内在价值、敏感性|普通股权益、同权分配、完整当前股数、报价币种换算|同刻仅价格修正保留分摊价值，股数修正要求复核|
|三情景安全边际和上涨空间|各情景每股价值、本证券有效价格|股价改变触发复核，倒挂或困境按原模型阻断|
|稀释 PE、EV/EBITDA、FCFF 收益率|本轮模型未提供所需口径|显式 `unsupported_model`，不新增模型|

[依赖回归](../../tests/test_valuation_dependencies.py)逐项缺失或修订股数、利润、汇率、价格和口径，检查只改价格、只改股数、旧版缺口重放及原件封存。[数学测试](../../tests/test_cockpit_math.py)覆盖现金利息、股数、永续和权益桥。正式 L2 继续要求适用行业、明确逻辑、完整情景和桥。多个字段无法确定共同报表口径时拒绝拼接。完整来源仍须人工核实。

## P2-02 · 复核卡片与待办数不一致

**通过。** 仅 `review-open` 一条，原 API 和页面各有一条，标题为 0 / 0，现为 1 / 1。人工继续跟踪加一条待处理事件，原标题为 1 / 1，现为 2 / 2。关联同一资料的两类卡片各有独立决定，按卡统计，按队列可分查。旧无指标命中字段的事件也能读取。

原模板只统计旧事件。`app/queries/review_queue.py` 按同一截止的最新可见决定生成卡片、筛选和计数。`app/queries/cockpit.py`、`web/app.py` 和 `web/templates/` 下的 `research_reviews.html`、`research_focus.html`、`today.html` 共用结果。保留旧人工列表及 pending 字段。继续跟踪属于未结，已完成与已关闭分别统计，截止日到期及逾期只计未结子集。无到期字段的事件不编造期限。

[队列回归](../../tests/test_review_counts.py)核对空、单类、混合、关联卡、历史、重新绑定、首页跳转、实际卡数、远程拒绝和兼容接口。边界是统计单位为卡片，不能当作独立资料数。

## P3-01 · 关键证据撤销后仅展示原支持判断

**通过。** 建立 `supported` 逻辑，撤销其证据，基准详情仅显示有证据支持。修复后同时显示原判断、关键证据已撤销、待人工复核及原因。回看撤销前仍显示引用有效。未追加或改写判断。

原模板只读判断。`company_registry.py` 区分引用变更、核验撤销、拒绝、冲突和原件失效。`app/queries/cockpit.py` 和 `web/templates/company_detail.html` 逐版本投影证据状态，历史版本与当前需处理的逻辑分开。[公司页回归](../../tests/test_thesis_display.py)验证 CLI、API 和页面、缺原件、关闭与多版本、受限实例拒绝。证据恢复后仍按冻结引用判断，不能由 Agent 自动重签逻辑。

## 横向检查结论

检查了预览、核验、确认、历史查询、机会排序、持仓引用、今日入口及恢复。另修复旧日历首次写入的异源冲突、当前股数单独修订、局部财务口径冲突、旧事件字段缺失和首页链接筛选。新入口复用本机会话和只读投影。恢复按原策略比较哈希，不重写历史。未来的日历来源治理、真实股权审批、组合会计和自动采集留在现有边界之外。
