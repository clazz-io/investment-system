import SwiftUI

extension View {
    @ViewBuilder func inlineTitle() -> some View {
        #if os(iOS)
            self.navigationBarTitleDisplayMode(.inline).toolbar(.visible, for: .navigationBar)
        #else
            self
        #endif
    }
}

private struct SectionLink: View {
    let title: String
    var detail = ""
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(title).font(.title3.bold())
            Spacer(minLength: 4)
            if !detail.isEmpty { Text(detail).font(.subheadline.monospacedDigit()).readingSecondary() }
            Image(systemName: "chevron.right").font(.caption.weight(.semibold)).readingSecondary()
        }.frame(minHeight: 44).contentShape(Rectangle())
    }
}

struct Today: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.colorScheme) private var mode
    let desk: Desk
    var body: some View {
        Page(feature: true) {
            HStack(spacing: 10) {
                Text("WealthOS").font(.system(.title, design: .rounded).bold()).accessibilityAddTraits(
                    .isHeader)
                Text(desk.name).font(.footnote).readingSecondary()
                Spacer()
                if desk.hasFinances || desk.investment?.data.includesBalances == true {
                    Button {
                        reader.perform { try reader.conceal(!desk.hidden) }
                    } label: {
                        Image(systemName: desk.hidden ? "eye.slash" : "eye").font(.body.weight(.medium))
                            .frame(width: 44, height: 44).contentShape(Circle())
                    }.buttonStyle(.plain).floatingGlass(Circle(), active: true)
                        .accessibilityLabel(desk.hidden ? "显示金额" : "隐藏金额").accessibilityIdentifier("amounts")
                }
                Button {
                    reader.presented = true
                } label: {
                    Image(systemName: "slider.horizontal.3").font(.body.weight(.medium)).frame(
                        width: 44, height: 44
                    ).contentShape(Circle())
                }.buttonStyle(.plain).floatingGlass(Circle(), active: true)
                    .accessibilityLabel("资料与账户").accessibilityIdentifier("today.account")
            }
            if let ledger = desk.ledger {
                if reader.syncState == .current || reader.syncState == .checking { SyncIndicator() }
                LedgerSummary(ledger: ledger)
            }
            if let f = desk.finance {
                NetWorth(f: f, hidden: desk.hidden)
                VStack(alignment: .leading, spacing: 10) {
                    Button {
                        reader.active = desk.tabs.firstIndex(of: .spending) ?? 0
                    } label: {
                        SectionLink(
                            title: f.monthLabel + "收支",
                            detail: (f.status == "closed" ? "结余 " : f.statusLabel + " · 结余 ")
                                + Finance.yuan(f.surplus, hidden: desk.hidden))
                    }.buttonStyle(.plain).accessibilityIdentifier("to.spending")
                    FlowBars(f: f, hidden: desk.hidden)
                }
                Divider()
                NavigationLink {
                    Reserves(finance: f)
                } label: {
                    ReserveLine(f: f, hidden: desk.hidden)
                }.buttonStyle(.plain).accessibilityIdentifier("to.reserve")
                Divider()
            }
            if let reading = desk.investment {
                Investing(reading: reading, standalone: !desk.hasFinances)
            } else if reader.connection == nil {
                Button {
                    reader.presented = true
                } label: {
                    SectionLink(title: "投资研究", detail: "打开投资资料")
                }.buttonStyle(.plain)
                Text("投资资料可与账本或月报同时打开，持仓市值不会重复计入净资产。").font(.footnote).readingSecondary()
            }
        }
        #if os(iOS)
            .toolbar(.hidden, for: .navigationBar)
        #endif
    }
}

private struct NetWorth: View {
    @Environment(\.dynamicTypeSize) private var type
    @Environment(\.colorScheme) private var mode
    let f: Finance
    let hidden: Bool
    @ScaledMetric(relativeTo: .largeTitle) private var figure: CGFloat = 44
    var body: some View {
        NavigationLink {
            BalanceSheet(finance: f).inlineTitle()
        } label: {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 7) {
                    Text("净资产").font(.headline)
                    Text(f.dateLabel).font(.footnote.monospacedDigit()).readingSecondary()
                    Image(systemName: "chevron.right").font(.caption.weight(.semibold)).readingSecondary()
                }
                Text(Finance.yuan(f.net, hidden: hidden)).font(
                    .system(size: figure, weight: .semibold, design: .rounded)
                ).tracking(-1)
                    .monospacedDigit().minimumScaleFactor(0.55).lineLimit(1).accessibilityIdentifier("net")
                if let change = f.netChange {
                    Text(f.monthLabel + "变动   " + Finance.yuan(change, hidden: hidden, sign: true))
                        .font(.subheadline.weight(.medium).monospacedDigit()).foregroundStyle(
                            Color.accent(mode))
                } else {
                    Text(f.net == nil ? "账单或证券余额待核对" : "缺少上月末净资产").font(.subheadline).foregroundStyle(
                        Color.warning(mode))
                }
                let layout =
                    type.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 10))
                    : AnyLayout(HStackLayout(alignment: .center, spacing: 18))
                layout {
                    total("总资产", f.assets)
                    if type.isAccessibilitySize { Divider() } else { Divider().frame(height: 34) }
                    total("负债", f.debt)
                }.padding(.horizontal, 18).padding(.vertical, 14).floatingGlass(
                    RoundedRectangle(cornerRadius: 22, style: .continuous), active: true
                ).padding(.top, 9)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("to.assets")
    }
    private func total(_ label: String, _ amount: Int64?) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).font(.footnote).readingSecondary()
            Text(Finance.yuan(amount, hidden: hidden)).font(
                .system(.title3, design: .rounded).weight(.semibold)
            ).monospacedDigit()
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct FlowBars: View {
    @Environment(\.colorScheme) private var mode
    let f: Finance
    let hidden: Bool
    var body: some View {
        Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 14) {
            line("收入", f.income, Color.accent(mode))
            line("支出", f.expense, mode == .dark ? Color.teal : Color(red: 0.1, green: 0.55, blue: 0.58))
        }.padding(.bottom, 6)
    }
    private func line(_ label: String, _ amount: Int64, _ color: Color) -> some View {
        GridRow {
            Text(label).font(.subheadline).readingSecondary().fixedSize()
            GeometryReader { proxy in
                let maxValue = max(f.income.magnitude, f.expense.magnitude, 1)
                Capsule().fill(Color.muted(mode).opacity(0.12))
                    .overlay(alignment: .leading) {
                        if !hidden && amount > 0 {
                            Capsule().fill(color).frame(
                                width: proxy.size.width * Double(amount) / Double(maxValue))
                        }
                    }
            }.frame(height: 8).accessibilityHidden(true)
            Text(Finance.yuan(amount, hidden: hidden)).font(.subheadline.weight(.medium).monospacedDigit())
                .gridColumnAlignment(.trailing)
        }.accessibilityElement(children: .combine)
    }
}

private struct ReserveLine: View {
    @Environment(\.colorScheme) private var mode
    let f: Finance
    let hidden: Bool
    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: "shield.lefthalf.filled").font(.title2).foregroundStyle(Color.accent(mode))
                .frame(width: 42, height: 42).background(Color.accent(mode).opacity(0.08), in: Circle())
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 7) {
                Text("备用金").font(.headline)
                if let payment = f.payments.first {
                    let date = payment.due.dropFirst(5).replacingOccurrences(of: "-", with: "/")
                    Text(date + " 待付  " + Finance.yuan(payment.amount, hidden: hidden)).font(
                        .footnote.monospacedDigit()
                    ).readingSecondary()
                } else {
                    Text("已扣除预留款").font(.footnote).readingSecondary()
                }
            }
            Spacer(minLength: 0)
            Text(hidden ? "••••" : f.months.map { $0 + " 个月" } ?? "待核对").font(.headline.monospacedDigit())
            Image(systemName: "chevron.right").font(.caption.bold()).readingSecondary()
        }.frame(minHeight: 56).contentShape(Rectangle()).accessibilityElement(children: .combine)
    }
}

private struct Investing: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.colorScheme) private var mode
    let reading: Reading
    let standalone: Bool
    var body: some View {
        let model = reading.data
        let companies = model.issuers
        let items = model.decisions
        VStack(alignment: .leading, spacing: 10) {
            Button {
                reader.active = reader.desk?.tabs.firstIndex(of: .review) ?? 0
            } label: {
                SectionLink(title: "投资复核", detail: items.isEmpty ? "查看记录" : "\(items.count) 家待复核")
            }.buttonStyle(.plain)
            if let first = items.first {
                NavigationLink {
                    CompanyDetail(company: first)
                } label: {
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 7) {
                            Text(first.name).font(.subheadline).readingSecondary()
                            Text(first.heading).font(standalone ? .title.bold() : .title3.bold()).fixedSize(
                                horizontal: false, vertical: true)
                            Text(first.impact).font(.subheadline).readingSecondary()
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "arrow.up.right").font(.body.weight(.medium)).foregroundStyle(
                            Color.accent(mode)
                        )
                        .frame(width: 44, height: 44).floatingGlass(Circle())
                    }.contentShape(Rectangle()).multilineTextAlignment(.leading)
                }.buttonStyle(.plain).accessibilityIdentifier("today.change")
            } else {
                Text(model.state == "unknown" ? "持仓暂时无法确认" : model.state == "empty" ? "持仓日当天为空仓" : "没有待复核的公司")
                    .font(.headline)
            }
            if standalone {
                Scope(reading: reading).padding(.top, 4)
            } else {
                VStack(alignment: .leading, spacing: 5) {
                    Text(
                        "研究  " + String(Display.timestamp(model.asOf).prefix(10)) + "     持仓  "
                            + (model.snapshotDate ?? "未知").replacingOccurrences(of: "-", with: "."))
                    if model.stale { Text("持仓记录已过期").foregroundStyle(Color.warning(mode)) }
                }.font(.footnote.monospacedDigit()).readingSecondary().padding(.top, 4)
            }
        }
        if standalone {
            Divider()
            Button {
                reader.active = reader.desk?.tabs.firstIndex(of: .positions) ?? 0
            } label: {
                SectionLink(title: "账户持仓", detail: model.coverage.known.map { "共 \($0) 只" } ?? "待确认")
            }.buttonStyle(.plain)
            VStack(spacing: 0) {
                ForEach(Array(model.positions.prefix(3).enumerated()), id: \.offset) { i, row in
                    if i > 0 { Divider() }
                    NavigationLink {
                        if let c = companies.first(where: { $0.id == model.groupID(row) }) {
                            CompanyDetail(company: c, selected: row, section: 1)
                        } else {
                            IdentityGap(row: row, reading: reading)
                        }
                    } label: {
                        SecurityRow(row: row, balances: reading.visibleBalances)
                    }.buttonStyle(.plain)
                }
            }
            Button {
                reader.presented = true
            } label: {
                SectionLink(title: "个人财务", detail: "打开月报")
            }.buttonStyle(.plain)
        }
    }
}

private struct Statement: View {
    let title: String
    let amount: Int64?
    let finance: Finance
    let hidden: Bool
    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Text(finance.dateLabel + "   ·   " + finance.statusLabel).font(.footnote.monospacedDigit())
                .readingSecondary()
            Text(title).font(.headline)
            Text(Finance.yuan(amount, hidden: hidden)).font(
                .system(.largeTitle, design: .rounded).weight(.semibold)
            ).monospacedDigit()
        }.padding(.top, 6)
    }
}

struct BalanceSheet: View {
    @EnvironmentObject private var reader: Reader
    let finance: Finance
    var body: some View {
        let f = finance
        let hidden = reader.desk?.hidden ?? true
        Page {
            Statement(title: "净资产", amount: f.net, finance: f, hidden: hidden)
            if f.coverage != "complete" {
                Notice(
                    text: f.coverage == "partial" ? "账目或证券余额还没核对完整，暂时无法算出总净资产。" : "券商只提供了净值，资产和负债无法拆分。",
                    warning: true)
            }
            RowGroup {
                Pair(key: "总资产", value: Finance.yuan(f.assets, hidden: hidden))
                Divider()
                Pair(key: "总负债", value: Finance.yuan(f.debt, hidden: hidden))
            }
            Heading(title: "资产明细")
            RowGroup {
                Pair(key: "证券账户以外的净资产", value: Finance.yuan(f.localNet, hidden: hidden))
                Pair(key: "证券市值", value: Finance.yuan(f.securities, hidden: hidden))
                Pair(key: "券商现金", value: Finance.yuan(f.brokerCash, hidden: hidden))
                Pair(key: "券商负债", value: Finance.yuan(f.brokerDebt, hidden: hidden))
            }
            if let reading = reader.current {
                NavigationLink {
                    Positions(reading: reading)
                } label: {
                    SectionLink(title: "查看持仓", detail: reading.data.snapshotDate ?? "日期未知")
                }.buttonStyle(.plain).accessibilityIdentifier("assets.positions")
                Text(reading.data.snapshotDate == f.asOf ? "持仓来自单独导入的投资账户，未核对账户范围。" : "持仓日期与月报不同，不能用来核对这笔市值。")
                    .font(.footnote).readingSecondary()
            }
            Divider()
            Changes(f: f, hidden: hidden)
        }.navigationTitle("资产负债")
    }
}

private struct Changes: View {
    let f: Finance
    let hidden: Bool
    var body: some View {
        Heading(title: "净资产变动", detail: f.monthLabel)
        if f.netChange == nil {
            Text("需要月初和月末两份完整的资产记录。").readingSecondary()
        } else {
            RowGroup {
                change("收支结余", f.surplus)
                change("投资变动（不含转账）", f.investmentChange)
                if f.investmentIncome != 0 { change("直接收到的投资收入", f.investmentIncome) }
                if f.revaluation != 0 { change("其他资产重估", f.revaluation) }
                if f.opening != 0 { change("新增期初余额", f.opening) }
                if f.unexplained != 0 { change("待核对差额", f.unexplained) }
                Divider()
                change("净资产变化", f.netChange).bold()
            }
        }
    }
    private func change(_ key: String, _ amount: Int64?) -> some View {
        Pair(key: key, value: Finance.yuan(amount, hidden: hidden, sign: true))
    }
}

struct Spending: View {
    @EnvironmentObject private var reader: Reader
    let finance: Finance
    @Environment(\.colorScheme) private var mode
    var body: some View {
        let f = finance
        let hidden = reader.desk?.hidden ?? true
        Page {
            Statement(title: f.monthLabel + "结余", amount: f.surplus, finance: f, hidden: hidden)
            if !f.reconciled { Notice(text: "账单还没对完，只显示已入账的收支。", warning: true) }
            FlowBars(f: f, hidden: hidden)
            NavigationLink {
                CashChanges(f: f)
            } label: {
                HStack {
                    Text("结余去了哪里？").font(.headline)
                    Spacer()
                    Image(systemName: "arrow.up.right").accessibilityHidden(true)
                }.foregroundStyle(Color.accent(mode)).padding(.horizontal, 18).frame(minHeight: 54)
                    .contentShape(Capsule())
            }.buttonStyle(.plain).floatingGlass(Capsule(), active: true).accessibilityIdentifier("to.cash")
            Heading(title: "支出分类")
            if f.expenses.isEmpty { Text("没有已入账的支出").readingSecondary() }
            VStack(alignment: .leading, spacing: 0) {
                ForEach(f.expenses, id: \.label) { category in
                    HStack(spacing: 12) {
                        let icon =
                            ["住房": "house", "交通": "tram", "食品": "fork.knife", "医疗": "cross.case"][
                                category.label] ?? "tag"
                        Image(systemName: icon).frame(width: 32, height: 32).foregroundStyle(
                            Color.accent(mode)
                        )
                        .background(Color.accent(mode).opacity(0.08), in: Circle()).accessibilityHidden(true)
                        Pair(key: category.label, value: Finance.yuan(category.amount, hidden: hidden))
                    }.padding(.vertical, 3)
                    Divider()
                }
            }
            if !f.history.isEmpty {
                Heading(title: "已结月份")
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 16) {
                    GridRow {
                        Text("月份").frame(maxWidth: .infinity, alignment: .leading)
                        Text("支出").frame(maxWidth: .infinity, alignment: .trailing)
                        Text("结余").frame(maxWidth: .infinity, alignment: .trailing)
                    }.font(.footnote).readingSecondary()
                    ForEach(f.history, id: \.month) { month in
                        GridRow {
                            Text(month.month.replacingOccurrences(of: "-", with: "."))
                            Text(Finance.yuan(month.expense, hidden: hidden)).gridColumnAlignment(.trailing)
                            Text(Finance.yuan(month.surplus, hidden: hidden)).gridColumnAlignment(.trailing)
                        }.accessibilityElement(children: .combine)
                    }
                }.font(.subheadline.monospacedDigit()).frame(maxWidth: .infinity, alignment: .leading)
            }
        }.navigationTitle("收支")
    }
}

struct CashChanges: View {
    @EnvironmentObject private var reader: Reader
    let f: Finance
    var body: some View {
        let hidden = reader.desk?.hidden ?? true
        Page {
            Statement(title: f.monthLabel + "现金变动", amount: f.cashChange, finance: f, hidden: hidden)
            if !f.reconciled { Notice(text: "仅含已入账的收支，月报尚未对平。", warning: true) }
            RowGroup {
                Pair(key: "收支结余", value: Finance.yuan(f.surplus, hidden: hidden, sign: true))
                Pair(key: "银证转账对现金的影响", value: Finance.yuan(f.transferCash, hidden: hidden, sign: true))
                Pair(key: "负债变动对现金的影响", value: Finance.yuan(f.debtCash, hidden: hidden, sign: true))
                if f.otherCash != 0 {
                    Pair(key: "其他账户变动", value: Finance.yuan(f.otherCash, hidden: hidden, sign: true))
                }
                Divider()
                Pair(key: "现金变化", value: Finance.yuan(f.cashChange, hidden: hidden, sign: true)).bold()
            }
            Text("转入证券账户的钱仍是自己的资产，不算日常支出。").font(.subheadline).readingSecondary()
            Changes(f: f, hidden: hidden)
            NavigationLink {
                BalanceSheet(finance: f)
            } label: {
                SectionLink(title: "资产负债", detail: f.dateLabel)
            }.buttonStyle(.plain)
            NavigationLink {
                Reserves(finance: f)
            } label: {
                SectionLink(title: "备用金和待付款")
            }.buttonStyle(.plain)
        }.navigationTitle("结余去了哪里？").inlineTitle()
    }
}

struct Reserves: View {
    @EnvironmentObject private var reader: Reader
    let finance: Finance
    var body: some View {
        let f = finance
        let hidden = reader.desk?.hidden ?? true
        Page {
            Statement(title: "扣除预留款后", amount: f.available, finance: f, hidden: hidden)
            if let months = f.months {
                Text(hidden ? "可用月数已隐藏" : "按这三个月的开支，能用 \(months) 个月。").font(.headline)
            } else {
                Notice(text: f.safetyDescription, warning: true)
            }
            Text("假设没有新收入，按近三个已结月的必要支出和固定付款估算。").font(.subheadline).readingSecondary()
            RowGroup {
                Pair(key: "月均必要支出", value: Finance.yuan(f.monthly, hidden: hidden))
                Pair(key: "每月需用", value: Finance.yuan(f.burn, hidden: hidden))
                Divider()
                Pair(key: "预留款合计", value: Finance.yuan(f.reserved, hidden: hidden))
            }
            Heading(title: "预留的付款")
            if f.payments.isEmpty { Text("没有登记需要预留的付款。").readingSecondary() }
            ForEach(f.payments.indices, id: \.self) { i in
                let p = f.payments[i]
                Pair(
                    key: p.due + (p.due < f.asOf ? " · 已过期" : ""),
                    value: Finance.yuan(p.amount, hidden: hidden))
            }
            Text("只显示截至月报日的安排。之后是否付款，请以账单为准。").font(.footnote).readingSecondary()
        }.navigationTitle("备用金").inlineTitle()
    }
}
