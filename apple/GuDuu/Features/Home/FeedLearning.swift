// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import CryptoKit
import UIKit
import NaturalLanguage

/// Device-local, account-scoped feedback. Contains hashes and broad public topics,
/// never article text, chat content, credentials or advertising identifiers.
struct FeedLearning: Codable, Equatable {
    struct Entry: Codable, Equatable {
        var date: Double
        var publisher: String
        var topics: [String]
        var read: Bool = false
        var saved: Bool = false
        var hidden: Bool = false
        var actionDates: [String: Double]?
        var dates: [String: Double] { actionDates ?? ["read": read ? date : 0, "saved": saved ? date : 0, "hidden": hidden ? date : 0] }
    }
    var enabled = true
    var entries: [String: Entry] = [:]
    static func merged(_ shards: [FeedLearning], enabled: Bool, reset: Double, now: Double = Date().timeIntervalSince1970) -> FeedLearning {
        var result = FeedLearning(); result.enabled = enabled
        for shard in shards {
            for (key, value) in shard.entries where key.count == 64 && value.publisher.count == 64 && value.date.isFinite && value.date > reset && value.date <= now + 300 && now - value.date < 90 * 86400 && value.topics.count <= 20 && value.topics.allSatisfy({ $0.count <= 60 }) {
                var combined = result.entries[key] ?? value
                let oldDates = result.entries[key]?.dates ?? [:], newDates = value.dates
                var dates: [String: Double] = [:]
                for field in ["read", "saved", "hidden"] {
                    let old = oldDates[field] ?? 0, new = newDates[field] ?? 0
                    let latest = max(old, new); dates[field] = latest
                    let source = new >= old ? value : combined
                    let active = latest > reset
                    switch field {
                    case "read": combined.read = active && source.read
                    case "saved": combined.saved = active && source.saved
                    default: combined.hidden = active && source.hidden
                    }
                }
                combined.actionDates = dates; combined.date = max(combined.date, value.date)
                result.entries[key] = combined
            }
        }
        result.entries = Dictionary(uniqueKeysWithValues: result.entries.sorted {
            $0.value.date == $1.value.date ? $0.key < $1.key : $0.value.date > $1.value.date
        }.prefix(500).map { ($0.key, $0.value) })
        return result
    }
    static func digest(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    static func key(_ item: NodeJSON) -> String {
        digest(FeedVideoReference.parse(item["url"].text)?.canonical ?? item["url"].text)
    }
    static func publisher(_ item: NodeJSON) -> String { digest(item["source"].text + "|" + item["author"].text) }
    static func topics(_ item: NodeJSON) -> [String] {
        HomeModel.suggestFeedInterests(from: Array(repeating: item["title"].text + " " + item["summary"].text, count: 2))
    }
    mutating func record(_ item: NodeJSON, action: String, now: Double = Date().timeIntervalSince1970) {
        guard enabled, FeedBookmark.key(item["url"].text) != nil else { return }
        let key = Self.key(item)
        var entry = entries[key] ?? Entry(date: now, publisher: Self.publisher(item), topics: Self.topics(item))
        entry.actionDates = entry.dates
        // Repeated openings cannot accumulate weight or perpetually renew it.
        switch action {
        case "read": guard !entry.read else { return }; entry.read = true
        case "save": guard !entry.saved else { return }; entry.saved = true
        case "unsave": entry.saved = false
        case "hide": entry.hidden = true
        default: return
        }
        let field = action == "read" ? "read" : action == "hide" ? "hidden" : "saved"
        entry.actionDates?[field] = now
        entry.date = now; entries[key] = entry
        entries = entries.filter { now - $0.value.date < 90 * 86400 }
        if entries.count > 500 {
            entries = Dictionary(uniqueKeysWithValues: entries.sorted { $0.value.date > $1.value.date }.prefix(500).map { ($0.key, $0.value) })
        }
    }
    func hidden(_ item: NodeJSON, now: Double = Date().timeIntervalSince1970) -> Bool {
        guard let entry = entries[Self.key(item)] else { return false }
        return entry.hidden && now - entry.date < 90 * 86400
    }
    func score(_ item: NodeJSON, now: Double = Date().timeIntervalSince1970) -> Double {
        guard enabled else { return 0 }
        let publisher = Self.publisher(item), topics = Set(Self.topics(item))
        var value = 0.0
        let itemKey = Self.key(item)
        for (key, entry) in entries where key != itemKey && now - entry.date < 90 * 86400 {
            let affinity = (publisher == entry.publisher ? 0.5 : 0) + (topics.isDisjoint(with: entry.topics) ? 0 : 1)
            let signal: Double = entry.hidden ? -4 : (entry.saved ? 3 : (entry.read ? 1 : 0))
            value += affinity * signal * pow(0.5, max(0, now - entry.date) / (14 * 86400))
        }
        return min(8, max(-8, value))
    }
}

/// Actor-isolated local inference never blocks SwiftUI or sends text to a provider.
actor FeedSemanticRanker {
    private var models: [NLLanguage: NLEmbedding] = [:]
    private var missing = Set<NLLanguage>()
    func scores(items: [NodeJSON], interests: [String]) -> [String: Double] {
        guard !interests.isEmpty else { return [:] }
        var result: [String: Double] = [:]
        for item in items {
            guard !Task.isCancelled else { return [:] }
            let text = String((item["title"].text + " " + item["summary"].text).prefix(600))
            guard let language = NLLanguageRecognizer.dominantLanguage(for: text), !missing.contains(language) else { continue }
            if models[language] == nil { models[language] = NLEmbedding.sentenceEmbedding(for: language) }
            guard let model = models[language] else { missing.insert(language); continue }
            var best = 0.0
            for interest in interests.prefix(40) {
                // Monolingual embeddings are never compared across languages.
                guard NLLanguageRecognizer.dominantLanguage(for: interest) == language else { continue }
                let distance = model.distance(between: interest, and: text)
                if distance.isFinite { best = max(best, max(0, 1 - distance)) }
            }
            if best >= 0.45 { result[item["url"].text] = min(4, best * 4) }
        }
        return result
    }
}
