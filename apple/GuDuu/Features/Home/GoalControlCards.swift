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
                if let notice = model.ideasNotice { Text(HomeCopy.text(notice, language: language)).font(.caption).foregroundStyle(TerminalTheme.error) }
            }
        }
    }
}


func goalJSON(_ value: NodeJSON) -> String {
    let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    return (try? encoder.encode(value)).flatMap { String(data:$0,encoding:.utf8) } ?? ""
}

struct GoalDeliveryControls: View {
    let model: HomeModel
    let language: String
    @State private var selectedRoom = ""
    private func l(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : en }
    private var delivery: NodeJSON { model.ai["goal_delivery"] }
    var body: some View {
        if delivery != .null {
            VStack(alignment: .leading, spacing: 10) {
                Text(AuthCopy.interface("Offline goal reminders", language: language)).font(.headline)
                if model.ai["goal_worker"] != .null {
                    Text(model.ai["goal_worker"]["state"].text == "running" ? AuthCopy.interface("Recent background activity confirmed; phone delivery still needs verification.", language: language) : AuthCopy.interface("Healthy background activity is not confirmed. Check the node service.", language: language)).font(.caption).foregroundStyle(.secondary)
                }
                Text(AuthCopy.interface("Receive reminders through a private conversation with Main AI, respecting quiet hours. Alerts contain no goal or email contents.", language: language)).font(.caption)
                GuDuuPicker(AuthCopy.interface("Reminder conversation", language: language), selection:$selectedRoom,
                            options: [("", AuthCopy.interface("Select a private conversation", language: language))]
                                + model.rooms.values.filter { $0.visible && !$0.invited }.sorted { $0.id < $1.id }.map { ($0.id, $0.title(me:model.userID)) },
                            showsTitle: true)
                Button(AuthCopy.interface("Enable offline reminders", language: language)) { configure(true) }.disabled(selectedRoom.isEmpty || model.goalWorkflowBusy)
                if delivery["enabled"].flag {
                    Text(AuthCopy.interface("Enabled", language: language)).font(.caption)
                    Button(AuthCopy.interface("Disable offline reminders", language: language)) { configure(false) }.disabled(model.goalWorkflowBusy)
                }
                Button(AuthCopy.interface("Check notification permission", language: language)) { Task { await PhoneNotifications.shared.enable() } }
                Text(PhoneNotifications.shared.status).font(.caption).foregroundStyle(.secondary)
                if let error = model.goalWorkflowError { Text(HomeCopy.text(error, language: language)).font(.caption).foregroundStyle(TerminalTheme.error) }
            }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
                .onAppear { selectedRoom = delivery["room"].text }
        }
    }
    private func configure(_ enabled: Bool) {
        Task { await model.changeGoalWorkflow(["action":.string("goal_delivery"),"revision":delivery["revision"],"enabled":.bool(enabled),"room":.string(selectedRoom),"language":.string(language.hasPrefix("zh") ? "zh-Hant" : ["ja","ko"].contains(language) ? language : "en")]) }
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
            if !events.isEmpty, let error = model.goalWorkflowError { Text(error).font(.caption).foregroundStyle(TerminalTheme.error) }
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
                if let error=model.goalWorkflowError { Text(HomeCopy.text(error, language: language)).font(.caption).foregroundStyle(TerminalTheme.error) }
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
