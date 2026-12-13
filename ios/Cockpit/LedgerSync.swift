import Foundation
import Security

enum SyncError: Error, Equatable {
    case conflict, rejected, forbidden, address, token, unauthorized, unavailable, mismatch, rollback, invalid, oversized, storage

    var message: String {
        switch self {
        case .rejected: "请核对日期、金额、账户和类别，再提交。"
        case .conflict: "账本版本或来源冲突。请刷新后核对原记录。"
        case .forbidden: "当前授权不允许此操作。"
        case .address: "请输入受信任的 HTTPS 服务地址，只填写域名和端口。"
        case .token: "请检查访问令牌格式。"
        case .unauthorized: "令牌已失效或空间访问权已撤销。请重新连接。"
        case .unavailable: "暂时无法连接服务。"
        case .mismatch: "返回的空间不匹配，已拒绝更新。"
        case .rollback: "服务端版本落后，请先核对账本。"
        case .invalid: "收到的账本未通过校验。"
        case .oversized: "账本超过同步容量。"
        case .storage: "无法安全读写同步资料。"
        }
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

// Send credentials only to an explicit origin. Never share cookies, cached responses or redirects.
struct LedgerClient {
    let origin: URL
    private let token: String

    init(address: String, token: String) throws {
        let input = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: input), let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path == "" || parts.percentEncodedPath == "/",
              !input.contains("\\"), (1...65535).contains(parts.port ?? 443),
              let url = parts.url else { throw SyncError.address }
        var allowed = parts.scheme?.lowercased() == "https"
        #if targetEnvironment(simulator) || os(macOS)
        allowed = allowed || (parts.scheme == "http" && host == "127.0.0.1" && parts.port != nil)
        #endif
        guard allowed else { throw SyncError.address }
        guard token.utf8.count == 43 && token.utf8.allSatisfy({
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 95 || $0 == 45
        }) else { throw SyncError.token }
        self.origin = url
        self.token = token
    }

    func profile(space: UUID, remember: Bool) -> SyncProfile {
        SyncProfile(origin: origin.absoluteString, token: token, space: space, remember: remember, id: UUID())
    }

    private func fetch(_ url: URL, limit: Int, post: Data? = nil) async throws -> Data? {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForResource = 35
        let session = URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let post {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = post
        }
        let (bytes, response) = try await session.bytes(for: request)
        guard let http = response as? HTTPURLResponse, http.url == url else { throw SyncError.invalid }
        switch http.statusCode {
        case 200: break
        case 201 where post != nil: break
        case 204: return nil
        case 401, 404: throw SyncError.unauthorized
        case 403: throw post == nil ? SyncError.unauthorized : SyncError.forbidden
        case 409: throw post == nil ? SyncError.rollback : SyncError.conflict
        case 400, 422: throw post == nil ? SyncError.invalid : SyncError.rejected
        case 413: throw SyncError.oversized
        case 429, 500...599: throw SyncError.unavailable
        default: throw SyncError.invalid
        }
        guard http.mimeType == "application/json" else { throw SyncError.invalid }
        guard response.expectedContentLength <= limit else { throw SyncError.oversized }
        var data = Data()
        for try await byte in bytes {
            guard data.count < limit else { throw SyncError.oversized }
            data.append(byte)
        }
        try Task.checkCancellation()
        return data
    }

    func spaces() async throws -> [WealthLedger.Space] {
        guard let data = try await fetch(origin.appending(path: "api/v1/spaces"), limit: 512 * 1024),
              let result = try? JSONDecoder().decode([WealthLedger.Space].self, from: data),
              Set(result.map(\.id)).count == result.count,
              result.allSatisfy({ ["PERSONAL", "FAMILY"].contains($0.kind) && $0.name.nonempty != nil })
        else { throw SyncError.invalid }
        return result
    }

    func read(space: UUID, after: UInt64?, wait: Bool) async throws -> Desk? {
        var url = origin.appending(path: "api/v1/spaces/\(space.uuidString.lowercased())/wealth-sync")
        if let after {
            url.append(queryItems: [URLQueryItem(name: "after", value: String(after)),
                                    URLQueryItem(name: "waitSeconds", value: wait ? "15" : "0")])
        }
        guard let data = try await fetch(url, limit: Snapshot.limit) else {
            guard after != nil else { throw SyncError.invalid }
            return nil
        }
        let archive = Archive(bytes: Data(), wealthBytes: data, hidden: true)
        guard let desk = try? Desk(archive, mode: .synced), let ledger = desk.ledger,
              let wealth = desk.wealth, let version = UInt64(wealth.version) else { throw SyncError.invalid }
        guard ledger.space.id == space else { throw SyncError.mismatch }
        if let after, version <= after { throw SyncError.rollback }
        return desk
    }

    func post(_ command: JournalCommand, space: UUID) async throws -> JournalReceipt {
        let url = origin.appending(path: "api/v1/spaces/\(space.uuidString.lowercased())/" + command.path)
        guard let data = try await fetch(url, limit: 4096, post: command.body),
              let receipt = try? JSONDecoder().decode(JournalReceipt.self, from: data),
              receipt.id.nonempty != nil else { throw SyncError.invalid }
        return receipt
    }

    func save(_ plan: HouseholdPlan, space: UUID) async throws -> String {
        guard plan.valid else { throw SyncError.invalid }
        let url = origin.appending(path: "api/v1/spaces/\(space.uuidString.lowercased())/plan")
        struct Saved: Decodable { let version: String }
        guard let data = try await fetch(url, limit: 4096, post: JSONEncoder().encode(plan)),
              let saved = try? JSONDecoder().decode(Saved.self, from: data),
              UInt64(saved.version) != nil else { throw SyncError.invalid }
        return saved.version
    }

    func insight(space: UUID, version: String, topic: String, useModel: Bool) async throws -> Insight {
        var url = origin.appending(path: "api/v1/spaces/\(space.uuidString.lowercased())/insights")
        url.append(queryItems: [URLQueryItem(name: "topic", value: topic)])
        guard let data = try await fetch(url, limit: 512 * 1024, post: useModel ? Data("{}".utf8) : nil),
              let result = try? JSONDecoder().decode(Insight.self, from: data),
              result.topic == topic, !result.asOf.isEmpty else { throw SyncError.invalid }
        guard result.version == version else { throw SyncError.mismatch }
        return result
    }
}

struct SyncProfile: Codable {
    let origin, token: String
    let space: UUID
    let remember: Bool
    let id: UUID
    func client() throws -> LedgerClient { try LedgerClient(address: origin, token: token) }
}

// The credential never enters Archive. A cache is usable only with the matching Keychain entry.
enum SyncVault {
    #if os(iOS)
    static var query: [String: Any] {
        let testing = ProcessInfo.processInfo.arguments.contains("-cockpitUITest")
        let name = ProcessInfo.processInfo.arguments.contains("-syncUITest") ? "sync-test" : "synthetic"
        return [kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: "io.clazz.InvestmentCockpit.ledger-sync",
                kSecAttrAccount as String: testing ? name : "active"]
    }

    static func save(_ profile: SyncProfile) throws {
        var entry = query
        entry[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        entry[kSecValueData as String] = try JSONEncoder().encode(profile)
        guard SecItemAdd(entry as CFDictionary, nil) == errSecSuccess else { throw SyncError.storage }
    }

    static func load() throws -> SyncProfile? {
        var query = Self.query
        query[kSecReturnData as String] = true
        var result: CFTypeRef?
        let code = SecItemCopyMatching(query as CFDictionary, &result)
        if code == errSecItemNotFound { return nil }
        guard code == errSecSuccess, let data = result as? Data else { throw SyncError.storage }
        return try JSONDecoder().decode(SyncProfile.self, from: data)
    }

    static func clear() throws {
        let code = SecItemDelete(query as CFDictionary)
        guard [errSecSuccess, errSecItemNotFound].contains(code) else { throw SyncError.storage }
    }
    #else
    static func save(_ profile: SyncProfile) throws { throw SyncError.storage }
    static func load() throws -> SyncProfile? { nil }
    static func clear() throws {}
    #endif
}

enum SyncState: Equatable {
    case checking, current, paused, retrying, stopped(SyncError)
    var label: String {
        switch self {
        case .checking: "正在核对版本"
        case .current: "实时同步中"
        case .paused: "已暂停"
        case .retrying: "连接中断，正在重试"
        case .stopped(let error): error.message
        }
    }
}

extension Reader {
    private var syncStore: Notebook { Notebook(directory: store.directory.appendingPathComponent("Sync")) }

    func start() throws {
        guard let profile = try SyncVault.load() else { try restore(); return }
        do {
            var archive = try syncStore.read()
            archive.hidden = true
            let cached = try Desk(archive, mode: .synced)
            guard archive.connectionID == profile.id, profile.remember, cached.ledger?.space.id == profile.space,
                  cached.investment == nil, cached.finance == nil else { throw SyncError.mismatch }
            _ = try profile.client()
            connection = profile
            switchTo(cached)
            refreshSync()
        } catch {
            try SyncVault.clear()
            try syncStore.clear()
            try restore()
            problem = "同步缓存无法使用，请重新连接。"
        }
    }

    func connect(_ profile: SyncProfile, first: Desk) throws {
        guard connection == nil, first.mode == .synced, first.ledger?.space.id == profile.space
        else { throw SyncError.mismatch }
        var next = first
        next.archive.connectionID = profile.id
        next.archive.updatedAt = Date()
        next.archive.hidden = true
        if profile.remember {
            do {
                try syncStore.write(next.archive)
                try SyncVault.save(profile)
            } catch {
                try? syncStore.clear()
                throw SyncError.storage
            }
        }
        connection = profile
        switchTo(next)
        refreshSync()
    }

    func pauseSync() {
        syncWorker?.cancel()
        syncWorker = nil
        if connection != nil { syncState = .paused }
    }

    func disconnect() {
        pauseSync()
        let remembered = connection?.remember == true
        connection = nil
        presented = false
        switchTo(nil)
        if remembered {
            do { try SyncVault.clear(); try syncStore.clear() }
            catch { problem = "无法清除同步数据，请解锁设备后重试。" }
        }
        perform { try restore() }
    }

    func refreshSync() {
        pauseSync()
        guard let profile = connection else { return }
        guard isForeground else { return }
        syncState = .checking
        syncWorker = Task { [weak self] in
            var wait = false
            var retry: UInt64 = 1
            while !Task.isCancelled, self?.connection?.id == profile.id {
                let version = self?.desk?.wealth.flatMap { UInt64($0.version) }
                do {
                    let client = try profile.client()
                    let result = try await client.read(space: profile.space, after: version, wait: wait)
                    try Task.checkCancellation()
                    guard let self, self.connection?.id == profile.id else { return }
                    if var next = result {
                        if let prior = self.desk?.wealth, next.wealth?.follows(prior) != true {
                            throw SyncError.rollback
                        }
                        if let old = self.desk?.ledger, let previous = UInt64(old.report.version),
                           let ledger = next.ledger, let fresh = UInt64(ledger.report.version), fresh < previous {
                            throw SyncError.rollback
                        }
                        next.archive.connectionID = profile.id
                        next.archive.updatedAt = Date()
                        next.archive.hidden = self.desk?.hidden ?? true
                        if profile.remember {
                            do { try self.syncStore.write(next.archive) }
                            catch { throw SyncError.storage }
                        }
                        // Reset drill-downs of the previous version, retaining the selected tab.
                        self.desk = next
                        self.session = UUID()
                    }
                    self.syncState = .current
                    retry = 1
                    // A misconfigured proxy may immediately return 204. Bound its request rate.
                    if result == nil && wait { try await Task.sleep(nanoseconds: 250_000_000) }
                    wait = true
                } catch {
                    guard !Task.isCancelled, self?.connection?.id == profile.id else { return }
                    let failure = error as? SyncError ?? .unavailable
                    if failure == .unauthorized {
                        self?.disconnect()
                        self?.problem = failure.message
                        return
                    }
                    if failure != .unavailable {
                        self?.syncState = .stopped(failure)
                        return
                    }
                    self?.syncState = .retrying
                    do { try await Task.sleep(nanoseconds: retry * UInt64.random(in: 750_000_000...1_000_000_000)) }
                    catch { return }
                    retry = min(retry * 2, 30)
                    wait = false
                }
            }
        }
    }
}
