# 投资框架导航

本目录是通用研究与决策方法，不包含当前账户状态，也不代表规则已全部自动实现。
历史市场数字、估值及案例未在仓库迁移时重新核查，使用前必须刷新证据。

## 研究与决策

1. [总控手册](Investment-System/operating-manual.md)：交易权限与硬红线。
2. [投资总纲](Investment-System/investment-framework.md)：分类、估值、组合与纪律。
3. [投资系统目录](Investment-System/README.md)：细则与复盘入口。
4. [市场框架](Market-Framework/README.md)：宏观、流动性与市场机制。
5. [主题方法论](Theme-Playbook/README.md)：主题识别、监控与隔离纪律。

## 执行与反馈

先核查数据和账户权限，再做个股分类、估值、周期分析及仓位计算。
来源减仓与目标买入分别判断，不允许用一个轮动故事绕过风险限制。
每笔决策使用 [模板](../docs/journal.md)，填好的文档进入 `data/private/journal/`。
周度比较过程与结果，月度用成熟证据测试规则，不按单笔盈亏改写系统。

程序入口见 [CLI 手册](../docs/cli.md)，实现边界见 [架构](../docs/architecture.md)。
目录中明确标注“外部或待建资料”的章节原本就未提供，不能作为已实现功能使用。
本次只调整迁移路径和隐私内容，没有重新设计策略阈值或补齐历史研究。
