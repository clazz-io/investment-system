import SwiftUI
import UniformTypeIdentifiers

#if !COCKPIT_TESTS
    @main
    struct CockpitApp: App {
        var body: some Scene {
            WindowGroup {
                CockpitRoot()
                    .environment(\.locale, Locale(identifier: "zh_CN"))
                    #if os(macOS)
                        .frame(minWidth: 385, minHeight: 680)
                    #endif
            }
            #if os(macOS)
                .defaultSize(width: 430, height: 860)
            #endif
        }
    }
#endif

struct Shield: ViewModifier {
    @Environment(\.scenePhase) private var phase
    func body(content: Content) -> some View {
        content.privacySensitive().overlay {
            #if os(iOS)
                if phase != .active {
                    ZStack {
                        Color(red: 0.07, green: 0.11, blue: 0.18).ignoresSafeArea()
                        Image(systemName: "lock.fill").font(.largeTitle).foregroundStyle(.white)
                    }
                }
            #endif
        }
    }
}

extension View {
    func privateSheet() -> some View {
        self.modifier(Shield())
            #if os(macOS)
                .frame(width: 430, height: 580)
            #endif
    }
}

struct CockpitRoot: View {
    @StateObject private var reader: Reader
    init() {
        #if DEBUG && targetEnvironment(simulator)
            if ProcessInfo.processInfo.arguments.contains("-cockpitUITest") {
                let sync = ProcessInfo.processInfo.arguments.contains("-syncUITest")
                let ledger = ProcessInfo.processInfo.arguments.contains("-ledgerUITest")
                let dir = URL.applicationSupportDirectory.appendingPathComponent(
                    sync ? "SyncUITests" : (ledger ? "LedgerUITests" : "SyntheticUITests"))
                _reader = StateObject(wrappedValue: Reader(store: Notebook(directory: dir)))
                return
            }
        #endif
        _reader = StateObject(wrappedValue: Reader())
    }
    @Environment(\.colorScheme) private var mode
    @Environment(\.scenePhase) private var phase
    @State private var linking = false
    @State private var pendingLink = false
    @State private var showingProblem = false
    @State private var picking = false
    @State private var pending: ReadingMode?
    @State private var choice = false
    @State private var started = false
    @State private var reset = false
    @State private var showDemo = false
    @State private var ledgerDemo = false
    var body: some View {
        ZStack {
            if let desk = reader.desk {
                #if os(macOS)
                    DesktopTabs(desk: desk).id(reader.session).disabled(reader.busy)
                #else
                    TabView(selection: $reader.active) {
                        ForEach(desk.tabs.indices, id: \.self) { i in
                            let section = desk.tabs[i]
                            tab { Landing(section: section, desk: desk) }
                                .tabItem { Label(section.rawValue, systemImage: section.icon) }
                                .badge(section == .review ? desk.queue : 0).tag(i)
                        }
                    }.id(reader.session).disabled(reader.busy)
                #endif
            } else if started && !reader.busy {
                welcome
            }
            if reader.busy || !started {
                ProgressView("正在打开资料").padding(24).background(
                    .regularMaterial, in: RoundedRectangle(cornerRadius: 16))
            }
        }.tint(.accent(mode))
            .safeAreaInset(edge: .top, spacing: 0) {
                if reader.connection != nil && reader.syncState != .current && reader.syncState != .checking {
                    SyncIndicator().padding(.horizontal, 18).padding(.vertical, 9).background(.regularMaterial)
                }
            }
            .modifier(Shield())
            .task {
                guard !started else { return }
                reader.isForeground = phase == .active
                reader.perform { try reader.start() }
                started = true
            }
            .onChange(of: phase) { _, next in
                reader.isForeground = next == .active
                if reader.isForeground { reader.refreshSync() } else { reader.pauseSync() }
            }
            .sheet(isPresented: $linking) { SyncLogin().privateSheet() }
            .sheet(
                isPresented: $reader.presented,
                onDismiss: {
                    if pendingLink {
                        pendingLink = false
                        linking = true
                    } else if let mode = pending {
                        pick(mode)
                    } else if showDemo {
                        showDemo = false
                        demo(ledger: ledgerDemo)
                    }
                }
            ) {
                if reader.connection != nil {
                    SyncSettings().privateSheet()
                } else if let desk = reader.desk {
                    SourceSettings(
                        desk: desk,
                        connect: {
                            pendingLink = true
                            reader.presented = false
                        },
                        open: { mode in
                            pending = mode
                            reader.presented = false
                        },
                        demo: { ledger in
                            ledgerDemo = ledger
                            showDemo = true
                            reader.presented = false
                        }
                    )
                    .privateSheet()
                }
            }
            .confirmationDialog("如何打开这份资料？", isPresented: $choice, titleVisibility: .visible) {
                Button("导入并保留在本机") { pick(.retained) }
                Button("仅本次查看") { pick(.temporary) }
                Button("取消", role: .cancel) {}
            } message: {
                Text("选择一份账本或月报，可同时选择投资资料。保留后会替换原来的文件，便签仍在。")
            }
            .fileImporter(isPresented: $picking, allowedContentTypes: [.json], allowsMultipleSelection: true)
        { result in
            let target = pending
            pending = nil
            do {
                let urls = try result.get()
                guard let target, !urls.isEmpty else { return }
                load(urls, mode: target)
            } catch {
                if (error as NSError).code != NSUserCancelledError { reader.problem = "无法打开文件。请检查文件权限。" }
            }
        }.onReceive(reader.$problem) { problem in
            showingProblem = problem != nil
        }.alert("无法打开资料", isPresented: $showingProblem) {
            Button("知道了", role: .cancel) { reader.problem = nil }
        } message: {
            Text(reader.problem ?? "")
        }
            .environmentObject(reader)
    }

    private var welcome: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Spacer(minLength: 142)
                Text("WealthOS").font(.system(size: 44, weight: .bold, design: .rounded)).accessibilityAddTraits(.isHeader)
                Text("资产、收支和投资研究，一处看清。")
                    .font(.title3).readingSecondary().lineSpacing(5)
                VStack(spacing: 6) {
                    Button { linking = true } label: {
                        ActionLabel(text: "连接 WealthOS")
                    }.buttonStyle(.plain).accessibilityIdentifier("sync.connect")
                    Button { choice = true } label: {
                        Label("打开本机账本或投资资料", systemImage: "folder").frame(minHeight: 44)
                    }.buttonStyle(.borderless)
                }.padding(.top, 8)
                VStack(alignment: .leading, spacing: 4) {
                    Text("试用示例").font(.subheadline.weight(.medium)).readingSecondary()
                    example("账本与流水", detail: "从净消费追溯到信用卡退款", icon: "book.closed", ledger: true)
                    Divider()
                    example("月报与投资", detail: "查看备用金、持仓和研究便签", icon: "chart.pie", ledger: false)
                }
                DisclosureGroup("怎么导入？") {
                    Text("在「文件」中选取电脑导出的 WealthOS 账本或财务月报，可同时选取投资资料。所有文件均为 JSON 格式。")
                }
                    .font(.subheadline).readingSecondary()
                Label("只读同步 · 财务金额默认隐藏", systemImage: "lock")
                    .font(.footnote).readingSecondary()
                if reader.store.exists {
                    Button("清除本机资料和便签", role: .destructive) { reset = true }
                        .confirmationDialog("清除本机资料和全部便签？", isPresented: $reset, titleVisibility: .visible) {
                            Button("清除", role: .destructive) { reader.perform { try reader.clear() } }
                        }
                }
            }.frame(maxWidth: 460).padding(28).frame(maxWidth: .infinity)
        }.background {
            ZStack(alignment: .top) {
                Color.canvas(mode)
                Facade(prominent: true).frame(height: 420)
            }.ignoresSafeArea()
        }.disabled(reader.busy)
    }

    private func example(_ title: String, detail: String, icon: String, ledger: Bool) -> some View {
        Button { demo(ledger: ledger) } label: {
            HStack(spacing: 14) {
                Image(systemName: icon).font(.title2).foregroundStyle(Color.accent(mode))
                    .frame(width: 44, height: 44).background(Color.accent(mode).opacity(0.09), in: Circle())
                Tappable {
                    Text(title).font(.headline)
                    Text(detail).font(.subheadline).readingSecondary()
                }
            }
        }.buttonStyle(.plain).accessibilityIdentifier(ledger ? "ledger.demo" : "demo")
    }

    private func tab<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        NavigationStack {
            content().toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        pending = nil
                        reader.presented = true
                    } label: {
                        Label("资料与账户", systemImage: "slider.horizontal.3").frame(minWidth: 44, minHeight: 44)
                    }.accessibilityIdentifier("account")
                }
            }
        }
    }
    private func pick(_ mode: ReadingMode) {
        #if DEBUG && targetEnvironment(simulator)
            // In a UI test, replace only the system file picker. Never touch a retained user archive.
            if ProcessInfo.processInfo.arguments.contains("-cockpitUITest") {
                pending = nil
                let bad = ProcessInfo.processInfo.arguments.contains("-invalidFile")
                let url =
                    bad
                    ? Bundle.main.bundleURL.appendingPathComponent("Info.plist")
                    : Bundle.main.url(forResource: "Sample", withExtension: "json")
                if let url { load([url], mode: mode) }
                return
            }
        #endif
        pending = mode
        picking = true
    }
    private func demo(ledger: Bool) {
        let names = ledger ? ["Ledger"] : ["Sample", "June"]
        let urls = names.compactMap { Bundle.main.url(forResource: $0, withExtension: "json") }
        guard urls.count == names.count else {
            reader.problem = "找不到演示资料。"
            return
        }
        load(urls, mode: .demo)
    }
    private func load(_ urls: [URL], mode: ReadingMode) {
        guard !reader.busy else { return }
        reader.busy = true
        Task {
            defer { reader.busy = false }
            do {
                guard urls.count <= 2 else { throw Snapshot.ImportError.selection }
                let data = try await Task.detached(priority: .userInitiated) {
                    try urls.map { try Snapshot.bytes(from: $0) }
                }
                .value
                try reader.install(data, mode: mode)
            } catch {
                reader.problem = (error as? Snapshot.ImportError)?.errorDescription ?? "文件无法读取。请检查权限或重新导出。"
            }
        }
    }
}

struct SourceSettings: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.dismiss) private var dismiss
    let desk: Desk
    let connect: () -> Void
    let open: (ReadingMode) -> Void
    let demo: (Bool) -> Void
    @State private var alias = ""
    @State private var failed = false
    @State private var removing = false
    @State private var hidden = false

    var body: some View {
        NavigationStack {
            Form {
                Section(desk.mode.rawValue) {
                    if let f = desk.finance {
                        Pair(key: f.synthetic ? "财务示例" : "个人财务", value: f.dateLabel + " · " + f.statusLabel)
                    }
                    if let ledger = desk.ledger {
                        Pair(key: ledger.space.title, value: ledger.space.name)
                        Pair(key: "账本版本", value: "v" + ledger.report.version)
                        Pair(key: "收支期间", value: ledger.report.period)
                        Text("本机快照只读。需要更新时，请重新导出账本。").font(.footnote)
                    }
                    if desk.hasFinances || desk.investment?.data.includesBalances == true {
                        Toggle("隐藏数量和金额", isOn: $hidden).onChange(of: hidden) { _, _ in save() }
                    }
                }
                if let reading = desk.investment {
                    let model = reading.data
                    let c = model.coverage
                    Section("投资 · " + model.accountRef) {
                        Text(model.dateLine)
                        Text(model.holdingLine)
                        if let date = model.generatedAt { Text("导出于 " + Display.timestamp(date)) }
                        if let age = Display.age(model.asOf) { Text("研究资料来自\(age)，不含此后的变化。") }
                        Text("持仓日与研究日期分别记录，时间为上海时间。").font(.footnote)
                        if desk.mode != .demo {
                            TextField("账户别名", text: $alias).onSubmit { save() }
                            if alias != reading.preferences.alias { Button("保存别名") { save() } }
                        }
                        if !model.includesBalances {
                            Text("未导出金额和数量").readingSecondary()
                        }
                    }
                    Section("持仓资料") {
                        Pair(key: "公司身份已确认", value: count(c.identity))
                        Pair(key: "财务资料已核验", value: count(c.financial))
                        Pair(key: "基础指标可用", value: count(c.l1))
                        Pair(key: "情景估值可用", value: count(c.l2))
                        Limits(values: model.limitations)
                    }
                }
                Section("打开文件") {
                    Button("连接 WealthOS", action: connect).accessibilityIdentifier("sync.connect")
                    Button("导入并保留在本机") { open(.retained) }
                    Button("仅本次查看") { open(.temporary) }
                    if desk.mode != .retained && reader.store.exists {
                        Button("回到已保留的资料") {
                            perform {
                                try reader.restore()
                                dismiss()
                            }
                        }
                    }
                    if desk.mode != .demo || desk.ledger == nil { Button("查看账本示例") { demo(true) } }
                    if desk.mode != .demo || desk.ledger != nil { Button("查看示例") { demo(false) } }
                    Text("账本或月报均可与投资资料一起打开。保留时会替换上次选的全部文件，便签仍在。").font(.footnote)
                }
                Section {
                    if desk.mode != .retained {
                        Button("结束本次查看") {
                            perform {
                                try reader.restore()
                                dismiss()
                            }
                        }
                    }
                    if reader.store.exists {
                        Button("清除本机资料和便签", role: .destructive) { removing = true }
                    }
                } footer: {
                    Text("清除会移除 App 保留的快照、全部账户的便签和偏好。原文件与云盘副本不受影响。")
                }
            }.formStyle(.grouped).navigationTitle("资料与账户")
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) { Button("完成") { save(close: true) } }
                }
                .confirmationDialog("清除本机资料和全部便签？", isPresented: $removing, titleVisibility: .visible) {
                    Button("清除", role: .destructive) {
                        perform {
                            try reader.clear()
                            dismiss()
                        }
                    }
                }
                .alert("无法读写本机资料", isPresented: $failed) { Button("知道了", role: .cancel) {} }
        }.onAppear {
            alias = desk.investment?.preferences.alias ?? ""
            hidden = desk.hidden
        }
    }
    func count(_ n: Int?) -> String {
        guard let n, let total = desk.investment?.data.coverage.known else { return "未知" }
        return "\(n) / \(total) 只"
    }
    func perform(_ work: () throws -> Void) { do { try work() } catch { failed = true } }
    func save(close: Bool = false) {
        perform {
            try reader.modify { archive in
                archive.hidden = hidden
                if let reading = desk.investment {
                    archive.settings[reading.scope] = Preferences(alias: alias, hidden: hidden)
                }
            }
            if close { dismiss() }
        }
    }
}

enum Destination: String {
    case overview = "总览"
    case spending = "收支"
    case positions = "持仓"
    case research = "研究"
    case review = "复核"
    case assets = "资产"
    case accounts = "账户"
    case journal = "流水"
    var icon: String {
        switch self {
        case .overview: "square.grid.2x2"
        case .spending: "arrow.up.arrow.down"
        case .positions: "chart.pie"
        case .research: "book"
        case .review: "checklist"
        case .assets, .accounts: "building.columns"
        case .journal: "list.bullet.rectangle"
        }
    }
}
extension Desk {
    var tabs: [Destination] {
        if ledger != nil && investment == nil { return [.overview, .spending, .accounts, .journal] }
        if investment == nil { return [.overview, .spending, .assets] }
        if !hasFinances { return [.overview, .positions, .research, .review] }
        return [.overview, .spending, .positions, .research, .review]
    }
    var queue: Int { investment?.data.decisions.count ?? 0 }
}
struct Landing: View {
    let section: Destination
    let desk: Desk
    var body: some View {
        switch section {
        case .overview: Today(desk: desk)
        case .spending:
            if let ledger = desk.ledger { LedgerSpending(ledger: ledger) }
            else if let f = desk.finance { Spending(finance: f) }
        case .accounts: if let ledger = desk.ledger { LedgerAccounts(ledger: ledger) }
        case .journal: if let ledger = desk.ledger { LedgerJournal(ledger: ledger) }
        case .assets: if let f = desk.finance { BalanceSheet(finance: f) }
        case .positions: if let r = desk.investment { Positions(reading: r) }
        case .research: if let r = desk.investment { Research(reading: r) }
        case .review: if let r = desk.investment { Review(reading: r) }
        }
    }
}
#if os(macOS)
    struct DesktopTabs: View {
        @EnvironmentObject private var reader: Reader
        @Environment(\.colorScheme) private var mode
        let desk: Desk
        var body: some View {
            let i = desk.tabs.indices.contains(reader.active) ? reader.active : 0
            NavigationStack {
                VStack(spacing: 0) {
                    if i > 0 {
                        HStack {
                            Text(desk.tabs[i].rawValue).font(.largeTitle.bold())
                            Spacer()
                            Button {
                                reader.presented = true
                            } label: {
                                Image(systemName: "slider.horizontal.3").frame(width: 44, height: 44)
                            }
                            .buttonStyle(.plain).floatingGlass(Circle(), active: true)
                            .accessibilityLabel("资料与账户")
                        }.padding(.horizontal, 22).padding(.top, 12)
                    }
                    Landing(section: desk.tabs[i], desk: desk)
                }.foregroundStyle(Color.ink(mode)).background(Color.canvas(mode)).safeAreaInset(
                    edge: .bottom, spacing: 0
                ) {
                    Dock(
                        index: $reader.active, labels: desk.tabs.map(\.rawValue),
                        icons: desk.tabs.map(\.icon), count: desk.queue
                    )
                    .frame(maxWidth: 460).padding(.horizontal, 14).padding(.bottom, 12).aboveContent(
                        mode)
                }
            }.id(i)
        }
    }
#endif
