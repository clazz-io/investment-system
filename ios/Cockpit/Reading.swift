import Foundation

// An issuer is a navigation group. Each valuation keeps its own selected thesis and market.
struct Issuer: Identifiable {
    let id: String
    let rows: [Position]
    let owned: Bool
    let item: Snapshot.Priority?
    var name: String { rows[0].displayName }
    var symbols: String { rows.map { $0.symbol }.joined(separator: "、") }
    var classes: String { rows.map(\.shareLabel).joined(separator: "、") }
    var subjects: [Thesis] {
        var seen = Set<Version>()
        return rows.flatMap(\.theses).filter { t in
            if let ref = t.ref { return seen.insert(ref).inserted }
            return true
        }
    }
    var hasConflict: Bool { subjects.contains { $0.issues.contains("material_counterexample") } }
    var changedReason: String? {
        let titles = item?.changes.filter { $0.kind == "thesis" }.compactMap(\.title) ?? []
        return titles.count == 1 ? titles.first : nil
    }
    var changesJudgment: Bool { item?.actions["counterexample"] != nil }
    var valuationAction: Bool {
        ["revalue", "refresh_l1", "refresh_margin", "refresh_market", "assumptions", "check_classes"]
            .contains { item?.actions[$0] != nil }
    }
    var gapsOnly: Bool {
        guard let item, !item.actions.isEmpty else { return false }
        return item.actions.keys.allSatisfy {
            ["verify_financial", "missing_financial", "missing_thesis", "missing_l1", "missing_l2", "verify"]
                .contains($0)
        }
    }
    var heading: String {
        if let note = item?.notes.first, !note.isEmpty {
            // Use the recorded wording. The full text remains in the detail.
            return String(note.prefix { !"，。；\n".contains($0) }).nonempty ?? note
        }
        if let item { return item.summary }
        if subjects.isEmpty { return "还没有研究判断" }
        return subjects.count == 1 ? subjects[0].title : "\(subjects.count) 条研究判断"
    }
    var action: String {
        guard let item else { return "查看研究依据" }
        if changesJudgment { return "对照原文，核实持有理由是否还成立。" }
        if item.actions["refresh_margin"] != nil && item.actions["revalue"] == nil {
            return "更新报价后再看安全边际。"
        }
        if let key = [
            "manual", "overdue", "verify", "revalue", "refresh_market", "check_classes", "refresh_l1",
            "assumptions", "missing_financial", "verify_financial", "missing_thesis", "missing_l1",
            "missing_l2",
        ].first(where: { item.actions[$0] != nil }) {
            return Display.label(key)
        }
        return "对照上次的判断，查看这次变化。"
    }
    var impact: String {
        guard let item else { return classes }
        let affected = rows.filter { item.actions["revalue"]?.contains($0.symbol) == true }
        if !affected.isEmpty {
            let markets = affected.map(\.shareLabel).joined(separator: "、")
            return markets + (affected.count > 1 ? "的估值都需要更新" : "的估值需要更新")
        }
        if item.actions["refresh_margin"] != nil { return "价值区间仍可参考，安全边际待更新" }
        return action
    }
    func matches(_ query: String) -> Bool {
        rows.contains {
            $0.matches(query) || $0.theses.contains { $0.title.localizedCaseInsensitiveContains(query) }
        }
    }
}

extension Snapshot {
    func groupID(_ p: Position) -> String {
        if let id = p.companyId { return id }
        if let i = priorities.firstIndex(where: { $0.symbols.contains(p.symbol) }) { return "v1.group.\(i)" }
        return "row.\(p.market ?? "").\(p.symbol)"
    }
    var issuers: [Issuer] {
        let rows = (positions + (watchlist ?? [])).filter { $0.name != nil }
        let groups = Dictionary(grouping: rows, by: groupID)
        let held = Set(positions.map(groupID))
        var seen = Set<String>()
        return rows.compactMap { p in
            let key = groupID(p)
            guard seen.insert(key).inserted, let group = groups[key] else { return nil }
            let item = priorities.first { pr in
                pr.companyId.map { $0 == key } ?? pr.symbols.contains(p.symbol)
            }
            return Issuer(id: key, rows: group, owned: held.contains(key), item: item)
        }
    }
    var tasks: [Issuer] {
        let list = issuers
        return priorities.compactMap { item in
            list.first { company in
                item.companyId.map { $0 == company.id } ?? (company.item?.symbols == item.symbols)
            }
        }
    }
    var decisions: [Issuer] { tasks.filter { !$0.gapsOnly } }
    var unmapped: [Position] { positions.filter { $0.name == nil } }
    var stale: Bool { limitations.contains("snapshot_stale") }
    var watchIncluded: Bool { watchlist != nil }
    var dateLine: String { "研究截至 " + Display.timestamp(asOf) + "（上海）" }
    var holdingLine: String {
        if state == "unknown" { return "持仓未知" + (snapshotDate.map { " · 最后记录 " + $0 } ?? "") }
        return "持仓截至 " + (snapshotDate ?? "未知") + (stale ? " · 已过期" : "")
    }
}

extension String {
    var nonempty: String? { trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : self }
}

extension Position {
    var shareLabel: String {
        if let shareClass { return shareClass + " 股" }
        switch market {
        case "HKEX", "HK": return "H 股"
        case "SZSE", "SSE", "BSE": return "A 股"
        default: return marketLabel
        }
    }
    var rangeValid: Bool { scenarios.count == 3 && scenarios.allSatisfy(\.price.usable) }
    var marginOnly: Bool { rangeValid && scenarios.contains { !$0.margin.usable } }
    var needsNewValue: Bool { !scenarios.isEmpty && !rangeValid }
    var statusText: String {
        if name == nil { return "公司身份待核实" }
        if marginOnly { return "安全边际待更新" }
        if needsNewValue { return "估值待复核" }
        if l2 == "usable" { return "估值有效" }
        if limitations.contains("unsupported_model") { return "当前模型不适用" }
        if limitations.contains("missing_financial") || financial == false { return "财务资料不足" }
        return l2 == "missing" ? "还没有情景估值" : Display.label(l2)
    }
    var rangeReasons: [String] {
        var seen = Set<String>()
        return scenarios.flatMap(\.price.reasons).filter { seen.insert($0).inserted }
    }
}
