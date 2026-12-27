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

struct PersonalIdeasPane: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var search = ""
    @State private var selectedIdea: HomeIdea?
    @State private var editingIdea: HomeIdea?
    @State private var deletingIdea: HomeIdea?
    @State private var deletingGoalIdea: HomeIdea?
    @State private var stage = "inbox"
    @State private var showAllStarters = false
    /// The Mac shows the list and the chosen idea side by side; elsewhere the idea opens in a sheet.
    @State private var split = Duet.desk
    @State private var chatUnavailable = false
    /// Runs once the detail sheet is gone, so its actions open on the page itself.
    @State private var afterDetail: (() -> Void)?
    private var searching: Bool { !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    /// Nothing has been read yet, so neither an empty list nor a count of zero is known.
    private var waiting: Bool { !model.ideasReady && model.ideas.isEmpty && model.ideasError == nil }
    private var failed: Bool { !model.ideasReady && model.ideas.isEmpty && model.ideasError != nil }
    var body: some View {
        let matches = HomeIdea.matching(model.ideas, stage: stage, query: search)
        let shown = matches.first { $0.id == selectedIdea?.id } ?? matches.first
        return GeometryReader { geometry in
            HStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: split ? 16 : 26) {
                    if !model.ideas.isEmpty || !search.isEmpty { searchField }
                    if !searching {
                        GuDuuSegmented(AuthCopy.interface("IdeaViews.Ideas", language: language), selection: $stage, options: [
                            ("inbox", stageLabel("inbox")), ("aside", stageLabel("aside")), ("converted", stageLabel("converted"))
                        ]).accessibilityIdentifier("ideas.stage")
                    }
                    syncStatus
                    if !matches.isEmpty {
                        LazyVStack(spacing: 0) {
                            ForEach(matches) { idea in
                                ideaRow(idea).modifier(DeskListRow(split: split, selected: split && idea.id == shown?.id))
                                if !split, idea.id != matches.last?.id { Divider().padding(.leading, 44).padding(.vertical, 14) }
                            }
                        }
                    } else if waiting {
                        TerminalLoading(AuthCopy.interface("Syncing ideas…", language: language))
                    } else if !failed { emptyState }
                    if stage == "inbox" && !searching && !waiting { starters }
                }.frame(maxWidth: 900, alignment: .leading).padding(.horizontal, split ? 14 : geometry.size.width < 500 ? 18 : 28)
                    .padding(.top, split ? 10 : pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity)
            }.frame(width: split ? Duet.listWidth : nil)
            if split { splitDetail(shown, in: matches).padding(.leading, 1) }
            }
                .background(TerminalTheme.background)
        }.onGeometryChange(for: Bool.self) { Duet.desk && $0.size.width >= 980 } action: { wide in
            if !wide { selectedIdea = nil }
            split = wide
        }.foregroundStyle(TerminalTheme.ink)
            .pageOptions { options }
            .task { await model.refreshIdeas(force: false) }
            .sheet(item: split ? .constant(nil) : $selectedIdea, onDismiss: { let action = afterDetail; afterDetail = nil; action?() }) { detail($0) }
            .sheet(item: $editingIdea) { idea in
                IdeaTextEditor(model: model, idea: idea, language: language) { editingIdea = nil }
            }
            .guduuDialog(AuthCopy.interface("Delete this idea?", language: language), isPresented: Binding(get: { deletingIdea != nil }, set: { if !$0 { deletingIdea = nil } })) {
                if let idea = deletingIdea {
                    Button(AuthCopy.interface("IdeaViews.Delete idea", language: language), role: .destructive) { Task { _ = await model.changeIdea(idea, delete: true) }; deletingIdea = nil }
                }
                Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { deletingIdea = nil }
            } message: { Text(AuthCopy.interface("This cannot be undone.", language: language)) }
            .modifier(IdeaGoalDeletionDialog(model: model, language: language, target: $deletingGoalIdea) {})
            .guduuDialog(AuthCopy.interface("Main AI is busy", language: language), isPresented: $chatUnavailable) {
                Button(AuthCopy.interface("OK", language: language)) { chatUnavailable = false }
            } message: { Text(AuthCopy.interface("It is still answering or sending. Try again when it finishes.", language: language)) }
    }
    private var options: some View {
        PageOptionsMenu(title: AuthCopy.interface("IdeaViews.Ideas", language: language), label: AuthCopy.interface("Idea options", language: language),
                        help: AuthCopy.interface("Keep a thought and explore its next step with GuDuu.", language: language) + "\n\n"
                            + AuthCopy.interface("Use the menu at the top right or a prompt below to explore an idea in chat.", language: language)) {
            Button { openConversation(AuthCopy.interface("I want to create an idea. Ask what I want to explore, help shape it, and save the concrete idea.", language: language)) } label: {
                Label(AuthCopy.interface("Create an idea in chat", language: language), systemImage: "plus")
            }
            Button { Task { await model.refreshIdeas() } } label: { Label(AuthCopy.interface("Sync ideas", language: language), systemImage: "arrow.clockwise") }.disabled(model.ideasBusy)
        }.accessibilityIdentifier("ideas.options")
    }
    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField(AuthCopy.interface("Search saved ideas", language: language), text: $search).font(Duet.ui(14))
                .accessibilityIdentifier("ideas.search")
            if !search.isEmpty {
                Button { search = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary).frame(width: 44, height: 44) }
                    .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("IdeaViews.Clear search", language: language))
            }
        }.padding(.leading, 13).frame(minHeight: 44).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
    private func stageTitle(_ key: String) -> String {
        switch key {
        case "aside": return AuthCopy.interface("Set aside", language: language)
        case "converted": return AuthCopy.interface("Converted", language: language)
        default: return AuthCopy.interface("Inbox", language: language)
        }
    }
    private func stageLabel(_ key: String) -> String {
        let count = model.ideas.filter { $0.state == key }.count
        return count == 0 ? stageTitle(key) : stageTitle(key) + " " + String(count)
    }
    @ViewBuilder private var emptyState: some View {
        if searching {
            emptyMessage("magnifyingglass", AuthCopy.interface("No matching ideas", language: language), AuthCopy.interface("Try another keyword. Your ideas are still here.", language: language))
        } else if stage == "aside" {
            emptyMessage("tray", AuthCopy.interface("No ideas set aside", language: language), AuthCopy.interface("Keep ideas for later here. Return them to your inbox whenever you are ready.", language: language))
        } else if stage == "converted" {
            emptyMessage("flag", AuthCopy.interface("No converted ideas yet", language: language), AuthCopy.interface("Converted ideas stay here, with a link to their goal.", language: language))
        } else {
            emptyMessage("lightbulb", AuthCopy.interface("An idea is worth keeping, even before it is ready.", language: language), AuthCopy.interface("Use the menu at the top right or a prompt below to explore an idea in chat.", language: language))
        }
    }
    private func emptyMessage(_ symbol: String, _ title: String, _ detail: String) -> some View {
        VStack(spacing: 10) {
            Image(systemName: symbol).font(.system(size: 28, weight: .light)).foregroundStyle(.secondary).accessibilityHidden(true)
            Text(title).font(Duet.ui(16).weight(.semibold))
            Text(detail).font(Duet.ui(14)).foregroundStyle(.secondary)
        }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 28).padding(.horizontal, 12)
    }
    @ViewBuilder private var syncStatus: some View {
        if let message = model.ideasError ?? model.ideasNotice {
            GuDuuNotice(text: HomeCopy.text(message, language: language), boxed: true) {
                Button(AuthCopy.interface("Retry sync", language: language)) { Task { await model.refreshIdeas() } }.disabled(model.ideasBusy)
            }
        }
    }
    private func ideaRow(_ idea: HomeIdea) -> some View {
        HStack(alignment: .top, spacing: 4) {
            Button { selectedIdea = idea } label: {
                HStack(alignment: .top, spacing: 12) {
                    Image(systemName: idea.goal == nil ? "lightbulb" : "flag").font(.system(size: 18)).foregroundStyle(TerminalTheme.accent)
                        .frame(width: 32, height: 28)
                    VStack(alignment: .leading, spacing: 6) {
                        let presentation = idea.listPresentation
                        Text(presentation.title).font(Duet.ui(17).weight(.medium)).lineLimit(split ? 1 : 2)
                        if !presentation.summary.isEmpty {
                            Text(presentation.summary).font(Duet.ui(14)).foregroundStyle(.secondary).lineSpacing(3).lineLimit(split ? 1 : 2)
                        }
                        Text(details(idea, showStage: searching)).font(Duet.ui(12)).foregroundStyle(.secondary)
                    }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityIdentifier("ideas.row")
            if !split {
            GuDuuMenu { ideaActions(idea) { $0() } } label: { Image(systemName: "ellipsis").frame(width: 44, height: 36).contentShape(Rectangle()) }
                .buttonStyle(.plain).foregroundStyle(.secondary)
                .accessibilityLabel(AuthCopy.interface("Idea options", language: language)).accessibilityIdentifier("ideas.row.options")
            }
        }.guduuContextMenu { ideaActions(idea) { $0() } }
    }
    /// When it was saved, plus what the reader cannot see otherwise: its list, goal progress or a pending sync.
    private func details(_ idea: HomeIdea, showStage: Bool) -> String {
        var parts = [idea.created.formatted(.relative(presentation: .named).locale(Locale(identifier: language)))]
        if showStage { parts.append(stageTitle(idea.state)) }
        if let goal = idea.goal {
            parts.append(HomeCopy.text(goal.statusLabel, language: language))
            if !goal.steps.isEmpty { parts.append("\(goal.steps.filter(\.completed).count)/\(goal.steps.count)") }
        }
        if idea.revision == nil { parts.append(AuthCopy.interface("Pending sync", language: language)) }
        return parts.joined(separator: " · ")
    }
    /// One set of actions for the row, its long press and the detail sheet. `run` lets the sheet close first.
    @ViewBuilder private func ideaActions(_ idea: HomeIdea, detail: Bool = false, run: @escaping (@escaping () -> Void) -> Void) -> some View {
        if !detail {
            Button { run { discuss(idea) } } label: { Label(AuthCopy.interface("Discuss with main AI", language: language), systemImage: "bubble.left.and.bubble.right") }
            if idea.goal != nil {
                Button { run { openGoal(idea) } } label: { Label(AuthCopy.interface("View goal", language: language), systemImage: "flag") }
            } else {
                Button { run { turnIntoGoal(idea) } } label: { Label(AuthCopy.interface("Turn into a goal", language: language), systemImage: "flag") }
            }
        }
        if idea.goal == nil {
            Button { run { model.ideasNotice = nil; editingIdea = idea } } label: { Label(AuthCopy.interface("Edit", language: language), systemImage: "pencil") }
                .disabled(!canChange(idea, "edit"))
            Button { run { Task { _ = await model.updateIdea(idea, stage: idea.state == "aside" ? "inbox" : "aside") } } } label: {
                Label(idea.state == "aside" ? AuthCopy.interface("Return to inbox", language: language) : AuthCopy.interface("Set aside", language: language), systemImage: idea.state == "aside" ? "tray.and.arrow.up" : "tray.and.arrow.down")
            }.disabled(!model.canEditIdeas || idea.revision == nil)
        }
        Button { UIPasteboard.general.string = idea.displayText } label: { Label(AuthCopy.interface("Copy", language: language), systemImage: "doc.on.doc") }
        if idea.goal == nil {
            Button(role: .destructive) { run { deletingIdea = idea } } label: { Label(AuthCopy.interface("IdeaViews.Delete idea", language: language), systemImage: "trash") }
                .disabled(!canChange(idea, "delete"))
        } else {
            Button(role: .destructive) { run { deletingGoalIdea = idea } } label: { Label(AuthCopy.interface("Delete idea and goal", language: language), systemImage: "trash") }
                .disabled(!model.canDeleteIdeaGoals)
        }
    }
    private func canChange(_ idea: HomeIdea, _ operation: String) -> Bool {
        model.canEditIdeas && idea.revision != nil && model.ideaOperations.contains(operation)
    }
    private func detail(_ selected: HomeIdea) -> some View {
        let idea = model.ideas.first { $0.id == selected.id } ?? selected
        let leave: (@escaping () -> Void) -> Void = { action in afterDetail = action; selectedIdea = nil }
        return NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(details(idea, showStage: idea.goal == nil)).font(Duet.ui(13)).foregroundStyle(.secondary)
                    Text(idea.displayText).font(Duet.ui(17)).lineSpacing(6).textSelection(.enabled)
                }.frame(maxWidth: .infinity, alignment: .leading).padding(24)
            }
                .background(TerminalTheme.background).guduuSheetBar(AuthCopy.interface("My idea", language: language)) {
                    GuDuuMenu { ideaActions(idea, detail: true, run: leave) } label: { Image(systemName: "ellipsis").frame(width: 44, height: 32).contentShape(Rectangle()) }
                        .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Idea options", language: language)).accessibilityIdentifier("idea.detail.options")
                } trailing: {
                    Button(AuthCopy.interface("IdeaViews.Done", language: language)) { selectedIdea = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    detailActions(idea, run: leave).padding(20).background(TerminalTheme.background)
                }
        }
    }

    private func detailActions(_ idea: HomeIdea, run: @escaping (@escaping () -> Void) -> Void) -> some View {
        HStack(spacing: 12) {
            if idea.goal != nil {
                Button { run { openGoal(idea) } } label: { Label(AuthCopy.interface("View goal", language: language), systemImage: "flag").frame(maxWidth: .infinity) }
                    .buttonStyle(TerminalActionStyle()).accessibilityIdentifier("idea.detail.goal")
            } else {
                Button { run { turnIntoGoal(idea) } } label: { Label(AuthCopy.interface("Turn into a goal", language: language), systemImage: "flag").frame(maxWidth: .infinity) }
                    .buttonStyle(TerminalActionStyle()).accessibilityIdentifier("idea.detail.convert")
            }
            Button { run { discuss(idea) } } label: { Label(AuthCopy.interface("FeedViews.Discuss", language: language), systemImage: "bubble.left.and.bubble.right").frame(maxWidth: .infinity) }
                .buttonStyle(TerminalActionStyle(primary: true)).accessibilityLabel(AuthCopy.interface("Discuss with main AI", language: language)).accessibilityIdentifier("idea.detail.discuss")
        }.lineLimit(1).minimumScaleFactor(0.8)
    }
    @ViewBuilder private func splitDetail(_ idea: HomeIdea?, in list: [HomeIdea]) -> some View {
        if let idea, let index = list.firstIndex(where: { $0.id == idea.id }) {
            let text = idea.listPresentation
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(details(idea, showStage: idea.goal == nil)).font(Duet.ui(13)).foregroundStyle(.secondary)
                    // A short first line is the idea's title; a single long paragraph reads as body text.
                    if text.summary.isEmpty || !idea.displayText.contains("\n") {
                        Text(idea.displayText).font(.system(size: 20)).lineSpacing(7).textSelection(.enabled)
                    } else {
                        Text(text.title).font(.title2.weight(.semibold)).textSelection(.enabled)
                        Text(idea.displayText.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: true).last.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } ?? "")
                            .font(.system(size: 20)).lineSpacing(7).textSelection(.enabled)
                    }
                }.frame(maxWidth: 820, alignment: .leading).padding(.horizontal, 44).padding(.top, 26).padding(.bottom, 32).frame(maxWidth: .infinity)
            }.id(idea.id)
                .pageDetail {
                    DeskPager(index: index, count: list.count) { selectedIdea = list[$0] } options: {
                        GuDuuMenu { ideaActions(idea) { $0() } } label: { Image(systemName: "ellipsis").frame(width: 40, height: 40).contentShape(Rectangle()) }
                            .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Idea options", language: language)).accessibilityIdentifier("idea.detail.options")
                    }
                }
                .safeAreaInset(edge: .bottom, spacing: 0) { DeskDetailBar { detailActions(idea) { $0() } } }
        } else { Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity).pageDetail { EmptyView() } }
    }

    /// Prepares an editable chat draft; nothing is sent. Says so when the chat cannot take it now.
    private func openConversation(_ prompt: String) {
        Task { if await !model.prepareConversationIntent(prompt) { chatUnavailable = true } }
    }
    private func discuss(_ idea: HomeIdea) {
        openConversation(AuthCopy.interface("I want to discuss this saved idea. Ask how I would like to change or develop it, then follow my answer.", language: language) + "\nID: " + idea.id.uuidString.lowercased() + "\n\n" + idea.text)
    }
    private func turnIntoGoal(_ idea: HomeIdea) {
        openConversation(AuthCopy.interface("I want to turn this saved idea into a goal. Clarify the outcome with me, propose ordered steps, and let me confirm before you create the goal.", language: language) + "\nID: " + idea.id.uuidString.lowercased() + "\n\n" + idea.text)
    }
    private func openGoal(_ idea: HomeIdea) {
        model.goalToOpen = idea.id
        Task { await model.loadResource("Goals", force: false) }
    }
    private var starters: some View {
        let all: [(icon: String, title: String, subtitle: String, prompt: String)] = [
            ("sparkle.magnifyingglass", AuthCopy.interface("Turn a story into a new idea", language: language), AuthCopy.interface("What caught your attention? Capture it and where it might help.", language: language), AuthCopy.interface("An idea I came across:\nIt made me think:\nSomething to try:", language: language)),
            ("square.stack.3d.up", AuthCopy.interface("Give a product idea some shape", language: language), AuthCopy.interface("Start with who it helps and the problem, before building a full plan.", language: language), AuthCopy.interface("Who I want to help:\nThe problem they face:\nMy first idea:", language: language)),
            ("arrow.triangle.branch", AuthCopy.interface("Find another way forward", language: language), AuthCopy.interface("Name the constraint and leave room for a different approach.", language: language), AuthCopy.interface("What is stuck:\nThe main constraint:\nA different approach:", language: language)),
            ("flask", AuthCopy.interface("Turn a big idea into a small experiment", language: language), AuthCopy.interface("Test the most important assumption with the smallest useful step.", language: language), AuthCopy.interface("My assumption:\nThe smallest test:\nWhat I want to learn:", language: language)),
            ("questionmark.bubble", AuthCopy.interface("Leave tomorrow a good question", language: language), AuthCopy.interface("You do not need the answer yet. Keep the question worth exploring.", language: language), AuthCopy.interface("A question I am considering:\nWhy it matters:\nThe next clue:", language: language)),
            ("point.3.connected.trianglepath.dotted", AuthCopy.interface("Connect a few scattered thoughts", language: language), AuthCopy.interface("Look for the connection between two thoughts. It may point somewhere new.", language: language), AuthCopy.interface("First thought:\nSecond thought:\nA possible connection:", language: language))
        ]
        return VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text(AuthCopy.interface("Starting points", language: language)).font(Duet.ui(17).weight(.semibold))
                Spacer()
                Button(showAllStarters ? AuthCopy.interface("Show less", language: language) : AuthCopy.interface("Show all", language: language)) { showAllStarters.toggle() }
                    .buttonStyle(.plain).font(Duet.ui(13)).foregroundStyle(TerminalTheme.accent).frame(minHeight: 44)
            }
            ForEach(all.prefix(showAllStarters ? all.count : 3), id: \.icon) { starter($0.icon, $0.title, $0.subtitle, $0.prompt) }
        }.padding(.top, 8)
    }
    private func starter(_ icon: String, _ title: String, _ subtitle: String, _ prompt: String) -> some View {
        Button { openConversation(title + "\n\n" + prompt) } label: {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: icon).font(.system(size: 18)).foregroundStyle(.secondary).frame(width: 32, height: 24)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(Duet.ui(16))
                    Text(subtitle).font(Duet.ui(13)).foregroundStyle(.secondary).lineSpacing(3)
                }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "arrow.up.right").font(Duet.ui(12)).foregroundStyle(.secondary).padding(.top, 6)
            }.contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}


struct IdeaGoalDeletionDialog: ViewModifier {
    let model: HomeModel
    let language: String
    @Binding var target: HomeIdea?
    let beforeDelete: () -> Void
    func body(content: Content) -> some View {
        content.guduuDialog(AuthCopy.interface("Delete this idea and its goal?", language: language), isPresented: Binding(get: { target != nil }, set: { if !$0 { target = nil } })) {
            if let idea = target {
                Button(AuthCopy.interface("Delete idea and goal", language: language), role: .destructive) {
                    beforeDelete(); target = nil
                    Task { _ = await model.deleteIdeaGoal(idea) }
                }.disabled(!model.canDeleteIdeaGoals)
            }
            Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { target = nil }
        } message: { Text(AuthCopy.interface("The idea and its goal, including progress and follow-ups, will be deleted. This cannot be undone. A goal that is still running cannot be deleted.", language: language)) }
    }
}

struct IdeaTextEditor: View {
    @Bindable var model: HomeModel
    let idea: HomeIdea
    let language: String
    let close: () -> Void
    @State private var text: String
    init(model: HomeModel, idea: HomeIdea, language: String, close: @escaping () -> Void) {
        self.model = model; self.idea = idea; self.language = language; self.close = close
        _text = State(initialValue: idea.text)
    }
    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                TextEditor(text: $text).font(.body).scrollContentBackground(.hidden).padding(8).frame(minHeight: 200)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12)).accessibilityIdentifier("idea.editor.text")
                Text("\(text.count) / 4000").font(.caption).foregroundStyle(.secondary)
                if let error = model.ideasNotice ?? model.ideasError { GuDuuNotice(HomeCopy.text(error, language: language)) }
            }.padding(24).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("IdeaViews.Edit idea", language: language)) {
                    Button(AuthCopy.interface("IdeaViews.Cancel", language: language), action: close).buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(model.ideasBusy)
                } trailing: {
                    Button(AuthCopy.interface("IdeaViews.Save", language: language)) { Task { if await model.changeIdea(idea, text: text) { close() } } }.buttonStyle(GuDuuBarButtonStyle(role: .primary))
                        .disabled(model.ideasBusy || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || text.count > 4000)
                }
        }.interactiveDismissDisabled(model.ideasBusy || text != idea.text)
    }
}
