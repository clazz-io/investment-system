import SwiftUI

struct SyncLogin: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var token = ""
    @State private var remember = false
    @State private var spaces: [WealthLedger.Space] = []
    @State private var issue: String?
    @State private var loading = false
    @State private var work: Task<Void, Never>?

    var body: some View {
        NavigationStack {
            Form {
                if spaces.isEmpty {
                    Section {
                        TextField("https://", text: $address)
                            .accessibilityIdentifier("sync.origin")
                            #if os(iOS)
                                .keyboardType(.URL).textInputAutocapitalization(.never)
                            #endif
                        SecureField("设备访问令牌", text: $token)
                            .accessibilityIdentifier("sync.token")
                    } header: { Text("WealthOS 服务") } footer: {
                        Text("只连接你信任的服务。使用本机设备令牌。保存规划需要写入权限，不会发起交易。")
                    }.autocorrectionDisabled().disabled(loading)
                    Section {
                        Button("读取可用空间") { request(nil) }
                            .disabled(loading || token.isEmpty || address.isEmpty)
                            .accessibilityIdentifier("sync.spaces")
                    }
                } else {
                    Section {
                        ForEach(spaces, id: \.id) { space in
                            Button {
                                request(space.id)
                            } label: {
                                HStack {
                                    Image(systemName: space.kind == "FAMILY" ? "person.2" : "person")
                                    VStack(alignment: .leading, spacing: 5) {
                                        Text(space.name).font(.headline)
                                        Text(space.title + " · " + space.id.uuidString.prefix(8))
                                            .font(.caption).readingSecondary()
                                    }
                                    Spacer()
                                    Image(systemName: "chevron.right").font(.caption)
                                }.frame(minHeight: 46).contentShape(Rectangle())
                            }.accessibilityIdentifier("sync.space")
                        }
                    } header: { Text("选择要同步的空间") } footer: {
                        Text("连接后，其他资料仍留在本机。断开连接后可回到之前保存的资料。")
                    }.disabled(loading)
                    #if os(iOS)
                    Section {
                        Toggle("在这台设备上记住连接", isOn: $remember)
                            .accessibilityIdentifier("sync.remember")
                    } footer: {
                        Text("开启后，令牌存入本机钥匙串，账本保留在受保护的缓存中，重启后自动重连。关闭时仅本次有效。")
                    }.disabled(loading)
                    #endif
                    Button("更换服务或令牌") { spaces = []; token = ""; issue = nil }.disabled(loading)
                }
                if loading { ProgressView(spaces.isEmpty ? "正在读取空间" : "正在校验账本") }
                if let issue { Notice(text: issue, warning: true) }
            }.formStyle(.grouped)
                .navigationTitle("连接 WealthOS").inlineTitle()
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("取消") { work?.cancel(); dismiss() }
                    }
                }
        }
        .onDisappear { work?.cancel(); token = "" }
        #if DEBUG && targetEnvironment(simulator)
        // The isolated UI test uses a single-use loopback credential. Never put it in XCTest logs.
        .onAppear {
            let args = ProcessInfo.processInfo.arguments
            guard args.contains("-cockpitUITest"), args.contains("-syncUITest") else { return }
            let url = URL.cachesDirectory.appendingPathComponent("synthetic-sync-input")
            guard let input = try? String(contentsOf: url, encoding: .utf8) else { return }
            let parts = input.split(separator: "\n")
            guard parts.count == 2, let port = UInt16(parts[0]), port > 0 else { return }
            try? FileManager.default.removeItem(at: url)
            address = "http://127.0.0.1:\(port)"
            token = String(parts[1])
        }
        #endif
    }

    private func request(_ space: UUID?) {
        guard !loading else { return }
        issue = nil
        loading = true
        work = Task { @MainActor in
            defer { loading = false }
            do {
                let client = try LedgerClient(address: address, token: token)
                if let space {
                    guard let next = try await client.read(space: space, after: nil, wait: false) else {
                        throw SyncError.invalid
                    }
                    try Task.checkCancellation()
                    try reader.connect(client.profile(space: space, remember: remember), first: next)
                    dismiss()
                } else {
                    let listed = try await client.spaces()
                    try Task.checkCancellation()
                    spaces = listed
                    if spaces.isEmpty { issue = "此身份还没有可访问的空间。" }
                }
            } catch {
                if !Task.isCancelled { issue = (error as? SyncError ?? .unavailable).message }
            }
        }
    }
}

struct SyncIndicator: View {
    @EnvironmentObject private var reader: Reader
    var body: some View {
        if reader.connection != nil {
            Button { reader.presented = true } label: {
                HStack {
                    Tag(label: reader.syncState.label, warning: reader.syncState != .current)
                    Spacer()
                    if let date = reader.desk?.archive.updatedAt {
                        Text(date, style: .time).font(.footnote.monospacedDigit()).readingSecondary()
                    }
                    Image(systemName: "arrow.triangle.2.circlepath").font(.footnote)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityIdentifier("sync.status")
        }
    }
}

struct SyncSettings: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.dismiss) private var dismiss
    @State private var confirm = false

    var body: some View {
        NavigationStack {
            Form {
                if let profile = reader.connection, let desk = reader.desk, let ledger = desk.ledger {
                    Section("同步状态") {
                        Tag(label: reader.syncState.label, warning: reader.syncState != .current)
                        Pair(key: ledger.space.title, value: ledger.space.name)
                        if let report = desk.wealth {
                            Pair(key: "财富版本", value: "v" + report.version)
                            if let investments = report.investment {
                                Pair(key: "投资版本", value: investments.revision)
                                Pair(key: "汇率版本", value: investments.fxVersion)
                                Pair(key: "研究版本", value: investments.researchVersion)
                            }
                        }
                        Pair(key: "账本版本", value: "v" + ledger.report.version)
                        Pair(key: "收支期间", value: ledger.report.period)
                        if let date = desk.archive.updatedAt {
                            Pair(key: "上次更新", value: date.formatted(date: .abbreviated, time: .standard))
                        }
                        Button("立即检查更新") { reader.refreshSync() }.accessibilityIdentifier("sync.refresh")
                    }
                    Section("连接与隐私") {
                        Text(profile.origin).font(.footnote).readingSecondary()
                        Toggle("隐藏金额", isOn: Binding(
                            get: { reader.desk?.hidden ?? true },
                            set: { hidden in reader.perform { try reader.conceal(hidden) } }
                        ))
                        Text(profile.remember ? "已记住连接，重启后自动重连。" : "本次连接仅在内存中保留。")
                            .font(.footnote)
                        Text("同步账本、投资和规划。离开前台暂停，返回时自动核对。")
                            .font(.footnote).readingSecondary()
                    }
                    Section {
                        Button("断开连接", role: .destructive) { confirm = true }
                    } footer: {
                        Text("断开会清除同步令牌和同步缓存，保留离线导入的文件和便签。")
                    }
                }
            }.formStyle(.grouped).navigationTitle("账本同步").inlineTitle()
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) { Button("完成") { dismiss() } }
                }
                .confirmationDialog("断开并清除本机同步数据？", isPresented: $confirm, titleVisibility: .visible) {
                    Button("断开并清除", role: .destructive) { reader.disconnect() }
                }
        }
    }
}
