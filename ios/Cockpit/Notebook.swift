import CryptoKit
import Foundation
import SwiftUI

#if os(iOS)
    import UIKit
#else
    import AppKit
#endif

enum ReadingMode: String {
    case synced = "在线账本"
    case demo = "合成演示"
    case retained = "已保留在本机"
    case temporary = "仅本次查看"
}

struct Preferences: Codable {
    var alias = ""
    var hidden = false
}

struct Note: Codable, Identifiable {
    let id: UUID
    let created: Date
    var modified: Date
    let snapshot, scope, company, title, context: String
    let issue, security: String?
    var text: String
    var copied: Date?
    var summary: String { context + "\n我的问题：" + text }
}

struct Archive: Codable {
    var bytes: Data
    var finance: Finance?
    var ledgerBytes: Data?
    var wealthBytes: Data?
    var connectionID: UUID?
    var updatedAt: Date?
    var hidden: Bool?
    var notes = [Note]()
    var settings = [String: Preferences]()
}

// One atomic file. A failed replacement cannot discard the previous snapshot or its notes.
struct Notebook {
    let directory: URL
    init(directory: URL? = nil) {
        self.directory =
            directory
            ?? URL.applicationSupportDirectory
            .appendingPathComponent("io.clazz.InvestmentCockpit", isDirectory: true)
    }
    var url: URL { directory.appendingPathComponent("reading.plist") }
    var exists: Bool { FileManager.default.fileExists(atPath: url.path) }
    func read() throws -> Archive {
        try PropertyListDecoder().decode(Archive.self, from: Data(contentsOf: url))
    }
    func write(_ archive: Archive) throws {
        var dir = directory
        try FileManager.default.createDirectory(
            at: dir, withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700])
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try dir.setResourceValues(flags)
        let encoder = PropertyListEncoder()
        encoder.outputFormat = .binary
        let data = try encoder.encode(archive)
        #if os(iOS)
            try data.write(to: url, options: [.atomic, .completeFileProtection])
        #else
            try data.write(to: url, options: .atomic)
        #endif
    }
    func clear() throws { if exists { try FileManager.default.removeItem(at: url) } }
}

struct Reading {
    let data: Snapshot
    let key: String
    let scope: String
    let mode: ReadingMode
    var archive: Archive
    init(_ archive: Archive, mode: ReadingMode) throws {
        data = try Snapshot.decode(archive.bytes)
        key = data.snapshotId ?? SHA256.hash(data: archive.bytes).map { String(format: "%02x", $0) }.joined()
        scope = data.accountScope ?? "legacy." + key
        self.mode = mode
        self.archive = archive
    }
    var preferences: Preferences { archive.settings[scope] ?? Preferences() }
    var visibleBalances: Bool { data.includesBalances && !(archive.hidden ?? preferences.hidden) }
    var notes: [Note] { archive.notes.filter { $0.scope == scope } }
    func matches(_ note: Note, _ company: Issuer) -> Bool {
        guard scope == note.scope, note.company == company.id, note.issue == company.item?.issueId,
            note.security == nil || company.rows.contains(where: { $0.securityId == note.security })
        else { return false }
        return data.schemaVersion == 2 || key == note.snapshot
    }
    func summary(_ company: Issuer, selected: Position? = nil) -> String {
        var lines = [company.name + " · " + company.symbols, data.dateLine, data.holdingLine]
        if let alias = preferences.alias.nonempty { lines.insert("账户：" + alias, at: 0) }
        if mode == .demo { lines.insert("合成演示", at: 0) }
        if let item = company.item {
            if let id = item.issueId { lines.append("事项：" + id) }
            lines.append("变化：" + (item.notes.isEmpty ? item.summary : item.notes.joined(separator: "；")))
            lines += item.changes.map(\.summary)
        }
        for row in company.rows {
            let mark = selected?.symbol == row.symbol ? "（正在查看）" : ""
            let primary = row.theses.first(where: { $0.boundVersion != nil })
            let reason = primary.map { " · " + $0.title + "（" + Display.label($0.status) + "）" } ?? ""
            let version = primary?.boundVersion.map { " · 估值采用 v\($0)" } ?? ""
            lines.append(row.symbol + mark + " · " + row.statusText + reason + version)
        }
        lines.append("待核实：" + company.action)
        lines.append("资料：" + key)
        return lines.joined(separator: "\n")
    }
}

struct Desk {
    let mode: ReadingMode
    var investment: Reading?
    var archive: Archive
    let ledger: WealthLedger?
    let wealth: WealthSnapshot?
    var finance: Finance? { archive.finance }
    var hasFinances: Bool { ledger != nil || finance != nil }
    var hidden: Bool { archive.hidden ?? investment?.preferences.hidden ?? false }
    init(_ archive: Archive, mode: ReadingMode) throws {
        wealth = try archive.wealthBytes.map(WealthSnapshot.decode)
        guard wealth == nil || (archive.ledgerBytes == nil && archive.bytes.isEmpty)
        else { throw Snapshot.ImportError.selection }
        ledger = try wealth?.ledger ?? archive.ledgerBytes.map(WealthLedger.decode)
        guard archive.finance?.valid != false, ledger == nil || archive.finance == nil,
            !archive.bytes.isEmpty || archive.finance != nil || ledger != nil
        else {
            throw Snapshot.ImportError.invalid
        }
        self.mode = mode
        self.archive = archive
        investment = archive.bytes.isEmpty ? nil : try Reading(archive, mode: mode)
    }
    var name: String {
        if wealth?.demo == true { return "演示空间" }
        if mode == .synced { return "在线" }
        if mode == .demo { return "示例" }
        if finance?.synthetic == true { return "财务示例" }
        return mode == .temporary ? "临时查看" : "本机"
    }
}

@MainActor final class Reader: ObservableObject {
    let store: Notebook
    @Published var desk: Desk?
    @Published var syncState: SyncState = .paused
    var connection: SyncProfile?
    var syncWorker: Task<Void, Never>?
    var isForeground = true
    var current: Reading? { desk?.investment }
    @Published var problem: String?
    @Published var presented = false
    @Published var active = 0
    @Published var investmentSection = 0
    @Published var busy = false
    @Published var session = UUID()
    private var demo: Archive?
    init(store: Notebook = Notebook()) { self.store = store }

    func install(_ data: Data, mode: ReadingMode) throws {
        try install([data], mode: mode)
    }
    // Only combine files selected in the same operation. Never pair with an earlier account by date.
    func install(_ files: [Data], mode: ReadingMode) throws {
        guard connection == nil, mode != .synced, (1...2).contains(files.count) else { throw Snapshot.ImportError.selection }
        var archive = Archive(bytes: Data())
        struct Header: Decodable {
            let contract: String?
            let schemaVersion: Int?
        }
        var investment = false
        for file in files {
            guard file.count <= Snapshot.limit else { throw Snapshot.ImportError.tooLarge }
            guard let header = try? JSONDecoder().decode(Header.self, from: file) else {
                throw Snapshot.ImportError.invalid
            }
            if let contract = header.contract {
                guard header.schemaVersion == nil, archive.finance == nil, archive.ledgerBytes == nil, archive.wealthBytes == nil else {
                    throw Snapshot.ImportError.selection
                }
                if contract == WealthSnapshot.format {
                    archive.wealthBytes = file
                } else if contract == WealthLedger.format {
                    archive.ledgerBytes = file
                } else {
                    archive.finance = try Finance.decode(file)
                }
            } else {
                guard !investment else { throw Snapshot.ImportError.selection }
                archive.bytes = file
                investment = true
            }
        }
        if archive.finance != nil || archive.ledgerBytes != nil || archive.wealthBytes != nil { archive.hidden = mode != .demo }
        if mode == .retained && store.exists {
            let prior = try store.read()
            archive.notes = prior.notes
            archive.settings = prior.settings
        } else if mode == .demo, let demo {
            archive.notes = demo.notes
        }
        let next = try Desk(archive, mode: mode)
        if mode == .retained { try store.write(archive) }
        switchTo(next)
    }
    func switchTo(_ reading: Desk?) {
        if let old = current, old.mode == .demo { demo = old.archive }
        desk = reading
        session = UUID()
        active = 0
        investmentSection = 0
    }
    func restore() throws {
        if store.exists { switchTo(try Desk(store.read(), mode: .retained)) } else { switchTo(nil) }
    }
    func clear() throws {
        try store.clear()
        switchTo(nil)
        demo = nil
    }
    func modify(_ update: (inout Archive) -> Void) throws {
        guard var next = desk else { return }
        update(&next.archive)
        if next.mode == .retained { try store.write(next.archive) }
        next.investment?.archive = next.archive
        desk = next
    }
    func conceal(_ hidden: Bool) throws {
        let scope = current?.scope
        try modify { archive in
            archive.hidden = hidden
            if let scope { archive.settings[scope, default: Preferences()].hidden = hidden }
        }
    }
    func edit(_ text: String, company: Issuer?, selected: Position?, original: Note?) throws {
        guard let reading = current, let content = text.nonempty else { return }
        let now = Date()
        if let old = original {
            try modify { archive in
                guard let i = archive.notes.firstIndex(where: { $0.id == old.id }) else { return }
                archive.notes[i].text = content
                archive.notes[i].modified = now
                archive.notes[i].copied = nil
            }
        } else if let company {
            let note = Note(
                id: UUID(), created: now, modified: now, snapshot: reading.key, scope: reading.scope,
                company: company.id, title: company.name,
                context: reading.summary(company, selected: selected),
                issue: company.item?.issueId, security: selected?.securityId, text: content, copied: nil)
            try modify { $0.notes.insert(note, at: 0) }
        }
    }
    func markCopied(_ notes: [Note]) throws {
        let ids = Set(notes.map(\.id))
        guard !ids.isEmpty else { return }
        try modify { archive in
            for i in archive.notes.indices where ids.contains(archive.notes[i].id) {
                archive.notes[i].copied = Date()
            }
        }
    }
    func perform(_ action: () throws -> Void) {
        do { try action() } catch {
            problem = (error as? Snapshot.ImportError)?.errorDescription ?? "无法读写本机资料，请检查文件权限和可用空间。"
        }
    }
}
