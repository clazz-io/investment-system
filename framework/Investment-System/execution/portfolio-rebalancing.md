---
title: 组合再平衡与回撤协议
category: execution
tags: [investment/system, execution, portfolio, rebalancing, drawdown, stress-test]
aliases: [Portfolio Rebalancing, 组合再平衡, 回撤协议, 压力测试]
created: 2026-07-26
updated: 2026-07-26
status: active-working-document
parameter_status: Testing
related: "[operating-manual](../operating-manual.md), [target-allocation](../portfolio/target-allocation.md), [risk-limits](../portfolio/risk-limits.md), [rotation-rebalance](rotation-rebalance.md), [pre-trade](pre-trade.md), [weekly](../review/weekly.md), [monthly](../review/monthly.md)"
---

# 组合再平衡与回撤协议

> 本协议处理组合层风险和结构偏离。它不替代个股退出、板块轮动或交易择时；多个规则同时触发时，执行风险更低、权限更严格的结果。

## 一、三类再平衡必须分开

| `rebalance_type` | 触发来源 | 默认窗口 | 目的 |
|---|---|---|---|
| `strategic` 战略再平衡 | 配置桶持续偏离长期目标 | 周末/月末 | 恢复组合结构 |
| `risk` 风险再平衡 | 组合回撤或压力测试越级 | 触发即处理，周末复核恢复 | 降低总风险 |
| `tactical` 战术轮动 | 板块退潮、反转或主线切换 | 按[双向调仓协议](rotation-rebalance.md) | 调整来源与目标 |

不得用战术轮动伪装战略再平衡，也不得用“回到目标仓位”覆盖风险红灯。风险再平衡优先于战略再平衡，战略目标只能在风险权限内执行。

## 二、战略再平衡

长期目标以[目标配置方案](../portfolio/target-allocation.md)为准：

| 配置桶 | 战略目标 |
|---|---:|
| 高股息/现金流底仓 | 30% |
| 真成长 | 45% |
| 逆向机会 | 15% |
| 现金/货基/逆回购 | 10% |

### 触发与执行

1. 任一配置桶相对战略目标偏离超过 **5个百分点**，先标记为候选。
2. 偏离在下一次周复盘仍存在，才形成`strategic`再平衡任务；P0风险不等待。
3. 战略再平衡只在周末制定、月末结构性确认，盘中不得因短期波动临时执行。
4. 账户红灯、市场无主线、拥挤红灯、组合回撤红灯或压力测试红灯时，只能降低权益风险或回现金，不得为了补足目标桶而新增权益风险。
5. 优先用新增资金、分红和到期现金修复低配；卖出高配桶时先处理证伪仓、弱票、主题仓和机动仓。
6. 外部资金流入/流出必须与投资收益分开记录，不能把入金当盈利、出金当回撤。

`5个百分点 + 持续一次周复盘`为 **Testing** 参数。至少积累12个月度观察后，才能根据换手、偏离持续时间和风险改善效果调整。

## 三、组合回撤状态

组合回撤使用剔除外部现金流后的单位净值计算：

```text
drawdown = 当前单位净值 / 历史最高单位净值 - 1
```

| `drawdown_state` | 从高点回撤 | 新增风险乘数 | 强制动作 |
|---|---:|---:|---|
| `normal` 正常 | `<5%` | `1.00` | 按原系统执行 |
| `yellow` 黄灯 | `5%-8%` | `0.75` | 冻结新增主线增强；检查亏损来源和相关性 |
| `orange` 橙灯 | `8%-12%` | `0.50` | 禁止新开主题/困境反转；现金目标提高到至少15% |
| `red` 红灯 | `>=12%` | `0` | 新增权益风险为0，只允许减仓、还融资、降相关性和现金管理 |

最终新增风险预算：

```text
final_risk_budget
= base_risk_budget
  × account_multiplier
  × drawdown_multiplier
  × crowding_multiplier
  × stress_multiplier
```

任一硬闸口为0，最终新增风险即为0；乘数只能收紧，不能相互抵消或放宽单票、行业、产业链和盈利驱动上限。

### 恢复权限

| 恢复路径 | 必须同时满足 |
|---|---|
| 红灯 -> 橙灯 | 回撤收窄至`<10%`；账户非红；连续5个交易日没有组合净值新低 |
| 橙灯 -> 黄灯 | 回撤收窄至`<7%`；已完成一次周复盘并确认风险来源受控 |
| 黄灯 -> 正常 | 回撤收窄至`<3%`；拥挤闸口非红；已完成一次周复盘 |

不得因单日反弹跨级恢复。回撤阈值、乘数和恢复条件均为 **Testing** 参数；在至少12个月、覆盖一个明显回撤样本前，不得标记为已验证。

## 四、组合压力测试

每周复盘至少运行以下四个静态情景，按当前仓位计算损失贡献：

| `stress_scenario` | 冲击假设 |
|---|---|
| `broad_equity` 全市场冲击 | 所有权益仓位`-20%` |
| `growth_theme` 成长/主题冲击 | 真成长和主题`-30%`，其他权益`-15%` |
| `cycle_resource` 周期/资源冲击 | 周期和资源`-25%`，其他权益`-10%` |
| `core_cashflow` 核心现金流冲击 | 核心现金流底仓`-20%`，其他权益`-10%` |

```text
单票压力损失贡献 = 当前仓位 × 对应情景跌幅
组合压力损失 = 各持仓压力损失贡献之和
```

| 最大情景损失 | 压力灯号 | 权限 |
|---|---|---|
| `<=10%` | 绿灯 | 继续执行原系统 |
| `>10%-15%` | 黄灯 | 新增风险预算乘`0.75`，冻结新增主线增强，优先降低同因子集中度 |
| `>15%` | 红灯 | 新增权益风险为0，制定降风险计划 |

核心现金流底仓的单票压力损失贡献仍不得超过净资产`3%`。压力测试阈值为 **Testing** 参数，不替代真实流动性、跳空、停牌和融资风险评估。

## 五、标准输入与输出

每次周/月复盘及任何风险再平衡必须记录：

```text
as_of：
unit_nav：
high_water_mark：
external_cash_in：
external_cash_out：
drawdown：
drawdown_state：
drawdown_multiplier：

rebalance_type：strategic / risk / tactical / none
bucket_weights：30/45/15/10四桶实际权重
bucket_deviation：
deviation_persistence：

stress_broad_equity：
stress_growth_theme：
stress_cycle_resource：
stress_core_cashflow：
stress_state：green / yellow / red
stress_multiplier：

account_multiplier：
crowding_multiplier：
final_risk_budget：
allowed_actions：
forbidden_actions：
review_date：
parameter_status：Testing
```

当前账户净值、持仓/目标的最近完整交易日行情或外部现金流未核查/未分离时，`drawdown_state`和`stress_state`必须标记`未核查`，目标股票、权益ETF和行业ETF新增风险为0，直到数据补齐；不得沿用旧绿灯恢复权限。

## 六、优先级

```text
家庭安全/融资/P0风险
> 组合回撤与压力红灯
> 账户/市场/拥挤/行为硬闸口
> 个股逻辑证伪与组合硬上限
> 战术轮动
> 战略再平衡
```

风险退出可立即执行；恢复风险只能按本协议逐级确认。任何“目标低配”“市场反弹”或“新主线很强”都不能绕过回撤红灯。

#investment/system #execution #portfolio-risk
