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

struct CockpitRoot: View {
    @Environment(\.colorScheme) private var mode
    @Environment(\.scenePhase) private var phase
    @State private var snapshot: Snapshot?
    @State private var session = UUID()
    @State private var sample = true
    @State private var picking = false
    @State private var source = false
    @State private var pickAfterDismiss = false
    @State private var loading = false
    @State private var error = ""
    @State private var failed = false
    @State private var active = 0

    var body: some View {
        ZStack {
            if let model = snapshot {
                TabView(selection: $active) {
                    tab(model) { Today(model: model) }
                        .tabItem { Label("今日", systemImage: "sun.max") }.tag(0)
                    tab(model) { Positions(model: model) }
                        .tabItem { Label("持仓", systemImage: "rectangle.stack") }.tag(1)
                    tab(model) { Research(model: model) }
                        .tabItem { Label("研究", systemImage: "text.book.closed") }.tag(2)
                    tab(model) { History(model: model) }
                        .tabItem { Label("复核", systemImage: "clock.arrow.circlepath") }.tag(3)
                }.id(session).privacySensitive(!sample)
            } else if !loading {
                VStack(spacing: 20) {
                    Mark().frame(width: 80, height: 80).clipShape(RoundedRectangle(cornerRadius: 20))
                    Text("投资驾驶舱").font(.title.bold())
                    Button("打开快照") { picking = true }.buttonStyle(.borderedProminent)
                    Button("查看合成演示") { loadSample() }
                }
            }
            if loading {
                ProgressView("正在读取快照").padding(28).background(
                    .regularMaterial, in: RoundedRectangle(cornerRadius: 20))
            }
            #if os(iOS)
                if !sample && phase != .active {
                    Color.pine.ignoresSafeArea()
                    Image(systemName: "lock.fill").font(.largeTitle).foregroundStyle(.white)
                }
            #endif
        }
        .tint(.accent(mode))
        .task { if snapshot == nil { loadSample() } }
        .sheet(
            isPresented: $source,
            onDismiss: {
                if pickAfterDismiss {
                    pickAfterDismiss = false
                    picking = true
                }
            }
        ) {
            if let model = snapshot {
                SnapshotSource(model: model, sample: sample) {
                    pickAfterDismiss = true
                    source = false
                } reset: {
                    source = false
                    loadSample()
                }
                #if os(iOS)
                    .privacySensitive(!sample)
                    .overlay {
                        if !sample && phase != .active { Color.pine.ignoresSafeArea() }
                    }
                #endif
                #if os(macOS)
                    .frame(width: 400, height: 560)
                #endif
            }
        }
        .fileImporter(isPresented: $picking, allowedContentTypes: [.json], allowsMultipleSelection: false) {
            selection in
            do {
                guard let url = try selection.get().first else { return }
                load(url, sample: false)
            } catch {
                if (error as NSError).code != NSUserCancelledError { report(error) }
            }
        }
        .alert("未切换快照", isPresented: $failed) {
            Button("知道了", role: .cancel) {}
        } message: {
            Text(error)
        }
    }

    private func tab<Content: View>(_ model: Snapshot, @ViewBuilder content: () -> Content) -> some View {
        NavigationStack {
            content()
                .safeAreaInset(edge: .top, spacing: 0) {
                    Button {
                        source = true
                    } label: {
                        HStack(spacing: 9) {
                            Mark().frame(width: 28, height: 28).clipShape(RoundedRectangle(cornerRadius: 7))
                            VStack(alignment: .leading, spacing: 2) {
                                Text(sample ? "合成演示" : "离线快照 · " + model.accountRef)
                                    .font(.caption.weight(.semibold))
                                Text(Display.timestamp(model.asOf) + " 截止")
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Label("切换快照", systemImage: "folder").font(.caption.weight(.medium))
                        }.contentShape(Rectangle()).padding(.horizontal, 19).padding(.vertical, 9)
                            .background(Color.canvas(mode))
                    }.buttonStyle(.plain).disabled(loading)
                }
        }
    }

    private func loadSample() {
        guard let file = Bundle.main.url(forResource: "Sample", withExtension: "json") else {
            report(Snapshot.ImportError.invalid)
            return
        }
        load(file, sample: true)
    }

    private func load(_ url: URL, sample isDemo: Bool) {
        guard !loading else { return }
        loading = true
        Task {
            defer { loading = false }
            do {
                let next = try await Task.detached(priority: .userInitiated) { try Snapshot.read(from: url) }
                    .value
                active = 0
                snapshot = next
                sample = isDemo
                session = UUID()
            } catch { report(error) }
        }
    }

    private func report(_ cause: Error) {
        error = (cause as? Snapshot.ImportError)?.errorDescription ?? "文件无法打开，请检查本地文件权限。"
        failed = true
    }
}

struct SnapshotSource: View {
    @Environment(\.dismiss) private var dismiss
    let model: Snapshot
    let sample: Bool
    let open: () -> Void
    let reset: () -> Void

    var body: some View {
        NavigationStack {
            Page {
                Panel {
                    Tag(label: sample ? "合成演示" : "外部文件 · 仅本次会话")
                    Pair(key: "账户", value: model.accountRef)
                    Pair(key: "研究截止", value: Display.timestamp(model.asOf))
                    Pair(key: "持仓快照", value: model.snapshotDate ?? "未知")
                    Pair(key: "资金与股数", value: model.includesBalances ? "已包含" : "未导出")
                }
                Button(action: open) {
                    Label("从文件打开快照", systemImage: "folder").frame(maxWidth: .infinity)
                }.buttonStyle(.borderedProminent).controlSize(.large)
                if !sample {
                    Button("清除当前快照并返回演示", role: .destructive, action: reset)
                        .buttonStyle(.bordered)
                }
                Text("在桌面导出").font(.headline)
                Text("使用 ledger research mobile-export 生成快照，通过个人设备间的安全方式传输，再选择 JSON 文件。只打开自己导出的文件。")
                Text("离线只读。导入内容只在内存中保留，切换或退出进程后不再保留。原文件仍由你管理。")
            }.font(.subheadline).navigationTitle("数据来源")
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("完成") { dismiss() } } }
        }
    }
}
