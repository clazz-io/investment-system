import Foundation

/// Amounts are CNY fen throughout. Only personal-finance can supply consolidated totals.
struct Finance: Codable {
    let contract, asOf, currency, coverage, status: String
    let synthetic, reconciled, safetyGap: Bool
    let net, assets, debt, brokerCash, brokerDebt, securities: Int64?
    let localNet, income, expense, surplus, cashChange, transferCash, debtCash, otherCash: Int64
    let netChange, investmentChange, revaluation, unexplained: Int64?
    let investmentIncome, opening, available, reserved: Int64
    let monthly, burn: Int64?
    let months: String?
    struct Bill: Codable {
        let due: String
        let amount: Int64
    }
    struct Category: Codable {
        let label: String
        let amount: Int64
    }
    struct Month: Codable {
        let month: String
        let expense, surplus: Int64
    }
    let payments: [Bill]
    let expenses: [Category]
    let history: [Month]

    static func decode(_ bytes: Data) throws -> Finance {
        guard bytes.count <= Snapshot.limit else { throw Snapshot.ImportError.tooLarge }
        guard let result = try? JSONDecoder().decode(Self.self, from: bytes), result.valid else {
            throw Snapshot.ImportError.invalid
        }
        return result
    }
    private static func day(_ text: String) -> Bool {
        guard text.count == 10 else { return false }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(secondsFromGMT: 0)
        f.dateFormat = "yyyy-MM-dd"
        return f.date(from: text).map { f.string(from: $0) == text } == true
    }
    var valid: Bool {
        let end = String(asOf.prefix(7))
        let dates = history.map(\.month)
        guard contract == "personal-finance.mobile.v1", currency == "CNY", Self.day(asOf),
            ["closed", "to_date", "draft"].contains(status), status != "closed" || reconciled,
            Decimal(income) - Decimal(expense) == Decimal(surplus),
            [surplus, transferCash, debtCash, otherCash].reduce(Decimal.zero, { $0 + Decimal($1) })
                == Decimal(cashChange),
            expenses.count <= 512, Set(expenses.map(\.label)).count == expenses.count,
            expenses.allSatisfy({ !$0.label.isEmpty && $0.label.count <= 120 }),
            expenses.reduce(Decimal.zero, { $0 + Decimal($1.amount) }) == Decimal(expense),
            payments.count <= 512, payments.allSatisfy({ Self.day($0.due) && $0.amount >= 0 }),
            payments.map(\.due) == payments.map(\.due).sorted(),
            payments.reduce(Decimal.zero, { $0 + Decimal($1.amount) }) == Decimal(reserved),
            dates.count <= 3, dates == Set(dates).sorted(),
            history.allSatisfy({
                Self.day($0.month + "-01") && $0.month <= end
                    && ($0.month != end
                        || (status == "closed" && $0.expense == expense && $0.surplus == surplus))
            })
        else { return false }
        if let months {
            guard !safetyGap, monthly != nil, (burn ?? 0) > 0, months.count <= 32,
                months.range(of: #"^[0-9]+\.[0-9]{2}$"#, options: .regularExpression) != nil
            else { return false }
        }
        if let netChange {
            guard net != nil, let investmentChange, let revaluation, let unexplained,
                [surplus, investmentChange, investmentIncome, revaluation, opening, unexplained].reduce(
                    Decimal.zero, { $0 + Decimal($1) }) == Decimal(netChange)
            else { return false }
        } else if investmentChange != nil || revaluation != nil || unexplained != nil {
            return false
        }
        switch coverage {
        case "complete":
            guard let net, let assets, let debt, let brokerCash, let brokerDebt, let securities,
                assets >= 0, debt >= 0, Decimal(assets) - Decimal(debt) == Decimal(net)
            else { return false }
            return Decimal(localNet) + Decimal(securities) + Decimal(brokerCash) - Decimal(brokerDebt)
                == Decimal(net)
        case "partial", "net_only":
            return (coverage == "partial") == (net == nil) && assets == nil && debt == nil
                && brokerCash == nil && brokerDebt == nil && securities == nil
        default: return false
        }
    }

    var monthLabel: String { String(Int(asOf.dropFirst(5).prefix(2)) ?? 0) + " 月" }
    var dateLabel: String { asOf.replacingOccurrences(of: "-", with: ".") }
    var statusLabel: String { status == "closed" ? "已结账" : (reconciled ? "未结账" : "待对账") }
    static func yuan(_ amount: Int64?, hidden: Bool, sign: Bool = false) -> String {
        guard let amount else { return "待核对" }
        if hidden { return "••••" }
        let f = NumberFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.numberStyle = .decimal
        f.usesGroupingSeparator = true
        f.maximumFractionDigits = 0
        let whole = amount.magnitude / 100
        let cents = amount.magnitude % 100
        let part = f.string(from: NSNumber(value: whole)) ?? String(whole)
        return (amount < 0 ? "−" : (sign && amount > 0 ? "+" : "")) + "¥" + part
            + (cents == 0 ? "" : String(format: ".%02d", Int(cents)))
    }
    var safetyDescription: String {
        if safetyGap { return "有账单待核对" }
        if monthly == nil { return "缺少连续三个月的必要支出" }
        if let burn, burn <= 0 { return "没有净支出" }
        return "暂时无法估算"
    }
}
