# 基本面研究系统验收记录

## M0 基线

GitHub main 与手册基线均为 `48df887bac97cc90b98eac26d061ce9ac2b058a5`。从该提交建立隔离工作树。本机原同名项目是不同的实现。macOS arm64，CPython 3.13.14，临时库仅用仓库自带合成输入。

| 需求 | 在基线运行或审查得到的结果 | 复用点与拟改文件 | 验证 |
|---|---|---|---|
| 记录研究事实与修订 | schema v5 已有定义哈希、时区、期间、修订、去重和写入审计。缺官方文件解析、原文指纹与导入健康 | macro_models、macro_data、app/commands 和现有 documents；新增研究来源目录 | test_macro_data、test_db_v5；增加原文重复、冲突和跨截止时间用例 |
| 研究可见性 | macro latest 经 series_as_of 每期选一个版本；不同来源同修订可被排序折叠；通用读模型不排除 unverified | 新增严格研究读模型，保留旧读模型契约 | 同期异源冲突、过期、缺值、历史截止、修订 |
| 发布事件 | ingest_releases 按 release_id 去重，但未比较同键内容 | 在 macro_data 补一致性检查 | 同键不同值应拒绝、事务回滚 |
| 研究指标 | 34 项宏观定义；商品为原油、铜、黄金。频率是受约束枚举，没有旬频或人民币每吨单位 | 用独立的新序列 ID；旬报按发布事件 E 存储并显式记录旬起讫；扩充单位，不动历史定义 | 单位与标题匹配、旧哈希兼容 |
| 行业与公司研究 | industry_profiles 六类模板能阻断过期证据；micro_context 表达因子暴露。板块六状态有市场指标；尚无可复算吨铝利润、订单兑现和现金质量读模型 | 增加两个行业读模型，按子行业列公司披露与缺口 | 成本符号、量纲、成本缺失；订单与毛利、现金流方向独立 |
| 风控、冻结与回放 | risk、decisions、replay、backtest 及审计链已有独立测试。合成 demo 实际导入 3 笔交易、12 条价格、2 条分类；四场景完成、校验 ok | 保留原有入口；研究默认仅供阅读，以显式 --db 打开独立研究库 | test_decisions、test_replay、test_risk、test_backtest、demo |
| 接口及依赖 | CLI macro 提供 5 个查询；app 有字节级 CSV 导入函数。Web 现有会话认证、只读查询，核心零第三方依赖 | 研究 CLI 复用应用层，离线生成只读 JSON 报告；网络只在显式采集时使用 | 核心与 Web 两种环境、离线查询、只读回归 |

### 测试与来源抽样

`python -m pip install -e .` 后运行 `python -m unittest discover -s tests -v`，407 通过、20 个可选 Web 测试跳过。安装 `.[web,dev]` 后 427 通过，零失败、零跳过。coverage.py 对测试主进程测得语句覆盖率 87%（子进程未计入）。`python scripts/demo.py --out <新目录>` 成功。未借用 GitHub CI 结果。

- 国家统计局两份 A00 旬报和国家能源局 2025 年 1–9 月原始 HTML 已成功下载，分别在表内核对单位和数值。能源局 2026 年同期公告未找到同一投资字段，不能用装机量替代。统计局资料引用注明来源，原文不进入 Git。[国家统计局旬报](https://www.stats.gov.cn/sj/zxfb/202611/t20261113_1965820.html) · [服务条款](https://www.stats.gov.cn/wzgl/202302/t20230217_1912857.html) · [能源局投资表](https://www.nea.gov.cn/20251026/70d3b88f62f1401bbe47a8212e06ad8e/c.html)
- 上期所周报可按品种核对“本周库存小计”及仓单，口径不同。用于个人研究，仓库只提交合成 fixture 与原文链接。嘉峪关工信局旬报中氧化铝标注“月均价”，不能按同旬成本计算。SMM/LME 再分发许可未经核实，未接付费服务。[上期所周报](https://www.shfe.com.cn/data/tradedata/future/stockdata/weeklystock_20261113/ZH/all.html) · [上期所规则](https://edu.shfe.com.cn/TradingAssistant/RulesIntroduction/518.html) · [工信局旬报](https://www.jyg.gov.cn/gxj/ztzl/gyyxyfz/art/2026/art_9d91f230ee8445c083e4744e654d4836.html)

下一阶段按 M1 来源与点时观测、M2 铝研究验收、M3 电网设备顺序推进。旧架构审查中的 269 项测试和 schema v2 属于历史记录。

## M1 官方数据基座

schema 保持 v5。每个官方文件的提取结果、URL、原始 SHA-256、单位与版本写入 documents；观测与审计在同一 write_unit 提交。统计发布日期、实际取得时间与首次录入时间分开；历史补录在本次接收之前不可见。库存周报没有可核证的发布时间，研究回执保留 null；旧宏观表的必填发布时间使用保守接收上界，观测标记 unverified。研究端仍可展示接收后已核对的库存。新序列保持独立 ID。相同发布事件 ID 的内容冲突现会拒绝并回滚。

2026-12-04（美国太平洋时间）从官方页面实际解析 11 条，A00 旬价 5 条（2026-10-20 至 11-30），铝周库存 4 条（11-13 至 12-04），电网工程投资累计 2 条（2025-06 和 09）。2026 年 1–9 月能源局表未检出该项，记录失败。原文留在本地输出目录，Git 中只有合成测试与代码。对静态 HTML 的重复导入验证为零新增。健康 CLI 提供最后尝试、最后成功、数据期、复核期限与冲突。复核期限为工程新鲜度假设，法定发布日期以原文为准。

复现时安装项目后创建新研究库。网络导入每次读取一篇显式指定的官方公告，默认 JSON；可选 --archive 保存原文，--file 离线导入，默认 unverified，核对官方原文后可传 --reviewed。--dry-run 只读检查，--revision 按序追加。相同版本的文件发生变化时，先人工复核。服务没有后台定时任务。

```sh
ledger init --db research.sqlite3
ledger research sources
ledger research ingest --db research.sqlite3 --series CN_NBS_AL_A00 --url https://www.stats.gov.cn/sj/zxfb/202612/t20261203_1966001.html --archive originals
ledger research health --db research.sqlite3 --as-of 2026-12-05
```

M1 的 Web 完整套件 432 通过，零失败、零跳过；合成 demo 通过。新增回归包括修订可见性、晚到数据、重复与冲突、异常单位和时间、断网、发布事件回滚。解析格式变化需要维护适配器；发布日程未知时不会声称来源尚未发布。

## M2 电解铝闭环

复用周期资源模板，针对流通铝锭旬价、上期所铝库存小计、嘉峪关工业旬报中的氧化铝含税月均价，生成带历史明细、环比/可得同比、原文链接、截止点和指纹的 JSON 与 Markdown。价格序列与两份公司披露分别进入观察与复核区；云铝内部供料与神火不同地区的能源、煤铝业务分别核对。报告区分供需、成本、供给纪律与需求结构。市场相对表现、公司实际售价、电力和阳极采购成本待补。

官方 A00 样本覆盖至 2026-11-30，旬价较上期少 125 元/吨。交易所库存覆盖至 12-04。嘉峪关 11-20 公告只确认所列氧化铝月均价；无法确认同旬同税基成本。实际利润字段返回 null。同税基教学样本通过 Decimal 复算成本 15,168、价差 5,832 元/吨；变更铝价与原料价后价差改善 1,430 元/吨。情景输出标记 scenario，可逐项检查或更换参数来源、期间、单位、成本范围。原始网页重抓只变 MakeTime 的情况在真实验证中触发冲突。比对两份原文后追加人工复核版本，并修复后续摄取：纯页面包装变化保留新原文哈希和首次观测，同键经济数据变化继续阻断。

```sh
ledger research report aluminum --db research.sqlite3 --as-of 2026-12-05 --format markdown
ledger research report aluminum --db research.sqlite3 --as-of 2026-12-05 --scenario examples/synthetic/aluminum-scenario.json
```

完整测试 436 通过，零失败、零跳过，合成 demo 通过。对实际报告检查了价格差额、缺失传播、两份公司披露与来源状态。M2 的最小闭环通过，进入 M3。金融事实尚未达到公司实际利润或估值结论的证据要求。
