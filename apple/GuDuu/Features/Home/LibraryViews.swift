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

struct PersonalLibraryPane: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var query = ""
    @State private var submittedQuery = ""
    @State private var filter = "all"
    @State private var folderID = ""
    @State private var folderName = ""
    @State private var editingFolder = false
    @State private var previewAcceptance = false
    @State private var deletingFolder = false
    /// The resource waiting for the folder being created from its own menu.
    @State private var moving: NodeJSON?
    @FocusState private var writing: Bool
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    /// One help entry in the page's options explains the page and its search.
    private var help: String {
        AuthCopy.interface("Find your materials and put past work to use.", language: language) + "\n\n" +
            AuthCopy.interface("Searches existing materials; nothing is sent to AI and no task is started.", language: language)
    }
    private var collectionKey: String { filter == "saved" || filter.count == 32 ? filter : "" }
    private var folders: [NodeJSON] { HomeModel.libraryFolders(model.libraryCollection["folders"].items) }
    /// The server looks through 100 conversations at a time, so an empty page can still have more behind it.
    private var hasMore: Bool { model.resource["personal_library"]["next_cursor"] != .null }
    private func saved(_ turn: String) -> Bool { model.libraryCollection["bookmarks"].items.contains { $0["turn"].text == turn } }
    private func editFolder(_ folder: NodeJSON? = nil, moving item: NodeJSON? = nil) {
        moving = item
        folderID = folder?["id"].text ?? UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        folderName = folder?["name"].text ?? ""; editingFolder = true
    }
    private var items: [NodeJSON] { model.resource["personal_library"]["items"].items }
    private var visible: [NodeJSON] {
        items.filter { !collectionKey.isEmpty || filter == "all" || (filter == "generated" ? !$0["files"].items.isEmpty : !$0["uploads"].items.isEmpty) }
    }
    private func search(_ value: String) {
        let text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.count <= 120 else { return }
        submittedQuery = text; writing = false
        Task { await model.loadResource("Library", query: text, collection: collectionKey) }
    }
    private var options: some View {
        PageOptionsMenu(title: AuthCopy.interface("LibraryViews.Library", language: language), label: AuthCopy.interface("Library options", language: language), help: help) {
            #if DEBUG
            Button(AuthCopy.interface("File preview acceptance · Offline samples", language: language)) { previewAcceptance = true }
            #endif
            Button(AuthCopy.interface("LibraryViews.Refresh", language: language)) { search(submittedQuery); Task { await model.refreshLibraryCollection(); await model.refreshFeedBookmarks(); await model.refreshRadioGeneration() } }.disabled(model.resourceLoading || model.libraryCollectionBusy)
            Button(AuthCopy.interface("New folder", language: language)) { editFolder() }.disabled(!model.libraryCanEdit || folders.count >= 50)
            Button(AuthCopy.interface("Add link · Coming soon", language: language)) {}.disabled(true)
            Button(AuthCopy.interface("Upload to library · Coming soon", language: language)) {}.disabled(true)
        }.accessibilityIdentifier("library.options")
    }
    var body: some View {
        GeometryReader { geometry in
            ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    if Duet.desk { deskFilter } else {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            filterButton("all", AuthCopy.interface("LibraryViews.All", language: language), "square.grid.2x2")
                            filterButton("radio", AuthCopy.interface("Radio", language: language), "waveform")
                            filterButton("generated", AuthCopy.interface("Generated", language: language), "doc.text")
                            filterButton("uploads", AuthCopy.interface("Attachments", language: language), "paperclip")
                            filterButton("saved", AuthCopy.interface("Saved", language: language), "bookmark").disabled(model.libraryCollection == .null && !model.feedBookmarksLoaded)
                            ForEach(Array(folders.enumerated()), id: \.offset) { _, folder in
                                filterButton(folder["id"].text, folder["name"].text, "folder")
                            }
                        }
                    }
                    }
                    if filter == "radio" { RadioLibrarySection(model: model, query: submittedQuery) } else {
                    collectionStatus
                    HStack {
                        Text(!submittedQuery.isEmpty ? AuthCopy.interface("Search results", language: language) : (folders.first { $0["id"].text == filter }?["name"].text ?? (filter == "saved" ? AuthCopy.interface("Saved resources", language: language) : AuthCopy.interface("Recent resources", language: language)))).font(.system(size: 18, weight: .semibold))
                        Spacer()
                        if let folder = folders.first(where: { $0["id"].text == filter }) {
                            Button { editFolder(folder) } label: { Image(systemName: "pencil").frame(width: 44, height: 44).contentShape(Rectangle()) }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Rename folder", language: language)).disabled(!model.libraryCanEdit)
                            Button { deletingFolder = true } label: { Image(systemName: "trash").frame(width: 44, height: 44).contentShape(Rectangle()) }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Delete folder", language: language)).disabled(!model.libraryCanEdit)
                        }
                        if !model.resourceLoading && model.resourceError == nil && !(visible.isEmpty && (!showsFeedSaved || savedFeedItems.isEmpty)) {
                            Text(String(visible.count + (showsFeedSaved ? savedFeedItems.count : 0)) + (hasMore ? "+" : "") + AuthCopy.interface(" results", language: language)).font(Duet.ui(12)).foregroundStyle(.secondary)
                        }
                    }
                    if !submittedQuery.isEmpty {
                        HStack {
                            Text("「" + submittedQuery + "」").font(.system(size: 13)).foregroundStyle(.secondary)
                            Spacer()
                            Button(AuthCopy.interface("LibraryViews.Clear search", language: language)) { query = ""; search("") }.font(.system(size: 12)).buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
                        }
                    }
                    // Files lead the full list; saved updates lead where the user went for saved things.
                    if showsFeedSaved, filter != "all" { feedSavedSection }
                    results
                    if let error = model.resourceError, !items.isEmpty {
                        GuDuuNotice(text: HomeCopy.text(error, language: language), boxed: true) {
                            Button(AuthCopy.interface("LibraryViews.Refresh", language: language)) { search(submittedQuery) }
                        }.accessibilityIdentifier("library.error")
                    }
                    if hasMore, !visible.isEmpty {
                        Button(AuthCopy.interface(model.resourceLoading ? "Loading…" : "Load more", language: language)) { loadMore() }
                            .buttonStyle(TerminalActionStyle()).disabled(model.resourceLoading)
                    }
                    if showsFeedSaved, filter == "all" { feedSavedSection }
                    }
                }.frame(maxWidth: Duet.pageWidth, alignment: .leading)
                    .padding(.horizontal, geometry.size.width < 500 ? 18 : 28).padding(.top, Duet.desk ? 30 : pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity).id("library.top")
            }.safeAreaInset(edge: .bottom, spacing: 0) { composer }
                // "Show all" sits far down the page; the list it opens starts at the top.
                .onChange(of: filter) { reader.scrollTo("library.top", anchor: .top) }
            }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            // Opened before the first chat snapshot, folders are not offered yet: load them once they are.
            .task(id: model.chatContract.allows("personal_library_collection")) { await model.refreshLibraryCollection() }
            .task { async let bookmarks: Void = model.refreshFeedBookmarks(); while !Task.isCancelled { await model.refreshRadioGeneration(); try? await Task.sleep(for: .seconds(10)) }; _ = await bookmarks }
            #if DEBUG || targetEnvironment(macCatalyst)
            .pageOptions { options }
            #endif
            #if DEBUG
            .sheet(isPresented: $previewAcceptance) { FilePreviewAcceptance() }
            #endif
            .sheet(isPresented: $editingFolder) { folderEditor }
            // A folder deleted on another device takes its filter with it.
            .onChange(of: folders.map { $0["id"].text }) { _, ids in
                if filter.count == 32, !ids.contains(filter) { filter = "saved"; search(submittedQuery) }
            }
            .guduuDialog(AuthCopy.interface("Delete this folder? Saved resources and original files will be kept.", language: language), isPresented: $deletingFolder, titleVisibility: .visible) {
                Button(AuthCopy.interface("Delete folder", language: language), role: .destructive) { Task {
                    if await model.removeLibraryFolder(filter) { filter = "saved"; search(submittedQuery) }
                } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) {}
            }
    }
    @ViewBuilder private var collectionStatus: some View {
        if let message = model.libraryCollectionError ?? model.libraryCollectionNotice {
            GuDuuNotice(text: HomeCopy.text(message, language: language), boxed: true) {
                Button(AuthCopy.interface("LibraryViews.Reload", language: language)) { Task { await model.refreshLibraryCollection() } }.disabled(model.libraryCollectionBusy)
            }
        } else if model.libraryCollectionBusy && model.libraryCollection == .null {
            TerminalLoading(AuthCopy.interface("Syncing saved resources…", language: language))
        }
    }
    private var nameTaken: Bool {
        let name = folderName.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return folders.contains { $0["id"].text != folderID && $0["name"].text.lowercased() == name }
    }
    private var folderEditor: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack {
                Text(folders.contains { $0["id"].text == folderID } ? AuthCopy.interface("Rename folder", language: language) : AuthCopy.interface("New folder", language: language)).font(.system(size: 22, weight: .semibold))
                FeatureHelp(text: AuthCopy.interface("Up to 80 characters. Saved resources sync with your account.", language: language))
                Spacer()
                Button { editingFolder = false } label: { Image(systemName: "xmark").frame(width: 44, height: 44).contentShape(Rectangle()) }
                    .buttonStyle(.plain).disabled(model.libraryCollectionBusy).accessibilityLabel(AuthCopy.interface("Close", language: language))
            }
            TextField(AuthCopy.interface("Folder name", language: language), text: $folderName).textFieldStyle(.plain).padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12)).accessibilityIdentifier("library.folder.name")
            if nameTaken { GuDuuNotice(AuthCopy.interface("A folder with this name already exists.", language: language)) }
            collectionStatus
            Button { Task { await saveFolder() } } label: {
                Text(AuthCopy.interface("Save folder", language: language)).frame(maxWidth: .infinity)
            }.buttonStyle(TerminalActionStyle(primary: true)).disabled(!model.libraryCanEdit || folderName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || folderName.count > 80 || nameTaken)
            Spacer(minLength: 0)
        }.padding(24).background(TerminalTheme.background).presentationDetents([.medium]).interactiveDismissDisabled(model.libraryCollectionBusy)
    }
    private func loadMore() { Task { await model.loadResource("Library", query: submittedQuery, collection: collectionKey, append: true) } }
    private func saveFolder() async {
        guard await model.saveLibraryFolder(id: folderID, name: folderName) else { return }
        let item = moving, folder = folderID
        moving = nil; editingFolder = false
        guard let item else { return }
        if item["turn"].text.isEmpty { await model.setFeedBookmark(item, saved: true, folder: folder) }
        else { await model.setLibraryBookmark(turn: item["turn"].text, folder: folder) }
    }
    /// The same choices for a resource and a saved update, with a mark on where it is now.
    private func folderMenu(_ item: NodeJSON, current: String?, move: @escaping (String) -> Void) -> some View {
        GuDuuMenu { folderChoices(item, current: current, move: move) } label: { Image(systemName: "folder.badge.plus").frame(width: 44, height: 44).contentShape(Rectangle()) }
            .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Move to folder", language: language))
    }
    @ViewBuilder private func folderChoices(_ item: NodeJSON, current: String?, move: @escaping (String) -> Void) -> some View {
        folderChoice("Save without a folder", chosen: current == "") { move("") }
        ForEach(folders, id: \.libraryFolderID) { folder in
            folderChoice(folder["name"].text, chosen: current == folder["id"].text) { move(folder["id"].text) }
        }
        Button(AuthCopy.interface("New folder", language: language)) { editFolder(moving: item) }.disabled(folders.count >= 50)
    }
    private func folderChoice(_ title: String, chosen: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Text(title == "Save without a folder" ? AuthCopy.interface(title, language: language) : title).lineLimit(1)
                Spacer(minLength: 12)
                if chosen { Image(systemName: "checkmark").font(.system(size: 11, weight: .semibold)).accessibilityHidden(true) }
            }
        }.accessibilityAddTraits(chosen ? .isSelected : [])
    }
    private var showsFeedSaved: Bool { filter == "all" || filter == "saved" || folders.contains { $0["id"].text == filter } }
    private var savedFeedItems: [NodeJSON] {
        model.feedBookmarks.values.filter { item in
            (filter == "all" || filter == "saved" || model.feedBookmarkFolder(item)?["id"].text == filter) &&
            (submittedQuery.isEmpty || (item["title"].text + " " + item["summary"].text).localizedCaseInsensitiveContains(submittedQuery))
        }.sorted { $0["created"].number > $1["created"].number }
    }
    @ViewBuilder private var feedSavedSection: some View {
        if let error = model.feedBookmarksError, model.resourceError == nil { GuDuuNotice(error) }
        if !savedFeedItems.isEmpty {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text(AuthCopy.interface("Saved updates", language: language) + " · \(savedFeedItems.count)").font(.headline)
                    Spacer()
                    if filter == "all", savedFeedItems.count > 3 {
                        Button(AuthCopy.interface("Show all", language: language)) { show("saved") }
                            .font(.system(size: 13)).buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
                    }
                }
                ForEach(filter == "all" ? Array(savedFeedItems.prefix(3)) : savedFeedItems, id: \.dictionaryIDForFeed) { item in
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(alignment: .top) {
                            Text(item["title"].text).font(Duet.ui(17).weight(.semibold))
                            Spacer()
                            folderMenu(item, current: model.feedBookmarkFolder(item)?["id"].text ?? "") { folder in Task { await model.setFeedBookmark(item, saved: true, folder: folder) } }
                                .disabled(!model.libraryCanEdit || model.feedBookmarksBusy)
                                .accessibilityIdentifier("feed.saved.folder")
                        }
                        if let folder = model.feedBookmarkFolder(item) {
                            Label(folder["name"].text, systemImage: "folder").font(.system(size: 12)).foregroundStyle(TerminalTheme.accent)
                        }
                        if !item["summary"].text.isEmpty { Text(item["summary"].text).font(.system(size: 14)).foregroundStyle(.secondary).lineLimit(4) }
                        FeedStoryImages(item: item)
                        HStack {
                            if let url = URL(string: item["url"].text) {
                                Link(destination: url) { Label(AuthCopy.interface("Open source", language: language), systemImage: "arrow.up.right") }
                            }
                            Spacer()
                            Button { Task { await model.setFeedBookmark(item, saved: false) } } label: {
                                Label(AuthCopy.interface("Unsave", language: language), systemImage: "heart.fill")
                            }.disabled(model.feedBookmarksBusy)
                        }.font(.system(size: 13)).frame(minHeight: 44)
                    }.padding(16).dawnCard(legacyRadius: 14)
                }
            }
        }
    }
    @ViewBuilder private var results: some View {
        if model.resourceLoading && items.isEmpty {
            if DuetSkeleton.enabled {
                DuetSkeleton(layout: .cards, label: AuthCopy.interface("Loading resources…", language: language))
            } else {
                TerminalLoading(AuthCopy.interface("Loading resources…", language: language)).frame(maxWidth: .infinity).padding(24)
            }
        } else if let error = model.resourceError, items.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Label(AuthCopy.interface("Could not load resources", language: language), systemImage: "wifi.exclamationmark").font(.system(size: 17, weight: .medium))
                Text(HomeCopy.text(error, language: language)).font(.system(size: 14)).foregroundStyle(.secondary)
                Button(AuthCopy.interface("LibraryViews.Refresh", language: language)) { search(submittedQuery) }.buttonStyle(TerminalActionStyle())
            }.frame(maxWidth: .infinity, alignment: .leading)
        } else if visible.isEmpty && (!showsFeedSaved || savedFeedItems.isEmpty) {
            VStack(alignment: .leading, spacing: 12) {
                let empty = HomeModel.libraryEmpty(filter: filter, searching: !submittedQuery.isEmpty, hasMore: hasMore)
                Image(systemName: submittedQuery.isEmpty ? "doc.on.doc" : "magnifyingglass").font(.system(size: 25)).foregroundStyle(TerminalTheme.accent)
                Text(AuthCopy.interface(empty.title, language: language)).font(.system(size: 17, weight: .medium))
                Text(AuthCopy.interface(empty.detail, language: language)).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4)
                if hasMore {
                    Button(AuthCopy.interface(model.resourceLoading ? "Loading…" : "Look further back", language: language)) { loadMore() }
                        .buttonStyle(TerminalActionStyle(primary: true)).disabled(model.resourceLoading).accessibilityIdentifier("library.older")
                }
            }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                .background(TerminalTheme.accent.opacity(0.04), in: RoundedRectangle(cornerRadius: 14))
        } else if Duet.desk {
            deskCards
        } else {
            LazyVStack(alignment: .leading, spacing: 22) {
                ForEach(HomeModel.libraryRowKeys(visible), id: \.key) { row in
                    resourceRow(row.item)
                    Divider().padding(.leading, 44)
                }
            }
        }
    }
    private func show(_ key: String) {
        let before = collectionKey
        filter = key
        if before != collectionKey { search(submittedQuery) }
    }
    private func filterButton(_ key: String, _ title: String, _ symbol: String) -> some View {
        Button { show(key) } label: {
            Label(title, systemImage: symbol).font(.system(size: 13)).padding(.horizontal, 12).frame(height: 36)
                .background(filter == key ? TerminalTheme.accent.opacity(0.08) : .clear, in: Capsule())
                .frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain).foregroundStyle(filter == key ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.6))
            .accessibilityAddTraits(filter == key ? .isSelected : [])
    }
    /// Mac: one row of kinds, then the user's folders.
    @ViewBuilder private var deskFilter: some View {
        let savedReady = model.libraryCollection != .null || model.feedBookmarksLoaded
        GuDuuSegmented(AuthCopy.interface("LibraryViews.Library", language: language), selection: Binding(get: { filter }, set: { show($0) }), options: [
            ("all", AuthCopy.interface("LibraryViews.All", language: language)), ("radio", AuthCopy.interface("Radio", language: language)),
            ("generated", AuthCopy.interface("Generated", language: language)), ("uploads", AuthCopy.interface("Attachments", language: language))
        ] + (savedReady ? [("saved", AuthCopy.interface("Saved", language: language))] : [])).accessibilityIdentifier("library.filter")
        if !folders.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) { ForEach(folders, id: \.libraryFolderID) { filterButton($0["id"].text, $0["name"].text, "folder") } }
            }
        }
    }
    /// A file, or a conversation without files, on the Mac's grid.
    private struct DeskCard: Identifiable { let id: String; let item: NodeJSON; var kind = ""; var index = 0; var name = "" }
    private var deskCards: some View {
        let cards = HomeModel.libraryRowKeys(visible).flatMap { row -> [DeskCard] in
            let kinds = filter == "uploads" ? ["uploads"] : filter == "generated" ? ["files"] : ["files", "uploads"]
            let files = kinds.flatMap { kind in
                HomeModel.libraryFileKeys(turn: row.item["turn"].text, kind: kind, files: row.item[kind].items)
                    .map { DeskCard(id: row.key + "|" + kind + "|" + $0.key, item: row.item, kind: kind, index: $0.index, name: $0.name) }
            }
            return files.isEmpty ? [DeskCard(id: row.key, item: row.item)] : files
        }
        return LazyVGrid(columns: [GridItem(.adaptive(minimum: 240), spacing: 18, alignment: .top)], alignment: .leading, spacing: 18) {
            ForEach(cards) { card in
                let created = card.item["created"].number
                let date = created > 0 ? Date(timeIntervalSince1970: created).formatted(.dateTime.month().day().locale(Locale(identifier: language))) : ""
                if card.kind.isEmpty { conversationCard(card.item, date: date) }
                else {
                    LibraryFileRow(model: model, thread: card.item["thread"].text, turn: card.item["turn"].text, kind: card.kind, index: card.index, name: card.name,
                                   card: LibraryFileCard(date: date, menu: AnyView(resourceActions(card.item))))
                }
            }
        }
    }
    private func conversationCard(_ item: NodeJSON, date: String) -> some View {
        let words = HomeModel.libraryHeading(title: item["title"].text, excerpt: item["excerpt"].text)
        return VStack(alignment: .leading, spacing: 0) {
            Button { Task { await model.openAI(item["thread"].text) } } label: {
                Text(words.excerpt.nonempty ?? words.title).font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary).lineSpacing(4).multilineTextAlignment(.leading)
                    .padding(16).frame(maxWidth: .infinity, alignment: .topLeading).frame(height: LibraryFileCard.height, alignment: .topLeading).clipped()
                    .background(TerminalTheme.accent.opacity(0.06)).contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(item["thread"].text.isEmpty).accessibilityHint(AuthCopy.interface("LibraryViews.Open conversation", language: language))
            LibraryCardFoot(symbol: "bubble.left", name: words.title.nonempty ?? AuthCopy.interface("LibraryViews.Untitled conversation", language: language), detail: date) { resourceActions(item) }
        }.modifier(LibraryCardFrame())
    }
    @ViewBuilder private func resourceActions(_ item: NodeJSON) -> some View {
        let turn = item["turn"].text
        let bookmark = model.libraryCollection["bookmarks"].items.first { $0["turn"].text == turn }
        Button { Task { await model.openAI(item["thread"].text) } } label: { Label(AuthCopy.interface("LibraryViews.Open conversation", language: language), systemImage: "bubble.left") }
            .disabled(item["thread"].text.isEmpty)
        if saved(turn) {
            Button { Task { await model.setLibraryBookmark(turn: turn, folder: nil) } } label: { Label(AuthCopy.interface("Unsave resource", language: language), systemImage: "bookmark.slash") }
                .disabled(!model.libraryCanEdit)
        }
        GuDuuMenuSection(AuthCopy.interface(saved(turn) ? "Move to folder" : "Save resource", language: language)) {
            folderChoices(item, current: bookmark?["folder"].text) { folder in Task { await model.setLibraryBookmark(turn: turn, folder: folder) } }
        }.disabled(!model.libraryCanEdit)
    }
    private func resourceRow(_ item: NodeJSON) -> some View {
        let words = HomeModel.libraryHeading(title: item["title"].text, excerpt: item["excerpt"].text)
        let bookmark = model.libraryCollection["bookmarks"].items.first { $0["turn"].text == item["turn"].text }
        return HStack(alignment: .top, spacing: 12) {
            Image(systemName: item["files"].items.isEmpty && item["uploads"].items.isEmpty ? "bubble.left" : "doc.text")
                .font(.system(size: 20)).foregroundStyle(TerminalTheme.accent).frame(width: 32, height: 32)
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top) {
                    Text(words.title.nonempty ?? AuthCopy.interface("LibraryViews.Untitled conversation", language: language)).font(.system(size: 17, weight: .medium)).lineLimit(3)
                    Spacer()
                    Button { Task { await model.setLibraryBookmark(turn: item["turn"].text, folder: saved(item["turn"].text) ? nil : "") } } label: {
                        Image(systemName: saved(item["turn"].text) ? "bookmark.fill" : "bookmark").frame(width: 44, height: 44).contentShape(Rectangle())
                    }.buttonStyle(.plain).foregroundStyle(TerminalTheme.accent).disabled(!model.libraryCanEdit)
                        .accessibilityLabel(saved(item["turn"].text) ? AuthCopy.interface("Unsave resource", language: language) : AuthCopy.interface("Save resource", language: language))
                    folderMenu(item, current: bookmark?["folder"].text) { folder in Task { await model.setLibraryBookmark(turn: item["turn"].text, folder: folder) } }
                        .disabled(!model.libraryCanEdit)
                }
                if let bookmark, let folder = folders.first(where: { $0["id"].text == bookmark["folder"].text }) {
                    Label(folder["name"].text, systemImage: "folder").font(.system(size: 12)).foregroundStyle(TerminalTheme.accent)
                }
                if !words.excerpt.isEmpty {
                    Text(words.excerpt).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4).lineLimit(4).textSelection(.enabled)
                }
                if filter != "uploads" { libraryFiles(item, kind: "files") }
                if filter != "generated" { libraryFiles(item, kind: "uploads") }
                HStack {
                    if item["created"].number > 0 { Text(Date(timeIntervalSince1970: item["created"].number), style: .date).font(.system(size: 11)).foregroundStyle(.secondary) }
                    Spacer()
                    Button { Task { await model.openAI(item["thread"].text) } } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "bubble.left").font(.system(size: 13))
                            Text(AuthCopy.interface("LibraryViews.Open conversation", language: language)).lineLimit(1)
                        }.font(.system(size: 13, weight: .medium)).foregroundStyle(TerminalTheme.ink)
                            .padding(.horizontal, 14).frame(height: 34)
                            .overlay(Capsule().strokeBorder(TerminalTheme.ink.opacity(0.16), lineWidth: 1))
                            .frame(minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(.plain).opacity(item["thread"].text.isEmpty ? 0.35 : 1)
                        .disabled(item["thread"].text.isEmpty)
                }
            }
        }
    }
    private func libraryFiles(_ item: NodeJSON, kind: String) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            ForEach(HomeModel.libraryFileKeys(turn: item["turn"].text, kind: kind, files: item[kind].items), id: \.key) { file in
                LibraryFileRow(model: model, thread: item["thread"].text, turn: item["turn"].text, kind: kind, index: file.index, name: file.name)
            }
        }
    }
    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if query.count > 120 {
                GuDuuNotice(AuthCopy.interface("120 characters maximum", language: language)).padding(.horizontal, 16)
            }
            PersonalComposerRow {
                Image(systemName: "magnifyingglass").font(.system(size: 17)).frame(width: 44, height: 44).foregroundStyle(.secondary)
                PersonalComposerField(placeholder: AuthCopy.interface("Search conversations and files", language: language), text: $query, focused: $writing)
                    .accessibilityHint(AuthCopy.interface("Search by filename, topic or conversation…", language: language))
                    .accessibilityIdentifier("library.search").submitLabel(.search).onSubmit { if !model.resourceLoading { search(query) } }
                Button { search(query) } label: { PersonalComposerAction(symbol: "arrow.up", enabled: query.count <= 120 && !model.resourceLoading) }
                    .buttonStyle(.plain).disabled(query.count > 120 || model.resourceLoading)
                    .accessibilityLabel(AuthCopy.interface("Search resources", language: language)).accessibilityIdentifier("library.submit")
            }.modifier(PersonalComposerSurface(focused: writing))
        }.frame(maxWidth: Duet.desk ? Duet.pageWidth : nil).padding(.horizontal, Duet.desk ? 28 : 20).padding(.top, 12).padding(.bottom, Duet.desk ? 18 : 12).frame(maxWidth: .infinity).background(TerminalTheme.background)
    }
}
