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
            if failed { GuDuuNotice(AuthCopy.interface("Not saved. Close and reopen to check the latest version; your input remains here.", language: language)) }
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

/// Status wording shared by the Goals page and the work progress sheet.
enum GoalStatusText {
    static func label(_ goal: HomeIdeaGoal, language: String) -> String {
        if goal.awaitsConfirmation { return AuthCopy.interface("GoalViews.Awaiting confirmation", language: language) }
        if goal.needsUser { return AuthCopy.interface("inline.GoalWorkbench.Needs your action", language: language) }
        switch goal.currentStatus {
        case "active": return AuthCopy.interface("In progress", language: language)
        case "blocked": return AuthCopy.interface("Needs attention", language: language)
        case "paused": return AuthCopy.interface("GoalViews.Paused", language: language)
        case "completed": return AuthCopy.interface("Completed", language: language)
        default: return AuthCopy.interface("Not started", language: language)
        }
    }
    static func toggle(_ goal: HomeIdeaGoal, language: String) -> String {
        switch goal.currentStatus {
        case "active": return AuthCopy.interface("Pause goal", language: language)
        case "planned": return AuthCopy.interface("Start goal", language: language)
        default: return AuthCopy.interface("Resume goal", language: language)
        }
    }
    /// The node sends either a sentence or a bare code; a code is never shown as is.
    static func blocker(_ value: String, language: String) -> String {
        if value == "Gmail read authorization required" { return AuthCopy.interface("task.ChatTools.Gmail read authorization required", language: language) }
        let text = HomeCopy.text(value, language: language)
        guard text == value, value.range(of: "^[A-Z][A-Z0-9_]+$", options: .regularExpression) != nil else { return text }
        return AuthCopy.interface("A step is not available right now. Discuss it with Main AI to continue.", language: language)
    }
}

struct PersonalGoalsPane: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var search = ""
    @State private var completedList = false
    @State private var showAllStarters = false
    @State private var selectedGoal: HomeIdea?
    @State private var selectedTask: NodeJSON?
    @State private var deletingGoal: HomeIdea?
    @State private var showSettings = false
    /// The Mac shows the list and the chosen goal side by side; elsewhere the details open in a sheet.
    @State private var split = Duet.desk
    @State private var milestoneEditor: GoalMilestoneEditorDraft?
    @State private var stepToConfirm: (idea: HomeIdea, step: HomeGoalMilestone)?
    @State private var stepToReopen: (idea: HomeIdea, step: HomeGoalMilestone)?
    @State private var stepConfirmFailed = false
    @State private var rowActionFailed = false
    @State private var chatUnavailable = false
    /// Runs once a sheet is gone, so its actions open on the page itself.
    @State private var afterSheet: (() -> Void)?
    private var query: String { search.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var goals: [HomeIdea] { model.ideas.filter { $0.goal != nil } }
    private var tasks: [NodeJSON] { model.resource["task_overview"]["items"].items }
    private var hasAny: Bool { !goals.isEmpty || !tasks.isEmpty }
    /// Nothing has been read yet, so an empty list is not known to be empty.
    private var waiting: Bool {
        !hasAny && ((!model.ideasReady && model.ideasError == nil) || (model.resourceLoading && model.resource == .null))
    }
    private var problem: String? { model.ideasError ?? model.ideasNotice ?? model.resourceError }
    static func category(_ item: NodeJSON) -> String {
        switch item["status"].text.lowercased() {
        case "completed", "complete", "done", "succeeded", "delivered", "accepted": return "done"
        case "paused", "stopped", "blocked", "awaiting_confirmation", "waiting", "pending", "queued", "budget", "uncertain", "stop_unknown", "waiting_auth": return "waiting"
        case "running", "active", "in_progress", "preparing", "ready", "continuing", "stopping": return "active"
        default: return "other"
        }
    }
    private func title(_ item: NodeJSON) -> String {
        item["title"].text.nonempty ?? item["name"].text.nonempty ?? AuthCopy.interface("Untitled goal", language: language)
    }
    private func status(_ item: NodeJSON) -> String {
        switch item["status"].text.lowercased() {
        case "delivered": return AuthCopy.interface("Delivered", language: language)
        case "paused": return AuthCopy.interface("GoalViews.Paused", language: language)
        case "stopped": return AuthCopy.interface("Stopped", language: language)
        case "blocked", "budget", "uncertain", "stop_unknown", "waiting_auth": return AuthCopy.interface("Needs attention", language: language)
        case "awaiting_confirmation": return AuthCopy.interface("GoalViews.Awaiting confirmation", language: language)
        default:
            switch Self.category(item) {
            case "done": return AuthCopy.interface("Completed", language: language)
            case "active": return AuthCopy.interface("In progress", language: language)
            case "waiting": return AuthCopy.interface("Waiting", language: language)
            default: return AuthCopy.interface("Status unavailable", language: language)
            }
        }
    }
    private func shownGoals(_ completed: Bool) -> [HomeIdea] {
        goals.filter { query.isEmpty ? ($0.goal!.currentStatus == "completed") == completed : ($0.goal!.title + " " + $0.text).localizedCaseInsensitiveContains(query) }
    }
    private func shownTasks(_ completed: Bool) -> [NodeJSON] {
        tasks.filter { query.isEmpty ? (Self.category($0) == "done") == completed : [$0["title"].text, $0["goal"].text, $0["excerpt"].text].joined(separator: " ").localizedCaseInsensitiveContains(query) }
    }
    private func listLabel(_ completed: Bool) -> String {
        let name = completed ? AuthCopy.interface("Completed", language: language) : AuthCopy.interface("Incomplete", language: language)
        let count = goals.filter { ($0.goal!.currentStatus == "completed") == completed }.count + tasks.filter { (Self.category($0) == "done") == completed }.count
        return count == 0 ? name : name + " " + String(count)
    }
    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: split ? 16 : 26) {
                    if hasAny || !search.isEmpty { searchField }
                    if query.isEmpty {
                        GuDuuSegmented(AuthCopy.interface("GoalViews.Goals", language: language), selection: $completedList, options: [
                            (false, listLabel(false)), (true, listLabel(true))
                        ]).accessibilityIdentifier("goals.list")
                    }
                    if let problem {
                        GuDuuNotice(text: HomeCopy.text(problem, language: language), boxed: true) {
                            Button(AuthCopy.interface("Try again", language: language)) { refresh() }.disabled(model.resourceLoading || model.ideasBusy)
                        }
                    }
                    goalList
                    if !completedList && query.isEmpty && !waiting { createGoalSection }
                }.frame(maxWidth: 900, alignment: .leading)
                    .padding(.horizontal, split ? 14 : geometry.size.width < 500 ? 18 : 28).padding(.top, split ? 10 : pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity)
            }.frame(width: split ? Duet.listWidth : nil)
            if split { splitDetail.padding(.leading, 1) }
            }
        }.onGeometryChange(for: Bool.self) { Duet.desk && $0.size.width >= 980 } action: { wide in
            if !wide { selectedGoal = nil; selectedTask = nil }
            split = wide
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .onAppear { openRequestedGoal() }
            .task { await model.refreshIdeas(force: false); openRequestedGoal(); model.goalToOpen = nil }
            .pageOptions { options }
            .sheet(isPresented: $showSettings) { settings }
            .sheet(item: split ? .constant(nil) : $selectedGoal, onDismiss: runAfterSheet) { detail($0) }
            .sheet(isPresented: Binding(get: { !split && selectedTask != nil }, set: { if !$0 { selectedTask = nil } }), onDismiss: runAfterSheet) {
                NavigationStack {
                    ScrollView { if let item = selectedTask { taskDetail(item).padding(24) } }
                        .background(TerminalTheme.background)
                        .guduuSheetBar(AuthCopy.interface("Goal details", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("GoalViews.Done", language: language)) { selectedTask = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                }
            }
            .modifier(IdeaGoalDeletionDialog(model: model, language: language, target: $deletingGoal) {})
            .guduuDialog(AuthCopy.interface("Main AI is busy", language: language), isPresented: $chatUnavailable) {
                Button(AuthCopy.interface("OK", language: language)) { chatUnavailable = false }
            } message: { Text(AuthCopy.interface("It is still answering or sending. Try again when it finishes.", language: language)) }
            .guduuDialog(AuthCopy.interface("Action unconfirmed. State was refreshed without repeating the operation.", language: language), isPresented: $rowActionFailed) {
                Button(AuthCopy.interface("OK", language: language)) { rowActionFailed = false }
            }
    }
    // MARK: Mac list and detail

    private struct Entry: Identifiable { let id: String; var idea: HomeIdea?; var task: NodeJSON? }
    /// Everything in the list on the left, in its order.
    private var entries: [Entry] {
        shownGoals(completedList).map { Entry(id: $0.id.uuidString, idea: $0) }
            + Self.keyedTasks(shownTasks(completedList)).map { Entry(id: $0.key, task: $0.item) }
    }
    private var shownEntry: Entry? {
        let all = entries
        if let selectedGoal, let match = all.first(where: { $0.idea?.id == selectedGoal.id }) { return match }
        if let selectedTask, let match = all.first(where: { $0.task != nil && $0.task == selectedTask }) { return match }
        return all.first
    }
    private func select(_ entry: Entry) { selectedGoal = entry.idea; selectedTask = entry.task }

    @ViewBuilder private var splitDetail: some View {
        let all = entries
        if let entry = shownEntry, let index = all.firstIndex(where: { $0.id == entry.id }) {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    if let idea = entry.idea { goalContent(idea) }
                    else if let task = entry.task { taskDetail(task) }
                }.frame(maxWidth: 820, alignment: .leading).padding(.horizontal, 44).padding(.top, 26).padding(.bottom, 32).frame(maxWidth: .infinity)
            }.id(entry.id)
                .pageDetail {
                    DeskPager(index: index, count: all.count) { select(all[$0]) } options: {
                        if let idea = entry.idea {
                            GuDuuMenu { goalActions(idea) { $0() } } label: { Image(systemName: "ellipsis").frame(width: 40, height: 40).contentShape(Rectangle()) }
                                .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Goal options", language: language)).accessibilityIdentifier("goal.detail.options")
                        }
                    }
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    if let idea = entry.idea {
                        DeskDetailBar { discussButton(idea) { discuss(idea) } }
                    }
                }
                .modifier(stepDialogs)
        } else {
            emptyMessage("checklist", completedList ? AuthCopy.interface("Completed goals will stay here.", language: language) : AuthCopy.interface("No incomplete goals.", language: language))
                .frame(maxWidth: .infinity, maxHeight: .infinity).pageDetail { EmptyView() }
        }
    }
    private func discussButton(_ idea: HomeIdea, action: @escaping () -> Void) -> some View {
        Button(action: action) { Label(AuthCopy.interface("GoalViews.Discuss", language: language), systemImage: "bubble.left.and.bubble.right").frame(maxWidth: .infinity) }
            .buttonStyle(TerminalActionStyle(primary: idea.goal?.awaitsConfirmation != true)).accessibilityIdentifier("goal.detail.discuss")
    }
    private func runAfterSheet() { let action = afterSheet; afterSheet = nil; action?() }
    private func openRequestedGoal() {
        guard let id = model.goalToOpen, let idea = goals.first(where: { $0.id == id }) else { return }
        model.goalToOpen = nil
        selectedGoal = idea
    }
    private func refresh() { Task { await model.refreshIdeas(); await model.loadResource("Goals") } }
    private var options: some View {
        PageOptionsMenu(title: AuthCopy.interface("GoalViews.Goals", language: language), label: AuthCopy.interface("Goal options", language: language),
                        help: AuthCopy.interface("Turn intentions into visible progress.", language: language)) {
            Button { start(.other) } label: { Label(AuthCopy.interface("Create a goal in chat", language: language), systemImage: "plus") }
            Button { refresh() } label: { Label(AuthCopy.interface("GoalViews.Refresh", language: language), systemImage: "arrow.clockwise") }.disabled(model.resourceLoading || model.ideasBusy)
            Button { showSettings = true } label: { Label(AuthCopy.interface("Goal and follow-up settings", language: language), systemImage: "slider.horizontal.3") }
        }.accessibilityIdentifier("goals.options")
    }
    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField(AuthCopy.interface("Search goals", language: language), text: $search).font(Duet.ui(14)).accessibilityIdentifier("goals.search")
            if !search.isEmpty {
                Button { search = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary).frame(width: 44, height: 44) }
                    .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("IdeaViews.Clear search", language: language))
            }
        }.padding(.leading, 13).frame(minHeight: 44).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
    @ViewBuilder private var goalList: some View {
        let planned = shownGoals(completedList), rows = Self.keyedTasks(shownTasks(completedList))
        if !planned.isEmpty || !rows.isEmpty {
            LazyVStack(spacing: 0) {
                ForEach(planned) { idea in
                    goalRow(idea).modifier(DeskListRow(split: split, selected: split && shownEntry?.idea?.id == idea.id))
                    if !split, idea.id != planned.last?.id || !rows.isEmpty { Divider().padding(.leading, 44).padding(.vertical, 14) }
                }
                // Key rows by their room/task, not position, so a reordered overview never
                // reuses another goal's row state.
                ForEach(rows, id: \.key) { row in
                    Button { selectedGoal = nil; selectedTask = row.item } label: {
                        rowBody(symbol: Self.category(row.item) == "done" ? "checkmark.circle.fill" : "person.2", title: title(row.item), status: status(row.item), next: nil)
                    }.buttonStyle(.plain).modifier(DeskListRow(split: split, selected: split && shownEntry?.id == row.key))
                    if !split, row.key != rows.last?.key { Divider().padding(.leading, 44).padding(.vertical, 14) }
                }
            }
        } else if waiting {
            if DuetSkeleton.enabled { DuetSkeleton(layout: .cards, label: AuthCopy.interface("Loading goals…", language: language)) }
            else { TerminalLoading(AuthCopy.interface("Loading goals…", language: language)) }
        } else if !query.isEmpty {
            emptyMessage("magnifyingglass", AuthCopy.interface("No matching goals", language: language))
        } else if problem == nil || hasAny {
            if completedList { emptyMessage("checkmark.circle", AuthCopy.interface("Completed goals will stay here.", language: language)) }
            else { emptyMessage("flag", AuthCopy.interface("No incomplete goals.", language: language)) }
        }
    }
    private func emptyMessage(_ symbol: String, _ title: String) -> some View {
        VStack(spacing: 10) {
            Image(systemName: symbol).font(.system(size: 28, weight: .light)).foregroundStyle(.secondary).accessibilityHidden(true)
            Text(title).font(Duet.ui(16).weight(.semibold))
        }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 28).padding(.horizontal, 12)
    }
    private func progress(_ goal: HomeIdeaGoal) -> String {
        goal.steps.isEmpty ? "" : " · \(goal.steps.filter(\.completed).count)/\(goal.steps.count)"
    }
    private func goalRow(_ idea: HomeIdea) -> some View {
        let goal = idea.goal!
        let symbol = ["completed": "checkmark.circle.fill", "blocked": "exclamationmark.circle", "paused": "pause.circle"][goal.currentStatus] ?? "flag"
        let blocked = goal.currentStatus == "blocked"
        let next: String? = if blocked, let blocker = goal.blocker?.nonempty { GoalStatusText.blocker(blocker, language: language) }
            else if goal.currentStatus != "completed", let step = goal.nextStep { AuthCopy.interface("Next step: ", language: language) + step.title }
            else { nil }
        return HStack(alignment: .top, spacing: 4) {
            Button { selectedTask = nil; selectedGoal = idea } label: {
                rowBody(symbol: symbol, title: goal.title, status: GoalStatusText.label(goal, language: language) + progress(goal), next: next,
                        emphasis: blocked ? TerminalTheme.error : goal.needsUser || goal.awaitsConfirmation ? TerminalTheme.accent : nil)
            }.buttonStyle(.plain).accessibilityIdentifier("goals.row")
            if !split {
            GuDuuMenu { goalActions(idea) { $0() } } label: { Image(systemName: "ellipsis").frame(width: 44, height: 36).contentShape(Rectangle()) }
                .buttonStyle(.plain).foregroundStyle(.secondary)
                .accessibilityLabel(AuthCopy.interface("Goal options", language: language)).accessibilityIdentifier("goals.row.options")
            }
        }.guduuContextMenu { goalActions(idea) { $0() } }
    }
    private func rowBody(symbol: String, title: String, status: String, next: String?, emphasis: Color? = nil) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: symbol).font(.system(size: 18)).foregroundStyle(emphasis ?? TerminalTheme.accent).frame(width: 32, height: 28)
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(Duet.ui(17).weight(.medium)).lineLimit(split ? 1 : 2)
                Text(status).font(Duet.ui(13)).foregroundStyle(emphasis ?? .secondary)
                if let next { Text(next).font(Duet.ui(14)).foregroundStyle(.secondary).lineLimit(split ? 1 : 2) }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
        }.contentShape(Rectangle())
    }
    /// The same actions for the row, its long press and the detail sheet. `run` lets the sheet close first.
    @ViewBuilder private func goalActions(_ idea: HomeIdea, detail: Bool = false, run: @escaping (@escaping () -> Void) -> Void) -> some View {
        if !detail, let goal = idea.goal {
            Button { run { discuss(idea) } } label: { Label(AuthCopy.interface("GoalViews.Discuss", language: language), systemImage: "bubble.left.and.bubble.right") }
            if goal.currentStatus != "completed" {
                Button { Task {
                    do { try await model.setGoalState(idea, status: goal.currentStatus == "active" ? "paused" : "active") } catch { rowActionFailed = true }
                } } label: { Label(GoalStatusText.toggle(goal, language: language), systemImage: goal.currentStatus == "active" ? "pause" : "play") }
                    .disabled(!model.canEditIdeas || model.controlBusy)
            }
        }
        Button(role: .destructive) { run { deletingGoal = idea } } label: { Label(AuthCopy.interface("Delete idea and goal", language: language), systemImage: "trash") }
            .disabled(!model.canDeleteIdeaGoals)
    }
    /// Prepares an editable draft in the goal's own conversation; nothing is sent.
    private func discuss(_ idea: HomeIdea) {
        let prompt = AuthCopy.interface("I want to discuss this goal and what to do next.", language: language) + "\nID: " + idea.id.uuidString.lowercased() + "\n\n" + (idea.goal?.title ?? "")
        Task { if await !model.prepareConversationIntent(prompt, thread: idea.goal?.thread) { chatUnavailable = true } }
    }
    private func start(_ starter: GoalConversationStarter) {
        Task { if await !model.prepareGoalConversation(starter, language: language) { chatUnavailable = true } }
    }
    private func openThread(_ thread: String) {
        guard !model.busy, !model.sendingBatch, !model.attachmentBusy else { chatUnavailable = true; return }
        Task { await model.openAI(thread) }
    }
    private var createGoalSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(AuthCopy.interface("Create a goal in chat", language: language)).font(Duet.ui(17).weight(.semibold))
                Spacer()
                Button(showAllStarters ? AuthCopy.interface("Show less", language: language) : AuthCopy.interface("Show all", language: language)) { showAllStarters.toggle() }
                    .buttonStyle(.plain).font(Duet.ui(13)).foregroundStyle(TerminalTheme.accent).frame(minHeight: 44)
            }
            ForEach(GoalConversationStarter.allCases.prefix(showAllStarters ? GoalConversationStarter.allCases.count : 3)) { starter in
                Button { start(starter) } label: {
                    HStack(spacing: 12) {
                        Image(systemName: starter.symbol).font(.system(size: 18)).foregroundStyle(.secondary).frame(width: 32)
                        Text(starter.title(language)).font(Duet.ui(16)).frame(maxWidth: .infinity, alignment: .leading)
                        Image(systemName: "arrow.up.right").font(Duet.ui(12)).foregroundStyle(.secondary)
                    }.frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
        }.padding(.top, 8)
    }
    private var settings: some View {
        NavigationStack {
            ScrollView { VStack(spacing: 24) {
                if model.ai["goal_reasoning"] == .null && model.ai["goal_delivery"] == .null {
                    emptyMessage("slider.horizontal.3", AuthCopy.interface("Goal settings are not available right now.", language: language))
                }
                GoalReasoningSettingsView(model: model, language: language)
                GoalDeliveryControls(model: model, language: language)
            }.padding(24) }.background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Goal settings", language: language)) { EmptyView() } trailing: {
                    Button(AuthCopy.interface("GoalViews.Done", language: language)) { showSettings = false }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                }
        }
    }
    private func detail(_ selected: HomeIdea) -> some View {
        let idea = model.ideas.first { $0.id == selected.id } ?? selected
        let leave: (@escaping () -> Void) -> Void = { action in afterSheet = action; selectedGoal = nil }
        return NavigationStack {
            ScrollView {
                goalContent(idea).padding(24)
            }.background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Goal details", language: language)) {
                    GuDuuMenu { goalActions(idea, detail: true, run: leave) } label: { Image(systemName: "ellipsis").frame(width: 44, height: 32).contentShape(Rectangle()) }
                        .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Goal options", language: language)).accessibilityIdentifier("goal.detail.options")
                } trailing: {
                    Button(AuthCopy.interface("GoalViews.Done", language: language)) { selectedGoal = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    discussButton(idea) { leave { discuss(idea) } }.padding(20).background(TerminalTheme.background)
                }
                .modifier(stepDialogs)
        }
    }
    @ViewBuilder private func goalContent(_ idea: HomeIdea) -> some View {
        if let goal = idea.goal {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(goal.title).font(.title2.weight(.semibold))
                    Text(GoalStatusText.label(goal, language: language) + progress(goal)).font(.subheadline)
                        .foregroundStyle(goal.currentStatus == "blocked" ? AnyShapeStyle(TerminalTheme.error) : AnyShapeStyle(.secondary))
                }
                if goal.currentStatus != "completed", let blocker = goal.blocker?.nonempty {
                    Label(GoalStatusText.blocker(blocker, language: language), systemImage: "exclamationmark.circle").font(Duet.ui(15)).foregroundStyle(TerminalTheme.error)
                }
                if let criteria = goal.completionCriteria?.nonempty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(AuthCopy.interface("Completion criteria", language: language)).font(Duet.ui(13)).foregroundStyle(.secondary)
                        Text(criteria).textSelection(.enabled)
                    }
                }
                milestoneList(idea)
                GoalActionControls(model: model, idea: idea, showsUserSteps: false)
                GuDuuDisclosure(AuthCopy.interface("Original idea", language: language)) { Text(idea.displayText).textSelection(.enabled).padding(.top, 12) }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
    }
    /// Step editing and confirmation, for the sheet and for the Mac's detail column.
    private var stepDialogs: some ViewModifier {
        StepDialogs(model: model, language: language, editor: $milestoneEditor, confirm: $stepToConfirm, reopen: $stepToReopen,
                    failed: $stepConfirmFailed, change: changeStep)
    }
    private func changeStep(_ action: @escaping @MainActor () async throws -> Void) {
        Task { do { try await action(); stepConfirmFailed = false } catch { stepConfirmFailed = true } }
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
    private func milestoneList(_ idea: HomeIdea) -> some View {
        let steps = idea.goal?.steps ?? []
        let done = steps.filter(\.completed).count
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(AuthCopy.interface("Milestones", language: language)).font(Duet.ui(14).weight(.medium))
                Spacer()
                Text("\(done) / \(steps.count)").font(Duet.ui(12)).foregroundStyle(.secondary)
                if idea.goal?.currentStatus != "completed" { Button { milestoneEditor = GoalMilestoneEditorDraft(idea: idea, milestone: HomeGoalMilestone(id: UUID(), title: "", completed: false), isNew: true) } label: {
                    Label(AuthCopy.interface("GoalViews.Add", language: language), systemImage: "plus").font(Duet.ui(13)).padding(.horizontal, 12).padding(.vertical, 8)
                        .background(TerminalTheme.accent.opacity(0.12), in: Capsule())
                }.buttonStyle(.plain).disabled(!model.canEditIdeas || steps.count >= 50).accessibilityLabel(AuthCopy.interface("Add milestone", language: language)) }
            }
            if !steps.isEmpty {
                let progressLabel = AuthCopy.interface("Milestone progress", language: language)
                if Duet.desk { EmptyView() } else if Dawn.active {
                    DawnRuler(fraction: Double(done) / Double(steps.count))
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(progressLabel)
                        .accessibilityValue("\(done) / \(steps.count)")
                } else {
                    ProgressView(value: Double(done), total: Double(steps.count)).progressViewStyle(GuDuuProgressStyle())
                        .accessibilityLabel(progressLabel)
                }
                ForEach(steps) { step in
                    HStack(alignment: .top, spacing: Duet.desk ? 4 : 10) {
                        // Completion is never a plain toggle: only a confirmable user-owned step opens
                        // the confirmation, AI-owned or blocked steps stay grey, done steps stay done.
                        // A wrongly reported step can be reopened, also only after a confirmation.
                        let confirmable = HomeModel.canConfirmManually(step, in: idea.goal)
                        let reopenable = HomeModel.canReopenManually(step, in: idea.goal)
                        Button { if step.completed { stepToReopen = (idea, step) } else { stepToConfirm = (idea, step) } } label: {
                            Image(systemName: step.completed ? "checkmark.circle.fill" : "circle").font(.system(size: 20)).frame(width: 44, height: 44)
                        }.buttonStyle(.plain).foregroundStyle(step.completed || confirmable ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.3))
                            .disabled(!model.canEditIdeas || !(confirmable || reopenable) || model.controlBusy || model.ideasBusy)
                            .accessibilityLabel((step.completed ? (reopenable ? AuthCopy.interface("Reopen step", language: language) : AuthCopy.interface("Completed", language: language)) + ": " : AuthCopy.interface("Complete: ", language: language)) + step.title)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(step.title).font(Duet.ui(15)).strikethrough(step.completed).foregroundStyle(step.completed ? TerminalTheme.ink.opacity(0.5) : TerminalTheme.ink)
                            if let note = step.completed ? step.evidence?.nonempty : step.criteria?.nonempty {
                                Text(note).font(Duet.ui(13)).foregroundStyle(.secondary)
                            }
                            if !step.completed, let owner = step.owner?.nonempty {
                                Text(owner == "user" ? AuthCopy.interface("inline.GoalWorkbench.Needs your action", language: language) : AuthCopy.interface("inline.GoalWorkbench.AI step", language: language))
                                    .font(Duet.ui(12)).foregroundStyle(confirmable ? AnyShapeStyle(TerminalTheme.accent) : AnyShapeStyle(.secondary))
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 12)
                        if !step.completed {
                        Button { milestoneEditor = GoalMilestoneEditorDraft(idea: idea, milestone: step, isNew: false) } label: { Image(systemName: "pencil").frame(width: 44, height: 44) }
                            .buttonStyle(.plain).disabled(!model.canEditIdeas).accessibilityLabel(AuthCopy.interface("Edit milestone: ", language: language) + step.title)
                        }
                    }
                    // A line joins the steps on the Mac, where they are not inside a card.
                    .background(alignment: .topLeading) {
                        if Duet.desk && step.id != steps.last?.id {
                            Rectangle().fill(TerminalTheme.border).frame(width: 1.5).padding(.leading, 21).padding(.top, 36).padding(.bottom, -20)
                        }
                    }
                }
            } else {
                Text(AuthCopy.interface("Break your goal into small steps, one at a time.", language: language)).font(Duet.ui(13)).foregroundStyle(.secondary)
            }
        }.modifier(DeskOpenCard())
    }
    private func taskDetail(_ item: NodeJSON) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 8) {
                Text(title(item)).font(.title2.weight(.semibold))
                Text(status(item)).font(.subheadline).foregroundStyle(.secondary)
            }
            let detail = item["goal"].text.nonempty ?? item["excerpt"].text
            if !detail.isEmpty { Text(detail).font(Duet.ui(16)).lineSpacing(4).textSelection(.enabled) }
            if !item["room_id"].text.isEmpty {
                GuDuuDisclosure(AuthCopy.interface("Task details", language: language)) {
                    LiveTaskStatusCard(model: model, room: item["room_id"].text)
                        .id("task-overview:" + item["room_id"].text).padding(.top, 10)
                }.font(Duet.ui(13)).tint(TerminalTheme.accent)
            }
            ForEach(item["files"].items.map(\.text), id: \.self) { file in Label(file, systemImage: "doc").font(.footnote).textSelection(.enabled) }
            if let thread = item["thread"].text.nonempty {
                Button(AuthCopy.interface("Continue discussion", language: language)) { afterSheet = { openThread(thread) }; selectedTask = nil }.buttonStyle(TerminalActionStyle(primary: true))
            } else if let room = model.rooms[item["room_id"].text] {
                Button(AuthCopy.interface("GoalViews.Open conversation", language: language)) { afterSheet = { model.openRoom(room.id) }; selectedTask = nil }.buttonStyle(TerminalActionStyle(primary: true))
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct StepDialogs: ViewModifier {
    let model: HomeModel
    let language: String
    @Binding var editor: GoalMilestoneEditorDraft?
    @Binding var confirm: (idea: HomeIdea, step: HomeGoalMilestone)?
    @Binding var reopen: (idea: HomeIdea, step: HomeGoalMilestone)?
    @Binding var failed: Bool
    let change: (@escaping @MainActor () async throws -> Void) -> Void
    func body(content: Content) -> some View {
        content
                .sheet(item: $editor) { draft in GoalMilestoneEditor(model: model, draft: draft, language: language) }
                .guduuDialog(AuthCopy.interface("Does this step meet its completion criteria?", language: language),
                             isPresented: Binding(get: { confirm != nil }, set: { if !$0 { confirm = nil } }), titleVisibility: .visible) {
                    if let pending = confirm {
                        Button(AuthCopy.interface("Confirm completion", language: language)) {
                            confirm = nil
                            change { try await model.confirmManualGoalStep(pending.idea, step: pending.step) }
                        }
                    }
                    Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { confirm = nil }
                } message: { Text(confirm?.step.criteria ?? confirm?.step.title ?? "") }
                .guduuDialog(AuthCopy.interface("Reopen this step?", language: language),
                             isPresented: Binding(get: { reopen != nil }, set: { if !$0 { reopen = nil } }), titleVisibility: .visible) {
                    if let pending = reopen {
                        Button(AuthCopy.interface("Reopen step", language: language)) {
                            reopen = nil
                            change { try await model.reopenManualGoalStep(pending.idea, step: pending.step) }
                        }
                    }
                    Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { reopen = nil }
                } message: { Text(AuthCopy.interface("The step goes back to unfinished. A completed goal returns to in progress.", language: language)) }
                .guduuDialog(AuthCopy.interface("Action unconfirmed. State was refreshed without repeating the operation.", language: language), isPresented: $failed) {
                    Button(AuthCopy.interface("OK", language: language)) { failed = false }
                }
    }
}
