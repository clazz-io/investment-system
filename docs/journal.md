# 交易日志与决策实验室

仓库只保存空白模板。填写后的持仓、股票池、每日许可、决策卡、周报和错误台账
统一写入 `data/private/journal/`，不能追加到跟踪的框架文件中。

建议布局：

```text
data/private/journal/
  dashboard.md
  watchlist-review.md
  YYYY/MM/YYYY-MM-DD-weekly.md
  YYYY/MM/YYYY-MM-DD-weekly-comparison.md
  YYYY/MM/YYYY-MM-DD-trade.md
```

模板入口：[下单决策卡](../templates/pre-trade-decision-card.md)、
[交易日志](../templates/trade-template.md)、[调仓卡](../templates/rotation-decision-card.md)、
[持仓复核](../templates/strong-mainline-holding-card.md)、
[日计划](../templates/daily-trading-plan.md)、
[周复盘](../framework/Investment-System/review/weekly.md)。

历史私人报告不会随 Git 克隆。框架中原先指向个人 dashboard、周报或主题跟踪的
链接统一指向本页，避免把不存在或过期的账户状态当成当前状态。

先导入核对事实，再按 [CLI 手册](cli.md) 冻结股票池、次日决策和对照。
`execution-derived-intent` 不能冒充事前决策，`backfill_unverified` 不能冒充
`forward`；缺失证据仍标 `not comparable`。规则晋级需人工批准。

## 本机 Web 专题观察

把专题放在所选数据库同目录下的 `journal/watchlists/<主题代号>-watchlist-YYYY-MM-DD.md`。
主题代号用小写英文字母、数字和连字符。文件头的 `title` 为专题名，`updated` 与文件日期一致，
`available_at` 填写实际收录时间（含时区）。复核时另存新日期的版本，历史查询按截止时间选择可见版本。

`## 股票池漏斗` 下使用七列表格，依次填写优先级、名称与反引号包围的证券代码、研究分类、
证据截止日期、核查问题、状态（观察）、复核日（YYYY-MM-DD）。支持 `## 产业链观察分组` 下的
分组、成员两列表格，成员名称以顿号分隔。其余二级标题下可放文字与一张简单表格。
登录本机 Web 后从“今日”或“产业研究”进入。演示和远程模式隐藏私人专题。
专题不参与主池冻结、证据登记或估值。公司代码链接查询当前研究库中已有的产品证据。
