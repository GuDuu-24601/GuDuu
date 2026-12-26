// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct HarnessActionProposal: Equatable {
    let intent: String
    let title: String
    let roomID: String?
    let channel: String?
    let params: [String: NodeJSON]

    static func extract(from reply: String) -> (cleanText: String, action: HarnessActionProposal?) {
        let pattern = #"```guduu-action\s+([\s\S]*?)```"#
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]),
              let match = regex.firstMatch(in: reply, range: NSRange(reply.startIndex..., in: reply)),
              let jsonRange = Range(match.range(at: 1), in: reply),
              let fullRange = Range(match.range(at: 0), in: reply) else {
            return (reply, nil)
        }
        let rawJSON = String(reply[jsonRange]).trimmingCharacters(in: .whitespacesAndNewlines)
        guard let data = rawJSON.data(using: .utf8),
              let parsed = try? JSONDecoder().decode(NodeJSON.self, from: data),
              let intent = parsed["intent"].text.nonempty else {
            return (reply, nil)
        }
        var paramsObj: [String: NodeJSON] = [:]
        if case .object(let dict) = parsed["params"] {
            paramsObj = dict
        }
        let proposal = HarnessActionProposal(
            intent: intent,
            title: parsed["title"].text.nonempty ?? intent,
            roomID: parsed["room_id"].text.nonempty,
            channel: parsed["channel"].text.nonempty,
            params: paramsObj
        )
        var cleaned = reply
        cleaned.removeSubrange(fullRange)
        return (cleaned.trimmingCharacters(in: .whitespacesAndNewlines), proposal)
    }
}

struct NativeHarnessActionCard: View {
    let model: HomeModel
    let action: HarnessActionProposal
    let language: String
    var sharedReceipt: NodeJSON = .null
    /// AI turn that proposed this action; scopes the persisted outcome of server actions.
    var turn: String = ""
    @State private var busy = false
    @State private var dismissed = false
    @State private var resultSummary: String?
    @State private var resultStatus: String?
    @State private var failureMessage: String?
    /// The node's own proposal for a write: exact normalized parameters and a content-bound token.
    @State private var proposal: NodeJSON = .null
    @State private var proposalLoading = false

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    private var persistedOutcome: NodeJSON {
        guard !action.intent.hasPrefix("app."), !turn.isEmpty else { return .null }
        return model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: turn, intent: action.intent)] ?? .null
    }
    private var persistedSummary: String? {
        switch persistedOutcome["status"].text {
        case "": return nil
        case "dismissed": return nil
        case "unknown": return AuthCopy.interface("Submitted; the result could not be confirmed. Check it before asking again.", language: language)
        default: return persistedOutcome["summary"].text.nonempty ?? AuthCopy.interface("Action submitted.", language: language)
        }
    }
    private var completedStatus: String? { sharedReceipt["status"].text.nonempty ?? resultStatus ?? persistedOutcome["status"].text.nonempty }
    private var completedSummary: String? {
        guard sharedReceipt != .null else { return resultSummary ?? persistedSummary }
        let device = ["ios": "iPhone", "ipados": "iPad", "mac_catalyst": "Mac"][sharedReceipt["platform"].text] ?? AuthCopy.interface("device", language: language)
        switch sharedReceipt["status"].text {
        case "verified": return AuthCopy.format("format.NativeActionCards.1", language: language, String(describing: device))
        case "opened": return AuthCopy.format("format.NativeActionCards.2", language: language, String(describing: device))
        case "dismissed": return AuthCopy.format("format.NativeActionCards.3", language: language, String(describing: device))
        default: return resultSummary
        }
    }
    @State private var featureState: NodeJSON = .null
    private var featureCommand: NativeFeatureCommand? {
        guard ["app.feature_update", "app.feature_manage"].contains(action.intent) else { return nil }
        return try? NativeFeatureCommand(action.params.filter { $0.key != "context" })
    }
    private var featureReady: Bool { featureCommand?.token == featureState["token"].text && featureState != .null }
    private var nativeActionTitle: String? {
        guard action.intent.hasPrefix("app.") else { return nil }
        switch action.intent {
        case "app.open": return AuthCopy.interface("Open app page", language: language) + " · " + fieldLabel(action.params["target", default: .null].text)
        case "app.set_preference": return AuthCopy.interface("Change device setting", language: language)
        case "app.feature_update", "app.feature_manage": return AuthCopy.interface("Confirm feature change", language: language)
        case "app.ai_update":
            switch action.params["fields", default: .null]["action"].text {
            case "memory_preferences": return AuthCopy.interface("Memory suggestions", language: language)
            case "memory_delete": return AuthCopy.interface("Delete memory", language: language)
            case "memory_toggle": return AuthCopy.interface("Enable or disable memory", language: language)
            case "memory_save", "memory_accept": return AuthCopy.interface("Save memory", language: language)
            case "memory_reject": return AuthCopy.interface("Dismiss memory suggestion", language: language)
            case "rules_save": return AuthCopy.interface("Update AI rules", language: language)
            case "settings": return AuthCopy.interface("Enable or disable Main AI", language: language)
            case "name": return AuthCopy.interface("Change AI name", language: language)
            case "model_preferences": return AuthCopy.interface("Change model preferences", language: language)
            case "model_consent": return AuthCopy.interface("Model usage consent", language: language)
            default: return AuthCopy.interface("Change AI settings", language: language)
            }
        case "app.account_name": return AuthCopy.interface("Change account nickname", language: language)
        case "app.goal_update": return AuthCopy.interface("Update goal progress", language: language)
        case "app.idea_edit": return AuthCopy.interface("Edit idea", language: language)
        case "app.idea_delete": return AuthCopy.interface("Delete idea", language: language)
        case "app.idea_add": return AuthCopy.interface("Save private idea", language: language)
        case "app.channel_leave": return AuthCopy.interface("Leave channel", language: language)
        case "app.channel_delete": return AuthCopy.interface("Delete channel", language: language)
        case "app.external_start": return AuthCopy.interface("Chat with another server", language: language)
        case "app.external_block": return AuthCopy.interface("Block and leave", language: language)
        default: return AuthCopy.interface("Unsupported action", language: language)
        }
    }
    private var staleNativeAction: Bool {
        if !action.intent.hasPrefix("app.") { return !model.harnessTurnIsCurrent(turn) }
        return action.params["context"]?.text != model.nativeActionContext || Date().timeIntervalSince(model.nativeActionIssuedAt) >= 600
    }
    /// Server (non-`app.`, non-preference) actions need the node's harness service.
    private var serverActionUnavailable: Bool {
        !action.intent.hasPrefix("app.") && action.intent != NativeAppCapabilities.preferenceIntent
            && (model.unavailableMainAIServices.contains("harness") || model.unavailableHarnessIntents.contains(action.intent))
    }
    private var needsProposal: Bool { model.harnessNeedsProposal(action.intent) }
    private var proposalReady: Bool { proposal["status"].text == "awaiting_confirmation" }
    private func loadProposal() async {
        guard needsProposal, !proposalReady, !proposalLoading, completedSummary == nil, !staleNativeAction, !serverActionUnavailable else { return }
        proposalLoading = true
        let res = await model.proposeMainAIHarness(intent: action.intent, roomID: action.roomID, channel: action.channel, params: action.params, turn: turn)
        proposalLoading = false
        guard let res else { if !serverActionUnavailable { failureMessage = model.controlError }; return }
        if res["status"].text == "awaiting_confirmation" { proposal = res; return }
        resultStatus = res["status"].text; resultSummary = res["summary"].text.nonempty ?? AuthCopy.interface("Action submitted.", language: language)
    }
    /// Exactly what a server action will do, so confirmation never rests on the AI-written title alone.
    private var harnessDetails: String? {
        guard !action.intent.hasPrefix("app."), preferenceTitle == nil else { return nil }
        if needsProposal {
            guard proposalReady else {
                return proposalLoading ? AuthCopy.interface("Loading the exact action from your node…", language: language) : nil
            }
            return Self.proposalLines(proposal, label: fieldLabel, value: humanValue, text: { AuthCopy.interface($0, language: language) }).joined(separator: "\n")
        }
        var lines = [AuthCopy.interface("Action", language: language) + ": " + action.intent]
        if let place = action.channel ?? action.roomID { lines.append(AuthCopy.interface("Channel", language: language) + ": " + place) }
        lines += action.params.keys.sorted().map { fieldLabel($0) + ": " + humanValue(action.params[$0, default: .null]) }
        return lines.joined(separator: "\n")
    }
    /// What the user confirms for a write, taken only from the node's proposal (never from the
    /// AI-written card): title, intent, permission tier, channel and every normalized parameter.
    static func proposalLines(_ proposal: NodeJSON, label: (String) -> String, value: (NodeJSON) -> String, text: (String) -> String) -> [String] {
        var lines = [text("Action") + ": " + (proposal["title"].text.nonempty ?? proposal["intent"].text) + " (" + proposal["intent"].text + ")"]
        let permission = [proposal["capability"].text, proposal["tier"].text].filter { !$0.isEmpty }.joined(separator: " · ")
        if !permission.isEmpty { lines.append(text("Capability") + ": " + permission) }
        if let place = proposal["channel"].text.nonempty ?? proposal["room_id"].text.nonempty { lines.append(text("Channel") + ": " + place) }
        let params = proposal["params"].dictionary
        lines += params.keys.sorted().map { label($0) + ": " + value(params[$0, default: .null]) }
        if proposal["isolated_worktree"].flag { lines.append(text("Runs in an isolated worktree.")) }
        return lines
    }
    private var goalCommand: NativeGoalCommand? {
        guard action.intent == "app.goal_update" else { return nil }
        return try? NativeGoalCommand(params: action.params.filter { $0.key != "context" })
    }
    private var goalForConfirmation: HomeIdea? {
        guard let command = goalCommand else { return nil }
        return model.ideas.first { $0.id == command.id && $0.revision == command.revision }
    }
    private var isIdeaMutation: Bool { ["app.idea_edit", "app.idea_delete"].contains(action.intent) }
    private var ideaForConfirmation: HomeIdea? {
        guard let command = try? NativeIdeaCommand(intent: action.intent, params: action.params.filter { $0.key != "context" }) else { return nil }
        return model.ideas.first { $0.id == command.id && $0.revision == command.revision && $0.goal == nil }
    }
    private var isChannelMutation: Bool { NativeChannelCommand.intents.contains(action.intent) }
    private var isExternalAction: Bool { NativeExternalCommand.intents.contains(action.intent) }
    /// What the card would act on, as this device sees it now; nil when it can no longer be confirmed.
    private var externalForConfirmation: String? {
        guard let command = try? NativeExternalCommand(intent: action.intent, params: action.params.filter { $0.key != "context" }),
              let federation = model.federation else { return nil }
        if let user = command.user {
            guard HomeFederation.externalUser(user, me: model.userID) == user,
                  federation.refusal(HomeFederation.server(of: user)) == nil else { return nil }
            return user + "\n\n" + AuthCopy.interface("Messages here are kept on every server taking part and cannot be withdrawn from them. AI avatars and your personal AI do not take part.", language: language)
        }
        guard model.nativeExternalConversations().contains(where: { $0.room == command.room && $0.name == command.name && $0.peer == command.peer })
        else { return nil }
        return command.name + "\n" + command.peer + "\n\n" + AuthCopy.interface("You leave this conversation and no longer see their messages or invitations. Messages already sent stay on their server.", language: language)
    }
    /// The channel as this device sees it now: still joined, same name and, for deletion, still a
    /// personal channel this account created. Otherwise the card cannot be confirmed.
    private var channelForConfirmation: (room: String, name: String, delete: Bool)? {
        guard let command = try? NativeChannelCommand(intent: action.intent, params: action.params.filter { $0.key != "context" }),
              let channel = model.nativeChannels().first(where: { $0.room == command.room && $0.name == command.name }),
              !command.delete || channel.delete else { return nil }
        return channel
    }
    private var nativeParameters: String {
        if isExternalAction {
            return externalForConfirmation ?? AuthCopy.interface("This conversation or this server's settings changed. Ask again in the conversation.", language: language)
        }
        if isChannelMutation {
            guard let channel = channelForConfirmation else {
                return AuthCopy.interface("This channel changed or you are no longer in it. Ask again in the conversation.", language: language)
            }
            return channel.name + "\n\n" + AuthCopy.interface(action.intent == "app.channel_delete"
                ? "Delete this channel? Every member is removed and the channel disappears for everyone. This cannot be undone."
                : "Leave this channel? It disappears from your list. Other members stay, and you need a new invitation to return.", language: language)
        }
        if isIdeaMutation {
            guard let idea = ideaForConfirmation else { return AuthCopy.interface("The idea changed. Please request a new action.", language: language) }
            if action.intent == "app.idea_delete" { return idea.text + "\n\n" + AuthCopy.interface("Confirm to permanently delete this idea.", language: language) }
            return AuthCopy.interface("Original", language: language) + "\n" + idea.text + "\n\n" + AuthCopy.interface("Replace with", language: language) + "\n" + action.params["text", default: .null].text
        }
        if action.intent == "app.goal_update" {
            guard let command = goalCommand, let idea = model.ideas.first(where: { $0.id == command.id }), let goal = idea.goal else {
                return AuthCopy.interface("Read and verify the goal first.", language: language)
            }
            if let status = command.status {
                return goal.title + "\n" + (status == "paused" ? AuthCopy.interface("Pause this goal and its follow-ups", language: language) : AuthCopy.interface("Resume this goal and its follow-ups", language: language))
            }
            let step = goal.steps.first { $0.id == command.stepID }
            return goal.title + "\n" + (step?.title ?? "") + "\n" + AuthCopy.interface("Confirm that you completed this step.", language: language)
        }
        if ["app.feature_update", "app.feature_manage"].contains(action.intent) {
            guard featureReady, let featureCommand else { return AuthCopy.interface("Settings changed or could not be loaded. Review them and ask again.", language: language) }
            return featureCommand.summary(state: featureState, language: language)
        }
        if action.intent == "app.account_name" { return action.params["name", default: .null].text }
        if action.intent == "app.idea_add" { return action.params["text", default: .null].text }
        if action.intent == "app.open" { return AuthCopy.interface("Open the selected feature; no settings have been changed.", language: language) }
        if action.intent == "app.set_preference" {
            if action.params["setting", default: .null].text == NativeCapabilityRegistry.skinSetting {
                let name: (String) -> String = { Skin(rawValue: $0)?.name(language) ?? $0 }
                return AuthCopy.text("Skin", language: language) + "\n" + name(action.params["expected", default: .null].text)
                    + " → " + name(action.params["value", default: .null].text)
            }
            return fieldLabel(action.params["setting", default: .null].text) + "\n" + humanValue(action.params["expected", default: .null]) + " → " + humanValue(action.params["value", default: .null])
        }
        let fields = action.params["fields", default: .null].dictionary
        return fields.keys.filter { $0 != "action" }.sorted().map { key in
            let value = fields[key, default: .null]
            if key == "id", let memory = model.ai["memories"].items.first(where: { $0["id"] == value }) {
                return fieldLabel("content") + ": " + memory["content"].text
            }
            return fieldLabel(key) + ": " + humanValue(value)
        }.joined(separator: "\n")
    }
    private func fieldLabel(_ key: String) -> String {
        let labels: [String: [String]] = AuthCopy.variantTable("NativeActionCards.labels", languages: ["zh-Hant", "en", "ja", "ko"])
        if let v = labels[key] { return l(v[0], v[1], v[2], v[3]) }
        return key
    }
    private func humanValue(_ value: NodeJSON) -> String {
        switch value {
        case .bool(let flag): return flag ? AuthCopy.interface("Yes", language: language) : AuthCopy.interface("No", language: language)
        case .null: return AuthCopy.interface("Not set", language: language)
        case .string(let text):
            switch text {
            case "light": return AuthCopy.interface("Light", language: language)
            case "dark": return AuthCopy.interface("Dark", language: language)
            case "true": return AuthCopy.interface("Yes", language: language)
            case "false": return AuthCopy.interface("No", language: language)
            default: return text
            }
        case .number(let number): return number.formatted()
        case .array(let items): return items.isEmpty ? AuthCopy.interface("None", language: language) : items.map(humanValue).joined(separator: "\n")
        case .object(let fields): return fields.keys.sorted().map { fieldLabel($0) + ": " + humanValue(fields[$0, default: .null]) }.joined(separator: " · ")
        }
    }

    private var preferenceTitle: String? {
        guard action.intent == NativeAppCapabilities.preferenceIntent else { return nil }
        guard let (key, target, _) = try? NativeAppCapabilities.validate(action.params) else {
            return AuthCopy.interface("Invalid setting request", language: language)
        }
        let title = key == "appearance" ? AuthCopy.interface("Appearance", language: language) : AuthCopy.interface("Language", language: language)
        let values = ["light": AuthCopy.interface("Light", language: language), "dark": AuthCopy.interface("Dark", language: language),
                      "zh-Hant": "繁體中文", "en": "English", "ja": "日本語", "ko": "한국어"]
        return title + " → " + (values[target] ?? target)
    }

    var body: some View {
        if !dismissed && persistedOutcome["status"].text != "dismissed" {
            VStack(alignment: .leading, spacing: 12) {
                ChatCardHeader(title: completedSummary == nil ? (preferenceTitle == nil ? AuthCopy.interface("Confirmation", language: language) : AuthCopy.interface("On this device", language: language)) : (completedStatus == "awaiting_presentation" ? AuthCopy.interface("Pending", language: language) : completedStatus == "verified" ? AuthCopy.interface("Verified", language: language) : completedStatus == "opened" ? AuthCopy.interface("Opened", language: language) : AuthCopy.interface("FilePreview.Done", language: language)),
                               symbol: completedSummary == nil ? "hand.tap" : "checkmark.circle")
                Text(nativeActionTitle ?? preferenceTitle ?? action.title).font(ChatCardFont.title(17)).fixedSize(horizontal: false, vertical: true)
                if completedSummary == nil || !(isIdeaMutation || isChannelMutation || isExternalAction || action.intent == "app.goal_update") {
                    if action.intent == "app.goal_update" || isIdeaMutation || isChannelMutation || isExternalAction || ["app.feature_update", "app.feature_manage"].contains(action.intent) {
                        ChatCardInset { ChatCardText(text: nativeParameters) }
                    } else if let harnessDetails, completedSummary == nil {
                        ChatCardInset {
                            ChatCardText(text: harnessDetails).font(.system(.footnote, design: .monospaced))
                        }
                    } else if nativeActionTitle != nil {
                        ChatCardInset {
                            ChatCardText(text: nativeParameters)
                        }
                    }
                }
                if needsProposal && !proposalReady && !proposalLoading && completedSummary == nil && !staleNativeAction && !serverActionUnavailable {
                    Button(AuthCopy.interface("Reload", language: language)) { failureMessage = nil; Task { await loadProposal() } }
                        .disabled(busy || model.controlBusy)
                }
                if serverActionUnavailable && completedSummary == nil {
                    Text(AuthCopy.interface("This feature isn't available on your node yet.", language: language))
                        .font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
                }
                if staleNativeAction && completedSummary == nil {
                    Text(AuthCopy.interface("This action has expired. Ask again in the conversation.", language: language))
                        .font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
                }
                if !model.nativeReceiptOutbox.isEmpty && completedSummary != nil {
                    Text(AuthCopy.interface("Completed on this device; result sync pending.", language: language))
                        .font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
                }
                if action.intent == "app.goal_update" && completedSummary == nil && goalForConfirmation == nil && !staleNativeAction {
                    Button(AuthCopy.interface("Reload goal", language: language)) { Task { await model.refreshIdeas() } }
                        .disabled(model.ideasBusy || busy)
                }
                if let failureMessage {
                    Text(HomeCopy.text(failureMessage, language: language)).font(ChatCardFont.caption).foregroundStyle(TerminalTheme.error)
                }
                if let summary = completedSummary {
                    Label(summary, systemImage: completedStatus == "verified" ? "checkmark.circle.fill" : "info.circle")
                        .font(ChatCardFont.body(14, weight: .medium)).foregroundStyle(completedStatus == "verified" ? TerminalTheme.success : TerminalTheme.ink)
                    if completedStatus == "verified" && ["app.set_preference", "app.idea_add"].contains(action.intent) {
                        Text(AuthCopy.interface("Applies to the executing device; other devices share this action status.", language: language))
                            .font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
                    }
                } else {
                    if staleNativeAction {
                        Label(AuthCopy.interface("Action expired", language: language), systemImage: "clock")
                            .font(ChatCardFont.body(14)).foregroundStyle(TerminalTheme.secondary)
                    }
                    ChatCardActions {
                        Button {
                            dismissed = true
                            if action.intent.hasPrefix("app.") { Task { await model.dismissNativeAction(action) } }
                            else if !turn.isEmpty { model.recordHarnessOutcome(HomeModel.harnessOutcomeKey(turn: turn, intent: action.intent), status: "dismissed", summary: "") }
                        } label: {
                            Text(AuthCopy.interface("NativeActionCards.Dismiss", language: language))
                        }
                        .buttonStyle(TerminalActionStyle(card: true))
                        .disabled(busy)
                        if !staleNativeAction {
                            Button {
                                busy = true; failureMessage = nil
                                Task {
                                    // A write sends the same request plus the node's confirmation token.
                                    let res = await model.runMainAIHarness(
                                        intent: action.intent,
                                        confirmed: true,
                                        roomID: action.roomID,
                                        channel: action.channel,
                                        params: action.params,
                                        turn: turn,
                                        confirmation: needsProposal ? proposal["confirmation"].text.nonempty : nil
                                    )
                                    busy = false
                                    if let summary = res?["summary"].text.nonempty {
                                        resultSummary = summary
                                        resultStatus = res?["status"].text
                                    } else {
                                        failureMessage = model.controlError
                                        if model.harnessRejection == "CONFIRMATION_REQUIRED" {
                                            // Re-fetch the proposal for review; never resend the write by itself.
                                            proposal = .null
                                            await loadProposal()
                                            failureMessage = AuthCopy.interface("The confirmation expired or the details changed. Review the refreshed details and confirm again.", language: language)
                                        }
                                    }
                                }
                            } label: {
                                Text(busy ? AuthCopy.interface("Running…", language: language) : AuthCopy.interface("Confirm & Run", language: language))
                            }
                            .buttonStyle(TerminalActionStyle(primary: true, card: true))
                            .disabled(busy || model.busy || model.controlBusy || staleNativeAction || serverActionUnavailable || (needsProposal && (!proposalReady || proposalLoading)) || (["app.feature_update", "app.feature_manage"].contains(action.intent) && !featureReady) || (isIdeaMutation && (ideaForConfirmation == nil || model.ideasBusy || !model.nativeIdeaActions.contains(action.intent))) || (action.intent == "app.goal_update" && (goalForConfirmation == nil || model.ideasBusy)) || (isChannelMutation && (channelForConfirmation == nil || model.socialBusy)) || (isExternalAction && (externalForConfirmation == nil || model.socialBusy)) || (action.intent == NativeAppCapabilities.preferenceIntent && (try? NativeAppCapabilities.validate(action.params)) == nil))
                        }
                    }
                }
            }
            .conversationActionSurface()
            .task(id: action.params["context"]?.text) {
                if let featureCommand, completedSummary == nil, !staleNativeAction {
                    do {
                        let value = try await model.api.ai(["action": .string("feature_card_state"), "revision": model.ai["revision"], "feature": .string(featureCommand.feature)])
                        featureState = value["feature_state"]
                    } catch { featureState = .null }
                }

                if (action.intent == "app.goal_update" && goalForConfirmation == nil || isIdeaMutation) && completedSummary == nil && !staleNativeAction { await model.refreshIdeas() }
            }
            .task(id: needsProposal) { await loadProposal() }
            .onChange(of: model.nativeLastReceipt) { _, receipt in
                guard action.intent == "app.open", receipt["context"].text == action.params["context"]?.text,
                      receipt["target"].text == action.params["target"]?.text else { return }
                resultStatus = receipt["status"].text
                resultSummary = receipt["summary"].text
            }
        }
    }
}

// MARK: - iOS Main AI /Slash Command Bar


struct LocalFileActionCard: View {
    let model: HomeModel
    let action: HarnessActionProposal
    let turn: String
    let language: String
    @State private var selecting = false
    @State private var checkingOnly = false
    @State private var folder: URL?
    @State private var record: LocalFileExecution.Record?
    @State private var notice: String?
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        language.hasPrefix("zh") ? zh : language == "ja" ? ja : language == "ko" ? ko : en
    }
    private func access(_ operation: (URL) throws -> Void) {
        guard let folder else { return }
        guard folder.startAccessingSecurityScopedResource() else {
            notice = AuthCopy.interface("Folder access expired. Select it again.", language: language); return
        }
        defer { folder.stopAccessingSecurityScopedResource() }
        do { try operation(folder); notice = nil }
        catch { notice = AuthCopy.interface("Could not verify. Check access and file version, or request a new operation.", language: language) }
    }
    /// After the confirmation window only a read-only check is offered; nothing is run again.
    private func checkResult(_ folder: URL) throws {
        let value = try model.checkLocalFileResult(action: action, turn: turn, folder: folder)
        record = value
        if value.state == "prepared" { notice = AuthCopy.interface("This operation was not run. Request a new operation if you still need it.", language: language) }
    }
    private var operationTitle: String {
        switch action.params["operation"]?.text {
        case "read": AuthCopy.interface("Read file", language: language)
        case "create": AuthCopy.interface("Create file", language: language)
        case "replace": AuthCopy.interface("Replace file", language: language)
        case "remove": AuthCopy.interface("Remove file", language: language)
        default: action.params["operation"]?.text ?? ""
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ChatCardHeader(title: AuthCopy.interface("Local file", language: language), symbol: "doc", copy: action.params["text"]?.text)
            VStack(alignment: .leading, spacing: 3) {
                Text(action.params["path"]?.text ?? "").font(ChatCardFont.title(17)).fixedSize(horizontal: false, vertical: true)
                Text(operationTitle).font(ChatCardFont.body(14)).foregroundStyle(TerminalTheme.secondary)
            }
            if let text = action.params["text"]?.text, !text.isEmpty { ChatCardInset { ChatCardText(text: text) } }
            if let folder { Text(folder.path).font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary) }
            if record?.state == "verified" {
                Label(AuthCopy.interface("Completed and verified", language: language), systemImage: "checkmark.circle")
                if let result = record?.result, !result.isEmpty { ChatCardInset { ChatCardText(text: result) } }
            } else if model.localFileConfirmationOpen(action) {
                ChatCardActions {
                    Button(AuthCopy.interface("Select authorized folder", language: language)) { checkingOnly = false; selecting = true }
                        .buttonStyle(TerminalActionStyle(primary: record == nil, card: true))
                    if record != nil {
                        Button(record?.state == "prepared" ? AuthCopy.interface("Confirm operation", language: language) : AuthCopy.interface("Check result only", language: language)) {
                            access { folder in
                                let (command, engine) = try model.localFileExecution(action: action, turn: turn)
                                let value = try engine.perform(command, folder: folder, confirmed: true)
                                record = value; model.acknowledgeLocalFile(action: action, record: value)
                            }
                        }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                    }
                }
            } else {
                Label(AuthCopy.interface("Action expired", language: language), systemImage: "clock").font(.footnote)
                if record != nil {
                    Text(AuthCopy.interface("The confirmation window has passed. You can check the result without running the operation again.", language: language)).font(ChatCardFont.caption)
                    if record?.state == "uncertain" {
                        Text(AuthCopy.interface("Result is unconfirmed and will not be rerun. Check OS permissions and the outcome.", language: language)).font(ChatCardFont.caption)
                    }
                    Button(AuthCopy.interface("Check result only", language: language)) {
                        if folder != nil { access(checkResult) } else { checkingOnly = true; selecting = true }
                    }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                } else {
                    Text(AuthCopy.interface("This operation was not run on this device. Request a new operation if you still need it.", language: language)).font(ChatCardFont.caption)
                }
            }
            if let notice { Text(notice).font(ChatCardFont.caption) }
        }.conversationActionSurface()
        .task { if record == nil { record = model.localFileRecord(action: action, turn: turn) } }
        .fileImporter(isPresented: $selecting, allowedContentTypes: [.folder]) { result in
            do {
                folder = try result.get()
                if checkingOnly { access(checkResult); return }
                access { folder in
                    let (command, engine) = try model.localFileExecution(action: action, turn: turn)
                    record = try engine.prepare(command, folder: folder)
                }
            } catch { notice = AuthCopy.interface("No folder selected.", language: language) }
        }
    }
}

struct MacOperationCard: View {
    let model: HomeModel
    let action: HarnessActionProposal
    let turn: String
    let language: String
    @State private var record: NodeJSON = .null
    @State private var running = false
    @State private var failed = false
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        language.hasPrefix("zh") ? zh : language == "ja" ? ja : language == "ko" ? ko : en
    }
    private var screen: Bool { action.intent == "app.mac_screen" }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ChatCardHeader(title: screen ? AuthCopy.interface("Capture Mac main display", language: language) : AuthCopy.interface("Mac command", language: language),
                           symbol: screen ? "display" : "terminal", copy: action.params["command"]?.text)
            if !screen {
                ChatCardInset { Text(action.params["command"]?.text ?? "").font(.system(.subheadline, design: .monospaced)).conversationText() }
            }
            Text(screen ? AuthCopy.interface("Requires OS screen recording permission. Preview stays local until you choose to attach it.", language: language)
                        : AuthCopy.interface("Runs in an isolated workspace without network access, for up to 30 seconds. OS restrictions remain; an uncertain command is never rerun.", language: language))
                .font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
            if screen && NativeMacOperations.status()["screen"].text != "granted" {
                Button(AuthCopy.interface("Open screen recording settings", language: language)) {
                    if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") { UIApplication.shared.open(url) }
                }.buttonStyle(TerminalActionStyle(card: true))
            }
            if running {
                Button(AuthCopy.interface("Stop", language: language)) { model.cancelMacAction(turn: turn) }.buttonStyle(TerminalActionStyle(card: true))
            } else if record == .null || record["state"].text == "permission_required" {
                Button(AuthCopy.interface("Confirm operation", language: language)) {
                    Task {
                        running = true; defer { running = false }
                        do { record = try await model.performMacAction(action, turn: turn, confirmed: true) }
                        catch { failed = true; record = model.macActionStatus(turn: turn) }
                    }
                }.buttonStyle(TerminalActionStyle(primary: true, card: true)).disabled(NativeMacOperations.adapter == nil)
            }
            if let bytes = Data(base64Encoded: record["result"]["image"].text), let image = UIImage(data: bytes) {
                Image(uiImage: image).resizable().scaledToFit().frame(maxHeight: 320)
                Button(AuthCopy.interface("Attach to conversation draft", language: language)) {
                    if let file = try? ComposerFile(name: "screen.png", data: bytes) { _ = model.stageFiles([file], thread: model.ai["thread"].text) }
                }.buttonStyle(TerminalActionStyle(card: true))
            }
            if !record["result"]["output"].text.isEmpty { ChatCardInset { Text(record["result"]["output"].text).font(.system(.footnote, design: .monospaced)).conversationText() } }
            if record["state"].text == "verified" { Label(AuthCopy.interface("Result verified", language: language), systemImage: "checkmark.circle") }
            if failed || ["dispatching", "uncertain"].contains(record["state"].text) {
                Text(AuthCopy.interface("Result is unconfirmed and will not be rerun. Check OS permissions and the outcome.", language: language)).font(ChatCardFont.caption)
            }
        }.conversationActionSurface()
            .task { record = model.macActionStatus(turn: turn) }
    }
}
