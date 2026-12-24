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
    @FocusState private var writing: Bool
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var collectionKey: String { filter == "saved" || filter.count == 32 ? filter : "" }
    private var folders: [NodeJSON] { model.libraryCollection["folders"].items }
    private func saved(_ turn: String) -> Bool { model.libraryCollection["bookmarks"].items.contains { $0["turn"].text == turn } }
    private func editFolder(_ folder: NodeJSON? = nil) {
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
    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    HStack(alignment: .top, spacing: 12) {
                        PersonalSectionHeader(path: "library", title: AuthCopy.interface("LibraryViews.Library", language: language), subtitle: AuthCopy.interface("Find your materials and put past work to use.", language: language))
                        GuDuuMenu {
                            #if DEBUG
                            Button(AuthCopy.interface("File preview acceptance · Offline samples", language: language)) { previewAcceptance = true }
                            #endif
                            Button(AuthCopy.interface("LibraryViews.Refresh", language: language)) { search(submittedQuery); Task { await model.refreshLibraryCollection(); await model.refreshFeedBookmarks(); await model.refreshRadioGeneration() } }.disabled(model.resourceLoading || model.libraryCollectionBusy)
                            Button(AuthCopy.interface("New folder", language: language)) { editFolder() }.disabled(!model.libraryCanEdit || folders.count >= 50)
                            Button(AuthCopy.interface("Add link · Coming soon", language: language)) {}.disabled(true)
                            Button(AuthCopy.interface("Upload to library · Coming soon", language: language)) {}.disabled(true)
                        } label: { Image(systemName: "ellipsis").frame(width: 44, height: 44).background(TerminalTheme.ink.opacity(0.035), in: Circle()) }
                            .accessibilityLabel(AuthCopy.interface("Library options", language: language))
                    }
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
                    if filter == "radio" { RadioLibrarySection(model: model, query: submittedQuery) } else {
                    collectionStatus
                    HStack {
                        Text(!submittedQuery.isEmpty ? AuthCopy.interface("Search results", language: language) : (folders.first { $0["id"].text == filter }?["name"].text ?? (filter == "saved" ? AuthCopy.interface("Saved resources", language: language) : AuthCopy.interface("Recent resources", language: language)))).font(.system(size: 18, weight: .semibold))
                        Spacer()
                        if let folder = folders.first(where: { $0["id"].text == filter }) {
                            Button { editFolder(folder) } label: { Image(systemName: "pencil") }.accessibilityLabel(AuthCopy.interface("Rename folder", language: language)).disabled(!model.libraryCanEdit)
                            Button { deletingFolder = true } label: { Image(systemName: "trash") }.accessibilityLabel(AuthCopy.interface("Delete folder", language: language)).disabled(!model.libraryCanEdit)
                        }
                        if !model.resourceLoading && model.resourceError == nil {
                            Text(String(visible.count + (showsFeedSaved ? savedFeedItems.count : 0)) + AuthCopy.interface(" results", language: language)).font(.system(size: 12)).foregroundStyle(.secondary)
                        }
                    }
                    if !submittedQuery.isEmpty {
                        HStack {
                            Text("「" + submittedQuery + "」").font(.system(size: 13)).foregroundStyle(.secondary)
                            Spacer()
                            Button(AuthCopy.interface("LibraryViews.Clear search", language: language)) { query = ""; search("") }.font(.system(size: 12)).buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
                        }
                    }
                    if showsFeedSaved { feedSavedSection }
                    results
                    if model.resource["personal_library"]["next_cursor"] != .null {
                        Button(AuthCopy.interface("Load more", language: language)) { Task { await model.loadResource("Library", query: submittedQuery, collection: collectionKey, append: true) } }
                            .buttonStyle(TerminalActionStyle()).disabled(model.resourceLoading)
                    }
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: "folder").font(.system(size: 20))
                        VStack(alignment: .leading, spacing: 6) {
                            Text(AuthCopy.interface("Organize your own knowledge library", language: language)).font(.system(size: 15, weight: .medium))
                            Text(AuthCopy.interface("Adding links, direct uploads and questions across resources are coming soon.", language: language)).font(.system(size: 13)).lineSpacing(4)
                        }
                    }.foregroundStyle(TerminalTheme.ink.opacity(0.35)).padding(.vertical, 8)
                    }
                }.frame(maxWidth: 1100, alignment: .leading)
                    .padding(.horizontal, geometry.size.width < 500 ? 18 : 28).padding(.top, 20).padding(.bottom, 24).frame(maxWidth: .infinity)
            }.safeAreaInset(edge: .bottom, spacing: 0) { composer }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .task { async let folders: Void = model.refreshLibraryCollection(); async let bookmarks: Void = model.refreshFeedBookmarks(); while !Task.isCancelled { await model.refreshRadioGeneration(); try? await Task.sleep(for: .seconds(10)) }; _ = await (folders, bookmarks) }
            #if DEBUG
            .sheet(isPresented: $previewAcceptance) { FilePreviewAcceptance() }
            #endif
            .sheet(isPresented: $editingFolder) { folderEditor }
            .guduuDialog(AuthCopy.interface("Delete this folder? Saved resources and original files will be kept.", language: language), isPresented: $deletingFolder, titleVisibility: .visible) {
                Button(AuthCopy.interface("Delete folder", language: language), role: .destructive) { Task {
                    if await model.removeLibraryFolder(filter) { filter = "saved"; search(submittedQuery) }
                } }
            }
    }
    @ViewBuilder private var collectionStatus: some View {
        if let message = model.libraryCollectionError ?? model.libraryCollectionNotice {
            HStack(alignment: .top) {
                Text(HomeCopy.text(message, language: language)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error)
                Spacer()
                Button(AuthCopy.interface("LibraryViews.Reload", language: language)) { Task { await model.refreshLibraryCollection() } }.disabled(model.libraryCollectionBusy)
            }
        } else if model.libraryCollectionBusy && model.libraryCollection == .null {
            TerminalLoading(AuthCopy.interface("Syncing saved resources…", language: language))
        }
    }
    private var folderEditor: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack {
                Text(folders.contains { $0["id"].text == folderID } ? AuthCopy.interface("Rename folder", language: language) : AuthCopy.interface("New folder", language: language)).font(.system(size: 22, weight: .semibold))
                Spacer()
                Button { editingFolder = false } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }.disabled(model.libraryCollectionBusy)
            }
            TextField(AuthCopy.interface("Folder name", language: language), text: $folderName).textFieldStyle(.plain).padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12)).accessibilityIdentifier("library.folder.name")
            FeatureHelp(text: AuthCopy.interface("Up to 80 characters. Saved resources sync with your account.", language: language)).font(.system(size: 13)).foregroundStyle(.secondary)
            collectionStatus
            Button { Task { if await model.saveLibraryFolder(id: folderID, name: folderName) { editingFolder = false } } } label: {
                Text(AuthCopy.interface("Save folder", language: language)).frame(maxWidth: .infinity)
            }.buttonStyle(TerminalActionStyle(primary: true)).disabled(!model.libraryCanEdit || folderName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || folderName.count > 80 || folders.contains { $0["id"].text != folderID && $0["name"].text.lowercased() == folderName.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() })
            Spacer(minLength: 0)
        }.padding(24).background(TerminalTheme.background).presentationDetents([.medium]).interactiveDismissDisabled(model.libraryCollectionBusy)
    }
    private var showsFeedSaved: Bool { filter == "all" || filter == "saved" || folders.contains { $0["id"].text == filter } }
    private var savedFeedItems: [NodeJSON] {
        model.feedBookmarks.values.filter { item in
            (filter == "all" || filter == "saved" || model.feedBookmarkFolder(item)?["id"].text == filter) &&
            (submittedQuery.isEmpty || (item["title"].text + " " + item["summary"].text).localizedCaseInsensitiveContains(submittedQuery))
        }.sorted { $0["created"].number > $1["created"].number }
    }
    @ViewBuilder private var feedSavedSection: some View {
        if let error = model.feedBookmarksError { Text(error).font(.caption).foregroundStyle(TerminalTheme.error) }
        if !savedFeedItems.isEmpty {
            VStack(alignment: .leading, spacing: 16) {
                Text(AuthCopy.interface("Saved updates", language: language) + " · \(savedFeedItems.count)").font(.headline)
                ForEach(savedFeedItems, id: \.dictionaryIDForFeed) { item in
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(alignment: .top) {
                            Text(item["title"].text).font(.system(size: 17, weight: .semibold))
                            Spacer()
                            GuDuuMenu {
                                Button(AuthCopy.interface("Save without a folder", language: language)) { Task { await model.setFeedBookmark(item, saved: true, folder: "") } }
                                ForEach(Array(folders.enumerated()), id: \.offset) { _, folder in
                                    Button(folder["name"].text) { Task { await model.setFeedBookmark(item, saved: true, folder: folder["id"].text) } }
                                }
                                Button(AuthCopy.interface("New folder", language: language)) { editFolder() }.disabled(folders.count >= 50)
                            } label: { Image(systemName: "folder.badge.plus").frame(width: 44, height: 44) }
                                .disabled(!model.libraryCanEdit || model.feedBookmarksBusy)
                                .accessibilityLabel(AuthCopy.interface("Move to folder", language: language))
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
                Image(systemName: submittedQuery.isEmpty ? "doc.on.doc" : "magnifyingglass").font(.system(size: 25)).foregroundStyle(TerminalTheme.accent)
                Text(submittedQuery.isEmpty ? AuthCopy.interface("A place for your materials and results", language: language) : AuthCopy.interface("No matching resources", language: language))
                    .font(.system(size: 17, weight: .medium))
                Text(submittedQuery.isEmpty ? AuthCopy.interface("Find generated files and sent attachments here, then return to their conversation.", language: language) : AuthCopy.interface("Try another keyword or switch to All.", language: language))
                    .font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4)
            }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                .background(TerminalTheme.accent.opacity(0.04), in: RoundedRectangle(cornerRadius: 14))
        } else {
            LazyVStack(alignment: .leading, spacing: 22) {
                ForEach(HomeModel.libraryRowKeys(visible), id: \.key) { row in
                    resourceRow(row.item)
                    Divider().padding(.leading, 44)
                }
            }
        }
    }
    private func filterButton(_ key: String, _ title: String, _ symbol: String) -> some View {
        Button { let before = collectionKey; filter = key; if before != collectionKey { search(submittedQuery) } } label: {
            Label(title, systemImage: symbol).font(.system(size: 13)).padding(.horizontal, 12).frame(height: 36)
                .background(filter == key ? TerminalTheme.accent.opacity(0.08) : .clear, in: Capsule())
        }.buttonStyle(.plain).foregroundStyle(filter == key ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.6))
            .accessibilityAddTraits(filter == key ? .isSelected : [])
    }
    private func resourceRow(_ item: NodeJSON) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: item["files"].items.isEmpty && item["uploads"].items.isEmpty ? "bubble.left" : "doc.text")
                .font(.system(size: 20)).foregroundStyle(TerminalTheme.accent).frame(width: 32, height: 32)
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top) {
                    Text(item["title"].text.nonempty ?? AuthCopy.interface("LibraryViews.Untitled conversation", language: language)).font(.system(size: 17, weight: .medium))
                    Spacer()
                    Button { Task { await model.setLibraryBookmark(turn: item["turn"].text, folder: saved(item["turn"].text) ? nil : "") } } label: {
                        Image(systemName: saved(item["turn"].text) ? "bookmark.fill" : "bookmark").frame(width: 44, height: 44)
                    }.buttonStyle(.plain).foregroundStyle(TerminalTheme.accent).disabled(!model.libraryCanEdit)
                        .accessibilityLabel(saved(item["turn"].text) ? AuthCopy.interface("Unsave resource", language: language) : AuthCopy.interface("Save resource", language: language))
                    GuDuuMenu {
                        Button(AuthCopy.interface("Save without a folder", language: language)) { Task { await model.setLibraryBookmark(turn: item["turn"].text, folder: "") } }
                        ForEach(Array(folders.enumerated()), id: \.offset) { _, folder in
                            Button(folder["name"].text) { Task { await model.setLibraryBookmark(turn: item["turn"].text, folder: folder["id"].text) } }
                        }
                        Button(AuthCopy.interface("New folder", language: language)) { editFolder() }.disabled(folders.count >= 50)
                    } label: { Image(systemName: "folder.badge.plus").frame(width: 44, height: 44) }.disabled(!model.libraryCanEdit).accessibilityLabel(AuthCopy.interface("Move to folder", language: language))
                }
                if let bookmark = model.libraryCollection["bookmarks"].items.first(where: { $0["turn"].text == item["turn"].text }), let folder = folders.first(where: { $0["id"].text == bookmark["folder"].text }) {
                    Label(folder["name"].text, systemImage: "folder").font(.system(size: 12)).foregroundStyle(TerminalTheme.accent)
                }
                if !item["excerpt"].text.isEmpty {
                    Text(item["excerpt"].text).font(.system(size: 14)).foregroundStyle(.secondary).lineSpacing(4).textSelection(.enabled)
                }
                if filter != "uploads" { libraryFiles(item, kind: "files") }
                if filter != "generated" { libraryFiles(item, kind: "uploads") }
                HStack {
                    if item["created"].number > 0 { Text(Date(timeIntervalSince1970: item["created"].number), style: .date).font(.system(size: 11)).foregroundStyle(.secondary) }
                    Spacer()
                    Button { Task { await model.openAI(item["thread"].text) } } label: {
                        Label(AuthCopy.interface("LibraryViews.Open conversation", language: language), systemImage: "arrow.up.right")
                    }.font(.system(size: 12)).buttonStyle(.plain).foregroundStyle(TerminalTheme.accent).frame(minHeight: 36)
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
            HStack {
                Text(AuthCopy.interface("Search conversations and files", language: language))
                Spacer()
                if query.count > 120 { Text(AuthCopy.interface("120 characters maximum", language: language)).foregroundStyle(TerminalTheme.error) }
            }.font(.system(size: 11)).foregroundStyle(TerminalTheme.accent)
            PersonalComposerRow {
                Image(systemName: "magnifyingglass").font(.system(size: 17)).frame(width: 44, height: 44).foregroundStyle(.secondary)
                PersonalComposerField(placeholder: AuthCopy.interface("Search by filename, topic or conversation…", language: language), text: $query, focused: $writing)
                    .accessibilityIdentifier("library.search").submitLabel(.search).onSubmit { if !model.resourceLoading { search(query) } }
                Button { search(query) } label: { PersonalComposerAction(symbol: "arrow.up", enabled: query.count <= 120 && !model.resourceLoading) }
                    .buttonStyle(.plain).disabled(query.count > 120 || model.resourceLoading)
                    .accessibilityLabel(AuthCopy.interface("Search resources", language: language)).accessibilityIdentifier("library.submit")
            }.modifier(PersonalComposerSurface(focused: writing))
            FeatureHelp(text: AuthCopy.interface("Searches existing materials; nothing is sent to AI and no task is started.", language: language))
                .font(.system(size: 10)).foregroundStyle(.secondary)
        }.padding(.horizontal, 20).padding(.vertical, 12).background(TerminalTheme.background)
    }
}
