// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit

/// Encrypted, account/device/node-scoped display cache. It never authorizes writes.
struct HomeHistorySnapshot: Codable, Sendable {
    var version = 1
    var savedAt = Date()
    let scope: String
    let ai: NodeJSON
    var rooms: [String: HomeRoom]
    var since: String
    var selectedRoom: String?
    let seenAI: [String: String]
    var taskHistory: [String: NodeJSON]?
    /// Read from snapshots saved before avatars had their own file; no longer written here.
    var avatarBytes: [String: Data]? = nil
    var displayNumbers: [String: String]? = nil
}

/// Avatars are kept apart so images never use up the space of the conversation itself.
private struct HomeAvatarSnapshot: Codable {
    var version = 1
    let scope: String
    let avatarBytes: [String: Data]
}

// Mutable writer state is confined to this serial queue; reads use atomic files.
final class HomeHistoryCache: @unchecked Sendable {
    private static let writer = DispatchQueue(label: "co.guduu.history-cache", qos: .utility)
    private let url: URL
    private let avatarURL: URL
    private let scope: String
    private let store: CredentialStore
    private var lastPayload: Data?
    private var lastAvatars: [String: Data]?
    private var pendingSnapshot: (history: HomeHistorySnapshot, avatars: [String: Data])?
    private var writeScheduled = false
    private let limit: Int
    init(scope: String, store: CredentialStore, directory: URL?, limit: Int = 16 * 1024 * 1024) {
        self.scope = scope; self.store = store; self.limit = limit
        let root = directory ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("ConversationHistory", isDirectory: true)
        let name = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        url = root.appendingPathComponent(name + ".sealed")
        avatarURL = root.appendingPathComponent(name + ".avatars.sealed")
    }
    private func key(create: Bool) throws -> SymmetricKey? {
        if let saved = try store.load(Data.self, account: scope + "|history-key"), saved.count == 32 { return SymmetricKey(data: saved) }
        guard create else { return nil }
        let key = SymmetricKey(size: .bits256)
        try store.save(key.withUnsafeBytes { Data($0) }, account: scope + "|history-key")
        return key
    }
    /// Saved history is shown whatever its age: it is display-only and the server read that
    /// follows replaces it, so an old copy is always better than an empty conversation.
    func load() -> HomeHistorySnapshot? {
        guard var value = open(HomeHistorySnapshot.self, at: url), value.version == 1, value.scope == scope else { return nil }
        if let saved = open(HomeAvatarSnapshot.self, at: avatarURL), saved.version == 1, saved.scope == scope {
            value.avatarBytes = saved.avatarBytes
        }
        return value
    }
    private func open<Value: Decodable>(_ type: Value.Type, at url: URL) -> Value? {
        guard let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= limit + 128,
              let key = try? key(create: false), let data = try? Data(contentsOf: url),
              let box = try? AES.GCM.SealedBox(combined: data),
              let plaintext = try? AES.GCM.open(box, using: key) else { return nil }
        return try? JSONDecoder().decode(type, from: plaintext)
    }
    func flush() async {
        await withCheckedContinuation { continuation in Self.writer.async { self.drain(); continuation.resume() } }
    }
    func save(_ value: HomeHistorySnapshot, avatars: [String: Data]) {
        Self.writer.async {
            self.pendingSnapshot = (value, avatars)
            guard !self.writeScheduled else { return }
            self.writeScheduled = true
            Self.writer.asyncAfter(deadline: .now() + 0.2) {
                self.writeScheduled = false
                self.drain()
            }
        }
    }
    private func drain() {
        guard let value = pendingSnapshot else { return }
        pendingSnapshot = nil
        // Avatars first: a snapshot from before they were separate still holds the only copy.
        writeAvatars(value.avatars)
        write(value.history)
    }
    private func writeAvatars(_ avatars: [String: Data]) {
        guard avatars != lastAvatars, !avatars.isEmpty || FileManager.default.fileExists(atPath: avatarURL.path) else { return }
        do {
            let data = try JSONEncoder().encode(HomeAvatarSnapshot(scope: scope, avatarBytes: avatars))
            guard data.count <= limit else { return }
            try seal(data, to: avatarURL)
            lastAvatars = avatars
        } catch { /* Avatars are downloaded again when needed. */ }
    }
    private func write(_ value: HomeHistorySnapshot) {
        do {
            let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
            func comparable(_ value: HomeHistorySnapshot) throws -> Data {
                // Keep the timestamp out of equality so unchanged polling does not rewrite disk.
                var value = value; value.savedAt = .distantPast
                return try encoder.encode(value)
            }
            // Over the limit, save less instead of silently keeping an ever older copy. Main AI
            // history goes last; rooms are dropped with their cursor so they sync in full again.
            var value = value
            var payload = try comparable(value)
            if payload.count > limit { value.taskHistory = nil; payload = try comparable(value) }
            if payload.count > limit {
                value.rooms = [:]; value.since = ""; value.selectedRoom = nil
                payload = try comparable(value)
            }
            guard payload.count <= limit, payload != lastPayload else { return }
            try seal(try encoder.encode(value), to: url)
            lastPayload = payload
        } catch { /* A missing cache never blocks login or changes the sending outbox. */ }
    }
    private func seal(_ data: Data, to url: URL) throws {
        guard let key = try key(create: true), let bytes = try AES.GCM.seal(data, using: key).combined else { return }
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try bytes.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        var resourceURL = url
        var values = URLResourceValues(); values.isExcludedFromBackup = true
        try resourceURL.setResourceValues(values)
    }
}
