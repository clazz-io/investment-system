import Foundation
import SwiftUI

@main
struct ReaderTests {
    @MainActor static func main() async throws {
        precondition(OverviewNumber.text(235000000, hidden: false, cents: true) == "¥2,350,000.00")
        precondition(OverviewNumber.text(-1200000, hidden: false, signed: true) == "−12,000")
        precondition(OverviewNumber.text(335000000, hidden: false, compact: true) == "335.00 万")
        precondition(OverviewNumber.text(2300000, hidden: false, signed: true, compact: true) == "+2.30 万")
        precondition(OverviewNumber.share(100, total: 400, hidden: false) == "25%")
        precondition(OverviewNumber.share(100, total: 400, hidden: true) == "••")
        precondition(OverviewNumber.text(nil, hidden: false) == "待核对")
        let args = CommandLine.arguments
        if args.count == 3 && args[1] == "--sync" {
            try await sync(URL(fileURLWithPath: args[2]))
            return
        }
        let sample = URL(fileURLWithPath: args[1])
        let d = try Snapshot.read(from: sample)
        precondition(d.positions.count == 3 && d.history.count == 1)
        precondition(d.coverage.l1 == 2 && d.coverage.l2 == 0)
        precondition(d.priorities.count == 1 && d.priorities[0].symbols.count == 2)
        let changesOnly = Snapshot.Priority(
            name: "演示", symbols: ["000001"], notes: [], actions: [:],
            changes: [.init(kind: "l2", before: "review", after: "usable", title: nil, symbols: ["000001"])])
        precondition(changesOnly.summary == "情景估值 · 待复核 → 有效")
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
        precondition(exports.count == 6)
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

        let backupDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: backupDir) }
        let store = Notebook(directory: backupDir)
        let reader = Reader(store: store)
        try reader.restore()
        precondition(reader.current == nil)
        let legacy = try Data(contentsOf: sample)
        let files = try args.dropFirst(2).map { try Data(contentsOf: URL(fileURLWithPath: $0)) }
        precondition(!d.watchIncluded && d.issuers.count == 1 && d.decisions.count == 1)
        precondition(d.decisions.first?.heading == "出货量低于预期")
        precondition(d.decisions.first?.changesJudgment == true)
        precondition(d.positions[1].scenarios[1].margin.value == "0")
        precondition(d.positions[0].needsNewValue && d.positions[1].needsNewValue)
        precondition(d.issuers[0].matches("出货") && d.issuers[0].matches("00001.HK"))
        let split = original.replacingOccurrences(
            of: "\"priorities\": [", with: "\"priorities\": [], \"omitted\": [")
        let unlinked = try Snapshot.decode(Data(split.utf8))
        precondition(unlinked.issuers.count == 2)  // same name, no explicit grouping
        precondition(current.schemaVersion == 2 && current.issuers.count == 1 && current.tasks.count == 1)
        precondition(current.issuers[0].subjects.count == 1)
        precondition(current.positions[0].scenarioContext?.run != current.positions[1].scenarioContext?.run)
        precondition(current.positions[0].scenarioContext?.quote?.price == "20")
        precondition(current.positions[1].scenarioContext?.quote?.price == "11")
        precondition(current.history[0].positions[0].thesisTitle == "Synthetic growth")
        precondition(current.history[0].positions[0].thesisStatus == "supported")
        precondition(current.positions[0].theses[0].status == "challenged")
        precondition(earlier.positions[0].rangeValid)
        precondition(current.positions[0].theses[0].sources?.first?.link == nil)
        let tracked = exports[4]
        precondition(tracked.watchIncluded && tracked.positions.isEmpty && tracked.issuers.count == 1)
        precondition(!tracked.issuers[0].owned && tracked.issuers[0].matches("Synthetic growth"))
        precondition(exports[5].schemaVersion == 1 && exports[5].history[0].positions[0].thesisTitle == nil)
        precondition(!exports[5].watchIncluded)
        // Recreate the market-only invalidation shape without changing any fair price.
        let record = try JSONSerialization.jsonObject(with: files[3]) as! [String: Any]
        var listing = (record["positions"] as! [[String: Any]])[0]
        var cases = listing["scenarios"] as! [[String: Any]]
        var oldMargin = cases[1]["margin"] as! [String: Any]
        oldMargin["usable"] = false
        oldMargin["reasons"] = ["new_market_data"]
        cases[1]["margin"] = oldMargin
        listing["scenarios"] = cases
        listing["l2"] = "review"
        let margin = try JSONDecoder().decode(
            Position.self, from: JSONSerialization.data(withJSONObject: listing))
        var empty = try JSONSerialization.jsonObject(with: files[2]) as! [String: Any]
        empty["state"] = "empty"
        empty["coverage"] = Dictionary(
            uniqueKeysWithValues: ["known", "l1", "l2", "revalue", "margin", "identity", "financial"].map {
                ($0, 0)
            })
        empty["limitations"] = [String]()
        empty["snapshotDate"] = "2025-01-03"
        empty["holdingsAsOf"] = "2025-01-03"
        let verifiedEmpty = try Snapshot.decode(JSONSerialization.data(withJSONObject: empty))
        precondition(
            verifiedEmpty.state == "empty" && verifiedEmpty.coverage.known == 0
                && missing.coverage.known == nil)
        precondition(margin.marginOnly && margin.rangeValid && !margin.needsNewValue)
        precondition(Display.amount("0", "元") == "0 元" && Display.amount(nil, "元") == "未知")
        try reader.install(legacy, mode: .demo)
        try reader.edit("demo only", company: d.issuers[0], selected: nil, original: nil)
        precondition(!store.exists)
        try reader.install(legacy, mode: .retained)
        precondition(reader.current!.notes.isEmpty)
        try reader.edit("legacy", company: d.issuers[0], selected: nil, original: nil)
        let old = reader.current!.notes[0]
        try reader.install(files[0], mode: .retained)
        let company = current.issuers[0]
        precondition(reader.current!.notes.isEmpty && reader.current!.archive.notes.count == 1)
        precondition(!reader.current!.matches(old, company))
        try reader.modify { $0.settings[current.accountScope!] = Preferences(alias: "合成账户", hidden: true) }
        try reader.edit("核对回款", company: company, selected: company.rows[0], original: nil)
        let note = reader.current!.notes[0]
        precondition(note.summary.contains("合成账户") && note.summary.contains("核对回款"))
        precondition(note.summary.contains("volume fell") && note.summary.contains("2025-01-03"))
        precondition(note.summary.contains("000001") && note.summary.contains("00001.HK"))
        try reader.markCopied([note])
        precondition(reader.current!.notes[0].copied != nil)
        precondition(reader.current!.data.tasks.count == 1 && reader.current!.archive.bytes == files[0])
        try reader.install(files[1], mode: .retained)
        precondition(!reader.current!.visibleBalances && reader.current!.matches(note, balances.issuers[0]))
        let savedData = try Data(contentsOf: store.url)
        for bad in [
            Data("{}".utf8), Data("{\"schemaVersion\":3}".utf8),
            Data(repeating: 0, count: Snapshot.limit + 1),
        ] {
            do {
                try reader.install(bad, mode: .retained)
                preconditionFailure("invalid import accepted")
            } catch is Snapshot.ImportError {}
            let existing = try Data(contentsOf: store.url)
            precondition(existing == savedData && reader.current!.notes.count == 1)
        }
        try reader.install(files[3], mode: .temporary)
        try reader.edit("temporary", company: earlier.issuers[0], selected: nil, original: nil)
        precondition(reader.current!.notes.count == 1 && reader.current!.notes[0].text == "temporary")
        let restored = Reader(store: store)
        try restored.restore()
        precondition(restored.current!.archive.bytes == files[1] && restored.current!.notes[0].copied != nil)
        precondition(restored.current!.preferences.alias == "合成账户")
        try restored.install(files[3], mode: .retained)
        precondition(
            !restored.current!.matches(note, earlier.issuers[0]) && restored.current!.archive.notes.count == 2
        )
        try restored.clear()
        precondition(
            !store.exists && restored.current == nil && FileManager.default.fileExists(atPath: sample.path))
        print("v1/v2 scope, financial display, handoff, cold start and import isolation passed")

        let june = try Data(
            contentsOf: sample.deletingLastPathComponent().appendingPathComponent("June.json"))
        let f = try Finance.decode(june)
        precondition(f.synthetic && f.net == 2_425_000 && f.cashChange == 270000 && f.surplus == 380000)
        precondition(f.payments[0].amount == 95000 && f.months == "4.86" && f.investmentChange == -10000)
        precondition(Finance.yuan(0, hidden: false) == "¥0" && Finance.yuan(nil, hidden: false) == "待核对")
        precondition(Finance.yuan(-1, hidden: false) == "−¥0.01" && Finance.yuan(1, hidden: true) == "••••")
        precondition(Finance.yuan(2_425_000, hidden: false) == "¥24,250")
        try restored.install([june, files[1]], mode: .retained)
        precondition(restored.desk!.tabs == [.overview, .finance, .investing, .plan, .ai])
        precondition(restored.desk!.hidden && !restored.current!.visibleBalances)
        precondition(restored.current!.data.nav == nil && restored.desk!.finance?.net == 2_425_000)
        precondition(restored.current!.data.snapshotDate != f.asOf)
        precondition(restored.desk!.queue == 1)
        try restored.conceal(false)
        precondition(restored.current!.visibleBalances && !restored.desk!.hidden)
        try restored.edit("Does volume recover?", company: company, selected: nil, original: nil)
        let output = restored.current!.notes.first!.summary
        precondition(
            !output.contains("24,250") && !output.contains("2425000") && !output.contains("2026-06-30"))
        let savedDesk = try Data(contentsOf: store.url)
        func changed(_ updates: [String: Any]) throws -> Data {
            var copy = try JSONSerialization.jsonObject(with: june) as! [String: Any]
            for (k, v) in updates { copy[k] = v }
            return try JSONSerialization.data(withJSONObject: copy)
        }
        for delta: [String: Any] in [
            ["net": 0], ["currency": "USD"], ["asOf": "2026-02-30"], ["asOf": "2026-04-30"],
            ["cashChange": 0], ["transferCash": 0], ["expenses": []], ["reserved": 0], ["safetyGap": true],
            ["unexplained": 1], ["investmentChange": 0], ["coverage": "partial"], ["net": NSNull()],
            ["months": "nan"], ["contract": "personal-finance.mobile.v2"], ["income": 2.25],
            ["payments": [["due": "2026-07-45", "amount": 95000]]],
        ] {
            let invalid = try changed(delta)
            precondition((try? Finance.decode(invalid)) == nil)
        }
        for bad in [
            [june, june], [files[1], files[1]], [june, files[1], files[0]], [june, Data()],
            [files[1], try changed(["net": 1])],
        ] {
            do {
                try restored.install(bad, mode: .retained)
                preconditionFailure("invalid pairing")
            } catch is Snapshot.ImportError {}
            let original = try Data(contentsOf: store.url)
            precondition(original == savedDesk && restored.current!.notes.count == 1)
        }
        let missingTotals = try changed([
            "net": NSNull(), "assets": NSNull(), "debt": NSNull(), "securities": NSNull(),
            "brokerCash": NSNull(), "brokerDebt": NSNull(), "netChange": NSNull(),
            "investmentChange": NSNull(), "revaluation": NSNull(), "unexplained": NSNull(),
            "coverage": "partial", "safetyGap": true, "months": NSNull(),
        ])
        try restored.install(missingTotals, mode: .temporary)
        precondition(
            restored.desk!.finance?.net == nil && restored.current == nil
                && restored.desk!.finance?.monthly == 371667)
        precondition(restored.desk!.tabs == [.overview, .finance, .investing, .plan, .ai])
        try restored.restore()
        precondition(
            restored.desk!.finance?.net == f.net && restored.current!.notes.count == 1
                && !restored.desk!.hidden)
        try restored.install(legacy, mode: .temporary)
        precondition(restored.desk?.finance == nil && restored.desk!.tabs.count == 5)
        try restored.install(june, mode: .retained)
        try restored.restore()
        precondition(restored.current == nil && restored.desk?.finance?.net == f.net)
        let series = try WealthSnapshot.decode(Data(contentsOf: sample.deletingLastPathComponent().appendingPathComponent("Journey.json")))
        precondition(series.demo && series.history.count == 14 && series.netFen?.value == 10406176)
        precondition(series.investment?.accounts.count == 2 && series.manifest["canPost"] == "false")
        print("Verified frozen multi-account demo, fourteen valuations and exact net")
        let ledgerURL = sample.deletingLastPathComponent().appendingPathComponent("Ledger.json")
        let ledgerData = try Data(contentsOf: ledgerURL)
        let ledger = try WealthLedger.decode(ledgerData)
        precondition(ledger.events.count == 12 && ledger.events.flatMap(\.postings).count == 25)
        precondition(ledger.amount(.net) == 1686000 && ledger.amount(.surplus) == 636000)
        precondition(ledger.amount(.cash) == 1486000 && ledger.amount(.cashFlow) == 436000)
        precondition(ledger.amount(.consumption) == 154000 && ledger.amount(.card) == 80000)
        precondition(ledger.events.compactMap { $0.metrics["credit_consumption"]?.value }
            == [-20000, 100000])
        precondition(ledger.account("bank")?.balance == 1364000)
        precondition(Fen.display(-1, hidden: false) == "−¥0.01")
        precondition(Fen.display(Decimal(string: "900719925474099301")!, hidden: false)
            == "¥9,007,199,254,740,993.01")
        let raw = String(decoding: ledgerData, as: UTF8.self)
        func replace(_ a: String, _ b: String) -> Data {
            precondition(raw.contains(a))
            return Data(raw.replacingOccurrences(of: a, with: b).utf8)
        }
        let originalDesk = try Data(contentsOf: store.url)
        for bad in [
            [ledgerData, june], [ledgerData, ledgerData],
            [replace("1686000", "1685999")], [replace("1364000", "1364001")],
            [replace(#""credit_consumption": "-20000""#, #""credit_consumption": "-20001""#)],
            [replace(#""amountFen": "1000000""#, #""amountFen": "1000001""#)],
            [replace("2026-01-31", "2026-02-30")], [replace("2026-01-01", "2026-01-08")],
            [replace(#""80000""#, "80000")], [replace("1686000", "NaN")],
            [replace("1686000", "1.686e6")], [replace("1686000", "01686000")],
            [replace(#""accountId": "card""#, #""accountId": "absent""#)],
        ] {
            do {
                try restored.install(bad, mode: .retained)
                preconditionFailure("Invalid ledger accepted")
            } catch is Snapshot.ImportError {}
            let after = try Data(contentsOf: store.url)
            precondition(after == originalDesk && restored.desk?.finance?.net == f.net)
        }
        let gap = replace("""
                "amountFen": "1686000",
                "gaps": []
        """, """
                "amountFen": null,
                "gaps": ["待核对账户"]
        """)
        try restored.install(gap, mode: .temporary)
        precondition(restored.desk?.ledger?.amount(.net) == nil && restored.desk!.hidden)
        precondition(restored.desk?.tabs == [.overview, .finance, .investing, .plan, .ai])
        try restored.install([ledgerData, files[1]], mode: .retained)
        try restored.restore()
        precondition(restored.desk!.hidden && !restored.current!.visibleBalances)
        precondition(restored.desk!.tabs == [.overview, .finance, .investing, .plan, .ai])
        precondition(restored.desk!.ledger?.amount(.net) == 1686000 && restored.current!.notes.count == 1)
        precondition(!restored.current!.notes[0].summary.contains("synthetic/card"))
        print("WealthOS M2 ledger, evidence, precision, masking and atomic import checks passed")
        try restored.clear()
        precondition(!store.exists && restored.desk == nil)
        print("Household, cash bridge, privacy, restore and mixed file checks passed")
        print("Swift snapshot, presentation and invalid input checks passed")
    }

    @MainActor static func sync(_ file: URL) async throws {
        let lines = try String(contentsOf: file, encoding: .utf8).split(separator: "\n")
        let token = String(lines[1])
        let origin = "http://127.0.0.1:\(lines[0])"
        for invalid in ["http://example.com", "https://user@host", origin + "/other",
                        origin + "?token=oops", origin + "#part", "http://127.0.0.1.example.com:80"] {
            precondition((try? LedgerClient(address: invalid, token: token)) == nil)
        }
        precondition((try? LedgerClient(address: origin, token: token + "\n")) == nil)
        let client = try LedgerClient(address: origin, token: token)
        let spaces = try await client.spaces()
        precondition(spaces.count == 1)
        let id = spaces[0].id
        let profile = client.profile(space: id, remember: false)
        let first = try await client.read(space: id, after: nil, wait: false)!
        precondition(first.ledger?.report.version == "22" && first.hidden)
        for (after, expected) in [(24, SyncError.rollback), (25, .mismatch), (26, .invalid),
                                  (27, .oversized), (28, .rollback), (29, .unavailable),
                                  (33, .invalid), (34, .invalid), (35, .invalid)] {
            do {
                _ = try await client.read(space: id, after: UInt64(after), wait: false)
                preconditionFailure("invalid response accepted")
            } catch let error as SyncError { precondition(error == expected) }
        }
        let beforeFX = try await client.read(space: id, after: 30, wait: false)!.wealth!
        let afterFX = try await client.read(space: id, after: 31, wait: true)!.wealth!
        precondition(beforeFX.ledger.report.version == afterFX.ledger.report.version)
        precondition(beforeFX.netFen?.value == 1716000 && afterFX.netFen?.value == 1726000)
        precondition(afterFX.investment?.accounts.first?.positions.first?.symbol == "00700")
        precondition(afterFX.follows(beforeFX) && !beforeFX.follows(afterFX))
        precondition(HouseholdPlan.cents("1.09") == "109" && HouseholdPlan.cents("3.005") == nil)
        let plan = HouseholdPlan(month: "2026-01", budgetFen: "12000", goalFen: "2000000",
                                 reservedFen: "65000", due: "2026-02-15", essentialFen: "360000", shockPct: "20")
        let version = try await client.save(plan, space: id)
        precondition(version == "33")
        let answer = try await client.insight(space: id, version: "32", topic: "spending", useModel: false)
        precondition(!answer.configured && answer.evidence == ["book"])
        do {
            _ = try await client.insight(space: id, version: "33", topic: "spending", useModel: false)
            preconditionFailure("stale AI evidence accepted")
        } catch SyncError.mismatch {}
        let book = first.ledger!
        let commandID = UUID()
        let expense = try JournalCommand.journal(id: commandID, day: "2026-01-13", label: "早餐",
                                                 amount: "1250", from: book.account("bank")!, to: book.account("dining")!)
        let created = try await client.post(expense, space: id)
        let replay = try await client.post(expense, space: id)
        precondition(created.created && !replay.created && replay.id == created.id)
        do {
            let conflict = try JournalCommand.journal(id: commandID, day: "2026-01-13", label: "另一笔",
                                                      amount: "1250", from: book.account("bank")!, to: book.account("dining")!)
            _ = try await client.post(conflict, space: id)
            preconditionFailure("changed command was replayed")
        } catch SyncError.conflict {}
        let balance = try JournalCommand.opening(id: UUID(), account: book.account("card")!, day: "2026-01-01",
                                                amount: "305", reason: "合成对账", version: "22")
        let balanceReceipt = try await client.post(balance, space: id)
        precondition(balanceReceipt.created)
        let unchanged = try await client.read(space: id, after: 23, wait: false)
        precondition(unchanged == nil)
        let reader = Reader(store: Notebook(directory: file.deletingLastPathComponent()))
        precondition(!reader.store.exists)
        reader.isForeground = false
        try reader.connect(profile, first: first)
        precondition(reader.syncState == .paused && reader.desk?.ledger?.amount(.net) == 1686000)
        reader.isForeground = true
        try reader.conceal(false)
        reader.active = 1
        reader.refreshSync()
        for _ in 0..<80 where reader.syncState != .retrying {
            try await Task.sleep(nanoseconds: 25_000_000)
        }
        precondition(reader.syncState == .retrying && reader.desk?.ledger?.report.version == "22")
        for _ in 0..<150 where reader.desk?.ledger?.report.version != "23" {
            try await Task.sleep(nanoseconds: 40_000_000)
        }
        precondition(reader.desk?.ledger?.amount(.net) == 1684750)
        precondition(reader.active == 1 && reader.desk?.hidden == false)
        reader.pauseSync()
        precondition(reader.syncState == .paused)
        reader.refreshSync()
        reader.disconnect()
        try await Task.sleep(nanoseconds: 100_000_000)
        precondition(reader.desk == nil && reader.connection == nil && !reader.store.exists)
        let revoked = client.profile(space: UUID(), remember: false)
        do {
            try reader.connect(revoked, first: first)
            preconditionFailure("cross-space connection")
        } catch SyncError.mismatch {}
        let denied = try LedgerClient(address: origin, token: String(token.reversed()))
        try reader.connect(denied.profile(space: id, remember: false), first: first)
        for _ in 0..<80 where reader.connection != nil {
            try await Task.sleep(nanoseconds: 25_000_000)
        }
        precondition(reader.connection == nil && reader.problem == SyncError.unauthorized.message)
        print("Wealth sync: ledger, FX-only revision, plan, AI scope, journal replay, retry, cancellation and revocation passed")
    }
}
