import SwiftUI

extension Reader {
  fileprivate var masked: Bool { desk?.hidden ?? true }
  fileprivate func money(_ value: Decimal?) -> String { Fen.display(value, hidden: masked) }
}

private enum Detail {
  case metric(Metric)
  case account(WealthLedger.Account, period: Bool = false)

  var title: String {
    switch self {
    case .metric(let metric): metric.title
    case .account(let account, _): account.name
    }
  }
  var cumulative: Bool {
    switch self {
    case .metric(let metric): metric.cumulative
    case .account(_, let period): !period
    }
  }
  func delta(_ event: WealthLedger.Event) -> Decimal {
    switch self {
    case .metric(let metric): event.metrics[metric.rawValue]?.value ?? 0
    case .account(let account, _): event.delta(account)
    }
  }
  func amount(in ledger: WealthLedger) -> Decimal? {
    switch self {
    case .metric(let metric): ledger.amount(metric)
    case .account(let account, false): account.balance
    case .account(_, true): ledger.periodEvents.reduce(Decimal.zero) { $0 + delta($1) }
    }
  }
  func gaps(in ledger: WealthLedger) -> [String] {
    switch self {
    case .metric(let metric): ledger.total(metric)?.gaps ?? []
    case .account(let a, false) where !a.openingKnown: ["期初余额未确认"]
    default: []
    }
  }
}

private struct AmountLink: View {
  @EnvironmentObject private var reader: Reader
  let ledger: WealthLedger
  let detail: Detail
  var body: some View {
    NavigationLink {
      Evidence(ledger: ledger, detail: detail)
    } label: {
      HStack {
        Pair(key: detail.title, value: reader.money(detail.amount(in: ledger)))
        Image(systemName: "chevron.right").font(.caption.weight(.semibold)).readingSecondary()
          .accessibilityHidden(true)
      }.contentShape(Rectangle())
    }.buttonStyle(.plain)
  }
}

struct LedgerSummary: View {
  @EnvironmentObject private var reader: Reader
  @Environment(\.colorScheme) private var mode
  @Environment(\.dynamicTypeSize) private var type
  let ledger: WealthLedger

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Tag(label: ledger.space.title)
        Text(ledger.space.name).lineLimit(1)
        Spacer()
        Text("v" + ledger.report.version).monospacedDigit()
      }.font(.footnote).readingSecondary()
      NavigationLink {
        Evidence(ledger: ledger, detail: .metric(.net))
      } label: {
        VStack(alignment: .leading, spacing: 8) {
          HStack {
            Text("净资产").font(.headline)
            Text("截至 " + ledger.report.to).font(.footnote.monospacedDigit()).readingSecondary()
            Image(systemName: "chevron.right").font(.caption).readingSecondary()
          }
          Text(reader.money(ledger.amount(.net)))
            .font(.system(size: 44, weight: .semibold, design: .rounded))
            .minimumScaleFactor(0.42).lineLimit(1)
        }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
      }.buttonStyle(.plain).accessibilityIdentifier("ledger.net").padding(.vertical, 8)
      let layout =
        type.isAccessibilitySize
        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 10))
        : AnyLayout(HStackLayout(spacing: 12))
      layout {
        balanceLink(.cash)
        balanceLink(.invested)
        balanceLink(.debt)
      }
      .padding(16).floatingGlass(RoundedRectangle(cornerRadius: 22), active: true)
    }
    if ledger.report.metrics.contains(where: { !$0.gaps.isEmpty }) {
      Notice(text: "部分金额待核对，点开指标可查看缺少的资料。", warning: true)
    }
    VStack(alignment: .leading, spacing: 4) {
      NavigationLink {
        LedgerSpending(ledger: ledger).inlineTitle()
      } label: {
        HStack {
          Text("本期收支").font(.title3.bold())
          Spacer()
          Text(ledger.report.period).font(.footnote.monospacedDigit()).readingSecondary()
          Image(systemName: "chevron.right").font(.caption).readingSecondary()
        }.frame(minHeight: 44).contentShape(Rectangle())
      }.buttonStyle(.plain).accessibilityIdentifier("ledger.spending")
      ForEach([Metric.income, .consumption, .fees, .surplus], id: \.self) { metric in
        if metric == .surplus { Divider() }
        AmountLink(ledger: ledger, detail: .metric(metric))
      }
    }
    HStack(spacing: 12) {
      NavigationLink {
        LedgerAccounts(ledger: ledger).inlineTitle()
      } label: {
        Label("查看账户", systemImage: "building.columns")
      }
      Spacer()
      NavigationLink {
        LedgerJournal(ledger: ledger).inlineTitle()
      } label: {
        Label("全部流水", systemImage: "list.bullet.rectangle")
      }
    }.font(.subheadline.weight(.medium)).frame(minHeight: 44).foregroundStyle(Color.accent(mode))
    Divider()
  }

  private func balanceLink(_ metric: Metric) -> some View {
    NavigationLink {
      Evidence(ledger: ledger, detail: .metric(metric))
    } label: {
      VStack(alignment: .leading, spacing: 6) {
        Text(metric.title).font(.footnote).readingSecondary()
        Text(reader.money(ledger.amount(metric))).font(.headline.monospacedDigit())
          .lineLimit(1).minimumScaleFactor(0.65)
      }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
    }.buttonStyle(.plain)
  }
}

struct LedgerSpending: View {
  @EnvironmentObject private var reader: Reader
  @Environment(\.colorScheme) private var mode
  let ledger: WealthLedger
  private var categories: [(account: WealthLedger.Account, net: Decimal)] {
    var net = [String: Decimal]()
    for event in ledger.periodEvents {
      for line in event.postings {
        net[line.accountId, default: 0] += line.amountFen.value
      }
    }
    return ledger.report.accounts.filter { $0.group == "CONSUMPTION" && net[$0.id] != nil }
      .map { ($0, net[$0.id, default: 0]) }.sorted { $0.1 > $1.1 }
  }
  var body: some View {
    Page {
      Text(ledger.report.period).font(.subheadline.monospacedDigit()).readingSecondary()
      RowGroup {
        ForEach([Metric.income, .consumption, .fees, .surplus, .cashFlow], id: \.self) { metric in
          AmountLink(ledger: ledger, detail: .metric(metric))
        }
      }
      Notice(text: "结余反映收入扣除支出后剩下的钱。还款、证券入金也会改变现金余额。")
      Divider()
      Heading(title: "消费明细")
      AmountLink(ledger: ledger, detail: .metric(.card)).accessibilityIdentifier("ledger.credit")
      Text("信用卡消费已扣除退款。还款只影响现金和负债。").font(.footnote).readingSecondary()
      Heading(title: "按类别看净消费")
      if ledger.amount(.consumption) == nil {
        Notice(text: "消费分类尚未完整，先核对支出账户。", warning: true)
      } else {
        let rows = categories
        let maximum = rows.map { abs($0.net) }.max() ?? 0
        if rows.isEmpty { Notice(text: "本期没有消费流水。") }
        ForEach(rows, id: \.account.id) { row in
          VStack(spacing: 2) {
            AmountLink(ledger: ledger, detail: .account(row.account, period: true))
            if !reader.masked && maximum > 0 {
              // Rounded only for bar width. All labels use the original signed fen.
              let ratio = NSDecimalNumber(decimal: abs(row.net) / maximum).doubleValue
              GeometryReader { size in
                Capsule().fill(Color.accent(mode).opacity(0.10))
                  .overlay(alignment: .leading) {
                    Capsule().fill(row.net < 0 ? Color.warning(mode) : Color.accent(mode))
                      .frame(width: size.size.width * ratio)
                  }
              }.frame(height: 6).accessibilityHidden(true)
            }
          }
        }
      }
      Divider()
      Notice(text: "账本仅包含已入账的收支。估算备用金能用多久，还需要必要支出和待付款项。")
    }.navigationTitle("收支")
  }
}

struct LedgerAccounts: View {
  let ledger: WealthLedger
  var body: some View {
    Page {
      Text("截至 " + ledger.report.to).font(.subheadline.monospacedDigit()).readingSecondary()
      AmountLink(ledger: ledger, detail: .metric(.net))
      ForEach(["ASSET", "LIABILITY", "INCOME", "EXPENSE", "EQUITY"], id: \.self) { key in
        let accounts = ledger.report.accounts.filter { $0.accountClass == key }
        if !accounts.isEmpty {
          Divider()
          Heading(
            title: [
              "ASSET": "资产", "LIABILITY": "负债", "INCOME": "累计收入",
              "EXPENSE": "累计支出", "EQUITY": "权益",
            ][key] ?? key)
          ForEach(accounts) { account in
            AmountLink(ledger: ledger, detail: .account(account))
          }
        }
      }
    }.navigationTitle("账户")
  }
}

struct LedgerJournal: View {
  let ledger: WealthLedger
  @State private var query = ""
  @State private var scope = 0
  @EnvironmentObject private var reader: Reader
  var body: some View {
    let key: Metric? = scope == 1 ? .consumption : (scope == 2 ? .cashFlow : nil)
    let rows = ledger.events.filter { event in
      if let key, event.metrics[key.rawValue] == nil { return false }
      return query.isEmpty || event.bookedOn.contains(query)
        || (!reader.masked
          && (event.label.localizedCaseInsensitiveContains(query)
            || event.sourceRef.localizedCaseInsensitiveContains(query)))
    }
    Page {
      Choices(titles: ["全部", "本期消费", "现金变动"], selection: $scope)
      Text(key == nil ? "截至 " + ledger.report.to + " · 金额按借方合计" : ledger.report.period)
        .font(.subheadline).readingSecondary()
      if rows.isEmpty { Notice(text: "没有匹配的流水。") }
      ForEach(rows) { event in
        let debit = event.postings.reduce(Decimal.zero) { $0 + max(0, $1.amountFen.value) }
        EventLink(
          ledger: ledger, event: event,
          change: key.flatMap { event.metrics[$0.rawValue]?.value } ?? debit)
        Divider()
      }
    }.navigationTitle("流水")
      .searchable(text: $query, prompt: reader.masked ? "搜索日期" : "搜索摘要、来源或日期")
  }
}

private struct Evidence: View {
  @EnvironmentObject private var reader: Reader
  let ledger: WealthLedger
  let detail: Detail
  var body: some View {
    let events = (detail.cumulative ? ledger.events : ledger.periodEvents).filter {
      detail.delta($0) != 0
    }
    let gaps = detail.gaps(in: ledger)
    Page {
      Text(detail.cumulative ? "截至 " + ledger.report.to : ledger.report.period)
        .font(.subheadline).readingSecondary()
      Text(reader.money(detail.amount(in: ledger))).font(.largeTitle.bold().monospacedDigit())
        .minimumScaleFactor(0.55).lineLimit(1)
      if !gaps.isEmpty {
        Notice(text: "待核对 · " + gaps.joined(separator: "、"), warning: true)
        Text("下方仅列出已知变动。").font(.footnote).readingSecondary()
      }
      Heading(title: "变动明细", detail: "账本 v" + ledger.report.version)
      if events.isEmpty { Notice(text: "没有影响此项的已知流水。") }
      ForEach(events) { event in
        EventLink(ledger: ledger, event: event, change: detail.delta(event))
        Divider()
      }
    }.navigationTitle(detail.title).inlineTitle()
  }
}

private struct EventLink: View {
  @EnvironmentObject private var reader: Reader
  let ledger: WealthLedger
  let event: WealthLedger.Event
  let change: Decimal
  var body: some View {
    NavigationLink {
      EntryPage(ledger: ledger, event: event)
    } label: {
      Tappable {
        Adaptive {
          Text(reader.masked ? "账务事件" : event.label).font(.headline)
          Spacer(minLength: 0)
          Text(reader.money(change)).monospacedDigit()
        }
        Text(event.bookedOn).font(.footnote.monospacedDigit()).readingSecondary()
      }
    }.buttonStyle(.plain).accessibilityIdentifier("entry." + event.bookedOn)
  }
}

private struct EntryPage: View {
  @EnvironmentObject private var reader: Reader
  let ledger: WealthLedger
  let event: WealthLedger.Event
  var body: some View {
    Page {
      Text(reader.masked ? "账务事件" : event.label).font(.title.bold())
      Text(event.bookedOn + " · " + ledger.space.name).font(.subheadline).readingSecondary()
      Heading(title: "复式分录")
      ForEach(event.postings.indices, id: \.self) { index in
        let line = event.postings[index]
        let name = ledger.account(line.accountId)?.name ?? line.accountId
        Pair(
          key: (line.amountFen.value > 0 ? "借   " : "贷   ") + name,
          value: reader.money(abs(line.amountFen.value)))
      }
      Divider()
      Tag(label: "借贷平衡")
      Heading(title: "凭证来源")
      Pair(key: "账本版本", value: "v" + ledger.report.version)
      if reader.masked {
        Notice(text: "在总览显示金额后可查看摘要与来源编号。")
      } else {
        Pair(key: "来源", value: event.sourceRef)
        Pair(key: "事件", value: event.id)
        if let id = event.reversesId { Pair(key: "冲销原事件", value: id) }
        if let id = event.reversedBy { Pair(key: "冲销凭证", value: id) }
      }
    }.navigationTitle("凭证详情").inlineTitle()
  }
}
