# 个人财务与投资 · iOS

SwiftUI 客户端，面向 iOS / iPadOS 17 及以上。点「查看示例」即可离线体验。可以单独打开个人财务月报或投资研究文件，也可一次选中两份。投资交易、财务记账、估值确认和正式复核仍在各自工作台完成。

## 用示例走一遍

1. 「总览」中点净资产，核对 6 月底总资产 25,600 元、负债 1,350 元、净资产 24,250 元。净资产已含券商，手机不再加一次持仓市值。点「查看持仓」时注意两份资料的日期与账户范围。
2. 打开「收支」→「结余去了哪里？」。6 月结余 3,800 元。银证转账对现金影响 −1,500 元，负债变动影响 +400 元，现金增加 2,700 元。扣除转账后的投资变化为 −100 元，净资产增加 3,700 元。支出分类与最近三个已结月份在收支页。
3. 回到总览点「备用金」。7 月 5 日预留 950 元，扣除后 18,050 元。按财务系统给出的无新收入情景可用 4.86 个月。月报只反映当时的登记，不能确认之后的付款。
4. 点澄屿精密的出货变化，查看原判断。切到「估值」，对照 A 股和 H 股，展开旧估值。切到「依据」，查看已导出的来源或缺口。示例的研究截止为 2026-12-13，持仓日为 2025-01-03，均与财务月报日期不同。两份合成示例独立，不能按公司解释净资产变动。
5. 点右下角记下问题，在「复核」复制摘要或查看便签和历史。公司复核计数不受便签、预留款影响，历史只读最近五份冻结记录。复制与分享不包含家庭财务字段。分享前请检查自行写入的文本。
6. 「持仓」按证券列示，搜索 999999 可见未确认的证券。「研究」按公司组织，可切换持仓与另行导出的跟踪公司。只打开财务文件时显示总览、收支和资产。只打开投资资料时保留四个投资入口。

## 打开自己的文件

在本仓库的 Python 环境生成合成投资资料。

```sh
D="$(mktemp -d)/demo"
python scripts/cockpit_demo.py --out "$D"
ledger research mobile-export --db "$D/account.sqlite3" --research-db "$D/research.sqlite3" \
  --account fixture --output "$D/example.mobile.json"
```

默认 v2。可重复传入 `--track-security` 和已核验证券的 security_id，持仓数量和覆盖统计保持原样。旧客户端用 `--schema-version 1`。默认省略账户净值、持有数量与权重，`--include-balances` 才带出可用数值。[完整导出选项](../docs/cli.md#ios-离线快照)

财务导出脚本由 [personal-finance](https://github.com/clazz-io/personal-finance) 的 Python 环境单独运行。已使用该项目 0.4.0 版本 7a22cc3 的季度示例验证。将 PF_PY 设为安装了该项目的 Python 可执行文件路径，在投资仓库根目录执行以下命令。只使用投资模块时无需安装个人财务项目。

```sh
W="$(mktemp -d)"
"$(dirname "$PF_PY")/wealth" demo --quarter --out "$W/quarter"
"$PF_PY" scripts/export_mobile_finance.py --db "$W/quarter/wealth.sqlite3" \
  --as-of 2026-06-30 --output "$W/june.mobile.json"
cmp "$W/june.mobile.json" ios/Cockpit/Resources/June.json
```

该脚本在只读连接中使用财务系统的报表、负债账户分类与预留款。金额以人民币分传输。月报含支出分类名称、金额、预留付款日和历史汇总，不含账户名、凭证、流水、个人备注与签名密钥。只在 Git 外的本人私有目录新建 0600 文件，不覆盖原文件。投资系统的 `ledger export-wealth` 仍是[上游签名接口](../docs/household-snapshot.md)，需先在财务系统完成核验。手机文件无法替代这个步骤。

- 在「打开文件」或右上角「资料与账户」选择保留或临时查看。在系统文件选择器中同时选中两份 JSON，或只选一份。每份上限 8 MiB。每次选择组成完整的一组，旧文件不会自动拼入。任一文件有误都保留原状态。
- 保留后下次启动自动恢复。iOS 使用文件保护，应用目录排除系统备份。导入月报时金额默认隐藏，眼睛按钮同时切换月报和账户数量金额。个人便签随已保留的资料本机保存。临时与演示模式不覆盖本机保存的资料或便签。
- 两个 JSON 都是未加密、未签名的阅读副本，只打开可信文件。格式和金额校验无法证明文件来源。手机不会主动联网获取数据。打开原文、复制或分享由用户发起。清除本机资料会清除所有保留的便签和设置，不删除原文件或云盘副本。

## 开发与验收

在 macOS 14 及以上系统执行。

```sh
python -m pip install -e .
bash ios/verify.sh --preview
open ios/build/Cockpit.app
```

验证脚本使用临时合成双库、六份投资导出和合成月报。Mac 预览共用业务视图，底栏与窗口由 macOS 呈现。只有命令行工具时会明确跳过 iOS 构建。安装完整 Xcode 后可打开 `ios/Cockpit.xcodeproj`，选择共享方案 Cockpit，运行 iPhone 模拟器。隔离的模拟器运行器可执行以下验证，录像和附件限合成数据。

```sh
REQUIRE_IOS_BUILD=1 RUN_IPHONE_SIMULATOR=1 RUN_READING_FLOW=1 bash ios/verify.sh
```

真机仍需检查大字、读屏顺序、减少透明度、锁屏保护、系统多选文件、横竖屏和返回手势。布局参考 [Apple 股市](https://support.apple.com/zh-cn/guide/iphone/iph1ac0b1bc/ios) 的证券列表、[Apple 图书](https://support.apple.com/zh-cn/guide/iphone/iphc1af7c57/ios) 的阅读控制与 [Liquid Glass](https://developer.apple.com/documentation/technologyoverviews/liquid-glass) 的分层。编译器和系统支持时 iOS 26 使用原生玻璃控件，较早系统使用系统材质，减少透明度时使用实底。
