// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

@MainActor
extension HomeModel {
    func authorizeConnectionTask(_ task: NodeJSON) async throws {
        let service = task["service"].text.nonempty ?? "gmail"
        let ready: Bool
        switch service {
        case "gmail": try await authorizeGmailSending(readOnly: true); ready = true
        case "youtube": await connectGoogle(updateFeed: false); ready = googleConnection["youtube_readable"].flag
        case "x": await connectX(); ready = xConnection["timeline_readable"].flag
        case "notion": await connectNotion(); ready = notionConnection["readable"].flag
        case "dropbox": await connectDropbox(); ready = dropboxConnection["readable"].flag
        case "slack": await connectSlack(); ready = slackConnection["readable"].flag
        default: throw AuthFailure.invalidResponse
        }
        try check()
        guard ready else { throw AuthFailure.invalidResponse }
        await refreshAI()
    }

    func resumeConnectionTask(_ task: NodeJSON, analyzeAgain: Bool = false) async throws {
        try check()
        guard selectedRoom == nil, !controlBusy, task["thread"] == ai["thread"],
              turns.contains(where: { $0["id"] == task["source_turn"] && $0["connection_task"]["goal"] == task["goal"] }) else { throw AuthFailure.invalidResponse }
        controlBusy = true
        defer { controlBusy = false }
        do {
            _ = try await api.ai(["action": .string(analyzeAgain ? "goal_summary_resume" : "goal_read_resume"), "revision": ai["revision"],
                                 "goal": task["goal"], "goal_revision": task["revision"], "thread": task["thread"], "source_turn": task["source_turn"]])
            try check()
            await refreshAI()
            await refreshIdeas()
        } catch { await refreshAI(); throw error }
    }
}

struct GoalProgressLine: View {
    let completed: Int
    let total: Int

    var body: some View {
        HStack(spacing: 12) {
            ProgressView(value: Double(completed), total: Double(max(total, 1))).progressViewStyle(GuDuuProgressStyle())
                .progressViewStyle(.linear).tint(TerminalTheme.accent)
                .accessibilityHidden(true)
            Text("\(completed) / \(total)")
                .font(.caption.weight(.semibold).monospacedDigit())
                .foregroundStyle(.secondary)
        }
    }
}

struct GoalStepLine: View {
    let title: String
    let completed: Bool

    var body: some View {
        Label {
            Text(title).font(.subheadline).fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: completed ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(completed ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.5))
        }
    }
}

/// A reusable goal can appear on several turns in older server snapshots.
/// Only its source owns the card. Only the newest message shows progress.
struct ConversationProgress {
    let thread: String
    let activeTurn: String?

    init(turns: [NodeJSON], thread: String) {
        self.thread = thread
        if let latest = turns.last, latest["status"].text == "pending" ||
            Self.isLoading(Self.ownedTask(latest, thread: thread)) {
            activeTurn = latest.turnID
        } else {
            activeTurn = nil
        }
    }

    private static func ownedTask(_ turn: NodeJSON, thread: String) -> NodeJSON {
        let task = turn["connection_task"]
        guard !turn.turnID.isEmpty, !task["goal"].text.isEmpty,
              task["source_turn"].text == turn.turnID, task["thread"].text == thread,
              ["pending", "succeeded", "uncertain"].contains(turn["status"].text)
        else { return .null }
        return task
    }

    static func isLoading(_ task: NodeJSON) -> Bool {
        task["status"].text != "paused" &&
            ["reading", "awaiting_summary", "summarizing"].contains(task["state"].text)
    }

    func task(for turn: NodeJSON) -> NodeJSON {
        let task = Self.ownedTask(turn, thread: thread)
        return Self.isLoading(task) && activeTurn != turn.turnID ? .null : task
    }

    func showsGenericLoader(for turn: NodeJSON) -> Bool {
        activeTurn == turn.turnID && turn["status"].text == "pending" &&
            turn["partial_reply"].text.isEmpty && !Self.isLoading(task(for: turn))
    }
}

/// The goal and chat share the server's persisted steps and provider result.
struct ConnectionTaskCard: View {
    let model: HomeModel
    let task: NodeJSON
    @State private var busy = false
    @State private var failed = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    private var service: String { task["service"].text.nonempty ?? "gmail" }
    private var serviceName: String {
        ["gmail":"Gmail", "youtube":"YouTube", "x":"X", "notion":"Notion", "dropbox":"Dropbox", "slack":"Slack"][service] ?? service
    }
    private var mail: Bool { service == "gmail" }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ChatCardHeader(title: serviceName, symbol: mail ? "envelope" : "link")
            if task["status"].text == "paused" {
                Text(AuthCopy.interface("Task paused", language: language))
            } else if task["state"].text == "waiting_authorization" {
                let readable = task["readable"].flag
                Text(readable ? AuthCopy.interface("Continue checking", language: language) + " · " + serviceName : AuthCopy.interface("Authorize reading", language: language) + " · " + serviceName)
                    .font(ChatCardFont.title(17))
                Text(mail ? (readable ? AuthCopy.interface("Read access is ready. Continue checking your inbox.", language: language) : AuthCopy.interface("Allow GuDuu to read unread mail summaries and continue this task.", language: language)) : AuthCopy.interface("This task continues after read access is verified.", language: language))
                if task["configured"].flag {
                    Button(readable ? AuthCopy.interface("Continue reading", language: language) : AuthCopy.interface("Authorize", language: language) + " " + serviceName) {
                        let original = task
                        Task {
                            busy = true; failed = false
                            defer { busy = false }
                            do {
                                if !original["readable"].flag { try await model.authorizeConnectionTask(original) }
                                try await model.resumeConnectionTask(original)
                            } catch { failed = true }
                        }
                    }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                    .disabled(busy || model.controlBusy)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                } else { Text(AuthCopy.interface("This service is not configured on this node.", language: language)) }
            } else if task["state"].text == "reading" {
                if DuetSkeleton.enabled {
                    Text(AuthCopy.interface("Reading…", language: language)).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    DuetSkeleton(layout: .connector, label: AuthCopy.interface("Reading…", language: language)).accessibilityHidden(true)
                } else {
                    TerminalLoading(AuthCopy.interface("Reading…", language: language))
                }
            } else if ["failed", "recovery_required"].contains(task["state"].text) {
                Text(AuthCopy.interface("Reading did not finish. The task is retained.", language: language))
                Button(AuthCopy.interface("Retry reading", language: language)) {
                    let original = task
                    Task {
                        busy = true; failed = false; defer { busy = false }
                        do { try await model.resumeConnectionTask(original) } catch { failed = true }
                    }
                }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                    .disabled(busy || model.controlBusy)
            } else if ["awaiting_summary", "summarizing"].contains(task["state"].text) {
                if DuetSkeleton.enabled {
                    Text(AuthCopy.interface("Analyzing and preparing next steps…", language: language)).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    DuetSkeleton(layout: .connector, label: AuthCopy.interface("Analyzing and preparing next steps…", language: language)).accessibilityHidden(true)
                } else {
                    TerminalLoading(AuthCopy.interface("Analyzing and preparing next steps…", language: language))
                }
            } else if task["state"].text == "summary_unconfirmed" {
                Text(AuthCopy.interface("Data was retrieved. The analysis result is unconfirmed.", language: language))
                Text(AuthCopy.interface("Analyzing again starts a new AI request using the saved data.", language: language)).font(ChatCardFont.caption).foregroundStyle(.secondary)
                Button(AuthCopy.interface("Analyze again", language: language)) {
                    let original = task
                    Task {
                        busy = true; failed = false; defer { busy = false }
                        do { try await model.resumeConnectionTask(original, analyzeAgain: true) } catch { failed = true }
                    }
                }.buttonStyle(TerminalActionStyle(primary: true, card: true)).disabled(busy || model.controlBusy)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            } else if task["state"].text == "completed", !task["summary"].text.isEmpty {
                Label(AuthCopy.interface("Check completed", language: language), systemImage: "checkmark.circle")
            } else {
                GuDuuDisclosure(AuthCopy.interface("Retrieved mail", language: language)) {
                    ForEach(Array(task["result"]["items"].items.enumerated()), id: \.offset) { _, item in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item["subject"].text).font(ChatCardFont.title(15))
                            Text(item["from"].text).font(ChatCardFont.caption)
                            Text(item["snippet"].text)
                        }.padding(.vertical, 8).conversationText()
                    }
                }
            }
            if failed { Text(AuthCopy.interface("Action did not complete. Check authorization and try again.", language: language)) }
        }.font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
            .conversationActionSurface()
            .accessibilityIdentifier("conversation.goal.connection")
    }
}


/// Execution facts and outcome are distinct from the editable goal plan.
struct GoalExecutionDetail: View {
    let model: HomeModel
    let idea: HomeIdea
    var refreshOnOpen = true
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var current: HomeIdea { model.ideas.first { $0.id == idea.id } ?? idea }
    private var task: NodeJSON {
        model.turns.first { $0["connection_task"]["goal"].text == idea.id.uuidString.lowercased() }?["connection_task"] ?? .null
    }
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh,en,ja,ko][["zh-Hant","en","ja","ko"].firstIndex(of: language) ?? 1]
    }
    private func operation(_ event: NodeJSON) -> String {
        switch event["operation"].text {
        case "task": return AuthCopy.interface("Task created", language: language)
        case "authorization": return AuthCopy.interface("Read permission verified", language: language)
        case "read": return AuthCopy.interface("Read authorized data", language: language)
        case "search": return AuthCopy.interface("Search related sources", language: language)
        case "detail": return AuthCopy.interface("Inspect source details", language: language)
        case "summary": return AuthCopy.interface("Analyze and deliver findings", language: language)
        default: return event["title"].text.nonempty.map { HomeCopy.text($0, language: language) } ?? AuthCopy.interface("Execution step", language: language)
        }
    }
    private func state(_ event: NodeJSON) -> String {
        switch event["state"].text {
        case "succeeded": return AuthCopy.interface("inline.ConnectionTaskCard.Completed", language: language)
        case "verified": return AuthCopy.interface("inline.ConnectionTaskCard.Verified", language: language)
        case "running": return AuthCopy.interface("inline.ConnectionTaskCard.In progress", language: language)
        case "failed": return AuthCopy.interface("Not completed", language: language)
        case "user_requested_restart": return AuthCopy.interface("New analysis requested", language: language)
        case "unconfirmed": return AuthCopy.interface("Result unconfirmed", language: language)
        default: return AuthCopy.interface("Recorded", language: language)
        }
    }
    private var timeline: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text(AuthCopy.interface("Execution history", language: language)).font(.headline)
            ForEach(Array((current.goal?.executionEvents ?? []).enumerated()), id: \.offset) { _, event in
                HStack(alignment: .top, spacing: 12) {
                    Image(systemName: ["succeeded","verified"].contains(event["state"].text) ? "checkmark.circle" : "circle")
                        .foregroundStyle(TerminalTheme.accent)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(operation(event)).font(.subheadline.weight(.medium))
                        Text(state(event)).font(ChatCardFont.caption).foregroundStyle(.secondary)
                        if event["count"] != .null {
                            Text(AuthCopy.interface("Retrieved: ", language: language) + String(Int(event["count"].number))).font(ChatCardFont.caption)
                        }
                        Text(Date(timeIntervalSince1970: event["at"].number), style: .time).font(ChatCardFont.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if current.goal?.executionEvents?.isEmpty != false {
                Text(AuthCopy.interface("No execution records for this task yet.", language: language)).font(.subheadline).foregroundStyle(.secondary)
            }
        }.frame(maxWidth: .infinity, alignment: .topLeading)
    }
    private var outcome: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(AuthCopy.interface("Findings and next steps", language: language)).font(.headline)
            if !task["summary"].text.isEmpty {
                Text(.init(task["summary"].text)).textSelection(.enabled)
            } else {
                Text(AuthCopy.interface("No analysis is available here yet. Check the task status and original conversation.", language: language)).foregroundStyle(.secondary)
            }
            if let blocker = current.goal?.blocker, !blocker.isEmpty {
                Text(HomeCopy.text(blocker, language: language)).font(.subheadline)
            }
        }.frame(maxWidth: .infinity, alignment: .topLeading)
    }
    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    if let goal = current.goal {
                        Text(goal.currentStatus == "completed" ? AuthCopy.interface("inline.ConnectionTaskCard.Completed", language: language) : goal.currentStatus == "active" ? AuthCopy.interface("inline.ConnectionTaskCard.In progress.5b9820f1", language: language) : goal.currentStatus == "paused" ? AuthCopy.interface("inline.ConnectionTaskCard.Paused", language: language) : AuthCopy.interface("inline.ConnectionTaskCard.Needs attention", language: language)).font(.caption.weight(.semibold)).foregroundStyle(TerminalTheme.accent)
                        Text(goal.title == "Check new Gmail messages" ? AuthCopy.interface("Check email", language: language) : goal.title).font(.title2.weight(.semibold))
                    }
                    Divider()
                    if geometry.size.width > 650 {
                        HStack(alignment: .top, spacing: 32) {
                            if current.goal?.executionEvents?.isEmpty == false {
                                timeline.frame(maxWidth: 280)
                                Divider()
                            }
                            outcome
                        }
                    } else {
                        outcome
                        if current.goal?.executionEvents?.isEmpty == false {
                            Divider()
                            timeline
                        }
                    }
                    if let goal = current.goal {
                        if let criteria = goal.completionCriteria, !criteria.isEmpty {
                            Divider()
                            Text(AuthCopy.interface("inline.ConnectionTaskCard.Completion criteria", language: language)).font(.headline)
                            Text(criteria).textSelection(.enabled)
                        }
                        if !goal.steps.isEmpty {
                            Divider()
                            Text(AuthCopy.interface("Steps", language: language)).font(.headline)
                            ForEach(goal.steps) { step in
                                GoalStepLine(title: step.title, completed: step.completed)
                            }
                        }
                    }
                }.padding(24)
            }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .modifier(AuthAppearance())
            .modifier(TerminalSheetNavigation(title: AuthCopy.interface("inline.ConnectionTaskCard.Task details", language: language)))
            .presentationDetents([.large])
            .task {
                guard refreshOnOpen else { return }
                await model.refreshIdeas()
                await model.refreshAI()
            }
            .terminalRefreshable {
                await model.refreshIdeas()
                await model.refreshAI()
            }
    }
}

struct HeartbeatCopy {
    static func text(_ values: [String], language: String) -> String { values[["zh-Hant","en","ja","ko"].firstIndex(of: language) ?? 1] }
    static func reason(_ reason: String, language: String) -> String {
        let key: String
        switch reason {
        case "chat_active": key = "reason.Heartbeat.1"
        case "authorization_required": key = "reason.Heartbeat.2"
        case "verified_completion", "verified_delivery": key = "reason.Heartbeat.3"
        case "authorized_execution": key = "reason.Heartbeat.4"
        case "operation_running", "analysis_pending": key = "reason.Heartbeat.5"
        case "goal_inactive", "goal_deleted": key = "reason.Heartbeat.6"
        case "previous_check_interrupted": key = "reason.Heartbeat.7"
        case "planning_required": key = "reason.Heartbeat.8"
        case "confirm_outcome": key = "reason.Heartbeat.9"
        case "manual_step": key = "reason.Heartbeat.10"
        case "plan_or_approval_required": key = "reason.Heartbeat.11"
        default: key = "reason.Heartbeat.12"
        }
        return AuthCopy.text(key, language: AuthCopy.languages.contains(language) ? language : "en")
    }
}

/// One discoverable, read-only policy entry; execution logs remain in the background.
struct HeartbeatOverview: View {
    let value: NodeJSON
    let language: String
    private func t(_ values: [String]) -> String { HeartbeatCopy.text(values, language: language) }
    var body: some View {
        GuDuuDisclosure {
            VStack(alignment: .leading, spacing: 16) {
                Text(AuthCopy.interface("array.ConnectionTaskCard.Checks unfinished, unpaused goals regularly and shows action cards when your input is needed.", language: language))
                    .font(.subheadline).foregroundStyle(.secondary)
                if value == .null {
                    Text(AuthCopy.interface("array.ConnectionTaskCard.Heartbeat settings are not available yet. Refresh to check.", language: language))
                } else {
                    HeartbeatStatusView(value: value, language: language)
                }
            }.padding(.top, 12)
        } label: {
            Label(AuthCopy.interface("array.ConnectionTaskCard.Main AI heartbeat · check frequency", language: language), systemImage: "heart")
                .font(.subheadline.weight(.semibold))
                .frame(minHeight: 44)
        }
        .tint(TerminalTheme.ink)
        .chatCard(legacyRadius: 16)
        .accessibilityIdentifier("mainAI.heartbeat.frequency")
    }
}

struct HeartbeatStatusView: View {
    let value: NodeJSON
    let language: String
    var body: some View {
        if value != .null {
            VStack(alignment: .leading, spacing: 12) {
                Label(value["review_periods"].items.isEmpty ? AuthCopy.interface("array.ConnectionTaskCard.Heartbeat", language: language) : AuthCopy.interface("array.ConnectionTaskCard.Heartbeat · adaptive checks", language: language), systemImage: "waveform.path.ecg").font(.subheadline.weight(.medium))
                if !value["review_periods"].items.isEmpty {
                    Text(value["timezone"].text).font(.subheadline).foregroundStyle(.secondary)
                    ForEach(Array(value["review_periods"].items.enumerated()), id: \.offset) { index, period in
                        let periods = value["review_periods"].items
                        let end = index + 1 < periods.count ? Int(periods[index + 1]["start"].number) : 24
                        Text(String(format: "%02d:00–%02d:00 · %d min", Int(period["start"].number), end, Int(period["minutes"].number)))
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                    Text(AuthCopy.interface("array.ConnectionTaskCard.Chat takes priority. Completed and paused goals are excluded.", language: language)).font(.subheadline).foregroundStyle(.secondary)
                } else {
                    Text(AuthCopy.format("%@ min", language: language, String(Int(value["interval_seconds"].number) / 60))).font(.subheadline).foregroundStyle(.secondary)
                }
                if value["state"].text == "disabled" {
                    Text(AuthCopy.interface("array.ConnectionTaskCard.Main AI disabled; heartbeat stopped", language: language)).font(.subheadline).foregroundStyle(.secondary)
                } else if value["state"].text == "unavailable" {
                    Text(AuthCopy.interface("array.ConnectionTaskCard.Check service is not confirmed available", language: language)).font(.subheadline).foregroundStyle(.secondary)
                } else if value["state"].text == "checking" {
                    Text(AuthCopy.interface("array.ConnectionTaskCard.Checking unfinished tasks", language: language)).font(.subheadline).foregroundStyle(.secondary)
                } else if value["next_check_at"] != .null {
                    HStack { Text(AuthCopy.interface("array.ConnectionTaskCard.Next check", language: language)); Text(Date(timeIntervalSince1970: value["next_check_at"].number), style: .time) }.font(.subheadline).foregroundStyle(.secondary)
                }
            }.accessibilityElement(children: .combine)
        }
    }
}

struct GoalHeartbeatCards: View {
    let model: HomeModel
    let language: String
    var body: some View {
        ForEach(Array(model.ai["goal_heartbeat"]["needs_input"].items.filter { !$0["connector"].flag && $0["thread"].text == model.ai["thread"].text }.enumerated()), id: \.offset) { _, item in
            VStack(alignment: .leading, spacing: 12) {
                ChatCardHeader(title: AuthCopy.interface("array.ConnectionTaskCard.Heartbeat", language: language), symbol: "waveform.path.ecg")
                Text(item["title"].text).font(ChatCardFont.title(17))
                Text(HeartbeatCopy.reason(item["reason"].text, language: language)).font(.subheadline).foregroundStyle(TerminalTheme.secondary)
                ChatCardActions { Button(AuthCopy.interface("array.ConnectionTaskCard.Review task", language: language)) { model.selectedTab = "Goals" }.buttonStyle(TerminalActionStyle(card: true)) }
            }.conversationActionSurface()
        }
    }
}
