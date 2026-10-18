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
