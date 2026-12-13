import SwiftUI

private struct PlanScenario {
    let cash: Decimal?
    let essential: Decimal?
    let surplusBudget: Decimal?
    let exposed: Decimal?
    let loss: Decimal?
    let stressed: Decimal?
    let goalGap: Decimal?

    init(_ plan: HouseholdPlan, snapshot: WealthSnapshot) {
        let liquid = snapshot.ledger.amount(.cash)
        let reserved = Decimal(string: plan.reservedFen)
        cash = reserved.flatMap { r in liquid.map { $0-r } }
        essential = Decimal(string: plan.essentialFen)
        let consumption = snapshot.ledger.amount(.consumption)
        let budget = Decimal(string: plan.budgetFen)
        surplusBudget = snapshot.ledger.report.from.prefix(7) == plan.month
            ? budget.flatMap { limit in consumption.map { limit - $0 } } : nil
        let positions = snapshot.investment?.accounts.flatMap(\.positions) ?? []
        if snapshot.investment?.status == "verified" && !positions.isEmpty &&
            positions.allSatisfy({ $0.marketFen != nil }) {
            exposed = positions.compactMap(\.marketFen?.value).reduce(0,+)
        } else { exposed = nil }
        if let exposed, let pct = Decimal(string: plan.shockPct) {
            var drop = exposed * pct / 100
            var adjusted = Decimal.zero
            NSDecimalRound(&adjusted, &drop, 0, .bankers)
            loss = adjusted
            stressed = snapshot.netFen.map { $0.value - adjusted }
        } else { loss = nil; stressed = nil }
        goalGap = Decimal(string: plan.goalFen).flatMap { target in
            snapshot.netFen.map { max(0, target - $0.value) }
        }
    }

    var months: String? {
        guard let essential, essential > 0, let cash else { return nil }
        var value = max(0, cash) / essential
        var result = Decimal.zero
        NSDecimalRound(&result, &value, 2, .down)
        return NSDecimalNumber(decimal: result).stringValue + " 个月"
    }
}

private struct PlanInputs {
    var month, budget, goal, reserved, due, essential, shock: String

    init(_ snapshot: WealthSnapshot) {
        let plan = snapshot.plan
        func yuan(_ text: String?) -> String {
            guard let text, let n = Decimal(string: text) else { return "" }
            return NSDecimalNumber(decimal: n / 100).stringValue
        }
        month = plan?.month ?? String(snapshot.ledger.report.to.prefix(7))
        budget = yuan(plan?.budgetFen)
        goal = yuan(plan?.goalFen)
        reserved = yuan(plan?.reservedFen)
        due = plan?.due ?? snapshot.ledger.report.to
        essential = yuan(plan?.essentialFen)
        shock = plan?.shockPct ?? ""
    }

    var value: HouseholdPlan? {
        guard let budgetFen = HouseholdPlan.cents(budget),
              let goalFen = HouseholdPlan.cents(goal),
              let reservedFen = HouseholdPlan.cents(reserved),
              let essentialFen = HouseholdPlan.cents(essential) else { return nil }
        let plan = HouseholdPlan(month: month, budgetFen: budgetFen, goalFen: goalFen,
                                 reservedFen: reservedFen, due: due, essentialFen: essentialFen, shockPct: shock)
        return plan.valid ? plan : nil
    }
}

struct PlanView: View {
    @EnvironmentObject private var reader: Reader
    let desk: Desk

    var body: some View {
        if let report = desk.wealth {
            if desk.hidden {
                Page { Reveal() }.navigationTitle("规划")
            } else { PlanForm(report: report) }
        } else if let finance = desk.finance {
            Reserves(finance: finance)
        } else {
            MissingArea(title: "规划", message: "连接财富空间可试算并保存预算、目标和到期付款。")
        }
    }
}

private struct PlanForm: View {
    let report: WealthSnapshot
    @EnvironmentObject private var reader: Reader
    @State private var inputs: PlanInputs
    @State private var message = ""
    @State private var saving = false
    @State private var task: Task<Void, Never>?

    init(report: WealthSnapshot) {
        self.report = report
        _inputs = State(initialValue: PlanInputs(report))
    }

    var body: some View {
        Page {
            Heading(title: inputs.value == report.plan && report.plan != nil ? "已保存的计划" : "试算计划",
                    detail: "人民币 · 元")
            VStack(spacing: 0) {
                line("预算月份", "YYYY-MM", $inputs.month)
                line("消费预算", "本月消费上限", $inputs.budget)
                line("净值目标", "希望达到的金额", $inputs.goal)
                line("付款到期日", "YYYY-MM-DD", $inputs.due)
                line("到期预留", "尚需支付的金额", $inputs.reserved)
                line("必要月支出", "每月必要开销", $inputs.essential)
                line("证券跌幅", "0–100 整数百分比", $inputs.shock)
            }.modifier(Panel())
            if let plan = inputs.value {
                let result = PlanScenario(plan, snapshot: report)
                if let profile = reader.connection, report.writable {
                    Button { save(profile, plan) } label: {
                        ActionLabel(text: saving ? "正在保存" : "保存到当前空间")
                    }.buttonStyle(.plain).disabled(saving || reader.syncState != .current)
                    if !message.isEmpty { Notice(text: message) }
                } else { Notice(text: "只读试算不会写入空间。保存需要在线写入授权。") }
                Heading(title: "预算与储备")
                VStack(spacing: 0) {
                    Pair(key: "消费预算剩余", value: reader.display(result.surplusBudget))
                    Pair(key: "净值目标差额", value: reader.display(result.goalGap))
                    Pair(key: "付款后可用现金", value: reader.display(result.cash))
                    if let months = result.months { Pair(key: "零收入情景", value: months) }
                    else { Notice(text: "需要已核实的流动资金和正数月支出。", warning: true) }
                    NavigationLink("核对现金与消费来源") { LedgerSpending(ledger: report.ledger) }
                }.modifier(Panel())
                Notice(text: "按预算月已入账净消费计算。现金扣除到期预留后，再除以必要月支出。")
                Heading(title: "压力测试")
                Pair(key: "证券市值", value: reader.display(result.exposed))
                Pair(key: "假设下跌 \(plan.shockPct)% 的损失", value: reader.display(result.loss))
                Pair(key: "压力情景净资产", value: reader.display(result.stressed))
                Notice(text: result.stressed == nil
                       ? "需要完整、已核验的证券市值和综合净资产。"
                       : "保持汇率和负债不变，只调整证券市值。这是情景试算，无法预测市场。")
            } else {
                Notice(text: "请填写有效日期和全部假设。金额最多两位小数，未知值请保留空白。")
            }
        }.navigationTitle("规划").onDisappear { task?.cancel() }
    }

    private func line(_ name: String, _ placeholder: String, _ binding: Binding<String>) -> some View {
        HStack {
            Text(name).font(.subheadline)
            TextField(placeholder, text: binding).multilineTextAlignment(.trailing)
                .accessibilityLabel(name).monospacedDigit()
        }.frame(minHeight: 46)
    }

    private func save(_ profile: SyncProfile, _ plan: HouseholdPlan) {
        saving = true
        message = ""
        task = Task { @MainActor in
            defer { saving = false }
            do {
                let version = try await profile.client().save(plan, space: profile.space)
                guard !Task.isCancelled, reader.connection?.id == profile.id else { return }
                message = "服务已保存，正在核对财富 v" + version
                reader.refreshSync()
            } catch {
                guard !Task.isCancelled, reader.connection?.id == profile.id else { return }
                let issue = error as? SyncError ?? .unavailable
                if issue == .unauthorized { reader.disconnect(); reader.problem = issue.message }
                else { message = issue.message }
            }
        }
    }
}

private struct Reveal: View {
    @EnvironmentObject private var reader: Reader
    var body: some View {
        Notice(text: "金额保护已开启。显示后可查看当前空间的完整资料。")
        Button("显示金额") { reader.perform { try reader.conceal(false) } }
    }
}

struct InsightsView: View {
    @EnvironmentObject private var reader: Reader
    let desk: Desk
    @State private var topic = "spending"
    @State private var reply: Insight?
    @State private var errorMessage = ""
    @State private var busy = false
    @State private var job: Task<Void, Never>?
    private let topics = [
        ("spending", "本月主要花在哪里？"),
        ("cash", "为什么现金减少和消费不同？"),
        ("change", "净资产为什么变化？"),
        ("review", "哪些持仓需要复核？"),
    ]

    var body: some View {
        if let profile = reader.connection, let report = desk.wealth {
            Page {
                if desk.hidden { Reveal() }
                else {
                    Tag(label: "只读分析 · 财富 v" + report.version)
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(topics, id: \.0) { key, label in
                            Button {
                                topic = key
                                request(profile, report)
                            } label: {
                                HStack {
                                    Text(label)
                                    Spacer()
                                    if key == topic { Image(systemName: "checkmark") }
                                }.frame(minHeight: 46).contentShape(Rectangle())
                            }.buttonStyle(.plain).accessibilityIdentifier("insight." + key)
                        }
                    }.modifier(Panel()).disabled(busy)
                    if busy { ProgressView("正在核对数据来源") }
                    else if !errorMessage.isEmpty { Notice(text: errorMessage, warning: true) }
                    else if let reply {
                        Tag(label: reply.configured ? "模型已配置 · " + (reply.model ?? "") : "模型未配置 · 财务工具结果")
                        if reply.state == "completed" { Text("已生成模型解读").font(.footnote) }
                        if reply.state == "unavailable" { Notice(text: "模型暂不可用，以下为财务工具结果。", warning: true) }
                        Text(reply.answer).lineSpacing(5).textSelection(.enabled)
                        if reply.configured {
                            Button("请求模型解读") { request(profile, report, useModel: true) }
                            Notice(text: "将由服务端向所配置的模型提交本次分析所需的资料。")
                        }
                        Limits(values: reply.gaps)
                        Heading(title: "来源与时点", detail: reply.asOf)
                        ForEach(Array(reply.evidence.enumerated()), id: \.offset) { _, source in
                            Text(source).font(.footnote).readingSecondary()
                        }
                        NavigationLink("核对净值来源") { ProjectionProof(snapshot: report) }
                    }
                }
            }.navigationTitle("AI")
                .onAppear { if !desk.hidden && reply == nil { request(profile, report) } }
                .onChange(of: desk.hidden) { _, hidden in
                    if hidden { job?.cancel(); reply = nil }
                    else { request(profile, report) }
                }
                .onDisappear { job?.cancel() }
        } else {
            MissingArea(title: "AI", message: "需要连接已授权的财富空间。离线资料不会发送到模型。")
        }
    }

    private func request(_ profile: SyncProfile, _ report: WealthSnapshot, useModel: Bool = false) {
        job?.cancel()
        errorMessage = ""
        busy = true
        reply = nil
        let choice = topic
        job = Task { @MainActor in
            defer { if !Task.isCancelled { busy = false } }
            do {
                let response = try await profile.client().insight(
                    space: profile.space, version: report.version, topic: choice, useModel: useModel)
                guard !Task.isCancelled, reader.connection?.id == profile.id,
                      reader.desk?.wealth?.version == report.version else { return }
                reply = response
            } catch {
                guard !Task.isCancelled, reader.connection?.id == profile.id else { return }
                let issue = error as? SyncError ?? .unavailable
                if issue == .unauthorized { reader.disconnect(); reader.problem = issue.message }
                else { errorMessage = issue == .mismatch ? "分析版本已变化，请等待同步后重试。" : issue.message }
            }
        }
    }
}
