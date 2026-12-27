// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WebKit
import AVKit
import SafariServices
import UniformTypeIdentifiers
import ImageIO

struct RadioGenerationControls<Content: View>: View {
    let model: HomeModel
    let content: Content
    init(model: HomeModel, @ViewBuilder content: () -> Content) {
        self.model = model
        self.content = content()
    }
    @State private var previews: [NodeJSON] = []
    @State private var showPreview = false
    @State private var previewError = false
    @State private var mode: String?
    @State private var showHistory = false
    @State private var showSettings = false
    /// A brief connection loss keeps the full card, so a playing episode is not cut off.
    @State private var wasConnected = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if model.radioGenerator.connected || wasConnected {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Label("GuDuu Radio", systemImage: "waveform").font(.system(size: 12, weight: .medium))
                        Spacer()
                        radioMenu
                    }.foregroundStyle(TerminalTheme.accent)
                    content
                    Divider().overlay(TerminalTheme.accent.opacity(0.08))
                    HStack(spacing: 8) {
                        Button { showHistory = true } label: {
                            Label(AuthCopy.interface("Episodes", language: language), systemImage: "clock.arrow.circlepath")
                                .frame(minHeight: 44)
                        }.accessibilityIdentifier("radio.history")
                        Spacer(minLength: 8)
                        GuDuuMenu {
                            GuDuuMenuNote {
                                Label(model.radioGenerator.connected ? AuthCopy.interface("NotebookLM connected", language: language) : AuthCopy.interface("NotebookLM disconnected", language: language), systemImage: "desktopcomputer")
                                if let job = model.radioGenerator.jobs.first {
                                    Text(job["title"].text)
                                    Text(status(job))
                                }
                            }
                            Divider()
                            Button { Task { await model.refreshRadioGeneration() } } label: {
                                Label(AuthCopy.interface("Refresh radio status", language: language), systemImage: "arrow.clockwise")
                            }
                            Button { showSettings = true } label: {
                                Label(AuthCopy.interface("Connection details", language: language), systemImage: "slider.horizontal.3")
                            }
                        } label: {
                            Image(systemName: "desktopcomputer")
                                .overlay(alignment: .bottomTrailing) {
                                    Image(systemName: model.radioGenerator.active != nil ? "clock.fill" : model.radioGenerator.connected ? "checkmark.circle.fill" : "minus.circle.fill")
                                        .font(.system(size: 9)).foregroundStyle(connectionStatusColor)
                                        .background(TerminalTheme.panel, in: Circle()).offset(x: 4, y: 3)
                                }.frame(width: 44, height: 44)
                        }.accessibilityLabel(AuthCopy.interface("Mac connection and radio status", language: language))
                            .accessibilityValue(connectionStatusText)
                            .guduuHelp(connectionStatusText).accessibilityIdentifier("radio.connectionStatus")
                        Button { Task { await model.loadResource("Schedules") } } label: {
                            Image(systemName: "clock.badge.checkmark").frame(width: 44, height: 44)
                        }.accessibilityLabel(AuthCopy.interface("Radio schedules", language: language))
                            .guduuHelp(AuthCopy.interface("Radio schedules", language: language)).accessibilityIdentifier("radio.schedules")

                    }.font(.system(size: 13)).buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
                }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                    .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(TerminalTheme.accent.opacity(0.18)))
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) { entryButtons }
                    VStack(alignment: .leading, spacing: 10) { entryButtons }
                }
                if !model.radioGenerator.connected {
                    Text(AuthCopy.interface("Connect NotebookLM in Radio settings to enable generation.", language: language))
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                }
            } else { connectCard }
            if previewError { Text(AuthCopy.interface("Could not load public previews. Refresh from the radio menu.", language: language)).font(.caption).foregroundStyle(.secondary) }
            if let error = model.radioGenerator.error { GuDuuNotice(error) }
        }.task { await loadPreviews() }
        .onChange(of: model.radioGenerator.connected, initial: true) { _, value in if value { wasConnected = true } }
        .sheet(isPresented: $showPreview) { RadioPublicPreview(items: previews) }
        .fullScreenCover(isPresented: $showSettings) { RadioSettingsView(model: model) }
        .sheet(isPresented: Binding(get: { mode != nil }, set: { if !$0 { mode = nil } })) {
            RadioSourceComposer(model: model, mode: mode ?? "selected")
        }.sheet(isPresented: $showHistory) {
            NavigationStack {
                ScrollView {
                    LazyVStack(spacing: 16) {
                        if model.radioLibrary.isEmpty {
                            ContentUnavailableView(AuthCopy.interface("No episodes yet", language: language), systemImage: "waveform", description: Text(AuthCopy.interface("Completed episodes appear here and in Library.", language: language)))
                        }
                        ForEach(model.radioLibrary, id: \.dictionaryID) { episode in
                            NavigationLink(value: episode["id"].text) {
                                HStack { VStack(alignment: .leading, spacing: 8) {
                                    Text(episode["title"].text).font(.headline)
                                    Text(AuthCopy.format("%1$@ sources", language: language, String(Int(episode["source_count"].number)))).font(.caption).foregroundStyle(.secondary)
                                }; Spacer(); Image(systemName: "chevron.right") }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
                            }.buttonStyle(.plain)
                        }
                    }.padding(20)
                }.background(TerminalTheme.background)
                    .guduuSheetBar(AuthCopy.interface("Episodes", language: language)) { EmptyView() } trailing: {
                        Button(AuthCopy.interface("RadioSourceViews.Done", language: language)) { showHistory = false }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                    }
                    .navigationDestination(for: String.self) { id in RadioHistoryEpisode(model:model,id:id) }
            }
        }
    }
    private var connectionStatusText: String {
        let connection = model.radioGenerator.connected ? AuthCopy.interface("NotebookLM connected", language: language) : AuthCopy.interface("NotebookLM disconnected", language: language)
        guard let job = model.radioGenerator.jobs.first else { return connection }
        return connection + " · " + status(job)
    }
    private var connectionStatusColor: Color {
        if model.radioGenerator.active != nil { return .orange }
        if let job = model.radioGenerator.jobs.first, ["failed", "needs_review"].contains(job["status"].text) { return TerminalTheme.error }
        return model.radioGenerator.connected ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.35)
    }
    private func loadPreviews() async {
        previewError = false
        guard let host = model.api.configuration.origin.host else { return }
        var components = URLComponents(string: "https://oem.guduu.co/api/public/radio-preview")!
        components.queryItems = [URLQueryItem(name: "domain", value: host)]
        let session = URLSession(configuration: .ephemeral)
        defer { session.invalidateAndCancel() }
        do {
            var request = URLRequest(url: components.url!); request.timeoutInterval = 15
            let (data, response) = try await session.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200, data.count < 64000 else { previewError = true; return }
            let value = try JSONDecoder().decode(NodeJSON.self, from: data)
            previews = value["items"].items.prefix(8).filter { item in
                UUID(uuidString: item["id"].text) != nil && !item["title"].text.isEmpty && URL(string: item["audio_url"].text)?.scheme == "https" && item["enabled"].flag
            }
        } catch { previewError = true }
    }
    private var radioMenu: some View {
        GuDuuMenu {
            Button { showSettings = true } label: { Label(AuthCopy.interface("Radio settings", language: language), systemImage: "slider.horizontal.3") }
            Button { showHistory = true } label: { Label(AuthCopy.interface("Episodes", language: language), systemImage: "clock.arrow.circlepath") }
            Button { Task { await loadPreviews() } } label: { Label(AuthCopy.interface("Refresh previews", language: language), systemImage: "arrow.clockwise") }
            Button { Task { await model.loadResource("Schedules") } } label: { Label(AuthCopy.interface("Radio schedules", language: language), systemImage: "clock") }
        } label: { Image(systemName: "ellipsis").frame(width: 44, height: 36) }
            .accessibilityLabel(AuthCopy.interface("Radio menu", language: language)).accessibilityIdentifier("radio.menu")
    }
    /// Until NotebookLM is connected the radio is one short row, so the updates below stay on the first screen.
    private var connectCard: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: "waveform").font(.system(size: 17)).foregroundStyle(TerminalTheme.accent)
                    .frame(width: 40, height: 40).background(TerminalTheme.accent.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                VStack(alignment: .leading, spacing: 3) {
                    Text(AuthCopy.interface("Your personal radio", language: language)).font(Duet.ui(15).weight(.semibold))
                    Text(model.radioGenerator.jobs.first.map(status) ?? AuthCopy.interface("Connect NotebookLM on Mac to use radio across devices.", language: language))
                        .font(Duet.ui(12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Button { showSettings = true } label: {
                        Text(AuthCopy.interface("Connection details", language: language)).font(Duet.ui(13).weight(.medium))
                            .foregroundStyle(TerminalTheme.accent).padding(.vertical, 6).padding(.trailing, 24).contentShape(Rectangle())
                    }.buttonStyle(.plain).accessibilityIdentifier("radio.connect")
                }.frame(maxWidth: .infinity, alignment: .leading)
                radioMenu.foregroundStyle(.secondary)
            }
            if !previews.isEmpty {
                Button { showPreview = true } label: {
                    Label(AuthCopy.interface("RadioSourceViews.Preview", language: language), systemImage: "play.circle").font(.system(size: 13, weight: .medium))
                        .frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
            }
        }.padding(.leading, 14).padding(.trailing, 6).padding(.top, 14).padding(.bottom, 8)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(TerminalTheme.ink.opacity(0.08)))
    }
    private var entryButtons: some View {
        Group {
            Button { mode = "feed" } label: { Label(AuthCopy.interface("Generate from my Feed", language: language), systemImage: "newspaper").frame(minHeight: 44).padding(.horizontal, 12) }
                .background(model.radioGenerator.canGenerate ? TerminalTheme.button : TerminalTheme.ink.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
                .foregroundStyle(model.radioGenerator.canGenerate ? TerminalTheme.buttonInk : TerminalTheme.ink.opacity(0.3))
                .disabled(!model.radioGenerator.canGenerate).accessibilityIdentifier("radio.fromFeed")
            Button { mode = "selected" } label: { Label(AuthCopy.interface("Generate from my sources", language: language), systemImage: "doc.badge.plus").frame(minHeight: 44).padding(.horizontal, 12) }
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                .disabled(!model.radioGenerator.canGenerate).accessibilityIdentifier("radio.fromSources")
        }.buttonStyle(.plain).font(.system(size: 13, weight: .medium))
    }
    private func status(_ job: NodeJSON) -> String {
        switch job["status"].text {
        case "queued": AuthCopy.interface("Queued", language: language)
        case "preparing": AuthCopy.interface("Importing confirmed sources…", language: language)
        case "generating","waiting": AuthCopy.interface("NotebookLM is generating the two-host episode…", language: language)
        case "downloading": AuthCopy.interface("Downloading episode…", language: language)
        case "completed": model.radioLibrary.contains(where: { $0["id"].text == job["id"].text }) ? AuthCopy.interface("Completed and synced", language: language) : AuthCopy.interface("Generated; syncing to GuDuu…", language: language)
        case "needs_review": AuthCopy.interface("Result needs review; generation was not replayed.", language: language)
        default: AuthCopy.interface("Generation did not finish. Check the connection or NotebookLM account.", language: language)
        }
    }
}

extension NodeJSON { var dictionaryID: String { self["id"].text } }

struct RadioSourceComposer: View {
    let model: HomeModel
    let mode: String
    @Environment(\.dismiss) private var dismiss
    @State private var title = AuthCopy.interface("My two-host radio", language: AuthCopy.language)
    @State private var outputLanguage = "zh_Hans"
    @State private var topic = ""
    @State private var selected: [RadioSource] = []
    @State private var link = ""
    @State private var materialTitle = ""
    @State private var pasted = ""
    @State private var review = false
    @State private var jobID = UUID()
    @State private var warning: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var canReview: Bool { (1...8).contains(selected.count) && selected.allSatisfy(\.valid) && !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && title.count <= 160 && topic.count <= 1000 && selected.reduce(0, { $0 + $1.text.count }) <= 12000 }
    private var feedSources: [RadioSource] {
        var seen = Set<String>()
        return model.preferredFeedItems.compactMap { item in
            let url = item["url"].text
            let source = RadioSource(kind: "url", title: item["title"].text, url: url)
            guard source.valid, seen.insert(url).inserted else { return nil }; return source
        }.prefix(30).map { $0 }
    }
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text(review ? AuthCopy.interface("Confirm episode sources", language: language) : mode == "feed" ? AuthCopy.interface("Select from your Feed", language: language) : AuthCopy.interface("Add the sources you want to hear", language: language))
                        .font(.system(size: 24, weight: .semibold))
                    if !review {
                        VStack(alignment: .leading, spacing: 12) {
                            TextField(AuthCopy.interface("Episode title", language: language), text: $title).accessibilityIdentifier("radio.title")
                            TextField(AuthCopy.interface("Focus for this episode (optional)", language: language), text: $topic, axis: .vertical).lineLimit(2...4).accessibilityIdentifier("radio.topic")
                            GuDuuPicker(AuthCopy.interface("Episode language", language: language), selection: $outputLanguage,
                                        options: [("zh_Hans", AuthCopy.interface("Mandarin Chinese", language: language)), ("zh_Hant", "繁體中文"), ("en", "English"), ("ja", "日本語"), ("ko", "한국어")], showsTitle: true).accessibilityIdentifier("radio.language")
                        }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        if mode == "feed" {
                            Text(AuthCopy.interface("Choose up to eight public news or social sources from the current Feed. The full Feed is never sent automatically.", language: language))
                                .font(.system(size: 13)).foregroundStyle(.secondary)
                            if feedSources.isEmpty { Text(AuthCopy.interface("No sources available. Refresh your Feed first.", language: language)) }
                            ForEach(feedSources, id: \.url) { source in
                                Button {
                                    if let index = selected.firstIndex(where: { $0.url == source.url }) { selected.remove(at: index) }
                                    else if selected.count < 8 { selected.append(source) }
                                } label: {
                                    HStack(alignment: .top, spacing: 12) {
                                        Image(systemName: selected.contains(where: { $0.url == source.url }) ? "checkmark.circle.fill" : "circle").foregroundStyle(TerminalTheme.accent)
                                        VStack(alignment: .leading, spacing: 6) {
                                            Text(source.title).font(.system(size: 15)).multilineTextAlignment(.leading)
                                            Text(URL(string: source.url)?.host ?? source.url).font(.caption).foregroundStyle(.secondary)
                                        }
                                        Spacer(minLength: 0)
                                    }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                                }.buttonStyle(.plain)
                            }
                        } else { sourceEditor }
                    }
                    if review {
                        Text(title).font(.system(size: 18, weight: .medium))
                        Text(AuthCopy.interface("Episode language: ", language: language) + (["zh_Hans":AuthCopy.interface("Mandarin Chinese", language: language), "zh_Hant":"繁體中文", "en":"English", "ja":"日本語", "ko":"한국어"][outputLanguage] ?? outputLanguage)).font(.subheadline)
                        if !topic.isEmpty { Text(topic).font(.system(size: 14)).foregroundStyle(.secondary) }
                        Text(AuthCopy.interface("Only the sources below will be sent to your connected NotebookLM to generate a two-host episode in your selected language. Other chats and notes are not accessed. This uses your NotebookLM quota. During testing, each account can generate up to 5 episodes per 24 hours.", language: language))
                            .font(.system(size: 14)).padding(14).background(TerminalTheme.button.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                    }
                    if mode != "feed" || review {
                        Text(AuthCopy.interface("Selected sources", language: language) + " · \(selected.count)/8").font(.system(size: 14, weight: .semibold))
                        ForEach(selected) { source in
                            VStack(alignment: .leading, spacing: 8) {
                                HStack { Text(source.title).font(.system(size: 15, weight: .medium)); Spacer()
                                    if !review { Button { selected.removeAll { $0.id == source.id } } label: { Image(systemName: "xmark.circle").frame(width: 44,height: 44) }.accessibilityLabel(AuthCopy.interface("Remove source", language: language)) }
                                }
                                if source.kind == "url", let url = URL(string: source.url) { Link(source.url, destination: url).font(.caption).lineLimit(3) }
                                else { Text(source.text).font(.system(size: 13)).lineLimit(review ? nil : 4).textSelection(.enabled) }
                            }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        }
                    }
                    if let message = model.radioGenerator.validationMessage { GuDuuNotice(message) }
                    if let warning { GuDuuNotice(warning) }
                    if let error = model.radioGenerator.error { GuDuuNotice(error) }
                }.padding(20).frame(maxWidth: 760).frame(maxWidth: .infinity)
            }.background(TerminalTheme.background)
                .safeAreaInset(edge: .bottom) {
                    Button {
                        if !review { review = true; return }
                        Task { if await model.radioGenerator.submit(id: jobID, title: title.trimmingCharacters(in: .whitespacesAndNewlines), topic: topic, mode: mode, sources: selected, language: outputLanguage) { dismiss() } }
                    } label: {
                        HStack { if model.radioGenerator.busy { TerminalLoading(color: TerminalTheme.buttonInk) }; Text(review ? AuthCopy.interface("Confirm sources and generate", language: language) : AuthCopy.interface("Next: review sources", language: language)) }.frame(maxWidth: .infinity).frame(height: 48)
                    }.buttonStyle(.plain).foregroundStyle(TerminalTheme.buttonInk)
                        .background(canReview ? TerminalTheme.button : TerminalTheme.button.opacity(0.3), in: RoundedRectangle(cornerRadius: 12))
                        .disabled(!canReview || model.radioGenerator.busy || !model.radioGenerator.canGenerate)
                        .accessibilityIdentifier(review ? "radio.confirmGenerate" : "radio.reviewSources")
                        .padding(20).background(TerminalTheme.background)
                }
                .guduuSheetBar("") {
                    Button(review ? AuthCopy.interface("Back", language: language) : AuthCopy.interface("RadioSourceViews.Cancel", language: language)) { if review { review = false } else { dismiss() } }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(model.radioGenerator.busy)
                }.interactiveDismissDisabled(model.radioGenerator.busy)
        }.tint(TerminalTheme.accent)
    }
    private var sourceEditor: some View {
        VStack(alignment: .leading, spacing: 16) {
            TextField(AuthCopy.interface("Source title", language: language), text: $materialTitle).accessibilityIdentifier("radio.sourceTitle")
                .padding(12).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius: 10))
            TextField(AuthCopy.interface("Public webpage https://…", language: language), text: $link).textInputAutocapitalization(.never).autocorrectionDisabled().accessibilityIdentifier("radio.sourceURL")
                .padding(12).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius: 10))
            Button(AuthCopy.interface("Add webpage", language: language)) {
                let url = link.trimmingCharacters(in: .whitespacesAndNewlines)
                let source = RadioSource(kind:"url",title:materialTitle.isEmpty ? (URL(string: url)?.host ?? url) : materialTitle,url:url)
                guard source.valid, !selected.contains(where: { $0.url == url }) else { warning = AuthCopy.interface("Use a unique public HTTPS webpage.", language: language); return }
                selected.append(source); link = ""; materialTitle = ""; warning = nil
            }.disabled(selected.count >= 8 || link.isEmpty).accessibilityIdentifier("radio.addURL")
            Divider()
            TextField(AuthCopy.interface("Or paste your selected text…", language: language), text: $pasted, axis: .vertical).lineLimit(5...10).accessibilityIdentifier("radio.sourceText")
                .padding(12).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius: 10))
            Button(AuthCopy.interface("Add text", language: language)) {
                let source = RadioSource(kind:"text",title:materialTitle.isEmpty ? AuthCopy.interface("My supplied text", language: language) : materialTitle,text:pasted.trimmingCharacters(in: .whitespacesAndNewlines))
                guard source.valid, !selected.contains(where: { $0.kind == "text" && $0.text == source.text }) else { warning = AuthCopy.interface("Use 1–20,000 characters of unique text.", language: language); return }
                selected.append(source); pasted = ""; materialTitle = ""; warning = nil
            }.disabled(selected.count >= 8 || pasted.isEmpty).accessibilityIdentifier("radio.addText")
            Button(AuthCopy.interface("Import file · Coming soon", language: language)) {}.disabled(true)
        }.font(.system(size: 15))
    }
}

struct RadioEpisodeSources: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let episode: NodeJSON
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List {
                Text(episode["title"].text).font(.headline)
                if episode["sources"].items.isEmpty { Text(AuthCopy.interface("This episode has no source records yet.", language: language)).foregroundStyle(.secondary) }
                ForEach(Array(episode["sources"].items.enumerated()), id: \.offset) { _, source in
                    VStack(alignment: .leading, spacing: 8) {
                        Text(source["title"].text).font(.headline)
                        if let url = URL(string: source["url"].text), url.scheme == "https", url.host != nil {
                            Link(source["url"].text, destination: url).font(.caption)
                            if !source["text"].text.isEmpty { GuDuuDisclosure(AuthCopy.interface("Source excerpt used in this episode", language: language)) { Text(source["text"].text).font(.body).textSelection(.enabled) } }
                        } else {
                            Text(AuthCopy.interface("Text you supplied and confirmed", language: language)).font(.caption).foregroundStyle(.secondary)
                            if !source["text"].text.isEmpty { Text(source["text"].text).font(.body).textSelection(.enabled) }
                        }
                    }.padding(.vertical, 6)
                }
                FeatureHelp(text: AuthCopy.interface("These are the sources used when this episode was generated; they do not change when Feed updates. AI audio may contain mistakes, so rely on the original sources.", language: language)).font(.caption).foregroundStyle(.secondary)
            }.scrollContentBackground(.hidden).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Episode sources", language: language)) { EmptyView() } trailing: { Button(AuthCopy.interface("RadioSourceViews.Done", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .plain)) }
        }.tint(TerminalTheme.accent)
    }
}

struct RadioHistoryEpisode: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    let id: String
    /// Set when the episode opens on its own in a sheet rather than pushed from the list.
    var close: (() -> Void)? = nil
    @State private var episode: NodeJSON = .null
    @State private var failed = false
    var body: some View {
        ScrollView {
            if episode != .null { FeedRadioPlayer(episode:episode,api:model.api).padding(20) }
            else if failed { Text(AuthCopy.interface("Could not load the episode. Go back and try again.", language: language)).padding(20) }
            else { TerminalLoading().padding(20) }
        }.frame(maxWidth: .infinity).background(TerminalTheme.background)
        .guduuSheetBar(episode["title"].text) {
            if close == nil { GuDuuBarBackButton(title: AuthCopy.interface("Episodes", language: AuthCopy.language)) }
        } trailing: {
            if let close { Button(AuthCopy.interface("RadioSourceViews.Done", language: language), action: close).buttonStyle(GuDuuBarButtonStyle(role: .plain)) }
        }
        .task { do { episode = try await model.recordedRadioEpisode(id) } catch { failed = true } }
    }
}


/// Shared radio settings. Unsupported capabilities remain visibly unavailable.
struct RadioSettingsView: View {
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var showImport = false
    @State private var pendingSession: Data?
    @State private var showConsent = false
    @State private var confirmDisconnect = false
    @State private var connecting = false
    @State private var connectionError: String?
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var hostedAvailable: Bool { model.api.configuration.origin == AuthConfiguration.production.origin }
    private func importSession() async {
        guard !connecting, let data = pendingSession else { return }
        pendingSession = nil; connecting = true; connectionError = nil
        defer { connecting = false }
        do { try await model.radioGenerator.importMacSession(data) }
        catch { connectionError = AuthCopy.interface("Connection could not be confirmed. Refresh status first; if still disconnected, sign in again using the Mac assistant.", language: language) }
    }
    var body: some View {
        settingsContent
            .fileImporter(isPresented: $showImport, allowedContentTypes: [.json]) { result in
                do {
                    let url = try result.get()
                    let access = url.startAccessingSecurityScopedResource()
                    defer { if access { url.stopAccessingSecurityScopedResource() } }
                    guard let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 49152 else { throw AuthFailure.invalidResponse }
                    let data = try Data(contentsOf: url)
                    _ = try RadioMacConnection.session(data)
                    pendingSession = data; showConsent = true
                } catch { connectionError = AuthCopy.interface("Select a valid connection file from the Mac assistant.", language: language) }
            }
            .guduuDialog(AuthCopy.interface("Confirm cloud hosting", language: language), isPresented: $showConsent) {
                Button(AuthCopy.interface("RadioSourceViews.Cancel", language: language), role: .cancel) { pendingSession = nil }
                Button(AuthCopy.interface("Agree and connect", language: language)) { Task { await importSession() } }
            } message: {
                Text(AuthCopy.interface("This file contains a Google web session with account access. It will be encrypted in GuDuu cloud and bound to your current GuDuu account for background radio generation, shared with your phone and iPad. You can disconnect anytime. Delete the exported file after successful import.", language: language))
            }
            .guduuDialog(AuthCopy.interface("Disconnect NotebookLM?", language: language), isPresented: $confirmDisconnect) {
                Button(AuthCopy.interface("RadioSourceViews.Disconnect", language: language), role: .destructive) { Task { await model.radioGenerator.disconnect() } }
                Button(AuthCopy.interface("RadioSourceViews.Cancel", language: language), role: .cancel) {}
            } message: {
                Text(AuthCopy.interface("Your radio schedules will pause. Reconnecting needs the Mac app, and you then turn each schedule back on.", language: language))
            }
            .onDisappear { pendingSession = nil }
            .tint(TerminalTheme.accent)
    }
    private var settingsContent: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 4) {
                            Label("NotebookLM", systemImage: "link").font(.headline)
                            FeatureHelp(text: AuthCopy.interface("Sign in to NotebookLM in the Mac assistant's browser, then import its connection file in the Mac app. Cloud hosting encrypts the session. Your phone and iPad use the same GuDuu account without signing in to Google again. Reconnect on Mac if the session expires.", language: language))
                        }
                        Text(AuthCopy.interface("Connect on Mac, use across your devices.", language: language))
                        #if targetEnvironment(macCatalyst)
                        Button { showImport = true } label: {
                            Text(connecting ? AuthCopy.interface("Verifying connection…", language: language) : AuthCopy.interface("Import Mac connection", language: language)).frame(maxWidth: .infinity).frame(minHeight: 48)
                        }.buttonStyle(.plain)
                            .background(model.radioGenerator.macImportAvailable ? TerminalTheme.button : TerminalTheme.ink.opacity(0.06), in: RoundedRectangle(cornerRadius: 12))
                            .foregroundStyle(TerminalTheme.buttonInk)
                            .disabled(!hostedAvailable || !model.radioGenerator.macImportAvailable || connecting)
                            .accessibilityIdentifier("radio.importMacConnection")
                        Text(AuthCopy.interface("Pilot: first create a connection file using the separate Mac assistant.", language: language))
                            .font(.caption).foregroundStyle(.secondary)
                        #else
                        if !model.radioGenerator.connected {
                            Label(AuthCopy.interface("Connect using the Mac app", language: language), systemImage: "desktopcomputer")
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                        #endif
                        Button { Task { await model.radioGenerator.refresh() } } label: {
                            Label(AuthCopy.interface("Refresh connection status", language: language), systemImage: "arrow.clockwise")
                        }.frame(minHeight: 44).disabled(connecting)
                        Text(AuthCopy.interface("Generation and schedules run in the cloud; your Mac does not need to stay on.", language: language))
                            .font(.caption).foregroundStyle(.secondary)
                        if model.radioGenerator.connected {
                            Label(AuthCopy.interface("RadioSourceViews.NotebookLM connected", language: language), systemImage: "checkmark.circle")
                            Button(AuthCopy.interface("RadioSourceViews.Disconnect", language: language), role: .destructive) { confirmDisconnect = true }
                                .foregroundStyle(TerminalTheme.error).frame(minHeight: 44)
                        }
                        if let connectionError { Text(connectionError).font(.caption).foregroundStyle(.red) }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(18).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 4) {
                            Label(AuthCopy.interface("Program and schedule", language: language), systemImage: "clock").font(.headline)
                            FeatureHelp(text: AuthCopy.interface("Choose sources, focus and language before generating. Manage keywords and ready-by times in Schedules. Find past episodes in Library.", language: language))
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                        Button(AuthCopy.interface("Open schedule center", language: language)) {
                            dismiss(); Task { await model.loadResource("Schedules") }
                        }.frame(minHeight: 44)
                    }
                    VStack(alignment: .leading, spacing: 0) {
                        unavailable("list.bullet", AuthCopy.interface("Episode chapters", language: language), AuthCopy.interface("Jump between topics using verified audio timestamps.", language: language))
                        Divider().padding(.vertical, 12)
                        unavailable("mic", AuthCopy.interface("Ask about this episode", language: language), AuthCopy.interface("Pause, answer using episode sources, then resume.", language: language))
                        Divider().padding(.vertical, 12)
                        unavailable("music.note.list", AuthCopy.interface("Music interludes", language: language), AuthCopy.interface("Choose playlists, style and frequency. Music sources are not connected yet.", language: language))
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(18).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                }.padding(24).frame(maxWidth: 680)
                    .frame(maxWidth: .infinity)
            }.background(TerminalTheme.background)
                .task { await model.radioGenerator.refresh() }
                .guduuSheetBar(AuthCopy.interface("Radio settings", language: language)) { EmptyView() } trailing: {
                    Button(AuthCopy.interface("RadioSourceViews.Done", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                }

        }
    }
    private func unavailable(_ icon: String, _ title: String, _ detail: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).frame(width: 24)
            Text(title).font(.subheadline.weight(.medium))
            FeatureHelp(text: detail, title: title)
            Spacer(minLength: 8)
            Text(AuthCopy.interface("RadioSourceViews.Unavailable", language: language)).font(.caption)
        }.foregroundStyle(TerminalTheme.ink.opacity(0.4))
    }
}

struct FeedVideoEditor: View {
    @AppStorage("guduu.auth.language") private var interfaceLanguage = "zh-Hant"
    let save: (NodeJSON) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var title = ""
    @State private var summary = ""
    @State private var language = "zh-Hant"
    private var item: NodeJSON? { FeedCustomVideo.item(url: url.trimmingCharacters(in: .whitespacesAndNewlines), title: title, summary: summary, language: language) }
    var body: some View {
        NavigationStack {
            Form {
                Section(AuthCopy.interface("Video details", language: interfaceLanguage)) {
                    TextField(AuthCopy.interface("Full YouTube or Bilibili video URL", language: interfaceLanguage), text: $url).textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                    TextField(AuthCopy.interface("Title", language: interfaceLanguage), text: $title)
                    TextField(AuthCopy.interface("Description (optional)", language: interfaceLanguage), text: $summary, axis: .vertical).lineLimit(2...5)
                    GuDuuPicker(AuthCopy.interface("Content language", language: interfaceLanguage), selection: $language, options: FeedContentLanguage.options.map { ($0.0, AuthCopy.interface($0.1, language: interfaceLanguage)) }, showsTitle: true)
                    FeatureHelp(text: AuthCopy.interface("YouTube watch, youtu.be and Shorts links are supported. For Bilibili, paste the full link with its BV number. Playback depends on the source site and your region.", language: interfaceLanguage)).font(.footnote).foregroundStyle(.secondary)
                }
            }.scrollContentBackground(.hidden).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Add video", language: interfaceLanguage)) { Button(AuthCopy.interface("Cancel", language: interfaceLanguage)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)) } trailing: {
                    Button(AuthCopy.interface("RadioSourceViews.Add", language: interfaceLanguage)) { if let item { save(item); dismiss() } }.buttonStyle(GuDuuBarButtonStyle(role: .primary)).disabled(item == nil)
                }
        }.tint(TerminalTheme.accent)
    }
}

struct FeedStoryImages: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let item: NodeJSON
    /// Mac: the picture stands beside the story at a fixed size; more pictures scroll within it.
    var tile: CGSize? = nil
    private var images: [FeedStoryImage] { FeedStoryImage.parse(item) }
    var body: some View {
        if let tile, !images.isEmpty {
            ScrollView(.horizontal) {
                LazyHStack(spacing: 0) { ForEach(images) { thumbnail($0).frame(width: tile.width) } }.scrollTargetLayout()
            }.scrollIndicators(.hidden).scrollTargetBehavior(.paging).frame(width: tile.width, height: tile.height)
                .clipShape(RoundedRectangle(cornerRadius: 14))
        } else if images.count == 1, let image = images.first {
            thumbnail(image).frame(maxWidth: .infinity)
        } else if !images.isEmpty {
            ScrollView(.horizontal) {
                HStack(spacing: 10) {
                    ForEach(images) { thumbnail($0).frame(width: 240) }
                }
            }.scrollIndicators(.hidden)
        }
    }
    private func thumbnail(_ value: FeedStoryImage) -> some View {
        FeedCachedImage(url: value.url) { phase in
            switch phase {
            case .success(let image):
                image.resizable().scaledToFill().frame(maxWidth: .infinity).frame(height: tile?.height ?? 200)
                    .clipped().clipShape(RoundedRectangle(cornerRadius: 12))
                    .accessibilityLabel(value.alt.isEmpty ? AuthCopy.interface("Image from source", language: language) : value.alt)
            case .empty:
                RoundedRectangle(cornerRadius: 12).fill(TerminalTheme.ink.opacity(0.04))
                    .frame(height: tile?.height ?? 200).overlay(TerminalLoading()).accessibilityLabel(AuthCopy.interface("Loading image", language: language))
            default:
                RoundedRectangle(cornerRadius: 12).fill(TerminalTheme.ink.opacity(0.04))
                    .frame(height: tile?.height ?? 200).overlay(Image(systemName: "photo").foregroundStyle(.secondary))
            }
        }
    }
}

private struct FeedOfficialPage: Identifiable {
    let url: URL
    var id: String { url.absoluteString }
}

@MainActor
enum FeedYouTubeLauncher {
    static func open(_ video: FeedVideoReference,
                     attemptApp: (URL) async -> Bool,
                     openWeb: (URL) -> Void) async {
        guard video.provider == "youtube", let url = URL(string: video.canonical),
              FeedVideoReference.parse(video.canonical) == video else { return }
        if !(await attemptApp(url)) { openWeb(url) }
    }
}

struct FeedVideoCard: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let video: FeedVideoReference
    var onOpen: () -> Void = {}
    /// Tells a narrow place that the player opened, so it can give it the full width.
    var onPlaying: (Bool) -> Void = { _ in }
    @State private var playing = false
    @State private var openingYouTube = false
    @State private var officialPage: FeedOfficialPage?
    @Environment(\.openURL) private var openURL
    private func openOfficial(_ url: URL) {
        #if targetEnvironment(macCatalyst)
        openURL(url)
        #else
        officialPage = FeedOfficialPage(url: url)
        #endif
    }
    private func openYouTube() {
        guard !openingYouTube else { return }
        onOpen(); openingYouTube = true
        // Remove the embedded player before leaving, so audio cannot overlap.
        playing = false
        Task { @MainActor in
            await FeedYouTubeLauncher.open(video, attemptApp: { url in
                await UIApplication.shared.open(url, options: [.universalLinksOnly: true])
            }, openWeb: openOfficial)
            openingYouTube = false
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if playing {
                FeedVideoWebView(video: video, openOfficial: openOfficial)
                    .aspectRatio(16 / 9, contentMode: .fit)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                HStack {
                    Button(AuthCopy.interface("Close player", language: language)) { playing = false }
                    Spacer()
                    Button(video.provider == "youtube" ? AuthCopy.interface("Sign in to YouTube / official page", language: language) : AuthCopy.interface("Open official page", language: language)) {
                        if let url = URL(string: video.canonical) { openOfficial(url) }
                    }
                    FeatureHelp(text: AuthCopy.interface("Videos play inside the card, and the player has a full-screen control. If YouTube asks you to sign in, do so on the official page and keep watching there. Signing in there does not carry over to the embedded player, and the Google authorization for reading subscriptions is not a playback sign-in.", language: language))
                }.font(.caption)
            } else {
                Button { onOpen(); playing = true } label: { FeedVideoPoster(video: video) }
                    .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Play video", language: language))
            }
            if video.provider == "youtube" {
                HStack {
                    Button(action: openYouTube) {
                        Label(openingYouTube ? AuthCopy.interface("Opening…", language: language) : AuthCopy.interface("Open in YouTube", language: language), systemImage: "arrow.up.right.square")
                    }
                    .disabled(openingYouTube)
                    .accessibilityIdentifier("feed.video.openYouTube")
                    Spacer()
                    FeatureHelp(text: AuthCopy.interface("Opens in the YouTube app when possible, or on the official website if the app is not installed or cannot open. It uses YouTube's own sign-in, so you do not need to authorize GuDuu again.", language: language))
                }.font(.caption)
            }
        }.foregroundStyle(TerminalTheme.accent)
            .onChange(of: playing) { _, value in onPlaying(value) }
            .fullScreenCover(item: $officialPage) { page in
                FeedWebReader(url: page.url)
            }
    }
}

private struct FeedVideoWebView: UIViewRepresentable {
    let video: FeedVideoReference
    let openOfficial: (URL) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(openOfficial: openOfficial) }
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        // Keep third-party playback isolated from GuDuu identity and connector credentials.
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = .all
        let view = WKWebView(frame: .zero, configuration: config)
        view.scrollView.isScrollEnabled = false
        view.uiDelegate = context.coordinator
        view.navigationDelegate = context.coordinator
        let html = "<html><head><meta name='viewport' content='width=device-width, initial-scale=1'><meta name='referrer' content='strict-origin-when-cross-origin'></head><body style='margin:0;background:#f3f6ef'><iframe src='\(video.embed)' style='width:100%;height:100%;border:0' allow='fullscreen; encrypted-media; picture-in-picture' allowfullscreen referrerpolicy='strict-origin-when-cross-origin'></iframe></body></html>"
        view.loadHTMLString(html, baseURL: URL(string: FeedVideoReference.playerOrigin))
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {}
    static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
        view.uiDelegate = nil; view.navigationDelegate = nil
        view.stopLoading(); view.loadHTMLString("", baseURL: nil)
    }
    final class Coordinator: NSObject, WKUIDelegate, WKNavigationDelegate {
        let openOfficial: (URL) -> Void
        init(openOfficial: @escaping (URL) -> Void) { self.openOfficial = openOfficial }
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url, FeedVideoReference.isOfficialNavigation(url) { openOfficial(url) }
            return nil
        }
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            if let url = action.request.url, FeedVideoReference.isOfficialNavigation(url),
               (url.host == "accounts.google.com" && (url.path.contains("signin") || url.path.contains("ServiceLogin") || url.path.contains("oauth"))) || (action.targetFrame?.isMainFrame == true && action.navigationType == .linkActivated) {
                openOfficial(url)
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }
    }
}

/// Official source pages stay in the app on iPhone/iPad. Safari owns web login;
/// connector OAuth tokens are never injected into third-party websites.
struct FeedWebReader: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let url: URL
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        #if targetEnvironment(macCatalyst)
        NavigationStack {
            VStack(spacing: 0) {
                HStack {
                    Text(url.host ?? "").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Link(AuthCopy.interface("Open in browser", language: language), destination: url)
                }.padding()
                FeedSourceWebView(url: url)
            }.guduuSheetBar(AuthCopy.interface("View original", language: language)) { EmptyView() } trailing: { Button(AuthCopy.interface("RadioSourceViews.Done", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .plain)) }
        }.frame(minWidth: 600, minHeight: 600)
        #else
        FeedSafariReader(url: url).ignoresSafeArea()
            .presentationDetents([.large])
        #endif
    }
}

#if !targetEnvironment(macCatalyst)
private struct FeedSafariReader: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController {
        let config = SFSafariViewController.Configuration()
        config.entersReaderIfAvailable = FeedVideoReference.parse(url.absoluteString) == nil
        return SFSafariViewController(url: url, configuration: config)
    }
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
}
#else
private struct FeedSourceWebView: UIViewRepresentable {
    let url: URL
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        let view = WKWebView(frame: .zero, configuration: config)
        view.load(URLRequest(url: url))
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {}
    static func dismantleUIView(_ view: WKWebView, coordinator: ()) { view.stopLoading() }
}
#endif

private struct FeedVideoPoster: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let video: FeedVideoReference
    var body: some View {
                    Rectangle()
                        .fill(TerminalTheme.accent.opacity(0.07))
                        .aspectRatio(16 / 9, contentMode: .fit)
                        .overlay {
                            if video.provider == "youtube" {
                                FeedCachedImage(url: URL(string: "https://i.ytimg.com/vi/\(video.id)/mqdefault.jpg")) { phase in
                                    if let image = phase.image {
                                        image.resizable().scaledToFill()
                                    } else {
                                        VStack(spacing: 8) {
                                            Image(systemName: "video").font(.title)
                                            Text(phase.error == nil ? AuthCopy.interface("Loading preview…", language: language) : AuthCopy.interface("Preview unavailable; you can still play it", language: language)).font(.caption)
                                        }.foregroundStyle(TerminalTheme.ink.opacity(0.55))
                                    }
                                }
                            }
                        }
                        .clipped()
                        .overlay {
                            Image(systemName: "play.fill")
                                .font(.system(size: 24, weight: .semibold))
                                .foregroundStyle(.white)
                                .frame(width: 60, height: 60)
                                .background(.black.opacity(0.65), in: Circle())
                        }
                        .overlay(alignment: .bottomLeading) {
                            Text(video.provider == "youtube" ? "YouTube" : "Bilibili")
                                .font(.caption.weight(.semibold)).foregroundStyle(.white)
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(.black.opacity(0.65), in: Capsule()).padding(12)
                        }
                        .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}

struct RadioPublicPreview: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let items: [NodeJSON]
    @Environment(\.dismiss) private var dismiss
    @State private var player: AVPlayer?
    @State private var selected = ""
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 18) {
                    ForEach(items, id: \.dictionaryID) { item in
                        VStack(alignment: .leading, spacing: 12) {
                            HStack { Text(item["ads"].flag ? AuthCopy.interface("AD · Promoted content", language: language) : AuthCopy.interface("GuDuu · Product introduction", language: language)).font(.caption).foregroundStyle(.secondary); Spacer() }
                            Text(item["title"].text).font(.title3.bold())
                            if let cover = URL(string: item["cover_url"].text), cover.scheme == "https" {
                                AsyncImage(url: cover) { image in image.resizable().scaledToFit() } placeholder: { Color.clear }.frame(maxHeight: 160).clipped()
                            }
                            Button {
                                player?.pause()
                                if selected == item["id"].text { selected = ""; player = nil }
                                else if let url = URL(string: item["audio_url"].text) { selected = item["id"].text; player = AVPlayer(url: url); player?.play() }
                            } label: { Label(selected == item["id"].text ? AuthCopy.interface("Stop preview", language: language) : AuthCopy.interface("Play preview", language: language), systemImage: selected == item["id"].text ? "stop.fill" : "play.fill") }
                                .buttonStyle(.borderedProminent).tint(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk)
                            if selected == item["id"].text, let player { VideoPlayer(player: player).frame(height: 64) }
                        }.padding(20).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                    }
                    FeatureHelp(text: AuthCopy.interface("Public previews are provided by GuDuu and need no Google account. Playing one connects to the site that hosts the media.", language: language)).font(.footnote).foregroundStyle(.secondary)
                }.padding(20)
            }.background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Radio previews", language: language)) { EmptyView() } trailing: { Button(AuthCopy.interface("RadioSourceViews.Done", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .plain)) }
        }.onDisappear { player?.pause(); player = nil }
    }
}


struct FeedForwardPicker: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    let story: NodeJSON
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var selected: String?
    @State private var sending = false
    @State private var result = ""
    @State private var delivered = false
    private var rooms: [HomeRoom] {
        model.feedForwardRooms.filter { query.isEmpty || model.conversationTitle($0).localizedCaseInsensitiveContains(query) }
    }
    var body: some View {
        NavigationStack {
            List {
                Section {
                    GuDuuSearchField(placeholder: AuthCopy.interface("Search direct chats or channels", language: language), text: $query)
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
                }
                Section(AuthCopy.interface("Content to forward", language: language)) {
                    Text(story["title"].text).font(.headline)
                    Text(story["url"].text).font(.caption).foregroundStyle(.secondary)
                }
                ForEach([true, false], id: \.self) { direct in
                    Section(direct ? AuthCopy.interface("Direct chats", language: language) : AuthCopy.interface("Channels", language: language)) {
                        let destinations = rooms.filter { $0.direct == direct }
                        if destinations.isEmpty { Text(AuthCopy.interface("No conversations to forward to", language: language)).foregroundStyle(.secondary) }
                        ForEach(destinations) { room in
                            Button { selected = room.id; result = "" } label: {
                                HStack {
                                    Label(model.conversationTitle(room), systemImage: direct ? "person.crop.circle" : "number")
                                    Spacer()
                                    if selected == room.id { Image(systemName: "checkmark.circle.fill") }
                                }.foregroundStyle(TerminalTheme.ink)
                            }.disabled(sending || delivered || model.pending[room.id] != nil)
                        }
                    }
                }
                if !result.isEmpty { Section { Text(result).font(.footnote).foregroundStyle(delivered ? TerminalTheme.accent : TerminalTheme.ink) } }
            }.scrollContentBackground(.hidden).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Forward story", language: language)) { Button(delivered ? AuthCopy.interface("RadioSourceViews.Done", language: language) : AuthCopy.interface("Cancel", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(sending) }
                .safeAreaInset(edge: .bottom) {
                    VStack(spacing: 8) {
                        if let id = selected, let room = model.rooms[id] { Text(AuthCopy.format("Send to: %@", language: language, model.conversationTitle(room))).font(.footnote) }
                        Button {
                            guard let selected else { return }
                            sending = true
                            Task {
                                delivered = await model.forwardFeed(story, to: selected)
                                sending = false
                                result = delivered ? AuthCopy.interface("Forwarded", language: language) : (model.pending[selected] != nil ? AuthCopy.interface("Delivery is unconfirmed. Check that conversation; retrying reuses the same message to avoid duplicates.", language: language) : (model.error ?? AuthCopy.interface("Could not forward right now. Refresh and try again.", language: language)))
                            }
                        } label: {
                            HStack { if sending { TerminalLoading(color: TerminalTheme.buttonInk) }; Text(delivered ? AuthCopy.interface("Forwarded", language: language) : AuthCopy.interface("Confirm and forward", language: language)) }.frame(maxWidth: .infinity).padding(12)
                        }.buttonStyle(.borderedProminent).tint(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk)
                            .disabled(selected == nil || sending || delivered || model.busy || selected.map { model.pending[$0] != nil } == true)
                    }.padding().background(TerminalTheme.background)
                }
        }.interactiveDismissDisabled(sending).tint(TerminalTheme.accent)
    }
}


/// Public Feed media only. No account headers or cookies, and no video downloads.
/// URLCache honors server expiry; decoded thumbnails are bounded separately.
@MainActor final class FeedImagePipeline {
    static let shared = FeedImagePipeline()
    private let decoded = NSCache<NSURL, UIImage>()
    private var requests: [URL: Task<UIImage?, Never>] = [:]
    private var failedAt: [URL: Date] = [:]
    private let session: URLSession
    init(configuration: URLSessionConfiguration? = nil) {
        let config = configuration ?? URLSessionConfiguration.default
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.httpMaximumConnectionsPerHost = 3
        config.timeoutIntervalForRequest = 15
        config.timeoutIntervalForResource = 25
        if configuration == nil {
            config.urlCache = URLCache(memoryCapacity: 16 * 1024 * 1024, diskCapacity: 128 * 1024 * 1024, diskPath: "guduu-public-feed-images")
        }
        session = URLSession(configuration: config)
        decoded.totalCostLimit = 48 * 1024 * 1024
        decoded.countLimit = 100
    }
    #if DEBUG
    func sample(_ image: UIImage, for url: URL) { decoded.setObject(image, forKey: url as NSURL) }
    #endif
    func cached(_ url: URL) -> UIImage? { decoded.object(forKey: url as NSURL) }
    func image(_ url: URL) async -> UIImage? {
        guard url.scheme == "https" else { return nil }
        if let image = cached(url) { return image }
        if let request = requests[url] { return await request.value }
        if let date = failedAt[url], Date().timeIntervalSince(date) < 60 { return nil }
        let session = session
        let task = Task.detached(priority: .utility) { () -> UIImage? in
            do {
                let (data, response) = try await session.data(from: url)
                guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                      data.count <= 12 * 1024 * 1024,
                      let source = CGImageSourceCreateWithData(data as CFData, nil),
                      let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                        kCGImageSourceCreateThumbnailFromImageAlways: true,
                        kCGImageSourceThumbnailMaxPixelSize: 1200,
                        kCGImageSourceCreateThumbnailWithTransform: true,
                        kCGImageSourceShouldCacheImmediately: true
                      ] as CFDictionary) else { return nil }
                return UIImage(cgImage: image)
            } catch { return nil }
        }
        requests[url] = task
        let image = await task.value
        requests[url] = nil
        if let image {
            decoded.setObject(image, forKey: url as NSURL, cost: (image.cgImage?.bytesPerRow ?? 0) * (image.cgImage?.height ?? 0))
            failedAt[url] = nil
        } else {
            if failedAt.count > 200 { failedAt.removeAll() }
            failedAt[url] = Date()
        }
        return image
    }
    static func urls(_ items: [NodeJSON]) -> [URL] {
        var seen = Set<URL>()
        return items.flatMap { item -> [URL] in
            if let video = FeedVideoReference.parse(item["url"].text), video.provider == "youtube",
               let url = URL(string: "https://i.ytimg.com/vi/\(video.id)/mqdefault.jpg") { return [url] }
            return FeedStoryImage.parse(item).map(\.url)
        }.filter { seen.insert($0).inserted }
    }
    func prefetch(_ items: [NodeJSON]) async {
        for url in Self.urls(items) {
            guard !Task.isCancelled else { return }
            _ = await image(url)
        }
    }
}

private struct FeedCachedImage<Content: View>: View {
    let url: URL?
    @ViewBuilder var content: (AsyncImagePhase) -> Content
    @State private var loadedURL: URL?
    @State private var loaded: UIImage?
    @State private var failed = false
    var body: some View {
        let image = url.flatMap { FeedImagePipeline.shared.cached($0) } ?? (loadedURL == url ? loaded : nil)
        content(image.map { .success(Image(uiImage: $0)) } ?? (failed && loadedURL == url ? .failure(URLError(.cannotDecodeContentData)) : .empty))
            .task(id: url) {
                loadedURL = url; failed = false; loaded = nil
                guard let url else { return }
                let value = await FeedImagePipeline.shared.image(url)
                guard !Task.isCancelled else { return }
                loaded = value; failed = value == nil
            }
    }
}
