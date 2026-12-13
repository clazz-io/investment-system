import Foundation

struct Snapshot: Decodable {
    let schemaVersion: Int
    let accountRef, asOf, state, ledgerCutoff: String
    let snapshotDate, nav: String?
    let limitations: [String]
    let includesBalances: Bool
    let coverage: Coverage
    let priorities: [Priority]
    let positions: [Position]
    let historyTotal: Int
    let history: [Freeze]

    struct Coverage: Decodable {
        let known, identity, financial, l1, l2, revalue, margin: Int?
    }

    struct Priority: Decodable {
        let name: String
        let symbols, notes: [String]
        let actions: [String: [String]]
        let changes: [Change]

        var summary: String {
            if let first = notes.first { return first }
            if !actions.isEmpty { return actions.keys.sorted().map(Display.label).joined(separator: " · ") }
            return changes.first?.summary ?? "查看公司变化"
        }
    }

    struct Change: Decodable {
        let kind: String
        let before, after, title: String?
        let symbols: [String]

        var summary: String {
            let name: String
            switch kind {
            case "manual": name = "未结复核卡"
            case "thesis": name = title ?? "持有逻辑"
            case "assumptions": return "估值假设已变更"
            default: name = kind.uppercased()
            }
            return name + " · " + (before.map(Display.label) ?? "未登记")
                + " → " + (after.map(Display.label) ?? "未知")
        }
    }

    struct Freeze: Decodable {
        let recordedAt, cutoff: String
        let snapshotDate: String?
        let limitations: [String]
        let positions: [FrozenPosition]
    }

    struct FrozenPosition: Decodable {
        let symbol: String
        let thesisStatus: String?
        let boundVersion: Int?
        let limitations: [String]
    }

    enum ImportError: LocalizedError {
        case tooLarge, version, invalid
        var errorDescription: String? {
            switch self {
            case .tooLarge: "文件超过 8 MiB，请从桌面重新导出。"
            case .version: "快照版本不匹配，请使用支持版本 1 的桌面端。"
            case .invalid: "无法读取快照。请选择由 mobile-export 导出的完整 JSON 文件。"
            }
        }
    }

    static let limit = 8 * 1_024 * 1_024

    static func read(from url: URL) throws -> Snapshot {
        guard url.isFileURL else { throw ImportError.invalid }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        guard try url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
            throw ImportError.invalid
        }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        return try decode(file.read(upToCount: limit + 1) ?? Data())
    }

    static func decode(_ data: Data) throws -> Snapshot {
        guard data.count <= limit else { throw ImportError.tooLarge }
        struct Header: Decodable { let schemaVersion: Int }
        let decoder = JSONDecoder()
        guard let header = try? decoder.decode(Header.self, from: data) else { throw ImportError.invalid }
        guard header.schemaVersion == 1 else { throw ImportError.version }
        guard let model = try? decoder.decode(Self.self, from: data), model.valid else {
            throw ImportError.invalid
        }
        return model
    }

    private var valid: Bool {
        let count = positions.count
        let numbers = [
            coverage.identity, coverage.financial, coverage.l1, coverage.l2,
            coverage.revalue, coverage.margin,
        ]
        let symbols = Set(positions.map(\.symbol))
        guard ["known", "partial", "empty", "unknown"].contains(state),
            symbols.count == count,
            state == "unknown" ? coverage.known == nil && count == 0 : coverage.known == count,
            (state == "empty" || state == "unknown") == (count == 0),
            state == "unknown"
                || (coverage.l1 == positions.filter { $0.l1 == "usable" }.count
                    && coverage.l2 == positions.filter { $0.l2 == "usable" }.count),
            numbers.allSatisfy({ n in
                n.map { (0...count).contains($0) && state != "unknown" } ?? (state == "unknown")
            }),
            accountRef.range(of: "^acc_[a-f0-9]{8}$", options: .regularExpression) != nil,
            let cutoff = Display.instant(asOf), let ledger = Display.instant(ledgerCutoff), ledger <= cutoff,
            includesBalances || nav == nil, Display.isNumber(nav),
            history.count <= 5, historyTotal >= history.count,
            priorities.allSatisfy({ p in
                !p.symbols.isEmpty && Set(p.symbols).isSubset(of: symbols)
                    && p.actions.values.allSatisfy { Set($0).isSubset(of: Set(p.symbols)) }
                    && p.changes.allSatisfy { Set($0.symbols).isSubset(of: Set(p.symbols)) }
            }),
            history.allSatisfy({ f in
                guard let saved = Display.instant(f.recordedAt), let at = Display.instant(f.cutoff) else {
                    return false
                }
                return at <= saved && saved <= cutoff
            })
        else { return false }
        return positions.allSatisfy { p in
            !p.symbol.isEmpty && (includesBalances || (p.quantity == nil && p.weight == nil))
                && Display.isNumber(p.quantity) && Display.isNumber(p.weight)
                && [p.l1, p.l2].allSatisfy { ["usable", "review", "missing", "unknown"].contains($0) }
                && p.figures.allSatisfy(\.valid)
                && p.scenarios.allSatisfy { $0.price.valid && $0.margin.valid }
                && (p.l2 != "usable"
                    || (p.scenarios.map(\.key) == ["bear", "base", "bull"]
                        && p.scenarios.allSatisfy { $0.price.usable && $0.margin.usable }))
        }
    }
}

struct Position: Decodable {
    let symbol, l1, l2: String
    let name, market, currency, financialCurrency, quantity, weight, l1At, l2At: String?
    let limitations: [String]
    let financial: Bool?
    let figures: [Figure]
    let scenarios: [Scenario]
    let theses: [Thesis]

    var needsReview: Bool { l2 == "review" || l1 == "review" || !limitations.isEmpty }
    var displayName: String { name ?? "身份待核验" }
    var marketLabel: String { market.map(Display.label) ?? "市场未知" }
    func matches(_ query: String) -> Bool {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return q.isEmpty
            || [displayName, symbol, marketLabel].contains { $0.localizedCaseInsensitiveContains(q) }
    }
}

struct Figure: Decodable {
    let key: String
    let value: String?
    let usable: Bool
    let reasons: [String]
    var valid: Bool { (!usable || (value != nil && reasons.isEmpty)) && Display.isNumber(value) }
}

struct Scenario: Decodable {
    let key: String
    let price, margin: Figure
}

struct Thesis: Decodable {
    let title, status, drivers, risks: String
    let due: String?
    let version: Int
    let boundVersion: Int?
    let issues: [String]
    let conditions: [Condition]
    struct Condition: Decodable { let claim, falsifier: String }
}
