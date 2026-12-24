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
    @State private var deletingGoalFromDetail: HomeIdea?
    @State private var stage = "inbox"
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var matches: [HomeIdea] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        return model.ideas.filter { $0.state == stage && (query.isEmpty || $0.text.localizedCaseInsensitiveContains(query)) }
    }
    private var emptyTitle: String {
        if !search.isEmpty { return AuthCopy.interface("No matching ideas", language: language) }
        if stage == "aside" { return AuthCopy.interface("No ideas set aside", language: language) }
        if stage == "converted" { return AuthCopy.interface("No converted ideas yet", language: language) }
        return AuthCopy.interface("An idea is worth keeping, even before it is ready.", language: language)
    }
    private var emptyDetail: String {
        if !search.isEmpty { return AuthCopy.interface("Try another keyword. Your ideas are still here.", language: language) }
        if stage == "aside" { return AuthCopy.interface("Keep ideas for later here. Return them to your inbox whenever you are ready.", language: language) }
        if stage == "converted" { return AuthCopy.interface("Converted ideas stay here, with a link to their goal.", language: language) }
        return AuthCopy.interface("Use the plus button or a prompt below to explore an idea in chat.", language: language)
    }
    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    HStack(alignment: .top) {
                        PersonalSectionHeader(path: "ideas", title: AuthCopy.interface("IdeaViews.Ideas", language: language), subtitle: AuthCopy.interface("Keep a thought and explore its next step with GuDuu.", language: language))
                        Spacer()
                        Button { openConversation(AuthCopy.interface("I want to create an idea. Ask what I want to explore, help shape it, and save the concrete idea.", language: language)) } label: {
                            Image(systemName: "plus").frame(width: 44, height: 44)
                        }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Create an idea in chat", language: language))
                    }
                    HStack(spacing: 10) {
                        Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                        TextField(AuthCopy.interface("Search saved ideas", language: language), text: $search).font(.system(size: 14))
                            .accessibilityIdentifier("ideas.search")
                        if !search.isEmpty { Button { search = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }.accessibilityLabel(AuthCopy.interface("IdeaViews.Clear search", language: language)) }
                    }.padding(13).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    HStack(spacing: 8) {
                        stageButton("inbox", AuthCopy.interface("Inbox", language: language))
                        stageButton("aside", AuthCopy.interface("Set aside", language: language))
                        stageButton("converted", AuthCopy.interface("Converted", language: language))
                        Spacer()
                        Button { Task { await model.refreshIdeas() } } label: { Image(systemName: "arrow.clockwise").frame(width: 40, height: 40) }.disabled(model.ideasBusy).accessibilityLabel(AuthCopy.interface("Sync ideas", language: language))
                    }
                    syncStatus
                    VStack(alignment: .leading, spacing: 16) {
                        HStack {
                            Text(AuthCopy.interface("My ideas", language: language)).font(.system(size: 18, weight: .semibold))
                            Text(String(matches.count)).font(.system(size: 12, design: .monospaced)).foregroundStyle(.secondary)
                            Spacer()
                            Label(model.ideas.contains { $0.revision == nil } ? AuthCopy.interface("Pending sync", language: language) : AuthCopy.interface("Account sync", language: language), systemImage: "lock").font(.system(size: 11)).foregroundStyle(.secondary)
                        }
                        if matches.isEmpty {
                            VStack(alignment: .leading, spacing: 10) {
                                Text(emptyTitle).font(.system(size: 17, weight: .medium))
                                Text(emptyDetail).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4)
                            }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                                .background(TerminalTheme.accent.opacity(0.04), in: RoundedRectangle(cornerRadius: 14))
                        } else {
                            LazyVStack(spacing: 0) {
                                ForEach(matches) { idea in
                                    ideaRow(idea)
                                    Divider().padding(.leading, 44).padding(.vertical, 18)
                                }
                            }
                        }
                    }
                    if stage == "inbox" && search.isEmpty {
                        VStack(alignment: .leading, spacing: 20) {
                            HStack { Text(AuthCopy.interface("Starting points", language: language)).font(.system(size: 18, weight: .semibold)); Spacer(); Text(AuthCopy.interface("Writing prompts", language: language)).font(.system(size: 11)).foregroundStyle(.secondary) }
                            starter("sparkle.magnifyingglass", AuthCopy.interface("Turn a story into a new idea", language: language), AuthCopy.interface("What caught your attention? Capture it and where it might help.", language: language), AuthCopy.interface("An idea I came across:\nIt made me think:\nSomething to try:", language: language))
                            starter("square.stack.3d.up", AuthCopy.interface("Give a product idea some shape", language: language), AuthCopy.interface("Start with who it helps and the problem, before building a full plan.", language: language), AuthCopy.interface("Who I want to help:\nThe problem they face:\nMy first idea:", language: language))
                            starter("arrow.triangle.branch", AuthCopy.interface("Find another way forward", language: language), AuthCopy.interface("Name the constraint and leave room for a different approach.", language: language), AuthCopy.interface("What is stuck:\nThe main constraint:\nA different approach:", language: language))
                        }
                        VStack(alignment: .leading, spacing: 22) {
                            Text(AuthCopy.interface("Make it practical", language: language)).font(.system(size: 18, weight: .semibold))
                            starter("flask", AuthCopy.interface("Turn a big idea into a small experiment", language: language), AuthCopy.interface("Test the most important assumption with the smallest useful step.", language: language), AuthCopy.interface("My assumption:\nThe smallest test:\nWhat I want to learn:", language: language))
                            starter("questionmark.bubble", AuthCopy.interface("Leave tomorrow a good question", language: language), AuthCopy.interface("You do not need the answer yet. Keep the question worth exploring.", language: language), AuthCopy.interface("A question I am considering:\nWhy it matters:\nThe next clue:", language: language))
                            starter("point.3.connected.trianglepath.dotted", AuthCopy.interface("Connect a few scattered thoughts", language: language), AuthCopy.interface("Look for the connection between two thoughts. It may point somewhere new.", language: language), AuthCopy.interface("First thought:\nSecond thought:\nA possible connection:", language: language))
                        }
                    }
                }.frame(maxWidth: 900, alignment: .leading).padding(.horizontal, geometry.size.width < 500 ? 18 : 28)
                    .padding(.top, 20).padding(.bottom, 24).frame(maxWidth: .infinity)
            }
                .background(TerminalTheme.background)
        }.foregroundStyle(TerminalTheme.ink)
            .task { await model.refreshIdeas(force: false) }
            .sheet(item: $selectedIdea) { idea in
                NavigationStack {
                    ScrollView {
                        Text(idea.displayText).font(.system(size: 17)).lineSpacing(6)
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(24)
                    }
                        .guduuContextMenu { Button(AuthCopy.interface("Copy", language: language), systemImage: "doc.on.doc") { UIPasteboard.general.string = idea.displayText } }
                        .background(TerminalTheme.background).guduuSheetBar(AuthCopy.interface("My idea", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("IdeaViews.Done", language: language)) { selectedIdea = nil }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                        .safeAreaInset(edge: .bottom, spacing: 0) {
                            HStack {
                                if idea.goal != nil {
                                    deleteGoalButton(idea) { deletingGoalFromDetail = idea }
                                        .accessibilityIdentifier("idea.detail.deleteGoal")
                                }
                                Spacer()
                                Button {
                                    selectedIdea = nil
                                    discuss(idea)
                                } label: { Label(AuthCopy.interface("Discuss with main AI", language: language), systemImage: "bubble.left.and.bubble.right") }
                                    .buttonStyle(TerminalActionStyle(primary: true))
                                    .accessibilityIdentifier("idea.detail.discuss")
                            }.padding(20).background(TerminalTheme.background)
                        }
                        .modifier(deleteGoalDialog($deletingGoalFromDetail) { selectedIdea = nil })
                }
            }
            .sheet(item: $editingIdea) { idea in
                IdeaTextEditor(model: model, idea: idea, language: language) { editingIdea = nil }
            }
            .guduuDialog(AuthCopy.interface("Delete this idea?", language: language), isPresented: Binding(get: { deletingIdea != nil }, set: { if !$0 { deletingIdea = nil } })) {
                if let idea = deletingIdea {
                    Button(AuthCopy.interface("IdeaViews.Delete idea", language: language), role: .destructive) { Task { _ = await model.changeIdea(idea, delete: true) }; deletingIdea = nil }
                }
                Button(AuthCopy.interface("IdeaViews.Cancel", language: language), role: .cancel) { deletingIdea = nil }
            } message: { Text(AuthCopy.interface("Deletion cannot be undone. Ideas linked to goals cannot be deleted here.", language: language)) }
            .modifier(deleteGoalDialog($deletingGoalIdea) {})
    }
    /// Destructive confirmation for removing a converted idea and its goal; the same dialog
    /// style as "Delete idea". `beforeDelete` closes the detail sheet so errors show on the page.
    private func deleteGoalDialog(_ target: Binding<HomeIdea?>, beforeDelete: @escaping () -> Void) -> IdeaGoalDeletionDialog {
        IdeaGoalDeletionDialog(model: model, language: language, target: target, beforeDelete: beforeDelete)
    }
    /// Grey and disabled unless the node lists `delete_goal` among the idea board operations.
    private func deleteGoalButton(_ idea: HomeIdea, action: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Button(role: .destructive, action: action) {
                Label(AuthCopy.interface("Delete idea and goal", language: language), systemImage: "trash")
            }.buttonStyle(TerminalActionStyle()).disabled(!model.canDeleteIdeaGoals)
            if !model.ideaOperations.contains("delete_goal") && model.ideasReady {
                Text(AuthCopy.interface("This feature isn't available on your node yet.", language: language))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
        }
    }
    private func stageButton(_ key: String, _ title: String) -> some View {
        Button { stage = key } label: {
            Text(title + " · " + String(model.ideas.filter { $0.state == key }.count)).font(.system(size: 13)).padding(.horizontal, 12).frame(height: 36)
                .background(Dawn.active ? (stage == key ? TerminalTheme.button : Dawn.color(Dawn.chip)) : (stage == key ? TerminalTheme.accent.opacity(0.08) : .clear), in: Capsule())
        }.buttonStyle(.plain).foregroundStyle(stage == key ? (Dawn.active ? TerminalTheme.buttonInk : TerminalTheme.accent) : TerminalTheme.ink.opacity(0.6)).accessibilityAddTraits(stage == key ? .isSelected : [])
    }
    @ViewBuilder private var syncStatus: some View {
        if let message = model.ideasError ?? model.ideasNotice {
            HStack { Text(HomeCopy.text(message, language: language)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error); Spacer()
                Button(AuthCopy.interface("Retry sync", language: language)) { Task { await model.refreshIdeas() } }.disabled(model.ideasBusy)
            }
        } else if model.ideasBusy && !model.ideasReady && model.ideas.isEmpty { TerminalLoading(AuthCopy.interface("Syncing ideas…", language: language)) }
    }
    private func ideaRow(_ idea: HomeIdea) -> some View {
        Button { selectedIdea = idea } label: {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: "lightbulb").font(.system(size: 18)).foregroundStyle(TerminalTheme.accent)
                    .frame(width: 32, height: 36)
                VStack(alignment: .leading, spacing: 6) {
                    let presentation = idea.listPresentation
                    Text(presentation.title).font(.system(size: 17, weight: .medium)).lineLimit(2)
                    if !presentation.summary.isEmpty {
                        Text(presentation.summary).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(3).lineLimit(2)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.contentShape(Rectangle())
        }.buttonStyle(.plain)
            .guduuContextMenu {
                Button(AuthCopy.interface("Copy", language: language), systemImage: "doc.on.doc") { UIPasteboard.general.string = idea.displayText }
                if idea.goal != nil {
                    Button(AuthCopy.interface("Delete idea and goal", language: language), systemImage: "trash", role: .destructive) { deletingGoalIdea = idea }
                        .disabled(!model.canDeleteIdeaGoals)
                }
            }
    }

    private func openConversation(_ prompt: String) {
        Task { _ = await model.prepareConversationIntent(prompt) }
    }
    private func discuss(_ idea: HomeIdea) {
        openConversation(AuthCopy.interface("I want to discuss this saved idea. Ask how I would like to change or develop it, then follow my answer.", language: language) + "\nID: " + idea.id.uuidString.lowercased() + "\n\n" + idea.text)
    }
    private func starter(_ icon: String, _ title: String, _ subtitle: String, _ prompt: String) -> some View {
        Button {
            openConversation(title + "\n\n" + prompt)
        } label: {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: icon).font(.system(size: 20)).foregroundStyle(TerminalTheme.accent)
                    .frame(width: 32, height: 36)
                VStack(alignment: .leading, spacing: 6) {
                    Text(title).font(.system(size: 17, weight: .medium))
                    Text(subtitle).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4)
                }.frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "arrow.up.right").font(.system(size: 12)).foregroundStyle(.secondary).padding(.top, 8)
            }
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
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                TextEditor(text: $text).font(.body).frame(minHeight: 200)
                Text("\(text.count) / 4000").font(.caption).foregroundStyle(.secondary)
                if let error = model.ideasNotice ?? model.ideasError { Text(HomeCopy.text(error, language: language)).foregroundStyle(TerminalTheme.error) }
            }.padding(24).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("IdeaViews.Edit idea", language: language)) {
                    Button(AuthCopy.interface("IdeaViews.Cancel", language: language), action: close).buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(model.ideasBusy)
                } trailing: {
                    Button(AuthCopy.interface("IdeaViews.Save", language: language)) { Task { if await model.changeIdea(idea, text: text) { close() } } }.buttonStyle(GuDuuBarButtonStyle(role: .primary))
                        .disabled(model.ideasBusy || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || text.count > 4000)
                }
        }.interactiveDismissDisabled(model.ideasBusy)
    }
}
