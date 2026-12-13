import SwiftUI

struct Panel: ViewModifier {
    @Environment(\.colorScheme) private var mode
    func body(content: Content) -> some View {
        content.padding(.horizontal, 16).padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.surface(mode), in: RoundedRectangle(cornerRadius: 19))
    }
}

extension Reader {
    func display(_ value: Decimal?, currency: String = "CNY") -> String {
        let result = Fen.display(value, hidden: desk?.hidden ?? true)
        return currency == "CNY" ? result : result.replacingOccurrences(of: "¥", with: currency + " ")
    }
}

struct ProjectionProof: View {
    @EnvironmentObject private var reader: Reader
    let snapshot: WealthSnapshot

    var body: some View {
        let ledger = snapshot.ledger
        Page {
            Heading(title: "净值构成", detail: "财富 v" + snapshot.version)
            if !snapshot.history.isEmpty {
                NavigationLink("历史净值与资金流") { CloseTrend(snapshot: snapshot) }
            }
            VStack(alignment: .leading, spacing: 0) {
                AmountLink(ledger: ledger, detail: .metric(.net))
                if let portfolio = snapshot.investment {
                    Pair(key: "减 · 覆盖的账面净额", value: reader.display(snapshot.bookCoveredFen?.value))
                    NavigationLink {
                        PortfolioView(portfolio: portfolio)
                    } label: {
                        Tappable { Pair(key: "加 · 券商净值", value: reader.display(portfolio.net)) }
                    }.buttonStyle(.plain)
                }
                Divider()
                Pair(key: "综合净资产", value: reader.display(snapshot.netFen?.value))
            }.modifier(Panel())
            Limits(values: snapshot.gaps)
            Text("账本截至 \(ledger.report.to) · v\(ledger.report.version)").font(.footnote).readingSecondary()
            if let portfolio = snapshot.investment {
                Text("估值 \(Display.timestamp(portfolio.asOf)) · 投资 v\(portfolio.revision)")
                    .font(.footnote).readingSecondary()
                ForEach(snapshot.coverage) { mapping in
                    VStack(alignment: .leading, spacing: 2) {
                        Heading(title: portfolio.accounts.first { $0.id == mapping.id }?.name ?? mapping.id)
                        if let asset = ledger.account(mapping.asset) {
                            AmountLink(ledger: ledger, detail: .account(asset))
                        }
                        if let debtID = mapping.debt, let debt = ledger.account(debtID) {
                            AmountLink(ledger: ledger, detail: .account(debt))
                        }
                        if mapping.transit { Notice(text: "入金在途，请先对账。", warning: true) }
                    }.modifier(Panel())
                }
            }
            NavigationLink("查看账面资产和负债") { LedgerAccounts(ledger: ledger) }
        }.navigationTitle("净值来源").inlineTitle()
    }
}

struct CloseTrend: View {
    @EnvironmentObject private var reader: Reader
    let snapshot: WealthSnapshot

    var body: some View {
        let points = snapshot.history.sorted { (UInt64($0.version) ?? 0) < (UInt64($1.version) ?? 0) }
        Page {
                Heading(title: "最近两次估值")
                let recent = Array(points.suffix(2))
                if recent.count == 2, let before = recent[0].investmentFen, let now = recent[1].investmentFen,
                   let old = recent[0].investment.flatMap({ UInt64($0) }),
                   let current = recent[1].investment.flatMap({ UInt64($0) }), current > old,
                   current - old == 1, let flow = recent[1].flowFen,
                   recent.allSatisfy({ $0.netFen != nil }) {
                    let change = now.value - before.value - flow.value
                    Pair(key: "券商净流入", value: reader.display(flow.value))
                    Pair(key: "扣除资金流后的变动", value: reader.display(change))
                    if let fx = recent[1].fxEffectFen {
                        Pair(key: "其中汇率影响", value: reader.display(fx.value))
                        Pair(key: "剔除汇率后的损益", value: reader.display(change - fx.value))
                    } else { Notice(text: "缺少汇率归因，以上变动含汇兑影响。") }
                } else { Notice(text: "缺少相邻估值或外部资金流，无法确认投资收益。", warning: true) }
                Heading(title: "历史版本")
                Notice(text: "余额变化包含资金划转和汇率变动，不能直接作为投资收益。")
                ForEach(points.reversed()) { point in
                    VStack(alignment: .leading, spacing: 2) {
                        Pair(key: "v\(point.version) · \(point.asOf.prefix(10))", value: reader.display(point.netFen?.value))
                        if let revision = point.investment, !revision.isEmpty {
                            Pair(key: "券商 v" + revision, value: reader.display(point.investmentFen?.value))
                        }
                    }.modifier(Panel())
                }
            }.navigationTitle("净值记录")
    }
}

struct PortfolioView: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.colorScheme) private var mode
    let portfolio: Portfolio
    @State private var source = ""
    @State private var exchange = ""
    @State private var currency = ""
    @State private var native = false
    @State private var section = 0

    private var accounts: [Portfolio.Account] {
        portfolio.accounts.filter { source.isEmpty || $0.id == source }
    }
    private var holdings: [Portfolio.Holding] { portfolio.accounts.flatMap(\.positions) }
    private var markets: [String] { Set(holdings.map(\.exchange)).sorted() }
    private var units: [String] {
        Set(holdings.map(\.currency) + portfolio.accounts.flatMap(\.cash).map(\.currency)).sorted()
    }
    private func filtered(_ account: Portfolio.Account) -> [Portfolio.Holding] {
        account.positions.filter {
            (currency.isEmpty || $0.currency == currency) && (exchange.isEmpty || $0.exchange == exchange)
        }
    }
    private var exposure: Decimal? {
        let positions = accounts.flatMap(filtered)
        guard !positions.isEmpty, positions.allSatisfy({ $0.marketFen != nil }) else { return nil }
        return positions.compactMap(\.marketFen?.value).reduce(0,+)
    }

    var body: some View {
        Page {
            HStack {
                Tag(label: portfolio.state, warning: portfolio.status != "verified")
                Spacer()
                Text(Display.timestamp(portfolio.asOf)).font(.footnote.monospacedDigit()).readingSecondary()
            }
            VStack(alignment: .leading, spacing: 0) {
                Text("券商净值 · 人民币").font(.subheadline).readingSecondary()
                Text(reader.display(portfolio.net)).font(.largeTitle.bold().monospacedDigit()).minimumScaleFactor(0.45)
                NavigationLink {
                    Rates(portfolio: portfolio)
                } label: {
                    Tappable { Text("快照 \(portfolio.revision) · 汇率 \(portfolio.fxVersion) · 研究 \(portfolio.researchVersion)")
                        .font(.footnote).foregroundStyle(Color.accent(mode)) }
                }.buttonStyle(.plain)
            }.modifier(Panel())
            Limits(values: portfolio.gaps)
            Choices(titles: ["持仓", "现金与融资", "研究与复核"], selection: $section)
            VStack(alignment: .leading, spacing: 0) {
                Picker("账户", selection: $source) {
                    Text("全部账户").tag("")
                    ForEach(portfolio.accounts) { account in Text(account.name).tag(account.id) }
                }
                HStack {
                    if section != 1 {
                        Picker("市场", selection: $exchange) {
                            Text("全部市场").tag("")
                            ForEach(markets, id: \.self) { Text($0).tag($0) }
                        }
                    }
                    Picker("币种", selection: $currency) {
                        Text("全部币种").tag("")
                        ForEach(units, id: \.self) { Text($0).tag($0) }
                    }
                }
                if section != 2 { Toggle("按原币显示", isOn: $native) }
            }.pickerStyle(.menu)
            if section == 0 {
                Pair(key: "所选持仓市值 · 人民币", value: reader.display(exposure))
            }
            ForEach(accounts) { account in
                VStack(alignment: .leading, spacing: 3) {
                    Heading(title: account.name, detail: reader.display(account.netFen?.value))
                    Limits(values: account.gaps)
                    if section == 1 { cashRows(account) }
                    else { positionRows(account) }
                }.modifier(Panel())
            }
            if section == 2 {
                Notice(text: "按持仓列出已核验的研究引用。完整跟踪池和正式复核请打开投资工作台。")
            }
        }.navigationTitle("投资").inlineTitle()
    }

    @ViewBuilder private func cashRows(_ account: Portfolio.Account) -> some View {
        let rows = account.cash.filter { currency.isEmpty || $0.currency == currency }
        if rows.isEmpty { Notice(text: "没有该币种的现金记录。") }
        ForEach(rows, id: \.currency) { row in
            Divider()
            let unit = native ? row.currency : "CNY"
            Pair(key: row.currency + " · 现金", value: reader.display((native ? row.cashMinor : row.cashFen)?.value, currency: unit))
            Pair(key: row.currency + " · 融资", value: reader.display((native ? row.debtMinor : row.debtFen)?.value, currency: unit))
        }
        Pair(key: "本期外部资金净流入", value: reader.display(account.flowFen?.value))
    }

    @ViewBuilder private func positionRows(_ account: Portfolio.Account) -> some View {
        let rows = filtered(account)
        if rows.isEmpty { Notice(text: "该范围没有持仓明细。") }
        ForEach(rows) { row in
            Divider()
            NavigationLink {
                SecurityEvidence(position: row, account: account, portfolio: portfolio)
            } label: {
                Tappable {
                    HStack {
                        Text(row.title).font(.headline)
                        Spacer()
                        if section == 0 {
                            Text(reader.display((native ? row.marketMinor : row.marketFen)?.value, currency: native ? row.currency : "CNY"))
                                .monospacedDigit()
                        }
                    }
                    Text("\(row.exchange) · \(row.symbol) · \(row.shareClass) · \(row.currency)")
                        .font(.footnote).readingSecondary()
                    if section == 2 {
                        Text(reader.desk?.hidden == true ? "已遮罩" : row.review ?? "尚无复核意见")
                            .font(.subheadline)
                    }
                }
            }.buttonStyle(.plain).accessibilityIdentifier("position." + row.securityId)
        }
    }
}

private struct SecurityEvidence: View {
    @EnvironmentObject private var reader: Reader
    let position: Portfolio.Holding
    let account: Portfolio.Account
    let portfolio: Portfolio

    var body: some View {
        let hidden = reader.desk?.hidden ?? true
        Page {
            Heading(title: position.symbol, detail: position.exchange + " · " + position.shareClass)
            Pair(key: "账户", value: account.name)
            Pair(key: "原始代码", value: position.rawSymbol ?? position.symbol)
            Pair(key: "数量", value: hidden ? "••••" : position.quantity)
            Pair(key: "价格 · " + position.currency, value: hidden ? "••••" : position.price ?? "待核对")
            Pair(key: "原币成本", value: reader.display(position.costMinor?.value, currency: position.currency))
            Pair(key: "原币市值", value: reader.display(position.marketMinor?.value, currency: position.currency))
            Pair(key: "折合人民币", value: reader.display(position.marketFen?.value))
            Pair(key: "行情时间", value: Display.timestamp(position.valuedAt))
            if position.shareClass == "ADR" {
                Pair(key: "每份对应普通股数", value: position.adrRatio ?? "未知，不计算等价股数")
            }
            NavigationLink("查看冻结的汇率和来源") { Rates(portfolio: portfolio) }
            Heading(title: "研究与估值", detail: "v" + portfolio.researchVersion)
            if hidden { Notice(text: "显示金额后可查看估值与复核依据。") }
            else {
                Pair(key: "证券", value: position.securityId)
                Pair(key: "公司", value: position.issuerId ?? "尚未关联")
                Pair(key: "估值", value: position.valuation ?? "暂无适用模型")
                Pair(key: "复核", value: position.review ?? "待核对")
                Pair(key: "来源", value: position.evidence ?? "待补充")
                if let company = position.researchCompanyId { Pair(key: "研究档案", value: company) }
                if let key = position.researchSecurityId { Pair(key: "研究证券", value: key) }
                if let date = position.researchAt { Pair(key: "研究时点", value: Display.timestamp(date)) }
                if let judgments = position.judgments, !judgments.isEmpty {
                    Heading(title: "判断记录")
                    ForEach(Array(judgments.enumerated()), id: \.offset) { _, judgment in
                        VStack(alignment: .leading) {
                            Text(judgment.headline).font(.headline)
                            Pair(key: Display.label(judgment.status), value: "v" + judgment.version)
                            Pair(key: "引用", value: judgment.source)
                        }.modifier(Panel())
                    }
                } else { Notice(text: "本次快照未提供已确认的判断记录。") }
                if let company = position.issuerId {
                    let related = portfolio.accounts.flatMap(\.positions)
                        .filter { $0.issuerId == company && $0.id != position.id }
                    if !related.isEmpty {
                        Heading(title: "同公司其他证券")
                        ForEach(Array(related.enumerated()), id: \.offset) { _, other in
                            Pair(key: other.exchange + " · " + other.shareClass, value: other.symbol)
                        }
                    }
                }
            }
        }.navigationTitle(position.title).inlineTitle()
    }
}

private struct Rates: View {
    @EnvironmentObject private var reader: Reader
    let portfolio: Portfolio
    var body: some View {
        Page {
            Pair(key: "报告截止", value: Display.timestamp(portfolio.asOf))
            Pair(key: "可知时间", value: Display.timestamp(portfolio.knownAt))
            Pair(key: "报表日期", value: portfolio.statementDate)
            Text("时间按北京时间显示。汇率采用每单位原币折合的人民币金额。").font(.footnote).readingSecondary()
            ForEach(portfolio.fx, id: \.from) { rate in
                VStack(alignment: .leading) {
                    Heading(title: rate.from + " → " + rate.to, detail: rate.rate)
                    Pair(key: "时点", value: Display.timestamp(rate.at))
                    Pair(key: "来源", value: rate.source)
                    Pair(key: "版本", value: rate.version)
                }.modifier(Panel())
            }
            if reader.desk?.hidden == false {
                Pair(key: "生产者", value: portfolio.producer)
                Pair(key: "范围", value: portfolio.scope)
                Pair(key: "投资快照", value: portfolio.snapshotId)
                Pair(key: "证据", value: portfolio.evidence)
            }
        }.navigationTitle("估值来源").inlineTitle()
    }
}
