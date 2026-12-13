import Foundation

struct Snapshot: Decodable {
    let schemaVersion: Int
    let snapshotId, generatedAt, researchAsOf, holdingsAsOf, accountScope: String?
    let watchlist: [Position]?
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
        var companyId: String? = nil
        var issueId: String? = nil
        var securityIds: [String]? = nil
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
            case "l1": name = "基础指标"
            case "l2": name = "情景估值"
            default: name = "复核结果"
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
        let thesisStatus, thesisTitle, thesisReason: String?
        let primary: Version?
        let boundVersion: Int?
        let limitations: [String]
    }

    enum ImportError: LocalizedError {
        case tooLarge, version, invalid, selection
        var errorDescription: String? {
            switch self {
            case .tooLarge: "文件超过 8 MiB，请从桌面重新导出。"
            case .version: "版本不兼容。请更新 App，或从电脑导出 v1 或 v2 文件。"
            case .invalid: "文件不完整或金额对不上。请重新导出财务或投资资料。"
            case .selection: "账本和月报只能选一份，可同时选择一份投资资料。"
            }
        }
    }

    static let limit = 8 * 1_024 * 1_024

    static func read(from url: URL) throws -> Snapshot {
        try decode(bytes(from: url))
    }

    static func bytes(from url: URL) throws -> Data {
        guard url.isFileURL else { throw ImportError.invalid }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        guard try url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
            throw ImportError.invalid
        }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        return try file.read(upToCount: limit + 1) ?? Data()
    }

    static func decode(_ data: Data) throws -> Snapshot {
        guard data.count <= limit else { throw ImportError.tooLarge }
        struct Header: Decodable { let schemaVersion: Int }
        let decoder = JSONDecoder()
        guard let header = try? decoder.decode(Header.self, from: data) else { throw ImportError.invalid }
        guard [1, 2].contains(header.schemaVersion) else { throw ImportError.version }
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
        let tracked = watchlist ?? []
        let all = positions + tracked
        if schemaVersion == 2 {
            let known = all.filter { $0.name != nil }
            let ids = known.compactMap(\.securityId)
            guard let generated = generatedAt.flatMap(Display.instant), generated >= cutoff,
                researchAsOf == asOf, holdingsAsOf == snapshotDate,
                snapshotId?.count == 64, accountScope?.count == 64,
                Set(ids).count == known.count,
                Set(priorities.compactMap(\.companyId)).count == priorities.count,
                tracked.allSatisfy({ $0.name != nil && $0.quantity == nil && $0.weight == nil }),
                all.allSatisfy({
                    $0.name == nil
                        ? $0.securityId == nil && $0.companyId == nil
                        : $0.companyId?.count == 32 && $0.securityId?.count == 32
                }),
                priorities.allSatisfy({ priority in
                    let group = positions.filter { $0.companyId == priority.companyId }
                    return priority.issueId?.count == 32 && Set(group.map(\.symbol)) == Set(priority.symbols)
                        && Set(group.compactMap(\.securityId)) == Set(priority.securityIds ?? [])
                })
            else { return false }
        } else {
            guard watchlist == nil, accountScope == nil, snapshotId == nil,
                priorities.allSatisfy({ $0.issueId == nil && $0.companyId == nil }),
                positions.allSatisfy({ $0.companyId == nil && $0.securityId == nil })
            else { return false }
        }
        return all.allSatisfy { p in
            p.validDetails(version: schemaVersion) && !p.symbol.isEmpty
                && (includesBalances || (p.quantity == nil && p.weight == nil))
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
    let companyId, securityId, shareClass: String?
    let metricsContext, scenarioContext: RunContext?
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
    let rationale: String?
}

struct Thesis: Decodable {
    let title, status, drivers, risks: String
    let ref: Version?
    let reason, feedback: String?
    let original: Original?
    let sources: [Source]?
    let observations: [Observation]?
    struct Original: Decodable {
        let title, reason: String
        let claims: [String]
    }
    let due: String?
    let version: Int
    let boundVersion: Int?
    let issues: [String]
    let conditions: [Condition]
    struct Condition: Decodable { let claim, falsifier: String }
}

struct Version: Decodable, Hashable {
    let id: String
    let version: Int
    var valid: Bool { id.count == 32 && version > 0 }
    var label: String { "\(id.prefix(8)) · v\(version)" }
}

struct Source: Decodable {
    let ref: Version
    let source, locator, verification, availableFrom, knownAt: String
    let stance, hypothesis: String?
    let available: Bool
    // Only a direct public HTTPS reference can be opened, never a local file.
    var link: URL? {
        guard let url = URL(string: source), url.scheme == "https", let host = url.host,
            host.contains("."), host.last?.isLetter == true, !host.hasSuffix(".local"),
            url.user == nil, url.password == nil, url.port == nil, url.query == nil, url.fragment == nil
        else { return nil }
        return url
    }
}

struct Observation: Decodable {
    let claim, metric: String
    let expectedLow, expectedHigh, period, value, currency, comparison: String?
    let limitations: [String]
    let sources: [Source]
}

struct RunContext: Decodable {
    let run: Version
    let primary: Version?
    let related: [Version]
    let periodType, periodEnd: String
    let currency, standard, reason: String?
    let limitations: [String]
    let quote: Quote?
    struct Quote: Decodable { let price, at: String }
}

extension Position {
    func validDetails(version: Int) -> Bool {
        guard version == 2 else { return true }
        guard (l1At == nil) == (metricsContext == nil), (l2At == nil) == (scenarioContext == nil),
            scenarios.isEmpty == (scenarioContext == nil),
            [metricsContext, scenarioContext].compactMap({ $0 }).allSatisfy({ c in
                c.run.valid && c.related.allSatisfy(\.valid) && (c.primary?.valid ?? true)
                    && Display.isNumber(c.quote?.price)
            })
        else { return false }
        return theses.allSatisfy { t in
            guard let ref = t.ref, ref.valid, ref.version == t.version else { return false }
            if let bound = t.boundVersion, scenarioContext?.primary != Version(id: ref.id, version: bound) {
                return false
            }
            return (t.observations ?? []).allSatisfy {
                [$0.value, $0.expectedLow, $0.expectedHigh].allSatisfy(Display.isNumber)
            }
        }
    }
}
