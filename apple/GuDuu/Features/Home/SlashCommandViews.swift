// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct NativeSlashCommandItem: Identifiable, Equatable {
    let id: String
    let command: String
    let label: String
    let template: String
    var available: Bool = true
    var kind: String = "command"
    var unavailableReason: String = ""

    enum Context: String { case mainAI, channel, direct }

    static func catalog(skills: [NodeJSON], commands: [NodeJSON] = [], language: String, context: Context) -> [NativeSlashCommandItem] {
        let builtins = matches(for: "/", language: language, context: context)
        let skillIDs = Set(skills.map { $0["id"].text })
        var result = builtins.map { item in
            var entry = item
            // Only advertise execution when the server actually supplies this command.
            entry.available = context == .mainAI && commands.contains { $0["id"].text == item.id && $0["enabled"].flag }
            entry.unavailableReason = entry.available ? "" : (AuthCopy.text("Command execution is not connected yet", language: language))
            return entry
        }.filter { !skillIDs.contains($0.id) }
        for skill in skills {
            let id = skill["id"].text
            guard !id.isEmpty, id.count <= 80, id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_") }) else { continue }
            let ready = skill["enabled"].flag && skill["missing"].items.isEmpty && !skill["content"].text.isEmpty
            let routed = context == .mainAI
            let reason = !routed ? (AuthCopy.text("Skill execution is not connected in this chat", language: language))
                : !skill["enabled"].flag ? (AuthCopy.text("Skill disabled", language: language))
                : !skill["missing"].items.isEmpty ? (AuthCopy.text("Missing connections: ", language: language)) + skill["missing"].items.map(\.text).joined(separator: ", ")
                : (AuthCopy.text("Skill instructions unavailable", language: language))
            result.append(.init(id: id, command: "/" + id, label: skill["name"].text,
                                template: skill["description"].text, available: ready && routed,
                                kind: "skill", unavailableReason: ready && routed ? "" : reason))
        }
        var seen = Set<String>()
        return result.filter { seen.insert($0.id).inserted }
    }

    /// Only an available command can be inserted; grey items never reach the composer.
    static func selection(_ item: NativeSlashCommandItem) -> NativeSlashCommandItem? {
        item.available ? item : nil
    }

    /// VoiceOver hint: why a grey item cannot be used, or what selecting does.
    func accessibilityHint(language: String) -> String {
        available ? AuthCopy.interface("Inserts the command into the message. Send runs it.", language: language)
            : [AuthCopy.interface("Unavailable.", language: language), unavailableReason].filter { !$0.isEmpty }.joined(separator: " ")
    }

    static func ordered(_ items: [NativeSlashCommandItem], order: [String], last: String, recommend: Bool) -> [NativeSlashCommandItem] {
        let positions = Dictionary(order.enumerated().map { ($0.element, $0.offset) }, uniquingKeysWith: { a, _ in a })
        return items.enumerated().sorted { a, b in
            if (a.element.id == last) != (b.element.id == last) { return a.element.id == last }
            if recommend && a.element.available != b.element.available { return a.element.available }
            return (positions[a.element.id] ?? (order.count + a.offset)) < (positions[b.element.id] ?? (order.count + b.offset))
        }.map(\.element)
    }

    static func applying(_ item: NativeSlashCommandItem, to draft: String) -> String {
        var remainder = draft
        if remainder.hasPrefix("/") {
            if let space = remainder.firstIndex(where: { $0.isWhitespace }) {
                remainder = String(remainder[space...]).trimmingCharacters(in: .whitespacesAndNewlines)
            } else { remainder = "" }
        }
        return item.command + " " + remainder
    }

    static func matches(for draft: String, language: String, context: Context = .mainAI) -> [NativeSlashCommandItem] {
        guard draft.hasPrefix("/"), !draft.contains(where: { $0.isWhitespace }) else { return [] }
        let zh = language.hasPrefix("zh")
        let ja = language == "ja"
        let ko = language == "ko"
        func l(_ z: String, _ e: String, _ j: String, _ k: String) -> String { zh ? z : ja ? j : ko ? k : e }
        if context != .mainAI {
            let group = context == .channel
            let items: [NativeSlashCommandItem] = [
                .init(id: "meeting", command: "/meeting", label: AuthCopy.interface("Arrange a meeting", language: language), template: AuthCopy.interface(group ? "ui.SlashCommand.meeting.group" : "ui.SlashCommand.meeting.direct", language: language)),
                .init(id: "update", command: "/update", label: AuthCopy.interface("Share progress", language: language), template: AuthCopy.interface("Here’s a progress update:\nCompleted: \nNext steps: \nHelp needed: ", language: language)),
                .init(id: "confirm", command: "/confirm", label: AuthCopy.interface("Request confirmation", language: language), template: AuthCopy.interface("Please confirm the following:\nDetails: \nReply requested by: ", language: language))
            ]
            let needle = String(draft.dropFirst()).lowercased()
            return items.filter { $0.command.dropFirst().hasPrefix(needle) || $0.label.lowercased().contains(needle) }
        }
        let all: [NativeSlashCommandItem] = [
            .init(id: "scan", command: "/scan", label: AuthCopy.interface("Scan channels", language: language), template: AuthCopy.interface("Scan all my watched channels now and summarize what needs attention.", language: language)),
            .init(id: "email", command: "/email", label: AuthCopy.interface("inline.SlashCommandViews.Check email", language: language), template: AuthCopy.interface("Check my unread emails and summarize the important ones.", language: language)),
            .init(id: "reply", command: "/reply", label: AuthCopy.interface("Draft email reply", language: language), template: AuthCopy.interface("Help me draft and confirm sending an email reply to ", language: language)),
            .init(id: "github", command: "/github", label: AuthCopy.interface("Check GitHub", language: language), template: AuthCopy.interface("Check the latest open issues and pull requests in my GitHub repository.", language: language)),
            .init(id: "terminal", command: "/terminal", label: AuthCopy.interface("Terminal dev", language: language), template: AuthCopy.interface("Prepare an L3 isolated worktree development task for Desktop AI Terminal: ", language: language)),
            .init(id: "surface", command: "/surface", label: AuthCopy.interface("UI surface", language: language), template: AuthCopy.interface("List the interface features, connected services, and open items you currently see on iOS.", language: language)),
        ]
        let needle = draft.lowercased()
        return all.filter { $0.command.hasPrefix(needle) || $0.label.lowercased().contains(needle.dropFirst()) }
    }
}

struct NativeSlashCommandBar: View {
    @ScaledMetric(relativeTo: .body) private var rowHeight: CGFloat = 56
    let draft: String
    let language: String
    var context: NativeSlashCommandItem.Context = .mainAI
    var skills: [NodeJSON] = []
    var commands: [NodeJSON] = []
    var accountKey: String = "preview"
    let onSelect: (NativeSlashCommandItem) -> Void
    @State private var order: [String] = []
    @State private var last = ""
    @State private var recommend = true
    @State private var managing = false
    private var preferenceKey: String { "guduu.commands.v1." + accountKey + "." + context.rawValue }
    private var catalog: [NativeSlashCommandItem] { NativeSlashCommandItem.catalog(skills: skills, commands: commands, language: language, context: context) }
    private var items: [NativeSlashCommandItem] {
        guard draft.hasPrefix("/"), !draft.contains(where: { $0.isWhitespace }) else { return [] }
        let query = String(draft.dropFirst()).lowercased()
        return NativeSlashCommandItem.ordered(catalog, order: order, last: last, recommend: recommend)
            .filter { query.isEmpty || $0.command.dropFirst().lowercased().hasPrefix(query) || $0.label.localizedCaseInsensitiveContains(query) }
    }
    private func save() {
        UserDefaults.standard.set(order, forKey: preferenceKey + ".order")
        UserDefaults.standard.set(last, forKey: preferenceKey + ".last")
        UserDefaults.standard.set(recommend, forKey: preferenceKey + ".recommend")
    }
    private func row(_ item: NativeSlashCommandItem) -> some View {
        HStack(spacing: 12) {
            Text(item.command).font(.system(size: TerminalTypography.readingSize(13), weight: .semibold, design: .monospaced))
                .foregroundStyle(item.available ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.4))
                .lineLimit(1).minimumScaleFactor(0.75).frame(width: 118, alignment: .leading)
            VStack(alignment: .leading, spacing: 3) {
                Text(item.label).font(.system(size: TerminalTypography.readingSize(13), weight: .medium)).lineLimit(1)
                Text(!item.available ? item.unavailableReason : item.id == last ? (AuthCopy.text("Last selected", language: language)) : item.kind == "skill" ? "Skill" : (AuthCopy.text("Suggested command", language: language)))
                    .font(.system(size: TerminalTypography.readingSize(10))).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
        }.foregroundStyle(item.available ? TerminalTheme.ink : TerminalTheme.ink.opacity(0.45))
    }
    var body: some View {
        Group {
            if draft.hasPrefix("/"), !draft.contains(where: { $0.isWhitespace }) {
                VStack(spacing: 0) {
                    HStack {
                        Text(AuthCopy.text("Commands & Skills", language: language)).font(.system(size: TerminalTypography.readingSize(11))).foregroundStyle(.secondary)
                        Spacer()
                        Button(AuthCopy.text("Manage / Sort", language: language)) { managing = true }
                            .font(.system(size: TerminalTypography.readingSize(12))).frame(minHeight: 36)
                    }.padding(.horizontal, 14)
                    if items.isEmpty {
                        Text(AuthCopy.text("No matching commands", language: language)).font(.system(size: TerminalTypography.readingSize(13))).padding(16)
                    } else {
                        ScrollView {
                            VStack(spacing: 0) {
                                ForEach(items) { item in
                                    Button {
                                        guard let chosen = NativeSlashCommandItem.selection(item) else { return }
                                        last = chosen.id; save(); onSelect(chosen)
                                    } label: {
                                        row(item).padding(.horizontal, 14).frame(height: rowHeight).contentShape(Rectangle())
                                    }.buttonStyle(.plain)
                                        .disabled(!item.available)
                                        .accessibilityHint(item.accessibilityHint(language: language))
                                        .accessibilityIdentifier("command.option." + item.id)
                                }
                            }.scrollTargetLayout()
                        }.frame(height: CGFloat(min(items.count, 4)) * rowHeight)
                            .scrollTargetBehavior(.viewAligned).clipped()
                    }
                }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .accessibilityIdentifier("composer.commands")
            }
        }.task(id: preferenceKey) {
            order = UserDefaults.standard.stringArray(forKey: preferenceKey + ".order") ?? []
            last = UserDefaults.standard.string(forKey: preferenceKey + ".last") ?? ""
            recommend = UserDefaults.standard.object(forKey: preferenceKey + ".recommend") as? Bool ?? true
        }
        .sheet(isPresented: $managing) {
            NavigationStack {
                List {
                    Section {
                        GuDuuToggle(AuthCopy.text("Recommend available commands first", language: language), isOn: $recommend)
                            .onChange(of: recommend) { _, _ in save() }
                        if let recent = catalog.first(where: { $0.id == last }) {
                            LabeledContent(AuthCopy.text("Last selected", language: language), value: recent.command)
                        }
                    }
                    Section {
                        ForEach(NativeSlashCommandItem.ordered(catalog, order: order, last: "", recommend: false)) { item in row(item) }
                            .onMove { source, destination in
                                var current = NativeSlashCommandItem.ordered(catalog, order: order, last: "", recommend: false).map(\.id)
                                current.move(fromOffsets: source, toOffset: destination)
                                order = current; save()
                            }
                    } header: { Text(AuthCopy.text("Drag handles to reorder", language: language)) }
                    footer: { FeatureHelp(text: AuthCopy.text("Order is saved on this device for each account and chat type. Selecting only inserts a command; Send executes it. Gray items are not connected.", language: language)) }
                }.environment(\.editMode, .constant(.active))
                    .scrollContentBackground(.hidden).background(TerminalTheme.background)
                    .guduuSheetBar(AuthCopy.text("Commands & Skills", language: language)) { EmptyView() } trailing: {
                        Button { managing = false } label: { TerminalControlIcon(symbol: "xmark") }.buttonStyle(.plain)
                    }
            }.tint(TerminalTheme.accent)
        }.tint(TerminalTheme.accent)
    }
}

/// Shared catalog projection only. Feed never receives provider credentials.
