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

struct GoalMilestoneEditorDraft: Identifiable {
    var id: UUID { milestone.id }
    let idea: HomeIdea
    let milestone: HomeGoalMilestone
    let isNew: Bool
}
struct GoalMilestoneEditor: View {
    let model: HomeModel
    let draft: GoalMilestoneEditorDraft
    let language: String
    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var failed = false
    init(model: HomeModel, draft: GoalMilestoneEditorDraft, language: String) {
        self.model = model; self.draft = draft; self.language = language
        _title = State(initialValue: draft.milestone.title)
    }
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack {
                Text(draft.isNew ? AuthCopy.interface("Add milestone", language: language) : AuthCopy.interface("Edit milestone", language: language)).font(.system(size: 22, weight: .semibold))
                Spacer()
                Button { dismiss() } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }.disabled(model.ideasBusy).accessibilityLabel(AuthCopy.interface("GoalViews.Close", language: language))
            }
            Text(draft.idea.goal?.title ?? "").font(.system(size: 14)).foregroundStyle(.secondary)
            TextField(AuthCopy.interface("What will this step achieve?", language: language), text: $title, axis: .vertical).lineLimit(2...4).padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12)).accessibilityIdentifier("goals.milestone.title")
            Text("\(title.count) / 160").font(.system(size: 12)).foregroundStyle(.secondary)
            if failed { Text(AuthCopy.interface("Not saved. Close and reopen to check the latest version; your input remains here.", language: language)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error) }
            Button { Task {
                let ok = await model.saveMilestone(draft.idea, milestone: HomeGoalMilestone(id: draft.milestone.id, title: title, completed: draft.milestone.completed))
                if ok { dismiss() } else { failed = true }
            } } label: { Text(model.ideasBusy ? AuthCopy.interface("GoalViews.Saving…", language: language) : AuthCopy.interface("Save milestone", language: language)).frame(maxWidth: .infinity) }
                .buttonStyle(TerminalActionStyle(primary: true)).disabled(!model.canEditIdeas || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || title.count > 160)
            FeatureHelp(text: AuthCopy.interface("Synced to your account. No task starts and no credits are spent.", language: language)).font(.system(size: 13)).foregroundStyle(.secondary)
            Spacer(minLength: 0)
        }.padding(24).background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).presentationDetents([.medium, .large]).interactiveDismissDisabled(model.ideasBusy)
    }
}

struct PersonalGoalsPane: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var draft = ""
    @State private var search = ""
    @State private var showSearch = false
    @State private var selectedGoal: HomeIdea?
    @State private var selectedTask: NodeJSON?
    @State private var showSettings = false
    @State private var milestoneEditor: GoalMilestoneEditorDraft?
    @State private var stepToConfirm: (idea: HomeIdea, step: HomeGoalMilestone)?
    @State private var stepConfirmFailed = false
    @FocusState private var writing: Bool
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var items: [NodeJSON] { model.resource["task_overview"]["items"].items }
    private func category(_ item: NodeJSON) -> String {
        switch item["status"].text.lowercased() {
        case "completed", "complete", "done", "succeeded", "delivered", "accepted": return "done"
        case "paused", "stopped", "blocked", "awaiting_confirmation", "waiting", "pending", "queued", "budget", "uncertain", "stop_unknown", "waiting_auth": return "waiting"
        case "running", "active", "in_progress", "preparing", "ready", "continuing", "stopping": return "active"
        default: return "other"
        }
    }
    private var visible: [NodeJSON] {
        items.filter { item in
            search.isEmpty || [item["title"].text, item["goal"].text, item["excerpt"].text].joined(separator: " ").localizedCaseInsensitiveContains(search)
        }
    }
    private func title(_ item: NodeJSON) -> String {
        item["title"].text.nonempty ?? item["name"].text.nonempty ?? AuthCopy.interface("Untitled goal", language: language)
    }
    private func status(_ item: NodeJSON) -> String {
        let value = item["status"].text
        switch value.lowercased() {
        case "completed", "complete", "done", "succeeded", "accepted": return AuthCopy.interface("Completed", language: language)
        case "delivered": return AuthCopy.interface("Delivered", language: language)
        case "running", "active", "in_progress": return AuthCopy.interface("In progress", language: language)
        case "paused": return AuthCopy.interface("GoalViews.Paused", language: language)
        case "stopped": return AuthCopy.interface("Stopped", language: language)
        case "blocked": return AuthCopy.interface("Needs attention", language: language)
        case "awaiting_confirmation": return AuthCopy.interface("GoalViews.Awaiting confirmation", language: language)
        case "waiting", "pending", "queued": return AuthCopy.interface("Waiting", language: language)
        default: return value.nonempty ?? AuthCopy.interface("Status unavailable", language: language)
        }
    }
    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    HStack(alignment: .top, spacing: 12) {
                        PersonalSectionHeader(path: "goals", title: AuthCopy.interface("GoalViews.Goals", language: language), subtitle: AuthCopy.interface("Turn intentions into visible progress.", language: language))
                        GuDuuMenu {
                            Button(AuthCopy.interface("Search goals", language: language)) { showSearch.toggle(); if !showSearch { search = "" } }
                            Button(AuthCopy.interface("GoalViews.Refresh", language: language)) { Task { await model.refreshIdeas(); await model.loadResource("Goals") } }.disabled(model.resourceLoading || model.ideasBusy)
                            Button(AuthCopy.interface("Goal and follow-up settings", language: language)) { showSettings = true }

                        } label: {
                            Image(systemName: "ellipsis").frame(width: 44, height: 44)
                                .background(TerminalTheme.ink.opacity(0.035), in: Circle())
                        }.accessibilityLabel(AuthCopy.interface("Goal options", language: language))
                    }
                    if showSearch {
                        HStack {
                            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                            TextField(AuthCopy.interface("Search goals", language: language), text: $search).accessibilityIdentifier("goals.search")
                        }.font(.system(size: 14)).padding(13).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    }
                    if let message = model.ideasError ?? model.ideasNotice {
                        Text(HomeCopy.text(message, language: language)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error)
                    }
                    goalSection(completed: false)
                    goalSection(completed: true)
                    createGoalSection
                    if model.resourceLoading && model.resource == .null {
                        if DuetSkeleton.enabled {
                            DuetSkeleton(layout: .cards, label: AuthCopy.interface("Loading goals…", language: language))
                        } else {
                            TerminalLoading(AuthCopy.interface("Loading goals…", language: language)).frame(maxWidth: .infinity).padding(24)
                        }
                    } else if let error = model.resourceError {
                        VStack(alignment: .leading, spacing: 10) {
                            Label(AuthCopy.interface("Could not load goals", language: language), systemImage: "wifi.exclamationmark").font(Dawn.active ? Dawn.reader : .system(size: 17, weight: .medium))
                            Text(HomeCopy.text(error, language: language)).font(.system(size: 14)).foregroundStyle(.secondary)
                            Text(AuthCopy.interface("Your goals have not been deleted. Try refreshing later.", language: language)).font(.system(size: 13)).foregroundStyle(.secondary)
                        }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                            .dawnCard(legacyRadius: 14)
                    }
                }.frame(maxWidth: 1100, alignment: .leading)
                    .padding(.horizontal, geometry.size.width < 500 ? 18 : 28).padding(.top, 20).padding(.bottom, 24).frame(maxWidth: .infinity)
            }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .task { await model.refreshIdeas(force: false) }
            .sheet(isPresented: $showSettings) {
                NavigationStack {
                    ScrollView { VStack(spacing: 24) {
                        GoalReasoningSettingsView(model: model, language: language)
                        GoalDeliveryControls(model: model, language: language)
                    }.padding(24) }.background(TerminalTheme.background)
                        .guduuSheetBar(AuthCopy.interface("Goal settings", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("GoalViews.Done", language: language)) { showSettings = false }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                }
            }
            .sheet(item: $selectedGoal) { selected in
                NavigationStack {
                    ScrollView {
                        let idea = model.ideas.first { $0.id == selected.id } ?? selected
                        VStack(alignment: .leading, spacing: 24) {
                            Text(idea.goal?.title ?? "").font(.title2.weight(.semibold))
                            Text(HomeCopy.text(idea.goal?.statusLabel ?? "", language: language)).font(.subheadline).foregroundStyle(.secondary)
                            if let criteria = idea.goal?.completionCriteria, !criteria.isEmpty {
                                VStack(alignment: .leading, spacing: 8) {
                                    Text(AuthCopy.interface("Completion criteria", language: language)).font(.headline)
                                    Text(criteria).textSelection(.enabled)
                                }
                            }
                            milestoneList(idea)
                            GoalActionControls(model: model, idea: idea)
                            Button(AuthCopy.interface("GoalViews.Discuss", language: language)) { Task {
                                selectedGoal = nil
                                await model.openAI()
                                let value = (idea.goal?.title ?? "") + "\n\n" + idea.text
                                model.writeDraft(model.draft.isEmpty ? value : model.draft + "\n\n" + value)
                            } }.buttonStyle(TerminalActionStyle())
                            GuDuuDisclosure(AuthCopy.interface("Original idea", language: language)) { Text(idea.text).textSelection(.enabled).padding(.top, 12) }
                        }.padding(24)
                    }.background(TerminalTheme.background)
                        .guduuSheetBar(AuthCopy.interface("Goal details", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("GoalViews.Done", language: language)) { selectedGoal = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                        .sheet(item: $milestoneEditor) { editor in GoalMilestoneEditor(model: model, draft: editor, language: language) }
                        .guduuDialog(AuthCopy.interface("Does this step meet its completion criteria?", language: language),
                                            isPresented: Binding(get: { stepToConfirm != nil }, set: { if !$0 { stepToConfirm = nil } }), titleVisibility: .visible) {
                            if let pending = stepToConfirm {
                                Button(AuthCopy.interface("Confirm completion", language: language)) {
                                    stepToConfirm = nil
                                    Task {
                                        do { try await model.confirmManualGoalStep(pending.idea, step: pending.step); stepConfirmFailed = false }
                                        catch { stepConfirmFailed = true }
                                    }
                                }
                            }
                        } message: { Text(stepToConfirm?.step.criteria ?? stepToConfirm?.step.title ?? "") }
                        .guduuDialog(AuthCopy.interface("Action unconfirmed. State was refreshed without repeating the operation.", language: language), isPresented: $stepConfirmFailed) {
                            Button(AuthCopy.interface("GoalViews.Done", language: language)) { stepConfirmFailed = false }
                        }
                }
            }
            .sheet(isPresented: Binding(get: { selectedTask != nil }, set: { if !$0 { selectedTask = nil } })) {
                NavigationStack {
                    ScrollView { if let item = selectedTask { goalCard(item).padding(24) } }
                        .background(TerminalTheme.background)
                        .guduuSheetBar(AuthCopy.interface("Goal details", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("GoalViews.Done", language: language)) { selectedTask = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                }
            }
    }
    private var createGoalSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(AuthCopy.interface("Create a goal in chat", language: language)).font(.system(size: 17, weight: .semibold)).padding(.bottom, 8)
            ForEach(GoalConversationStarter.allCases) { starter in
                Button { Task { _ = await model.prepareGoalConversation(starter, language: language) } } label: {
                    HStack(spacing: 14) {
                        Image(systemName: starter.symbol).font(.system(size: 19)).foregroundStyle(.secondary).frame(width: 24)
                        Text(starter.title(language)).font(.system(size: 16)).frame(maxWidth: .infinity, alignment: .leading)
                        Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(.tertiary)
                    }.frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(model.busy || model.sendingBatch || model.attachmentBusy)
            }
        }.padding(.top, 12)
    }
    private func goalSection(completed: Bool) -> some View {
        let planned = model.ideas.filter {
            guard let goal = $0.goal else { return false }
            return (goal.currentStatus == "completed") == completed && (search.isEmpty || (goal.title + " " + $0.text).localizedCaseInsensitiveContains(search))
        }
        let tasks = visible.filter { (category($0) == "done") == completed }
        return VStack(alignment: .leading, spacing: 20) {
            HStack {
                Text(completed ? AuthCopy.interface("Completed", language: language) : AuthCopy.interface("Incomplete", language: language)).font(.system(size: 17, weight: .semibold))
                Text(String(planned.count + tasks.count)).font(.system(size: 13)).foregroundStyle(.secondary)
            }
            if planned.isEmpty && tasks.isEmpty {
                Text(completed ? AuthCopy.interface("Completed goals will stay here.", language: language) : AuthCopy.interface("No incomplete goals.", language: language)).font(.system(size: 14)).foregroundStyle(.secondary)
            }
            ForEach(planned) { idea in
                Button { selectedGoal = idea } label: { compactGoalRow(idea.goal!.title, completed: completed, paused: idea.goal?.currentStatus == "paused") }.buttonStyle(.plain)
            }
            // Key rows by their room/task, not position, so a reordered overview never
            // reuses another goal's row state.
            ForEach(Self.keyedTasks(tasks), id: \.key) { row in
                Button { selectedTask = row.item } label: { compactGoalRow(title(row.item), completed: completed) }.buttonStyle(.plain)
            }
        }.padding(.bottom, 16)
    }
    /// Stable, unique row keys from room and task id; position only breaks exact ties.
    static func keyedTasks(_ tasks: [NodeJSON]) -> [(key: String, item: NodeJSON)] {
        var seen: [String: Int] = [:]
        return tasks.enumerated().map { offset, item in
            let base = item["room_id"].text + "|" + item["id"].text
            guard base != "|" else { return ("offset:\(offset)", item) }
            let count = seen[base, default: 0]; seen[base] = count + 1
            return (count == 0 ? base : base + "#\(count)", item)
        }
    }
    private func compactGoalRow(_ title: String, completed: Bool, paused: Bool = false) -> some View {
        HStack(alignment: .center, spacing: 14) {
            Image(systemName: completed ? "checkmark.square.fill" : "square")
                .font(.system(size: 20)).foregroundStyle(completed ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.45))
                .frame(width: 24)
            Text(title).font(Dawn.active ? Dawn.reader : .system(size: 17, weight: .medium)).lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
            if paused { Text(AuthCopy.interface("GoalViews.Paused", language: language)).font(.caption).foregroundStyle(.secondary) }
            Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(.tertiary)
        }.frame(minHeight: 48).contentShape(Rectangle())
            .accessibilityValue(completed ? AuthCopy.interface("Completed", language: language) : AuthCopy.interface("Incomplete", language: language))
    }
    private func milestoneList(_ idea: HomeIdea) -> some View {
        let steps = idea.goal?.steps ?? []
        let done = steps.filter(\.completed).count
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(AuthCopy.interface("Milestones", language: language)).font(.system(size: 14, weight: .medium))
                Spacer()
                Text("\(done) / \(steps.count)").font(.system(size: 12)).foregroundStyle(.secondary)
                Button { milestoneEditor = GoalMilestoneEditorDraft(idea: idea, milestone: HomeGoalMilestone(id: UUID(), title: "", completed: false), isNew: true) } label: {
                    Label(AuthCopy.interface("GoalViews.Add", language: language), systemImage: "plus").font(.system(size: 13)).padding(.horizontal, 12).padding(.vertical, 8)
                        .background(TerminalTheme.accent.opacity(0.12), in: Capsule())
                }.buttonStyle(.plain).disabled(!model.canEditIdeas || steps.count >= 50).accessibilityLabel(AuthCopy.interface("Add milestone", language: language))
            }
            if !steps.isEmpty {
                let progressLabel = AuthCopy.interface("Milestone progress", language: language)
                if Dawn.active {
                    DawnRuler(fraction: Double(done) / Double(steps.count))
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(progressLabel)
                        .accessibilityValue("\(done) / \(steps.count)")
                } else {
                    ProgressView(value: Double(done), total: Double(steps.count)).progressViewStyle(GuDuuProgressStyle())
                        .accessibilityLabel(progressLabel)
                }
                ForEach(steps) { step in
                    HStack(alignment: .top, spacing: 10) {
                        // Completion is never a plain toggle: only a confirmable user-owned step opens
                        // the confirmation, AI-owned or blocked steps stay grey, done steps stay done.
                        let confirmable = HomeModel.canConfirmManually(step, in: idea.goal)
                        Button { stepToConfirm = (idea, step) } label: {
                            Image(systemName: step.completed ? "checkmark.circle.fill" : "circle").font(.system(size: 20)).frame(width: 44, height: 44)
                        }.buttonStyle(.plain).foregroundStyle(step.completed || confirmable ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.3))
                            .disabled(!model.canEditIdeas || !confirmable || model.controlBusy || model.ideasBusy)
                            .accessibilityLabel((step.completed ? AuthCopy.interface("Completed", language: language) + ": " : AuthCopy.interface("Complete: ", language: language)) + step.title)
                        Text(step.title).font(.system(size: 15)).strikethrough(step.completed).foregroundStyle(step.completed ? TerminalTheme.ink.opacity(0.5) : TerminalTheme.ink).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 12)
                        Button { milestoneEditor = GoalMilestoneEditorDraft(idea: idea, milestone: step, isNew: false) } label: { Image(systemName: "pencil").frame(width: 44, height: 44) }
                            .buttonStyle(.plain).disabled(!model.canEditIdeas).accessibilityLabel(AuthCopy.interface("Edit milestone: ", language: language) + step.title)
                    }
                }
            } else {
                Text(AuthCopy.interface("Break your goal into small steps, one at a time.", language: language)).font(.system(size: 13)).foregroundStyle(.secondary)
            }
        }.padding(16).dawnCard(legacyRadius: 14)
    }
    private func goalCard(_ item: NodeJSON) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: category(item) == "done" ? "checkmark.square" : "square")
                    .font(.system(size: 19)).foregroundStyle(TerminalTheme.ink.opacity(0.4))
                    .accessibilityLabel(AuthCopy.interface("Status indicator; manual completion unavailable", language: language))
                Text(title(item)).font(Dawn.active ? Dawn.reader : .system(size: 17, weight: .medium)).frame(maxWidth: .infinity, alignment: .leading)
                Text(status(item)).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            let detail = item["goal"].text.nonempty ?? item["excerpt"].text
            if !detail.isEmpty { Text(detail).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4).textSelection(.enabled).padding(.leading, 32) }
            if !item["room_id"].text.isEmpty {
                GuDuuDisclosure(AuthCopy.interface("Task details", language: language)) {
                    LiveTaskStatusCard(model: model, room: item["room_id"].text)
                        .id("task-overview:" + item["room_id"].text).padding(.top, 10)
                }.font(.system(size: 13)).tint(TerminalTheme.accent)
            }
            ForEach(item["files"].items.map(\.text), id: \.self) { file in Text(file).font(.footnote).textSelection(.enabled) }
            if !item["thread"].text.isEmpty {
                Button(AuthCopy.interface("Continue discussion", language: language)) { Task { await model.openAI(item["thread"].text) } }.buttonStyle(TerminalActionStyle())
            } else if let room = model.rooms[item["room_id"].text] {
                Button(AuthCopy.interface("GoalViews.Open conversation", language: language)) { model.openRoom(room.id) }.buttonStyle(TerminalActionStyle())
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

}
