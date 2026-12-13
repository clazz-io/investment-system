import SwiftUI

enum PositionFilter: String, CaseIterable {
    case all = "全部"
    case review = "待复核"
    case unidentified = "待核实"
    func includes(_ row: Position) -> Bool {
        switch self {
        case .all: true
        case .review: row.name != nil && row.needsReview
        case .unidentified: row.name == nil
        }
    }
}

struct Positions: View {
    let reading: Reading
    @State var filter = PositionFilter.all
    @State private var query = ""
    var body: some View {
        let model = reading.data
        let companies = model.issuers
        let rows = model.positions.filter { filter.includes($0) && $0.matches(query) }
        Page {
            Scope(reading: reading)
            if model.state == "unknown" {
                Notice(text: "这份资料无法确认账户持仓。", warning: true)
            } else if model.state == "empty" {
                Text("截至持仓日，账户空仓")
            } else {
                if model.includesBalances {
                    Pair(key: "账户净值", value: reading.visibleBalances ? Display.amount(model.nav, "元") : "已隐藏")
                }
                Choices(
                    titles: PositionFilter.allCases.map(\.rawValue),
                    selection: Binding(
                        get: { PositionFilter.allCases.firstIndex(of: filter) ?? 0 },
                        set: { filter = PositionFilter.allCases[$0] }))
                if rows.isEmpty { Notice(text: "没有匹配的持仓。试试其他代码或筛选条件。") }
                ForEach(rows.indices, id: \.self) { i in
                    let row = rows[i]
                    NavigationLink {
                        if let c = companies.first(where: { $0.id == model.groupID(row) }) {
                            CompanyDetail(company: c, selected: row, section: 1)
                        } else {
                            IdentityGap(row: row, reading: reading)
                        }
                    } label: {
                        SecurityRow(row: row, balances: reading.visibleBalances)
                    }.buttonStyle(.plain).accessibilityIdentifier("holding." + row.symbol)
                    Divider()
                }
            }
            if !model.includesBalances { Text("未导出金额和数量").font(.footnote).readingSecondary() }
            Limits(values: model.limitations)
        }.navigationTitle("持仓").searchable(text: $query, prompt: "公司、代码或市场")
    }
}

struct IdentityGap: View {
    let row: Position
    let reading: Reading
    var body: some View {
        Page {
            Scope(reading: reading)
            Text(row.symbol).font(.title.bold())
            Text("公司身份未确认").font(.title3.weight(.medium))
            Pair(key: "市场", value: row.marketLabel)
            Pair(key: "公司", value: "未知")
            if reading.visibleBalances { Pair(key: "持仓数量", value: Display.amount(row.quantity, "股")) }
            Text("在电脑上核对代码和公司名称，再导出资料。").readingSecondary()
        }.navigationTitle("资料缺口")
    }
}

struct Research: View {
    let reading: Reading
    @State private var query = ""
    @State private var group = 0
    var body: some View {
        let model = reading.data
        let scope = model.issuers.filter { $0.owned == (group == 0) }
        let rows = scope.filter { $0.matches(query) }
        Page {
            Scope(reading: reading)
            Choices(titles: ["持仓公司", "跟踪公司"], selection: $group)
            if group == 1 && !model.watchIncluded {
                Notice(text: "跟踪资料未导出。请在电脑上选好跟踪的公司，再导出一份资料。")
            } else if scope.isEmpty {
                Notice(text: group == 1 ? "这次导出的范围内没有其他跟踪公司。" : "没有可查看的持仓公司。")
            } else if rows.isEmpty {
                Notice(text: "在已导出的公司中没有找到匹配结果。")
            }
            ForEach(rows) { company in
                NavigationLink {
                    CompanyDetail(company: company)
                } label: {
                    Tappable {
                        Text(company.name).font(.title3.bold())
                        Text(company.heading).font(.body)
                        Text(company.classes + "  ·  " + company.symbols).font(.footnote.monospacedDigit())
                            .readingSecondary()
                    }
                }.buttonStyle(.plain)
                Divider()
            }
        }.navigationTitle("研究").searchable(text: $query, prompt: "搜索已导出的公司、代码或判断")
    }
}

struct CompanyDetail: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.colorScheme) private var mode
    let company: Issuer
    @State private var selected: Int
    @State private var segment: Int
    @State private var composing = false
    private struct HistorySelection: Identifiable {
        let row: Position
        var id: String { row.securityId ?? row.symbol }
    }
    @State private var history: HistorySelection?
    init(company: Issuer, selected: Position? = nil, section: Int = 0) {
        self.company = company
        _selected = State(initialValue: company.rows.firstIndex { $0.symbol == selected?.symbol } ?? 0)
        _segment = State(initialValue: section)
    }
    var body: some View {
        let row = company.rows[selected]
        // Keep the valuation geometry stable across A/H switches and disclosure changes.
        Page(eager: segment == 1) {
            VStack(alignment: .leading, spacing: 8) {
                Text(company.name).font(.title.bold()).accessibilityAddTraits(.isHeader)
                Text(company.rows.map { $0.shareLabel + " " + $0.symbol }.joined(separator: "    "))
                    .font(.subheadline.monospacedDigit()).readingSecondary()
                if let reading = reader.current {
                    Text(reading.data.dateLine).font(.caption).readingSecondary()
                    if company.owned && reading.data.stale {
                        Text(reading.data.holdingLine).font(.caption).foregroundStyle(Color.warning(mode))
                    }
                }
            }.padding(.bottom, 8)
            switch segment {
            case 0:
                Judgment(company: company, selected: row, section: $segment)
            case 1:
                if company.rows.count > 1 {
                    Choices(
                        titles: company.rows.map { $0.shareLabel + " · " + $0.symbol }, selection: $selected)
                }
                // Reset the valuation and its presentation when switching share classes.
                VStack(alignment: .leading, spacing: 16) {
                    ValuationView(row: row) { history = HistorySelection(row: row) }
                }.id(row.securityId ?? row.symbol)
            default:
                EvidenceView(company: company, selected: row)
            }
            Divider()
            Handoff(company: company, selected: row)
        }.id(segment)
            .readingNavigation()
            .safeAreaInset(edge: .bottom, spacing: 4) {
                HStack(spacing: 12) {
                    Dock(
                        index: $segment, labels: ["判断", "估值", "依据"],
                        icons: ["text.alignleft", "chart.bar", "doc.text.magnifyingglass"])
                    Button {
                        composing = true
                    } label: {
                        Image(systemName: "square.and.pencil").font(.title3.weight(.medium)).foregroundStyle(
                            Color.accent(mode)
                        )
                        .frame(width: 56, height: 56).contentShape(Circle())
                    }.buttonStyle(.plain).floatingGlass(Circle(), active: true)
                        .accessibilityLabel("记下问题").accessibilityIdentifier("compose")
                }.frame(maxWidth: 460).padding(.horizontal, 18).padding(.bottom, 10).aboveContent(mode)
            }
            .sheet(isPresented: $composing) { NoteEditor(company: company, selected: row) }
            .sheet(item: $history) { selection in
                HistoricalValuation(row: selection.row).privateSheet()
            }
    }
}

struct Judgment: View {
    @Environment(\.colorScheme) private var mode
    let company: Issuer
    let selected: Position
    @Binding var section: Int
    var body: some View {
        if let item = company.item {
            VStack(alignment: .leading, spacing: 12) {
                Text(company.heading).font(.title2.bold())
                if let note = item.notes.first, note != company.heading {
                    let rest = String(note.dropFirst(company.heading.count)).trimmingCharacters(
                        in: CharacterSet(charactersIn: "，。； \n"))
                    if !rest.isEmpty { Text(rest + "。").lineSpacing(4) }
                } else if company.impact != company.heading {
                    Text(company.impact)
                }
                ForEach(item.notes.indices, id: \.self) { i in if i > 0 { Text(item.notes[i]) } }
                ForEach(item.changes.indices, id: \.self) { i in
                    let change = item.changes[i]
                    if change.kind == "thesis", let before = change.before, let after = change.after {
                        Adaptive {
                            Text("上次 · " + Display.label(before)).readingSecondary()
                            Image(systemName: "arrow.right").font(.caption).readingSecondary()
                                .accessibilityHidden(true)
                            Text("现在 · " + Display.label(after)).foregroundStyle(Color.warning(mode))
                        }.font(.subheadline.weight(.medium)).accessibilityElement(children: .combine)
                    } else {
                        Text(change.summary).font(.subheadline).readingSecondary()
                    }
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 8)
            Divider()
        }
        Heading(
            title: company.owned
                ? (selected.theses.contains(where: { $0.original != nil }) ? "当初为什么持有" : "持有理由") : "跟踪理由")
        if selected.theses.isEmpty { Notice(text: "这份资料未包含研究判断。") }
        ForEach(selected.theses.indices, id: \.self) { index in
            let t = selected.theses[index]
            VStack(alignment: .leading, spacing: 12) {
                Text(t.original?.title ?? t.title).font(.headline)
                if let original = t.original {
                    Text(original.reason)
                    ForEach(original.claims.indices, id: \.self) { i in
                        Text(original.claims[i]).font(.subheadline)
                    }
                }
                Tag(label: Display.label(t.status), warning: !t.issues.isEmpty)
                if let original = t.original, original.title != t.title { Text(t.title).bold() }
                if let reason = t.reason, reason != t.original?.reason { Text(reason) }
                if let feedback = t.feedback, !((company.item?.notes ?? []).contains(feedback)) {
                    Text(feedback)
                }
                ForEach(t.conditions.indices, id: \.self) { i in
                    let condition = t.conditions[i]
                    if t.original?.claims.contains(condition.claim) != true { Text(condition.claim) }
                    Text("需要留意").font(.subheadline.weight(.semibold))
                    Text(condition.falsifier).readingSecondary()
                }
                if let obs = t.observations, !obs.isEmpty {
                    ForEach(obs.indices, id: \.self) { i in ObservationRow(observation: obs[i]) }
                }
                if let due = t.due { Pair(key: "下次复核", value: due) }
                DisclosureGroup("假设与风险") {
                    if t.observations?.isEmpty != false { Text("还没有可对照的实际数据。") }
                    if t.boundVersion != nil && t.original == nil { Text("未导出估值当时的判断原文。") }
                    Pair(key: "驱动因素", value: t.drivers)
                    Pair(key: "风险", value: t.risks)
                    Pair(key: "当前判断", value: "v\(t.version)")
                }.frame(minHeight: 44)
            }.lineSpacing(3)
            Divider()
        }
        Heading(title: "待核实")
        Text(company.action)
        if let actions = company.item?.actions {
            ForEach(actions.keys.sorted(), id: \.self) { key in
                if key != "counterexample" {
                    Pair(key: Display.label(key), value: actions[key, default: []].joined(separator: "、"))
                }
            }
        }
        Button {
            section = 2
        } label: {
            Label("查看依据", systemImage: "doc.text.magnifyingglass").frame(minHeight: 44).foregroundStyle(
                Color.accent(mode))
        }.buttonStyle(.plain)
    }
}

struct ObservationRow: View {
    let observation: Observation
    var body: some View {
        let o = observation
        let unit = o.metric == "gross_margin" ? "%" : o.currency ?? "币种未知"
        let ratio = o.metric == "gross_margin"
        RowGroup {
            Pair(key: Display.label(o.metric), value: o.period ?? "期间未知")
            Divider()
            if let low = o.expectedLow, let high = o.expectedHigh {
                Pair(
                    key: "预期",
                    value: Display.number(low, ratio: ratio) + " – " + Display.number(high, ratio: ratio)
                        + (ratio ? "" : " " + unit))
            }
            Pair(
                key: "实际", value: ratio ? Display.number(o.value, ratio: true) : Display.amount(o.value, unit)
            )
            if let comparison = o.comparison { Pair(key: "与预期相比", value: Display.label(comparison)) }
            Limits(values: o.limitations)
        }
    }
}

struct ValuationView: View {
    let row: Position
    let showHistory: () -> Void
    var body: some View {
        let unit = row.currency ?? "币种未知"
        HStack {
            Text(row.shareLabel + "  ·  " + row.marketLabel + "  ·  " + unit).font(.headline)
            if !row.scenarios.isEmpty && (row.needsNewValue || row.marginOnly) {
                Spacer()
                Button(action: showHistory) {
                    Label(row.marginOnly ? "查看旧安全边际" : "查看旧估值", systemImage: "clock.arrow.circlepath")
                        .font(.subheadline).frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityIdentifier("valuation.old")
            }
        }
        if !row.figures.isEmpty {
            Heading(title: "基础指标")
            RowGroup {
                ForEach(row.figures.indices, id: \.self) { i in
                    let f = row.figures[i]
                    if i > 0 { Divider() }
                    let isPE = f.key.hasSuffix("_pe") || f.key == "security_pe_basic"
                    let text =
                        f.key == "gross_margin"
                        ? Display.number(f.value, ratio: true)
                        : Display.amount(f.value, isPE ? "倍" : row.financialCurrency ?? "币种未知")
                    Pair(
                        key: Display.label(f.key), value: text + (!f.usable && f.value != nil ? " · 待复核" : "")
                    )
                    Limits(values: f.reasons)
                }
            }
            Anchor(context: row.metricsContext, at: row.l1At)
            Text("集团混合市盈率包含全部股类，非同行均值。").font(.footnote).readingSecondary()
        } else {
            Notice(text: "未导出基础指标。")
        }
        Heading(title: "情景估值")
        if row.scenarios.isEmpty {
            Notice(text: row.statusText)
        } else {
            if row.marginOnly {
                Notice(text: "报价需要更新。每股价值仍可参考，旧的安全边际不能用于当前比较。", warning: true)
            } else if row.needsNewValue {
                Limits(values: row.rangeReasons)
                if row.rangeReasons.isEmpty { Notice(text: "估值需要复核。", warning: true) }
            }
            if row.scenarios.contains(where: { $0.price.usable }) {
                Text("每股价值 · " + unit).font(.headline)
                RowGroup {
                    ForEach(row.scenarios.indices, id: \.self) { i in
                        let s = row.scenarios[i]
                        if s.price.usable {
                            Pair(key: Display.label(s.key), value: Display.number(s.price.value))
                            if s.margin.usable {
                                Pair(key: "安全边际", value: Display.number(s.margin.value, ratio: true))
                            } else {
                                Limits(values: s.margin.reasons)
                            }
                            if i + 1 < row.scenarios.count { Divider() }
                        }
                    }
                }
            }
            Anchor(context: row.scenarioContext, at: row.l2At)
            DisclosureGroup("估值依据与版本") {
                VStack(alignment: .leading, spacing: 8) {
                    if let metrics = row.metricsContext { Pair(key: "指标记录", value: metrics.run.label) }
                    if let context = row.scenarioContext {
                        if let reason = context.reason { Text(reason) }
                        ForEach(row.scenarios.indices, id: \.self) { i in
                            if let why = row.scenarios[i].rationale {
                                Pair(key: Display.label(row.scenarios[i].key), value: why)
                            }
                        }
                        Pair(key: "估值记录", value: context.run.label)
                        if let ref = context.primary { Pair(key: "采用的持有理由", value: ref.label) }
                        ForEach(context.related, id: \.self) { ref in Pair(key: "相关判断", value: ref.label) }
                    } else {
                        Text("这份资料未包含完整估值引用。")
                    }
                    ForEach(row.theses.indices, id: \.self) { i in
                        let t = row.theses[i]
                        if let version = t.boundVersion {
                            Pair(
                                key: t.original?.title ?? t.title,
                                value: "估值 v\(version)  ·  当前 v\(t.version)")
                        }
                    }
                }
            }.frame(minHeight: 44)
        }
    }
}

// Historical values stay separate from current estimates and never resize the company scroll view.
private struct HistoricalValuation: View {
    @Environment(\.dismiss) private var dismiss
    let row: Position

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(row.shareLabel + " · " + row.symbol).font(.headline)
                    Notice(text: "以下是当时保存的数值，仅供回看。", warning: true)
                    Anchor(context: row.scenarioContext, at: row.l2At)
                    ForEach(row.scenarios.indices, id: \.self) { i in
                        let scenario = row.scenarios[i]
                        if !scenario.price.usable || !scenario.margin.usable {
                            Divider()
                            Text(Display.label(scenario.key)).font(.headline)
                            if !scenario.price.usable {
                                historicalValue(
                                    "每股价值", Display.amount(scenario.price.value, row.currency ?? "币种未知"),
                                    id: scenario.key + ".price")
                            }
                            if !scenario.margin.usable {
                                historicalValue(
                                    "安全边际", Display.number(scenario.margin.value, ratio: true),
                                    id: scenario.key + ".margin")
                            }
                            Limits(values: scenario.margin.reasons)
                        }
                    }
                }.frame(maxWidth: 620, alignment: .leading).padding(22)
            }.navigationTitle(row.marginOnly ? "历史安全边际" : "历史估值").inlineTitle()
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("完成") { dismiss() }.accessibilityIdentifier("history.close")
                    }
                }
        }
    }

    private func historicalValue(_ title: String, _ value: String, id: String) -> some View {
        Pair(key: title, value: value).accessibilityLabel(title).accessibilityValue(value)
            .accessibilityIdentifier("history." + id)
    }
}

struct Anchor: View {
    let context: RunContext?
    let at: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("测算于 " + Display.timestamp(at))
            if let c = context {
                Text(c.periodEnd + "  ·  " + Display.label(c.periodType) + "  ·  " + (c.standard ?? "口径未知"))
                if let q = c.quote {
                    Text("当时报价 " + Display.number(q.price) + "  ·  " + Display.timestamp(q.at))
                } else {
                    Text("未导出报价。")
                }

            } else {
                Text("未附财报期间及当时报价")
            }
        }.font(.footnote).readingSecondary()
    }
}

struct EvidenceView: View {
    let company: Issuer
    let selected: Position
    @EnvironmentObject private var reader: Reader
    var body: some View {
        let sources = selected.theses.flatMap { t in
            (t.sources ?? []) + (t.observations ?? []).flatMap(\.sources)
        }
        Heading(title: "判断依据")
        if !sources.contains(where: { $0.link != nil }) {
            Notice(text: "未附原文，请在电脑上查看。")
        }
        ForEach(sources.indices, id: \.self) { i in
            let source = sources[i]
            VStack(alignment: .leading, spacing: 8) {
                Text(source.source).font(.headline)
                Text(source.locator)
                Text("资料可用时间 " + Display.timestamp(source.availableFrom)).font(.footnote).readingSecondary()
                Adaptive {
                    if let stance = source.stance { Text(Display.label(stance)).font(.subheadline) }
                    Tag(
                        label: source.available ? Display.label(source.verification) : "依据待核实",
                        warning: !source.available)
                }
                if let link = source.link { Link("在浏览器打开原文", destination: link).frame(minHeight: 44) }
                DisclosureGroup("电脑端记录") {
                    Pair(key: "来源编号", value: source.ref.label)
                    Pair(key: "获知时间", value: Display.timestamp(source.knownAt))
                }.frame(minHeight: 44)
            }
            Divider()
        }
        if let item = company.item, !item.notes.isEmpty {
            Heading(title: "复核摘要")
            ForEach(item.notes.indices, id: \.self) { i in Text(item.notes[i]) }
        }
        if let model = reader.current?.data {
            NavigationLink {
                History(model: model)
            } label: {
                Tappable { Text("查看已保存的复核记录") }
            }
        }
    }
}
