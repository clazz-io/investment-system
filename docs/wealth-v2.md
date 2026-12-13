# 把三市场结算单接到 WealthOS

## 先在本机复现

Python 3.11–3.13，SQLite，签名和验签需安装本项目的 wealth extra。用临时目录试运行，目录只允许本人读取。

~~~sh
python -m pip install -e '.[wealth]'
umask 077
D="$(mktemp -d)"
python -m investment_ledger.wealth_v2 demo --out "$D"
~~~

演练在独立的临时 SQLite 中导入通用 CSV、预览、确认，再用只读连接重取冻结版本并签名。输出 public.txt 和四个已签名文件。私钥在进程退出时丢弃。每次运行都会生成不同的公钥，请使用新的演示空间。不要把不同次运行的签名包与公钥混用。

| 文件 | 空间映射的经济账户 | 预期人民币结果 |
| --- | --- | --- |
| [golden.json 的输入](../examples/synthetic/wealth-v2-golden.csv) | broker | 资产 1,915 元，负债 140 元，净值 1,775 元。另有银行 500 元且投资科目已正确抵销时，家庭净值 2,275 元 |
| [m2.json 的输入](../examples/synthetic/wealth-v2-m2.csv) | broker | 现金 1,600 元和 100 美元股票，净值 2,300 元。替换已入账的 2,000 元后，家庭净值从 16,860 元变为 17,160 元 |
| [m2-update.json 的输入](../examples/synthetic/wealth-v2-m2-update.csv) | 同上，连续的第二次修订 | 美元从 7 改为 8，券商净值 2,400 元。没有外部资金流，汇率影响 100 元 |
| [markets.json 的输入](../examples/synthetic/wealth-v2-markets.csv) | broker、second | 沪市 ETF、港股、美股含 BRK.B，多账户总资产 2,815 元，负债 140 元，净值 2,675 元 |

四组输入均为合成案例。只有 m2 与 m2-update 共用历史。其余两组分别使用新空间和新的本机历史。日期、代码、价格、汇率和开休市时刻仅用于检验算法。

## 验证连续两周的三市场归因

在 Git 外使用空的私有目录。脚本逐日生成合成结算单，通过与普通导入相同的预览、确认、对账和只读回取，再以同一临时密钥签名。它不会主动连接服务器。

~~~sh
J="$(mktemp -d)"
python -m investment_ledger.wealth_v2 journey --out "$J"
~~~

将 public.txt 绑定到新的演示空间，为 fixture / family 的 broker、second 分别绑定家庭科目。按 01.json 至 14.json 顺序使用下文 publish 命令投递。每份包独立冻结行情和 FX。12 月 31 日是期初，2026 年 1 月 6 日只有 broker 有外部净流入 2,000 元，应与同日家庭银证划拨相配。

示例使用虚构的持仓、价格和汇率。报告截止为每日上海时间 23 点。A 股元旦后延用 12 月 31 日收盘价直到 1 月 5 日交易结束，港股 12 月 31 日采用半日市，美股取当时纽约最近已结束的交易日。日历仅验证所示区间，参考[上交所休市安排](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml)、[港交所 2025 日历](https://www.hkex.com.hk/-/media/HKEX-Market/News/HKEX-Calendar/2025-HKEX-Calendar_r.pdf)及[纽约证券交易所交易时间](https://www.nyse.com/trade/hours-calendars)。

本例持仓数量固定。每个原币分项先按当日汇率重算前一日金额，与此前折算的差额计入汇率影响。证券按当日汇率折算本日及上一日的市值，分别舍入后相减，归入对应市场。核对 77,580.33 元期初净值，加净流入 2,000 元、A 股 8,840 元、港股 −496.40 元、美股 1,571.73 元、汇率影响 −293.90 元，得到 89,201.76 元期末净值。

普通导入可在 accounts 的每项提供 marketPnlFen。对象必须同时含 cn、hk、us，值为有符号人民币整数字符串，单位为分。首版、期初或期末有缺口、未知净流入或未知汇率影响时省略整个字段。预览及确认均按账户逐一核对下式，禁止不同账户互抵误差。

~~~text
本期 netFen − 上期 netFen = flowFen + fxEffectFen + cn + hk + us
~~~

通用导入校验证券市值、净值及归因总额。各市场内部的损益分摊由签名来源声明，缺失时不能从两期净值变化反推。

## 预览与确认自己的通用格式

参照[元数据](../examples/synthetic/wealth-v2-markets-meta.json)和上表输入。金额字段均为整数字符串，每元 100 分。数量、价格和 ADR 比例最多 8 位小数，FX 最多 12 位，不接受浮点数、指数或非有限值。CSV 为 UTF-8，需保留表头所有列，允许无关单元格为空。元数据可增加 columns，例如 {"symbol":"证券代码","exchange":"交易所"}。只接受一对一列映射。未知列、重复列、不完整行拒绝。预览文件包含账户及持仓详情，仅写到 Git 外私有目录，现有文件不覆盖。

~~~sh
P=examples/synthetic/wealth-v2-markets
python -m investment_ledger.wealth_v2 init --db "$D/book.sqlite3"
python -m investment_ledger.wealth_v2 preview --db "$D/book.sqlite3" \
  --meta "$P-meta.json" --csv "$P.csv" --out "$D/preview.json"
~~~

在本机核对预览中的范围、估值日、账户、原币、缺口和签名来源。确认后运行以下命令。若要引用公司的既有研究库，预览和确认两步都显式传入同一 --research-db 路径。研究数据以 knownAt 为截止，不能从未来的核验记录反推过去已知。

~~~sh
receipt="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["receipt"])' "$D/preview.json")"
python -m investment_ledger.wealth_v2 confirm --db "$D/book.sqlite3" \
  --meta "$P-meta.json" --csv "$P.csv" --confirm "$receipt"
python -m investment_ledger.wealth_v2 read --db "$D/book.sqlite3" \
  --producer fixture --scope family --revision 1 --out "$D/frozen.json"
~~~

- producer、scope 与 accounts[].id 是别名。范围内经济账户集合固定；切换集合时新建范围，由家庭服务独立授权。禁止把真实券商账号用作别名。显式 demo=true 只允许演示空间；正式输入默认 false，同一历史不可切换。
- 每个修订一次提交全部账户，从 1 递增。snapshotId 不复用。预览内容变化需重新确认。数据库单写锁、事务、不可变触发器、审计和摘要一起生效。同一份原始文件重试取得已有回执。同键不同内容、变更已冻结 FX、回退时点或变更同一证券身份都会被拒绝。read 按明确的版本查历史。
- cash 行每个账户和币种一行。必须是已结算现金和独立负债，禁止填购买力。负现金若已含在独立债务中，financing 填 included，债务不得少于负余额。仅有透支且没有独立债务填 overdraft。两者独立填 separate。原始负数留在 rawCashMinor，汇总时只计一次融资。真实零余额请写 0。缺现金行会标记缺口。
- position 行保留原始代码、交易所、报价币种、数量、价格、原币总成本和估值时刻。同一账户的同一证券先按同一时点合并。securityId 由交易所和规范代码组成。SSE、SZSE、BSE 接收六位内地代码，HKEX 接收最多五位数字，NYSE、NASDAQ、NYSEARCA 接收字母代码和如 BRK.B 的股份类别。未经确认的海外代码不得送入旧六位数字表。公司用独立的 issuerId。股类用 A、H、ORDINARY、ADR 或 ETF；香港普通股不填 H。ADR 比例缺失不会抹掉已验证市值。
- 逐行先将数量乘报价舍入原币分，再按直接汇率折为人民币分，两步均为 HALF_EVEN。人民币等值。FX 原币 → CNY 方向、版本、时刻、来源必须齐全。同一版本不可重写。每个账户的 navFen 为对账依据。缺报价、缺汇率或缺日历时保留已有分项、留空受影响的汇总。在只有报告净值时状态为 nav_only；无成分不推导现金、资产和负债。未完成核验或过期请设置账户 incomplete 或 stale 为 true。
- calendar 为报价所处市场日期至截止日期间每天的证据。close 用带时区 ISO 时间，休市写 null，必须有 source。使用交易所本地日期和 America/New_York 等 IANA 时区表判断，允许提前收市。存在更近的已收盘交易日，或者报表、汇率与截止间隔超过 7 天时降级。freshness 描述截止时点，不代表今天仍新鲜。
- 可选 activities 记录已在现金或数量中反映的 dividend、withholding、fee、interest 和 split，要求唯一 id、带时区 at 及 evidence。股息 amountMinor 为正，扣税、费用和利息为负。每种涉款币种需在 cashBridge 提供 currency、openingMinor 和 otherMinor，核对期初加其他变动加本组明细等于原始期末现金。拆股按 securityId、before、ratio、after 核对最后数量。该核对支持单独的拆股链，不合并途中买卖。未提供的企业行动不会自动补齐。
- flowFen 与 fxEffectFen 只在来源有相邻修订间的资金和汇率证据时填写。前者是净外部入金，后者是经确认的汇率影响。首期和不可知情况用 null。缺资金流时不根据两次净值计算收益。
- 已核验的研究身份通过交易所、代码、股类和报价币种匹配，附带 researchSecurityId、researchCompanyId、judgments、估值状态及复核原因。可通过 ledger research company-profile --db 研究库路径 --security 研究证券ID 回到既有公司档案。未核验的研究不直接转为结论。只读持仓允许美股与 ETF，A/H 企业估值模型不适用时显式提示。没有引入美股交易执行或自动下单。

## 签名、发布和候审

正式使用本机已有的 Ed25519 PEM 文件，文件属主为当前用户，权限仅本人可读，不含口令。KEY_FILE、TOKEN_FILE 均为文件路径，不能把密钥或凭据放入命令行、URL、Git、聊天或截图。以下导出示例使用已确认的合成账户，只能用于演示空间。

~~~sh
python -m investment_ledger.wealth_v2 public --signing-key "$KEY_FILE" --out "$D/book-public.txt"
python -m investment_ledger.wealth_v2 export --db "$D/book.sqlite3" --producer fixture \
  --scope family --revision 1 --signing-key "$KEY_FILE" --out "$D/book-signed.json"
~~~

在 WealthOS 空间内先独立核对来源、公钥和经济账户对应的家庭投资及融资科目。公钥为原始 32 字节的标准 base64。签名覆盖 base64 解码后的原始 UTF-8 字节。签名不提供加密，任何副本都要保护。客户端只允许显式受信 HTTPS 服务或本机 http://127.0.0.1:端口，禁止跳转、环境代理和自动重试。

~~~sh
python -m investment_ledger.wealth_v2 publish --origin "$ORIGIN" --space "$SPACE_UUID" \
  --token-file "$TOKEN_FILE" --signed "$D/book-signed.json" --public-key "$D/book-public.txt"
python -m investment_ledger.wealth_v2 drafts --origin "$ORIGIN" --space "$SPACE_UUID" \
  --token-file "$TOKEN_FILE" --out "$D/pending.json"
~~~

也可把 publish 的 --signed 和 --public-key 换成 --db、--producer、--scope、--revision、--signing-key，从只读冻结记录现场签名。发布只发送签名包。HTTP 409 先核对范围与修订，认证失败请重新授权。drafts 只 GET review-drafts，保留版本、证券 ID 与不可信文本，输出状态固定 pending，未触发研究写入、模型执行或结论变更。正式复核仍由人核实原件、提交依据并走已有确认流程。

## 兼容与恢复

旧版 [household-investment-snapshot/v1](household-snapshot.md)、投资移动文件和交易决策回放沿用原合同。新版本需 SQLite v8。升级旧库前用 [完整恢复演练](local-data.md) 在新私有路径恢复并验证，再升级副本。v7 升级前另外生成 pre-v8 备份包。旧程序需恢复旧包到新目录，不能原地降级。恢复时核对迁移摘要、审计链、原始输入和冻结快照回执。

~~~sh
python -m unittest tests.test_broker_gateway tests.test_broker_projection tests.test_broker_journey -v
python -m unittest discover -s tests -v
python scripts/demo.py
~~~

当前输入适配范围是通用列映射和合成结算单。真实券商原生格式、外部行情或 FX 订阅、正式服务 HTTPS 证书、真实账户和跨境税务口径均未验收。
