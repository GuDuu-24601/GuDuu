// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct GoalFollowupCards: View {
    let model: HomeModel
    let language: String
    private func l(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : en }
    var body: some View {
        if !model.ai["goal_followups"].items.isEmpty {
            VStack(alignment: .leading, spacing: 16) {
                Label(AuthCopy.interface("GoalControlCards.Daily goal review", language: language), systemImage: "checklist").font(.headline)
                ForEach(Array(model.ai["goal_followups"].items.enumerated()), id: \.offset) { _, item in
                    VStack(alignment: .leading, spacing: 8) {
                        Text(item["title"].text).font(.headline)
                        Text(item["day"].text).font(.caption).foregroundStyle(.secondary)
                        if !item["completed"].items.isEmpty { Text(AuthCopy.interface("Completed: ", language: language) + item["completed"].items.map(\.text).joined(separator: " · ")).font(.subheadline) }
                        ForEach(Array(item["remaining"].items.enumerated()), id: \.offset) { _, step in
                            Label(step["title"].text, systemImage: "circle").font(.subheadline)
                        }
                        if !item["blocker"].text.isEmpty { Text(AuthCopy.interface("Blocker: ", language: language) + item["blocker"].text).font(.subheadline) }
                        if !item["next_step"].text.isEmpty { Text(AuthCopy.interface("Next step: ", language: language) + item["next_step"].text).font(.subheadline) }
                        if item["needs_plan"].flag { Text(AuthCopy.interface("Let's build the step-by-step plan.", language: language)).font(.subheadline) }
                        if item["awaiting_outcome_confirmation"].flag { Text(AuthCopy.interface("Steps are done. Confirm whether the outcome meets the goal.", language: language)).font(.subheadline) }
                        Button(AuthCopy.interface("Work on the next step", language: language)) { model.discussBriefingInMainAI(AuthCopy.interface("About my goal “", language: language) + item["title"].text + AuthCopy.interface("”, help me complete the next step using our progress.", language: language)) }
                    }
                }
            }.padding(18).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
        }
    }
}

struct GoalExecutionCards: View {
    let model: HomeModel
    let language: String
    private func l(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : en }
    var body: some View {
        if !model.ai["goal_execution_events"].items.isEmpty {
            VStack(alignment: .leading, spacing: 16) {
                ForEach(Array(model.ai["goal_execution_events"].items.enumerated()), id: \.offset) { _, event in
                    VStack(alignment: .leading, spacing: 10) {
                        Text(event["title"].text).font(.headline)
                        Text(event["step_title"].text).font(.subheadline)
                        if !event["criteria"].text.isEmpty { Text(AuthCopy.interface("Success criteria: ", language: language) + event["criteria"].text).font(.caption) }
                        if event["state"].text == "awaiting_review" {
                            Text(AuthCopy.interface("The file was generated and checked. Review whether its contents meet this step's criteria.", language: language)).font(.subheadline)
                            ForEach(Array(event["files"].items.enumerated()), id: \.offset) { _, file in
                                Label(file["name"].text, systemImage: "doc").font(.caption)
                            }
                            Button(AuthCopy.interface("View result", language: language)) { Task { await model.openAI(event["thread"].text) } }
                            Button(AuthCopy.interface("Reviewed — complete this step", language: language)) { Task { await model.reviewGoalExecution(event) } }.disabled(model.ideasBusy)
                        } else {
                            Text(AuthCopy.interface("A verified result is not available. This step remains incomplete. Review the original conversation to decide what needs fixing or clarifying.", language: language)).font(.subheadline)
                            Button(AuthCopy.interface("Review next action", language: language)) { Task { await model.openAI(event["thread"].text) } }
                        }
                    }.padding(16).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                }
                if let notice = model.ideasNotice { GuDuuNotice(HomeCopy.text(notice, language: language)) }
            }
        }
    }
}


func goalJSON(_ value: NodeJSON) -> String {
    let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    return (try? encoder.encode(value)).flatMap { String(data:$0,encoding:.utf8) } ?? ""
}

/// Rules behind the goal reminder card, kept apart from the view so tests can check them.
enum GoalReminder {
    /// The server only sends reminders to a personal conversation holding the owner and their own AI.
    /// A conversation whose AI has not been read yet stays listed; the server still checks it on save.
    static func accepts(_ room: HomeRoom, me: String, identities: [NodeJSON]?) -> Bool {
        guard room.kind == "personal", room.visible, !room.invited, !room.encrypted else { return false }
        let members = room.state.values.filter {
            $0["type"].text == "m.room.member" && ["join", "invite"].contains($0["content"]["membership"].text)
        }
        guard members.count == 2, members.contains(where: { $0["state_key"].text == me }),
              let other = members.first(where: { $0["state_key"].text != me })?["state_key"].text else { return false }
        guard let identities else { return true }
        return identities.contains { $0["owner"].text == me && $0["user_id"].text == other }
    }
    enum Phone { case on, registering, blocked, off, unavailable }
    static func phone(_ status: String) -> Phone {
        switch status {
        case "Device registered": return .on
        case "Registering device…": return .registering
        case "Disabled in iOS Settings": return .blocked
        case "Use TestFlight to test push delivery": return .unavailable
        default: return .off
        }
    }
    /// "22:00–08:00", or nothing when no quiet hours are set.
    static func quietHours(_ schedule: NodeJSON) -> String? {
        guard case let .number(start) = schedule["quiet_start"], case let .number(end) = schedule["quiet_end"], start != end else { return nil }
        return String(format: "%02d:00–%02d:00", Int(start), Int(end))
    }
}

struct GoalDeliveryControls: View {
    let model: HomeModel
    let language: String
    /// A conversation picked before reminders are on. Once on, the server's saved one is shown.
    @State private var choice: String?
    @State private var push = PhoneNotifications.shared
    @Environment(\.scenePhase) private var scenePhase
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var delivery: NodeJSON { model.ai["goal_delivery"] }
    private var enabled: Bool { delivery["enabled"].flag }
    private var rooms: [HomeRoom] {
        model.rooms.values.filter { GoalReminder.accepts($0, me: model.userID, identities: model.channelDirectories[$0.id]) }
            .sorted { ($0.title(me: model.userID), $0.id) < ($1.title(me: model.userID), $1.id) }
    }
    private var selected: String {
        let ids = rooms.map(\.id), saved = delivery["room"].text
        if enabled { return ids.contains(saved) ? saved : "" }
        return [choice ?? "", saved].first(where: ids.contains) ?? ids.first ?? ""
    }
    var body: some View {
        if delivery != .null {
            VStack(alignment: .leading, spacing: 12) {
                VStack(alignment: .leading, spacing: 0) {
                    GuDuuToggle(isOn: Binding(get: { enabled }, set: { configure($0, room: selected) })) {
                        row("bell", title: t("Get goal reminders"), detail: t("When a goal moves forward or needs you."))
                    }
                    .disabled(model.goalWorkflowBusy || (!enabled && selected.isEmpty)).padding(.vertical, 14)
                    .accessibilityIdentifier("reminders.toggle")
                    divider
                    conversation.padding(.vertical, 14)
                    #if !targetEnvironment(macCatalyst)
                    divider
                    phone.padding(.vertical, 14)
                    #endif
                }.padding(.horizontal, 16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                if let error = model.goalWorkflowError { GuDuuNotice(HomeCopy.text(error, language: language)) }
                if enabled, model.ai["goal_worker"] != .null, model.ai["goal_worker"]["state"].text != "running" {
                    GuDuuNotice(t("The reminder service isn't responding, so reminders may be late."))
                }
                VStack(alignment: .leading, spacing: 4) {
                    if let hours = GoalReminder.quietHours(model.ai["goal_schedule"]) {
                        Text(t("Quiet hours") + " " + hours + t("GoalReminder.Quiet hours note"))
                    }
                    Text(t("Notifications never show goal or email contents."))
                }.font(.system(size: 13)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 4)
            }
            .task { await checkConversations() }
            // The permission may have been changed in iOS Settings meanwhile.
            .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await push.attach(model) } } }
        }
    }
    private var divider: some View { Rectangle().fill(TerminalTheme.border).frame(height: 1).padding(.leading, 36) }
    private func row(_ symbol: String, title: String, detail: String? = nil) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).font(.system(size: 17)).foregroundStyle(TerminalTheme.accent).frame(width: 24).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 16)).foregroundStyle(TerminalTheme.ink)
                if let detail { Text(detail).font(.system(size: 13)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            }.multilineTextAlignment(.leading)
        }
    }
    @ViewBuilder private var conversation: some View {
        if rooms.isEmpty {
            row("bubble.left", title: t("Send to"), detail: t("Create a personal channel with only you and your Main AI, then come back to choose it."))
        } else {
            HStack(spacing: 8) {
                row("bubble.left", title: t("Send to"), detail: enabled && selected.isEmpty ? t("The earlier conversation can't be used. Choose another.") : nil)
                Spacer(minLength: 8)
                GuDuuPicker(t("Reminder conversation"), selection: Binding(get: { selected }, set: { room in
                    guard room != selected else { return }
                    if enabled { configure(true, room: room) } else { choice = room }
                }), options: (selected.isEmpty ? [("", t("Choose"))] : []) + rooms.map { ($0.id, $0.title(me: model.userID)) })
                    .font(.system(size: 15)).disabled(model.goalWorkflowBusy)
            }
        }
    }
    private var phone: some View {
        let state = GoalReminder.phone(push.status)
        let failed = !["Not enabled", "Device registered", "Registering device…", "Disabled in iOS Settings", "Use TestFlight to test push delivery"].contains(push.status)
        let detail: String? = switch state {
        case .on, .registering: nil
        case .blocked: t("Turned off in iOS Settings, so reminders won't appear on this phone.")
        case .unavailable: t("Available in the TestFlight version.")
        case .off: t(failed ? "Couldn't finish setting up. Try again." : "Turn this on to see reminders on the lock screen.")
        }
        return HStack(spacing: 8) {
            row("iphone", title: t("Phone notifications"), detail: detail)
            Spacer(minLength: 8)
            switch state {
            case .on:
                Label(t("GoalReminder.On"), systemImage: "checkmark").font(.system(size: 14)).foregroundStyle(TerminalTheme.success).fixedSize()
            case .registering: TerminalLoading(t("Setting up"), showsLabel: false)
            case .blocked:
                action(t("Open Settings")) {
                    if let url = URL(string: UIApplication.openNotificationSettingsURLString) { UIApplication.shared.open(url) }
                }
            case .off: action(t(failed ? "Try again" : "Turn on")) { Task { await push.enable() } }.disabled(push.working)
            case .unavailable: EmptyView()
            }
        }
    }
    private func action(_ title: String, run: @escaping () -> Void) -> some View {
        Button(action: run) {
            Text(title).font(.system(size: 14, weight: .semibold)).padding(.horizontal, 14).frame(minHeight: 34)
                .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
                .frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain).fixedSize()
    }
    /// Reads which AI belongs to each candidate, one at a time, so a person is never offered as the AI.
    private func checkConversations() async {
        for room in rooms where model.channelDirectories[room.id] == nil {
            guard !Task.isCancelled else { return }
            await model.loadChannelDirectory(room.id)
        }
    }
    private func configure(_ on: Bool, room: String) {
        Task {
            await model.changeGoalWorkflow(["action": .string("goal_delivery"), "revision": delivery["revision"], "enabled": .bool(on), "room": .string(on ? room : delivery["room"].text),
                "language": .string(language.hasPrefix("zh") ? "zh-Hant" : ["ja", "ko"].contains(language) ? language : "en")])
            #if !targetEnvironment(macCatalyst)
            // Reminders are meant for the phone, so ask once, right after they are turned on.
            if on, enabled, push.status == "Not enabled" { await push.enable() }
            #endif
        }
    }
}

struct GoalOperationCards: View {
    let model: HomeModel
    let language: String
    private func l(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : en }
    private var events: [NodeJSON] { model.ai["goal_automation"]["events"].items.filter { event in
        event["actionable"].flag && ["awaiting_review","failed","uncertain","pending","polling","dispatching"].contains(event["state"].text)
            && !model.ideas.contains { idea in idea.id.uuidString.lowercased() == event["goal"].text && idea.goal?.supportsInvestigation == true && idea.goal?.thread == model.ai["thread"].text && model.turns.contains { $0.turnID == idea.goal?.sourceTurn } }
    } }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ForEach(Array(events.enumerated()), id: \.offset) { _, event in
                VStack(alignment: .leading, spacing: 8) {
                    Text(event["title"].text).font(.headline)
                    Text(event["step_title"].text).font(.subheadline)
                    Text(status(event["state"].text)).font(.caption)
                    if event["has_result"].flag { Button(AuthCopy.interface("Read execution result", language: language)) { Task { await model.readGoalOperation(event["id"].text) } }.disabled(model.goalWorkflowBusy) }
                    if let value = model.goalOperationResults[event["id"].text] {
                        GuDuuDisclosure(AuthCopy.interface("Result details", language: language)) {
                            ScrollView { Text(goalJSON(value["result"])).font(.caption.monospaced()).textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading) }.frame(maxHeight:220)
                        }
                    }
                    if event["state"].text == "awaiting_review" {
                        Button(AuthCopy.interface("Reviewed — complete and continue", language: language)) { Task { await model.changeGoalWorkflow(["action":.string("goal_automation_review"),"run":event["id"],"revision":event["revision"]]) } }.disabled(model.goalWorkflowBusy)
                    }
                    Button(AuthCopy.interface("Discuss the next step", language: language)) { model.discussBriefingInMainAI(AuthCopy.interface("Review my goal “", language: language) + event["title"].text + AuthCopy.interface("” and help with the next step.", language: language)) }
                }.padding(16).frame(maxWidth:.infinity,alignment:.leading).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
            }
            if !events.isEmpty, let error = model.goalWorkflowError { GuDuuNotice(error) }
        }
    }
    private func status(_ value: String) -> String {
        switch value {
        case "awaiting_review": return AuthCopy.interface("Review the result before continuing.", language: language)
        case "failed": return AuthCopy.interface("This step failed. Adjust the plan or provide the missing information.", language: language)
        case "uncertain": return AuthCopy.interface("The result is unconfirmed; the operation will not be repeated.", language: language)
        default: return AuthCopy.interface("Executing or checking the result.", language: language)
        }
    }
}


struct GoalReasoningSettingsView: View {
    let model: HomeModel
    let language: String
    private func l(_ values:[String]) -> String { values[["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1] }
    var body: some View {
        if model.ai["goal_reasoning"] != .null {
            VStack(alignment:.leading,spacing:10) {
                GuDuuToggle(AuthCopy.interface("Suggest a new plan after failure", language: language),isOn:Binding(get:{model.ai["goal_reasoning"]["enabled"].flag},set:{ enabled in
                    Task { await model.changeGoalWorkflow(["action":.string("goal_reasoning_settings"),"revision":model.ai["revision"],"enabled":.bool(enabled)]) }
                })).disabled(model.goalWorkflowBusy || model.aiError != nil)
                if model.ai["goal_reasoning"]["auto_revision_available"].flag && model.ai["goal_reasoning"]["enabled"].flag {
                    GuDuuToggle(AuthCopy.interface("Adopt revised plans automatically, review before execution", language: language), isOn: Binding(get: { model.ai["goal_reasoning"]["auto_revision"].flag }, set: { enabled in
                        Task { await model.changeGoalWorkflow(["action": .string("goal_reasoning_settings"), "revision": model.ai["revision"], "enabled": .bool(true), "auto_revision": .bool(enabled)]) }
                    })).disabled(model.goalWorkflowBusy || model.aiError != nil)
                }
                Text(AuthCopy.interface("Enabling allows at most one background model attempt per account per UTC day under existing usage and spending limits. Paid credits may be used when free funds are insufficient. New plans require review before execution.", language: language)).font(.caption).foregroundStyle(.secondary)
                if let error=model.goalWorkflowError { GuDuuNotice(HomeCopy.text(error, language: language)) }
            }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
        }
    }
}

struct GoalReplanCards: View {
    let model: HomeModel
    let language: String
    private func l(_ values:[String]) -> String { values[["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1] }
    var body: some View {
        VStack(alignment:.leading,spacing:12) {
            ForEach(Array(model.ai["goal_replans"].items.enumerated()),id: \.offset) { _, proposal in
                VStack(alignment:.leading,spacing:10) {
                    Text(proposal["title"].text).font(.headline)
                    if proposal["state"].text == "proposed" {
                        Text(AuthCopy.interface("Suggested remaining steps; completed work is preserved.", language: language)).font(.caption)
                        if proposal["from_version"].number >= 1 {
                            let version = Int(proposal["from_version"].number)
                            Text("v" + String(version) + " → v" + String(version + 1)).font(.caption)
                            Text(proposal["reason"].text)
                            ForEach(Array(proposal["replaced_steps"].items.enumerated()), id: \.offset) { _, step in
                                Label(step.text, systemImage: "minus.circle").font(.caption)
                            }
                        }
                        ForEach(Array(proposal["steps"].items.enumerated()),id: \.offset) { index, step in
                            VStack(alignment:.leading) {
                                Text("\(index + 1). " + step["title"].text)
                                Text(step["criteria"].text).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        Button(AuthCopy.interface("Adopt plan, then review operations", language: language)) {
                            Task { await model.changeGoalWorkflow(["action":.string("goal_replan_accept"),"proposal":proposal["id"],"revision":proposal["revision"],"consent":.bool(true)]) }
                        }.disabled(model.goalWorkflowBusy)
                    } else {
                        Text(AuthCopy.interface("Background planning did not produce a confirmed plan. It was not retried and no new operation started. Discuss the next step in chat.", language: language)).font(.caption)
                    }
                    Button(AuthCopy.interface("GoalControlCards.Discuss with Main AI", language: language)) { model.discussBriefingInMainAI(AuthCopy.interface("Review the blockers and plan for: ", language: language) + proposal["title"].text) }
                }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
            }
        }
    }
}
