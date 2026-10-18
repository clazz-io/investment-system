# 私有数据与换机

## 分开同步

GitHub 只同步代码、通用框架、空白模板、配置与合成示例。
真实账本、现金/融资、成交、持仓、个人股票池、对账单、报告均放在 `data/private/`。
即使仓库为 Private，也不把这些数据放入 Git 历史。

本次整理保留原资料不动。新目录里的实盘数据库若存在，是迁移时的一致性快照，
不是连接原数据库的符号链接，不会自动更新。原来的日期和缺失状态不因复制而改善。
既有数据库里可能保留历史源文件绝对路径作为审计元数据；不重写历史哈希或审计记录。
新文件显式指定当前路径，运行不依赖原路径。不要将私人快照作为公开附件。

## 备份与恢复

```bash
python scripts/backup_db.py data/private/ledger.sqlite3 data/private/backups/transfer-01.sqlite3
```

脚本使用 SQLite Backup API，涵盖已提交 WAL 内容，并检查完整性；拒绝覆盖已有
目标文件。它不负责加密。先停止账本写入，再通过加密磁盘、加密压缩包或其他可信
加密传输渠道发送备份和必要的原始输入、私人日志，密钥单独保管。

在新电脑克隆并安装后，把传来的备份放在 `data/private/backups/received.sqlite3`，
确认没有现存工作数据库，再恢复：

```bash
python scripts/backup_db.py data/private/backups/received.sqlite3 data/private/ledger.sqlite3
ledger validate --db data/private/ledger.sqlite3 --json
```

若目标数据库已存在，先归档和核对两边截止日期，不要覆盖。程序不做多设备冲突合并。
`validate` 通过只表示数据库结构与约束校验通过，不证明现金、融资与券商账单对平。
继续核验账户 ID、最新成交日、最新行情日、持仓日期、期初净资产和外部现金流。

只恢复数据库不能还原私人文档。`inputs/`、`reports/`、`journal/` 等也应按需单独
备份；公开仓库里的空白模板不能替代它们。原始券商文件可能不在旧日志目录内，
请保留独立原件，并以导入记录中的哈希核对。

## 发布前检查

```bash
git add .
python scripts/check_repository.py
git diff --cached --stat
git diff --cached
git status --short --ignored
```

不要强制添加忽略文件。Git 上传源码应使用本地 Git push；不要把整个项目文件夹
打成 ZIP 上传到 GitHub 网页，因为 ZIP 可能绕过 `.gitignore` 包含本地账户数据。
检查器不理解所有个人信息，人工审查仍然必要。
