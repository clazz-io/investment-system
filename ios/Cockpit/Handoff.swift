import SwiftUI

#if os(iOS)
    import UIKit
#else
    import AppKit
#endif

struct CopySummary: View {
    @EnvironmentObject private var reader: Reader
    let text: String
    let notes: [Note]
    @State private var copied = false
    var body: some View {
        Button {
            #if os(iOS)
                UIPasteboard.general.setItems(
                    [["public.utf8-plain-text": text]],
                    options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(600)])
            #else
                NSPasteboard.general.clearContents()
                guard NSPasteboard.general.setString(text, forType: .string) else {
                    reader.problem = "复制失败，请再试一次。"
                    return
                }
            #endif
            reader.perform { try reader.markCopied(notes) }
            copied = true
        } label: {
            Label(copied ? "已复制" : "复制复核摘要", systemImage: copied ? "checkmark" : "doc.on.doc").frame(
                minHeight: 44)
        }.accessibilityIdentifier(copied ? "copied" : "copy").onChange(of: text) { _, _ in copied = false }
            .sensoryFeedback(.success, trigger: copied) { _, new in new }
            .accessibilityHint("含研究信息和便签，复制后可自行粘贴")
    }
}

struct Handoff: View {
    @EnvironmentObject private var reader: Reader
    let company: Issuer
    let selected: Position?
    @State private var editing = false
    @Environment(\.colorScheme) private var mode
    var body: some View {
        if let reading = reader.current {
            let notes = reading.notes.filter { reading.matches($0, company) }
            let text =
                reading.summary(company, selected: selected) + notes.map { "\n我的问题：" + $0.text }.joined()
            VStack(alignment: .leading, spacing: 8) {
                Adaptive {
                    if selected == nil {
                        Button {
                            editing = true
                        } label: {
                            Label("记下问题", systemImage: "square.and.pencil").frame(minHeight: 44)
                        }
                    }
                    CopySummary(text: text, notes: notes)
                    Spacer(minLength: 0)
                    ShareLink(item: text) {
                        Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44)
                    }.accessibilityLabel("分享复核摘要")
                }
                if !notes.isEmpty {
                    ForEach(notes) { note in
                        Text(note.text).font(.subheadline).readingSecondary()
                    }
                }
            }.font(.subheadline.weight(.medium)).buttonStyle(.plain).foregroundStyle(Color.accent(mode))
                .sheet(isPresented: $editing) { NoteEditor(company: company, selected: selected) }
        }
    }
}

struct NotebookList: View {
    let reading: Reading
    @State private var edit: Note?
    var body: some View {
        let list = reading.notes.filter { note in reading.data.issuers.contains { reading.matches(note, $0) }
        }
        let old = reading.archive.notes.filter { note in !list.contains { $0.id == note.id } }
        if list.isEmpty { Notice(text: "还没有便签。在公司页点右下角的笔，可以随手记下问题。") }
        VStack(alignment: .leading, spacing: 0) { rows(list) }.sheet(item: $edit) { note in
            NoteEditor(company: nil, selected: nil, original: note)
        }
        if !old.isEmpty {
            DisclosureGroup("来自旧资料的便签（\(old.count)）") {
                Text("含其他账户的历史便签").font(.footnote).readingSecondary()
                rows(old)
            }.frame(minHeight: 44)
        }
    }
    @ViewBuilder func rows(_ notes: [Note]) -> some View {
        ForEach(notes) { note in
            VStack(alignment: .leading, spacing: 4) {
                Button {
                    edit = note
                } label: {
                    Tappable {
                        Text(note.title).font(.headline)
                        Text(note.text)
                        Text(
                            note.modified.formatted(date: .abbreviated, time: .shortened) + " · "
                                + (note.copied == nil ? "未复制" : "已复制")
                        )
                        .font(.footnote).readingSecondary()
                    }
                }.buttonStyle(.plain)
                CopySummary(text: note.summary, notes: [note])
            }
            Divider()
        }
    }
}

struct NoteEditor: View {
    @EnvironmentObject private var reader: Reader
    @Environment(\.dismiss) private var dismiss
    let company: Issuer?
    let selected: Position?
    var original: Note? = nil
    @State private var text = ""
    @FocusState private var focused: Bool
    @State private var deleting = false
    @State private var failed = false
    var body: some View {
        NavigationStack {
            Page {
                Text(company?.name ?? original?.title ?? "我的便签").font(.headline)
                TextField("还想核实什么？", text: $text, axis: .vertical).accessibilityIdentifier("question")
                    .lineLimit(4...12).focused($focused).textFieldStyle(.plain).padding(16)
                    .background(.background, in: RoundedRectangle(cornerRadius: 12))
                Text(reader.current?.mode == .retained ? "仅保存在本机" : "退出后不保留")
                    .font(.footnote).readingSecondary()
                if let original {
                    DisclosureGroup("记下问题时的资料") { Text(original.context).font(.subheadline) }
                    Button("删除便签", role: .destructive) { deleting = true }.frame(minHeight: 44)
                        .confirmationDialog("删除这条便签？", isPresented: $deleting) {
                            Button("删除便签", role: .destructive) {
                                do {
                                    try reader.modify { $0.notes.removeAll { $0.id == original.id } }
                                    dismiss()
                                } catch { failed = true }
                            }
                        }
                }
            }.navigationTitle(original == nil ? "记下问题" : "编辑便签")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("保存") {
                            do {
                                try reader.edit(
                                    text, company: company, selected: selected, original: original)
                                dismiss()
                            } catch { failed = true }
                        }.disabled(text.nonempty == nil)
                    }
                }
        }.onAppear {
            text = original?.text ?? ""
            focused = true
        }
        .interactiveDismissDisabled(text != (original?.text ?? ""))
        .alert("未能保存便签", isPresented: $failed) { Button("知道了", role: .cancel) {} }
        .privateSheet()
    }
}
