// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import UIKit
import CryptoKit
import QuickLook
import QuickLookThumbnailing
import UniformTypeIdentifiers
import PhotosUI
import CoreTransferable
import VisionKit
import AVFoundation
import AVKit
import CoreImage

struct AIChatTools: View {
    let model: HomeModel
    let initialPage: String
    /// Inside the Mac's side panel, which stays open while a message is shown or a chat is changed.
    var embedded = false
    var openCompanion: (() -> Void)? = nil
    @State private var page = "menu"
    @State private var query = ""
    @State private var name = ""
    @State private var confirmDelete = false
    @State private var reading: String?
    @State private var fileError = false
    @State private var previewURL: URL?
    @State private var temporaryDirectory: URL?
    @State private var active = true
    @Environment(\.dismiss) private var dismissSheet
    private func dismiss() { if !embedded { dismissSheet() } }
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key: String) -> String { ChatToolsCopy.text(key, language: language) }
    @State private var executionDetail: HomeIdea?
    @State private var panelTab = 1
    private func label(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant","en","ja","ko"].firstIndex(of: language) ?? 1]
    }
    @State private var replayError = false
    @State private var replayBusy = false
    @State private var deletingSnapshot: String?
    private func replayAction(_ turn: String, delete: Bool) async {
        guard !replayBusy else { return }
        let thread = model.ai["thread"].text
        replayBusy = true; replayError = false
        defer { replayBusy = false }
        do {
            if delete {
                _ = try await model.api.ai(["action":.string("execution_replay_delete"),"turn":.string(turn)])
                try model.check()
                guard active, model.ai["thread"].text == thread else { return }
                await model.refreshAI(); return
            }
            let data = try await model.api.replaySnapshot(turn: turn)
            try model.check()
            guard active, model.ai["thread"].text == thread else { return }
            cleanup()
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-replay-" + UUID().uuidString)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            temporaryDirectory = folder
            let url = folder.appendingPathComponent("request-replay.json")
            try data.write(to: url, options: [.atomic, .completeFileProtection])
            previewURL = url
        } catch { replayError = true }
    }
    @ViewBuilder private var replayControls: some View {
        GuDuuToggle(AuthCopy.interface("Record the next request only", language: language),
               isOn: Binding(get: { model.recordNextReplay }, set: { model.recordNextReplay = $0 }))
            .disabled(!model.replayAvailable || model.chatRunning)
            .accessibilityIdentifier("replay.recordNext")
            .actionConfirmation(.deleteSnapshot, language: language, item: $deletingSnapshot, busy: replayBusy) { turn in
                Task { await replayAction(turn, delete: true) }
            }
        Text(AuthCopy.interface("Includes original context and tool results, encrypted for 24 hours. Export is for offline replay; it never resends mail or executes actions.", language: language))
            .font(.footnote).foregroundStyle(.secondary)
        ForEach(model.turns.filter { !$0["execution_replay"]["state"].text.isEmpty }, id: \.turnID) { turn in
            VStack(alignment: .leading, spacing: 8) {
                Text(turn["text"].text).lineLimit(2)
                Text(turn["execution_replay"]["state"].text == "captured"
                     ? AuthCopy.interface("Capture sealed", language: language)
                     : AuthCopy.interface("Recording or incomplete", language: language))
                    .font(.caption).foregroundStyle(.secondary)
                HStack {
                    Button(AuthCopy.interface("View original snapshot", language: language)) { Task { await replayAction(turn.turnID, delete: false) } }
                    Button(AuthCopy.interface("Delete snapshot", language: language), role: .destructive) { deletingSnapshot = turn.turnID }
                }.disabled(replayBusy)
            }.padding(.vertical, 6)
        }
        if replayError { Text(AuthCopy.interface("Snapshot expired, source changed, or temporarily unavailable.", language: language)).font(.footnote) }
    }
    @State private var historyRows: [NodeJSON] = []
    @State private var historyNext = 0
    @State private var historyReady = false
    @State private var historyBusy = false
    @State private var historyError = false
    private func loadHistory(reset: Bool) async {
        guard !historyBusy else { return }
        historyBusy = true
        defer { historyBusy = false }
        do {
            let result = try await model.api.ai(["action": .string("approval_history"), "revision": .string(""),
                                                 "before": .number(Double(reset ? 0 : historyNext))])
            try model.check()
            guard case .array(let rows) = result["records"], let next = Int(exactly: result["next"].number) else { throw AuthFailure.invalidResponse }
            historyRows = reset ? rows : historyRows + rows
            historyNext = next
            historyReady = true
            historyError = false
        } catch {
            historyRows = model.turns.reversed().compactMap { turn in
                var events = turn["connection_cards"].items.filter { !$0["action"].text.isEmpty && $0["kind"].text != "capability_unavailable" }.map { card in
                    NodeJSON.object(["operation":card["action"], "state":.string("authorization_requested")])
                }
                let receipt = turn["native_action_receipt"]
                if !receipt["status"].text.isEmpty { events.append(.object(["operation":receipt["intent"],"state":receipt["status"]])) }
                guard !events.isEmpty else { return nil }
                return .object(["id":turn["id"],"thread":model.ai["thread"],"events":.array(events)])
            }
            historyReady = false; historyError = true; historyNext = 0
        }
    }
    private func approvalLabel(_ operation: String) -> String {
        switch operation {
        case "app.idea_delete": return AuthCopy.interface("Delete idea", language: language)
        case "app.idea_edit": return AuthCopy.interface("Edit idea", language: language)
        case "app.channel_leave": return AuthCopy.interface("Leave channel", language: language)
        case "app.channel_delete": return AuthCopy.interface("Delete channel", language: language)
        case "app.external_start": return AuthCopy.interface("Chat with another server", language: language)
        case "app.external_block": return AuthCopy.interface("Block and leave", language: language)
        case "app.idea_add": return AuthCopy.interface("Save idea", language: language)
        case "app.goal_update": return AuthCopy.interface("Update goal progress", language: language)
        case "app.open": return AuthCopy.interface("Open app page", language: language)
        case "app.account_name": return AuthCopy.interface("Change nickname", language: language)
        case "app.ai_update": return AuthCopy.interface("Change AI settings", language: language)
        case "app.feature_manage", "app.feature_update", "app.set_preference": return AuthCopy.interface("Update settings", language: language)
        default:
            let service = operation.components(separatedBy: "_").first ?? ""
            if let name = ["google":"Google","slack":"Slack","notion":"Notion","dropbox":"Dropbox","x":"X","github":"GitHub"][service] {
                return AuthCopy.interface("inline.ChatToolsViews.Connect ", language: language) + name
            }
            return AuthCopy.interface("App action", language: language)
        }
    }

    private func approvalSubject(_ record: NodeJSON, operation: String) -> String? {
        guard record["thread"].text == model.ai["thread"].text,
              let turn = model.turns.first(where: { $0["id"].text == record["id"].text }),
              let action = HarnessActionProposal.extract(from: turn["native_action_reply"].text.nonempty ?? turn["reply"].text).action,
              action.intent == operation, let raw = action.params["id"]?.text,
              let id = UUID(uuidString: raw), let idea = model.ideas.first(where: { $0.id == id })
        else { return nil }
        return operation == "app.goal_update" ? idea.goal?.title : idea.listPresentation.title
    }

    private func approvalState(_ state: String) -> (text: String, icon: String, color: Color) {
        switch state {
        case "dismissed": return (AuthCopy.interface("Skipped", language: language), "minus.circle", .secondary)
        case "verified": return (AuthCopy.interface("Executed and verified", language: language), "checkmark.circle", TerminalTheme.accent)
        case "opened": return (AuthCopy.interface("Opened", language: language), "arrow.up.right.square", .secondary)
        case "authorization_requested": return (AuthCopy.interface("Authorization requested", language: language), "key", TerminalTheme.accent)
        default: return (AuthCopy.interface("inline.ChatToolsViews.Unconfirmed", language: language), "questionmark.circle", .secondary)
        }
    }

    @ViewBuilder private var approvalRecords: some View {
        Text(AuthCopy.interface("Approval history", language: language)).font(.headline)
        let locale = Locale(identifier: language)
        ForEach(Array(historyRows.enumerated()), id: \.element.turnID) { index, record in
            let timestamp = record["created"].number
            let date = Date(timeIntervalSince1970: timestamp)
            if timestamp > 0 && (index == 0 || !Calendar.current.isDate(date, inSameDayAs: Date(timeIntervalSince1970: historyRows[index - 1]["created"].number))) {
                Text(date.formatted(.dateTime.year().month().day().locale(locale)))
                    .font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
            }
            Button { source(record["thread"].text, record["id"].text) } label: {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(record["events"].items.enumerated()), id: \.offset) { _, event in
                        let op = event["operation"].text
                        let state = approvalState(event["state"].text)
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: state.icon).foregroundStyle(state.color)
                                .font(.title3).accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(approvalLabel(op)).font(.headline)
                                if let subject = approvalSubject(record, operation: op) {
                                    Text(subject).font(.subheadline).lineLimit(2)
                                }
                                Text(state.text).font(note.weight(.medium)).foregroundStyle(state.color)
                            }
                            Spacer(minLength: 4)
                            if timestamp > 0 {
                                Text(date.formatted(.dateTime.hour().minute().locale(locale))).font(note).foregroundStyle(.secondary)
                            }
                            Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary).accessibilityHidden(true)
                        }
                    }
                }.padding(embedded ? 0 : 14).frame(maxWidth: .infinity, alignment: .leading).modifier(ToolCard(flat: embedded))
            }.buttonStyle(.plain).accessibilityHint(t("Source message"))
        }
        if historyBusy { TerminalLoading() }
        else if historyError {
            Text(AuthCopy.interface("Showing records from this chat only", language: language)).font(.caption)
            Button(AuthCopy.interface("Reload records", language: language)) { Task { await loadHistory(reset: true) } }
        } else if historyReady && historyNext > 0 {
            Button(AuthCopy.interface("Load earlier records", language: language)) { Task { await loadHistory(reset: false) } }
        } else if historyReady && historyRows.isEmpty {
            Text(AuthCopy.interface("No records yet", language: language)).foregroundStyle(.secondary)
        }
    }
    /// App actions that were carried out, for the side panel's list of what was done.
    private var actions: [AssistantActivity] {
        historyRows.flatMap { record in
            record["events"].items.enumerated().filter { $0.element["state"].text == "verified" }.map { index, event in
                let operation = event["operation"].text
                return AssistantActivity(id: "action." + record["id"].text + ".\(index)", title: approvalSubject(record, operation: operation) ?? approvalLabel(operation),
                                         detail: approvalSubject(record, operation: operation) == nil ? approvalState("verified").text : approvalLabel(operation),
                                         date: Date(timeIntervalSince1970: record["created"].number), symbol: "checkmark.circle",
                                         thread: record["thread"].text, turn: record["id"].text)
            }
        }
    }
    private func source(_ thread: String, _ turn: String) {
        Task {
            if model.ai["thread"].text != thread { await model.openAI(thread) }
            guard model.ai["thread"].text == thread else { return }
            if !turn.isEmpty { model.revealedTurn = turn }
            dismiss()
        }
    }
    private func taskText(_ text: String) -> String {
        switch text {
        case "Check new Gmail messages": return AuthCopy.interface("task.ChatTools.Check new Gmail messages", language: language)
        case "Authorize Gmail reading": return AuthCopy.interface("task.ChatTools.Authorize Gmail reading", language: language)
        case "Read unread inbox summaries": return AuthCopy.interface("task.ChatTools.Read unread inbox summaries", language: language)
        case "Analyze findings and deliver summary": return AuthCopy.interface("task.ChatTools.Analyze findings and deliver summary", language: language)
        case "Present verified mail summaries": return AuthCopy.interface("task.ChatTools.Present verified mail summaries", language: language)
        case "Gmail read authorization required": return AuthCopy.interface("task.ChatTools.Gmail read authorization required", language: language)
        case "Blocked": return AuthCopy.interface("task.ChatTools.Blocked", language: language)
        case "Planned": return AuthCopy.interface("task.ChatTools.Planned", language: language)
        default: return HomeCopy.text(text, language: language)
        }
    }

    @ViewBuilder private var panelContent: some View {
        if panelTab == 1, embedded {
            AssistantTasks(model: model, actions: actions, openGoal: { executionDetail = $0 }, source: source)
        } else if panelTab == 1 {
            ScheduledWriteRecords(model: model, language: language, source: source)
            ConnectorWriteRecords(model: model, language: language, source: source)
            let goals = model.ideas.filter { $0.goal != nil }.sorted { $0.created > $1.created }
            if goals.isEmpty { Text(AuthCopy.interface("No saved goals", language: language)) }
            ForEach(goals) { idea in
                if let goal = idea.goal {
                    VStack(alignment: .leading, spacing: 8) {
                        Button { executionDetail = idea } label: {
                            HStack { Text(taskText(goal.title)).font(.headline); Spacer(); Image(systemName: "chevron.right").font(.caption) }
                        }.buttonStyle(.plain)
                        HStack {
                            Text(taskText(goal.statusLabel)).fontWeight(.medium)
                            Spacer()
                            Text(idea.created, style: .date)
                        }.font(note).foregroundStyle(.secondary)
                        if let blocker = goal.blocker, !blocker.isEmpty {
                            Label(taskText(blocker), systemImage: "clock").font(.footnote)
                                .foregroundStyle(TerminalTheme.accent).padding(.top, 4)
                        }
                        if let thread = goal.thread {
                            Divider()
                            Button { source(thread, goal.sourceTurn ?? model.turns.last { $0["connection_task"]["goal"].text == idea.id.uuidString.lowercased() }?["id"].text ?? "") } label: {
                                Label(t("Source message"), systemImage: "arrowshape.turn.up.left")
                                    .font(.subheadline).frame(minHeight: 44)
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(embedded ? 0 : 16).modifier(ToolCard(flat: embedded))
                }
            }
        } else if panelTab == 2 {
            approvalRecords
        } else if panelTab == 3 {
            NativeAIPreferences(model: model, language: language) { thread, turn in source(thread, turn ?? "") }
        } else {
            Label(AuthCopy.interface("AI mailbox", language: language), systemImage: "envelope")
            Text(AuthCopy.interface("Coming later", language: language)).foregroundStyle(.secondary)
        }
    }
    private var files: [ChatFile] { ChatFile.collect(model.turns) }
    private var title: String { ["menu":"chat_", "files":"files_", "search":"search_", "rename":"rename_", "design":"preview_"][page] ?? "chat_" }
    private var pageLabel: String {
        switch page {
        case "files": t("Files")
        case "search": t("Search chat")
        case "rename": t("Rename chat")
        default: panelTab == 3 ? AuthCopy.interface("inline.ChatToolsViews.Identity", language: language) : model.chatTitle
        }
    }
    /// The side panel: tabs or a way back stay in place above the page that scrolls.
    private var column: some View {
        VStack(spacing: 0) {
            DeskIconTabs(selection: Binding(get: { panelTab }, set: { panelTab = $0; page = "menu"; query = "" }), options: [
                (1, AuthCopy.interface("Tasks", language: language), "list.bullet", true),
                (2, AuthCopy.interface("Approvals", language: language), "checkmark.shield", true),
                (3, AuthCopy.interface("inline.ChatToolsViews.Identity", language: language), "person.crop.circle", true),
                (0, AuthCopy.interface("Chat", language: language), "bubble.left", true),
                (4, AuthCopy.interface("inline.ChatToolsViews.Inbox", language: language) + " · " + AuthCopy.interface("Coming later", language: language), "envelope", false)])
                .padding(.horizontal, 20).padding(.bottom, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: page == "menu" && panelTab != 3 ? 6 : 16) {
                    if page != "menu" {
                        Button { page = "menu"; query = "" } label: {
                            HStack(spacing: 8) { Image(systemName: "chevron.left").font(.system(size: 16)); Text(pageLabel).font(.system(size: 19, weight: .semibold)) }
                                .frame(minHeight: 40).contentShape(Rectangle())
                        }.buttonStyle(.plain)
                    } else if panelTab != 2, panelTab != 1 {
                        Text(pageLabel).font(.system(size: 19, weight: .semibold)).lineLimit(1).frame(minHeight: 40)
                    }
                    pages
                }.padding(.horizontal, 20).padding(.top, 8).padding(.bottom, 24).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
    private var sheet: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text(model.chatTitle).font(.system(size: 15, weight: .medium)).foregroundStyle(.secondary)
                if page == "menu" {
                    GuDuuSegmented(t("Chat"), selection: $panelTab, options: [
                        (0, AuthCopy.interface("Chat", language: language)), (1, AuthCopy.interface("Tasks", language: language)), (2, AuthCopy.interface("Approvals", language: language)),
                        (3, AuthCopy.interface("inline.ChatToolsViews.Identity", language: language)), (4, AuthCopy.interface("inline.ChatToolsViews.Inbox", language: language))])
                }
                pages
            }.padding(24).frame(maxWidth: .infinity, alignment: .leading)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent).modifier(AuthAppearance())
            .modifier(TerminalSheetNavigation(title: title, onBack: page != initialPage && page != "menu" ? { page = "menu"; query = "" } : nil))
    }
    private var diagnostics: some View {
        GuDuuDisclosure(AuthCopy.interface("Request diagnostics", language: language)) { replayControls }
    }
    private var note: Font { embedded ? .system(size: 15) : .caption }
    @ViewBuilder private var pages: some View {
                if page == "menu", panelTab != 0 {
                    panelContent.task(id: panelTab) { if panelTab == 1 { await model.refreshIdeas(); if embedded { await loadHistory(reset: true) } } else if panelTab == 2 { await loadHistory(reset: true) } }
                } else if page == "menu" {
                    if !embedded { Text("// conversation").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent) }
                    if model.ai["runtime"]["current_conversation_send"].flag {
                        GuDuuToggle(AuthCopy.interface("Confirm every send", language: language),
                               isOn: Binding(get: { model.strictSendReview }, set: { model.strictSendReview = $0 }))
                        if model.ai["runtime"]["private_context_send"].flag {
                            Text(AuthCopy.interface("Send lets the main AI read your selected files. With cross-chat memory on, private replies can cite memories and show their sources. Review the recipient and content before sharing.", language: language))
                                .font(.footnote).foregroundStyle(.secondary)
                        } else {
                        Text(AuthCopy.interface("Send shares this text and chat with the main AI. Additional memories, files and other services require confirmation.", language: language))
                            .font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    if !embedded { diagnostics }
                    row("folder", command: "/files", label: "Files") { page = "files" }
                    row("magnifyingglass", command: "/search", label: "Search chat") { page = "search" }
                    row("square.and.pencil", command: "/new", label: "New conversation") { Task { await model.openAI(new: true); if model.error == nil { dismiss() } } }.disabled(model.chatRunning)
                    row("pencil", command: "/rename", label: "Rename chat") { name = model.chatTitle; page = "rename" }.disabled(model.chatRunning)
                    row("arrow.clockwise", command: "/sync", label: "Refresh") { Task { await model.refreshAI() } }.disabled(model.loading)
                    if let openCompanion { row("sparkles", command: "", label: AuthCopy.interface("inline.GoalWorkbench.Companion", language: language), action: openCompanion) }
                    #if DEBUG
                    if !embedded { row("rectangle.3.group", command: "/preview", label: "介面設計預覽") {}
                        .disabled(true).saturation(0).opacity(0.35)
                        .accessibilityHint(HomeCopy.text("This feature is not available in this build.", language: language)) }
                    #endif
                    if model.ai["thread"].text != model.ai["main_thread"].text {
                        row("trash", command: "/delete", label: "Delete chat", destructive: true) { confirmDelete = true }.disabled(model.chatRunning)
                    }
                    if embedded { diagnostics.padding(.top, 14) }
                } else if page == "design" {
                    #if DEBUG
                    ConversationDesignPreview()
                    #endif
                } else if page == "files" {
                    AuthComment { FeatureHelp(text: t("Files in loaded conversation history.")).font(.footnote).foregroundStyle(.secondary) }
                    TextField(t("Search files"), text: $query).padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                    ForEach([false, true], id: \.self) { uploads in
                        let group = files.filter { $0.upload == uploads && (query.isEmpty || $0.name.localizedCaseInsensitiveContains(query)) }
                        Text((uploads ? "// uploads" : "// generated") + " · \(group.count)").font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                        if group.isEmpty { Text(t("No files here yet.")).font(.footnote).foregroundStyle(.secondary).padding(.vertical, 8) }
                        ForEach(group) { file in
                            VStack(alignment: .leading, spacing: 12) {
                                HStack(alignment: .top, spacing: 12) {
                                    Image(systemName: "doc").foregroundStyle(TerminalTheme.accent)
                                    VStack(alignment: .leading, spacing: 6) {
                                        Text(file.name).font(.system(size: 14, weight: .medium)).lineLimit(3)
                                        if !file.upload || file.value["original_available"].flag {
                                            Text(ByteCountFormatter.string(fromByteCount: Int64(max(0, min(8_000_000, file.value["size"].number))), countStyle: .file)).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                                        } else { Text(t("Saved copy; original unavailable.")).font(.caption).foregroundStyle(.secondary) }
                                    }
                                    Spacer(minLength: 0)
                                }
                                HStack {
                                    Button(t("Preview / Save")) { Task { await read(file) } }.disabled(reading != nil)
                                    Spacer()
                                    Button(t("Source message")) { model.revealedTurn = file.turn; dismiss() }
                                }.font(.system(size: 12, design: .monospaced)).frame(minHeight: 36)
                                if reading == file.id { TerminalActivity(command: "read_file", label: t("Loading…")) }
                            }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                    if fileError { GuDuuNotice(t("Could not open file. Refresh and try again.")) }
                } else if page == "search" {
                    AuthComment { FeatureHelp(text: t("Search loaded messages only.")).font(.footnote).foregroundStyle(.secondary) }
                    TextField(t("Search chat"), text: $query).padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                    let matches = model.turns.filter { !query.isEmpty && ($0["text"].text + " " + $0["reply"].text).localizedCaseInsensitiveContains(query) }
                    ForEach(matches, id: \.turnID) { turn in
                        Button { model.revealedTurn = turn.turnID; dismiss() } label: {
                            VStack(alignment: .leading, spacing: 8) {
                                Text(turn["text"].text).font(.system(size: 14, weight: .medium)).lineLimit(2)
                                Text(turn["reply"].text).font(.system(size: 13)).foregroundStyle(.secondary).lineLimit(3)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                        }.buttonStyle(.plain)
                    }
                    if !query.isEmpty && matches.isEmpty { Text(t("No results.")).foregroundStyle(.secondary) }
                } else if page == "rename" {
                    TextField(t("Rename chat"), text: $name).padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                    Button { Task { if await model.changeChat(title: name) { page = "menu" } } } label: {
                        HStack { Text(t("Save")); Spacer(); Text("[ enter ↵ ]") }.font(.system(size: 14, design: .monospaced)).padding(16).foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 8))
                    }.disabled(model.chatRunning || name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || name.count > 80)
                }
                if let error = model.error ?? model.aiError { GuDuuNotice(HomeCopy.text(error, language: language)) }
    }
    var body: some View {
        Group { if embedded { column } else { sheet } }
            .filePreview($previewURL)
            .guduuDialog(AuthCopy.interface("Delete chat?", language: language), isPresented: $confirmDelete, titleVisibility: .visible) {
                Button(t("Delete chat"), role: .destructive) { Task { if await model.changeChat(delete: true) { dismiss() } } }
                Button(t("Cancel"), role: .cancel) {}
            } message: {
                Text(AuthCopy.interface("This conversation is removed from your history. This cannot be undone in the app.", language: language))
            }
            .sheet(item: $executionDetail) { idea in GoalExecutionDetail(model: model, idea: idea) }
            .onAppear { page = initialPage; active = true }
            .onChange(of: model.ai["thread"].text) { _,_ in if embedded { page = "menu"; query = "" } else { dismiss() } }
            .onDisappear { active = false; if previewURL == nil { cleanup() } }
            .onChange(of: previewURL) { _, value in if value == nil { cleanup() } }
    }
    private func row(_ icon: String, command: String, label: String, destructive: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: icon).frame(width: 22)
                if !embedded { Text(command).font(.system(size: 13, design: .monospaced)).frame(width: 64, alignment: .leading) }
                Text(t(label)).font(.system(size: embedded ? 17 : 14))
                Spacer(minLength: 0)
                Image(systemName: "chevron.right").font(.system(size: 11))
            }.foregroundStyle(destructive ? TerminalTheme.error : TerminalTheme.ink).frame(minHeight: 48).contentShape(Rectangle())
                .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.ink.opacity(0.1)).frame(height: 1) }
        }.buttonStyle(.plain)
    }
    private func cleanup() {
        previewURL = nil
        if let temporaryDirectory { try? FileManager.default.removeItem(at: temporaryDirectory) }
        temporaryDirectory = nil
    }
    private func read(_ file: ChatFile) async {
        guard reading == nil else { return }
        let thread = model.ai["thread"].text
        reading = file.id; fileError = false
        defer { reading = nil }
        var body: [String:NodeJSON] = ["action":.string(file.upload ? "attachment_download" : "file_download"), "revision":model.ai["revision"], "thread":.string(thread)]
        if file.upload { body["id"] = file.value["id"] } else {
            body["turn"] = .string(file.turn)
            if let index = file.index { body["file_index"] = .number(Double(index)) }
            if file.pdf { body["variant"] = .string("pdf") }
        }
        do {
            let result = try await model.api.previewAttachment(body)
            guard active, !Task.isCancelled, model.ai["thread"].text == thread else { return }
            let bytes = try file.verifiedBytes(result, thread: thread)
            cleanup()
            let directory = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-preview-" + UUID().uuidString, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            temporaryDirectory = directory
            let safeName = (file.name as NSString).lastPathComponent
            guard !safeName.isEmpty, safeName != ".", safeName != ".." else { throw AuthFailure.invalidResponse }
            let url = directory.appendingPathComponent(safeName)
            try bytes.write(to: url, options: [.atomic, .completeFileProtection])
            previewURL = url
        } catch { if active { fileError = true }; cleanup() }
    }
}

enum ChatToolsCopy {
    static func text(_ key: String, language: String) -> String {
        let entries: [String:[String]] = AuthCopy.variantTable("ChatToolsCopy.entries", languages: ["zh-Hant", "ja", "ko"])
        if let index = ["zh-Hant","ja","ko"].firstIndex(of: language), let row = entries[key] { return row[index] }
        return HomeCopy.text(key, language: language)
    }
}
