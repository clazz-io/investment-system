import Foundation
import SwiftUI

@main
struct ReaderTests {
    @MainActor static func main() throws {
        let args = CommandLine.arguments
        let sample = URL(fileURLWithPath: args[1])
        let d = try Snapshot.read(from: sample)
        precondition(d.positions.count == 3 && d.history.count == 1)
        precondition(d.coverage.l1 == 2 && d.coverage.l2 == 0)
        precondition(d.priorities.count == 1 && d.priorities[0].symbols.count == 2)
        let changesOnly = Snapshot.Priority(
            name: "演示", symbols: ["000001"], notes: [], actions: [:],
            changes: [.init(kind: "l2", before: "review", after: "usable", title: nil, symbols: ["000001"])])
        precondition(changesOnly.summary == "L2 · 待复核 → 有效")
        precondition(d.priorities[0].changes.first?.summary.contains("有证据支持 → 受挑战") == true)
        precondition(d.positions.filter { PositionFilter.unidentified.includes($0) }.count == 1)
        precondition(d.positions.filter { $0.matches(".hk") }.count == 1)
        precondition(d.positions[0].theses.first?.status == "challenged")
        precondition(d.history[0].positions[0].thesisStatus == "supported")
        precondition(!d.positions[0].scenarios[1].price.usable)
        precondition(Display.number(nil) == "未知" && Display.number("0") == "0")
        precondition(Display.number("0.4", ratio: true) == "40%")
        precondition(
            Display.number("-0.333333333333333333333333333333333333333333333333333333333333333", ratio: true)
                == "-33.33%")
        precondition(Display.timestamp("2026-12-13T01:02:00Z") == "2026.12.13 09:02")
        precondition((try? Snapshot.decode(Data("{}".utf8))) == nil)
        precondition((try? Snapshot.decode(Data(repeating: 32, count: Snapshot.limit + 1))) == nil)
        let original = try String(contentsOf: sample, encoding: .utf8)
        for (key, value) in [
            ("\"schemaVersion\": 1", "\"schemaVersion\": 2"),
            ("\"known\": 3", "\"known\": 0"),
            ("\"l2\": 0", "\"l2\": 1"),
            ("\"999999\"", "\"000001\""),
            ("\"asOf\": \"2026", "\"asOf\": \"2024"),
            ("\"quantity\": null", "\"quantity\": \"0\""),
            ("\"value\": \"20\"", "\"value\": \"NaN\""),
            ("\"l2\": \"review\"", "\"l2\": \"usable\""),
        ] {
            let bad = original.replacingOccurrences(of: key, with: value)
            precondition(bad != original && (try? Snapshot.decode(Data(bad.utf8))) == nil, key)
        }
        let exports = try args.dropFirst(2).map { try Snapshot.read(from: URL(fileURLWithPath: $0)) }
        precondition(exports.count == 4)
        let current = exports[0]
        let balances = exports[1]
        let missing = exports[2]
        let earlier = exports[3]
        precondition(current.state == "partial" && current.positions.count == 3)
        precondition(!current.includesBalances && current.positions.allSatisfy { $0.quantity == nil })
        precondition(balances.includesBalances && balances.positions[0].quantity == "20")
        precondition(balances.nav == nil && balances.positions[0].weight == nil)
        precondition(missing.state == "unknown" && missing.coverage.known == nil && missing.history.isEmpty)
        precondition(earlier.coverage.l2 == 2 && earlier.history.isEmpty)
        precondition(
            earlier.positions[0].scenarios[1].price.usable && !current.positions[0].scenarios[1].price.usable)
        print("Read four CLI snapshots including the cutoff before the counterexample")
        print("Swift snapshot, presentation and invalid input checks passed")
    }
}
