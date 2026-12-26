// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// A projection of the same persisted goals used by the Goals screen.
struct GoalWorkbench: View {
    let model: HomeModel
    let openCompanion: () -> Void
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"

    private var goals: [HomeIdea] { model.ideas.filter { $0.goal != nil } }
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    HStack {
                        VStack(alignment: .leading) {
                            Text(model.aiName).font(.title2.bold())
                            Text(model.chatRunning ? AuthCopy.interface("inline.GoalWorkbench.Processing conversation", language: language) : AuthCopy.interface("inline.GoalWorkbench.Tasks and progress", language: language)).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button(AuthCopy.interface("inline.GoalWorkbench.Companion", language: language)) { dismiss(); openCompanion() }
                    }
                    if let error = model.ideasError { Text(HomeCopy.text(error, language: language)).foregroundStyle(TerminalTheme.error) }
                    if goals.isEmpty {
                        Text(AuthCopy.interface("inline.GoalWorkbench.No saved goals. A plan in a reply does not mean a task was created.", language: language))
                    }
                    ForEach(goals) { idea in
                        if let goal = idea.goal {
                            VStack(alignment: .leading, spacing: 12) {
                                HStack { Text(goal.title).font(.headline); Spacer(); Text(HomeCopy.text(goal.statusLabel, language: language)).font(.caption) }
                                let done = goal.steps.filter(\.completed).count
                                Text("\(done) / \(goal.steps.count) " + AuthCopy.interface("inline.GoalWorkbench.steps completed", language: language)).font(.caption).foregroundStyle(.secondary)
                                if !goal.steps.isEmpty { ProgressView(value: Double(done), total: Double(goal.steps.count)).progressViewStyle(GuDuuProgressStyle()) }
                                if let criteria = goal.completionCriteria, !criteria.isEmpty { Text(criteria).font(.subheadline) }
                                ForEach(goal.steps) { step in
                                    HStack(alignment: .top) {
                                        Image(systemName: step.completed ? "checkmark.circle.fill" : "circle")
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(step.title).strikethrough(step.completed)
                                            if let criteria = step.criteria, !criteria.isEmpty { Text(criteria).font(.caption).foregroundStyle(.secondary) }
                                            if let owner = step.owner, !owner.isEmpty { Text(owner == "user" ? AuthCopy.interface("inline.GoalWorkbench.Needs your action", language: language) : AuthCopy.interface("inline.GoalWorkbench.AI step", language: language)).font(.caption).foregroundStyle(.secondary) }
                                            if let evidence = step.evidence, !evidence.isEmpty { Text(evidence).font(.caption).foregroundStyle(.secondary) }
                                        }
                                    }
                                }
                                GoalActionControls(model: model, idea: idea)
                                if let blocker = goal.blocker, !blocker.isEmpty { Label(GoalStatusText.blocker(blocker, language: language), systemImage: "exclamationmark.circle").foregroundStyle(TerminalTheme.error) }
                                if let thread = goal.thread, !thread.isEmpty {
                                    Button(AuthCopy.interface("inline.GoalWorkbench.Open task conversation", language: language)) {
                                        Task { await model.openAI(thread); if model.ai["thread"].text == thread { dismiss() } }
                                    }.disabled(model.busy || model.sendingBatch || model.attachmentBusy)
                                }
                            }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                        }
                    }
                    Button(AuthCopy.interface("inline.GoalWorkbench.Open Goals", language: language)) { Task { await model.loadResource("Goals", force: false) }; dismiss() }
                }.padding(20)
            }.background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("inline.GoalWorkbench.Work progress", language: language)) {
                    Button(AuthCopy.interface("inline.GoalWorkbench.Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
                }
                .task {
                    while !Task.isCancelled {
                        await model.refreshAI(); await model.refreshIdeas()
                        do { try await Task.sleep(for: .seconds(30)) } catch { break }
                    }
                }
                .terminalRefreshable { await model.refreshIdeas() }
        }
    }
}
