# 投资驾驶舱 · iOS

SwiftUI 原生客户端，目标为 iOS / iPadOS 17 及以上。首次打开使用合成数据，无需账户、网络或桌面服务。应用只读，研究变更、估值确认及持仓复核保存仍在本机工作台完成。

## 运行

1. 在装有完整 Xcode 和 iOS 模拟器的 Mac 上，从仓库根目录执行 `open ios/Cockpit.xcodeproj`。
2. 选择共享方案 `Cockpit` 和 iPhone 模拟器，按 ⌘R。真机运行需在 Signing & Capabilities 中选择自己的开发团队，按需调整 Bundle Identifier。
3. 在「今日」点开澄屿精密。合成演示中两个上市地共用一个公司事项，逻辑由有证据支持变为受挑战，两只证券均需重估。
4. 在「持仓」搜索代码或市场。三条记录包括一只身份待核验的证券。「研究」可查看当前判断、绑定的主逻辑版本、反例、L1 指标、L2 三情景及逐项限制。
5. 在「复核」打开历史摘要，与当前判断对照。仅包含该账户截至导出时最近五份冻结记录。全部时间按上海时区显示。

## 从桌面导入

在已安装本仓库的 Python 环境中执行以下合成演练。

```sh
D="$(mktemp -d)/demo"
python scripts/cockpit_demo.py --out "$D"
ledger research mobile-export --db "$D/account.sqlite3" --research-db "$D/research.sqlite3" \
  --account fixture --output "$D/example.mobile.json"
```

将文件放到个人设备的「文件」应用中。打开顶部「切换快照」→「从文件打开快照」，选择该 JSON。导入失败保留上一次内容。再次切换即可查看其他账户或历史截止，也可以清除当前快照并返回合成演示。内容不会自行更新。详见 [导出选项](../docs/cli.md#ios-离线快照)。

- 默认省略净值、持有数量与权重。只有显式指定 `--include-balances` 才会带出可用数值。未知、零、未导出分别显示，过期或受挑战的数值标明待复核。
- 只打开自己生成的文件。快照含证券及研究文字，未加密、未签名。不要存到公共目录或提交 Git。应用不复制原件，不持久化导入内容。切换快照、退出应用均不会删除原文件或云端副本。
- 仅支持 v1，文件上限 8 MiB。文件损坏或版本不兼容时请从桌面重新导出。手机快照不用于恢复数据库或下单。

## 验证

在 macOS 14 及以上、Python 3.11–3.13 和 Swift 5.9 及以上环境，从仓库根目录执行。

```sh
python -m pip install -e .
bash ios/verify.sh --preview
open ios/build/Cockpit.app
```

验证脚本使用临时双库和四份合成导出，测试历史截止、金额开关、未知持仓、错误输入与数值展示。`--preview` 额外构建共用 SwiftUI 代码的 Mac 预览，产物在忽略目录。可用 `MACOS_SDK` 指定本机 macOS SDK。

安装完整 Xcode 后运行 `REQUIRE_IOS_BUILD=1 bash ios/verify.sh`，要求 iOS Simulator 构建成功并核对内置样例。只有命令行工具时默认执行 Swift 读取测试和 iOS 语法解析，明确跳过模拟器构建。仓库 CI 的 macOS / Python 3.13 作业要求模拟器构建，并在运行器有可用 iPhone 时安装、启动再关闭合成演示。启动检查不覆盖手动交互与真机签名。
