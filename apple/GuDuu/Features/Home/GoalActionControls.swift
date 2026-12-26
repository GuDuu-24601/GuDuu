// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct GoalActionControls: View {
    let model: HomeModel
    let idea: HomeIdea
    /// Off where the page already lists the steps with their own check marks.
    var showsUserSteps = true
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var actionLimit = 20
    @State private var finishWhenVerified = false
    @State private var synthesize = true
    @State private var analysisCalls = 3
    @State private var analysisWidth = 2
    @State private var parallelAnalysis = false
    @State private var restartReads = false
    @State private var planOpen = false
    @State private var review: NodeJSON?
    @State private var failed = false
    @State private var confirmCompletion = false
    @State private var manualStep: HomeGoalMilestone?
    @State private var artifactReview: NodeJSON?
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    static func scheduledWake(for event: NodeJSON) -> Date? {
        guard event["operation"]["name"].text == "runtime.wait",
              ["waiting_timer", "polling"].contains(event["state"].text),
              case .number(let seconds) = event["wake_at"], seconds.isFinite, seconds > 0 else { return nil }
        return Date(timeIntervalSince1970: seconds)
    }
    private var analysisAvailable: Bool { model.ai["goal_automation"]["investigation_version"].number >= 1 && idea.goal?.supportsInvestigation == true }
    private var grant: NodeJSON { model.ai["goal_automation"]["grants"].items.first { $0["goal"].text == idea.id.uuidString.lowercased() } ?? .null }
    private var report: NodeJSON? { model.ai["goal_automation"]["reports"].items.first { $0["goal"].text == idea.id.uuidString.lowercased() } }
    private var accessChanged: Bool { events.contains { ["CAPABILITY_CHANGED", "CONNECTION_REQUIRED", "INPUT_PERMISSION_CHANGED"].contains($0["reason"].text) } || ["connection_changed", "scope_changed", "result_changed", "approval_changed"].contains(report?["reason"].text ?? "") }
    private var events: [NodeJSON] { model.ai["goal_automation"]["events"].items.filter { $0["goal"].text == idea.id.uuidString.lowercased() && $0["actionable"].flag } }
    private var artifacts: [NodeJSON] { model.ai["goal_execution_events"].items.filter { $0["goal"].text == idea.id.uuidString.lowercased() && $0["revision"].text == idea.revision } }
    private func perform(_ action: @escaping @MainActor () async throws -> Void) {
        failed = false
        Task { do { try await action() } catch { failed = true } }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let goal = idea.goal {
                if goal.steps.isEmpty && ["planned", "active"].contains(goal.currentStatus) {
                    if goal.planningState == "running" {
                        Text(AuthCopy.interface("Planning result is not confirmed yet. Refresh shortly.", language: language)).font(.caption)
                    } else {
                        if goal.planningReason == "planning_unconfirmed" {
                            Text(AuthCopy.interface("The previous planning result is unconfirmed. Planning again may use more credits.", language: language)).font(.caption)
                        }
                        if goal.planningReason == "budget_confirmation_required" {
                            Text(AuthCopy.interface("Planning needs credits or budget confirmation. Resolve it before retrying.", language: language)).font(.caption)
                        }
                        Text(AuthCopy.interface("Needs planning: steps and completion criteria are missing.", language: language)).font(.caption)
                        Button(AuthCopy.interface("Plan steps", language: language)) {
                            perform { try await model.goalAction(idea, fields: ["action": .string("personal_ideas"), "mode": .string("plan")]) }
                        }.buttonStyle(TerminalActionStyle(primary: true))
                    }
                    Text(AuthCopy.interface("AI planning uses account credits; it does not execute operations.", language: language)).font(.caption).foregroundStyle(.secondary)
                }
                if let report { GoalInvestigationCard(model: model, event: report) }
                if goal.currentStatus != "completed" {
                    Button(GoalStatusText.toggle(goal, language: language)) {
                        perform { try await model.setGoalState(idea, status: goal.currentStatus != "active" ? "active" : "paused") }
                    }
                }
                if goal.currentStatus == "active" {
                    ForEach(showsUserSteps ? goal.steps.filter { !$0.completed && $0.owner == "user" } : []) { step in
                        VStack(alignment: .leading, spacing: 6) {
                            Label(step.title, systemImage: "person.crop.circle.badge.exclamationmark").font(.subheadline.bold())
                            Text(step.criteria ?? "").font(.caption)
                            Button(AuthCopy.interface("I've done this — confirm result", language: language)) { manualStep = step }
                                .disabled(!Set(step.dependencies ?? []).isSubset(of: Set(goal.steps.filter(\.completed).map(\.id))))
                        }.padding(12).background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 10))
                    }
                    if analysisAvailable && accessChanged {
                        Button(AuthCopy.interface("Review access and read plan again", language: language)) { restartReads = true; synthesize = true; planOpen = true }
                    }
                    if grant["enabled"].flag && grant["current"].flag {
                        Button(AuthCopy.interface("Stop automatic execution", language: language)) { perform { try await model.stopGoalPlan(idea, grantID: grant["grant_id"].text) } }
                    } else if goal.steps.contains(where: { !$0.completed && $0.operation != nil }) {
                        Button(AuthCopy.interface("Review and approve steps", language: language)) { restartReads = false; planOpen = true }
                    }
                    if !goal.steps.isEmpty && goal.steps.allSatisfy(\.completed) && (report == nil || report?["state"].text == "ready") {
                        Button(AuthCopy.interface("Confirm goal achieved", language: language)) { confirmCompletion = true }.buttonStyle(TerminalActionStyle(primary: true))
                    }
                }
                ForEach(Array(events.enumerated()), id: \.offset) { _, event in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(event["step_title"].text).font(.subheadline.bold())
                        if let wake = Self.scheduledWake(for: event) {
                            Label(AuthCopy.interface("Scheduled to continue", language: language), systemImage: "clock")
                                .font(.caption)
                            Text(wake, format: .dateTime.month().day().hour().minute().second())
                                .font(.subheadline.monospacedDigit())
                        } else if event["operation"]["name"].text == "runtime.wait", event["state"].text == "cancelled" {
                            Text(AuthCopy.interface("Background wait cancelled", language: language)).font(.caption)
                        } else {
                            Text(event["state"].text == "awaiting_review" ? AuthCopy.interface("Result needs your review", language: language) : AuthCopy.interface("Completion is unconfirmed. Review the result or return to the task conversation.", language: language)).font(.caption)
                        }
                        let service = String(event["operation"]["name"].text.split(separator: ".").first ?? "")
                        if event["reason"].text == "CONNECTION_REQUIRED", ["gmail", "google", "notion", "dropbox", "slack"].contains(service) {
                            HStack { Spacer(); Button(AuthCopy.interface("inline.GoalActionControls.Connect and authorize", language: language) + " · " + service.capitalized) {
                                perform { try await model.authorizeConnectionTask(.object(["service": .string(service == "google" ? "youtube" : service)])) }
                            }.buttonStyle(TerminalActionStyle(primary: true)) }
                        } else if model.ai["goal_automation"]["investigation_version"].number >= 1, ["failed", "uncertain"].contains(event["state"].text), event["operation"]["name"].text != "cloud.command", event["operation"]["name"].text != "cloud.observe" {
                            HStack { Spacer(); Button(AuthCopy.interface("Retry this read", language: language)) {
                                perform { try await model.goalAction(idea, fields: ["action": .string("goal_automation_retry"), "run": event["id"], "consent": .bool(true)]) }
                            }.buttonStyle(TerminalActionStyle(primary: true)) }
                        }
                        if event["has_result"].flag {
                            Button(AuthCopy.interface("Review result", language: language)) { review = event }
                        }
                    }
                }
                ForEach(Array(artifacts.enumerated()), id: \.offset) { _, event in
                    VStack(alignment: .leading, spacing: 6) {
                        Label(event["step_title"].text, systemImage: "doc.text").font(.subheadline.bold())
                        Text(event["criteria"].text).font(.caption)
                        ForEach(Array(event["files"].items.enumerated()), id: \.offset) { _, file in Text(file["name"].text).font(.caption) }
                        Button(AuthCopy.interface("Open source conversation to inspect files", language: language)) {
                            Task { await model.openAI(event["thread"].text); if model.ai["thread"].text == event["thread"].text { dismiss() } }
                        }.disabled(model.busy || model.sendingBatch || model.attachmentBusy)
                        if event["state"].text == "awaiting_review" {
                            Button(AuthCopy.interface("Confirm files meet the criteria", language: language)) { artifactReview = event }
                        } else {
                            Text(AuthCopy.interface("The result has not passed verification. Return to the source conversation.", language: language)).font(.caption)
                        }
                    }
                }
                if failed { Text(AuthCopy.interface("Action unconfirmed. State was refreshed without repeating the operation.", language: language)).foregroundStyle(TerminalTheme.error).font(.caption) }
            }
        }
        .buttonStyle(TerminalActionStyle())
        .disabled(model.controlBusy || model.ideasBusy)
        .sheet(isPresented: $planOpen) { planSheet }
        .guduuDialog(AuthCopy.interface("Have you inspected the files and confirmed they meet the criteria?", language: language), isPresented: Binding(get: { artifactReview != nil }, set: { if !$0 { artifactReview = nil } }), titleVisibility: .visible) {
            if let event = artifactReview {
                Button(AuthCopy.interface("Accept result", language: language)) { perform { try await model.goalAction(idea, fields: ["action": .string("goal_execution_review"), "turn": event["turn"]]) }; artifactReview = nil }
            }
            Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { artifactReview = nil }
        } message: { Text(artifactReview?["criteria"].text ?? "") }
        .guduuDialog(AuthCopy.interface("Does this step meet its completion criteria?", language: language), isPresented: Binding(get: { manualStep != nil }, set: { if !$0 { manualStep = nil } }), titleVisibility: .visible) {
            if let step = manualStep {
                Button(AuthCopy.interface("Confirm completion", language: language)) { perform { try await model.confirmManualGoalStep(idea, step: step) }; manualStep = nil }
            }
            Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { manualStep = nil }
        } message: { Text(manualStep?.criteria ?? manualStep?.title ?? "") }
        .sheet(isPresented: Binding(get: { review != nil }, set: { if !$0 { review = nil } })) {
            if let review { GoalResultReview(model: model, idea: idea, event: review) }
        }
        .guduuDialog(AuthCopy.interface("Does the outcome meet the completion criteria?", language: language), isPresented: $confirmCompletion, titleVisibility: .visible) {
            Button(AuthCopy.interface("Confirm completion", language: language)) { perform { try await model.setGoalState(idea, status: "completed") } }
            Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { confirmCompletion = false }
        } message: { Text(idea.goal?.completionCriteria ?? "") }
    }
    @ViewBuilder
    private func operationSummary(_ operation: NodeJSON, step: HomeGoalMilestone) -> some View {
        let name = operation["name"].text
        let service = ["runtime": AuthCopy.interface("Node timer", language: language), "gmail": "Gmail", "google": "YouTube", "notion": "Notion", "github": "GitHub", "slack": "Slack", "dropbox": "Dropbox", "mcp": "Context7", "cloud": AuthCopy.interface("Cloud workspace", language: language)][String(name.split(separator: ".").first ?? "")] ?? name
        Label(service, systemImage: name == "runtime.wait" ? "clock" : "link").font(.subheadline.weight(.medium))
        ForEach(operation["arguments"].dictionary.keys.sorted(), id: \.self) { field in
            if operation["inputs"][field] == .null {
                Text(argumentLabel(field) + " · " + (operation["arguments"][field].text.isEmpty ? "/" : operation["arguments"][field].text))
                    .font(.caption).textSelection(.enabled)
            }
        }
        ForEach(operation["inputs"].dictionary.keys.sorted(), id: \.self) { field in
            let ref = operation["inputs"][field]
            let index = ref["dependency"].number
            let dependencies = step.dependencies ?? []
            let sourceID = index.isFinite && index >= 0 && index < Double(dependencies.count) && index.rounded() == index ? dependencies[Int(index)] : nil
            let source = idea.goal?.steps.first { $0.id == sourceID }?.title ?? AuthCopy.interface("Source step unavailable", language: language)
            VStack(alignment: .leading, spacing: 4) {
                Label(AuthCopy.interface("Use a verified previous result", language: language), systemImage: "arrow.turn.down.right")
                Text(source)
                Text(AuthCopy.interface("This data will be sent to", language: language) + " " + service)
                Text(ref["path"].items.map { part in
                    if case .number(let index) = part { return index.isFinite && index >= 0 && index < 50 && index.rounded() == index ? String(Int(index) + 1) : "?" }
                    return argumentLabel(part.text)
                }.joined(separator: " › "))
                    .foregroundStyle(.secondary)
            }.font(.caption)
        }
        Text(operation["acceptance"].text == "review"
             ? AuthCopy.interface("Continues after you review the result.", language: language)
             : AuthCopy.interface("Continues after verifying this step; this does not confirm the whole goal.", language: language))
            .font(.caption).foregroundStyle(.secondary)
    }

    private func argumentLabel(_ field: String) -> String {
        switch field {
        case "seconds": AuthCopy.interface("Wait in seconds", language: language)
        case "query": AuthCopy.interface("Search query", language: language)
        case "repository": AuthCopy.interface("Repository", language: language)
        case "library": AuthCopy.interface("Documentation library", language: language)
        case "path": AuthCopy.interface("Path", language: language)
        case "items": AuthCopy.interface("Results", language: language)
        case "subject": AuthCopy.interface("Subject", language: language)
        case "title": AuthCopy.interface("Title", language: language)
        case "command": AuthCopy.interface("Command", language: language)
        case "workspace": AuthCopy.interface("inline.GoalActionControls.Workspace", language: language)
        case "channel": AuthCopy.interface("Channel", language: language)
        default: field
        }
    }

    private var planSheet: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(idea.goal?.title ?? "").font(.title2.bold())
                    ForEach(idea.goal?.steps.filter { restartReads || !$0.completed } ?? []) { step in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(step.title).font(.headline)
                            Text(step.criteria ?? "")
                            if let operation = step.operation { operationSummary(operation, step: step) }
                            else { Text(AuthCopy.interface("This step still requires manual action.", language: language)) }
                        }
                    }
                    if restartReads {
                        Text(AuthCopy.interface("Access changed. Confirmation will read these sources and analyze them again with current access, potentially using additional credits. Old records are retained.", language: language)).font(.caption)
                    }
                    GuDuuStepper(AuthCopy.interface("Action limit", language: language), value: $actionLimit, in: 1...20)
                    if analysisAvailable {
                        GuDuuToggle(AuthCopy.interface("Have Main AI analyze the collected results", language: language), isOn: $synthesize)
                        Text(AuthCopy.interface("Uses account credits for conclusions, evidence and recommendations. Creating follow-up goals needs your confirmation.", language: language)).font(.caption).foregroundStyle(.secondary)
                    }
                    if analysisAvailable && synthesize && model.ai["goal_automation"]["investigation_version"].number >= 2 {
                        let callLimit = Int(model.ai["goal_automation"]["analysis_call_limit"].number)
                        if callLimit >= 2 {
                            GuDuuToggle(AuthCopy.interface("Use child analysts", language: language), isOn: $parallelAnalysis)
                            if parallelAnalysis {
                                GuDuuStepper(AuthCopy.interface("Model calls including synthesis", language: language), value: $analysisCalls, in: 2...callLimit)
                                    .onChange(of: analysisCalls) { _, calls in analysisWidth = min(analysisWidth, calls - 1) }
                                GuDuuStepper(AuthCopy.interface("Concurrent analysts", language: language), value: $analysisWidth, in: 1...(analysisCalls - 1))
                            }
                        } else {
                            GuDuuToggle(AuthCopy.interface("Analyze with two child agents, then combine", language: language), isOn: $parallelAnalysis)
                            Text(AuthCopy.interface("At most three model calls share this task’s budget. Child agents only analyze verified evidence and cannot write.", language: language)).font(.caption)
                        }
                    }
                    GuDuuToggle(AuthCopy.interface("Complete goal when all steps are verified", language: language), isOn: $finishWhenVerified).disabled(analysisAvailable && synthesize)
                    Button(AuthCopy.interface("Approve these steps", language: language)) {
                        planOpen = false; perform { try await model.approveGoalPlan(idea, enabled: true, limit: actionLimit, finishWhenVerified: finishWhenVerified && !(analysisAvailable && synthesize), synthesize: analysisAvailable && synthesize, parallelAnalysis: analysisAvailable && synthesize && parallelAnalysis, analysisCalls: analysisCalls, analysisWidth: analysisWidth, restartReads: restartReads) }
                    }.buttonStyle(TerminalActionStyle(primary: true)).disabled(model.controlBusy)
                }.padding()
            }.guduuSheetBar(AuthCopy.interface("Execution plan", language: language)) {
                Button(AuthCopy.interface("Close", language: language)) { planOpen = false }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            }
        }
    }
}

struct GoalResultReview: View {
    let model: HomeModel
    let idea: HomeIdea
    let event: NodeJSON
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var result: NodeJSON?
    @State private var failed = false
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(event["step_title"].text).font(.headline)
                    if let result {
                        Text(result["result"].goalDisplayJSON).font(.body.monospaced()).textSelection(.enabled)
                        if result["state"].text == "awaiting_review", event["revision"].text == idea.revision {
                            Button(AuthCopy.interface("Accept this step's result", language: language)) {
                                Task {
                                    do { try await model.goalAction(idea, fields: ["action": .string("goal_automation_review"), "run": event["id"]]); dismiss() }
                                    catch { self.result = nil; failed = true }
                                }
                            }.disabled(model.controlBusy)
                        }
                    } else if !failed { TerminalLoading() }
                    if failed { Text(AuthCopy.interface("Result or access could not be verified. Close and reopen to check again.", language: language)).foregroundStyle(TerminalTheme.error) }
                }.padding()
            }.guduuSheetBar(AuthCopy.interface("Step result", language: language)) {
                Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            }
                .task { do { result = try await model.readGoalResult(event["id"].text) } catch { failed = true } }
        }
    }
}

struct CrossServiceTaskCards: View {
    let model: HomeModel
    let turn: String
    var body: some View {
        ForEach(model.ideas.filter { $0.goal?.supportsInvestigation == true && $0.goal?.sourceTurn == turn && $0.goal?.thread == model.ai["thread"].text }) { idea in
            VStack(alignment: .leading, spacing: 12) {
                Text(idea.goal?.title ?? idea.text).font(.headline)
                GoalActionControls(model: model, idea: idea)
            }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.ink.opacity(0.14)))
        }
    }
}

struct GoalInvestigationCard: View {
    let model: HomeModel
    let event: NodeJSON
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.scenePhase) private var scenePhase
    @State private var result: NodeJSON?
    @State private var failed = false
    @State private var loading = false
    @State private var selected: Int?
    @State private var retry = false
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    private var refreshKey: String { event["id"].text + event["revision"].text + event["state"].text + model.ai["revision"].text + String(describing: scenePhase) }
    private func load() async {
        result = nil; failed = false
        guard event["state"].text == "ready", scenePhase == .active else { return }
        loading = true
        defer { loading = false }
        do { result = try await model.readInvestigation(event) } catch { failed = true }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(AuthCopy.interface("Main AI analysis", language: language), systemImage: "text.magnifyingglass").font(.headline)
            if let result {
                Text(result["summary"].text).textSelection(.enabled)
                GuDuuDisclosure(AuthCopy.interface("Sources and execution history", language: language)) {
                    ForEach(Array(result["sources"].items.enumerated()), id: \.offset) { _, source in
                        Label(source["step"].text, systemImage: "checkmark.circle").font(.caption)
                    }
                    ForEach(Array(result["history"].items.enumerated()), id: \.offset) { _, entry in
                        HStack { Text(historyLabel(entry["state"].text)); Spacer(); Text(Date(timeIntervalSince1970: entry["at"].number), style: .time) }.font(.caption).foregroundStyle(.secondary)
                    }
                }
                ForEach(Array(result["followups"].items.enumerated()), id: \.offset) { index, proposal in
                    VStack(alignment: .leading, spacing: 8) {
                        Text(proposal["title"].text).font(.subheadline.bold())
                        Text(proposal["completion_criteria"].text).font(.caption)
                        HStack {
                            Spacer()
                            if result["accepted"][String(index)].text.isEmpty {
                                Button(AuthCopy.interface("Create follow-up goal", language: language)) { selected = index }
                                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(model.controlBusy)
                            } else { Label(AuthCopy.interface("Created", language: language), systemImage: "checkmark.circle").font(.caption) }
                        }
                    }
                }
            } else if loading { TerminalLoading() }
            else if event["state"].text == "queued" || event["state"].text == "running" {
                Text(AuthCopy.interface("Read results are saved. Analysis is queued or running; paused tasks do not run.", language: language)).font(.subheadline)
                if event["state"].text == "queued", model.ai["goal_automation"]["grants"].items.contains(where: { $0["goal"] == event["goal"] && !$0["enabled"].flag }) {
                    HStack { Spacer(); Button(AuthCopy.interface("Continue analysis", language: language)) { retry = true }.buttonStyle(TerminalActionStyle(primary: true)) }
                }
            } else if event["state"].text != "ready" {
                Text(AuthCopy.interface("Analysis is unconfirmed. Completed reads will not repeat. Check access and credits before continuing.", language: language)).font(.subheadline)
                if !["connection_changed", "scope_changed", "result_changed", "approval_changed", "source_unavailable", "analysis_context_limit"].contains(event["reason"].text) {
                    HStack { Spacer(); Button(AuthCopy.interface("Continue analysis", language: language)) { retry = true }.buttonStyle(TerminalActionStyle(primary: true)).disabled(model.controlBusy) }
                }
            }
            if failed {
                Text(AuthCopy.interface("Result or access could not be verified. State is retained without replaying work.", language: language)).font(.caption).foregroundStyle(TerminalTheme.error)
                HStack { Spacer(); Button(AuthCopy.interface("inline.GoalActionControls.Check again", language: language)) { Task { await load() } } }
            }
        }
        .task(id: refreshKey) { await load() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { result = nil } }
        .guduuDialog(AuthCopy.interface("Create this follow-up goal?", language: language), isPresented: Binding(get: { selected != nil }, set: { if !$0 { selected = nil } }), titleVisibility: .visible) {
            if let index = selected {
                Button(AuthCopy.interface("Confirm creation", language: language)) {
                    Task { do { try await model.changeInvestigation(event, proposal: index); await load() } catch { result = nil; failed = true } }
                    selected = nil
                }
            }
        } message: {
            if let index = selected, let result, result["followups"].items.indices.contains(index) {
                Text(result["followups"].items[index]["steps"].items.map { $0["title"].text + " — " + $0["criteria"].text }.joined(separator: "\n"))
            }
        }
        .guduuDialog(AuthCopy.interface("Analyzing again may use additional credits. Continue?", language: language), isPresented: $retry, titleVisibility: .visible) {
            Button(AuthCopy.interface("Confirm continuation", language: language)) {
                Task { do { try await model.changeInvestigation(event) } catch { failed = true } }
            }
        }
    }
    private func historyLabel(_ state: String) -> String {
        switch state {
        case "running": AuthCopy.interface("Analysis started", language: language)
        case "ready": AuthCopy.interface("Analysis ready for review", language: language)
        case "retry_requested": AuthCopy.interface("Continuation confirmed", language: language)
        default: AuthCopy.interface("inline.GoalActionControls.Result unconfirmed", language: language)
        }
    }
}
