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

## v7 完整恢复演练

旧的单库 Backup API 命令仍可做 SQLite 快照。引用原件的研究库必须另有完整包。先在 [合成演练](cli.md#r1-本机演练) 后停写，保留脚本生成的 D 变量，使用从未存在的目标目录和文件。不要直接复制活动数据库。

```sh
for name in account research
do
  source_db="$D/$name.sqlite3"
  bundle="$D/$name.bundle"
  restored="$D/$name-restored.sqlite3"
  ledger research migration-check --db "$source_db" || exit 1
  python scripts/backup_db.py "$source_db" "$bundle" --bundle || exit 1
  python scripts/backup_db.py "$bundle" "$restored" --restore || exit 1
  ledger init --db "$restored" || exit 1
  ledger validate --db "$restored" --json || exit 1
  ledger research research-check --db "$restored" || exit 1
done
```

- 新库与已有库使用同一个 schema 迁移序列。已有库先只读检查 schema、历史五表列和主键、行数及摘要、重复、触发器、外键、审计与完整性。未知结构停止，先查明差异。Web 只检查已有库，不执行升级。
- 对 v6 副本执行相同流程。旧原件不在 `<DB>.originals/<sha256>` 时给 --bundle 追加 `--originals DIR`，用字节摘要匹配旧目录，不按文件名推定。程序的 `ledger init --db COPY --originals DIR` 也支持这一选项。v6 升级前在同级 backups 生成 pre-v7 的完整包及 SQLite 快照，导入匹配的原件。缺件或摘要不符时先核实原件，禁止跳过校验。若来自更早的 schema，先保留旧版配套资料和独立备份，本轮完整包演练覆盖 v6 与 v7。
- 包含 snapshot.sqlite3、snapshot.sqlite3.originals 及最后写入的 manifest.json，校验数据库、原件、模型、规则、旧表、审计、研究引用与重算结果。旧 documents 按 raw_sha256、original_sha256 和 table_image_sha256 解析，未登记的附件、账户导入原件、私人配置和密钥另行保管。保留与模型匹配的代码版本。包和清单本身未加密或签名，需可信存储与独立保管摘要。
- 双库分别停写、一并备份，暂停原件清理。恢复到新路径，比较源和恢复库的 store、runs、contexts，检查历史估值重算与保存复核摘要。按原账户核对快照、交易、资金和风险规则，禁止用局部研究数据代替对账。仅有 SQLite 文件时可能可以打开，但研究检查会报告缺件。
- 换机或切换前保留原路径。失败时停用新实例，保留故障现场、原库和升级后新增记录，核对差异并确认恢复范围后再用对应程序与新路径恢复。不要用旧备份覆盖新账。真库迁移、回退和部署需要明确授权。

### 更早的账本和混合研究库

v1/v2 还没有审计链，migration-check 返回 audit=null 和 audit_status=not_introduced。v3 及以后缺少审计表为 missing，链损坏为 invalid。不得用空链替代损坏的历史。旧账本先用普通 Backup API 做只读快照，再从快照创建演练副本并只对副本执行 init，逐表比较原有业务字段及行。升级到 v7 后再用完整包验证恢复。新建的空审计链不能证明迁移前交易或输入已核验。

若混合库报告 macro_missing_series，先对照升级前后的 analysis_series、analysis_observations 和版本化指标目录，分别记录缺定义与缺观测。仅补登记目录元数据不会补齐任何历史观测，不得生成占位观测或绕过校验。持仓数量比对和账户对账分开记录，后者需要同日可核验的现金、股票市值、负债及净资产。
