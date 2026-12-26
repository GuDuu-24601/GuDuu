// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import CryptoKit
import UIKit
import NaturalLanguage

/// One Matrix account-data event per URL avoids overwriting unrelated cross-device saves.
struct FeedBookmark {
    static let prefix = "co.guduu.feed.saved.v1."
    static func key(_ raw: String) -> String? {
        guard var url = URLComponents(string: raw), url.scheme?.lowercased() == "https",
              let host = url.host, !host.isEmpty, url.user == nil, url.password == nil,
              raw.count <= 4096 else { return nil }
        url.scheme = "https"; url.host = host.lowercased(); url.fragment = nil
        guard let canonical = url.string else { return nil }
        return prefix + SHA256.hash(data: Data(canonical.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    static func valid(_ value: NodeJSON, key: String) -> Bool {
        value["saved"] == .bool(true) && self.key(value["url"].text) == key &&
        !value["title"].text.isEmpty && value["title"].text.count <= 500 &&
        value["summary"].text.count <= 6000
    }
}

struct HomePending: Codable, Identifiable {
    let id: String
    let destination: String
    let text: String
    var attachmentIDs: [String]? = nil
    var channelDispatch: NodeJSON? = nil
    var audio: VoiceMessageDraft? = nil
    var sourceDraft: String? = nil
    var composerHandledAtQueue: Bool? = nil
    var sourceMentionID: String? = nil
    /// Kept so a refused message returns to the composer with the person it mentioned.
    var sourceMention: ChannelMentionCandidate? = nil
    var uploadedFiles: [String:String]? = nil
    var confirmedFiles: [String]? = nil
    var forwardedFeed: Bool? = nil
    var recordReplay: Bool? = nil
}
@MainActor @Observable
final class HomeModel {
    var attemptedAutomaticPrivacyRegistration = false
    var strictSendReview = false {
        didSet { UserDefaults.standard.set(strictSendReview, forKey: scope + "|strictSendReview") }
    }
    private var replayCaptureThread: String?
    var replayAvailable: Bool { selectedRoom == nil && ai["runtime"]["original_replay"].flag }
    var recordNextReplay: Bool {
        get { replayAvailable && replayCaptureThread == ai["thread"].text }
        set { replayCaptureThread = newValue && replayAvailable ? ai["thread"].text : nil }
    }
    let appleSubscriptions = AppleSubscriptions()
    let userID: String
    let radioGenerator: RadioGenerationModel
    let api: HomeAPI
    var ai: NodeJSON = .null
    private(set) var chatContract = ChatContract(.null)
    var channelAITurns: [String: [NodeJSON]] = [:]
    /// Private chats: the avatars this device asked and is still waiting on, by room.
    var askedAvatars: [String: Set<String>] = [:]
    var roomMemories: [String: NodeJSON] = [:]
    var roomMemoryErrors: [String: String] = [:]
    var roomMemoryBusy: Set<String> = []
    var channelDirectories: [String: [NodeJSON]] = [:]
    @ObservationIgnored var connectingAvatars: Set<String> = []
    var selectedMentions: [String: ChannelMentionCandidate] = [:]
    func channelAIReply(room: String, event: String) -> String? {
        guard event.hasPrefix("$"), event.count <= 255 else { return nil }
        // Same event-to-turn binding as the web ChannelAIReply component.
        let id = SHA256.hash(data: Data(event.utf8)).map { String(format:"%02x",$0) }.joined().prefix(32)
        guard let turn = channelAITurns[room]?.first(where: { $0["id"].text == id }),
              turn["status"].text == "succeeded", turn["result"]["plan"] == .null,
              case .string(let reply) = turn["result"]["reply"], !reply.isEmpty, reply.count <= 4000 else { return nil }
        return reply
    }
    var taskStartNotices: [String:String] = [:]
    var rooms: [String: HomeRoom] = [:]
    var selectedRoom: String?
    var roomActionBusy = false
    var roomActionError: String?
    var socialBusy = false
    var socialError: String?
    var socialNotice: String?
    var people: [HomePerson] = []
    var verifiedNumbers: [String:String] = [:]
    var creationReceipts: [String:HomeCreationReceipt] = [:]
    /// Start time of the most recent sync that completed successfully.
    var lastSuccessfulSyncStart: Date?
    var selectedTab = "Main chat"
    var drafts: [String: String] = [:]
    var pending: [String: HomePending] = [:]
    var ideas: [HomeIdea] = []
    /// Source ID and its catalog key; provider names read the same everywhere.
    static let feedSourceOptions = [("interest-news", "Find news by interest"), ("interest-social", "Find social posts by interest"), ("bbc-world", "BBC · World"), ("bbc-tech", "BBC · Technology"), ("hacker-news", "Hacker News"), ("mastodon", "Mastodon"), ("x-public", "X · GuDuu public posts"), ("x-personal", "X · Accounts I follow"), ("youtube-subscriptions", "YouTube · Subscriptions"), ("youtube-google", "YouTube · Google for Developers"), ("youtube-ted", "YouTube · TED"), ("youtube-nasa", "YouTube · NASA")]
    var feedLearning = FeedLearning()
    private var feedLearningLoaded = false
    private var feedLearningKey: String { "guduu.feed.learning." + FeedLearning.digest(scope) }
    func loadFeedLearning() {
        guard !feedLearningLoaded else { return }
        feedLearningLoaded = true
        feedLearningReset = UserDefaults.standard.double(forKey: feedLearningKey + ".reset")
        feedLearningWritePending = UserDefaults.standard.bool(forKey: feedLearningKey + ".pending")
        if let data = UserDefaults.standard.data(forKey: feedLearningKey), data.count < 300_000,
           let value = try? JSONDecoder().decode(FeedLearning.self, from: data) { feedLearning = value }
    }
    private func persistFeedLearning() {
        UserDefaults.standard.set(feedLearningReset, forKey: feedLearningKey + ".reset")
        UserDefaults.standard.set(feedLearningWritePending, forKey: feedLearningKey + ".pending")
        if let data = try? JSONEncoder().encode(feedLearning) { UserDefaults.standard.set(data, forKey: feedLearningKey) }
    }
    var feedLearningSyncBusy = false
    /// Drives whether recommendation feedback may be written; not shown to the person.
    enum FeedLearningSyncIssue { case pending, writeUnconfirmed, readFailed, controlFailed }
    var feedLearningSyncError: FeedLearningSyncIssue?
    private var feedRemoteLearning = FeedLearning()
    private var feedLearningReset: Double = 0
    private var feedLearningWritePending = false
    private var feedLearningTask: Task<Void, Never>?
    private var feedLearningShardType: String { "co.guduu.feed.learning.v2." + FeedLearning.digest(scope) }
    private var feedLearningControlPath: String { feedBookmarkPath("co.guduu.feed.learning.control.v2." + FeedLearning.digest(scope)) }
    var effectiveFeedLearning: FeedLearning {
        FeedLearning.merged([feedRemoteLearning, feedLearning], enabled: feedLearning.enabled, reset: feedLearningReset)
    }
    func setFeedLearningEnabled(_ enabled: Bool) {
        Task { await updateFeedLearningControl(enabled: enabled, clear: false) }
    }
    func undoLastFeedHide() {
        guard let pair = effectiveFeedLearning.entries.filter({ $0.value.hidden }).max(by: { $0.value.date < $1.value.date }) else { return }
        var entry = pair.value; entry.hidden = false; entry.date = Date().timeIntervalSince1970
        entry.actionDates = entry.dates; entry.actionDates?["hidden"] = entry.date
        feedLearning.entries[pair.key] = entry; persistFeedLearning(); queueFeedLearningWrite()
    }
    func clearFeedLearning() {
        Task { await updateFeedLearningControl(enabled: feedLearning.enabled, clear: true) }
    }
    func updateFeedLearningControl(enabled: Bool, clear: Bool) async {
        guard alive, !feedLearningSyncBusy else { return }
        await refreshFeedLearning()
        guard alive, feedLearningSyncError == nil || feedLearningSyncError == .pending else { return }
        feedLearningSyncBusy = true; defer { feedLearningSyncBusy = false }
        let reset = clear ? Date().timeIntervalSince1970 : feedLearningReset
        let body: NodeJSON = .object(["enabled":.bool(enabled), "reset":.number(reset), "updated":.number(Date().timeIntervalSince1970)])
        do {
            try await verifiedFeedWrite(feedLearningControlPath, body: body); try check()
            feedLearning.enabled = enabled; feedLearningReset = reset
            if clear { feedLearning.entries = [:]; feedRemoteLearning.entries = [:]; feedLearningWritePending = false }
            persistFeedLearning(); feedLearningSyncError = nil
        } catch { if alive { feedLearningSyncError = .controlFailed } }
    }
    private func verifiedFeedWrite(_ path: String, body: NodeJSON) async throws {
        do { _ = try await api.request(path, method: "PUT", body: body) }
        catch {
            // Reconcile a lost response without replaying the write.
            let original = error
            guard let current = try? await api.request(path), current == body else { throw original }
        }
    }
    func learnFeed(_ item: NodeJSON, action: String) {
        loadFeedLearning()
        let before = feedLearning
        feedLearning.record(item, action: action)
        guard before != feedLearning else { return }
        persistFeedLearning(); queueFeedLearningWrite()
    }
    private func queueFeedLearningWrite() {
        feedLearningWritePending = true; persistFeedLearning()
        guard feedLearningTask == nil else { return }
        feedLearningTask = Task { await flushFeedLearning(); feedLearningTask = nil }
    }
    func awaitFeedLearningSync() async { await feedLearningTask?.value }
    private func flushFeedLearning() async {
        guard alive, !feedLearningSyncBusy, feedLearningWritePending, feedLearningSyncError == nil else { return }
        feedLearningSyncBusy = true
        defer { feedLearningSyncBusy = false }
        while alive && feedLearningWritePending {
            feedLearningWritePending = false
            do {
                let data = try JSONEncoder().encode(feedLearning)
                let body = try JSONDecoder().decode(NodeJSON.self, from: data)
                try await verifiedFeedWrite(feedBookmarkPath(feedLearningShardType), body: body); try check(); persistFeedLearning()
            } catch {
                feedLearningWritePending = true
                if alive { feedLearningSyncError = .writeUnconfirmed }
                return
            }
        }
    }
    func refreshFeedLearning() async {
        guard alive, !Task.isCancelled, !feedLearningSyncBusy else { return }
        feedLearningSyncBusy = true
        let pendingAtStart = feedLearningWritePending
        do {
            let filter = #"{"room":{"rooms":[]},"presence":{"types":[]},"account_data":{"types":["co.guduu.feed.learning.v2.*","co.guduu.feed.learning.control.v2*"]}}"#
            let result = try await api.request("/_matrix/client/v3/sync", query: [.init(name:"timeout",value:"0"),.init(name:"filter",value:filter)])
            try check()
            var shards: [FeedLearning] = []
            var newestControl = -Double.infinity
            for event in result["account_data"]["events"].items {
                let type = event["type"].text, content = event["content"]
                if type.hasPrefix("co.guduu.feed.learning.control.v2") {
                    if content["updated"].number > newestControl {
                        feedLearning.enabled = content["enabled"] != .bool(false)
                        newestControl = content["updated"].number
                    }
                    feedLearningReset = max(feedLearningReset, content["reset"].number)
                } else if type.hasPrefix("co.guduu.feed.learning.v2."),
                          let data = try? JSONEncoder().encode(content), data.count < 300_000,
                          let shard = try? JSONDecoder().decode(FeedLearning.self, from:data) {
                    shards.append(shard)
                }
            }
            feedRemoteLearning = FeedLearning.merged(shards, enabled: feedLearning.enabled, reset: feedLearningReset)
            feedLearning = FeedLearning.merged([feedLearning], enabled: feedLearning.enabled, reset: feedLearningReset)
            persistFeedLearning(); feedLearningSyncError = feedLearningWritePending ? .pending : nil
        } catch { if alive && !Task.isCancelled { feedLearningSyncError = .readFailed } }
        feedLearningSyncBusy = false
        // New feedback received during a read is flushed; pre-existing uncertain
        // writes remain pending until the explicit retry action.
        if !pendingAtStart && feedLearningWritePending && feedLearningSyncError == .pending {
            feedLearningSyncError = nil; queueFeedLearningWrite()
        }
    }
    func retryFeedLearningSync() async {
        await refreshFeedLearning()
        guard feedLearningSyncError == nil || feedLearningSyncError == .pending else { return }
        feedLearningSyncError = nil
        await flushFeedLearning()
    }
    var feedKeywords: [String] = []
    var feedDiscoverInterests = false
    var feedLanguages = Set<String>()
    var feedCustomVideos: [NodeJSON] = []
    var feedSourceIDs = Set(HomeModel.feedSourceOptions.map { $0.0 })
    var feedSortMode = "recommended"
    var feedPreferencesBusy = false
    var feedPreferencesLoaded = false
    var feedPreferencesError: String?
    private var feedPreferencesPath: String { feedBookmarkPath("co.guduu.feed.preferences.v1") }
    private func applyFeedPreferences(_ value: NodeJSON) {
        feedSortMode = value["sort_mode"].text == "latest" ? "latest" : "recommended"
        feedDiscoverInterests = value["discover_interests"].flag
        feedLanguages = Set(value["languages"].items.map(\.text)).intersection(FeedContentLanguage.options.map { $0.0 })
        feedCustomVideos = Array(value["custom_videos"].items.filter(FeedCustomVideo.valid).prefix(30))
        feedKeywords = Array(value["keywords"].items.map(\.text).filter { !$0.isEmpty && $0.count <= 60 }.prefix(8))
        if case .array = value["sources"] {
            feedSourceIDs = Set(value["sources"].items.map(\.text)).intersection(Self.feedSourceOptions.map { $0.0 })
        } else { feedSourceIDs = Set(Self.feedSourceOptions.map { $0.0 }) }
        if value["interest_sources_version"].number < 1 { feedSourceIDs.formUnion(["interest-news", "interest-social"]) }
        feedPreferencesLoaded = true
    }
    func refreshFeedPreferences() async {
        loadFeedLearning()
        guard alive, !Task.isCancelled, !feedPreferencesBusy else { return }
        feedPreferencesBusy = true; defer { feedPreferencesBusy = false }
        do {
            let value = try await api.request(feedPreferencesPath); try check()
            applyFeedPreferences(value); feedPreferencesError = nil
            await refreshFeedLearning()
        } catch let error as NodeFailure where error.status == 404 {
            guard alive, !Task.isCancelled else { return }; applyFeedPreferences(.null); feedPreferencesError = nil; await refreshFeedLearning()
        } catch { if alive && !Task.isCancelled { feedPreferencesError = describe(error) } }
    }
    func saveFeedPreferences(keywords: [String], sources: Set<String>, discoverInterests: Bool? = nil, languages: Set<String>? = nil, customVideos: [NodeJSON]? = nil, sortMode: String? = nil) async -> Bool {
        guard alive, feedPreferencesLoaded, !feedPreferencesBusy, keywords.count <= 8,
              keywords.allSatisfy({ !$0.isEmpty && $0.count <= 60 }), !sources.isEmpty,
              sources.isSubset(of: Set(Self.feedSourceOptions.map { $0.0 })) else { return false }
        let ordering = sortMode ?? feedSortMode
        guard ["recommended", "latest"].contains(ordering) else { return false }
        let selectedLanguages = languages ?? feedLanguages
        let videos = customVideos ?? feedCustomVideos
        guard selectedLanguages.isSubset(of: Set(FeedContentLanguage.options.map { $0.0 })), videos.count <= 30,
              videos.allSatisfy(FeedCustomVideo.valid), Set(videos.map { $0["id"].text }).count == videos.count else { return false }
        feedPreferencesBusy = true; defer { feedPreferencesBusy = false }
        let value: NodeJSON = .object(["interest_sources_version": .number(1), "keywords": .array(keywords.map { .string($0) }), "sources": .array(sources.sorted().map { .string($0) }), "discover_interests": .bool(discoverInterests ?? feedDiscoverInterests), "languages": .array(selectedLanguages.sorted().map { .string($0) }), "custom_videos": .array(videos), "sort_mode": .string(ordering)])
        do {
            _ = try await api.request(feedPreferencesPath, method: "PUT", body: value); try check()
            applyFeedPreferences(value); feedPreferencesError = nil; return true
        } catch {
            guard alive else { return false }
            // Reconcile an uncertain write; never replay the PUT automatically.
            if let current = try? await api.request(feedPreferencesPath), alive {
                applyFeedPreferences(current)
                if current == value { feedPreferencesError = nil; return true }
            }
            feedPreferencesError = describe(error); return false
        }
    }
    static func feedMatches(_ item: NodeJSON, keywords: [String], sources: Set<String>, now: TimeInterval = Date().timeIntervalSince1970) -> Bool {
        if ["x-public", "x-personal"].contains(item["source_id"].text) {
            let expires = item["expires_at"].number
            guard expires.isFinite, expires > now else { return false }
        }
        guard item["source_id"].text == "custom" || sources.contains(item["source_id"].text) else { return false }
        if keywords.isEmpty { return true }
        let aliases = ["ai": ["artificial intelligence", "machine learning", "人工智能", "人工智慧", "llm", "openai", "模型"], "金融": ["finance", "financial", "market", "economy", "bank", "stock", "金融", "\u{7ecf}\u{6d4e}", "經濟", "財經"], "科技": ["technology", "tech", "software", "科技"]]
        let content = (item["title"].text + " " + item["summary"].text).lowercased()
        return keywords.contains { keyword in
            ([keyword.lowercased()] + (aliases[keyword.lowercased()] ?? [])).contains { term in
                if term.unicodeScalars.allSatisfy({ $0.isASCII }) {
                    return content.range(of: "\\b" + NSRegularExpression.escapedPattern(for: term) + "\\b", options: .regularExpression) != nil
                }
                return content.contains(term)
            }
        }
    }
    /// Only loaded main-AI user messages are inspected locally. No message text is
    /// transmitted, and suggestions never silently change the saved filter.
    nonisolated static func suggestFeedInterests(from messages: [String]) -> [String] {
        let topics: [(String, [String])] = [
            ("AI", ["artificial intelligence", "人工智能", "人工智慧", "大模型", "notebooklm", "openai", "llm", "ai"]),
            ("金融", ["金融", "財經", "\u{8d22}\u{7ecf}", "投資", "投\u{8d44}", "股票", "finance", "stock"]),
            ("科技", ["科技", "technology", "software", "編程", "\u{7f16}程", "軟體", "\u{8f6f}件", "軟件"]),
            ("設計", ["設計", "\u{8bbe}\u{8ba1}", "design"]), ("音樂", ["音樂", "音\u{4e50}", "music"]),
            ("電影", ["電影", "\u{7535}影", "film", "cinema"]), ("旅遊", ["旅遊", "旅游", "travel"])
        ]
        return topics.compactMap { topic, terms in
            let count = messages.suffix(100).filter { message in
                let text = String(message.prefix(4000)).lowercased()
                guard !["不感興趣", "不感\u{5174}趣", "不喜\u{6b22}", "不喜歡", "not interested", "don’t like", "don't like"].contains(where: text.contains) else { return false }
                return terms.contains { term in
                    if term.unicodeScalars.allSatisfy({ $0.isASCII }) {
                        return text.range(of: "\\b" + NSRegularExpression.escapedPattern(for: term) + "\\b", options: .regularExpression) != nil
                    }
                    return text.contains(term)
                }
            }.count
            return count >= 2 ? topic : nil
        }
    }
    var feedInterestSuggestions: [NodeJSON] { ai["feed_interest_discovery"]["automatic"].flag ? ai["feed_interest_discovery"]["learned"].items : ai["feed_interest_discovery"]["suggestions"].items }
    var feedSemanticDiscoveryEnabled: Bool { ai["feed_interest_discovery"]["enabled"].flag }
    func setFeedInterestDiscovery(_ enabled: Bool) async {
        _ = await saveAIPreference(["action":.string("interest_preferences"), "enabled":.bool(enabled)], revision: ai["revision"].text)
    }
    func rejectFeedInterest(_ id: String) async {
        _ = await saveAIPreference(["action":.string("interest_reject"), "id":.string(id)], revision: ai["revision"].text)
    }
    /// The same authoritative tags are consumed by the main AI prompt on the server.
    static func feedProfileTopics(_ snapshot: NodeJSON) -> [String] {
        var seen = Set<String>()
        return ["personal", "work"].flatMap { snapshot["personalization"][$0].items }
            .filter { $0["enabled"].flag && $0["feed"].flag }
            .map { $0["name"].text }.filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
    }
    var feedProfileTopics: [String] { Self.feedProfileTopics(ai) }
    func acceptFeedInterest(_ id: String, name: String) async -> Bool {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard ai["feed_interest_discovery"]["supported"].flag, !name.isEmpty, name.count <= 40 else { return false }
        return await saveAIPreference(["action":.string("interest_accept"), "id":.string(id), "name":.string(name)], revision: ai["revision"].text)
    }
    func feedMatchesProfile(_ item: NodeJSON) -> Bool {
        !feedProfileTopics.isEmpty && Self.feedMatches(item, keywords: feedProfileTopics, sources: [item["source_id"].text])
    }
    var preferredFeedItems: [NodeJSON] {
        let learning = effectiveFeedLearning
        return Self.orderFeed((feedCustomVideos + xFeed["items"].items + youtubeFeed["items"].items + feedSnapshot["items"].items + interestFeed["items"].items).filter { Self.feedMatches($0, keywords: feedKeywords, sources: feedSourceIDs) && FeedContentLanguage.matches($0, selected: feedLanguages) && !learning.hidden($0) }, mode: feedSortMode, learning: learning, interests: feedProfileTopics, semantic: semanticFeedScores)
    }
    /// Stable publication order; retrieval time never promotes old or undated items.
    /// The key feed ordering deduplicates on; also the stable list identity of a story, since
    /// raw item ids from different sources can collide or be empty.
    /// Library results keyed by their turn so rows keep identity when results reorder or refresh.
    nonisolated static func libraryRowKeys(_ items: [NodeJSON]) -> [(key: String, item: NodeJSON)] {
        var seen = Set<String>()
        return items.enumerated().map { index, item in
            var key = item["turn"].text.nonempty ?? "untitled#\(index)"
            if !seen.insert(key).inserted { key += "#\(index)"; seen.insert(key) }
            return (key, item)
        }
    }
    /// The server orders folders by a random ID; people look for them by name.
    nonisolated static func libraryFolders(_ folders: [NodeJSON]) -> [NodeJSON] {
        folders.sorted { $0["name"].text.localizedStandardCompare($1["name"].text) == .orderedAscending }
    }
    /// An unnamed conversation is titled with the cut start of its first message. Show that message once, whole.
    nonisolated static func libraryHeading(title: String, excerpt: String) -> (title: String, excerpt: String) {
        let title = title.trimmingCharacters(in: .whitespacesAndNewlines), excerpt = excerpt.trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty || excerpt.hasPrefix(title) ? (excerpt, "") : (title, excerpt)
    }
    /// Copy keys for an empty list. While older conversations remain unread, it never claims there is nothing.
    nonisolated static func libraryEmpty(filter: String, searching: Bool, hasMore: Bool) -> (title: String, detail: String) {
        if hasMore { return ("Nothing in your recent conversations", "Older conversations have not been checked yet.") }
        if searching { return ("No matching resources", "Try another keyword or switch to All.") }
        switch filter {
        case "generated": return ("No generated files yet", "Files the AI makes for you appear here.")
        case "uploads": return ("No attachments yet", "Files you send in a conversation appear here.")
        case "saved": return ("Nothing saved yet", "Tap the bookmark on a resource to keep it here.")
        case let key where key.count == 32: return ("This folder is empty", "Use the folder button on a resource to move it here.")
        default: return ("A place for your materials and results", "Find generated files and sent attachments here, then return to their conversation.")
        }
    }
    /// A file's row identity includes the turn, list kind, position and name.
    nonisolated static func libraryFileKeys(turn: String, kind: String, files: [NodeJSON]) -> [(key: String, index: Int, name: String)] {
        files.enumerated().map { index, file in ([turn, kind, String(index), file.text].joined(separator: "|"), index, file.text) }
    }

    nonisolated static func feedIdentity(_ item: NodeJSON) -> String {
        let raw = item["url"].text
        let canonical = FeedVideoReference.parse(raw)?.canonical ?? raw
        return FeedBookmark.key(canonical) ?? (item["source_id"].text + ":" + item["id"].text)
    }

    static func orderFeed(_ items: [NodeJSON], mode: String, learning: FeedLearning? = nil, interests: [String] = [], semantic: [String: Double] = [:]) -> [NodeJSON] {
        func time(_ item: NodeJSON) -> Double {
            let value = item["published"].number
            return value.isFinite && value > 0 ? value : 0
        }
        func identity(_ item: NodeJSON) -> String { feedIdentity(item) }
        let sorted = items.sorted {
            if time($0) != time($1) { return time($0) > time($1) }
            return identity($0) + $0["id"].text < identity($1) + $1["id"].text
        }
        var seen = Set<String>()
        let unique = sorted.filter { seen.insert(identity($0)).inserted }
        guard mode != "latest" else { return unique }
        // Mix only within publication-day bands: older news cannot jump ahead of
        // today's updates just to satisfy diversity. Undated items stay last.
        let scores = Dictionary(uniqueKeysWithValues: unique.map { item in
            let explicit = interests.isEmpty ? 0.0 : (feedMatches(item, keywords: interests, sources: [item["source_id"].text]) ? 4.0 : 0.0)
            return (identity(item), (learning?.score(item) ?? 0) + explicit + min(4, max(0, semantic[item["url"].text] ?? 0)))
        })
        let bands = Dictionary(grouping: unique) { floor(time($0) / 86400) }
        var result: [NodeJSON] = []
        for band in bands.keys.sorted(by: >) {
            var remaining = bands[band] ?? []
            if !interests.isEmpty || learning?.enabled == true {
                remaining.sort {
                    let a = scores[identity($0)] ?? 0, b = scores[identity($1)] ?? 0
                    if a != b { return a > b }
                    if time($0) != time($1) { return time($0) > time($1) }
                    return identity($0) < identity($1)
                }
            }
            while !remaining.isEmpty {
                var index = 0
                if result.count >= 2 {
                    let last = result[result.count - 1], before = result[result.count - 2]
                    let source = last["source_id"].text
                    let sameSource = source == before["source_id"].text
                    let sameKind = last["kind"].text == before["kind"].text
                    if sameSource || sameKind {
                        index = remaining.firstIndex {
                            (!sameSource || $0["source_id"].text != source) &&
                            (!sameKind || $0["kind"].text != last["kind"].text)
                        } ?? remaining.firstIndex { sameSource && $0["source_id"].text != source } ?? 0
                    }
                }
                // Every fifth slot explores the freshest remaining item rather
                // than repeatedly reinforcing an established interest.
                if learning?.enabled == true, result.count % 5 == 4 {
                    index = remaining.indices.max(by: { time(remaining[$0]) < time(remaining[$1]) }) ?? index
                }
                result.append(remaining.remove(at: index))
            }
        }
        return result
    }
    var xConnection: NodeJSON = .null
    var xFeed: NodeJSON = .null
    var xRevision = UUID()
    var xBusy = false
    var xError: String?
    let xBrowser = SystemAuthentication()
    var dropboxConnection: NodeJSON = .null
    var dropboxBusy = false
    var dropboxError: String?
    var slackConnection: NodeJSON = .null
    var slackBusy = false
    var slackError: String?
    let slackBrowser = SystemAuthentication()
    let dropboxBrowser = SystemAuthentication()
    var notionConnection: NodeJSON = .null
    var notionBusy = false
    var notionError: String?
    let notionBrowser = SystemAuthentication()
    let mcpBrowser = SystemAuthentication()
    /// Raised by the tour's CLI card: the home page closes the tour and opens the terminal.
    var terminalOpenRequest = 0
    var googleConnection: NodeJSON = .null
    var youtubeFeed: NodeJSON = .null
    var googleBusy = false
    var googleError: String?
    let googleBrowser = SystemAuthentication()
    var interestFeed: NodeJSON = .null
    private var interestFeedBusy = false
    private var semanticFeedScores: [String: Double] = [:]
    private let semanticRanker = FeedSemanticRanker()
    var feedSemanticTopics: [String] {
        let active = Set(feedProfileTopics)
        return feedProfileTopics + ai["feed_interest_discovery"]["learned"].items.filter { active.contains($0["name"].text) }.flatMap { $0["queries"].items.map(\.text) }
    }
    var feedSemanticKey: String {
        let items = feedCustomVideos + xFeed["items"].items + youtubeFeed["items"].items + feedSnapshot["items"].items + interestFeed["items"].items
        return (feedSemanticTopics + items.prefix(200).map { $0["url"].text + $0["title"].text }).joined(separator: "|")
    }
    func refreshSemanticRanking() async {
        let key = feedSemanticKey
        let items = feedCustomVideos + xFeed["items"].items + youtubeFeed["items"].items + feedSnapshot["items"].items + interestFeed["items"].items
        let scores = await semanticRanker.scores(items: Array(items.prefix(200)), interests: feedSemanticTopics)
        guard alive, !Task.isCancelled, key == feedSemanticKey else { return }
        semanticFeedScores = scores
    }
    func refreshInterestFeed() async {
        guard alive, feedPreferencesLoaded, ai["feed_interest_discovery"]["search_supported"].flag, !Task.isCancelled, !interestFeedBusy else { return }
        let topics = feedProfileTopics
        let sources = feedSourceIDs.intersection(["interest-news", "interest-social"])
        guard !topics.isEmpty, !sources.isEmpty else { interestFeed = .null; return }
        interestFeedBusy = true; defer { interestFeedBusy = false }
        do {
            let result = try await api.ai(["action":.string("interest_feed"),"revision":.string(""),"sources":.array(sources.sorted().map { .string($0) })]); try check()
            guard topics == feedProfileTopics, sources == feedSourceIDs.intersection(["interest-news", "interest-social"]) else { interestFeed = .null; return }
            interestFeed = result["interest_feed"]
        } catch { if alive && !Task.isCancelled { interestFeed = .object(["status":.string("unavailable")]) } }
    }
    var feedSnapshot: NodeJSON = .null
    var feedBusy = false
    var feedError: String?
    var feedFromCache = false
    private var feedCacheURL: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("GuDuuFeed", isDirectory: true).appendingPathComponent(SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined() + ".json")
    }
    func refreshFeed() async {
        guard alive, !Task.isCancelled, !feedBusy else { return }
        feedBusy = true; feedError = nil
        defer { feedBusy = false }
        if feedSnapshot == .null {
            let url = feedCacheURL
            let cached = await Task.detached(priority: .userInitiated) { () -> NodeJSON? in
                guard let data = try? Data(contentsOf: url), let value = try? JSONDecoder().decode(NodeJSON.self, from: data),
                      Date().timeIntervalSince1970 - value["checked_at"].number < 86400 else { return nil }
                return value
            }.value
            guard alive, !Task.isCancelled else { return }
            if let cached { feedSnapshot = cached; feedFromCache = true }
        }
        async let xTimeline: Void = refreshXFeed()
        async let subscriptions: Void = refreshYouTubeFeed()
        await refreshPublicFeed()
        await subscriptions
        await xTimeline
    }
    private func refreshYouTubeFeed() async {
        await refreshGoogleConnection()
        if googleConnection["youtube_readable"].flag {
            do { let value = try await api.ai(["action":.string("google_youtube"),"revision":.string("")]); try check(); youtubeFeed = value["youtube"] }
            catch { youtubeFeed = .null }
        } else { youtubeFeed = .null }
    }
    private func refreshPublicFeed() async {
        do {
            let result = try await api.ai(["action":.string("external_feed"),"revision":.string("")]); try check()
            let value = result["external_feed"]
            guard case .array = value["items"], case .array = value["sources"] else { throw AuthFailure.invalidResponse }
            feedSnapshot = value; feedFromCache = false
            let url = feedCacheURL
            await Task.detached(priority: .utility) {
                try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                if let data = try? JSONEncoder().encode(value) { try? data.write(to: url, options: .atomic) }
            }.value
        } catch { if alive && !Task.isCancelled { feedError = describe(error); feedFromCache = feedSnapshot != .null } }
    }
    var radioEpisode: NodeJSON = .null
    var radioBusy = false
    var radioError: String?
    private var radioPath: String {
        "/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/account_data/co.guduu.radio.latest.v1"
    }
    func refreshRadio() async {
        guard alive, !radioBusy else { return }
        radioBusy = true; radioError = nil
        defer { radioBusy = false }
        do {
            let value = try await api.request(radioPath); try check()
            _ = try HomeAPI.audioDownloadPath(value["url"].text)
            guard !value["title"].text.isEmpty else { throw AuthFailure.invalidResponse }
            radioEpisode = value
        } catch let error as NodeFailure where error.status == 404 { radioEpisode = .null }
        catch { if alive { radioError = describe(error) } }
    }
    /// Explicit import only. A failed/uncertain upload is never automatically replayed.
    func importRadio(data: Data, title: String, duration: Double, episodeID: String? = nil, sources: [NodeJSON] = [], language: String = "zh_Hans") async {
        guard alive, !radioBusy, !data.isEmpty, data.count <= 4 * 1024 * 1024,
              duration.isFinite, duration > 0, duration <= 3600 else { return }
        radioBusy = true; radioError = nil
        defer { radioBusy = false }
        do {
            let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            do {
                let current = try await api.request(radioPath); try check()
                if current["sha256"].text == digest { radioEpisode = current; return }
            } catch let error as NodeFailure where error.status == 404 { }
            let receipt = "radio-import|" + scope
            let prepared = try store.load(NodeJSON.self, account: receipt)
            let episode: NodeJSON
            if let prepared, prepared["sha256"].text == digest {
                episode = prepared
            } else {
                let pendingKey = "radio-upload-pending|" + scope + "|" + digest
                guard try store.load(Bool.self, account: pendingKey) != true else { throw AuthFailure.invalidResponse }
                // Persist before sending; an unknown upload is never replayed after restart.
                try store.save(true, account: pendingKey)
                let bytes = try await api.media(path: "/_matrix/media/v3/upload", data: data)
                try check()
                let uploaded = try JSONDecoder().decode(NodeJSON.self, from: bytes)
                let uri = uploaded["content_uri"].text
                _ = try HomeAPI.audioDownloadPath(uri)
                episode = .object([
                    "sha256": .string(digest),
                    "id": .string(episodeID ?? UUID().uuidString), "title": .string(String(title.prefix(160))),
                    "sources": .array(sources), "language":.string(language),
                    "url": .string(uri), "duration": .number(duration),
                    "created": .number(Date().timeIntervalSince1970), "provider": .string("NotebookLM"),
                    "info": .object(["duration": .number(duration * 1000)])])
                // Keep the exact imported value for reconciliation if the response is lost.
                try store.save(episode, account: receipt)
            }
            do { _ = try await api.request(radioPath, method: "PUT", body: episode) }
            catch {
                let readback = try await api.request(radioPath)
                guard readback == episode else { throw error }
            }
            try check()
            radioEpisode = try await api.request(radioPath); try check()
            guard radioEpisode == episode else { throw AuthFailure.invalidResponse }
        } catch { if alive { radioError = describe(error) } }
    }
    func recordedRadioEpisode(_ id: String) async throws -> NodeJSON {
        guard UUID(uuidString: id) != nil else { throw AuthFailure.invalidResponse }
        if radioGenerator.library.contains(where: { $0["id"].text == id }) {
            let episode = try await api.request("/radio/v1/jobs/" + id); try check(); return episode
        }
        let value = try await api.request(radioLibraryPath.replacingOccurrences(of: "library.v1", with: "episode." + id + ".v1"))
        try check(); return value
    }
    var radioLibrary: [NodeJSON] = []
    private var radioSyncing = false
    private var importedRadioJobs: Set<String> = []
    private var failedRadioSyncJobs: Set<String> = []
    private var radioLibraryPath: String {
        "/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/account_data/co.guduu.radio.library.v1"
    }
    func refreshRadioGeneration() async {
        guard alive, !radioSyncing else { return }
        radioSyncing = true; defer { radioSyncing = false }
        await radioGenerator.refresh()
        guard alive else { return }
        do {
            let library = try await api.request(radioLibraryPath); try check()
            radioLibrary = library["episodes"].items
        } catch let error as NodeFailure where error.status == 404 { }
        catch { if !radioGenerator.usesHosted { return } }
        guard alive else { return }
        if radioGenerator.usesHosted {
            let cloud = radioGenerator.library
            let ids = Set(cloud.map { $0["id"].text })
            radioLibrary = (cloud + radioLibrary.filter { !ids.contains($0["id"].text) }).sorted { $0["created"].number > $1["created"].number }
            if let latest = radioGenerator.jobs.first(where: { $0["status"].text == "completed" }), latest["created"].number >= radioEpisode["created"].number { radioEpisode = latest }
            return
        }
        // Process oldest first so a resumed client finishes with the newest episode.
        for job in radioGenerator.jobs.reversed() where job["status"].text == "completed" {
            let id = job["id"].text
            guard !failedRadioSyncJobs.contains(id), !importedRadioJobs.contains(id), !radioLibrary.contains(where: { $0["id"].text == id }) else { continue }
            do {
                let data = try await radioGenerator.audio(job); try check()
                await importRadio(data: data, title: job["title"].text, duration: job["duration"].number, episodeID: id, sources: job["sources"].items, language: job["language"].text.nonempty ?? "zh_Hans")
                try check()
                guard radioError == nil, radioEpisode["id"].text == id else { failedRadioSyncJobs.insert(id); return }
                let recordPath = radioLibraryPath.replacingOccurrences(of: "library.v1", with: "episode." + id + ".v1")
                let recorded = radioEpisode
                do { _ = try await api.request(recordPath, method: "PUT", body: recorded) }
                catch { guard try await api.request(recordPath) == recorded else { throw error } }
                try check()
                var episodes = radioLibrary.filter { $0["id"].text != id }
                let index: NodeJSON = .object(["id":recorded["id"],"title":recorded["title"],"created":recorded["created"],"duration":recorded["duration"],"source_count":.number(Double(recorded["sources"].items.count))])
                episodes.insert(index, at: 0)
                let updated: NodeJSON = .object(["episodes":.array(Array(episodes.prefix(30)))])
                do { _ = try await api.request(radioLibraryPath, method: "PUT", body: updated) }
                catch { guard try await api.request(radioLibraryPath) == updated else { throw error } }
                try check(); radioLibrary = updated["episodes"].items; importedRadioJobs.insert(id)
            } catch { failedRadioSyncJobs.insert(id); if alive { radioError = AuthCopy.interface("The episode was generated but has not finished syncing. Check it before continuing.", language: AuthCopy.language) }; return }
        }
    }
    var ideasBusy = false
    var ideasReady = false
    var ideaOperations: Set<String> = []
    var nativeIdeaActions: Set<String> = []
    var ideasError: String?
    var goalWorkflowBusy = false
    var goalWorkflowError: String? = nil
    var goalOperationResults: [String:NodeJSON] = [:]
    var mainAICapabilities: NodeJSON = .null
    var mainAICapabilitiesError: String?
    var mainAICapabilitiesBusy = false
    var ideasNotice: String?
    /// Idea whose goal the Goals page shows as soon as it appears.
    var goalToOpen: UUID?
    var canEditIdeas: Bool { alive && ideasReady && !ideasBusy && ideasError == nil }
    var profileName = ""
    var number = ""
    var profileLoaded = false
    var loading = false
    var localAttachments: [String: [ComposerFile]] = [:]
    var sendingBatch = false
    var attachmentBusy = false
    var attachmentError: String?
    var switchingThreadID: String?
    /// True while a new conversation is being created, so the old one is not shown meanwhile.
    var startingNewChat = false
    var busy = false
    var error: String?
    var aiError: String?
    var roomError: String?
    var notice: String?
    var feedBookmarks: [String: NodeJSON] = [:]
    var feedBookmarksBusy = false
    var feedBookmarksLoaded = false
    var feedBookmarksError: String?
    func feedIsSaved(_ url: String) -> Bool {
        guard let key = FeedBookmark.key(url) else { return false }
        return feedBookmarks[key] != nil
    }
    /// Deleted folder IDs are treated as unfiled; the source bookmark is retained.
    func feedBookmarkFolder(_ item: NodeJSON) -> NodeJSON? {
        libraryCollection["folders"].items.first { $0["id"].text == item["folder"].text }
    }
    private func feedBookmarkPath(_ key: String) -> String {
        "/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/account_data/" + HomeAPI.component(key)
    }
    func refreshFeedBookmarks() async {
        guard alive, !feedBookmarksBusy else { return }
        feedBookmarksBusy = true
        defer { feedBookmarksBusy = false }
        do {
            // Initial filtered sync returns this account's complete account-data collection.
            let filter = #"{"room":{"rooms":[]},"presence":{"types":[]},"account_data":{"types":["co.guduu.feed.saved.v1.*"]}}"#
            let result = try await api.request("/_matrix/client/v3/sync", query: [.init(name: "timeout", value: "0"), .init(name: "filter", value: filter)])
            try check()
            var saved: [String: NodeJSON] = [:]
            for event in result["account_data"]["events"].items {
                let key = event["type"].text
                if key.hasPrefix(FeedBookmark.prefix), FeedBookmark.valid(event["content"], key: key) { saved[key] = event["content"] }
            }
            feedBookmarks = saved; feedBookmarksLoaded = true; feedBookmarksError = nil
        } catch { if alive { feedBookmarksError = describe(error) } }
    }
    func setFeedBookmark(_ story: NodeJSON, saved: Bool, folder: String? = nil) async {
        guard alive, !feedBookmarksBusy, let key = FeedBookmark.key(story["url"].text),
              !story["title"].text.isEmpty else { return }
        if let folder {
            guard saved, libraryCanEdit, feedBookmarks[key] != nil,
                  folder.isEmpty || libraryCollection["folders"].items.contains(where: { $0["id"].text == folder }) else { return }
        }
        feedBookmarksBusy = true; feedBookmarksError = nil
        defer { feedBookmarksBusy = false }
        let value: NodeJSON = saved ? .object([
            "saved": .bool(true), "url": .string(story["url"].text),
            "title": .string(String(story["title"].text.prefix(500))),
            "summary": .string(String(story["summary"].text.prefix(6000))),
            "images": .array(FeedStoryImage.parse(story).map(\.json)),
            "source": .string(String(story["source"].text.prefix(160))),
            "folder": .string(folder ?? feedBookmarks[key]?["folder"].text ?? ""),
            "created": feedBookmarks[key]?["created"] ?? .number(Date().timeIntervalSince1970)
        ]) : .object(["saved": .bool(false)])
        do {
            _ = try await api.request(feedBookmarkPath(key), method: "PUT", body: value)
            try check()
            if saved { feedBookmarks[key] = value } else { feedBookmarks.removeValue(forKey: key) }
            learnFeed(story, action: saved ? "save" : "unsave")
        } catch {
            guard alive else { return }
            let failure = error
            // Reconcile an uncertain write; never blindly replay a PUT.
            do {
                let current = try await api.request(feedBookmarkPath(key)); try check()
                if FeedBookmark.valid(current, key: key) { feedBookmarks[key] = current }
                else { feedBookmarks.removeValue(forKey: key) }
                if current != value { feedBookmarksError = describe(failure) }
                else { learnFeed(story, action: saved ? "save" : "unsave") }
            } catch { if alive { feedBookmarksError = describe(error) } }
        }
    }
    var libraryCollection: NodeJSON = .null
    var libraryCollectionBusy = false
    var libraryCollectionError: String?
    var libraryCollectionNotice: String?
    /// Server-owned routines as read by feature_card_state; never edited locally.
    var routineState: NodeJSON = .null
    var routineError: String?
    var routineBusy = false
    var libraryQuery = ""
    var libraryFilter = ""
    private var pageCache: [String: (value: NodeJSON, date: Date)] = [:]
    private var pageReads: [String: Task<NodeJSON, Error>] = [:]
    private var pageWarmup: Task<Void, Never>?
    private var ideasReadAt = Date.distantPast
    private func pageKey(_ tab: String, _ query: String, _ collection: String) -> String {
        // Length prefixes avoid ambiguous keys when user text contains separators.
        [tab, query, collection].map { "\($0.utf8.count):\($0)" }.joined()
    }
    var resource: NodeJSON = .null
    var resourceLoading = false
    var resourceError: String?
    var authoritySystem: NodeJSON = .null
    /// Main AI node services ("authority", "supervisor", "connectors", "harness") this node answered 404 for.
    /// Their controls stay grey until a later load succeeds.
    var unavailableMainAIServices: Set<String> = []
    var supervisorSystem: NodeJSON = .null
    var githubConnectorBusy = false
    var githubConnectorError: String?
    var githubConnector: NodeJSON = .null
    let localTerminal: LocalTerminalWorkspace
    var douyinConnection: NodeJSON = .null
    var douyinBusy = false
    var douyinOperation: String?
    var douyinRevision = UUID()
    var connectorsCatalog: NodeJSON = .null
    var connectorsError: String?
    var connectorsLoaded = false
    var uiSurface: NodeJSON = .null
    var nativeActionIssuedAt = Date.distantPast
    var nativeActionContext = UUID().uuidString
    var nativeActionThread = ""
    var nativeActionAIRevision = ""
    var nativeExpectedProfileName = ""
    var nativePermissions: [String: String] = [:]
    var nativeActionBusy = false
    var activeMacOperation: String?
    var nativePresentation: NativeAppPresentation?
    var nativeLastReceipt: NodeJSON = .null
    var nativeReceiptOutbox: [String: NodeJSON] = [:]
    /// Account-scoped outcomes of server harness actions, keyed by AI turn and intent, so a
    /// rebuilt card or relaunch never offers to run the same side effect again.
    var harnessOutcomes: [String: NodeJSON] = [:]
    /// Harness intents the node answered ACTION_UNAVAILABLE for; their cards stay grey.
    var unavailableHarnessIntents: Set<String> = []
    /// Read intents the node unexpectedly required a content-bound confirmation for.
    var harnessConfirmIntents: Set<String> = []
    /// Error code of the last definitive harness refusal (for example CONFIRMATION_REQUIRED).
    var harnessRejection: String?
    /// Escalations whose confirmed channel change has no confirmed result; never resent.
    var brokerResultUnknown: Set<String> = []
    var syncingNativeReceipts = false
    var controlBusy = false
    var controlError: String?
    var controlNotice: String?
    var directPermissions: [String: Bool] = [:]
    private var since = ""
    private var fullSyncAfterReset = false
    var alive = true
    private var attemptedGoalTimezoneInitialization = false
    private var resourceGeneration = UUID()
    let store: CredentialStore
    let scope: String
    private let attachmentURL: URL
    private let historyCache: HomeHistoryCache
    private var taskHistory: [String: NodeJSON] = [:]
    private var taskCredentialRefresh: Task<Void, Never>?
    private var taskCredentialChecks: [String: Date] = [:]
    private var avatarBytes: [String: Data] = [:]
    private var avatarImages: [String: UIImage] = [:]
    @ObservationIgnored private var avatarRequests: [String: Task<UIImage?, Never>] = [:]
    var displayNumbers: [String: String] = [:]

    private var seenAI: [String: String] = [:]
    private(set) var restoringCachedRooms = false
    var restoringCachedAI = false
    var historyReadyForWrites: Bool { selectedRoom == nil ? !restoringCachedAI : !restoringCachedRooms }
    private var visibleRoomEvent: (room: String, event: String)?
    private var acknowledgedEvents: [String:String] = [:]
    private var isSyncing = false
    private var readingAI = false
    var lastPairChallenge: NodeJSON = .null
    var aiGeneration = 0
    var stopping = false
    var revealedTurn: String?

    init(userID: String, deviceID: String, api: HomeAPI, store: CredentialStore = CredentialStore(service: "co.guduu.mobile.home"), attachmentDirectory: URL? = nil, historyDirectory: URL? = nil) {
        self.localTerminal = LocalTerminalWorkspace(account: SHA256.hash(data: Data((api.configuration.origin.absoluteString + "|" + userID).utf8)).map { String(format: "%02x", $0) }.joined())
        self.userID = userID; self.api = api; self.store = store
        self.radioGenerator = RadioGenerationModel(actor: userID, origin: api.configuration.origin.absoluteString, api: api)
        scope = api.configuration.origin.absoluteString + "|" + userID + "|" + deviceID
        strictSendReview = UserDefaults.standard.bool(forKey: scope + "|strictSendReview")
        historyCache = HomeHistoryCache(scope: scope, store: store, directory: historyDirectory)
        let directory = attachmentDirectory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("AttachmentDrafts")
        let filename = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        attachmentURL = directory.appendingPathComponent(filename + ".json")
        localAttachments = Self.loadAttachmentDrafts(attachmentURL)
        do {
            taskStartNotices = try store.load([String:String].self, account:scope + "|task-starts") ?? [:]
            drafts = try store.load([String: String].self, account: scope + "|drafts") ?? [:]
            pending = try store.load([String: HomePending].self, account: scope + "|outbox") ?? [:]
            creationReceipts = try store.load([String:HomeCreationReceipt].self, account:scope + "|creations") ?? [:]
            ideas = try store.load([HomeIdea].self, account: scope + "|ideas") ?? []
            nativeReceiptOutbox = try store.load([String: NodeJSON].self, account: scope + "|native-receipts") ?? [:]
            harnessOutcomes = try store.load([String: NodeJSON].self, account: scope + "|harness-outcomes") ?? [:]
        } catch { self.error = "Could not read local drafts." }
        if let cached = historyCache.load() {
            taskHistory = cached.taskHistory ?? [:]
            avatarBytes = cached.avatarBytes ?? [:]
            avatarImages = avatarBytes.compactMapValues { UIImage(data: $0) }
            displayNumbers = cached.displayNumbers ?? [:]
            ai = cached.ai; rooms = cached.rooms; since = cached.since; seenAI = cached.seenAI
            selectedRoom = cached.selectedRoom.flatMap { cached.rooms[$0]?.visible == true ? $0 : nil }
            restoringCachedAI = !ai["thread"].text.isEmpty
            restoringCachedRooms = !rooms.isEmpty
        }
    }
    func saveHistoryCache() {
        historyCache.save(HomeHistorySnapshot(scope: scope, ai: ai, rooms: rooms, since: since,
                                             selectedRoom: selectedRoom, seenAI: seenAI, taskHistory: taskHistory, displayNumbers: displayNumbers),
                          avatars: avatarBytes)
    }
    private func avatarSource(_ roomID: String) -> String? {
        guard alive, let room = rooms[roomID],
              room.content("m.room.member", key: userID)["membership"].text == "join" else { return nil }
        if let peer = room.directPeer(me: userID) {
            return room.content("m.room.member", key: peer)["avatar_url"].text.nonempty
        }
        return room.content("m.room.avatar")["url"].text.nonempty
    }
    func cachedAvatar(room: String, uri: String) -> UIImage? {
        guard avatarSource(room) == uri else { return nil }
        let key = room + "|" + uri
        return avatarImages[key]
    }
    func loadAvatar(room: String, uri: String) async -> UIImage? {
        guard avatarSource(room) == uri, let path = try? HomeAPI.audioDownloadPath(uri) else { return nil }
        if let cached = cachedAvatar(room: room, uri: uri) { return cached }
        let key = room + "|" + uri
        if let request = avatarRequests[key] { return await request.value }
        let request = Task<UIImage?, Never> { [weak self] in
            guard let self else { return nil }
            defer { self.avatarRequests[key] = nil }
            guard let bytes = try? await self.api.media(path: path), bytes.count <= 8 * 1024 * 1024,
                  self.avatarSource(room) == uri, let decoded = UIImage(data: bytes),
                  let thumbnail = await decoded.byPreparingThumbnail(ofSize: CGSize(width: 192, height: 192)),
                  self.avatarSource(room) == uri, !Task.isCancelled,
                  let data = thumbnail.pngData(), data.count <= 256 * 1024 else { return nil }
            // Bound storage independently of chat history; changed URIs replace old room images.
            for old in self.avatarBytes.keys.filter({ $0.hasPrefix(room + "|") && $0 != key }) {
                self.avatarBytes[old] = nil; self.avatarImages[old] = nil
            }
            while self.avatarBytes.count >= 64 || self.avatarBytes.values.reduce(0, { $0 + $1.count }) + data.count > 2 * 1024 * 1024 {
                guard let old = self.avatarBytes.keys.sorted().first else { break }
                self.avatarBytes[old] = nil; self.avatarImages[old] = nil
            }
            self.avatarBytes[key] = data; self.avatarImages[key] = thumbnail
            self.saveHistoryCache()
            return thumbnail
        }
        avatarRequests[key] = request
        return await request.value
    }

    func cachedTask(room: String, source: String?) -> NodeJSON? { taskHistory[room + "|" + (source ?? "latest")] }
    func cacheTask(_ value: NodeJSON?, room: String, source: String?) {
        let key = room + "|" + (source ?? "latest")
        guard taskHistory[key] != value else { return }
        taskHistory[key] = value
        if taskHistory.count > 100, let old = taskHistory.keys.sorted().first(where: { $0 != key }) { taskHistory[old] = nil }
        saveHistoryCache()
    }
    // Keep same-account execution credentials current even when its card is offscreen.
    // Only status reads occur here; the server decides whether the original grant
    // can recover. This never submits Continue, retries tools, or creates work.
    func refreshOffscreenTaskCredentials() async {
        var candidates: [String: NodeJSON] = [:]
        for key in taskHistory.keys.sorted() {
            guard let separator = key.lastIndex(of: "|") else { continue }
            let room = String(key[..<separator])
            guard room.hasPrefix("!") else { continue }
            if candidates[room] == nil || key.hasSuffix("|latest") { candidates[room] = taskHistory[key] }
        }
        let ordered = candidates.keys.filter { room in
            guard let raw = candidates[room], let snapshot = try? TaskStatusSnapshot.parse(raw, source: nil) else { return false }
            return snapshot.needsCredentialRefresh
        }.sorted {
            (taskCredentialChecks[$0] ?? .distantPast) < (taskCredentialChecks[$1] ?? .distantPast)
        }
        for room in ordered.prefix(4) {
            guard alive, !Task.isCancelled else { return }
            guard let raw = candidates[room], let snapshot = try? TaskStatusSnapshot.parse(raw, source: nil),
                  snapshot.needsCredentialRefresh,
                  Date().timeIntervalSince(taskCredentialChecks[room] ?? .distantPast) >= 15 else { continue }
            taskCredentialChecks[room] = Date()
            let controller = TaskStatusController(api: api, room: room, source: nil)
            await controller.refresh(background: true)
            guard alive, !Task.isCancelled else { return }
            if controller.fresh { cacheTask(controller.snapshot?.raw, room: room, source: nil) }
        }
    }
    func flushHistoryCache() async { await historyCache.flush() }
    var initialUnreadTarget: String? {
        if let room = currentRoom { return room.firstUnreadMessage(me: userID) }
        guard let marker = seenAI[ai["thread"].text], let index = turns.firstIndex(where: { $0.turnID == marker }) else { return nil }
        return turns.dropFirst(index + 1).first?.turnID
    }
    func markAIHistoryVisible() {
        guard selectedRoom == nil, !restoringCachedAI, let last = turns.last,
              seenAI[ai["thread"].text] != last.turnID else { return }
        seenAI[ai["thread"].text] = last.turnID
        saveHistoryCache()
    }
    var commandPreferenceKey: String { SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined() }
    var destination: String { selectedRoom ?? ("ai:" + ai["thread"].text) }
    var draft: String { drafts[destination] ?? "" }
    var currentRoom: HomeRoom? { selectedRoom.flatMap { rooms[$0] } }
    var sortedRooms: [HomeRoom] {
        rooms.values.filter { $0.visible && !$0.invited }.sorted { ($0.events.last?["origin_server_ts"].number ?? 0) > ($1.events.last?["origin_server_ts"].number ?? 0) }
    }
    /// The navigation rail badge: a red count for people waiting on you, a red dot for
    /// invitations and friend requests, and a quiet dot for any other unread activity.
    func navigationBadge(direct: Bool) -> GuDuuUnreadBadge {
        let joined = sortedRooms.filter { $0.direct == direct }
        let people = joined.reduce(0) { total, room in
            if case .count(let count) = room.badge { return total + count }
            return total
        }
        if people > 0 { return .count(people) }
        if hasInvitation(direct: direct) { return .alert }
        return joined.contains { $0.badge != .none } ? .quiet : .none
    }
    /// Someone is waiting for an answer: a channel or workspace invitation, or a friend request.
    func hasInvitation(direct: Bool) -> Bool {
        roomInvitations.contains { $0.direct == direct } ||
            (direct ? friendCandidates.contains { $0.status == "incoming" } : !workspaceInvitations.isEmpty)
    }
    /// One sidebar/directory entry per immutable peer identity; originals remain in rooms.
    var conversationRooms: [HomeRoom] {
        var seen = Set<String>()
        return sortedRooms.sorted { lhs, rhs in
            let a = lhs.events.last?["origin_server_ts"].number ?? 0
            let b = rhs.events.last?["origin_server_ts"].number ?? 0
            return a == b ? lhs.id < rhs.id : a > b
        }.compactMap { room in
            guard let peer = room.directPeer(me: userID) else { return room }
            guard seen.insert(peer).inserted else { return nil }
            var result = room
            let history = directHistory(for: room)
            result.unread = history.reduce(0) { $0 + max(0, $1.unread) }
            result.markedUnread = history.contains { $0.markedUnread }
            return result
        }
    }
    func directHistory(for room: HomeRoom) -> [HomeRoom] {
        guard let peer = room.directPeer(me: userID) else { return [] }
        return sortedRooms.filter { $0.directPeer(me: userID) == peer }
    }
    func peerIdentityLabel(for room: HomeRoom) -> String? {
        guard let peer = room.directPeer(me: userID) else { return nil }
        return verifiedNumbers[peer] ?? displayNumbers[peer] ?? peer
    }
    func conversationTitle(_ room: HomeRoom) -> String {
        let title = room.title(me: userID)
        // Someone on another server: always show which server, so nobody mistakes them for a local account.
        if room.external, let peer = room.externalPeers(me: userID).first, title != peer {
            return title + " · " + HomeFederation.server(of: peer)
        }
        guard room.direct, conversationRooms.contains(where: { $0.id != room.id && $0.direct && $0.title(me: userID) == title }),
              let identity = peerIdentityLabel(for: room) else { return title }
        return title + " · " + identity
    }
    var turns: [NodeJSON] { ai["turns"].items }
    var canSend: Bool {
        guard historyReadyForWrites else { return false }
        guard !busy, !sendingBatch, !attachmentBusy, pending[destination] == nil, !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !stagedFiles.isEmpty else { return false }
        if let room = currentRoom { return room.canSend(me: userID) && (!room.direct || directPermissions[room.id] == true) }
        return selectedRoom == nil && !ai["thread"].text.isEmpty && ai["can_send"].flag && !needsPrivacyDevicePairing
    }
    func writeDraft(_ value: String) {
        drafts[destination] = String(value.prefix(12000))
        persist()
    }
    private func persist() {
        do {
            try store.save(drafts, account: scope + "|drafts")
            try store.save(pending, account: scope + "|outbox")
            try store.save(ideas, account: scope + "|ideas")
        } catch { self.error = "Could not save on this device." }
    }
    func check() throws { guard alive, !Task.isCancelled else { throw AuthFailure.cancelled } }
    func shutdown() { localTerminal.stop(); cancelDouyin(); douyinConnection = .null; taskCredentialRefresh?.cancel(); taskCredentialRefresh = nil; if let id = activeMacOperation { NativeMacOperations.adapter?.cancel(id) }; pageWarmup?.cancel(); pageWarmup = nil; pageReads.values.forEach { $0.cancel() }; pageReads.removeAll(); pageCache.removeAll(); slackBrowser.cancel(); slackConnection = .null; dropboxBrowser.cancel(); dropboxConnection = .null; notionBrowser.cancel(); notionConnection = .null; feedLearningTask?.cancel(); xRevision = UUID(); xBrowser.cancel(); xConnection = .null; xFeed = .null; googleBrowser.cancel(); youtubeFeed = .null; googleConnection = .null; radioGenerator.shutdown(); nativeActionContext = UUID().uuidString; nativePresentation = nil; nativeLastReceipt = .null; visibleRoomEvent = nil; alive = false; resourceGeneration = UUID(); avatarRequests.values.forEach { $0.cancel() }; avatarRequests.removeAll(); avatarImages.removeAll() }
    var hasActiveAIWork: Bool {
        pending.keys.contains(where: { $0.hasPrefix("ai:") }) ||
        turns.contains { chatContract.executing($0) || $0["status"].text == "pending" || ["reading", "awaiting_summary", "summarizing"].contains($0["connection_task"]["state"].text) } ||
        !ai["active_runs"].items.isEmpty
    }
    func run() async {
        alive = true; loading = true; chatContract = ChatContract(.null)
        taskCredentialRefresh?.cancel()
        taskCredentialRefresh = Task { [weak self] in
            while let self, self.alive, !Task.isCancelled {
                await self.refreshOffscreenTaskCredentials()
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
            }
        }
        defer { taskCredentialRefresh?.cancel(); taskCredentialRefresh = nil }
        await refreshInitialContent()
        loading = false
        pageWarmup?.cancel()
        pageWarmup = Task { [weak self] in await self?.preloadPersonalPages() }
        while alive && !Task.isCancelled {
            let activeAI = hasActiveAIWork
            let streamingActive = ai["runtime"]["streaming"].flag && activeAI
            do { try await Task.sleep(for: streamingActive ? .milliseconds(450) : activeAI ? .seconds(1) : .seconds(5)); try check() } catch { return }
            // Conversation progress must not wait behind Matrix sync or stop when
            // an accepted outbox entry is replaced by a pending server turn.
            if hasActiveAIWork || (!busy && !sendingBatch && !attachmentBusy) { await refreshAI() }
            if !hasActiveAIWork { await sync() }
        }
    }
    /// Independent reads must not queue behind optional profile/directory services.
    func refreshInitialContent() async {
        async let profile: Void = loadProfile()
        async let conversation: Void = refreshAI()
        async let rooms: Void = sync()
        _ = await (profile, conversation, rooms)
    }
    private func refreshFeedInterests() async {
        async let interests: Void = refreshAI()
        async let preferences: Void = refreshFeedPreferences()
        _ = await (interests, preferences)
        await refreshInterestFeed()
    }
    func refreshFeedPage() async {
        async let interests: Void = refreshFeedInterests()
        async let radio: Void = refreshRadio()
        async let feed: Void = refreshFeed()
        async let bookmarks: Void = refreshFeedBookmarks()
        _ = await (interests, radio, feed, bookmarks)
    }
    func refresh() async { error = nil; async let profile: Void = loadProfile(); async let rooms: Void = sync(); if (!busy && !sendingBatch && !attachmentBusy) || pending.keys.contains(where:{ $0.hasPrefix("ai:") }) { await refreshAI() }; _ = await (profile, rooms) }
    func loadProfile() async {
        do {
            let profile = try await api.request("/_matrix/client/v3/profile/" + HomeAPI.component(userID))
            try check()
            profileName = profile["displayname"].text
            // Display names are optional profile data, never registration status.
            profileLoaded = true
        } catch { report(error) }
        do {
            let value = try await api.request("/organizations/api/v1/people/profile")
            try check(); number = value["number"].text.nonempty ?? value["profile"]["number"].text
        } catch { /* A directory outage must not prevent profile setup or login. */ }
    }
    func saveProfile(_ name: String) async {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, !name.isEmpty, name.count <= 64, !name.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { error = "Enter a nickname (1–64 characters)."; return }
        busy = true; error = nil
        defer { busy = false }
        do {
            let path = "/_matrix/client/v3/profile/" + HomeAPI.component(userID)
            let current = try await api.request(path); try check()
            guard current["displayname"].text == profileName else { await loadProfile(); throw NodeFailure(status:409,code:"PROFILE_CHANGED") }
            _ = try await api.request(path + "/displayname", method:"PUT", body:.object(["displayname":.string(name)]))
            let saved = try await api.request(path); try check()
            guard saved["displayname"].text == name else { throw AuthFailure.invalidResponse }
            profileName = name; profileLoaded = true; notice = "Saved"
        } catch { report(error) }
    }
    private(set) var claimingDailyAllowance = false
    func claimDailyAllowance() async -> Bool {
        let balance = AccountBalancePresentation(usage: appleSubscriptions.usage, ai: ai)
        guard !claimingDailyAllowance, aiError == nil, !appleSubscriptions.usageReadFailed, balance.canClaim else { return false }
        claimingDailyAllowance = true
        defer { claimingDailyAllowance = false }
        let day = balance.daily["claim_day"]
        do {
            try check()
            _ = try await api.ai(["action": .string("free_claim"), "revision": ai["revision"], "claim_day": day])
            try check()
        } catch {
            // A lost response may have committed. Reconcile, never replay the write.
        }
        guard alive, !Task.isCancelled else { return false }
        await refreshAI()
        await appleSubscriptions.load(refreshProducts: false)
        guard alive, !Task.isCancelled, aiError == nil, !appleSubscriptions.usageReadFailed else { return false }
        let latest = AccountBalancePresentation(usage: appleSubscriptions.usage, ai: ai).daily
        return latest["claim_day"] == day && latest["claimed_today"].flag
    }

    /// Admission recovery is read-only: no receipt flush, schedule write or replay.
    func refreshSendReadiness() async {
        guard !readingAI, switchingThreadID == nil else { return }
        readingAI = true
        let generation = aiGeneration
        let thread = ai["thread"].text
        defer { readingAI = false }
        do {
            let result = try await api.ai()
            try check()
            guard generation == aiGeneration, result["thread"].text == thread,
                  !result["revision"].text.isEmpty else { return }
            ai = result
            aiError = nil
            saveHistoryCache()
            if result["send_readiness"]["version"].number == 1 { error = nil }
        } catch { report(error) }
    }

    /// Read back after an uncertain or completed write. A poll already in flight may have
    /// started before the write, so discard it, wait for it to finish, then read fresh state.
    func reconcileAI() async {
        aiGeneration += 1
        for _ in 0..<400 where readingAI && alive { try? await Task.sleep(for: .milliseconds(50)) }
        await refreshAI()
    }
    /// Same as `reconcileAI()` for the idea and goal board.
    func reconcileIdeas() async {
        for _ in 0..<400 where ideasBusy && alive { try? await Task.sleep(for: .milliseconds(50)) }
        await refreshIdeas()
    }

    func refreshAI() async {
        guard !readingAI, switchingThreadID == nil, !startingNewChat else { return }
        readingAI = true; let generation = aiGeneration
        defer { readingAI = false }
        do {
            await flushNativeReceipts()
            let result = try await api.ai(); try check()
            guard generation == aiGeneration else { return }
            guard !result["thread"].text.isEmpty, !result["revision"].text.isEmpty else { throw AuthFailure.invalidResponse }
            chatContract = ChatContract(result)
            appleSubscriptions.loadWhenReady()
            // Another device may select a thread. Preserve this device's unsent draft separately.
            if ai != result { ai = result; saveHistoryCache() }; aiError = nil; restoringCachedAI = false
            // Initialize an unset schedule from this device only after the server
            // advertises adaptive reviews. Existing account time zones always win.
            let schedule = result["goal_schedule"]
            if chatContract.allows("goal_schedule"), !chatRunning, !attemptedGoalTimezoneInitialization, schedule["configured"] == .bool(false),
               !result["goal_heartbeat"]["review_periods"].items.isEmpty {
                attemptedGoalTimezoneInitialization = true
                var settings = schedule.dictionary
                settings.removeValue(forKey: "revision"); settings.removeValue(forKey: "configured")
                settings["timezone"] = .string(TimeZone.current.identifier)
                // Revision protection handles simultaneous devices; never replay a write.
                if let updated = try? await api.ai(["action": .string("goal_schedule"), "revision": .string(schedule["revision"].text), "settings": .object(settings)]),
                   generation == aiGeneration, alive {
                    if !updated["goal_schedule"]["revision"].text.isEmpty {
                        var snapshot = ai.dictionary
                        snapshot["goal_schedule"] = updated["goal_schedule"]
                        ai = .object(snapshot)
                    }
                }
            }
            await registerPrivacyDeviceIfNeeded()
            let key = "ai:" + result["thread"].text
            if let sent = pending[key] {
                if result["turns"].items.contains(where: { $0["id"].text == sent.id }) { acknowledge(key, sent: sent) }
                else if error == Self.checkingDelivery { error = Self.deliveryUnconfirmed }
            }
        } catch { if alive && !Task.isCancelled { aiError = describe(error) } }
    }
    func sync(force: Bool = false) async {
        if isSyncing {
            do { while isSyncing { try await Task.sleep(for:.milliseconds(50)); try check() } } catch { return }
            if !force { return }
        }
        isSyncing = true; defer { isSyncing = false }
        let started = Date()
        do {
            let filter = "{\"room\":{\"timeline\":{\"limit\":40}},\"presence\":{\"types\":[]}}"
            var query = [URLQueryItem(name:"timeout",value:"0"), URLQueryItem(name:"filter",value:filter)]
            if !since.isEmpty { query.append(URLQueryItem(name:"since",value:since)) }
            // A full sync after a cache restore or an M_UNKNOWN_POS reset omits rooms left in the
            // gap. Only rooms known before the request may be pruned; one created meanwhile stays.
            let pruneCandidates = since.isEmpty && (restoringCachedRooms || fullSyncAfterReset) ? Set(rooms.keys) : []
            let result = try await api.request("/_matrix/client/v3/sync",query:query); try check()
            guard !result["next_batch"].text.isEmpty else { throw AuthFailure.invalidResponse }
            if !pruneCandidates.isEmpty {
                let visibleIDs = Set(result["rooms"]["join"].dictionary.keys).union(result["rooms"]["invite"].dictionary.keys)
                for id in pruneCandidates where !visibleIDs.contains(id) {
                    rooms.removeValue(forKey: id); directPermissions.removeValue(forKey: id); channelAITurns.removeValue(forKey: id)
                    if selectedRoom == id { selectedRoom = nil }
                }
            }
            fullSyncAfterReset = false
            for id in result["rooms"]["leave"].dictionary.keys {
                rooms.removeValue(forKey:id); directPermissions.removeValue(forKey:id); channelAITurns.removeValue(forKey:id)
                if selectedRoom == id { selectedRoom = nil; error = "This conversation is no longer available." }
            }
            for (id, update) in result["rooms"]["invite"].dictionary {
                var room = HomeRoom(id:id); room.invited = true
                room.merge(.object(["state":.object(["events":update["invite_state"]["events"]])]))
                rooms[id] = room
            }
            for (id, update) in result["rooms"]["join"].dictionary {
                var room = rooms[id] ?? HomeRoom(id:id); room.invited = false; room.merge(update); rooms[id] = room
                if let sent = pending[id], room.events.contains(where: { $0["sender"].text == userID && $0["unsigned"]["transaction_id"].text == sent.id }) { acknowledge(id, sent:sent) }
            }
            since = result["next_batch"].text; roomError = nil; restoringCachedRooms = false; lastSuccessfulSyncStart = started; saveHistoryCache()
            PhoneNotifications.shared.routePending()
            await refreshDirectPermission()
            await markRead()
        } catch {
            if let failure = error as? NodeFailure, failure.code == "M_UNKNOWN_POS" { since = ""; fullSyncAfterReset = true }
            if alive && !Task.isCancelled { roomError = describe(error) }
        }
    }
    func openRoom(_ id: String) { guard let room = rooms[id], room.visible, !room.invited else { return }; selectedRoom = id; selectedTab = "Main chat"; error = nil; roomError = nil; saveHistoryCache(); Task { await refreshDirectPermission(); await markRead(); await connectPrivateChatAvatars(id) } }
    #if DEBUG
    func auditRoomCounts() async {
        do {
            let result = try await api.request("/_matrix/client/v3/joined_rooms")
            try check()
            guard case .array = result["joined_rooms"] else { throw AuthFailure.invalidResponse }
            let direct = sortedRooms.filter(\.direct)
            let peers = Set(direct.compactMap { $0.directPeer(me: userID) })
            print("GuDuu direct audit: rooms=\(direct.count) valid_peers=\(peers.count) invalid_pairs=\(direct.filter { $0.directPeer(me: userID) == nil }.count) entries=\(conversationRooms.filter(\.direct).count)")
            print("GuDuu room audit: server_joined=\(result["joined_rooms"].items.count) sync_joined=\(rooms.values.filter { !$0.invited }.count) visible=\(sortedRooms.count) invitations=\(roomInvitations.count)")
        } catch { print("GuDuu room audit: unavailable") }
    }
    #endif
    var roomInvitations: [HomeRoom] {
        rooms.values.filter { $0.visible && $0.invited }.sorted { $0.id < $1.id }
    }
    func respondToInvitation(_ id: String, accept: Bool) async {
        guard !roomActionBusy, let room = rooms[id], room.invited, room.visible,
              !accept || !room.encrypted else { return }
        roomActionBusy = true; roomActionError = nil
        defer { roomActionBusy = false }
        do {
            if accept, room.direct {
                let pair = room.content("m.room.create")["co.guduu.direct.participants"].items.map(\.text)
                if pair.count == 2, pair.contains(userID), let peer = pair.first(where: { $0 != userID }),
                   let friend = friendCandidates.first(where: { $0.peer == peer && $0.status == "friend" }) {
                    try await publishFriendshipProof(peer: peer, room: friend.id)
                }
            }
            _ = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(id) + (accept ? "/join" : "/leave"),method:"POST",body:.object([:]))
            try check()
            rooms.removeValue(forKey:id)
            await sync()
            if accept { openRoom(id) }
        } catch { if alive && !Task.isCancelled { roomActionError = describe(error) } }
    }
    func refreshDirectPermission() async {
        guard let room = currentRoom, room.direct else { return }
        do {
            let value = try await api.request("/_synapse/client/guduu-direct-privacy", query: [URLQueryItem(name:"room",value:room.id)])
            try check()
            directPermissions[room.id] = value["version"].number == 1 && value["enforced"].flag && value["allowed"].flag
            if selectedRoom == room.id { roomError = nil }
        } catch {
            directPermissions[room.id] = false
            if selectedRoom == room.id, alive, !Task.isCancelled { roomError = describe(error) }
        }
    }
    func setVisibleRoomEvent(room: String?, event: String?) async {
        guard let room, let event, selectedRoom == room, selectedTab == "Main chat",
              rooms[room]?.messages().last?["event_id"].text == event else {
            visibleRoomEvent = nil
            return
        }
        visibleRoomEvent = (room, event)
        await markRead()
    }
    private func markRead() async {
        guard !restoringCachedRooms, selectedTab == "Main chat", let room = currentRoom, !room.encrypted,
              let event = room.messages().last?["event_id"].text,
              visibleRoomEvent?.room == room.id, visibleRoomEvent?.event == event,
              acknowledgedEvents[room.id] != event || room.markedUnread else { return }
        do {
            if acknowledgedEvents[room.id] != event {
                _ = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(room.id) + "/receipt/m.read/" + HomeAPI.component(event),method:"POST",body:.object([:]))
                try check(); acknowledgedEvents[room.id] = event
                rooms[room.id]?.readEvents[userID] = event; saveHistoryCache()
                if rooms[room.id]?.messages().last?["event_id"].text == event { rooms[room.id]?.unread = 0; rooms[room.id]?.mentions = 0 }
            }
            if room.markedUnread, selectedRoom == room.id, selectedTab == "Main chat", visibleRoomEvent?.event == event, rooms[room.id]?.messages().last?["event_id"].text == event {
                _ = try await api.request("/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/rooms/" + HomeAPI.component(room.id) + "/account_data/m.marked_unread",method:"PUT",body:.object(["unread":.bool(false)]))
                try check(); rooms[room.id]?.markedUnread = false
            }
        } catch { /* Read receipt failure does not replay any message. */ }
    }
    static func memoryOrigin(_ item: NodeJSON, snapshot: NodeJSON) -> NodeJSON {
        if item["origin"] != .null { return item["origin"] }
        let turnID = item["source_turn"].text
        let threadID = snapshot["thread"].text
        guard item["source"].text == "chat", item["version"].number == 1,
              !threadID.isEmpty, !turnID.isEmpty,
              let turn = snapshot["turns"].items.first(where: { $0["id"].text == turnID }),
              turn["status"].text == "succeeded" else { return .null }
        let text = turn["text"].text
        guard let separator = text.firstIndex(where: { $0 == ":" || $0 == "：" }),
              ["remember", "\u{8bb0}住", "記住"].contains(text[..<separator].trimmingCharacters(in: .whitespacesAndNewlines).lowercased()),
              text[text.index(after: separator)...].trimmingCharacters(in: .whitespacesAndNewlines) == item["content"].text else { return .null }
        return .object(["kind": .string("conversation"), "thread": .string(threadID), "turn": .string(turnID)])
    }

    func openAI(_ id: String? = nil, new: Bool = false) async {
        guard !busy, !sendingBatch, !attachmentBusy else { return }
        selectedRoom = nil; selectedTab = "Main chat"; error = nil; saveHistoryCache()
        guard new || (id != nil && id != ai["thread"].text) else { return }
        busy = true; aiGeneration += 1
        switchingThreadID = new ? nil : id
        startingNewChat = new
        defer { busy = false; switchingThreadID = nil; startingNewChat = false }
        do {
            var body: [String:NodeJSON] = ["action":.string(new ? "restart" : "select"),"revision":ai["revision"]]
            if let id, !new { body["thread"] = .string(id) }
            let result = try await api.ai(body); try check(); ai = result; restoringCachedAI = false; saveHistoryCache()
        } catch { switchingThreadID = nil; startingNewChat = false; report(error); await refreshAI() }
    }
    /// Explicit user entry. Preserve all existing drafts and never auto-send them.
    func prepareGoalConversation(_ starter: GoalConversationStarter, language: String) async -> Bool {
        await prepareConversationIntent(starter.prompt(language))
    }
    /// Entry points prepare an editable draft; only Send may execute a conversation.
    /// With `thread`, the draft goes to that conversation when it still opens.
    func prepareConversationIntent(_ prompt: String, thread: String? = nil) async -> Bool {
        guard alive, !busy, !sendingBatch, !attachmentBusy,
              !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
        await openAI(thread?.nonempty)
        guard alive, selectedTab == "Main chat", selectedRoom == nil else { return false }
        writeDraft(draft.isEmpty ? prompt : draft + "\n\n" + prompt)
        return true
    }
    var aiName: String { ai["settings"]["name"].text.nonempty ?? "GuDuu" }
    var preferenceNotice: String?
    /// Set when a Main AI message waits for agreement to the GuDuu AI data notice.
    var aiDataNotice: AIDataNoticeRequest?
    /// Set when Main AI refused a message for lack of credits or plan; shows claim and plans.
    var creditsPrompt: CreditsPrompt?
    var preferencesUnknown = false
    /// Same versioned personal AI actions as web. Never retry an uncertain mutation.
    func saveAIPreference(_ fields: [String:NodeJSON], revision: String) async -> Bool {
        guard !busy, !chatRunning, !preferencesUnknown, aiError == nil,
              !revision.isEmpty, revision == ai["revision"].text,
              ["interest_preferences","interest_accept","interest_reject","name","settings","avatar","model_preferences","model_consent","ai_data_consent","personalization_save","rules_save","memory_save","memory_toggle","memory_preferences","memory_accept","memory_reject","memory_delete"].contains(fields["action"]?.text ?? "") else {
            preferenceNotice = AuthCopy.interface("The data changed or a request is still in progress. Check again before saving.", language: AuthCopy.language); return false
        }
        busy = true; aiGeneration += 1; preferenceNotice = nil
        defer { busy = false }
        var body = fields; body["revision"] = .string(revision)
        do {
            let result = try await api.ai(body); try check()
            guard !result["revision"].text.isEmpty, !result["thread"].text.isEmpty else { throw AuthFailure.invalidResponse }
            ai = result
            guard Self.preferenceReceiptMatches(body,result) else { throw AuthFailure.invalidResponse }
            preferenceNotice = AuthCopy.interface("Saved and synced.", language: AuthCopy.language); return true
        } catch {
            preferencesUnknown = !((error as? NodeFailure)?.definitive ?? false)
            preferenceNotice = preferencesUnknown ? AuthCopy.interface("The save is unconfirmed and will not be resent automatically. Reload and check the content.", language: AuthCopy.language) : describe(error)
            await refreshAI(); return false
        }
    }
    static func preferenceReceiptMatches(_ body:[String:NodeJSON],_ result:NodeJSON) -> Bool {
        let id = body["id"] ?? .null
        let saved = result["memories"].items.first { $0["id"] == id }
        switch body["action"]?.text {
        case "name": return result["settings"]["name"] == body["name"]
        case "settings": return result["settings"]["enabled"] == body["enabled"]
        case "avatar":
            guard let bytes = Data(base64Encoded:result["settings"]["avatar"].text) else { return false }
            return bytes.count <= 2 * 1024 * 1024 && bytes.starts(with:[137,80,78,71,13,10,26,10])
        case "memory_save","memory_accept":
            guard let saved else { return false }
            if body["action"]?.text == "memory_accept" { guard case .array = result["memory_suggestions"] else { return false } }
            return ["content","enabled","pinned","expires_at","profile"].allSatisfy { body[$0] == nil || saved[$0] == body[$0] }
                && (body["replaces"]?.items ?? []).allSatisfy { old in !result["memories"].items.contains { $0["id"] == old } }
                && (body["action"]?.text != "memory_accept" || !result["memory_suggestions"].items.contains { $0["id"] == id })
        case "memory_delete":
            guard case .array = result["memories"] else { return false }; return saved == nil
        case "memory_toggle": return saved?["enabled"] == body["enabled"]
        case "memory_reject":
            guard case .array = result["memory_suggestions"] else { return false }
            return !result["memory_suggestions"].items.contains { $0["id"] == id }
        case "memory_preferences": return result["suggestions_enabled"] == body["enabled"]
        case "model_preferences":
            return result["settings"]["selection"] == body["selection"] && result["settings"]["platform_model"] == body["platform_model"]
                && Set(result["model_controls"]["auto_premium_pools"].items.map(\.text)) == Set((body["auto_premium_pools"]?.items ?? []).map(\.text))
        case "model_consent":
            return result["model_controls"]["fable_consented"] == body["accepted"]
                && (body["platform_model"] == nil || result["settings"]["platform_model"] == body["platform_model"])
        case "ai_data_consent":
            return result["ai_data_notice"]["accepted"] == body["accepted"] && result["ai_data_notice"]["policy_version"] == body["policy_version"]
        case "interest_preferences":
            return result["feed_interest_discovery"]["supported"].flag && result["feed_interest_discovery"]["enabled"] == body["enabled"]
        case "interest_accept", "interest_reject":
            guard result["feed_interest_discovery"]["supported"].flag,
                  case .array = result["feed_interest_discovery"]["suggestions"],
                  !result["feed_interest_discovery"]["suggestions"].items.contains(where: { $0["id"] == id }) else { return false }
            return body["action"]?.text == "interest_reject" || feedProfileTopics(result).contains { $0.caseInsensitiveCompare(body["name"]?.text ?? "") == .orderedSame }
        case "personalization_save":
            guard let section = body["section"]?.text, ["personal", "work", "style"].contains(section), let value = body["value"] else { return false }
            return result["personalization_supported"].flag && result["personalization"][section] == value
        case "rules_save":
            return result["personal_rules"]["enabled"] == body["enabled"]
                && result["personal_rules"]["text"].text.trimmingCharacters(in: .whitespacesAndNewlines) == (body["text"]?.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        default: return false
        }
    }
    var availableAIModels: [NodeJSON] = []
    var aiModelsLoaded = false
    func loadAIModels() async {
        guard !busy, !ai["model_controls"]["unified"].flag else { return }
        busy = true; aiGeneration += 1
        defer { busy = false }
        do {
            let value = try await api.ai(["action":.string("models"),"revision":ai["revision"]]); try check()
            guard case .array = value["platform_models"], !value["revision"].text.isEmpty else { throw AuthFailure.invalidResponse }
            ai = value; availableAIModels = value["platform_models"].items; aiModelsLoaded = true; preferenceNotice = nil
        } catch { preferenceNotice = describe(error) }
    }
    func reviewAIPreferences() async {
        await refreshAI()
        if aiError == nil { preferencesUnknown = false; preferenceNotice = nil }
    }
    var chatRunning: Bool { busy || sendingBatch || attachmentBusy || pending[destination] != nil || turns.contains { $0["status"].text == "pending" } || !ai["active_runs"].items.isEmpty }
    var recentAIThreads: [NodeJSON] {
        ai["threads"].items.filter { !$0["id"].text.isEmpty }.sorted {
            if $0["updated"].number != $1["updated"].number { return $0["updated"].number > $1["updated"].number }
            return $0["id"].text < $1["id"].text
        }
    }
    /// Conversations listed under Main chat. The main conversation has its own row and is never
    /// deleted, so every conversation listed here can be deleted.
    var subAIThreads: [NodeJSON] {
        let main = ai["main_thread"].text
        return recentAIThreads.filter { main.isEmpty || $0["id"].text != main }
    }
    /// True while the open conversation is the main one, as opposed to one listed under it.
    var showingMainChat: Bool {
        selectedRoom == nil && !startingNewChat && (ai["main_thread"].text.isEmpty || ai["thread"].text == ai["main_thread"].text)
    }
    /// The Main chat row always opens the main conversation, like a pinned primary chat.
    func openMainChat() async {
        let main = ai["main_thread"].text
        await openAI(main.isEmpty ? nil : main)
    }
    var chatTitle: String { ai["threads"].items.first { $0["id"].text == ai["thread"].text }?["title"].text ?? "GuDuu" }
    func changeChat(title: String? = nil, delete: Bool = false) async -> Bool {
        guard selectedRoom == nil, !chatRunning, !ai["thread"].text.isEmpty else { return false }
        let thread = ai["thread"].text
        guard !delete || thread != ai["main_thread"].text else { return false }
        let name = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard delete || (!name.isEmpty && name.count <= 80 && !name.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)) else { return false }
        busy = true; aiGeneration += 1; error = nil
        defer { busy = false }
        var body: [String:NodeJSON] = ["action":.string(delete ? "delete_thread" : "rename_thread"), "revision":ai["revision"], "thread":.string(thread), "previous_title":.string(chatTitle)]
        if delete { body["consent"] = .bool(true) } else { body["title"] = .string(name) }
        do {
            let result = try await api.ai(body); try check()
            guard ai["thread"].text == thread else { return false }
            ai = result
            return true
        } catch { report(error); await refreshAI(); return false }
    }
    /// Whether a conversation in the history list can be deleted now. The
    /// primary conversation always stays, and the server refuses while a reply runs.
    func canDeleteChat(_ id: String) -> Bool {
        !id.isEmpty && id != ai["main_thread"].text && !chatRunning && !attachmentBusy
            && ai["threads"].items.contains { $0["id"].text == id }
    }
    /// Why a conversation in the history list cannot be deleted now, or nil when it can.
    /// Mirrors the server: the primary conversation always stays, and nothing is
    /// deleted while a task is still running or waiting for a confirmation.
    func chatDeletionBlock(_ id: String) -> String? {
        if id == ai["main_thread"].text { return "The main conversation cannot be deleted." }
        if chatRunning || attachmentBusy { return "A task is running or waiting for your confirmation. Finish or cancel it first." }
        if !ai["threads"].items.contains(where: { $0["id"].text == id }) { return "This conversation is no longer available." }
        return nil
    }
    /// Delete one conversation from the history list. The open conversation
    /// keeps its own path; any other one is deleted by id and title, so a
    /// conversation renamed elsewhere is refused instead of deleted.
    func deleteChat(_ id: String) async -> Bool {
        guard canDeleteChat(id) else { return false }
        if selectedRoom == nil && id == ai["thread"].text { return await changeChat(delete: true) }
        guard !busy, let title = ai["threads"].items.first(where: { $0["id"].text == id })?["title"] else { return false }
        busy = true; error = nil
        let generation = aiGeneration
        defer { busy = false }
        let body: [String:NodeJSON] = ["action":.string("delete_thread"), "revision":ai["revision"], "thread":.string(id), "previous_title":.string(title.text), "consent":.bool(true)]
        do {
            let result = try await api.ai(body); try check()
            if generation == aiGeneration && result["thread"].text == ai["thread"].text { ai = result } else { await refreshAI() }
            return true
        } catch { report(error); await refreshAI(); return false }
    }
    var stagedFiles: [ComposerFile] { localAttachments[destination] ?? [] }
    /// Files of a queued message stay on disk for a retry, but they have left the composer.
    private var queuedFileIDs: Set<String> { Set(pending[destination]?.attachmentIDs ?? []) }
    var composerFiles: [ComposerFile] { stagedFiles.filter { !queuedFileIDs.contains($0.id) } }
    var composerUploads: [NodeJSON] {
        guard selectedRoom == nil else { return [] }
        let staged = Set(stagedFiles.map(\.id))
        return ai["attachments"].items.filter { !staged.contains($0["id"].text) && !queuedFileIDs.contains($0["id"].text) }
    }
    var queuedFileNames: [String] {
        let confirmed = Set(pending[destination]?.confirmedFiles ?? [])
        return (pending[destination]?.attachmentIDs ?? []).filter { !confirmed.contains($0) }.compactMap { id in
            stagedFiles.first { $0.id == id }?.name
                ?? (selectedRoom == nil ? ai["attachments"].items.first { $0["id"].text == id }?["name"].text : nil)
        }
    }
    var attachmentCount: Int { Set((selectedRoom == nil ? ai["attachments"].items.map { $0["id"].text } : []) + stagedFiles.map(\.id)).count }
    private func saveAttachmentDrafts() throws {
        var directory = attachmentURL.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var values = URLResourceValues(); values.isExcludedFromBackup = true; try directory.setResourceValues(values)
        // Each file is written once beside the index; rewriting every file on each change would
        // stall the interface with room attachments of up to 25 MB.
        let folder = attachmentURL.deletingPathExtension()
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let files = localAttachments.values.flatMap { $0 }
        for file in files {
            let blob = folder.appendingPathComponent(file.id)
            if !FileManager.default.fileExists(atPath: blob.path) { try file.data.write(to: blob, options: [.atomic, .completeFileProtection]) }
        }
        let index = localAttachments.mapValues { $0.map { AttachmentDraft(id: $0.id, name: $0.name, data: nil) } }
        try JSONEncoder().encode(index).write(to: attachmentURL, options: [.atomic, .completeFileProtection])
        let kept = Set(files.map(\.id))
        for name in (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? [] where !kept.contains(name) {
            try? FileManager.default.removeItem(at: folder.appendingPathComponent(name))
        }
    }
    private struct AttachmentDraft: Codable { let id: String; let name: String; let data: Data? }
    /// Drafts saved by earlier versions carry their bytes inside the index.
    private static func loadAttachmentDrafts(_ url: URL) -> [String: [ComposerFile]] {
        guard let data = try? Data(contentsOf: url), let index = try? JSONDecoder().decode([String: [AttachmentDraft]].self, from: data) else { return [:] }
        let folder = url.deletingPathExtension()
        return index.mapValues { $0.compactMap { draft in
            guard (draft.id as NSString).lastPathComponent == draft.id,
                  let bytes = draft.data ?? (try? Data(contentsOf: folder.appendingPathComponent(draft.id))) else { return nil }
            return ComposerFile(restoring: draft.id, name: draft.name, data: bytes)
        } }
    }
    @discardableResult func stageFiles(_ files: [ComposerFile], thread: String) -> Bool {
        guard canAttach, (selectedRoom == nil ? destination == "ai:" + thread : destination == thread) else { return false }
        guard attachmentCount + files.count <= ComposerFile.maxCount else { attachmentError = "ATTACHMENT_LIMIT"; return false }
        do {
            for file in files { try ComposerFile.validate(name: file.name, data: file.data, room: selectedRoom != nil) }
            let old = localAttachments[destination]
            localAttachments[destination, default: []].append(contentsOf: files)
            do { try saveAttachmentDrafts() } catch { localAttachments[destination] = old; throw error }
            attachmentError = nil; return true
        } catch { attachmentError = (error as? NodeFailure)?.code ?? "ATTACHMENT_INVALID"; return false }
    }
    func discardStagedFile(_ id: String) async {
        guard !busy, !sendingBatch, pending[destination] == nil, selectedRoom != nil || !chatRunning else { return }
        let key = destination
        if selectedRoom == nil && ai["attachments"].items.contains(where: { $0["id"].text == id }) {
            await removeAttachment(id)
            guard destination == key, !ai["attachments"].items.contains(where: { $0["id"].text == id }) else { return }
        }
        localAttachments[key]?.removeAll { $0.id == id }
        do { try saveAttachmentDrafts() } catch { attachmentError = "ATTACHMENT_INVALID" }
    }
    var canAttach: Bool {
        guard historyReadyForWrites else { return false }
        guard !busy, !sendingBatch, !attachmentBusy, pending[destination] == nil, attachmentCount < ComposerFile.maxCount else { return false }
        if let room = currentRoom { return room.canSend(me:userID) && (!room.direct || directPermissions[room.id] == true) }
        return selectedRoom == nil && !ai["thread"].text.isEmpty && !chatRunning && ai["can_send"].flag
    }
    var replySuggestion: String? {
        guard selectedRoom == nil, !chatRunning, let last = turns.last, last["status"].text == "succeeded" else { return nil }
        let text = last["prompt_suggestion"].text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !text.isEmpty && text.count <= 400 ? text : nil
    }
    func useSuggestion(_ value: String) {
        guard draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, replySuggestion == value else { return }
        writeDraft(value)
    }
    func uploadAttachment(_ file: ComposerFile, thread: String, batch: Bool = false) async -> Bool {
        guard (batch ? sendingBatch && !attachmentBusy && !busy : canAttach), ai["thread"].text == thread else { return false }
        attachmentBusy = true; attachmentError = nil; aiGeneration += 1
        defer { attachmentBusy = false }
        do {
            try ComposerFile.validate(name: file.name, data: file.data)
            // Reusing the selected file ID allows explicit recovery without duplicate uploads.
            let result = try await api.ai(["action":.string("attachment_upload"), "revision":ai["revision"], "thread":.string(thread), "id":.string(file.id), "name":.string(file.name), "data":.string(file.data.base64EncodedString())])
            try check()
            guard ai["thread"].text == thread, result["thread"].text == thread,
                  result["attachments"].items.contains(where: { $0["id"].text == file.id }) else { throw AuthFailure.invalidResponse }
            ai = result
            return true
        } catch {
            attachmentError = (error as? NodeFailure)?.code ?? "ATTACHMENT_INVALID"
            await reconcileAI()
            if ai["thread"].text == thread, ai["attachments"].items.contains(where: { $0["id"].text == file.id }) { attachmentError = nil; return true }
            return false
        }
    }
    func removeAttachment(_ id: String) async {
        guard selectedRoom == nil, !chatRunning, !attachmentBusy, ai["attachments"].items.contains(where: { $0["id"].text == id }) else { return }
        let thread = ai["thread"].text
        attachmentBusy = true; attachmentError = nil; aiGeneration += 1
        defer { attachmentBusy = false }
        do {
            let result = try await api.ai(["action":.string("attachment_remove"),"revision":ai["revision"],"thread":.string(thread),"id":.string(id)])
            try check()
            guard ai["thread"].text == thread, result["thread"].text == thread else { throw AuthFailure.invalidResponse }
            ai = result
        } catch { attachmentError = (error as? NodeFailure)?.code ?? "ATTACHMENT_CHANGED"; await reconcileAI() }
    }
    func send() async {
        guard canSend else { return }
        let key = destination
        let rawDraft = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        if currentRoom?.direct != true, rawDraft.hasPrefix("/"), let token = rawDraft.split(whereSeparator: { $0.isWhitespace }).first {
            let context: NativeSlashCommandItem.Context = currentRoom == nil ? .mainAI : currentRoom?.direct == true ? .direct : .channel
            let commands = NativeSlashCommandItem.catalog(skills: ai["skills"].items, commands: ai["commands"].items, language: AuthCopy.language, context: context)
            guard let command = commands.first(where: { $0.command == String(token) }), command.available else {
                error = AuthCopy.text("This command is not connected. Nothing was sent.", language: AuthCopy.language)
                return
            }
            guard rawDraft.count > token.count else {
                error = AuthCopy.text("Enter your request after the command.", language: AuthCopy.language)
                return
            }
        }
        let activeMention = selectedRoom.flatMap { selectedMentions[$0] }
        let text = activeMention.map { ChannelMentionFormat.encode(displayName: $0.displayName, userID: $0.userID) + " " + rawDraft } ?? rawDraft
        // Ask before anything, including attachments, reaches Main AI or a mentioned AI avatar.
        if selectedRoom == nil || (currentRoom?.direct == true && activeMention?.isAI == true), waitForAIDataNotice(sending: key) { return }
        let files = stagedFiles
        let thread = ai["thread"].text
        let expected = Set((selectedRoom == nil ? ai["attachments"].items.map { $0["id"].text } : []) + files.map(\.id))
        sendingBatch = true
        defer { sendingBatch = false }
        if selectedRoom == nil {
            for file in files where !ai["attachments"].items.contains(where: { $0["id"].text == file.id }) {
                guard destination == key, await uploadAttachment(file, thread: thread, batch: true) else { return }
            }
            guard destination == key, Set(ai["attachments"].items.map { $0["id"].text }) == expected else { attachmentError = "ATTACHMENT_CHANGED"; return }
        }
        var dispatch: NodeJSON?
        if let room = selectedRoom, rooms[room]?.kind == "personal" {
            do {
                let raw = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(room) + "/state", allowArray:true)
                var current = HomeRoom(id:room)
                for event in raw.items { current.state[event["type"].text + "|" + event["state_key"].text] = event }
                let directory = try await api.ai(["action":.string("personal_channel_directory"),"revision":.string(""),"room":.string(room)])
                channelDirectories[room] = directory["channel_identities"].items
                try check(); guard destination == key else { return }
                dispatch = current.personalDispatch(me:userID, text:text, identities:directory["channel_identities"].items)
                if dispatch != nil, waitForAIDataNotice(sending: key) { return }
            } catch { report(error); return }
        }
        let scoped = key.hasPrefix("ai:") && (expected.isEmpty || ai["runtime"]["private_context_send"].flag) && !strictSendReview && !recordNextReplay
            && ai["runtime"]["current_conversation_send"].flag
            && (!ai["privacy_pairing"]["required"].flag || privacyDeviceReady)
        let sent = HomePending(id:UUID().uuidString.replacingOccurrences(of:"-",with:"").lowercased(), destination:key, text:text, attachmentIDs: Array(expected).sorted(), channelDispatch:dispatch, sourceDraft:rawDraft, composerHandledAtQueue:true, sourceMentionID:activeMention?.userID, sourceMention:activeMention, recordReplay:recordNextReplay ? true : nil)
        // Recheck after attachment uploads, before consuming the draft or queueing a turn.
        guard !needsPrivacyDevicePairing else { return }
        if scoped && ai["privacy_pairing"]["required"].flag {
            do { _ = try conversationSendProof(sent, privateContext: ai["runtime"]["private_context_send"].flag) }
            catch { report(error); return }
        }
        pending[key] = sent
        do { try store.save(pending, account:scope + "|outbox") }
        catch { pending.removeValue(forKey:key); report(error); return }
        if sent.recordReplay == true { replayCaptureThread = nil }
        // The message now belongs to the outbox, so the composer is free for the next one.
        if drafts[key]?.trimmingCharacters(in: .whitespacesAndNewlines) == rawDraft {
            drafts[key] = ""
            if selectedMentions[key]?.userID == activeMention?.userID { selectedMentions.removeValue(forKey: key) }
            persist()
        }
        await deliver(sent, currentConversationSend: scoped)
    }
    /// Voice messages go to rooms that are not encrypted. Main AI takes text only.
    var voiceMessagesSupported: Bool { currentRoom.map { !$0.encrypted } ?? false }
    var canSendVoice: Bool {
        guard historyReadyForWrites else { return false }
        guard !busy, !sendingBatch, !attachmentBusy, pending[destination] == nil,
              let room = currentRoom, !room.encrypted else { return false }
        return room.canSend(me:userID) && (!room.direct || directPermissions[room.id] == true)
    }
    func sendVoice(_ audio: VoiceMessageDraft, text: String, destination target: String) async -> Bool {
        guard destination == target, canSendVoice else { return false }
        do { try audio.validate() } catch { report(error); return false }
        let sent = HomePending(id:UUID().uuidString.lowercased(),destination:target,text:text,audio:audio)
        pending[target] = sent
        do { try store.save(pending,account:scope + "|outbox") }
        catch { pending.removeValue(forKey:target); report(error); return false }
        await deliver(sent)
        return pending[target] == nil && error == nil
    }
    func retryRoom() async {
        guard historyReadyForWrites else { return }
        guard !busy, let id = selectedRoom, let sent = pending[id] else { return }
        await deliver(sent) // Same Matrix transaction ID, never a new duplicate message.
    }
    /// A Main AI message whose delivery is unknown is sent again with the same message ID.
    /// The node answers with the turn it already has, so the request never runs twice; a
    /// message that never arrived is admitted once. Without this the conversation stays locked.
    func retryAI() async {
        guard historyReadyForWrites, !busy, selectedRoom == nil else { return }
        let key = destination
        guard key.hasPrefix("ai:"), let sent = pending[key] else { return }
        await deliver(sent)
    }
    /// The connection dropped before the reply; the next successful read settles it either way.
    static let checkingDelivery = "The connection was interrupted. Checking whether your message arrived…"
    static let deliveryUnconfirmed = "Delivery is unconfirmed. Refresh to check; the message will not be sent again automatically."
    private func deliver(_ sent: HomePending, currentConversationSend: Bool = false) async {
        busy = true; error = nil; notice = nil
        defer { busy = false }
        var submitted = false
        aiGeneration += 1
        let generation = aiGeneration
        do {
            if sent.destination.hasPrefix("ai:") {
                guard sent.destination == "ai:" + ai["thread"].text else { throw AuthFailure.cancelled }
                var payload: [String: NodeJSON] = ["action":.string("send"),"revision":ai["revision"],"thread":ai["thread"],"id":.string(sent.id),"text":.string(sent.text),"consent":.bool(true),"attachments":.array((sent.attachmentIDs ?? []).map(NodeJSON.string))]
                if currentConversationSend && !strictSendReview && ai["runtime"]["current_conversation_send"].flag {
                    let privateContext = ai["runtime"]["private_context_send"].flag
                    let scope = NodeJSON.string(privateContext ? "private_context" : "current_conversation")
                    if ai["privacy_pairing"]["required"].flag {
                        payload["send_proof"] = try conversationSendProof(sent, privateContext: privateContext)
                        payload["send_scope"] = scope
                    } else { payload["send_scope"] = scope }
                }
                if sent.recordReplay == true { payload["record_replay"] = .bool(true) }
                if ai["runtime"]["surface_context"].flag {
                    // Read current local values at send time, not an earlier screen visit.
                    nativeActionContext = UUID().uuidString
                    nativeActionIssuedAt = Date(); nativePresentation = nil
                    nativeActionThread = ai["thread"].text
                    nativeExpectedProfileName = profileName
                    if ai["runtime"]["surface_context_version"].number >= 3 {
                        nativePermissions = await NativeSystemPermissions.snapshot()
                        try check()
                        guard generation == aiGeneration, sent.destination == "ai:" + ai["thread"].text else { throw AuthFailure.cancelled }
                    }
                    uiSurface = ai["runtime"]["surface_context_version"].number >= 2 ? capabilitySnapshot() : NativeAppCapabilities.snapshot()
                    payload["client_surface"] = uiSurface
                }
                submitted = true
                let result = try await api.ai(payload)
                try check(); if generation == aiGeneration { ai = result; nativeActionAIRevision = result["revision"].text }
                guard result["turns"].items.contains(where:{$0["id"].text == sent.id}) else { throw AuthFailure.invalidResponse }
            } else {
                await deliverRoom(sent)
                return
            }
            acknowledge(sent.destination,sent:sent)
        } catch {
            // A 401 after the message left may follow a committed reply: the node rechecks the
            // sign-in at the end, and the token can be renewed meanwhile. Reconcile, never resend.
            let lateSignIn = submitted && (error as? NodeFailure)?.status == 401
            if !submitted || ((error as? NodeFailure)?.definitive == true && !lateSignIn) {
                returnToComposer(sent)
                pending.removeValue(forKey:sent.destination)
                persist()
                report(error)
                if (error as? NodeFailure)?.code == "NOT_READY" {
                    // Read admission again after a definitive rejection; never resend.
                    await refreshSendReadiness()
                } else if let failure = error as? NodeFailure, failure.status == 409 {
                    if let reason = CreditsPrompt.Reason(code: failure.code) { creditsPrompt = CreditsPrompt(reason: reason) }
                    // The conversation may have moved on; read it again so the next tap uses
                    // the current state. The draft stays in the composer and nothing is resent.
                    await refreshAI()
                }
            }
            else {
                // A poll may already have shown that the node has this message. Only its reply was
                // cut off, and polling reads that back, so there is nothing to warn about.
                if pending[sent.destination]?.id == sent.id { self.error = Self.checkingDelivery }
                await refreshAI()
            }
        }
    }
    private func deliverRoom(_ sent: HomePending) async {
        do {
            let path = "/_matrix/client/v3/rooms/" + HomeAPI.component(sent.destination)
            // Recheck live membership, power levels and encryption before every send/retry.
            let member = try await api.request(path + "/state/m.room.member/" + HomeAPI.component(userID))
            guard member["membership"].text == "join" else { throw NodeFailure(status:403,code:"M_FORBIDDEN") }
            do { _ = try await api.request(path + "/state/m.room.encryption/"); throw NodeFailure(status:403,code:"ENCRYPTED_ROOM") }
            catch let e as NodeFailure where e.status == 404 { /* Explicitly unencrypted. */ }
            let powers: NodeJSON
            do { powers = try await api.request(path + "/state/m.room.power_levels/") }
            catch let e as NodeFailure where e.status == 404 { powers = .object([:]) }
            var room = rooms[sent.destination] ?? HomeRoom(id:sent.destination)
            room.state["m.room.member|" + userID] = .object(["content":member])
            room.state["m.room.power_levels|"] = .object(["content":powers])
            guard room.canSend(me:userID) else { throw NodeFailure(status:403,code:"M_FORBIDDEN") }
            if room.direct {
                let privacy = try await api.request("/_synapse/client/guduu-direct-privacy",query:[URLQueryItem(name:"room",value:room.id)])
                guard privacy["version"].number == 1, privacy["enforced"].flag, privacy["allowed"].flag else { throw NodeFailure(status:403,code:"DIRECT_RESTRICTED") }
            }
            try check()
            for id in sent.attachmentIDs ?? [] {
                if pending[sent.destination]?.confirmedFiles?.contains(id) == true { continue }
                guard let file = localAttachments[sent.destination]?.first(where: { $0.id == id }) else { throw NodeFailure(status:409,code:"ATTACHMENT_CHANGED") }
                try ComposerFile.validate(name:file.name,data:file.data,room:true)
                var uri = pending[sent.destination]?.uploadedFiles?[id]
                if uri == nil {
                    let bytes = try await api.media(path:"/_matrix/media/v3/upload?filename=" + HomeAPI.component(file.name),data:file.data,contentType:file.contentType)
                    let uploaded = try JSONDecoder().decode(NodeJSON.self,from:bytes)
                    uri = uploaded["content_uri"].text
                    _ = try HomeAPI.audioDownloadPath(uri!); try check()
                    if pending[sent.destination]?.uploadedFiles == nil { pending[sent.destination]?.uploadedFiles = [:] }
                    pending[sent.destination]?.uploadedFiles?[id] = uri
                    try store.save(pending,account:scope + "|outbox")
                }
                var info: [String:NodeJSON] = ["mimetype":.string(file.contentType),"size":.number(Double(file.data.count))]
                if let preview = await RoomMedia.preview(file) {
                    try check()
                    info["w"] = .number(Double(preview.width)); info["h"] = .number(Double(preview.height))
                    if let duration = preview.duration { info["duration"] = .number((duration * 1000).rounded()) }
                    if let thumbnail = preview.thumbnail {
                        var small = pending[sent.destination]?.uploadedFiles?[id + "|thumbnail"]
                        // A missing thumbnail never stops the file itself from being delivered.
                        if small == nil, let bytes = try? await api.media(path:"/_matrix/media/v3/upload?filename=thumbnail.jpg",data:thumbnail,contentType:"image/jpeg"),
                           let value = try? JSONDecoder().decode(NodeJSON.self,from:bytes)["content_uri"].text, (try? HomeAPI.audioDownloadPath(value)) != nil {
                            small = value
                            pending[sent.destination]?.uploadedFiles?[id + "|thumbnail"] = value
                            try store.save(pending,account:scope + "|outbox")
                        }
                        try check()
                        if let small {
                            info["thumbnail_url"] = .string(small)
                            info["thumbnail_info"] = .object(["mimetype":.string("image/jpeg"),"size":.number(Double(thumbnail.count)),
                                "w":.number(Double(preview.thumbnailWidth)),"h":.number(Double(preview.thumbnailHeight))])
                        }
                    }
                }
                let fileContent: NodeJSON = .object(["msgtype":.string(file.matrixType),"body":.string(file.name),"filename":.string(file.name),"url":.string(uri!),
                    "info":.object(info)])
                let receipt = try await api.request(path + "/send/m.room.message/" + sent.id + "-" + id,method:"PUT",body:fileContent)
                try check(); guard !receipt["event_id"].text.isEmpty else { throw AuthFailure.invalidResponse }
                if pending[sent.destination]?.confirmedFiles == nil { pending[sent.destination]?.confirmedFiles = [] }
                pending[sent.destination]?.confirmedFiles?.append(id)
                rooms[sent.destination]?.appendSent(id: receipt["event_id"].text, sender: userID, content: fileContent)
                try store.save(pending,account:scope + "|outbox")
            }
            if sent.text.isEmpty && sent.audio == nil {
                acknowledge(sent.destination,sent:sent); await sync(); return
            }
            var content: [String:NodeJSON] = ["msgtype":.string("m.text"),"body":.string(sent.text)]
            if var audio = pending[sent.destination]?.audio ?? sent.audio {
                try audio.validate()
                if audio.uri == nil {
                    let bytes = try await api.media(path:"/_matrix/media/v3/upload?filename=voice.m4a",data:audio.data)
                    let uploaded = try JSONDecoder().decode(NodeJSON.self,from:bytes)
                    let uri = uploaded["content_uri"].text
                    _ = try HomeAPI.audioDownloadPath(uri); try check()
                    audio.uri = uri
                    pending[sent.destination]?.audio = audio
                    // Persist upload acknowledgement before sending the stable Matrix transaction.
                    try store.save(pending,account:scope + "|outbox")
                }
                content = audio.content(text:sent.text)
            } else if let dispatch = sent.channelDispatch { content["co.guduu.personal_task_dispatch.v1"] = dispatch }
            else if room.direct, let avatar = sent.sourceMention, avatar.isAI {
                content["m.mentions"] = .object(["user_ids": .array([.string(avatar.userID)])])
            }
            let result = try await api.request(path + "/send/m.room.message/" + sent.id,method:"PUT",body:.object(content))
            try check(); guard !result["event_id"].text.isEmpty else { throw AuthFailure.invalidResponse }
            // The same update replaces the waiting message, so it never leaves the screen in between.
            rooms[sent.destination]?.appendSent(id: result["event_id"].text, sender: userID, content: .object(content))
            if room.direct, sent.channelDispatch == nil, sent.audio == nil, let avatar = sent.sourceMention, avatar.isAI {
                let event = result["event_id"].text
                Task { await askAvatar(avatar.userID, room: sent.destination, event: event) }
            }
            acknowledge(sent.destination,sent:sent); await sync()
            // Private chats stay between people: without a chosen avatar no AI request follows a private message.
            // External conversations never go to AI: messages from other servers are not ours to process.
            if !room.direct, !room.external, !sent.text.isEmpty, ai["runtime"]["room_memory"].flag, !needsAIDataNotice {
                Task { await captureRoomMemory(room: sent.destination, event: result["event_id"].text) }
            }
            // Only the explicit send triggers interpretation. Reads and reconnects never replay it.
            if sent.channelDispatch != nil { await submitChannelAI(room:sent.destination,event:result["event_id"].text) }
        } catch {
            if (error as? NodeFailure)?.definitive == true {
                // Keep a partially delivered batch's transaction IDs across permission failures.
                if pending[sent.destination]?.uploadedFiles?.isEmpty != false && pending[sent.destination]?.confirmedFiles?.isEmpty != false {
                    returnToComposer(sent)
                    pending.removeValue(forKey:sent.destination); persist()
                }
                report(error)
            } else { self.error = "Delivery is unconfirmed. Refresh or retry using the same message ID." }
        }
    }
    func refreshRoomMemories(_ room: String) async {
        guard rooms[room]?.direct != true, rooms[room]?.external != true, ai["runtime"]["room_memory"].flag else { return }
        do {
            let result = try await api.ai(["action":.string("room_memory_list"),"revision":.string(""),"room":.string(room)])
            try check()
            guard result["room_memory"]["room"].text == room else { throw AuthFailure.invalidResponse }
            roomMemories[room] = result["room_memory"]; roomMemoryErrors[room] = nil
        } catch { if alive { roomMemoryErrors[room] = describe(error) } }
    }
    func updateRoomMemory(_ room: String, fields: [String:NodeJSON]) async {
        guard !roomMemoryBusy.contains(room), let snapshot = roomMemories[room] else { return }
        roomMemoryBusy.insert(room); defer { roomMemoryBusy.remove(room) }
        var payload = fields; payload["room"] = .string(room); payload["revision"] = snapshot["revision"]
        do {
            let result = try await api.ai(payload); try check()
            guard result["room_memory"]["room"].text == room else { throw AuthFailure.invalidResponse }
            roomMemories[room] = result["room_memory"]; roomMemoryErrors[room] = nil
        } catch {
            // Read back only. Never replay an uncertain edit or deletion.
            await refreshRoomMemories(room)
            roomMemoryErrors[room] = describe(error)
        }
    }
    /// The message is already delivered. This asks the mentioned avatar for its one answer, which arrives as a
    /// normal message. It is never sent again by itself: an unknown outcome may already have been charged.
    private func askAvatar(_ avatar: String, room: String, event: String) async {
        askedAvatars[room, default: []].insert(avatar)
        defer { askedAvatars[room]?.remove(avatar); if askedAvatars[room]?.isEmpty == true { askedAvatars[room] = nil } }
        do {
            var body: [String: NodeJSON] = ["action": .string("private_chat_answer"), "revision": .string(""), "room": .string(room),
                                            "event": .string(event), "avatar": .string(avatar)]
            if ai["privacy_pairing"]["required"].flag { body["device_proof"] = try privateChatProof(room: room, event: event, avatar: avatar) }
            _ = try await api.ai(body)
            // The answer is in the chat now; fetch it before the waiting row goes away.
            if alive { await sync() }
        } catch {
            // After a lost connection the answer may still arrive, so only a definite refusal is shown.
            guard alive, (error as? NodeFailure)?.definitive == true || error as? AuthFailure == .invalidResponse else { return }
            self.error = AuthCopy.text("Message delivered, but the AI avatar could not answer.", language: AuthCopy.language)
        }
    }
    private func captureRoomMemory(room: String, event: String) async {
        do {
            let result = try await api.ai(["action":.string("room_memory_extract"),"revision":.string(""),"room":.string(room),"event":.string(event)])
            try check()
            let state = result["room_memory_receipt"]["state"].text
            guard ["saved","no_change","disabled","capacity","discarded"].contains(state) else { throw AuthFailure.invalidResponse }
            await refreshRoomMemories(room)
            if state == "capacity" { roomMemoryErrors[room] = AuthCopy.text("Memory is full; your message was delivered.", language: AuthCopy.language) }
        } catch {
            if alive { roomMemoryErrors[room] = AuthCopy.text("Message delivered; memory processing is unconfirmed and will not retry automatically.", language: AuthCopy.language) }
        }
    }
    private func submitChannelAI(room: String, event: String) async {
        guard event.hasPrefix("$"), event.count <= 255 else { return }
        do {
            let raw = try await api.request("/organizations/api/v1/workspace/channel-ai", method:"POST", body:.object([
                "action":.string("natural"),"event":.string(event),"room_id":.string(room),"channel":.string(room),"consent":.bool(true)]))
            try check()
            let snapshot = try TaskStatusSnapshot.parse(raw,source:nil)
            channelAITurns[room] = await recoverSavedChannelResult(room: room, event: event, raw: snapshot.raw)
        } catch {
            // Message delivery already succeeded. Never put it back in the outbox or retry AI.
            if alive && destination == room { self.error = AuthCopy.interface("Your message was delivered. The AI reply is unconfirmed and will not be resent automatically.", language: AuthCopy.language) }
            let controller = TaskStatusController(api:api,room:room,source:nil)
            await controller.refresh()
            if alive, let snapshot = controller.snapshot { channelAITurns[room] = await recoverSavedChannelResult(room: room, event: event, raw: snapshot.raw) }
        }
    }
    /// A marked, fully saved result may be reauthorized once; never resend the message or model request.
    func recoverSavedChannelResult(room: String, event: String, raw: NodeJSON) async -> [NodeJSON] {
        // Register tasks as soon as chat returns them, without requiring the
        // user to open a task card. Also replace an obsolete cached latest run.
        if let snapshot = try? TaskStatusSnapshot.parse(raw, source: nil) {
            cacheTask(snapshot.raw, room: room, source: nil)
        }
        let turns = raw["turns"].items
        let source = SHA256.hash(data: Data(event.utf8)).map { String(format: "%02x", $0) }.joined().prefix(32)
        guard let turn = turns.first(where: { $0["id"].text == source }),
              turn["status"].text == "uncertain", turn["result_recoverable"].flag else { return turns }
        do {
            let result = try await api.request("/organizations/api/v1/workspace/channel-ai", method: "POST", body: .object([
                "action": .string("recover_result"), "event": .string(event), "room_id": .string(room),
                "channel": .string(room), "consent": .bool(true)]))
            try check()
            let snapshot = try TaskStatusSnapshot.parse(result, source: nil)
            cacheTask(snapshot.raw, room: room, source: nil)
            if snapshot.raw["turns"].items.contains(where: { $0["id"].text == source && $0["status"].text == "succeeded" }), destination == room { error = nil }
            return snapshot.raw["turns"].items
        } catch {
            // Preserve the pending state. A failed readback never triggers another inference.
            return turns
        }
    }
    private var deliveredFeedForwards: Set<String> = []
    var feedForwardRooms: [HomeRoom] {
        rooms.values.filter { $0.visible && !$0.invited && !$0.encrypted && $0.canSend(me: userID) }
            .sorted { conversationTitle($0).localizedStandardCompare(conversationTitle($1)) == .orderedAscending }
    }
    /// Separate outbox entry: never overwrites a draft or dispatches a channel AI task.
    func forwardFeed(_ story: NodeJSON, to roomID: String) async -> Bool {
        guard alive, historyReadyForWrites, !busy, !sendingBatch, pending[roomID] == nil,
              feedForwardRooms.contains(where: { $0.id == roomID }),
              FeedBookmark.key(story["url"].text) != nil, !story["title"].text.isEmpty else { return false }
        let text = String(story["title"].text.prefix(500)) + "\n" + String(story["source"].text.prefix(200)) + "\n" + story["url"].text
        var sent = HomePending(id: UUID().uuidString, destination: roomID, text: text)
        sent.forwardedFeed = true
        pending[roomID] = sent
        do { try store.save(pending, account: scope + "|outbox") } catch { pending.removeValue(forKey: roomID); report(error); return false }
        busy = true; error = nil
        defer { busy = false }
        await deliverRoom(sent)
        return deliveredFeedForwards.remove(sent.id) != nil
    }
    /// A refused message was never delivered. Put it back ahead of anything typed since, so neither text is lost.
    private func returnToComposer(_ sent: HomePending) {
        guard sent.composerHandledAtQueue == true, let source = sent.sourceDraft else { return }
        let key = sent.destination, typed = drafts[key] ?? ""
        if typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { drafts[key] = source }
        else if !source.isEmpty, typed.trimmingCharacters(in: .whitespacesAndNewlines) != source { drafts[key] = source + "\n" + typed }
        if selectedMentions[key] == nil, let mention = sent.sourceMention { selectedMentions[key] = mention }
    }
    private func acknowledge(_ key:String,sent:HomePending) {
        pending.removeValue(forKey:key)
        if key.hasPrefix("ai:"), error == Self.checkingDelivery || error == Self.deliveryUnconfirmed { error = nil }
        if sent.forwardedFeed == true {
            deliveredFeedForwards.insert(sent.id)
            persist()
            return
        }
        let sentIDs = Set(sent.attachmentIDs ?? [])
        localAttachments[key]?.removeAll { sentIDs.contains($0.id) }
        try? saveAttachmentDrafts()
        // Voice messages and messages queued by earlier versions still hold their text in the composer.
        if sent.composerHandledAtQueue != true {
            let mentionUnchanged = selectedMentions[key] == nil || selectedMentions[key]?.userID == sent.sourceMentionID
            if mentionUnchanged && drafts[key]?.trimmingCharacters(in:.whitespacesAndNewlines) == (sent.sourceDraft ?? sent.text) { drafts[key] = "" }
            if selectedMentions[key]?.userID == sent.sourceMentionID { selectedMentions.removeValue(forKey:key) }
        }
        persist()
    }
    /// Reuse the web client's existing explicit handoff. No dispatch from refresh.
    func startTask(turnID: String) async {
        guard !chatRunning, let turn = turns.first(where: { $0["id"].text == turnID }),
              turn["task_link"] == .null, turn["task_route"]["state"].text == "proposed" else { return }
        let route = turn["task_route"], thread = ai["thread"].text
        guard ["new", "existing"].contains(route["kind"].text) else { return }
        var body: [String:NodeJSON] = ["action":.string(route["kind"].text == "new" ? "private_task_create" : "private_task_handoff"),
            "revision":ai["revision"], "thread":.string(thread), "turn":.string(turnID), "consent":.bool(true)]
        if route["kind"].text == "new" { body["route"] = route["id"] } else { body["room"] = route["room"] }
        busy = true; aiGeneration += 1; let generation = aiGeneration; aiError = nil
        taskStartNotices[turnID] = AuthCopy.text("提交結果待核對；恢復時沿用同一原請求。", language: AuthCopy.language)
        try? store.save(taskStartNotices,account:scope + "|task-starts")
        defer { busy = false }
        do {
            let result = try await api.ai(body); try check()
            guard aiGeneration == generation, ai["thread"].text == thread, result["thread"].text == thread else { return }
            ai = result
            taskStartNotices[turnID] = nil
            try? store.save(taskStartNotices,account:scope + "|task-starts")
        } catch {
            guard alive, aiGeneration == generation else { return }
            let detail: String
            if let failure = error as? NodeFailure {
                detail = AuthCopy.format("Task submission incomplete (HTTP %@ · %@). Check and recover the original request without creating another task.", language: AuthCopy.language, String(failure.status), failure.code)
            } else {
                detail = AuthCopy.text("任務提交結果待核對。可以恢復同一原請求，不會建立第二份任務。", language: AuthCopy.language)
            }
            await refreshAI()
            taskStartNotices[turnID] = detail
            try? store.save(taskStartNotices,account:scope + "|task-starts")
        }
    }

    func stopReply() async {
        let id = turns.last(where:{$0["status"].text == "pending"})?["id"].text ?? pending["ai:" + ai["thread"].text]?.id
        guard !stopping, let id else { return }
        stopping = true; aiGeneration += 1
        defer { stopping = false }
        do {
            let value = try await api.ai(["action":.string("stop"),"revision":ai["revision"],"thread":ai["thread"],"id":.string(id)])
            try check(); ai = value
        } catch { report(error) }
    }
    func loadOlder() async {
        guard !busy, let room = currentRoom, !room.previous.isEmpty else { return }
        busy = true; defer { busy = false }
        do {
            let value = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(room.id) + "/messages",query:[URLQueryItem(name:"dir",value:"b"),URLQueryItem(name:"from",value:room.previous),URLQueryItem(name:"limit",value:"40")])
            try check(); guard rooms[room.id] != nil else { return }
            rooms[room.id]?.append(value["chunk"].items.reversed(),older:true)
            rooms[room.id]?.previous = value["end"].text == room.previous ? "" : value["end"].text
            saveHistoryCache()
        } catch { report(error) }
    }
    func addIdea(_ value: String) {
        let text = value.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !text.isEmpty, text.count <= 4000, ideas.count < 500 else { return }
        ideas.insert(HomeIdea(id:UUID(),text:text,created:Date()),at:0); persist()
    }
    func changeGoalWorkflow(_ body: [String:NodeJSON]) async {
        guard alive, !goalWorkflowBusy else { return }
        goalWorkflowBusy = true; goalWorkflowError = nil
        defer { goalWorkflowBusy = false }
        do { _ = try await api.ai(body); try check(); await refreshAI(); try await fetchIdeas() }
        catch { guard alive else { return }; goalWorkflowError = describe(error); await refreshAI(); try? await fetchIdeas() }
    }
    func readGoalOperation(_ id: String) async {
        guard alive, !goalWorkflowBusy else { return }
        goalWorkflowBusy = true; goalWorkflowError = nil
        defer { goalWorkflowBusy = false }
        do { let value = try await api.ai(["action":.string("goal_automation_result"),"run":.string(id)]); try check(); goalOperationResults[id] = value["goal_result"] }
        catch { guard alive else { return }; goalOperationResults.removeValue(forKey:id); goalWorkflowError = describe(error) }
    }
    func reviewGoalExecution(_ event: NodeJSON) async {
        guard alive, !ideasBusy else { return }
        ideasBusy = true; ideasNotice = nil
        defer { ideasBusy = false }
        do {
            let result = try await api.ai(["action":.string("goal_execution_review"), "turn":event["turn"], "revision":event["revision"]])
            try check(); try mergeIdea(result["idea"]); await refreshAI()
        } catch {
            guard alive else { return }
            ideasNotice = describe(error)
            // A lost acknowledgement is reconciled by reading; never repeat the write.
            await refreshAI(); try? await fetchIdeas()
        }
    }

    func loadMainAICapabilities() async {
        guard alive, !mainAICapabilitiesBusy else { return }
        mainAICapabilitiesBusy = true; mainAICapabilitiesError = nil
        defer { mainAICapabilitiesBusy = false }
        do {
            let value = try await api.ai(["action":.string("capability_catalog"),"client_surface":capabilitySnapshot()])
            try check()
            guard value["capability_catalog"]["version"].number == 1, case .array = value["capability_catalog"]["items"] else { throw AuthFailure.invalidResponse }
            mainAICapabilities = value["capability_catalog"]
        } catch {
            guard alive else { return }
            mainAICapabilities = .null; mainAICapabilitiesError = describe(error)
        }
    }
    private func mergeIdea(_ value: NodeJSON) throws {
        guard let item = HomeIdea.decode(value) else { throw AuthFailure.invalidResponse }
        ideas.removeAll { $0.id == item.id }; ideas.append(item); ideas.sort { $0.created > $1.created }; persist()
    }
    private func fetchIdeas() async throws {
        let result = try await api.ai(["action":.string("personal_ideas"),"mode":.string("list"),"revision":.string("")]); try check()
        guard case .array(let rows) = result["idea_board"]["items"] else { throw AuthFailure.invalidResponse }
        ideaOperations = Set(result["idea_board"]["operations"].items.map(\.text))
        nativeIdeaActions = Set(result["idea_board"]["native_actions"].items.map(\.text))
        let remote = rows.compactMap(HomeIdea.decode)
        guard remote.count == rows.count else { throw AuthFailure.invalidResponse }
        let remoteIDs = Set(remote.map(\.id))
        let pending = ideas.filter { $0.revision == nil && !remoteIDs.contains($0.id) }
        ideas = (remote + pending).sorted { $0.created > $1.created }; ideasReady = true; ideasReadAt = Date(); persist()
    }
    func refreshIdeas(force: Bool = true) async {
        guard alive, !ideasBusy else { return }
        if !force && ideasReady && Date().timeIntervalSince(ideasReadAt) < 30 { return }
        ideasBusy = true; ideasError = nil; ideasNotice = nil
        defer { ideasBusy = false }
        do {
            try await fetchIdeas()
            // Legacy local ideas retain their UUIDs. Create is idempotent, so an
            // interrupted migration cannot duplicate an idea or an attached goal.
            for pending in ideas.filter({ $0.revision == nil }) {
                try check()
                let result = try await api.ai(["action":.string("personal_ideas"),"mode":.string("create"),"revision":.string(""),"id":.string(pending.id.uuidString.lowercased()),"text":.string(pending.text),"created":.number(pending.created.timeIntervalSince1970)])
                try check(); try mergeIdea(result["idea"])
            }
        } catch { if alive { ideasError = describe(error) } }
    }
    func changeIdea(_ idea: HomeIdea, text: String? = nil, delete: Bool = false) async -> Bool {
        let mode = delete ? "delete" : "edit"
        guard canEditIdeas, ideaOperations.contains(mode),
              let current = ideas.first(where: { $0.id == idea.id }), current.goal == nil,
              let revision = current.revision, revision == idea.revision else { ideasNotice = "CHANGED"; return false }
        let desired = (text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard delete || (!desired.isEmpty && desired.count <= 4000 && !desired.contains("\0")) else { ideasNotice = "INVALID_REQUEST"; return false }
        ideasBusy = true; ideasNotice = nil
        defer { ideasBusy = false }
        var body: [String: NodeJSON] = ["action": .string("personal_ideas"), "mode": .string(mode), "revision": .string(revision), "id": .string(idea.id.uuidString.lowercased())]
        if !delete { body["text"] = .string(desired) }
        do {
            let result = try await api.ai(body); try check()
            if delete {
                guard result["deleted_idea"].text == idea.id.uuidString.lowercased() else { throw AuthFailure.invalidResponse }
                ideas.removeAll { $0.id == idea.id }; persist()
            } else { try mergeIdea(result["idea"]) }
            return true
        } catch {
            guard alive else { return false }
            let failure = error
            // Reconcile unknown delivery once, without replaying a destructive write.
            do {
                try await fetchIdeas()
                let recovered = ideas.first(where: { $0.id == idea.id })
                if delete ? recovered == nil : recovered?.text == desired { return true }
                ideasNotice = describe(failure)
            } catch { if alive { ideasError = describe(error) } }
            return false
        }
    }

    /// Notice shown when the node refuses to delete a goal whose execution outcome is still open.
    static let goalStillRunningNotice = "This goal is still running. Wait for its current step to finish or resolve it, then try again."
    /// Deleting a converted idea with its goal is offered only when the node lists `delete_goal`.
    var canDeleteIdeaGoals: Bool { canEditIdeas && ideaOperations.contains("delete_goal") }
    /// Deletes a converted idea together with its goal, bound to the revision the user saw.
    /// An unknown delivery is read back once and never replayed.
    func deleteIdeaGoal(_ idea: HomeIdea) async -> Bool {
        guard canDeleteIdeaGoals,
              let current = ideas.first(where: { $0.id == idea.id }), current.goal != nil,
              let revision = current.revision, revision == idea.revision else { ideasNotice = "CHANGED"; return false }
        let id = idea.id.uuidString.lowercased()
        ideasBusy = true; ideasNotice = nil
        var deleted = false
        do {
            let result = try await api.ai(["action": .string("personal_ideas"), "mode": .string("delete_goal"), "revision": .string(revision), "id": .string(id)])
            try check()
            guard result["deleted_idea"].text == id, case .string = result["deleted_goal"] else { throw AuthFailure.invalidResponse }
            ideas.removeAll { $0.id == idea.id }; persist(); deleted = true
        } catch {
            if alive {
                if let failure = error as? NodeFailure, failure.code == "GOAL_EXECUTION_UNCONFIRMED" {
                    ideasNotice = Self.goalStillRunningNotice
                } else {
                    let failure = error
                    do {
                        try await fetchIdeas()
                        if ideas.contains(where: { $0.id == idea.id }) { ideasNotice = describe(failure) } else { deleted = true }
                    } catch { if alive { ideasError = describe(error) } }
                }
            }
        }
        ideasBusy = false
        guard deleted, alive else { return false }
        // Both lists change: re-read ideas and drop the cached goals overview.
        try? await fetchIdeas()
        await refreshGoalsAfterChange()
        return true
    }
    private func refreshGoalsAfterChange() async {
        // pageKey starts with the length-prefixed tab name; every Goals query shares it.
        let prefix = "\("Goals".utf8.count):Goals"
        for key in pageCache.keys where key.hasPrefix(prefix) { pageCache[key] = nil }
        guard alive else { return }
        if selectedTab == "Goals" { await loadResource("Goals") }
        else { _ = try? await readPage("Goals", query: "", collection: "", force: true) }
    }

    func updateIdea(_ idea: HomeIdea, stage: String? = nil, goalTitle: String? = nil) async -> Bool {
        guard canEditIdeas, let current = ideas.first(where: { $0.id == idea.id }), let revision = current.revision else { return false }
        ideasBusy = true; ideasNotice = nil
        defer { ideasBusy = false }
        var body: [String:NodeJSON] = ["action":.string("personal_ideas"),"mode":.string(goalTitle == nil ? "stage" : "convert_plan"),"revision":.string(revision),"id":.string(idea.id.uuidString.lowercased())]
        if let goalTitle { body["title"] = .string(goalTitle.trimmingCharacters(in:.whitespacesAndNewlines)) }
        else { body["stage"] = .string(stage ?? "aside") }
        do {
            let result = try await api.ai(body); try check(); try mergeIdea(result["idea"]); return true
        } catch {
            guard alive else { return false }
            let failure = error
            // Unknown writes are read back; never replay or silently overwrite.
            do {
                try await fetchIdeas()
                if let recovered = ideas.first(where: { $0.id == idea.id }) {
                    if let goalTitle, recovered.goal?.title == goalTitle.trimmingCharacters(in:.whitespacesAndNewlines) { return true }
                    if goalTitle == nil && recovered.state == stage { return true }
                }
                ideasNotice = describe(failure)
            } catch { if alive { ideasError = describe(error) } }
            return false
        }
    }
    func saveMilestone(_ idea: HomeIdea, milestone: HomeGoalMilestone) async -> Bool {
        guard canEditIdeas, let current = ideas.first(where: { $0.id == idea.id }), current.goal != nil, let revision = current.revision else { return false }
        ideasBusy = true; ideasNotice = nil
        defer { ideasBusy = false }
        guard idea.revision == current.revision else { ideasNotice = "CHANGED"; return false }
        // Editing never changes completion: steps complete only through verified results or
        // the confirmed manual path (confirmManualGoalStep), and are never silently unchecked.
        let existing = current.goal?.steps.first(where: { $0.id == milestone.id })
        guard milestone.completed == (existing?.completed ?? false) else { ideasNotice = "CHANGED"; return false }
        let desired = HomeGoalMilestone(id:milestone.id,title:milestone.title.trimmingCharacters(in:.whitespacesAndNewlines),completed:milestone.completed)
        do {
            let result = try await api.ai(["action":.string("personal_ideas"),"mode":.string("milestone"),"revision":.string(revision),"id":.string(idea.id.uuidString.lowercased()),"milestone_id":.string(desired.id.uuidString.lowercased()),"title":.string(desired.title),"completed":.bool(desired.completed)])
            try check(); try mergeIdea(result["idea"]); return true
        } catch {
            guard alive else { return false }
            let failure = error
            do {
                try await fetchIdeas()
                // Compare only the written fields; criteria, owner and dependencies are server-held.
                if ideas.first(where: { $0.id == idea.id })?.goal?.steps.contains(where: {
                    $0.id == desired.id && $0.title == desired.title && $0.completed == desired.completed
                }) == true { return true }
                ideasNotice = describe(failure)
            } catch { if alive { ideasError = describe(error) } }
            return false
        }
    }
    /// Session-scoped list snapshots only. No provider content, model calls or writes.
    func preloadPersonalPages() async {
        guard alive else { return }
        if chatContract.allows("personal_ideas"), !ideasBusy {
            ideasBusy = true
            do { try await fetchIdeas() } catch { /* Foreground refresh provides recovery. */ }
            ideasBusy = false
        }
        for tab in ["Goals", "Library"] {
            guard alive, !Task.isCancelled else { return }
            guard chatContract.allows(tab == "Goals" ? "task_overview" : "personal_library") else { continue }
            _ = try? await readPage(tab, query: "", collection: "", force: false)
        }
        guard alive, !Task.isCancelled else { return }
        await refreshLibraryCollection()
    }
    private func readPage(_ tab: String, query: String, collection: String, force: Bool) async throws -> NodeJSON {
        try check()
        let key = pageKey(tab, query, collection)
        if !force, let cached = pageCache[key], Date().timeIntervalSince(cached.date) < 30 { return cached.value }
        if let running = pageReads[key] { return try await running.value }
        let revision = ai["revision"]
        let request = Task<NodeJSON, Error> { [api] in
            var body: [String:NodeJSON] = ["action": .string(tab == "Goals" ? "task_overview" : "personal_library"), "revision": revision, "cursor": .null]
            if tab == "Library" {
                body["mode"] = .string(query.isEmpty ? "files" : "search"); body["query"] = .string(query)
                if !collection.isEmpty { body["collection"] = .string(collection) }
            }
            let result = try await api.ai(body)
            let root = tab == "Goals" ? "task_overview" : "personal_library"
            guard case .array = result[root]["items"] else { throw AuthFailure.invalidResponse }
            return result
        }
        pageReads[key] = request
        defer { pageReads[key] = nil }
        do {
            let value = try await request.value; try check()
            if pageCache.count >= 12, let oldest = pageCache.min(by: { $0.value.date < $1.value.date })?.key { pageCache[oldest] = nil }
            pageCache[key] = (value, Date())
            return value
        } catch {
            if let failure = error as? NodeFailure, [401,403,404].contains(failure.status) { pageCache[key] = nil }
            throw error
        }
    }
    func loadResource(_ tab:String, query:String = "", collection:String = "", append:Bool = false, force: Bool = true) async {
        guard alive else { return }
        error = nil; resourceError = nil
        guard !append || !resourceLoading else { return }
        let key = pageKey(tab, query, collection)
        let previous = append ? resource : .null
        selectedTab = tab; let generation = UUID(); resourceGeneration = generation
        if !append { resource = pageCache[key]?.value ?? .null }
        if tab == "Library" { libraryQuery = query; libraryFilter = collection }
        guard tab == "Goals" || tab == "Library" else { resourceLoading = false; return }
        resourceLoading = true
        defer { if resourceGeneration == generation { resourceLoading = false } }
        do {
            if !append {
                let result = try await readPage(tab, query: query, collection: collection, force: force)
                try check()
                if resourceGeneration == generation { resource = result }
            } else {
                var body: [String:NodeJSON] = ["action":.string("personal_library"),"revision":ai["revision"],"cursor":previous["personal_library"]["next_cursor"],"mode":.string(query.isEmpty ? "files" : "search"),"query":.string(query)]
                if !collection.isEmpty { body["collection"] = .string(collection) }
                let result = try await api.ai(body); try check()
                if resourceGeneration == generation {
                    var page = result["personal_library"].dictionary
                    let old = previous["personal_library"]["items"].items
                    let ids = Set(old.map { $0["turn"].text })
                    page["items"] = .array(old + page["items", default: .array([])].items.filter { !ids.contains($0["turn"].text) })
                    resource = .object(["personal_library":.object(page)])
                    pageCache[key] = (resource, Date())
                }
            }
        } catch {
            if resourceGeneration == generation, alive, !Task.isCancelled {
                resourceError = describe(error)
                if let failure = error as? NodeFailure, [401,403,404].contains(failure.status) { resource = .null; pageCache[key] = nil }
            }
        }
    }
    func refreshLibraryCollection() async {
        guard chatContract.allows("personal_library_collection"), !libraryCollectionBusy else { return }
        libraryCollectionBusy = true
        defer { libraryCollectionBusy = false }
        do {
            let result = try await api.ai(["action":.string("personal_library_collection"), "mode":.string("read"), "revision":.string("")])
            try check()
            guard result["library_collection"]["folders"] != .null else { throw AuthFailure.invalidResponse }
            libraryCollection = result["library_collection"]; libraryCollectionError = nil; libraryCollectionNotice = nil
        } catch { if alive { libraryCollectionError = describe(error) } }
    }
    var libraryCanEdit: Bool { alive && libraryCollection != .null && !libraryCollectionBusy && libraryCollectionError == nil }
    func saveLibraryCollection(folders: [NodeJSON], bookmarks: [NodeJSON]) async -> Bool {
        guard libraryCanEdit else { return false }
        let revision = libraryCollection["revision"]
        libraryCollectionBusy = true; libraryCollectionNotice = nil; libraryCollectionError = nil
        defer { libraryCollectionBusy = false }
        let body: [String:NodeJSON] = ["action":.string("personal_library_collection"),"mode":.string("write"),"revision":revision,"folders":.array(folders),"bookmarks":.array(bookmarks)]
        do {
            let result = try await api.ai(body); try check()
            guard result["library_collection"]["folders"] != .null else { throw AuthFailure.invalidResponse }
            libraryCollection = result["library_collection"]
            return true
        } catch {
            guard alive else { return false }
            // Read back uncertain writes. Never replay or merge a stale snapshot.
            let failure = error
            do {
                let read = try await api.ai(["action":.string("personal_library_collection"),"mode":.string("read"),"revision":.string("")]); try check()
                let current = read["library_collection"]
                guard current["folders"] != .null else { throw AuthFailure.invalidResponse }
                libraryCollection = current
                let sortFolders = { (v: [NodeJSON]) in v.sorted { $0["id"].text < $1["id"].text } }
                let sortBookmarks = { (v: [NodeJSON]) in v.sorted { $0["turn"].text < $1["turn"].text } }
                if sortFolders(current["folders"].items) == sortFolders(folders) && sortBookmarks(current["bookmarks"].items) == sortBookmarks(bookmarks) { return true }
                libraryCollectionNotice = describe(failure)
            } catch { libraryCollectionError = describe(error) }
            return false
        }
    }
    func setLibraryBookmark(turn: String, folder: String?) async {
        var bookmarks = libraryCollection["bookmarks"].items.filter { $0["turn"].text != turn }
        if let folder { bookmarks.append(.object(["turn":.string(turn),"folder":.string(folder)])) }
        if await saveLibraryCollection(folders: libraryCollection["folders"].items, bookmarks: bookmarks), !libraryFilter.isEmpty {
            await loadResource("Library", query: libraryQuery, collection: libraryFilter)
        }
    }
    func saveLibraryFolder(id: String, name: String) async -> Bool {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, name.count <= 80 else { return false }
        var folders = libraryCollection["folders"].items.filter { $0["id"].text != id }
        folders.append(.object(["id":.string(id),"name":.string(name)]))
        return await saveLibraryCollection(folders: folders, bookmarks: libraryCollection["bookmarks"].items)
    }
    func removeLibraryFolder(_ id: String) async -> Bool {
        let bookmarks = libraryCollection["bookmarks"].items.map { entry -> NodeJSON in
            entry["folder"].text == id ? .object(["turn":entry["turn"],"folder":.string("")]) : entry
        }
        return await saveLibraryCollection(folders: libraryCollection["folders"].items.filter { $0["id"].text != id }, bookmarks: bookmarks)
    }
    func describe(_ error: Error) -> String {
        if let e = error as? NodeFailure { return NodeErrorCopy.message(e, language: AuthCopy.language) }
        if let e = error as? AuthFailure { return AuthCopy.localized(e.messageKey,language:AuthCopy.language) }
        return NodeErrorCopy.text("connection.interrupted", language: AuthCopy.language)
    }
    private func report(_ error:Error) { if alive && !Task.isCancelled { self.error = describe(error) } }
}
extension NodeJSON { var libraryFolderID: String { self["id"].text } }
