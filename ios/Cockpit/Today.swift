import SwiftUI

struct Overview: View {
    let model: Snapshot
    @ScaledMetric private var diameter = 97.0
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        let c = model.coverage
        let stack =
            type.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 20)) : AnyLayout(HStackLayout(spacing: 12))
        VStack(alignment: .leading, spacing: 20) {
            HStack {
                Label("持仓研究", systemImage: "square.stack.3d.up")
                Spacer()
                Text(Display.label(model.state))
            }.font(.subheadline.weight(.medium)).foregroundStyle(.white.opacity(0.8))
            stack {
                VStack(alignment: .leading, spacing: 7) {
                    Text(c.revalue.map { String($0) + " 只" } ?? "—")
                        .font(.system(.largeTitle, design: .rounded, weight: .bold))

                    Text(c.revalue == nil ? "重估数量未知" : "待重估证券").font(.headline)
                }
                Spacer(minLength: 0)
                ZStack {
                    Circle().stroke(.white.opacity(0.15), lineWidth: 7)
                    if let verified = c.identity, let total = c.known, total > 0 {
                        Circle().trim(from: 0, to: CGFloat(verified) / CGFloat(total))
                            .stroke(Color.mintInk, style: StrokeStyle(lineWidth: 7, lineCap: .round))
                            .rotationEffect(.degrees(-90))
                    }
                    VStack(spacing: 2) {
                        Text(
                            c.known.map { (c.identity.map(String.init) ?? "—") + " / " + String($0) } ?? "未知"
                        )
                        .font(.system(.headline, design: .rounded)).monospacedDigit().minimumScaleFactor(0.65)
                        Text("身份已核验").font(.caption2).foregroundStyle(.white.opacity(0.8))
                    }.padding(7)
                }.frame(width: diameter, height: diameter)
            }
            Rectangle().fill(.white.opacity(0.18)).frame(height: 1)
            HStack(spacing: 8) {
                stat("财务已核验", c.financial)
                stat("有效 L1", c.l1)
                stat("有效 L2", c.l2)
            }
        }.padding(21).foregroundStyle(.white)
            .background {
                ZStack {
                    LinearGradient(
                        colors: [
                            Color(red: 0.04, green: 0.19, blue: 0.20),
                            Color(red: 0.06, green: 0.34, blue: 0.29),
                        ],
                        startPoint: .topLeading, endPoint: .bottomTrailing)
                    Canvas { context, size in
                        for n in 0..<12 {
                            let r = CGFloat(n) * 10 + 122
                            let circle = CGRect(
                                x: size.width * 0.91 - r, y: size.height * 0.26 - r, width: r * 2,
                                height: r * 2)
                            context.stroke(
                                Path(ellipseIn: circle), with: .color(.white.opacity(0.045)), lineWidth: 1)
                        }
                    }
                }.clipShape(RoundedRectangle(cornerRadius: 25))
            }
    }

    private func stat(_ title: String, _ count: Int?) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(.caption).foregroundStyle(.white.opacity(0.8))
            Text(count.map(String.init) ?? "—").font(.title3.bold()).monospacedDigit()
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct Today: View {
    let model: Snapshot
    var body: some View {
        Page {
            Overview(model: model)
            Heading(title: "优先复核", detail: "按公司归集")
            ForEach(model.priorities.indices, id: \.self) { i in
                let item = model.priorities[i]
                NavigationLink {
                    PriorityDetail(item: item, model: model)
                } label: {
                    Panel {
                        HStack {
                            Text(item.name).font(.headline)
                            Spacer()
                            if item.actions["counterexample"] != nil { Tag(label: "重大反例", warning: true) }
                            Image(systemName: "chevron.right").font(.caption.bold()).foregroundStyle(
                                .secondary)
                        }
                        Text(item.summary)
                            .font(.subheadline).multilineTextAlignment(.leading).lineLimit(3)
                        Text(item.symbols.joined(separator: "   /   ")).font(.caption.monospaced())
                            .foregroundStyle(.secondary)
                    }
                }.buttonStyle(.plain)
            }
            if model.priorities.isEmpty {
                EmptyCard(title: "没有已登记的公司事项", detail: "监控覆盖有限，仍需结合最新资料核对。")
            }
            let missing = model.positions.filter { $0.name == nil }
            if !missing.isEmpty {
                NavigationLink {
                    Positions(model: model, filter: .unidentified)
                } label: {
                    Panel {
                        HStack {
                            Label("身份待核验", systemImage: "person.crop.circle.badge.questionmark").font(
                                .headline)
                            Spacer()
                            Text(String(missing.count) + " 只").foregroundStyle(.secondary)
                            Image(systemName: "chevron.right").font(.caption)
                        }
                    }
                }.buttonStyle(.plain)
            }
            if let margin = model.coverage.margin, margin > 0 {
                Text("另有 \(margin) 只证券仅需更新安全边际。").font(.subheadline)
            }
            Heading(title: "账户状态", detail: model.snapshotDate ?? "日期未知")
            Panel {
                Pair(
                    key: model.nav == nil ? "账户净值" : "账户净值 · CNY",
                    value: model.includesBalances ? Display.number(model.nav) : "未导出")
                Limits(values: model.limitations)
                Pair(key: "账本截止", value: Display.timestamp(model.ledgerCutoff))
            }
            Text("只统计快照内的已知持仓。监控覆盖有限，数据不会自动更新。所有时间按上海时区显示。")
                .font(.footnote).foregroundStyle(.secondary)
        }.navigationTitle("今日")
    }
}

struct PriorityDetail: View {
    let item: Snapshot.Priority
    let model: Snapshot
    var body: some View {
        Page {
            if !item.notes.isEmpty || !item.actions.isEmpty {
                Heading(title: "复核依据")
                Panel {
                    ForEach(item.notes.indices, id: \.self) { i in Text(item.notes[i]) }
                    ForEach(item.actions.keys.sorted(), id: \.self) { action in
                        Pair(
                            key: Display.label(action),
                            value: item.actions[action, default: []].joined(separator: " · "))
                    }
                }
            }
            if !item.changes.isEmpty {
                Heading(title: "与上次冻结复核对照")
                Panel {
                    ForEach(item.changes.indices, id: \.self) { i in
                        let change = item.changes[i]
                        Text(change.summary).font(.subheadline.bold())
                        if !change.symbols.isEmpty {
                            Text(change.symbols.joined(separator: " · ")).font(.caption.monospaced())
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
            Heading(title: "受影响的证券")
            PositionLinks(
                positions: model.positions.filter { item.symbols.contains($0.symbol) },
                balances: model.includesBalances)
            Text("请回到本机研究工作台核对原文、更新判断并确认保存。").font(.footnote).foregroundStyle(.secondary)
        }.navigationTitle(item.name)
    }
}
