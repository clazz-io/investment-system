# Investment System

个人投资研究框架、交易纪律、可审计账本和历史回放，集中在一个仓库。
这是辅助研究与验证的**决策实验室**，不是自动交易系统，也不保证投资收益。

## WealthOS V1

[三市场签名结算与操作示例](docs/wealth-v2.md) · [iPhone / iPad 客户端](ios/README.md) · [家庭工作台与服务合同](https://github.com/clazz-io/wealth-os/tree/codex/wealth-v1)

接入 A 股、港股、美股股票及 ETF，按券商和原币核对现金、融资、估值与汇率。通用 CSV 需要预览、确认及来源绑定。SQLite v8 新增只追加的结算历史。升级前请在新私有目录完成[备份恢复演练](docs/local-data.md)，保留旧库和原始材料。

## 基本面研究

[WealthOS · iPhone / iPad](ios/README.md) 支持在前台同步 WealthOS 账本和多账户估值，按权限录入收支，也可以离线打开 M2 账本，按指标或账户追溯到流水和复式分录。也支持原有财务月报、备用金、投资研究和本机便签。首次启动可直接选择「三市场财富总览」，核对 14 份合成估值和变化归因。另有账本与月报示例。

**投资驾驶舱 R1.1** 以公司档案串联研究池、证据、逻辑、已审核估值和持仓复核。先在新目录运行 [A/H 双库合成演练](docs/cli.md#r1-本机演练)，用本机只读 Web 阅读结果。今日页按持仓公司列出反例和待复核项，公司页可查看经营假设、原件和版本变化。需要保存研究时单独开启[本机研究工作台](docs/cli.md#r11-本机研究工作台)。[R1.1 验收记录](docs/acceptance/R1.1.md)覆盖两项估值修复及六个工作包。旧库启用前先看 [v7 备份与恢复](docs/local-data.md#v7-完整恢复演练)。[架构纲领](docs/architecture-charter.md) · [开发设计](docs/core-loop-development-design.md) · [实现与验收状态](docs/research-verification.md#r0r1-交付矩阵)

公司研究工作流覆盖研究池版本管理、三年估值比较、持仓复核和公告复核。进入本机「产业研究」查看公司队列及复核事项，或按 [M1–M4 命令说明](docs/cli.md#公司研究工作流)操作。[合成输入](examples/synthetic/research)可用于独立测试库。

打开只读 Web 的「产业研究」或运行 `ledger research overview --db DB --as-of YYYY-MM-DD --format markdown`，可对照各板块的取证进度、原文复核和公司年报勾稽。行业总览、预研方向与专题观察分开统计。[复核登记方法](docs/industry-research-workflow.md#指标复核与修订)

用 `ledger research refresh --db DB --dry-run` 预览公开序列更新。每家公司的合并数据与分项勾稽分开核对，通过后可展开三情景估值模板。[采集与估值说明](docs/industry-research-workflow.md#更新公开数据)

先查看行业框架，再选择细分板块，最后确定跟踪公司。用 `ledger research strategy consumer` 查看行业问题，追加 `--segment dairy` 查看乳业假设、指标和复核条件，再追加 `--symbol 600887.SH` 查看伊利股份的取数边界。可用 `--as-of` 选择当时有效的规则。规则属于研究计划，指标频率表示期望复核节奏，实际数据期以报告为准。

在独立研究库中用 `ledger research filing --db DB --card CARD.json --original ANNUAL.pdf --reviewed` 登记已核对的年报原文。用 `ledger research report consumer --segment dairy --symbol 600887.SH --db DB --as-of YYYY-MM-DD --format markdown` 复算。CLI 与只读 Web 使用同一份行业清单。电解铝和电网设备的原有研究命令仍可使用。[三级研究流程](docs/industry-research-workflow.md) · [版本化规则](config/research-strategies-v5.json) · [里程碑验收记录](docs/research-verification.md)

使用 `ledger research company --symbol SYMBOL --db DB --as-of YYYY-MM-DD --format markdown` 查看公司级产品收入、成本、毛利勾稽，以及量价结构、市场需求与竞争证据。[输入口径和复算方法](docs/industry-research-workflow.md#公司级产品分析)

## 快速开始

环境：Git + Python 3.11 至 3.13，推荐 3.13。核心无第三方运行时依赖。
macOS / Linux 可直接运行；Windows 请在 WSL2 的 Linux 文件系统内运行。
当前文件锁和目录同步依赖 Unix API，不支持原生 Windows Python。

克隆仓库后，在虚拟环境中安装和运行：

```bash
git clone https://github.com/clazz-io/investment-system.git
cd investment-system
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
python scripts/demo.py
```

`python3` 必须是受支持版本，不要使用系统自带的旧 Python 3.9。
首次安装需要下载构建工具 setuptools；运行和测试不需要联网或行情 API。
演示只读取 `examples/synthetic/`，每次新建独立目录，输出 SQLite、风险检查、
四场景回放 CSV/JSON 和 `reports/report.md`，不会读取或覆盖实盘数据库。

```bash
ledger --help
# 仅用于新库。已有库先停写并按 docs/local-data.md 在副本演练
ledger init --db data/private/ledger.sqlite3
ledger validate --db data/private/ledger.sqlite3 --json
```

可选安装只读 Web 控制台（核心零依赖不变，CI 另有 web job 验证）：

```bash
python -m pip install -e '.[web]'
ledger web --db data/private/ledger.sqlite3 --host 127.0.0.1 --port 8787
# 首次启动生成 data/private/web-token（0600），登录后访问 http://127.0.0.1:8787
```

空数据库初始化不代表真实账户已接入。正式使用必须导入并核对期初资产、
成交、外部现金流、融资、行情与点时分类。已有数据库先备份再升级，勿反复初始化。

## 一个仓库里的内容

| 路径 | 内容 | 是否提交 Git |
|---|---|---|
| `src/investment_ledger/` | 账本、导入、风控、回放、评分、规则实验 | 是 |
| `tests/` | 单元测试、端到端演示与仓库迁移测试 | 是 |
| `config/` | 版本化风控、评分、对照配置 | 是 |
| `framework/` | 投资体系、市场框架、主题方法论 | 是，已移除迁移时识别出的个人账户案例 |
| `templates/` | 空白交易、决策、调仓、持仓复核模板 | 是 |
| `examples/synthetic/` | 明确标注的虚构测试输入 | 是 |
| `scripts/` | 模拟演示、安全备份、提交内容检查 | 是 |
| `data/private/` | 真实账本、流水、填好的模板与报告 | **否** |
| `data/demo/` | 每次演示的运行产物 | 否 |

框架入口：[总控手册](framework/Investment-System/operating-manual.md)、
[投资总纲](framework/Investment-System/investment-framework.md)、
[框架导航](framework/README.md)。文档链接已改成 GitHub 可直接浏览的相对 Markdown 链接。
历史市场数字及个股案例保留其原始资料日期，**本次迁移未重新核查行情与估值**。

## 已实现与未实现

- 已实现：成交/持仓/对账单导入、基础组合风险检查、四场景回放、四轨周度对照、冻结决策、纪律评分和受控规则实验。
- 已实现（schema v3）：版本化迁移（v2 升级前自动备份）、交易日历表、审计哈希链；
  `rebuild` 按时间顺序应用现金事件与公司行动，不再漏记出入金。
- 已实现（应用层 `src/investment_ledger/app/`）：字节输入导入用例、服务器时钟冻结决策
  （`received_at` 只由服务器写）、独立证据录入、DataHealthService 与仪表盘读模型。
- schema v5 / 宏观微观基座：34 条首阶段指标定义、`known_at` 点时观测与发布日历、同比/环比/利差/实际利率/滚动分位等变换、中国宏观与全球利率状态、政策传导、情景和公司暴露上下文。
- 宏观只读查询：`ledger macro list/latest/state/transmission/scenarios`；规则回放与样本外稳定性评估由 `macro_evaluation.py` 提供，缺失数据会进入 `incomplete`/`blocked`，不会静默补零。
- 已实现（可选 `[web]` extra）：本机只读控制台 `ledger web` —— 今日/数据健康/组合页面
  与 `/api/v1` 读接口，令牌登录 + CSRF + Host 校验；无写入口，详见 [CLI 手册](docs/cli.md)。
- 文档规则比自动引擎更广。`config/rules-v1.json` 才是当前机器风控参数；主线增强、自然漂移、完整估值与部分周期判断仍需人工审查。
- 不包含实时行情抓取、券商自动下单、自动估值。文档提及的外部夜报/DSA/AI skill 不是仓库运行依赖，未随仓库提供。
- 通过软件测试不等于策略有效。缺期初状态、行情或决策证据时必须保留 `incomplete`、`unverified`、`not comparable`，不能填造绩效。
- 本仓库不会自动推进旧账本的日期、补齐历史交易或证明投资体系已经盈利。
- 本机研究工作台只办理人工研究和复核。账本导入、股票池冻结及决策写入仍使用已有命令。参见 [Web 端设计](docs/web-design.md) 和 [设计审查](docs/design-review.md)。
- 已实现（决策支持 P0，schema v4）：板块状态机（六状态/五维分数/连续确认/防抖降级，
  直接实现板块状态判定协议）、板块证据卡（`analysis_sector_states` +
  `decision_snapshots` 的 sector 证据）、推理运行（`analysis_inference_runs` 带
  `inputs_hash`）、判断登记（`analysis_calls`）、`ledger import-sectors` /
  `ledger analyze-sectors` 与只读板块板（`/sectors`）。基准变更被拒绝；关键数据缺失
  阻断主升/反转确认；资金成交为成交量代理口径（无 ETF 申赎数据时上限 1 分）。
- 已实现宏观基座 P1 的序列、点时数据、变换、状态、政策/传导、情景读模型和回放评估；P2–P4 中的 ETF 流量、完整价格隐含、概率校准、自动持仓复核和宏观驾驶舱仍未实现。设计与边界见
  [决策支持系统设计](docs/decision-support-design.md)。

详细流程与所有参数见 [CLI 手册](docs/cli.md)：`import-holdings`、`import-statement`、
`freeze-universe`、`prepare-decisions`、`freeze-decisions`、`compare`、`weekly-score`、
`evolve`、`validate --json`、`web`、`import-sectors`、`analyze-sectors`。事后推导的
`execution-derived-intent` 与 `backfill_unverified` 不等于事前冻结的 `forward` 样本。

## GitHub 同步

仓库：[clazz-io/investment-system](https://github.com/clazz-io/investment-system)，
2026-12-12 核对为 **Public**。未选择开源许可证。切勿提交私人数据。
每次开始开发前，确认工作区干净，再运行 `git pull --ff-only`；有未提交修改时先妥善保存。
提交本机改动时：

```bash
git status --short
git add <本次修改的代码或通用文档路径>
python scripts/check_repository.py
git diff --cached --stat
git diff --cached
git commit -m "Describe this change"
git push
```

推送后查看 GitHub Actions 自动测试结果。发生同步冲突时先处理冲突，不要强制推送覆盖另一台电脑的提交。
检查脚本读取 Git 暂存版本，而不是仅检查工作区，防止“文件改干净了但旧版本仍被提交”。
它不是完备的泄密检测器，仍须人工审阅 diff。股东账号、资金账号、成交明细、
真实持仓和金额不应提交，**私有仓库也不替代数据脱敏**。

## 换电脑

1. `git clone` 自己的仓库，按快速开始安装、测试和运行演示。
2. 代码、规则和通用文档用 Git 同步。
3. 实盘数据单独做一致性备份，经加密渠道传输，恢复到 `data/private/`。
4. 恢复后运行 `ledger validate --db data/private/ledger.sqlite3 --json`，再核对数据截止日期与账户汇总。

```bash
python scripts/backup_db.py data/private/ledger.sqlite3 data/private/backups/transfer.sqlite3
```

备份脚本拒绝覆盖已有文件；再次备份请换新文件名。不要直接复制正在使用的 SQLite
主文件，也不要通过 Git/iCloud/网盘同步运行中的 SQLite 或让两台电脑同时写同一账本。
指定一台机器作为写入主机，换机前停止写入并传递新的快照。

详见 [私有数据与迁移](docs/local-data.md)、[架构与边界](docs/architecture.md)、
[开发约定](CONTRIBUTING.md)、[本次验证记录](docs/verification.md)。
