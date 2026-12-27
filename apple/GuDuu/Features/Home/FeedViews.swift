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

struct PersonalFeedPane: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var filter = 0
    @State private var showRadioSettings = false
    @State private var feedDraft = ""
    @State private var showSendNotice = false
    @FocusState private var feedInputFocused: Bool
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    @State private var query = ""
    @State private var showSources = false
    @State private var showFeedPreferences = false
    @State private var showUnifiedRadioSettings = false
    @State private var showSharedConnectors = false
    @State private var openConnectorsAfterPreferences = false
    @State private var readingStory: Story?
    @State private var playingStory: String?
    @State private var forwardingStory: Story?
    /// One help entry in the page's options explains the page, its order and its search.
    private var help: String {
        [AuthCopy.interface("News and social updates, with sources within reach.", language: language),
         AuthCopy.interface("Uses publication time. Recommended learns from opens, saves and negative feedback within each publication day, with varied sources and fresh exploration. Latest ignores learning scores. Undated items appear last.", language: language),
         AuthCopy.interface("Search loaded updates. Discuss creates a chat draft without sending it.", language: language)].joined(separator: "\n\n")
    }
    private var filters: [String] { [AuthCopy.interface("All updates", language: language), AuthCopy.interface("News", language: language), AuthCopy.interface("Social", language: language), AuthCopy.interface("Videos", language: language)] }
    private struct Story: Identifiable {
        let value: NodeJSON
        // Same identity feed ordering deduplicates on, so list rows never share an id.
        let id: String
        init(value: NodeJSON) { self.value = value; id = HomeModel.feedIdentity(value) }
        var social: Bool { value["kind"].text == "social" }
        var video: Bool { value["kind"].text == "video" }
        var symbol: String { social ? "bubble.left.and.bubble.right" : "newspaper" }
        var source: String { FeedCustomVideo.sourceLabel(value, language: AuthCopy.language) }
        var title: String { value["title"].text }
        var summary: String { value["summary"].text }
        var url: URL? {
            guard let u = URL(string: value["url"].text), u.scheme == "https", u.host != nil else { return nil }; return u
        }
    }
    private var stories: [Story] {
        model.preferredFeedItems.map { Story(value: $0) }.filter { story in
            (filter == 0 || (filter == 3 ? story.video : filter == 2 ? story.social : !story.social && !story.video)) && (query.isEmpty || [story.title,story.summary,story.source,story.value["author"].text].joined(separator: " ").localizedCaseInsensitiveContains(query))
        }
    }
    private var options: some View {
        PageOptionsMenu(title: AuthCopy.interface("Feed", language: language), label: AuthCopy.interface("Feed settings", language: language), help: help) {
            GuDuuMenuSection(AuthCopy.interface("Order", language: language)) {
                ForEach(["recommended", "latest"], id: \.self) { mode in
                    Button {
                        Task { _ = await model.saveFeedPreferences(keywords: model.feedKeywords, sources: model.feedSourceIDs, sortMode: mode) }
                    } label: {
                        Label(mode == "latest" ? AuthCopy.interface("Latest", language: language) : AuthCopy.interface("For you · Recent first", language: language), systemImage: model.feedSortMode == mode ? "checkmark" : "clock")
                    }.disabled(!model.feedPreferencesLoaded || model.feedPreferencesBusy)
                }
            }
            if model.effectiveFeedLearning.entries.values.contains(where: { $0.hidden }) {
                Button { model.undoLastFeedHide() } label: { Label(AuthCopy.interface("Undo last not interested", language: language), systemImage: "arrow.uturn.backward") }
            }
            Button { showFeedPreferences = true } label: { Label(AuthCopy.interface("Sources and languages", language: language), systemImage: "slider.horizontal.3") }
            Button { showSources = true } label: { Label(AuthCopy.interface("Source status", language: language), systemImage: "info.circle") }
            Button { showSharedConnectors = true } label: { Label(AuthCopy.interface("Manage connectors", language: language), systemImage: "link") }
            Button { showUnifiedRadioSettings = true } label: { Label(AuthCopy.interface("Radio settings", language: language), systemImage: "waveform") }
            Button { Task { await model.refreshAI(); await model.refreshFeedPreferences(); await model.refreshFeed() } } label: { Label(AuthCopy.interface("Refresh feed", language: language), systemImage: "arrow.clockwise") }.disabled(model.feedBusy)
        }.accessibilityIdentifier("feed.settings")
    }
    var body: some View {
        let visibleStories = stories
        // Before the first answer there is nothing to report yet, so an empty list still counts as loading.
        let loading = model.feedBusy || (model.feedSnapshot == .null && model.feedError == nil)
        return GeometryReader { geometry in
            ZStack(alignment: .bottom) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 26) {
                        if Duet.desk { feedFilter }
                        RadioGenerationControls(model: model) { radioCard }
                        if !Duet.desk { feedFilter }
                        if let error = model.feedPreferencesError {
                            GuDuuNotice(AuthCopy.interface("Preferences have not synced: ", language: language) + error, boxed: true)
                        }
                        if let error = model.feedBookmarksError {
                            GuDuuNotice(text: error, boxed: true) {
                                Button(AuthCopy.interface("Reload saved items", language: language)) { Task { await model.refreshFeedBookmarks() } }.disabled(model.feedBookmarksBusy)
                            }
                        }
                        if let error = model.feedError, !visibleStories.isEmpty {
                            GuDuuNotice(HomeCopy.text(error, language: language), boxed: true)
                        }
                        if !visibleStories.isEmpty, model.feedSnapshot["sources"].items.contains(where: { $0["status"].text != "ready" }) {
                            Text(AuthCopy.interface("Some sources are unavailable. Recent cached items are marked.", language: language)).font(.system(size: 12)).foregroundStyle(.secondary)
                        }
                        if loading && visibleStories.isEmpty { TerminalLoading(AuthCopy.interface("Loading public updates…", language: language)) }
                        if !query.isEmpty {
                            Button { query = ""; feedDraft = "" } label: { Label(AuthCopy.interface("Clear search: ", language: language) + query, systemImage: "xmark.circle") }.font(.system(size: 13))
                        }
                        if visibleStories.isEmpty {
                            if !loading { emptyState }
                        } else {
                            LazyVStack(alignment: .leading, spacing: 0) {
                                ForEach(Array(visibleStories.enumerated()), id: \.element.id) { index, story in
                                    VStack(alignment: .leading, spacing: 0) {
                                    storyRow(story, wide: Duet.desk && geometry.size.width >= 700)
                                        .task(id: story.id) {
                                            let upcoming = visibleStories.dropFirst(index + 1).prefix(4).map(\.value)
                                            await FeedImagePipeline.shared.prefetch(Array(upcoming))
                                        }
                                    if story.id != visibleStories.last?.id { Divider().padding(.leading, Duet.desk ? 0 : 38).padding(.vertical, 24) }
                                    }
                                }
                            }
                        }
                    }.frame(maxWidth: Duet.pageWidth, alignment: .leading)
                        .padding(.horizontal, geometry.size.width < 500 ? 18 : 28)
                        .padding(.top, Duet.desk ? 30 : pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity)
                }
                .safeAreaInset(edge: .bottom, spacing: 0) { composerPreview }
                if showRadioSettings {
                    Button { showRadioSettings = false } label: { Color.black.opacity(0.16) }
                        .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Close radio settings", language: language))
                    radioSettings.frame(maxWidth: 620).frame(height: min(440, geometry.size.height * 0.75))
                        .padding(.horizontal, 12).padding(.bottom, 8)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }.background(TerminalTheme.background)
                .animation(.easeInOut(duration: 0.2), value: showRadioSettings)
        }.foregroundStyle(TerminalTheme.ink)
            .task {
                await model.refreshFeedPage()
                while !Task.isCancelled {
                    await model.refreshRadioGeneration()
                    try? await Task.sleep(for: .seconds(10))
                }
            }
            .task(id: model.feedSemanticKey) { await model.refreshSemanticRanking() }
            .onChange(of: model.feedProfileTopics) { _, _ in Task { await model.refreshInterestFeed() } }
            .pageOptions { options }
            .fullScreenCover(item: $readingStory) { story in
                if let url = story.url { FeedWebReader(url: url) }
            }
            .sheet(item: $forwardingStory) { story in FeedForwardPicker(model: model, story: story.value) }
            .fullScreenCover(isPresented: $showUnifiedRadioSettings) { RadioSettingsView(model: model) }
            .sheet(isPresented: $showFeedPreferences, onDismiss: { if openConnectorsAfterPreferences { openConnectorsAfterPreferences = false; showSharedConnectors = true } }) { FeedPreferencesEditor(model: model, openConnectors: { openConnectorsAfterPreferences = true; showFeedPreferences = false }) }
            .sheet(isPresented: $showSharedConnectors) { HomeSettingsView(model: model, initialPage: "Connectors") }
            .sheet(isPresented: $showSources) {
                NavigationStack {
                    List {
                        ForEach(Array((model.feedSnapshot["sources"].items + model.interestFeed["sources"].items).enumerated()), id: \.offset) { _, source in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(source["name"].text)
                                Text(source["status"].text == "ready" ? AuthCopy.interface("Updated", language: language) : source["status"].text == "stale" ? AuthCopy.interface("Cached · Update unavailable", language: language) : AuthCopy.interface("Unavailable", language: language)).font(.caption).foregroundStyle(.secondary)
                                if source["updated"].number > 0 { Text(Date(timeIntervalSince1970: source["updated"].number), style: .time).font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                        Text(AuthCopy.interface("Public sources refresh about every 15 minutes. Private social accounts are not accessed. Additional social account connections are not available yet.", language: language)).font(.caption).foregroundStyle(.secondary)
                    }.scrollContentBackground(.hidden).background(TerminalTheme.background)
                        .guduuSheetBar(AuthCopy.interface("Sources", language: language)) { EmptyView() } trailing: {
                            Button(AuthCopy.interface("FeedViews.Done", language: language)) { showSources = false }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                }
            }
            .guduuDialog(AuthCopy.interface("Not sent", language: language), isPresented: $showSendNotice) {
                Button(AuthCopy.interface("FeedViews.Keep editing", language: language), role: .cancel) { feedInputFocused = true }
            } message: {
                Text(AuthCopy.interface("The Feed service is not connected. Your text remains in the input field; nothing was sent or charged.", language: language))
            }
    }
    private var feedFilter: some View {
        GuDuuSegmented(AuthCopy.interface("Feed", language: language), selection: $filter, options: filters.indices.map { ($0, filters[$0]) })
            .accessibilityIdentifier("feed.filter")
    }
    /// Says why the list is empty, and offers the step that can change it.
    @ViewBuilder private var emptyState: some View {
        let sources = model.feedSnapshot["sources"].items
        let hidden = !model.feedSnapshot["items"].items.isEmpty && model.preferredFeedItems.isEmpty
        if !query.isEmpty || (filter != 0 && !model.preferredFeedItems.isEmpty) {
            emptyMessage("magnifyingglass", AuthCopy.interface("No matching updates.", language: language))
        } else if hidden && !model.feedLanguages.isEmpty {
            emptyMessage("globe", AuthCopy.interface("No updates in your chosen languages", language: language),
                         AuthCopy.interface("Updates were found in other languages. Add a language to see them.", language: language)) {
                Button(AuthCopy.interface("Sources and languages", language: language)) { showFeedPreferences = true }.buttonStyle(TerminalActionStyle())
            }
        } else if model.feedError != nil || (!sources.isEmpty && sources.allSatisfy { !["ready", "stale"].contains($0["status"].text) }) {
            emptyMessage("wifi.exclamationmark", AuthCopy.interface("Updates cannot be loaded right now", language: language),
                         model.feedError.map { HomeCopy.text($0, language: language) } ?? AuthCopy.interface("GuDuu could not reach the news and social sources. Your settings are unchanged.", language: language)) {
                Button(AuthCopy.interface("Try again", language: language)) { Task { await model.refreshFeed() } }.buttonStyle(TerminalActionStyle())
                Button(AuthCopy.interface("Source status", language: language)) { showSources = true }.buttonStyle(TerminalActionStyle())
            }
        } else {
            emptyMessage("newspaper", AuthCopy.interface("No updates available. Refresh later or check source status.", language: language))
        }
    }
    private func emptyMessage(_ symbol: String, _ title: String, _ detail: String? = nil, @ViewBuilder actions: () -> some View = { EmptyView() }) -> some View {
        VStack(spacing: 10) {
            Image(systemName: symbol).font(.system(size: 28, weight: .light)).foregroundStyle(.secondary).accessibilityHidden(true)
            Text(title).font(.system(size: 16, weight: .semibold))
            if let detail { Text(detail).font(.system(size: 14)).foregroundStyle(.secondary) }
            HStack(spacing: 12) { actions() }.padding(.top, 6)
        }.multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.vertical, 28).padding(.horizontal, 12)
    }
    private var radioCard: some View {
        Group {
            if model.radioEpisode != .null {
                FeedRadioPlayer(episode: model.radioEpisode, api: model.api, embedded: true)
            } else { radioPlaceholder }
            if let error = model.radioError { GuDuuNotice(error) }
            #if DEBUG && targetEnvironment(simulator)
            if ProcessInfo.processInfo.environment["GUDUU_RADIO_IMPORT"] == "1" {
                Button("匯入 NotebookLM 驗收節目") {
                    Task {
                        let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("RadioImport/episode.m4a")
                        do {
                            let data = try Data(contentsOf: url)
                            let audio = try AVAudioPlayer(data: data)
                            await model.importRadio(data: data, title: "從資料到電台 · 個人 AI 的新聽法", duration: audio.duration)
                        } catch { model.radioError = "無法讀取驗收音訊。" }
                    }
                }.disabled(model.radioBusy).accessibilityIdentifier("radio.import")
            }
            #endif
        }
    }
    private var radioPlaceholder: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                VStack(spacing: 2) { Text("RADIO").font(.system(size: 8, weight: .bold)); Text("AM").font(.system(size: 17, weight: .bold)) }
                    .foregroundStyle(TerminalTheme.buttonInk.opacity(0.5)).frame(width: 46, height: 46)
                    .background(TerminalTheme.accent.opacity(0.15), in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 4) {
                    Text("// guduu_radio · " + AuthCopy.interface("Design preview", language: language)).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                    Text(AuthCopy.interface("Morning briefing · Your daily radio", language: language)).font(.system(size: 17, weight: .semibold))
                    Text(AuthCopy.interface("Personal AI · Tech · Products / No episode yet", language: language)).font(.system(size: 11)).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                Button {} label: { Image(systemName: "play.fill").font(.system(size: 14)).frame(width: 38, height: 38) }
                    .foregroundStyle(TerminalTheme.ink.opacity(0.3)).background(TerminalTheme.ink.opacity(0.06), in: Circle())
                    .disabled(true).accessibilityLabel(AuthCopy.interface("Playback coming soon", language: language))
            }
            GeometryReader { wave in
                HStack(spacing: 2) {
                    ForEach(0..<64, id: \.self) { index in
                        Capsule().fill(TerminalTheme.accent.opacity(0.15))
                            .frame(width: max(1, (wave.size.width - 126) / 64), height: CGFloat(5 + ((index * 17 + 11) % 23)))
                    }
                }.frame(height: 30)
            }.frame(height: 30).accessibilityLabel(AuthCopy.interface("Illustrative waveform, no audio", language: language))
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { radioTags; Spacer(minLength: 4) }
                VStack(alignment: .leading, spacing: 4) { radioTags }
            }
        }
    }
    private var radioTags: some View {
        HStack(spacing: 6) {
            ForEach([AuthCopy.interface("Morning", language: language), AuthCopy.interface("On demand", language: language), AuthCopy.interface("FeedViews.Sources", language: language)], id: \.self) { tag in
                Text(tag).font(.system(size: 10)).foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .overlay(Capsule().strokeBorder(TerminalTheme.ink.opacity(0.08)))
            }
        }
    }
    private var settingsButton: some View {
        Button { showRadioSettings = true } label: {
            Label(AuthCopy.interface("Radio settings", language: language), systemImage: "slider.horizontal.3").font(.system(size: 11)).frame(minHeight: 44)
        }.buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
    }
    private func published(_ story: Story) -> String {
        let time = story.value["published"].number
        guard time > 0 else { return AuthCopy.interface("Publication time unknown", language: language) }
        return Date(timeIntervalSince1970: time).formatted(.relative(presentation: .named).locale(Locale(identifier: language)))
    }
    /// Mac: picture at the left, words and actions beside it. A playing video takes the whole width above its words.
    private func storyRow(_ story: Story, wide: Bool) -> some View {
        let video = FeedVideoReference.parse(story.value["url"].text)
        let picture = wide && (video != nil || !FeedStoryImage.parse(story.value).isEmpty)
        let open = playingStory == story.id
        let layout = picture && !open ? AnyLayout(HStackLayout(alignment: .top, spacing: 20)) : AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
        return layout {
            if picture {
                Group {
                    if let video { FeedVideoCard(video: video, onOpen: { model.learnFeed(story.value, action: "read") }, onPlaying: { playingStory = $0 ? story.id : nil }) }
                    else { FeedStoryImages(item: story.value, tile: CGSize(width: 286, height: 169)) }
                }.frame(maxWidth: open ? .infinity : 286)
            }
            storyText(story, symbol: !Duet.desk, media: !picture)
        }
    }
    private func storyText(_ story: Story, symbol: Bool, media: Bool) -> some View {
        HStack(alignment: .top, spacing: 12) {
            if symbol { Image(systemName: story.symbol).font(.system(size: 14)).foregroundStyle(TerminalTheme.accent)
                .frame(width: 28, height: 28).background(TerminalTheme.accent.opacity(0.06), in: Circle()) }
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(story.source + " · " + published(story)).font(Duet.ui(12)).lineLimit(1)
                    Spacer()
                    GuDuuMenu {
                        Button(AuthCopy.interface("Not interested · Show less", language: language)) { model.learnFeed(story.value, action: "hide") }
                            .disabled(!model.feedLearning.enabled)
                        Button(AuthCopy.interface("Why this: ", language: language) + (model.feedMatchesProfile(story.value) ? AuthCopy.interface("Matches shared AI interests", language: language) : model.feedLearning.enabled && model.effectiveFeedLearning.score(story.value) > 0 ? AuthCopy.interface("Related to topics or sources you opened or saved", language: language) : AuthCopy.interface("Recent content from your selected sources", language: language))) {}.disabled(true)
                    } label: { Image(systemName: "ellipsis").frame(width: 32, height: 32) }
                        .accessibilityLabel(AuthCopy.interface("Recommendation options", language: language))
                }.foregroundStyle(.secondary)
                if !story.value["author"].text.isEmpty { Text(story.value["author"].text).font(Duet.ui(12)).foregroundStyle(.secondary) }
                Text(story.title).font(.system(size: 20, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                if !story.summary.isEmpty { Text(story.summary).font(Duet.ui(16)).foregroundStyle(TerminalTheme.ink.opacity(0.75)).lineSpacing(3).lineLimit(Duet.desk ? 4 : nil).fixedSize(horizontal: false, vertical: true) }
                if !media { EmptyView() }
                else if let video = FeedVideoReference.parse(story.value["url"].text) { FeedVideoCard(video: video, onOpen: { model.learnFeed(story.value, action: "read") }) }
                else { FeedStoryImages(item: story.value) }
                if model.feedFromCache || story.value["stale"] == .bool(true) { Text(AuthCopy.interface("Cached · May not be current", language: language)).font(Duet.ui(11)).foregroundStyle(.secondary) }
                HStack(spacing: 18) {
                    Button { Task { await model.setFeedBookmark(story.value, saved: !model.feedIsSaved(story.value["url"].text)) } } label: {
                        Label(model.feedIsSaved(story.value["url"].text) ? AuthCopy.interface("Saved", language: language) : AuthCopy.interface("FeedViews.Save", language: language), systemImage: model.feedIsSaved(story.value["url"].text) ? "heart.fill" : "heart")
                    }.disabled(model.feedBookmarksBusy || !model.feedBookmarksLoaded || FeedBookmark.key(story.value["url"].text) == nil)
                        .accessibilityIdentifier("feed.bookmark." + story.id)
                    Button { Task {
                        await model.openAI()
                        let content = AuthCopy.interface("I'd like to discuss this update: ", language: language) + story.title + "\n" + (story.url?.absoluteString ?? "")
                        let previous = model.draft; model.writeDraft(previous.isEmpty ? content : previous + "\n\n" + content)
                    } } label: { Label(AuthCopy.interface("FeedViews.Discuss", language: language), systemImage: "bubble.left") }
                    if story.url != nil {
                        Button { model.learnFeed(story.value, action: "read"); readingStory = story } label: { Label(AuthCopy.interface("View", language: language), systemImage: "doc.text.magnifyingglass") }
                        Button { forwardingStory = story } label: { Label(AuthCopy.interface("Forward", language: language), systemImage: "arrowshape.turn.up.right") }
                    }
                }.font(Duet.ui(12)).buttonStyle(.plain).foregroundStyle(Duet.desk ? TerminalTheme.secondary : TerminalTheme.accent).frame(minHeight: 44)
            }
        }
    }
    private var composerPreview: some View {
        VStack(alignment: .leading, spacing: 8) {
            PersonalComposerRow {
                PersonalComposerField(placeholder: AuthCopy.interface("Search news and social updates…", language: language), text: $feedDraft, focused: $feedInputFocused)
                    .padding(.leading, 14).accessibilityIdentifier("feed.draft")
                Button { query = feedDraft.trimmingCharacters(in: .whitespacesAndNewlines); feedInputFocused = false } label: {
                    PersonalComposerAction(enabled: !feedDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }.buttonStyle(.plain).disabled(feedDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .accessibilityLabel(AuthCopy.interface("Search updates", language: language)).accessibilityIdentifier("feed.send")
            }.modifier(PersonalComposerSurface(focused: feedInputFocused))
        }.frame(maxWidth: Duet.desk ? Duet.pageWidth : nil).padding(.horizontal, Duet.desk ? 28 : 20).padding(.top, 10).padding(.bottom, Duet.desk ? 18 : 12).frame(maxWidth: .infinity).background(TerminalTheme.background)
    }
    private var radioSettings: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Capsule().fill(TerminalTheme.ink.opacity(0.18)).frame(width: 36, height: 4).frame(maxWidth: .infinity)
                HStack {
                    Text("// radio_settings").font(.system(size: 14, design: .monospaced))
                    Spacer()
                    Button { showRadioSettings = false } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }
                        .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("FeedViews.Close", language: language))
                }
                settingRow(AuthCopy.interface("Host", language: language), "GuDuu + " + AuthCopy.interface("your AI companion", language: language))
                settingRow(AuthCopy.interface("Voice", language: language), AuthCopy.interface("Natural · Lo-fi background", language: language))
                settingRow(AuthCopy.interface("Discussion", language: language), AuthCopy.interface("Two hosts, different perspectives", language: language))
                settingRow(AuthCopy.interface("Interests", language: language), AuthCopy.interface("Personal AI, tech, products", language: language))
                settingRow(AuthCopy.interface("Sources", language: language), AuthCopy.interface("News, social media, saved stories", language: language))
                GuDuuToggle(isOn: .constant(false)) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(AuthCopy.interface("Morning auto-generation", language: language))
                        Text(AuthCopy.interface("Choose time and duration · Coming soon", language: language)).font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }.font(.system(size: 13)).disabled(true)
                Text(AuthCopy.interface("Settings preview only. No preferences saved or schedule enabled.", language: language))
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }.padding(20)
        }.dawnCard(legacyRadius: 22)
            .overlay(RoundedRectangle(cornerRadius: 22).strokeBorder(TerminalTheme.ink.opacity(0.08)))
    }
    private func settingRow(_ title: String, _ value: String) -> some View {
        HStack(alignment: .top) {
            Text(title).frame(width: 90, alignment: .leading)
            Text(value).frame(maxWidth: .infinity, alignment: .leading)
            Image(systemName: "chevron.right").font(.system(size: 10))
        }.font(.system(size: 13)).foregroundStyle(TerminalTheme.ink.opacity(0.35))
    }
}


extension NodeJSON { var dictionaryIDForFeed: String { self["url"].text } }


struct FeedPreferencesEditor: View {
    @AppStorage("guduu.auth.language") private var interfaceLanguage = "zh-Hant"
    let model: HomeModel
    var openConnectors: () -> Void = {}
    @Environment(\.dismiss) private var dismiss
    @State private var sources = Set<String>()
    @State private var ready = false
    @State private var isSaving = false
    @State private var selectedTab = "sources"
    @State private var languages = Set<String>()
    @State private var videos: [NodeJSON] = []
    @State private var addingVideo = false
    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                GuDuuSegmented(AuthCopy.interface("Preference category", language: interfaceLanguage), selection: $selectedTab, options: [("sources", AuthCopy.interface("FeedViews.Sources.2", language: interfaceLanguage)), ("languages", AuthCopy.interface("Languages", language: interfaceLanguage))])
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .accessibilityIdentifier("feed.preferences.tabs")
                Form {
                if selectedTab == "sources" {
                Section(AuthCopy.interface("Sources", language: interfaceLanguage)) {
                    ForEach(HomeModel.feedSourceOptions.filter { !$0.0.hasPrefix("interest-") }, id: \.0) { source in
                        GuDuuToggle(AuthCopy.interface(source.1, language: interfaceLanguage), isOn: Binding(get: { sources.contains(source.0) }, set: { if $0 { sources.insert(source.0) } else { sources.remove(source.0) } }))
                            .disabled(source.0 == "youtube-subscriptions" && !model.googleConnection["youtube_readable"].flag)
                    }
                    FeatureHelp(text: AuthCopy.interface("Choose at least one source. Radio you generate manually uses the filtered Feed. New schedules can start from these preferences; existing schedules are not changed.", language: interfaceLanguage)).font(.footnote).foregroundStyle(.secondary)
                }
                Section(AuthCopy.interface("YouTube and Bilibili", language: interfaceLanguage)) {
                    Label(AuthCopy.interface("YouTube public picks", language: interfaceLanguage), systemImage: "play.rectangle").foregroundStyle(.secondary)
                    Label(model.googleConnection["youtube_readable"].flag ? AuthCopy.interface("My YouTube subscriptions · Connected", language: interfaceLanguage) : AuthCopy.interface("My YouTube subscriptions · Authorize in Connectors", language: interfaceLanguage), systemImage: "person.crop.circle").foregroundStyle(.secondary)
                    Button(AuthCopy.interface("Manage Google and X accounts in Connectors", language: interfaceLanguage), action: openConnectors)
                    FeatureHelp(text: AuthCopy.interface("Feed shares accounts and authorization with Connectors; you do not sign in here. Manage Google/YouTube, X and others in Connectors. Reading YouTube subscriptions depends on that connection. Public picks come from the public channels of Google for Developers, TED and NASA, need no Google authorization, and can be chosen under Sources. They are not your personal YouTube recommendations. You can also add videos manually.", language: interfaceLanguage)).font(.footnote).foregroundStyle(.secondary)
                }
                Section(AuthCopy.interface("Videos you add", language: interfaceLanguage)) {
                    ForEach(videos, id: \.dictionaryIDForFeed) { video in
                        HStack { VStack(alignment: .leading) { Text(video["title"].text); Text(FeedCustomVideo.sourceLabel(video, language: interfaceLanguage)).font(.caption).foregroundStyle(.secondary) }; Spacer(); Button(role: .destructive) { videos.removeAll { $0["id"] == video["id"] } } label: { Image(systemName: "trash") } }
                    }
                    Button { addingVideo = true } label: { Label(AuthCopy.interface("Add a YouTube or Bilibili video", language: interfaceLanguage), systemImage: "plus") }.disabled(videos.count >= 30)
                    FeatureHelp(text: AuthCopy.interface("Add links to specific videos, up to 30. Authorize YouTube subscriptions in Connectors. Links you add do not update automatically, and shortened URLs are not supported yet. Save your preferences after adding.", language: interfaceLanguage)).font(.footnote).foregroundStyle(.secondary)
                }
                Section(AuthCopy.interface("Not available yet", language: interfaceLanguage)) {
                    Label(AuthCopy.interface("Connect private social accounts", language: interfaceLanguage), systemImage: "person.crop.circle").foregroundStyle(.tertiary)
                    Label(AuthCopy.interface("Add a custom website or RSS", language: interfaceLanguage), systemImage: "link").foregroundStyle(.tertiary)
                }
                } else {
                Section(AuthCopy.interface("Content languages", language: interfaceLanguage)) {
                    GuDuuToggle(AuthCopy.interface("Any language", language: interfaceLanguage), isOn: Binding(get: { languages.isEmpty }, set: { languages = $0 ? [] : ["zh-Hant"] }))
                    ForEach(FeedContentLanguage.options, id: \.0) { option in
                        GuDuuToggle(AuthCopy.interface(option.1, language: interfaceLanguage), isOn: Binding(get: { languages.contains(option.0) }, set: { if $0 { languages.insert(option.0) } else { languages.remove(option.0) } }))
                    }
                    FeatureHelp(text: AuthCopy.interface("Choose one or more. Language is detected from the title and summary; only selected languages are shown, and unrecognized content is left out by default. Videos are filtered by the language you set; audio is not translated or recognized. This does not change the interface or radio language.", language: interfaceLanguage)).font(.footnote).foregroundStyle(.secondary)
                }
                }
                if let error = model.feedPreferencesError {
                    GuDuuNotice(error)
                    Button(AuthCopy.interface("Reload", language: interfaceLanguage)) { Task { await load() } }
                }

            }.disabled((!ready && model.feedPreferencesError == nil) || model.feedPreferencesBusy || model.feedLearningSyncBusy || isSaving).scrollContentBackground(.hidden).background(TerminalTheme.background)
            }
                .guduuSheetBar(AuthCopy.interface("Feed preferences", language: interfaceLanguage)) {
                    Button(AuthCopy.interface("Cancel", language: interfaceLanguage)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(isSaving).accessibilityIdentifier("feed.preferences.cancel")
                } trailing: {
                Button {
                    guard !isSaving else { return }; isSaving = true
                    Task {
                        defer { isSaving = false }
                        if await model.saveFeedPreferences(keywords: model.feedKeywords, sources: sources, languages: languages, customVideos: videos) { dismiss() }
                    }
                } label: {
                    if isSaving { TerminalLoading().accessibilityLabel(AuthCopy.interface("Saving preferences", language: interfaceLanguage)) } else { Text(AuthCopy.interface("Save preferences", language: interfaceLanguage)) }
                }.buttonStyle(GuDuuBarButtonStyle(role: .primary))
                    .disabled(isSaving || !ready || model.feedPreferencesBusy || sources.isEmpty)
                    .accessibilityIdentifier("feed.preferences.save")
                }
                .task { await load() }
        }.tint(TerminalTheme.accent).interactiveDismissDisabled(isSaving)
            .sheet(isPresented: $addingVideo) { FeedVideoEditor { value in videos.removeAll { $0["id"] == value["id"] }; videos.insert(value, at: 0) } }
    }
    private func load() async {
        guard !Task.isCancelled else { return }
        async let interests: Void = model.refreshAI()
        await model.refreshFeedPreferences()
        guard !Task.isCancelled else { return }
        ready = model.feedPreferencesLoaded && model.feedPreferencesError == nil
        if ready { sources = model.feedSourceIDs; languages = model.feedLanguages; videos = model.feedCustomVideos }
        await interests
    }
}
