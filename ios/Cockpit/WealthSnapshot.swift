import Foundation

// One immutable envelope per response. Never graft investment rows onto a different ledger version.
struct WealthSnapshot: Decodable {
    static let format = "wealthos.wealth.v1"
    let contract, version: String
    let ledger: WealthLedger
    let investment: Portfolio?
    let assetsFen, debtFen, netFen, bookCoveredFen: Fen?
    let manifest: [String: String]
    let coverage: [Mapping]
    let plan: HouseholdPlan?
    let demo: Bool
    var writable: Bool { manifest["canPost"] == "true" }
    let gaps: [String]
    let history: [Close]
    let allocation: Allocation?
    let attribution: Attribution?

    struct Allocation: Decodable {
        let cn, hk, us, other: Fen?
        var amounts: [Decimal?] { [cn, hk, us, other].map { $0?.value } }
    }

    struct Attribution: Decodable {
        let month: String
        let changeFen, surplusFen, profitFen, cnFen, hkFen, usFen, fxFen, otherFen: Fen?
    }

    struct Mapping: Decodable, Identifiable {
        let id, asset: String
        let debt: String?
        let transit: Bool
    }

    struct Close: Decodable, Identifiable {
        let version, asOf: String
        let netFen, investmentFen, flowFen, fxEffectFen: Fen?
        let investment, ledger: String?
        var id: String { version }
    }

    static func decode(_ data: Data) throws -> WealthSnapshot {
        guard data.count <= Snapshot.limit else { throw Snapshot.ImportError.tooLarge }
        let value = try JSONDecoder().decode(Self.self, from: data)
        guard value.valid else { throw Snapshot.ImportError.invalid }
        return value
    }

    private var valid: Bool {
        guard contract == Self.format, ledger.valid, manifest["ledger"] == ledger.report.version,
              let cursor = UInt64(version), String(cursor) == version,
              cursor >= (UInt64(ledger.report.version) ?? UInt64.max),
              manifest["investment"] == (investment?.revision ?? ""),
              manifest["research"] == (investment?.researchVersion ?? ""),
              manifest["fx"] == (investment?.fxVersion ?? ""),
              manifest["snapshot"] == (investment?.snapshotId ?? ""),
              Set(coverage.map(\.id)).count == coverage.count,
              Set(history.map(\.version)).count == history.count,
              history.allSatisfy({ UInt64($0.version).map { $0 <= cursor } == true }),
              plan?.valid != false, investment?.valid != false else { return false }
        guard let net = netFen?.value else {
            return assetsFen == nil && debtFen == nil && !gaps.isEmpty
        }
        guard let assets = assetsFen?.value, let debt = debtFen?.value, assets - debt == net,
              let book = ledger.amount(.net), let bookDebt = ledger.amount(.debt) else { return false }
        if let allocation {
            let values = allocation.amounts.compactMap { $0 }
            if values.count == 4 && values.reduce(0,+) != assets { return false }
        }
        guard let investment else { return coverage.isEmpty && book == net && bookDebt == debt }
        guard investment.status == "verified", let covered = bookCoveredFen?.value,
              Set(coverage.map(\.id)) == Set(investment.accounts.map(\.id)),
              !coverage.contains(where: \.transit),
              let value = investment.net else { return false }
        var mappedAssets = Decimal.zero
        var mappedDebt = Decimal.zero
        var used = Set<String>()
        for row in coverage {
            guard let asset = ledger.account(row.asset), asset.group == "INVESTMENT",
                  let balance = asset.balance, used.insert(asset.id).inserted else { return false }
            mappedAssets += balance
            if let key = row.debt {
                guard let debt = ledger.account(key), debt.accountClass == "LIABILITY",
                      let liability = debt.balance, used.insert(debt.id).inserted else { return false }
                mappedDebt += liability
            }
        }
        let brokerDebt = investment.accounts.compactMap(\.debtFen?.value).reduce(0,+)
        return mappedAssets - mappedDebt == covered && book - covered + value == net
            && bookDebt - mappedDebt + brokerDebt == debt
    }

    func follows(_ prior: WealthSnapshot) -> Bool {
        guard prior.ledger.space.id == ledger.space.id,
              let old = UInt64(prior.version), let new = UInt64(version), new > old,
              let was = UInt64(prior.ledger.report.version), let now = UInt64(ledger.report.version),
              now >= was else { return false }
        if let previous = prior.investment, let investment,
           previous.producer == investment.producer, previous.scope == investment.scope,
           let a = UInt64(previous.revision), let b = UInt64(investment.revision), a > b {
            return false
        }
        return true
    }
}

struct Portfolio: Decodable {
    struct FX: Decodable {
        let from, to, rate, at, source, version: String
    }
    struct Cash: Decodable {
        let currency: String
        let cashMinor, debtMinor, cashFen, debtFen: Fen?
    }
    struct Judgment: Decodable {
        let headline, status, source, version: String
    }
    struct Holding: Decodable, Identifiable {
        let securityId, exchange, symbol, shareClass, currency, quantity: String
        let issuerId, name, price, valuedAt, review, valuation, evidence, rawSymbol, adrRatio: String?
        let researchSecurityId, researchCompanyId, researchAt: String?
        let judgments: [Judgment]?
        let costMinor, marketMinor, marketFen: Fen?
        var id: String { securityId }
        var title: String { name?.nonempty ?? symbol }
    }
    struct Account: Decodable, Identifiable {
        let id, name: String
        let cash: [Cash]
        let positions: [Holding]
        let assetsFen, debtFen, netFen, flowFen, fxEffectFen: Fen?
        let gaps: [String]
    }
    let contract, producer, scope, snapshotId, revision, researchVersion, fxVersion: String
    let asOf, knownAt, statementDate, evidence, status: String
    let gaps: [String]
    let fx: [FX]
    let accounts: [Account]

    var net: Decimal? {
        guard !accounts.isEmpty, accounts.allSatisfy({ $0.netFen != nil }) else { return nil }
        return accounts.compactMap(\.netFen?.value).reduce(0,+)
    }

    var state: String {
        switch status {
        case "verified": "已核验"
        case "nav_only": "仅净值"
        case "partial": "部分覆盖"
        case "stale": "估值过期"
        default: "待核对"
        }
    }

    var valid: Bool {
        let units = ["CNY", "HKD", "USD"]
        func positive(_ value: String) -> Bool {
            guard value.count <= 36, Display.isNumber(value),
                  let amount = Decimal(string: value, locale: Locale(identifier: "en_US_POSIX"))
            else { return false }
            return amount > 0
        }
        guard contract == "wealthos.investment.v2", UInt64(revision) != nil,
              [producer, scope, snapshotId, researchVersion, fxVersion, evidence].allSatisfy({ $0.nonempty != nil }),
              ["verified", "nav_only", "partial", "stale"].contains(status),
              let asOf = Display.instant(asOf), let known = Display.instant(knownAt),
              asOf <= known, Set(fx.map(\.from)).count == fx.count,
              (status != "verified" || !accounts.isEmpty), Set(accounts.map(\.id)).count == accounts.count else { return false }
        for item in fx {
            guard units.contains(item.from), item.to == "CNY", positive(item.rate),
                  item.source.nonempty != nil, item.version == fxVersion,
                  let at = Display.instant(item.at), at <= asOf else { return false }
        }
        for account in accounts {
            guard account.id.nonempty != nil, account.name.nonempty != nil,
                  Set(account.cash.map(\.currency)).count == account.cash.count,
                  Set(account.positions.map(\.securityId)).count == account.positions.count,
                  account.cash.allSatisfy({ units.contains($0.currency) }) else { return false }
            if status == "verified" {
                guard let assets = account.assetsFen, let debt = account.debtFen, let net = account.netFen,
                      assets.value - debt.value == net.value, account.gaps.isEmpty, gaps.isEmpty,
                      account.cash.allSatisfy({ $0.cashFen != nil && $0.debtFen != nil }),
                      account.positions.allSatisfy({ $0.marketFen != nil && $0.price != nil && $0.valuedAt != nil })
                else { return false }
                let cash = account.cash.compactMap(\.cashFen?.value).reduce(0,+)
                let securities = account.positions.compactMap(\.marketFen?.value).reduce(0,+)
                guard cash + securities == assets.value,
                      account.cash.compactMap(\.debtFen?.value).reduce(0,+) == debt.value else { return false }
            }
            for p in account.positions {
                guard p.securityId.nonempty != nil, p.exchange.nonempty != nil, p.symbol.nonempty != nil,
                      units.contains(p.currency), positive(p.quantity), p.price.map(positive) != false
                else { return false }
                if let stamp = p.valuedAt {
                    guard let at = Display.instant(stamp), at <= asOf else { return false }
                }
            }
        }
        return true
    }
}

struct HouseholdPlan: Codable, Equatable {
    var month, budgetFen, goalFen, reservedFen, due, essentialFen, shockPct: String

    var valid: Bool {
        let amounts = [budgetFen, goalFen, reservedFen, essentialFen]
        guard amounts.allSatisfy({ text in
            text.range(of: #"^(0|[1-9][0-9]{0,26})$"#, options: .regularExpression) != nil
        }), let shock = Int(shockPct), String(shock) == shockPct, (0...100).contains(shock) else { return false }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return [month + "-01", due].allSatisfy { text in
            formatter.date(from: text).map { formatter.string(from: $0) == text } == true
        }
    }

    static func cents(_ input: String) -> String? {
        guard input.range(of: #"^[0-9]{1,25}(\.[0-9]{1,2})?$"#, options: .regularExpression) != nil,
              let amount = Decimal(string: input, locale: Locale(identifier: "en_US_POSIX"))
        else { return nil }
        return NSDecimalNumber(decimal: amount * 100).stringValue
    }
}

struct Insight: Decodable {
    let version, asOf, topic: String
    let configured: Bool
    let model, state: String?
    let answer: String
    let evidence, gaps: [String]
}
