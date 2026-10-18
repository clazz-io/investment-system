# Investment System

个人投资研究框架、交易纪律、可审计账本和历史回放，集中在一个仓库。
这是辅助研究与验证的**决策实验室**，不是自动交易系统，也不保证投资收益。

## 快速开始

环境：Git + Python 3.11 至 3.13，推荐 3.13。核心无第三方运行时依赖。
macOS / Linux 可直接运行；Windows 请在 WSL2 的 Linux 文件系统内运行。
当前文件锁和目录同步依赖 Unix API，不支持原生 Windows Python。

先使用已获授权的 GitHub 账号克隆私有仓库，再安装和运行：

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
ledger init --db data/private/ledger.sqlite3
ledger validate --db data/private/ledger.sqlite3 --json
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
- 文档规则比自动引擎更广。`config/rules-v1.json` 才是当前机器风控参数；主线增强、自然漂移、完整估值与部分周期判断仍需人工审查。
- 不包含实时行情抓取、券商自动下单、自动估值或 Web 前端。文档提及的外部夜报/DSA/AI skill 不是仓库运行依赖，未随仓库提供。
- 通过软件测试不等于策略有效。缺期初状态、行情或决策证据时必须保留 `incomplete`、`unverified`、`not comparable`，不能填造绩效。
- 本仓库不会自动推进旧账本的日期、补齐历史交易或证明投资体系已经盈利。

详细流程与所有参数见 [CLI 手册](docs/cli.md)：`import-holdings`、`import-statement`、
`freeze-universe`、`prepare-decisions`、`freeze-decisions`、`compare`、`weekly-score`、
`evolve`、`validate --json`。事后推导的 `execution-derived-intent` 与
`backfill_unverified` 不等于事前冻结的 `forward` 样本。

## GitHub 同步

仓库：[clazz-io/investment-system](https://github.com/clazz-io/investment-system)，
设为 **Private**。未选择开源许可证。另一台电脑需要先授权可访问该仓库的 GitHub 账号。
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
