import SwiftUI

struct Scope: View {
    @Environment(\.colorScheme) private var mode
    let reading: Reading
    var body: some View {
        let model = reading.data
        VStack(alignment: .leading, spacing: 7) {
            Label(
                (reading.mode == .demo ? "合成演示" : reading.preferences.alias.nonempty ?? model.accountRef)
                    + "   ·   " + model.dateLine, systemImage: "clock"
            )
            .readingSecondary()
            Text(model.holdingLine).foregroundStyle(
                model.stale || model.state == "unknown" ? Color.warning(mode) : Color.muted(mode))
        }.font(.footnote).accessibilityElement(children: .combine)
    }
}

struct SecurityRow: View {
    let row: Position
    let balances: Bool
    @Environment(\.colorScheme) private var mode
    var body: some View {
        HStack(spacing: 12) {
            let key = row.name == nil ? "?" : row.shareLabel.prefix(1).description
            Text(key).font(.system(.headline, design: .rounded).weight(.semibold))
                .foregroundStyle(row.name == nil ? Color.muted(mode) : Color.accent(mode))
                .frame(width: 38, height: 38).background(
                    Color.accent(mode).opacity(key == "H" ? 0.14 : 0.07), in: Circle()
                ).accessibilityHidden(true)
            Adaptive {
                VStack(alignment: .leading, spacing: 5) {
                    Text(row.name ?? row.symbol).font(.headline)
                    Text((row.name == nil ? "" : row.symbol + "  ·  ") + row.marketLabel)
                        .font(.caption.monospacedDigit()).readingSecondary()
                }
                Spacer(minLength: 0)
                VStack(alignment: .trailing, spacing: 4) {
                    Text(row.statusText).font(.subheadline)
                    if balances {
                        Text(
                            Display.amount(row.quantity, "股") + " · "
                                + Display.number(row.weight, ratio: true)
                        ).font(.caption.monospacedDigit()).readingSecondary()
                    } else if let c = row.currency {
                        Text(c).font(.caption.monospacedDigit()).readingSecondary()
                    }
                }
            }
        }.frame(minHeight: 72).padding(.vertical, 3).contentShape(Rectangle())
            .multilineTextAlignment(.leading).accessibilityElement(children: .combine)
    }
}

struct TaskLink: View {
    let company: Issuer
    var body: some View {
        NavigationLink {
            CompanyDetail(company: company)
        } label: {
            Tappable {
                Text(company.name).font(.headline)
                Text(company.heading)
                Text(company.impact).font(.subheadline).readingSecondary()
            }
        }.buttonStyle(.plain)
    }
}

struct Review: View {
    @EnvironmentObject private var reader: Reader
    let reading: Reading
    @State private var scope = 0
    var body: some View {
        let model = reading.data
        let tasks = model.tasks
        Page {
            Choices(titles: ["待办", "资料缺口", "我的便签"], selection: $scope)
            switch scope {
            case 0:
                if let f = reader.desk?.finance {
                    if f.coverage != "complete" || !f.reconciled {
                        NavigationLink {
                            BalanceSheet(finance: f)
                        } label: {
                            Tappable {
                                Text(f.monthLabel + "账目待核对").font(.headline)
                                Text(f.dateLabel).readingSecondary()
                            }
                        }.buttonStyle(.plain)
                    }
                    if !f.payments.isEmpty || f.safetyGap {
                        NavigationLink {
                            Reserves(finance: f)
                        } label: {
                            Tappable {
                                Text("预留付款与备用金").font(.headline)
                                Text("截至 " + f.dateLabel + "  ·  " + String(f.payments.count) + " 笔预留款").font(
                                    .subheadline
                                ).readingSecondary()
                            }
                        }.buttonStyle(.plain)
                    }
                    Divider()
                }
                Heading(title: "投资复核")
                Scope(reading: reading)
                if model.decisions.isEmpty { Notice(text: "没有待复核的公司") }
                ForEach(model.decisions) { company in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(company.changesJudgment ? "持有理由" : company.valuationAction ? "估值" : "公司研究").font(
                            .footnote
                        ).readingSecondary()
                        TaskLink(company: company)
                        if company.changesJudgment && company.valuationAction {
                            Text(company.action).font(.subheadline)
                        }
                        Handoff(company: company, selected: nil)
                    }
                    Divider()
                }
            case 1:
                if model.limitations.isEmpty && model.unmapped.isEmpty
                    && !tasks.contains(where: {
                        $0.gapsOnly
                            || $0.item?.actions.keys.contains(where: {
                                $0.hasPrefix("missing_") || $0.hasPrefix("verify")
                            }) == true
                    })
                {
                    Notice(text: "没有已知的资料缺口。")
                }
                ForEach(model.unmapped.indices, id: \.self) { i in
                    let row = model.unmapped[i]
                    NavigationLink {
                        IdentityGap(row: row, reading: reading)
                    } label: {
                        Tappable {
                            Text(row.symbol).font(.headline)
                            Text("公司身份待核实").font(.subheadline)
                        }
                    }.buttonStyle(.plain)
                }
                ForEach(tasks.filter(\.gapsOnly)) { company in TaskLink(company: company) }
                ForEach(
                    tasks.filter {
                        !$0.gapsOnly
                            && $0.item?.actions.keys.contains(where: {
                                $0.hasPrefix("missing_") || $0.hasPrefix("verify")
                            }) == true
                    }
                ) { company in
                    NavigationLink {
                        CompanyDetail(company: company, section: 2)
                    } label: {
                        Tappable {
                            Text(company.name)
                            Text("核对缺少的资料").font(.subheadline)
                        }
                    }.buttonStyle(.plain)
                }
                if !model.limitations.isEmpty {
                    Heading(title: "账户与持仓")
                    Limits(values: model.limitations)
                    Button("资料详情") { reader.presented = true }.frame(minHeight: 44)
                }
            default:
                NotebookList(reading: reading)
            }
            NavigationLink {
                History(model: model)
            } label: {
                RowGroup {
                    Tappable {
                        Text("复核历史").font(.headline)
                        Text("最近 \(model.history.count) 份，共 \(model.historyTotal) 份").font(.subheadline)
                            .readingSecondary()
                    }
                }
            }.buttonStyle(.plain)
        }.navigationTitle("复核")
    }
}

struct History: View {
    let model: Snapshot
    var body: some View {
        Page {
            Text("最近 \(model.history.count) 份，共 \(model.historyTotal) 份").font(.subheadline)
            if model.history.isEmpty { Notice(text: "还没有复核记录") }
            ForEach(model.history.indices, id: \.self) { i in
                let entry = model.history[i]
                NavigationLink {
                    Page {
                        Text("保存时的判断").font(.title2.bold())
                        Pair(key: "保存时间", value: Display.timestamp(entry.recordedAt))
                        Pair(key: "研究截至", value: Display.timestamp(entry.cutoff))
                        Pair(key: "持仓日期", value: entry.snapshotDate ?? "未知")
                        Limits(values: entry.limitations)
                        ForEach(entry.positions.indices, id: \.self) { j in
                            let row = entry.positions[j]
                            Divider()
                            Text(row.symbol).font(.headline.monospacedDigit())
                            Text(row.thesisStatus.map(Display.label) ?? "未记录判断")
                            if let title = row.thesisTitle { Text(title).bold() }
                            Text(row.thesisReason ?? "当时的持有理由未导出。").readingSecondary()
                            Limits(values: row.limitations)
                            if let version = row.boundVersion {
                                DisclosureGroup("当时采用的版本") { Text(row.primary?.label ?? "v\(version)") }
                            }
                        }
                    }.navigationTitle("历史复核")
                } label: {
                    Tappable {
                        Text(Display.timestamp(entry.recordedAt)).font(.headline)
                        Text("记录了 \(entry.positions.count) 只证券").font(.subheadline).readingSecondary()
                    }
                }.buttonStyle(.plain)
                Divider()
            }
        }.navigationTitle("已保存的记录")
    }
}
