import Foundation

// Opt-in acceptance against a dedicated disposable WealthOS development space.
// The input file contains the numeric loopback port and a single-use synthetic owner token.
@main
struct LiveCommands {
    enum Check: Error { case invocation, target, missing, balance, replay, plan, insights }

    static func main() async throws {
        let args = CommandLine.arguments
        guard args.count == 3, args[1] == "--write-v1" else { throw Check.invocation }
        let path = URL(fileURLWithPath: args[2])
        let attributes = try FileManager.default.attributesOfItem(atPath: path.path)
        guard attributes[.type] as? FileAttributeType == .typeRegular,
              attributes[.posixPermissions] as? Int == 0o600 else { throw Check.invocation }
        let lines = try String(contentsOf: path, encoding: .utf8).split(separator: "\n")
        guard lines.count == 2, let port = UInt16(lines[0]), port > 0 else { throw Check.invocation }
        let client = try LedgerClient(address: "http://127.0.0.1:\(port)", token: String(lines[1]))
        let spaces = try await client.spaces()
        guard spaces.count == 1, let space = spaces.first, space.name == "Swift V1 synthetic" else {
            throw Check.target
        }
        func read() async throws -> WealthSnapshot {
            guard let desk = try await client.read(space: space.id, after: nil, wait: false),
                  let snapshot = desk.wealth, snapshot.writable, snapshot.demo,
                  snapshot.ledger.space.name == space.name else { throw Check.target }
            return snapshot
        }
        var view = try await read()
        guard view.ledger.report.accounts.isEmpty, view.ledger.events.isEmpty,
              view.investment == nil, view.plan == nil else { throw Check.target }

        @discardableResult
        func post(_ command: JournalCommand) async throws -> JournalReceipt {
            let receipt = try await client.post(command, space: space.id)
            guard receipt.created else { throw Check.replay }
            return receipt
        }
        for (id, name, group) in [("bank", "合成银行", "LIQUID"), ("wallet", "合成钱包", "LIQUID"),
                                   ("expense", "合成餐饮", "CONSUMPTION"), ("salary", "合成薪资", "REVENUE")] {
            try await post(.account(id: id, label: name, group: group))
        }
        view = try await read()
        guard view.netFen == nil,
              let bank = view.ledger.account("bank"), let wallet = view.ledger.account("wallet"),
              let expense = view.ledger.account("expense"), let salary = view.ledger.account("salary")
        else { throw Check.missing }
        print("PASS Swift created accounts, missing opening stays unknown")

        for (account, value) in [(bank, "10000"), (wallet, "0"), (bank, "12000")] {
            let declaration = try JournalCommand.opening(id: UUID(), account: account, day: "2026-01-01",
                                                       amount: value, reason: "合成余额核实", version: view.ledger.report.version)
            try await post(declaration)
            view = try await read()
        }
        guard view.netFen?.value == 12000, view.ledger.amount(.cashFlow) == 0 else { throw Check.balance }
        print("PASS Swift confirmed and corrected opening without liquid flow")

        let payment = try JournalCommand.journal(id: UUID(), day: "2026-01-02", label: "合成早饭",
                                                amount: "1250", from: bank, to: expense)
        let posted = try await post(payment)
        let replay = try await client.post(payment, space: space.id)
        guard !replay.created, replay.id == posted.id else { throw Check.replay }
        try await post(.journal(id: UUID(), day: "2026-01-03", label: "合成薪资",
                                amount: "2000", from: salary, to: bank))
        let refund = try await post(.journal(id: UUID(), day: "2026-01-04", label: "合成退款",
                                             amount: "250", from: expense, to: bank))
        try await post(.journal(id: UUID(), day: "2026-01-05", label: "合成内部划转",
                                amount: "1000", from: bank, to: wallet))
        view = try await read()
        guard view.netFen?.value == 13000, view.ledger.amount(.consumption) == 1000,
              view.ledger.amount(.cashFlow) == 1000,
              let event = view.ledger.events.first(where: { $0.id == refund.id }) else { throw Check.balance }
        try await post(.reversal(id: UUID(), day: "2026-01-06", reason: "冲销合成退款", event: event))
        view = try await read()
        guard view.netFen?.value == 12750, view.ledger.amount(.consumption) == 1250,
              view.ledger.amount(.cashFlow) == 750, view.ledger.amount(.surplus) == 750,
              view.ledger.account("wallet")?.balance == 1000 else { throw Check.balance }
        print("PASS Swift expense, replay, income, refund, wallet transfer, reversal and net 12750 fen")

        let plan = HouseholdPlan(month: "2026-01", budgetFen: "2200", goalFen: "20000",
                                 reservedFen: "500", due: "2026-01-17", essentialFen: "3000", shockPct: "15")
        let version = try await client.save(plan, space: space.id)
        let updated = try await read()
        guard updated.follows(view), updated.version == version, updated.plan == plan,
              updated.ledger.report.version == view.ledger.report.version,
              updated.netFen == view.netFen else { throw Check.plan }
        for topic in ["spending", "cash", "change", "review"] {
            let tool = try await client.insight(space: space.id, version: version, topic: topic, useModel: false)
            guard !tool.evidence.isEmpty, !tool.answer.isEmpty || !tool.gaps.isEmpty else { throw Check.insights }
        }
        print("PASS Swift saved plan, unchanged ledger, four read-only insights bound to wealth v" + version)
    }
}
