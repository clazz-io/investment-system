import Foundation

// M2 transmits signed integer strings. A 28-digit cap keeps every sum under the
// precision of Decimal even at the reader's 8 MiB file limit.
struct Fen: Decodable, Equatable {
  let value: Decimal
  init(from decoder: Decoder) throws {
    let text = try decoder.singleValueContainer().decode(String.self)
    guard text.utf8.count <= 29, text.last?.isNumber == true, !text.contains("."),
      let n = Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")),
      NSDecimalNumber(decimal: n).stringValue == text, text.filter(\.isNumber).count <= 28
    else { throw Snapshot.ImportError.invalid }
    value = n
  }

  static func display(_ value: Decimal?, hidden: Bool) -> String {
    guard let value else { return "待核对" }
    if hidden { return "••••" }
    let digits = NSDecimalNumber(decimal: abs(value)).stringValue
    let fraction = String(("00" + digits).suffix(2))
    let whole = digits.count <= 2 ? "0" : String(digits.dropLast(2))
    var grouped = ""
    for (index, digit) in whole.enumerated() {
      if index > 0 && (whole.count - index).isMultiple(of: 3) { grouped += "," }
      grouped.append(digit)
    }
    return (value < 0 ? "−¥" : "¥") + grouped + (fraction == "00" ? "" : "." + fraction)
  }
}

enum Metric: String, CaseIterable, Decodable {
  case net = "net_worth"
  case cash = "liquid_assets"
  case invested = "investment_assets"
  case debt = "liabilities"
  case income, consumption
  case card = "credit_consumption"
  case fees = "financial_fees"
  case surplus
  case cashFlow = "liquid_change_excluding_opening"

  var cumulative: Bool { [.net, .cash, .invested, .debt].contains(self) }
  var title: String {
    switch self {
    case .net: "净资产"
    case .cash: "流动资金"
    case .invested: "投资资产"
    case .debt: "负债"
    case .income: "收入"
    case .consumption: "净消费"
    case .card: "信用卡净消费"
    case .fees: "财务费用"
    case .surplus: "收支结余"
    case .cashFlow: "现金净变动"
    }
  }
}

struct WealthLedger: Decodable {
  static let format = "wealthos.ledger.v1"
  let contract: String
  let space: Space
  let report: Report
  let events: [Event]

  struct Space: Decodable {
    let id: UUID
    let name, kind: String
    var title: String { kind == "FAMILY" ? "家庭空间" : "个人空间" }
  }
  struct Report: Decodable {
    let from, to, version: String
    let metrics: [Total]
    let accounts: [Account]
    var period: String {
      from + " 至 " + (from.prefix(4) == to.prefix(4) ? String(to.suffix(5)) : to)
    }
  }
  struct Total: Decodable {
    let metric: Metric
    let amountFen: Fen?
    let gaps: [String]
  }
  struct Account: Decodable, Identifiable {
    let id, name, accountClass, group: String
    let signedFen: Fen?
    let openingKnown: Bool
    var credit: Bool { ["LIABILITY", "EQUITY", "INCOME"].contains(accountClass) }
    var balance: Decimal? { signedFen.map { credit ? -$0.value : $0.value } }
  }
  struct Posting: Decodable {
    let accountId: String
    let amountFen: Fen
  }
  struct Event: Decodable, Identifiable {
    let id, bookedOn, sourceRef, label, kind: String
    let reversesId, reversedBy: String?
    let postings: [Posting]
    let metrics: [String: Fen]
    func delta(_ account: Account) -> Decimal {
      let net = postings.filter { $0.accountId == account.id }.reduce(Decimal.zero) {
        $0 + $1.amountFen.value
      }
      return account.credit ? -net : net
    }
  }

  func total(_ metric: Metric) -> Total? { report.metrics.first { $0.metric == metric } }
  func amount(_ metric: Metric) -> Decimal? { total(metric)?.amountFen?.value }
  func account(_ id: String) -> Account? { report.accounts.first { $0.id == id } }
  var periodEvents: [Event] { events.filter { $0.bookedOn >= report.from } }

  static func decode(_ data: Data) throws -> Self {
    guard data.count <= Snapshot.limit else { throw Snapshot.ImportError.tooLarge }
    guard let ledger = try? JSONDecoder().decode(Self.self, from: data), ledger.valid else {
      throw Snapshot.ImportError.invalid
    }
    return ledger
  }

  var valid: Bool {
    let date = DateFormatter()
    date.locale = Locale(identifier: "en_US_POSIX")
    date.timeZone = TimeZone(secondsFromGMT: 0)
    date.dateFormat = "yyyy-MM-dd"
    func day(_ text: String) -> Bool {
      text.utf8.count == 10 && date.date(from: text).map { date.string(from: $0) == text } == true
    }
    guard contract == Self.format, ["PERSONAL", "FAMILY"].contains(space.kind),
      space.name.nonempty != nil, day(report.from), day(report.to), report.from <= report.to,
      UInt64(report.version).map({ String($0) == report.version }) == true,
      report.metrics.count == Metric.allCases.count,
      Set(report.metrics.map(\.metric)) == Set(Metric.allCases),
      Set(report.accounts.map(\.id)).count == report.accounts.count,
      Set(events.map(\.id)).count == events.count,
      events.map(\.bookedOn) == events.map(\.bookedOn).sorted(by: >)
    else { return false }

    let accounts = Dictionary(uniqueKeysWithValues: report.accounts.map { ($0.id, $0) })
    let byID = Dictionary(uniqueKeysWithValues: events.map { ($0.id, $0) })
    var balances = [String: Decimal]()
    var totals = [String: Decimal]()
    for e in events {
      guard !e.id.isEmpty, e.label.nonempty != nil, !e.sourceRef.isEmpty,
        day(e.bookedOn), e.bookedOn <= report.to, e.postings.count >= 2,
        ["OPENING", "JOURNAL", "REVERSAL", "LEGACY"].contains(e.kind),
        (e.kind == "REVERSAL") == (e.reversesId != nil)
      else { return false }
      let original = e.reversesId.flatMap { byID[$0] }
      if e.reversesId != nil && (original?.reversedBy != e.id || original?.kind == "REVERSAL") {
        return false
      }
      // Independently check the version-pinned evidence before displaying any numbers.
      let period = e.bookedOn >= report.from
      var expected = [String: Decimal]()
      func add(_ metric: Metric, _ amount: Decimal) {
        if period || metric.cumulative { expected[metric.rawValue, default: 0] += amount }
      }
      var sum = Decimal.zero
      var card = false
      var mixed = false
      for line in e.postings {
        guard let a = accounts[line.accountId], line.amountFen.value != 0 else { return false }
        let n = line.amountFen.value
        sum += n
        balances[a.id, default: 0] += n
        if a.accountClass == "ASSET" || a.accountClass == "LIABILITY" { add(.net, n) }
        if a.accountClass == "LIABILITY" { add(.debt, -n) }
        if a.accountClass == "INCOME" { add(.income, -n) }
        if a.accountClass == "INCOME" || a.accountClass == "EXPENSE" { add(.surplus, -n) }
        if a.group == "CREDIT_CARD" {
          card = true
        } else if a.accountClass != "EXPENSE" {
          mixed = true
        }
        switch a.group {
        case "CONSUMPTION": add(.consumption, n)
        case "FINANCE_FEE": add(.fees, n)
        case "INVESTMENT": add(.invested, n)
        case "LIQUID":
          add(.cash, n)
          if (original?.kind ?? e.kind) != "OPENING" { add(.cashFlow, n) }
        default: break
        }
      }
      if card && !mixed { expected[Metric.card.rawValue] = expected[Metric.consumption.rawValue] }
      guard sum == 0, expected.filter({ $0.value != 0 }) == e.metrics.mapValues(\.value)
      else { return false }
      for (key, amount) in e.metrics { totals[key, default: 0] += amount.value }
    }

    let groups = [
      "LIQUID": "ASSET", "INVESTMENT": "ASSET", "OTHER_ASSET": "ASSET",
      "CREDIT_CARD": "LIABILITY", "DEBT": "LIABILITY", "CAPITAL": "EQUITY",
      "REVENUE": "INCOME", "CONSUMPTION": "EXPENSE", "FINANCE_FEE": "EXPENSE",
    ]
    for a in report.accounts {
      guard !a.id.isEmpty, a.name.nonempty != nil, groups.values.contains(a.accountClass),
        a.group == "UNCLASSIFIED" || groups[a.group] == a.accountClass,
        a.openingKnown == (a.signedFen != nil),
        !a.openingKnown || a.signedFen?.value == balances[a.id, default: 0]
      else { return false }
    }
    for t in report.metrics {
      guard t.gaps.isEmpty == (t.amountFen != nil), t.gaps.allSatisfy({ $0.nonempty != nil }),
        !t.gaps.isEmpty
          || (!accounts.isEmpty && t.amountFen?.value == totals[t.metric.rawValue, default: 0])
      else { return false }
      if t.gaps.isEmpty
        && report.accounts.contains(where: { a in
          guard a.group == "UNCLASSIFIED" else { return false }
          switch a.accountClass {
          case "ASSET": return [.cash, .invested, .cashFlow].contains(t.metric)
          case "LIABILITY": return t.metric == .card
          case "EXPENSE": return [.consumption, .card, .fees].contains(t.metric)
          default: return false
          }
        })
      {
        return false
      }
      if t.metric.cumulative && t.gaps.isEmpty {
        for a in report.accounts where !a.openingKnown {
          if t.metric == .net || (t.metric == .debt && a.accountClass == "LIABILITY")
            || (t.metric == .cash && a.group == "LIQUID")
            || (t.metric == .invested && a.group == "INVESTMENT")
          {
            return false
          }
        }
      }
    }
    return true
  }
}
