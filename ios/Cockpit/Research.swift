import SwiftUI

enum PositionFilter: String, CaseIterable {
    case all = "全部"
    case review = "待复核"
    case unidentified = "待核验"

    func includes(_ row: Position) -> Bool {
        switch self {
        case .all: true
        case .review: row.needsReview
        case .unidentified: row.name == nil
        }
    }
}

struct Positions: View {
    let model: Snapshot
    @State var filter = PositionFilter.all
    @State private var query = ""

    var body: some View {
        let rows = model.positions.filter { filter.includes($0) && $0.matches(query) }
        Page {
            Picker("范围", selection: $filter) {
                ForEach(PositionFilter.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }.pickerStyle(.segmented).labelsHidden()
            if model.state == "unknown" {
                EmptyCard(title: "持仓未知", detail: "当前快照无法证明账户持仓。请在桌面核对账本。")
            } else if model.state == "empty" {
                EmptyCard(title: "已知空仓", detail: "核验后的账户在这一截止时点没有持仓。")
            } else if rows.isEmpty {
                EmptyCard(title: "未找到匹配的持仓", detail: "请更改搜索词或筛选范围。")
            } else {
                Heading(title: "已知持仓", detail: "\(rows.count) 只")
                PositionLinks(positions: rows, balances: model.includesBalances)
            }
            Limits(values: model.limitations)
        }.navigationTitle("持仓").searchable(text: $query, prompt: "搜索公司、代码或市场")
    }
}

struct PositionLinks: View {
    let positions: [Position]
    let balances: Bool
    var body: some View {
        ForEach(positions.indices, id: \.self) { i in
            let p = positions[i]
            NavigationLink {
                SecurityDetail(row: p, balances: balances)
            } label: {
                Panel {
                    HStack {
                        Text(p.displayName).font(.headline)
                        Spacer()
                        Tag(label: p.marketLabel, warning: p.name == nil)
                        Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
                    }
                    HStack(spacing: 10) {
                        Text(p.symbol).monospaced()
                        Spacer()
                        Text("L1 " + Display.label(p.l1))
                        Text("L2 " + Display.label(p.l2))
                    }.font(.caption).foregroundStyle(.secondary)
                    if balances {
                        Pair(
                            key: "数量 / 权重",
                            value: Display.number(p.quantity) + " / " + Display.number(p.weight, ratio: true))
                    }
                }.multilineTextAlignment(.leading)
            }.buttonStyle(.plain)
        }
    }
}

struct SecurityDetail: View {
    let row: Position
    let balances: Bool
    var body: some View {
        Page {
            Panel {
                HStack {
                    Text(row.symbol).font(.headline.monospaced())
                    Spacer()
                    Tag(label: row.marketLabel)
                }
                if balances {
                    Pair(key: "持有数量", value: Display.number(row.quantity))
                    Pair(key: "权重", value: Display.number(row.weight, ratio: true))
                }
                Limits(values: row.limitations)
            }
            Heading(title: "持有逻辑", detail: "\(row.theses.count) 条")
            if row.theses.isEmpty { EmptyCard(title: "没有可读逻辑", detail: "请先在桌面建立证券身份、补充研究。") }
            ForEach(row.theses.indices, id: \.self) { i in
                ThesisPanel(thesis: row.theses[i])
            }
            Heading(title: "L2 情景估值", detail: Display.label(row.l2))
            if row.scenarios.isEmpty {
                EmptyCard(title: "暂无已保存的情景", detail: "缺少适用估值时，每股价值和安全边际均未知。")
            } else {
                Panel {
                    Text("每股价值 · \(row.currency ?? "币种未知")").font(.headline)
                    Text(Display.timestamp(row.l2At) + " 计量").font(.caption).foregroundStyle(.secondary)
                    ForEach(row.scenarios.indices, id: \.self) { i in
                        let scenario = row.scenarios[i]
                        Divider()
                        Text(Display.label(scenario.key) + "情景").font(.subheadline.bold())
                        FigureLine(figure: scenario.price, title: "每股价值")
                        FigureLine(figure: scenario.margin, title: "安全边际", ratio: true)
                        Limits(values: Array(Set(scenario.price.reasons + scenario.margin.reasons)).sorted())
                    }
                    Text("待复核项只展示原估值，不能作为当前有效比较。").font(.footnote).foregroundStyle(.secondary)
                }
            }
            Heading(title: "L1 基础指标", detail: Display.label(row.l1))
            if row.figures.isEmpty {
                EmptyCard(title: "暂无独立 L1", detail: "请在桌面核验财务与行情后保存指标。")
            } else {
                Panel {
                    Text("\(Display.timestamp(row.l1At)) 计量 · \(row.financialCurrency ?? "币种未知")")
                        .font(.caption).foregroundStyle(.secondary)
                    ForEach(row.figures.indices, id: \.self) { i in
                        let figure = row.figures[i]
                        FigureLine(
                            figure: figure, title: Display.label(figure.key),
                            ratio: figure.key == "gross_margin")
                        Limits(values: figure.reasons)
                    }
                }
            }
        }.navigationTitle(row.displayName)
    }
}

struct FigureLine: View {
    let figure: Figure
    let title: String
    var ratio = false
    var body: some View {
        let suffix = figure.value != nil && !figure.usable ? " · 待复核" : ""
        Pair(key: title, value: Display.number(figure.value, ratio: ratio) + suffix)
            .accessibilityHint(figure.value ?? "原值未知")
    }
}

struct ThesisPanel: View {
    let thesis: Thesis
    var body: some View {
        Panel {
            HStack(alignment: .firstTextBaseline) {
                Text(thesis.title).font(.headline)
                Spacer()
                Tag(
                    label: Display.label(thesis.status),
                    warning: !thesis.issues.isEmpty || thesis.status != "supported")
            }
            if let v = thesis.boundVersion {
                Pair(key: "主逻辑", value: "估值绑定 v\(v) · 快照 v\(thesis.version)")
            } else {
                Pair(key: "其他逻辑", value: "v\(thesis.version)")
            }
            Limits(values: thesis.issues)
            Pair(key: "核心驱动", value: thesis.drivers)
            Pair(key: "风险", value: thesis.risks)
            Pair(key: "复核日", value: thesis.due ?? "未知")
            ForEach(thesis.conditions.indices, id: \.self) { i in
                let h = thesis.conditions[i]
                Divider()
                Text(h.claim).font(.subheadline.bold())
                Label(h.falsifier, systemImage: "exclamationmark.triangle")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
        }
    }
}

struct Research: View {
    let model: Snapshot
    @State private var query = ""
    var body: some View {
        let rows = model.positions.filter { $0.name != nil && $0.matches(query) }
        Page {
            Heading(title: "持仓研究", detail: "按证券列示")
            Text("同一公司共享经营判断。价格、估值与安全边际按股类分别核对。")
                .font(.footnote).foregroundStyle(.secondary)
            if rows.isEmpty { EmptyCard(title: "没有匹配的研究", detail: "仅列出当前账户中已确认身份的证券。") }
            ForEach(rows.indices, id: \.self) { i in
                let p = rows[i]
                NavigationLink {
                    SecurityDetail(row: p, balances: model.includesBalances)
                } label: {
                    Panel {
                        HStack {
                            Text(p.displayName).font(.headline)
                            Spacer()
                            Tag(label: p.marketLabel + " · " + p.symbol)
                        }
                        if let bound = p.theses.first(where: { $0.boundVersion != nil }) {
                            Text(bound.title).font(.subheadline.bold())
                            Pair(key: "当前判断", value: Display.label(bound.status))
                        } else {
                            Text("未找到对应的在研主逻辑").foregroundStyle(.secondary)
                        }
                        Pair(key: "在研逻辑", value: "\(p.theses.count) 条")
                        Pair(key: "L2 三情景", value: Display.label(p.l2))
                        if let scenario = p.scenarios.first(where: { $0.key == "base" }) {
                            FigureLine(figure: scenario.price, title: "基准 · " + (p.currency ?? "未知"))
                        }
                    }.multilineTextAlignment(.leading)
                }.buttonStyle(.plain)
            }
        }.navigationTitle("研究").searchable(text: $query, prompt: "公司名称或证券代码")
    }
}

struct History: View {
    let model: Snapshot
    var body: some View {
        Page {
            Heading(title: "冻结复核", detail: "最近 \(model.history.count) / \(model.historyTotal) 份")
            Text("每份记录保留保存当时的版本和缺口。历史内容不会随当前研究变化。")
                .font(.footnote).foregroundStyle(.secondary)
            if model.history.isEmpty {
                EmptyCard(title: "暂无冻结复核", detail: "在桌面工作台保存复核后，重新导出快照。")
            }
            ForEach(model.history.indices, id: \.self) { i in
                let item = model.history[i]
                NavigationLink {
                    Page {
                        Panel {
                            Pair(key: "保存时间", value: Display.timestamp(item.recordedAt))
                            Pair(key: "研究截止", value: Display.timestamp(item.cutoff))
                            Pair(key: "账本快照", value: item.snapshotDate ?? "未知")
                            Limits(values: item.limitations)
                        }
                        Heading(title: "当时的持仓与主逻辑")
                        ForEach(item.positions.indices, id: \.self) { j in
                            let p = item.positions[j]
                            Panel {
                                HStack {
                                    Text(p.symbol).font(.headline.monospaced())
                                    Spacer()
                                    Tag(
                                        label: p.thesisStatus.map(Display.label) ?? "判断未知",
                                        warning: p.thesisStatus != "supported")
                                }
                                Pair(key: "绑定版本", value: p.boundVersion.map { "v\($0)" } ?? "未知")
                                Limits(values: p.limitations)
                            }
                        }
                    }.navigationTitle("复核详情")
                } label: {
                    Panel {
                        HStack {
                            Label(Display.timestamp(item.recordedAt), systemImage: "clock.arrow.circlepath")
                                .font(.headline)
                            Spacer()
                            Image(systemName: "chevron.right").font(.caption)
                        }
                        Pair(key: "已记录持仓", value: "\(item.positions.count) 行")
                        Limits(values: item.limitations)
                    }.multilineTextAlignment(.leading)
                }.buttonStyle(.plain)
            }
        }.navigationTitle("复核")
    }
}
