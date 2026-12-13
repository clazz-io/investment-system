import SwiftUI

private enum Palette {
    static let text = Color(white: 0.972)
    static let muted = Color(white: 0.675)
    static let rule = Color(white: 0.205)
    static let mint = Color(red: 0.61, green: 0.86, blue: 0.78)
    static let gain = Color(red: 0.17, green: 0.74, blue: 0.36)
    static let loss = Color(red: 0.93, green: 0.25, blue: 0.24)
    static let sectors = [
        Color(red: 0.259, green: 0.489, blue: 0.463),
        Color(red: 0.532, green: 0.638, blue: 0.754),
        Color(red: 0.767, green: 0.652, blue: 0.443),
        Color(red: 0.705, green: 0.723, blue: 0.748),
    ]
}

struct OverviewPage<Content: View>: View {
    @ViewBuilder let content: Content
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 15) { content }
                .padding(.horizontal, 18).padding(.top, 10).padding(.bottom, 16)
                .frame(maxWidth: 620).frame(maxWidth: .infinity)
        }.foregroundStyle(Palette.text).background(Color.canvas(.dark).ignoresSafeArea())
    }
}

struct OverviewHeader: View {
    @EnvironmentObject private var reader: Reader
    let desk: Desk
    var body: some View {
        HStack(spacing: 6) {
            Button { reader.presented = true } label: {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("WEALTH OS").font(.system(size: 14)).foregroundStyle(Palette.muted)
                        if desk.mode == .demo || desk.wealth?.demo == true || desk.finance?.synthetic == true {
                            Text("演示").font(.caption2).foregroundStyle(Palette.mint)
                                .padding(.horizontal, 5).padding(.vertical, 1)
                                .background(Palette.mint.opacity(0.1), in: RoundedRectangle(cornerRadius: 4))
                        }
                    }
                    Text("财富总览").font(.system(.title2).weight(.semibold))
                }.contentShape(Rectangle())
            }.buttonStyle(.plain)
                .accessibilityHint("打开资料与账户").accessibilityIdentifier("today.account")
            Spacer()
            if desk.hasFinances || desk.investment?.data.includesBalances == true {
                Button { reader.perform { try reader.conceal(!desk.hidden) } } label: {
                    Image(systemName: desk.hidden ? "eye.slash" : "eye")
                        .font(.system(size: 18, weight: .medium)).foregroundStyle(Palette.muted)
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).offset(x: 11)
                    .accessibilityLabel(desk.hidden ? "显示金额" : "隐藏金额")
                    .accessibilityIdentifier("amounts")
            }
        }
    }
}

// Never round source amounts for arithmetic. Only the compact cards use the 万 unit.
enum OverviewNumber {
    static func text(_ value: Decimal?, hidden: Bool, signed: Bool = false,
                     compact: Bool = false, cents: Bool = false) -> String {
        if hidden { return "••••" }
        guard let value else { return "待核对" }
        let sign = value < 0 ? "−" : signed && value > 0 ? "+" : ""
        // One hundred yuan is one hundredth of a 万.
        let wan = compact && abs(value) >= 100_000
        var amount = abs(value)
        if wan {
            var fraction = amount / 10_000
            NSDecimalRound(&amount, &fraction, 0, .bankers)
        }
        var digits = Fen.display(amount, hidden: false).replacingOccurrences(of: "¥", with: "")
        if (cents || wan) && !digits.contains(".") { digits += ".00" }
        return sign + (cents ? "¥" : "") + digits + (wan ? " 万" : "")
    }

    static func share(_ value: Decimal?, total: Decimal?, hidden: Bool) -> String {
        guard !hidden else { return "••" }
        guard let value, let total, value >= 0, total > 0 else { return "—" }
        var ratio = value * 100 / total
        var rounded = Decimal.zero
        NSDecimalRound(&rounded, &ratio, 1, .bankers)
        if value > 0 && rounded == 0 { return "<0.1%" }
        return NSDecimalNumber(decimal: rounded).stringValue + "%"
    }
}

struct Dashboard: View {
    let desk: Desk
    let ledger: WealthLedger
    @EnvironmentObject private var reader: Reader
    @Environment(\.dynamicTypeSize) private var type
    private var snapshot: WealthSnapshot? { desk.wealth }
    private var net: Decimal? { snapshot == nil ? ledger.amount(.net) : snapshot?.netFen?.value }
    private var debt: Decimal? { snapshot == nil ? ledger.amount(.debt) : snapshot?.debtFen?.value }
    private var assets: Decimal? {
        if let snapshot { return snapshot.assetsFen?.value }
        guard let net, let debt else { return nil }
        return net + debt
    }
    private var surplus: Decimal? {
        if let attribution = snapshot?.attribution { return attribution.surplusFen?.value }
        return ledger.amount(.surplus)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            NavigationLink {
                if let snapshot { ProjectionProof(snapshot: snapshot) }
                else { Evidence(ledger: ledger, detail: .metric(.net)) }
            } label: {
                NetCard(hidden: desk.hidden, net: net, snapshot: snapshot, fallbackDate: ledger.report.to)
            }.buttonStyle(.plain).accessibilityIdentifier("ledger.net")
            let layout = [GridItem(.flexible(), spacing: 10)]
            LazyVGrid(columns: type.isAccessibilitySize ? layout : layout + layout, spacing: 10) {
                NavigationLink {
                    if let snapshot { ProjectionProof(snapshot: snapshot) }
                    else { LedgerAccounts(ledger: ledger).inlineTitle() }
                } label: { tile("总资产", assets) }
                NavigationLink {
                    if let snapshot { ProjectionProof(snapshot: snapshot) }
                    else { Evidence(ledger: ledger, detail: .metric(.debt)) }
                } label: { tile("总负债", debt) }
                NavigationLink {
                    Evidence(ledger: ledger, detail: .metric(.surplus))
                } label: { tile("本月家庭结余", surplus, signed: true) }
                NavigationLink {
                    if let snapshot { AttributionProof(snapshot: snapshot) }
                    else { LedgerAccounts(ledger: ledger).inlineTitle() }
                } label: { tile("本月投资收益", snapshot?.attribution?.profitFen?.value, signed: true) }
            }.buttonStyle(.plain).padding(.top, 14)
            if let snapshot {
                NavigationLink {
                    DistributionProof(snapshot: snapshot)
                } label: {
                    Distribution(snapshot: snapshot, hidden: desk.hidden)
                }.buttonStyle(.plain).accessibilityIdentifier("overview.distribution")
                Divider().overlay(Palette.rule).padding(.vertical, 25)
                AttributionSection(snapshot: snapshot, hidden: desk.hidden, ledger: ledger)
                if !snapshot.gaps.isEmpty { Limits(values: snapshot.gaps) }
                HStack {
                    Text("数据日期 " + (snapshot.investment?.statementDate ?? ledger.report.to))
                        .font(.footnote).foregroundStyle(Palette.muted)
                    Spacer()
                    Text("v" + snapshot.version).font(.footnote).foregroundStyle(Palette.muted)
                }.padding(.top, 12)
                if reader.connection != nil {
                    SyncIndicator().padding(.top, 12)
                }
            } else {
                Text("账面数据 · " + ledger.report.to + " · v" + ledger.report.version)
                    .font(.footnote).foregroundStyle(Palette.muted).padding(.top, 16)
                Notice(text: "离线账本缺少跨市场估值和资金流证据。").padding(.top, 10)
                NavigationLink {
                    LedgerSpending(ledger: ledger).inlineTitle()
                } label: { Tappable { Text("本期收支").font(.headline) } }.buttonStyle(.plain)
                ForEach([Metric.income, .consumption, .fees, .cashFlow], id: \.self) { metric in
                    AmountLink(ledger: ledger, detail: .metric(metric))
                }
                NavigationLink("查看账面账户") { LedgerAccounts(ledger: ledger) }.padding(.vertical, 12)
                NavigationLink("全部流水") { LedgerJournal(ledger: ledger) }
            }
        }
    }

    private func tile(_ title: String, _ value: Decimal?, signed: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title).font(.subheadline).foregroundStyle(Palette.muted)
            Text(OverviewNumber.text(value, hidden: desk.hidden, signed: signed, compact: true))
                .font(.system(.title2).weight(.semibold)).monospacedDigit().minimumScaleFactor(0.53).lineLimit(1)
        }.padding(.horizontal, 13).padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: 77, alignment: .leading)
            .overlay { RoundedRectangle(cornerRadius: 9).stroke(Palette.rule, lineWidth: 1) }
            .contentShape(Rectangle())
    }
}

private struct NetCard: View {
    let hidden: Bool
    let net: Decimal?
    let snapshot: WealthSnapshot?
    let fallbackDate: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(snapshot?.investment == nil ? "账面净资产 · CNY" : "综合净资产 · CNY")
                .font(.subheadline).foregroundStyle(Palette.mint.opacity(0.69))
            Text(OverviewNumber.text(net, hidden: hidden, cents: true))
                .font(.system(.largeTitle).weight(.semibold))
                .monospacedDigit().minimumScaleFactor(0.45).lineLimit(1)
            if let snapshot {
                Text("本月净资产变化 " + OverviewNumber.text(snapshot.attribution?.changeFen?.value,
                                                       hidden: hidden, signed: true))
                    .font(.callout).foregroundStyle(Palette.mint)
                if !hidden {
                    let points = snapshot.history.sorted { (UInt64($0.version) ?? 0) < (UInt64($1.version) ?? 0) }
                    let values = points.map(\.netFen?.value)
                    if values.compactMap({ $0 }).count > 1 {
                        NetArea(values: values).frame(height: 88)
                    } else {
                        Text("等待更多已核验的净值记录").font(.footnote).foregroundStyle(Palette.muted)
                    }
                }
            } else {
                Text("截至 " + fallbackDate).font(.callout).foregroundStyle(Palette.mint)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
            .padding(18).background(Color.hero, in: RoundedRectangle(cornerRadius: 18))
            .contentShape(Rectangle())
    }
}

private struct NetArea: View {
    let values: [Decimal?]

    var body: some View {
        Canvas { canvas, size in
            let observed = values.compactMap { $0 }
            guard values.count > 1, let low = observed.min(), let high = observed.max() else { return }
            var line = Path()
            var start: CGPoint?
            func flush() {
                guard let start, let last = line.currentPoint else { return }
                var area = line
                area.addLine(to: CGPoint(x: last.x, y: size.height))
                area.addLine(to: CGPoint(x: start.x, y: size.height))
                area.closeSubpath()
                canvas.fill(area, with: .color(Palette.mint.opacity(0.075)))
                if start == last {
                    let dot = CGRect(x: start.x-2, y: start.y-2, width: 4, height: 4)
                    canvas.fill(Path(ellipseIn: dot), with: .color(Palette.mint))
                } else {
                    canvas.stroke(line, with: .color(Palette.mint),
                                  style: StrokeStyle(lineWidth: 2.5, lineCap: .round, lineJoin: .round))
                }
            }
            for (i, value) in values.enumerated() {
                guard let value else { flush(); line = Path(); start = nil; continue }
                // Lossy conversion is restricted to screen coordinates.
                let fraction = high == low ? 0.5 : NSDecimalNumber(decimal: (value - low) / (high - low)).doubleValue
                let point = CGPoint(x: CGFloat(i) / CGFloat(values.count - 1) * size.width,
                                    y: (1 - fraction) * (size.height - 14) + 3)
                if start == nil { line.move(to: point); start = point }
                else { line.addLine(to: point) }
            }
            flush()
        }.accessibilityHidden(true)
    }
}

private struct Distribution: View {
    let snapshot: WealthSnapshot
    let hidden: Bool
    @Environment(\.dynamicTypeSize) private var type
    private let labels = ["A 股", "港股", "美股", "其他现金及资产"]
    var body: some View {
        let amounts = snapshot.allocation?.amounts ?? Array<Decimal?>(repeating: nil, count: 4)
        let total = snapshot.assetsFen?.value
        let layout = type.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 21))
        VStack(alignment: .leading, spacing: 21) {
            Text("全球资产分布").font(.headline)
            layout {
                donut(amounts, total: total)
                    .frame(width: 113, height: 113)
                VStack(alignment: .leading, spacing: 11) {
                    ForEach(labels.indices, id: \.self) { i in
                        HStack(spacing: 8) {
                            Circle().fill(Palette.sectors[i]).frame(width: 9, height: 9)
                            Text(labels[i]).lineLimit(1).minimumScaleFactor(0.7)
                            Spacer(minLength: 1)
                            Text(OverviewNumber.share(amounts[i], total: total, hidden: hidden))
                                .monospacedDigit()
                        }.font(.callout)
                    }
                }
            }
        }.padding(.top, 18).frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
    }

    private func donut(_ amounts: [Decimal?], total: Decimal?) -> some View {
        ZStack {
            Circle().strokeBorder(Palette.rule, lineWidth: 18)
            if !hidden, let total, total > 0, amounts.allSatisfy({ ($0 ?? -1) >= 0 }) {
                Canvas { canvas, size in
                    let center = CGPoint(x: size.width/2, y: size.height/2)
                    var fraction = Decimal.zero
                    for (i, value) in amounts.enumerated() {
                        guard let value, value > 0 else { continue }
                        let start = NSDecimalNumber(decimal: fraction / total).doubleValue
                        fraction += value
                        let end = NSDecimalNumber(decimal: fraction / total).doubleValue
                        var arc = Path()
                        arc.addArc(center: center, radius: size.width/2 - 9,
                                   startAngle: .degrees(-110 + start * 360),
                                   endAngle: .degrees(-110 + end * 360), clockwise: false)
                        canvas.stroke(arc, with: .color(Palette.sectors[i]), lineWidth: 18)
                    }
                }
            }
            VStack(spacing: 2) {
                Text("总资产").font(.caption2).foregroundStyle(Palette.muted)
                Text(OverviewNumber.text(total, hidden: hidden, compact: true)
                    .replacingOccurrences(of: ".00 万", with: "万").replacingOccurrences(of: " 万", with: "万"))
                    .font(.subheadline).lineLimit(1).minimumScaleFactor(0.55)
            }.frame(maxWidth: 70)
        }
    }
}

private struct DistributionProof: View {
    @EnvironmentObject private var reader: Reader
    let snapshot: WealthSnapshot
    var body: some View {
        Page {
            if let split = snapshot.allocation {
                let names = ["A 股", "港股", "美股", "其他现金及资产"]
                ForEach(names.indices, id: \.self) { i in
                    Pair(key: names[i], value: reader.display(split.amounts[i]))
                }
                Divider()
                Pair(key: "总资产", value: reader.display(snapshot.assetsFen?.value))
            }
            Notice(text: "证券按交易所归属，偿债前列示。券商现金与家庭资产单独列入其他。")
            Limits(values: snapshot.gaps)
            if let portfolio = snapshot.investment {
                NavigationLink("按市场核对证券与币种") { PortfolioView(portfolio: portfolio) }
            }
            NavigationLink("核对账面余额和抵销范围") { ProjectionProof(snapshot: snapshot) }
        }.navigationTitle("全球资产分布").inlineTitle()
    }
}

private struct AttributionSection: View {
    let snapshot: WealthSnapshot
    let hidden: Bool
    let ledger: WealthLedger
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("本月净资产变化归因").font(.headline).padding(.bottom, 10)
            let a = snapshot.attribution
            NavigationLink {
                Evidence(ledger: ledger, detail: .metric(.surplus))
            } label: {
                row("家庭收入结余", snapshot.attribution == nil ? ledger.amount(.surplus) : a?.surplusFen?.value)
            }.buttonStyle(.plain)
            NavigationLink {
                AttributionProof(snapshot: snapshot)
            } label: {
                VStack(spacing: 0) {
                    row("A 股投资损益", a?.cnFen?.value)
                    row("港股投资损益", a?.hkFen?.value)
                    row("美股投资损益", a?.usFen?.value)
                    row("汇率变化", a?.fxFen?.value)
                    if let other = a?.otherFen?.value, other != 0 { row("其他调整", other) }
                }
            }.buttonStyle(.plain).accessibilityIdentifier("overview.attribution")
        }
    }
    private func row(_ label: String, _ amount: Decimal?) -> some View {
        let show = hidden ? nil : amount
        let tone = show.map { $0 > 0 ? Palette.gain : ($0 < 0 ? Palette.loss : Palette.text) } ?? Palette.muted
        return HStack {
            Text(label).font(.callout)
            Spacer(minLength: 6)
            Text(OverviewNumber.text(amount, hidden: hidden, signed: true))
                .font(.body.weight(.medium)).monospacedDigit().foregroundStyle(tone)
                .minimumScaleFactor(0.55).lineLimit(1)
        }.frame(minHeight: 43).contentShape(Rectangle())
    }
}

private struct AttributionProof: View {
    @EnvironmentObject private var reader: Reader
    let snapshot: WealthSnapshot
    var body: some View {
        Page {
            if let a = snapshot.attribution {
                Heading(title: a.month, detail: "财富 v" + snapshot.version)
                Pair(key: "净资产变化", value: reader.display(a.changeFen?.value))
                Pair(key: "家庭结余", value: reader.display(a.surplusFen?.value))
                Pair(key: "投资损益", value: reader.display(a.profitFen?.value))
                Pair(key: "汇率贡献", value: reader.display(a.fxFen?.value))
                Pair(key: "其他调整", value: reader.display(a.otherFen?.value))
            }
            Notice(text: "投资损益剔除外部资金净流入与汇率影响。缺少资金流、期初或市场资料的项目保留待核对状态。")
            Limits(values: snapshot.gaps)
            if let portfolio = snapshot.investment {
                NavigationLink("查看持仓、现金和冻结汇率") { PortfolioView(portfolio: portfolio) }
            }
            NavigationLink("对照历史净值与外部净流入") { CloseTrend(snapshot: snapshot) }
            NavigationLink("追溯到本月流水") { LedgerJournal(ledger: snapshot.ledger) }
        }.navigationTitle("变化归因").inlineTitle()
    }
}

struct OverviewTabs: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.dynamicTypeSize) private var type
    let queue: Int
    var body: some View {
        VStack(spacing: 0) {
            Divider().overlay(Palette.rule)
            HStack(spacing: 0) {
                ForEach(Destination.allCases.indices, id: \.self) { index in
                    let section = Destination.allCases[index]
                    let selected = index == reader.active
                    Button { reader.active = index } label: {
                        VStack(spacing: 6) {
                            TabGlyph(section: section)
                                .stroke(selected ? Palette.mint : Palette.text,
                                        style: StrokeStyle(lineWidth: 1.9, lineCap: .round, lineJoin: .round))
                                .frame(width: 21, height: 21)
                                .overlay(alignment: .topTrailing) {
                                    if section == .investing && queue > 0 {
                                        Circle().fill(.orange).frame(width: 7, height: 7).offset(x: 5)
                                    }
                                }
                            if !type.isAccessibilitySize {
                                Text(section.rawValue).font(.caption).foregroundStyle(selected ? Palette.mint : Palette.muted)
                            }
                        }.frame(width: 44, height: 60).contentShape(Rectangle())
                    }.buttonStyle(.plain).accessibilityLabel(section.rawValue)
                        .accessibilityIdentifier("tab." + section.rawValue)
                        .accessibilityAddTraits(selected ? .isSelected : [])
                    if index != Destination.allCases.count - 1 { Spacer(minLength: 0) }
                }
            }.padding(.top, 7)
        }.frame(maxWidth: 584).padding(.horizontal, 18).frame(maxWidth: .infinity)
            .background(Color.canvas(.dark).ignoresSafeArea())
    }
}

private struct TabGlyph: Shape {
    let section: Destination
    func path(in rect: CGRect) -> Path {
        var p = Path()
        func line(_ x: CGFloat, _ y: CGFloat) { p.addLine(to: CGPoint(x: x, y: y)) }
        func start(_ x: CGFloat, _ y: CGFloat) { p.move(to: CGPoint(x: x, y: y)) }
        func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ r: CGFloat) {
            p.addRoundedRect(in: CGRect(x: x, y: y, width: w, height: h), cornerSize: CGSize(width: r, height: r))
        }
        switch section {
        case .overview:
            box(2, 2, 8, 12, 1.5); box(2, 18, 8, 4, 1.2)
            box(14, 2, 8, 4, 1.2); box(14, 10, 8, 12, 1.5)
        case .finance:
            box(2, 5, 19, 16, 2.4)
            start(2, 8); line(2, 5); p.addQuadCurve(to: CGPoint(x: 5, y: 2), control: CGPoint(x: 2, y: 2))
            line(17, 2); line(17, 5)
            box(15, 11, 7, 5, 1.4)
        case .investing:
            start(2, 14); line(9, 7); line(13, 10); line(22, 2)
            for (i, height) in [4, 7, 9, 7, 13].enumerated() {
                let x = CGFloat(4 + 4*i)
                start(x, 22); line(x, CGFloat(22-height))
            }
        case .plan:
            start(12, 2); line(21, 6); line(21, 12)
            p.addQuadCurve(to: CGPoint(x: 12,y: 22), control: CGPoint(x: 21,y: 20))
            p.addQuadCurve(to: CGPoint(x: 3,y: 12), control: CGPoint(x: 3,y: 20))
            line(3, 6); p.closeSubpath()
            start(8, 12); line(11, 15); line(16, 9)
        case .ai:
            start(10, 3)
            for end in [CGPoint(x: 19,y: 13), CGPoint(x: 10,y: 22), CGPoint(x: 1,y: 13), CGPoint(x: 10,y: 3)] {
                p.addQuadCurve(to: end, control: CGPoint(x: 10,y: 13))
            }
            p.addEllipse(in: CGRect(x: 17, y: 2, width: 5, height: 5))
        }
        return p.applying(CGAffineTransform(scaleX: rect.width/24, y: rect.height/24))
    }
}
