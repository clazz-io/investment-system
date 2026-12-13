import SwiftUI

struct JournalReceipt: Decodable {
    let id: String
    let created: Bool
}

// An immutable user-confirmed command. A timeout can only replay the same source reference.
struct JournalCommand {
    let path: String
    let body: Data
    let summary: String

    private init<T: Encodable>(_ path: String, _ item: T, _ summary: String) throws {
        self.path = path
        self.body = try JSONEncoder().encode(item)
        self.summary = summary
    }

    static func account(id: String, label: String, group: String) throws -> Self {
        try Self("accounts", ["id": id, "label": label, "group": group], "新建「" + label + "」")
    }

    static func opening(id: UUID, account: WealthLedger.Account, day: String, amount: String,
                        reason: String, version: String) throws -> Self {
        let signed = account.credit && amount != "0" ? "-" + amount : amount
        return try Self("openings", ["accountId": account.id, "commandId": id.uuidString.lowercased(),
                                     "openingOn": day, "openingFen": signed, "version": version,
                                     "reason": reason],
                        account.name + " · " + day + " 期初 " + Fen.display(Decimal(string: amount), hidden: false))
    }

    static func journal(id: UUID, day: String, label: String, amount: String,
                        from: WealthLedger.Account, to: WealthLedger.Account) throws -> Self {
        struct Entry: Encodable {
            let sourceRef, bookedOn, label: String
            let kind = "JOURNAL"
            let postings: [[String: String]]
        }
        guard to.id != from.id, amount != "0" else { throw SyncError.rejected }
        let entry = Entry(sourceRef: "mobile/" + id.uuidString.lowercased(), bookedOn: day, label: label,
                          postings: [["accountId": to.id, "amountFen": amount],
                                     ["accountId": from.id, "amountFen": "-" + amount]])
        return try Self("events", entry, "\(day) · \(label)\n\(from.name) → \(to.name) · " +
                        Fen.display(Decimal(string: amount), hidden: false))
    }

    static func reversal(id: UUID, day: String, reason: String, event: WealthLedger.Event) throws -> Self {
        try Self("reversals", ["sourceRef": "mobile/" + id.uuidString.lowercased(), "bookedOn": day,
                               "label": reason, "originalId": event.id],
                 "\(day) 冲销「\(event.label)」，原凭证将保留。")
    }
}

struct JournalTools: View {
    @EnvironmentObject private var reader: Reader
    let snapshot: WealthSnapshot

    var body: some View {
        if snapshot.writable {
            if reader.desk?.hidden == true {
                Button("显示金额以编辑账本") { reader.perform { try reader.conceal(false) } }
                    .frame(minHeight: 44)
            } else {
                HStack {
                    NavigationLink("新建账户或类别") { JournalEditor(snapshot: snapshot, action: .account) }
                        .accessibilityIdentifier("journal.new")
                    Spacer()
                    if !snapshot.ledger.report.accounts.isEmpty {
                        NavigationLink("期初") { JournalEditor(snapshot: snapshot, action: .opening) }
                            .accessibilityIdentifier("journal.opening")
                        NavigationLink("记一笔") { JournalEditor(snapshot: snapshot, action: .entry) }
                            .buttonStyle(.borderedProminent).accessibilityIdentifier("journal.add")
                    }
                }.padding(.horizontal, 20).frame(minHeight: 46)
                    .disabled(reader.syncState != .current)
            }
        } else {
            Tag(label: "当前空间只读").font(.footnote).frame(minHeight: 30)
        }
    }
}

struct JournalEditor: View {
    enum Action {
        case account, opening, entry, reversal(WealthLedger.Event)
        var name: String {
            switch self {
            case .account: "新建账户或类别"
            case .opening: "确认或修订期初"
            case .entry: "记一笔"
            case .reversal: "冲销记录"
            }
        }
    }
    enum Flow: String, CaseIterable {
        case spend = "支出", income = "收入", refund = "退款", transfer = "转账与还款"
        var from: String {
            switch self {
            case .spend: "付款账户"
            case .income: "收入类别"
            case .refund: "原支出类别"
            case .transfer: "转出账户"
            }
        }
        var to: String {
            switch self {
            case .spend: "支出类别"
            case .income, .refund: "收款账户"
            case .transfer: "转入或还款账户"
            }
        }
    }

    @EnvironmentObject private var reader: Reader
    @Environment(\.dismiss) private var dismiss
    let snapshot: WealthSnapshot
    let action: Action
    @State private var label = ""
    @State private var flow = Flow.spend
    @State private var group = "LIQUID"
    @State private var from = ""
    @State private var to = ""
    @State private var amount = ""
    @State private var date = Date()
    @State private var draft = UUID()
    @State private var pending: JournalCommand?
    @State private var confirm = false
    @State private var sending = false
    @State private var uncertain = false
    @State private var message = ""
    @State private var work: Task<Void, Never>?

    private static let groups = [
        ("LIQUID", "银行或钱包"), ("CREDIT_CARD", "信用卡"), ("DEBT", "其他借款"),
        ("INVESTMENT", "证券入金账户"), ("OTHER_ASSET", "其他资产"),
        ("CONSUMPTION", "生活支出类别"), ("FINANCE_FEE", "财务费用类别"), ("REVENUE", "收入类别"),
    ]

    private var day: String {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(identifier: "Asia/Shanghai")
        format.dateFormat = "yyyy-MM-dd"
        return format.string(from: date)
    }
    private var accounts: [WealthLedger.Account] { snapshot.ledger.report.accounts }
    private var balances: [WealthLedger.Account] {
        accounts.filter { ["ASSET", "LIABILITY"].contains($0.accountClass) }
    }
    private var expenses: [WealthLedger.Account] { accounts.filter { $0.accountClass == "EXPENSE" } }

    private var choices: ([WealthLedger.Account], [WealthLedger.Account]) {
        switch flow {
        case .spend: (balances, expenses)
        case .income: (accounts.filter { $0.accountClass == "INCOME" }, balances)
        case .refund: (expenses, balances)
        case .transfer: (balances, balances.filter { $0.id != from })
        }
    }

    private func picker(_ title: String, _ selection: Binding<String>, _ rows: [WealthLedger.Account]) -> some View {
        Picker(title, selection: selection) {
            Text(rows.isEmpty ? "请先建账" : "请选择").tag("")
            ForEach(rows) { account in Text(account.name).tag(account.id) }
        }
    }

    var body: some View {
        Form {
            Section(snapshot.ledger.space.name) {
                inputs
            }.disabled(sending || uncertain)
            Section {
                if !message.isEmpty { Notice(text: message, warning: true) }
                Button(uncertain ? "重试同一笔" : "核对并提交") {
                    do {
                        if !uncertain { pending = try request() }
                        confirm = true
                    } catch { message = "请核对账户、日期、金额和说明。金额最多两位小数。" }
                }.disabled(sending || reader.syncState != .current)
                    .accessibilityIdentifier("journal.submit")
            } footer: {
                Text("仅在确认时提交。已入账记录只能通过冲销更正，导入和对账请使用 Web 工作台。")
            }
        }.formStyle(.grouped).navigationTitle(action.name).inlineTitle()
            .confirmationDialog("确认「\(snapshot.ledger.space.name)」的操作？",
                                isPresented: $confirm, titleVisibility: .visible) {
                Button("确认提交") { submit() }
                Button("取消", role: .cancel) {}
            } message: { Text(pending?.summary ?? "") }
            .onDisappear { work?.cancel() }
    }

    @ViewBuilder private var inputs: some View {
        switch action {
        case .account:
            Picker("类型", selection: $group) {
                ForEach(Self.groups, id: \.0) { code, name in Text(name).tag(code) }
            }
            TextField("账户或类别名称", text: $label)
            Text("资产和负债账户建好后，请通过「期初」确认起始余额。未确认前相关汇总会显示缺口。")
                .font(.footnote).readingSecondary()
        case .opening:
            picker("账户", $from, balances)
            dayField
            TextField("期初本金或欠款 · 元", text: $amount)
            TextField("确认或修订的依据", text: $label)
            Text("填写完整期初余额或欠款，欠款以正数填写。期初日不能晚于该账户的首笔日常流水。")
                .font(.footnote).readingSecondary()
        case .entry:
            Picker("业务", selection: $flow) {
                ForEach(Flow.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }.onChange(of: flow) { _, _ in from = ""; to = "" }
            picker(flow.from, $from, choices.0).onChange(of: from) { _, _ in to = "" }
            picker(flow.to, $to, choices.1)
            TextField("人民币元", text: $amount)
            TextField("摘要", text: $label)
            dayField
        case .reversal(let event):
            Pair(key: "原流水", value: event.label)
            Pair(key: "原记账日", value: event.bookedOn)
            dayField
            TextField("冲销原因", text: $label)
        }
    }

    private var dayField: some View {
        DatePicker("记账日 · 北京时间", selection: $date, displayedComponents: .date)
            .environment(\.timeZone, TimeZone(identifier: "Asia/Shanghai") ?? .current)
    }

    private func request() throws -> JournalCommand {
        guard let note = label.trimmingCharacters(in: .whitespacesAndNewlines).nonempty,
              note.count <= 100 else { throw SyncError.rejected }
        switch action {
        case .account:
            return try .account(id: draft.uuidString.lowercased(), label: note, group: group)
        case .opening:
            guard let selected = balances.first(where: { $0.id == from }),
                  let n = HouseholdPlan.cents(amount), n.count <= 18 else { throw SyncError.rejected }
            return try .opening(id: draft, account: selected, day: day, amount: n, reason: note,
                                version: snapshot.ledger.report.version)
        case .entry:
            guard let origin = choices.0.first(where: { $0.id == from }),
                  let destination = choices.1.first(where: { $0.id == to }),
                  let n = HouseholdPlan.cents(amount), n.count <= 18 else { throw SyncError.rejected }
            return try .journal(id: draft, day: day, label: note, amount: n, from: origin, to: destination)
        case .reversal(let event):
            guard day >= event.bookedOn else { throw SyncError.rejected }
            return try .reversal(id: draft, day: day, reason: note, event: event)
        }
    }

    private func submit() {
        guard !sending, snapshot.writable, reader.desk?.wealth?.version == snapshot.version,
              let profile = reader.connection, let pending else { return }
        sending = true
        message = ""
        work = Task { @MainActor in
            defer { sending = false }
            do {
                _ = try await profile.client().post(pending, space: profile.space)
                guard !Task.isCancelled, reader.connection?.id == profile.id else { return }
                reader.refreshSync()
                dismiss()
            } catch {
                guard !Task.isCancelled, reader.connection?.id == profile.id else { return }
                let issue = error as? SyncError ?? .unavailable
                if issue == .unauthorized {
                    reader.disconnect()
                    reader.problem = issue.message
                } else if [.forbidden, .conflict, .rejected].contains(issue) {
                    message = issue.message
                } else {
                    uncertain = true
                    message = "提交结果未确认。可重试原请求，或返回核对流水。请勿重新录入。"
                }
            }
        }
    }
}
