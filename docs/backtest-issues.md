# 回测数据缺口

审计报告用下表中的代码说明哪些输入还需要补齐。实际账户的审计结果保存在本机 `data/private/reports/`。

| 问题代码 | 触发条件 | 补充证据 |
|---|---|---|
| `DATA_NO_CLASSIFICATION_HISTORY` | 缺少覆盖分析日期的分类 | 保存分类的有效期、来源和可得时间 |
| `DATA_NO_VALUATION_HISTORY` | 缺少历史估值 | 按历史时点保存估值快照 |
| `DATA_NO_MACRO_HISTORY` | 缺少宏观历史 | 保存发布时点与修订链 |
| `DATA_NO_POINT_IN_TIME` | 无法证明输入在信号截止时已经可得 | 核对交易日期、可得时间与来源 |
| `DATA_MISSING_HELD_BAR` | 当天缺少持仓标的的行情 | 核对问题记录的日期与标的，补齐可追溯的估值依据 |
| `DATA_NO_VERIFIED_OPENING_STATE` | 无法核验起点的现金、负债与净资产 | 核对期初快照和账户汇总 |
| `DATA_SURVIVORSHIP_BIAS` | 历史股票池未核验 | 按当时可见的股票池核对退市和停牌记录 |
| `EXECUTION_ASSUMPTION_UNVERIFIED` | 反事实成交条件缺少证据 | 核验次日开盘、交易限制及成本假设 |

## 合成样本回归检查

- 分类、估值或宏观数据集为空时，检查对应的数据缺口和 `DATA_NO_POINT_IN_TIME`。
- 首根 K 线提供前收盘价，用于验证首个趋势信号和次日成交。涨停测试在前一交易日产生买入信号，次日锁板时检查 `limit_up_locked`。
- 起点缺少可核验的现金、负债或净资产时，检查 `DATA_NO_VERIFIED_OPENING_STATE`。

用 `ledger backtest synthetic` 可以在合成样本上复核执行与报告流程。进入历史市场回测前，先核验数据可得时间、交易约束和组合暴露，再在多个样本外窗口比较各策略组。
