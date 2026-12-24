// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct ConnectorWriteProposal {
    let id: String
    let context: String
    let operation: String
    let payload: NodeJSON
    let thread: String
    let turn: String
    init(action: HarnessActionProposal, thread: String, turn: String) throws {
        guard ["app.connector_write", "app.connector_publish", "app.workspace_publish"].contains(action.intent), Set(action.params.keys) == ["context", "operation", "payload"],
              case .string(let context) = action.params["context"], !context.isEmpty,
              case .string(let operation) = action.params["operation"], case .object(let fields) = action.params["payload"],
              case .string(let text) = fields["text"], !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, !text.contains("\0"),
              [thread, turn].allSatisfy({ $0.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil }) else { throw AuthFailure.invalidResponse }
        switch operation {
        case "slack.message":
            guard Set(fields.keys) == ["channel", "text"], case .string(let channel) = fields["channel"],
                  channel.range(of: "^C[A-Z0-9]{8,30}$", options: .regularExpression) != nil, text.count <= 4000 else { throw AuthFailure.invalidResponse }
        case "github.issue":
            guard Set(fields.keys) == ["repository", "title", "text"], case .string(let repository) = fields["repository"],
                  repository.range(of: "^[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}$", options: .regularExpression) != nil,
                  case .string(let title) = fields["title"], !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  title.count <= 256, !title.contains("\0"), text.count <= 10000 else { throw AuthFailure.invalidResponse }
        case "notion.append":
            guard action.intent == "app.connector_publish", Set(fields.keys) == ["page", "text"],
                  case .string(let page) = fields["page"], UUID(uuidString: page)?.uuidString.lowercased() == page, text.count <= 2000 else { throw AuthFailure.invalidResponse }
        case "dropbox.create_text":
            guard action.intent == "app.connector_publish", Set(fields.keys) == ["path", "text"], case .string(let path) = fields["path"],
                  path.hasPrefix("/"), path.count <= 500, text.count <= 10000,
                  !path.contains("\\"), !path.contains(":"), !path.unicodeScalars.contains(where: { $0.value < 32 }),
                  !path.dropFirst().components(separatedBy: "/").contains(where: { ["", ".", ".."].contains($0) }),
                  [".txt", ".md", ".csv", ".json"].contains(where: { path.lowercased().hasSuffix($0) }) else { throw AuthFailure.invalidResponse }
        case "calendar.create", "calendar.update", "calendar.delete", "drive.create_text", "drive.update_text", "drive.trash":
            guard action.intent == "app.workspace_publish", text.count <= 10000 else { throw AuthFailure.invalidResponse }
            let required: Set<String>
            switch operation {
            case "calendar.create": required = ["calendar", "title", "text", "start", "end", "timezone"]
            case "calendar.update": required = ["calendar", "event", "title", "text", "start", "end", "timezone"]
            case "calendar.delete": required = ["calendar", "event", "text"]
            case "drive.create_text": required = ["parent", "name", "text"]
            default: required = ["file", "text"]
            }
            guard Set(fields.keys) == required, fields.allSatisfy({ key, value in
                guard case .string(let string) = value else { return false }
                return !string.isEmpty && !string.contains("\0") && (key == "text" || string.count <= 1024)
            }) else { throw AuthFailure.invalidResponse }
        default: throw AuthFailure.invalidResponse
        }
        self.context = context; self.operation = operation; self.payload = .object(fields); self.thread = thread; self.turn = turn
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        let seed = NodeJSON.object(["context": .string(context), "thread": .string(thread), "turn": .string(turn), "payload": .object(fields), "operation": .string(operation)])
        self.id = SHA256.hash(data: try encoder.encode(seed)).map { String(format: "%02x", $0) }.joined().prefix(32).description
    }
}


struct ConnectorWriteCard: View {
    let model: HomeModel
    let action: HarnessActionProposal
    let thread: String
    let turn: String
    let language: String
    @State private var record: NodeJSON = .null
    @State private var busy = false
    @State private var failed = false
    @State private var showGitHub = false
    @State private var showNotion = false
    private var proposal: ConnectorWriteProposal? { try? ConnectorWriteProposal(action: action, thread: thread, turn: turn) }
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }; if language == "ja" { return ja }; if language == "ko" { return ko }; return en
    }
    private var googleService: String? {
        guard let operation = proposal?.operation else { return nil }
        let service = String(operation.prefix(while: { $0 != "." }))
        return ["calendar", "drive"].contains(service) ? service : nil
    }
    private var confirmationTitle: String {
        switch proposal?.operation {
        case "notion.append": return AuthCopy.interface("Confirm append", language: language)
        case "calendar.delete", "drive.trash": return AuthCopy.interface("Confirm removal", language: language)
        case "calendar.update", "drive.update_text": return AuthCopy.interface("Confirm update", language: language)
        case "dropbox.create_text", "github.issue", "calendar.create", "drive.create_text": return AuthCopy.interface("Confirm create", language: language)
        default: return AuthCopy.interface("Confirm send", language: language)
        }
    }
    private func perform(_ action: String) async {
        guard let proposal, !busy else { return }; busy = true; failed = false; defer { busy = false }
        do { record = try await model.connectorWrite(proposal, action: action, record: record) }
        catch {
            failed = true
            if action == "connector_write_confirm" {
                var pending = record.dictionary
                pending["state"] = .string("uncertain"); pending["can_confirm"] = .bool(false); pending["can_recover"] = .bool(true)
                record = .object(pending)
                if let saved = try? await model.connectorWrite(proposal, action: "connector_write_status") { record = saved }
            }
        }
    }
    private func load() async {
        guard let proposal, !busy else { return }; busy = true; failed = false; defer { busy = false }
        if proposal.operation == "slack.message" { await model.refreshSlackConnection() }
        if proposal.operation == "dropbox.create_text" { await model.refreshDropboxConnection() }
        if let saved = try? await model.connectorWrite(proposal, action: "connector_write_status") { record = saved; return }
        guard proposal.operation != "slack.message" || model.slackConnection["writeable"].flag else { return }
        guard proposal.operation != "dropbox.create_text" || model.dropboxConnection["writeable"].flag else { return }
        do { record = try await model.connectorWrite(proposal, action: "connector_write_prepare") }
        catch { failed = true }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(googleService.map { "Google " + $0.capitalized } ?? (proposal?.operation == "notion.append" ? "Notion" : proposal?.operation == "dropbox.create_text" ? "Dropbox" : proposal?.operation == "github.issue" ? "GitHub Issue" : AuthCopy.interface("Slack message", language: language)), systemImage: "paperplane").font(.headline)
            if record != .null {
                if googleService != nil {
                    Text(record["operation"].text).font(.subheadline.weight(.semibold))
                    ForEach(record["payload"].dictionary.keys.filter { $0 != "text" }.sorted(), id: \.self) { key in
                        Text(key + ": " + record["payload"][key].text).font(ChatCardFont.caption).textSelection(.enabled)
                    }
                    Text(record["preview"]["subject"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
                } else if proposal?.operation == "notion.append" {
                    Text(record["preview"]["title"].text).font(.subheadline.weight(.semibold))
                    Text(record["preview"]["page"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    Text(AuthCopy.interface("Append a paragraph; Notion checks insertion permission on confirmation.", language: language)).font(ChatCardFont.caption)
                } else if proposal?.operation == "dropbox.create_text" {
                    Text(record["preview"]["path"].text).font(.subheadline.weight(.semibold))
                    Text(record["preview"]["account_id"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    Text(AuthCopy.interface("Create only; never overwrite an existing file.", language: language)).font(ChatCardFont.caption)
                } else if proposal?.operation == "github.issue" {
                    Text(record["preview"]["repository"].text).font(.subheadline.weight(.semibold))
                    Text(record["preview"]["sender_login"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    Text(record["payload"]["title"].text).font(.subheadline.weight(.semibold))
                } else {
                    Text("#" + record["preview"]["channel_name"].text).font(.subheadline.weight(.semibold))
                    Text(record["preview"]["sender_id"].text + " · " + record["preview"]["workspace_id"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
                }
                Text(record["payload"]["text"].text).textSelection(.enabled)
            }
            if record["state"].text == "verified" {
                Label(proposal?.operation == "slack.message" ? AuthCopy.interface("Sent and verified; recipient reading is not confirmed.", language: language) : AuthCopy.interface("Completed and content verified by readback.", language: language), systemImage: "checkmark.circle")
            } else if record["state"].text == "cancelled" {
                Text(AuthCopy.interface("Cancelled before sending.", language: language))
            } else if record["can_recover"].flag {
                Text(AuthCopy.interface("Result unconfirmed. Check the result without sending again.", language: language))
                HStack { Spacer(); Button(AuthCopy.interface("Check result", language: language)) { Task { await perform("connector_write_recover") } }.buttonStyle(TerminalActionStyle(primary: true)) }
            } else if record["state"].text == "prepared" {
                HStack {
                    Spacer()
                    Button(AuthCopy.interface("Cancel", language: language)) { Task { await perform("connector_write_cancel") } }.buttonStyle(TerminalActionStyle())
                    Button(confirmationTitle) { Task { await perform("connector_write_confirm") } }.buttonStyle(TerminalActionStyle(primary: true)).disabled(!record["can_confirm"].flag)
                }
            } else if proposal?.operation == "slack.message" && !model.slackConnection["writeable"].flag {
                Text(AuthCopy.interface("Slack sending permission is required. You will confirm the message after authorization.", language: language))
                HStack { Spacer(); Button(AuthCopy.interface("Authorize Slack", language: language)) { Task { await model.connectSlack(writing: true); await load() } }.buttonStyle(TerminalActionStyle(primary: true)) }
            }
            if proposal?.operation == "dropbox.create_text" && record == .null && !model.dropboxConnection["writeable"].flag {
                Text(AuthCopy.interface("Dropbox write permission is required; confirm file content after authorization.", language: language))
                HStack { Spacer(); Button(AuthCopy.interface("Authorize Dropbox", language: language)) { Task { await model.connectDropbox(writing: true); await load() } }.buttonStyle(TerminalActionStyle(primary: true)) }
            }
            if let googleService, failed && record == .null {
                Button(AuthCopy.interface("Authorize and check again", language: language)) {
                    Task {
                        do { try await model.authorizeGoogleService(action: "google_" + googleService + "_write_start"); await load() }
                        catch { failed = true }
                    }
                }.buttonStyle(TerminalActionStyle(primary: true))
            }
            if failed && proposal?.operation == "notion.append" && record == .null {
                Text(AuthCopy.interface("Check the Notion connection, page sharing and Insert content capability.", language: language)).font(ChatCardFont.caption)
                HStack { Spacer(); Button(AuthCopy.interface("Check Notion connection", language: language)) { showNotion = true }.buttonStyle(TerminalActionStyle()) }
            }
            if failed && proposal?.operation == "github.issue" && record == .null {
                Text(AuthCopy.interface("Check your GitHub connection, selected repository and Issues write permission, then check again.", language: language)).font(ChatCardFont.caption)
                HStack { Spacer(); Button(AuthCopy.interface("Check GitHub connection", language: language)) { showGitHub = true }.buttonStyle(TerminalActionStyle()) }
            }
            if failed { Text(AuthCopy.interface("Status could not be verified. Check again.", language: language)).font(ChatCardFont.caption) }
            if failed && record == .null { HStack { Spacer(); Button(AuthCopy.interface("Check again", language: language)) { Task { await load() } }.buttonStyle(TerminalActionStyle()) } }
        }
        .conversationActionSurface()
        .disabled(busy || model.controlBusy || model.slackBusy || proposal == nil)
        .task(id: proposal?.id) { await load() }
        .sheet(isPresented: $showNotion, onDismiss: { Task { await load() } }) { ScrollView { NotionConnectorView(model: model).padding(24) }.presentationDetents([.large]) }
        .sheet(isPresented: $showGitHub, onDismiss: { Task { await load() } }) {
            ScrollView { GitHubConnectorView(model: model).padding(24) }.presentationDetents([.large])
        }
    }
}


struct ConnectorWriteRecords: View {
    let model: HomeModel
    let language: String
    let source: (String, String) -> Void
    private var items: [NodeJSON] { model.ai["goal_automation"]["connector_writes"]["items"].items }
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }; if language == "ja" { return ja }; if language == "ko" { return ko }; return en
    }
    private func state(_ value: String) -> String {
        switch value {
        case "prepared": return AuthCopy.interface("Awaiting confirmation", language: language)
        case "verified": return AuthCopy.interface("Sending verified", language: language)
        case "cancelled": return AuthCopy.interface("Cancelled before sending", language: language)
        case "dispatching": return AuthCopy.interface("Sending", language: language)
        default: return AuthCopy.interface("Result needs checking; no resend", language: language)
        }
    }
    var body: some View {
        if !items.isEmpty {
            Text(AuthCopy.interface("Connector actions", language: language)).font(.headline)
            ForEach(Array(items.enumerated()), id: \.offset) { entry in
                let item = entry.element
                VStack(alignment: .leading, spacing: 10) {
                    Text((item["operation"].text == "notion.append" ? "Notion · " : item["operation"].text == "dropbox.create_text" ? "Dropbox · " : item["operation"].text == "github.issue" ? "GitHub · " : "Slack · #") + item["target"].text).font(.subheadline.bold())
                    Text(item["summary"].text).font(.subheadline).lineLimit(2)
                    Text(state(item["state"].text)).font(ChatCardFont.caption)
                    GuDuuDisclosure(AuthCopy.interface("Action history", language: language)) {
                        ForEach(Array(item["history"].items.enumerated()), id: \.offset) { event in
                            HStack {
                                Text(state(event.element["state"].text)).font(ChatCardFont.caption)
                                Spacer()
                                Text(Date(timeIntervalSince1970: event.element["at"].number), style: .time).font(ChatCardFont.caption)
                            }
                        }
                    }
                    HStack { Spacer(); Button(AuthCopy.interface("Open conversation", language: language)) { source(item["source"]["thread"].text, item["source"]["turn"].text) }.buttonStyle(TerminalActionStyle()) }
                }
                .padding(16).frame(maxWidth: .infinity, alignment: .leading)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            }
        }
    }
}
