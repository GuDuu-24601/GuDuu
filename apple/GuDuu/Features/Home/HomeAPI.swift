// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit

/// Codable JSON at the existing node boundary; never interprets server content as executable UI.
enum NodeJSON: Codable, Sendable, Equatable {
    case object([String: NodeJSON]), array([NodeJSON]), string(String), number(Double), bool(Bool), null
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .bool(v) }
        else if let v = try? c.decode(String.self) { self = .string(v) }
        else if let v = try? c.decode(Double.self) { self = .number(v) }
        else if let v = try? c.decode([String: NodeJSON].self) { self = .object(v) }
        else { self = .array(try c.decode([NodeJSON].self)) }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .object(let v): try c.encode(v)
        case .array(let v): try c.encode(v)
        case .string(let v): try c.encode(v)
        case .number(let v): try c.encode(v)
        case .bool(let v): try c.encode(v)
        case .null: try c.encodeNil()
        }
    }
    subscript(_ key: String) -> NodeJSON { dictionary[key] ?? .null }
    var dictionary: [String: NodeJSON] { if case .object(let v) = self { v } else { [:] } }
    var items: [NodeJSON] { if case .array(let v) = self { v } else { [] } }
    var text: String { if case .string(let v) = self { v } else { "" } }
    var flag: Bool { if case .bool(let v) = self { v } else { false } }
    var number: Double { if case .number(let v) = self { v } else { 0 } }
}

/// Hints from an authenticated, current-account snapshot. Never grants permission.
struct ChatContract {
    private let snapshot: NodeJSON
    init(_ value: NodeJSON) { snapshot = value }
    func allows(_ action: String) -> Bool {
        guard !snapshot["thread"].text.isEmpty, !snapshot["revision"].text.isEmpty else { return false }
        let policy = snapshot["chat_contract"]
        if snapshot.dictionary["chat_contract"] == nil {
            // Legacy full API. Old restricted endpoints offered no background actions.
            return snapshot.dictionary["resident_read_version"] == nil
        }
        return policy["version"] == .number(1) && policy["background"].items.contains(.string(action))
    }
    func executing(_ turn: NodeJSON) -> Bool {
        let policy = snapshot["chat_contract"]
        let progress = turn["goal_progress"]
        let receipt = turn["goal_receipt"].text
        return policy["version"] == .number(1) && policy["executor"].text == "read-v1"
            && !receipt.isEmpty && progress["goal"].text == receipt
            && progress["simulation"] == .bool(false) && progress["state"].text == "active"
    }
}

/// Advisory admission detail; never changes send permission or retries requests.
struct HomeSendReadiness {
    let reason: String
    let resetAt: Date?
    init(_ state: NodeJSON) {
        let value = state["send_readiness"]
        let valid = value["version"].number == 1 && !state["can_send"].flag && value["can_send"] == .bool(false)
        reason = valid ? value["reason"].text : "not_ready"
        if valid, ["daily_turn_limit", "memory_daily_limit"].contains(reason),
           value["reset_timezone"].text == "UTC", case .number(let stamp) = value["reset_at"],
           stamp.isFinite, stamp > 0, stamp < 253402300800 {
            resetAt = Date(timeIntervalSince1970: stamp)
        } else { resetAt = nil }
    }
    var messageKey: String {
        switch reason {
        case "daily_turn_limit", "memory_daily_limit", "account_disabled", "conversation_changed",
             "service_not_configured", "task_running", "privacy_review_required", "task_budget_paused",
             "free_service_unavailable", "allowance_unavailable", "conversation_limit":
            return "send.readiness." + reason
        default: return "send.readiness.not_ready"
        }
    }
    func message(language: String) -> String {
        let bundle = Bundle(path: Bundle.main.path(forResource: language, ofType: "lproj") ?? "") ?? Bundle.main
        let english = Bundle(path: Bundle.main.path(forResource: "en", ofType: "lproj") ?? "") ?? Bundle.main
        let fallback = english.localizedString(forKey: messageKey, value: "Sending is unavailable. Refresh to check the original task and account status.", table: nil)
        return bundle.localizedString(forKey: messageKey, value: fallback, table: nil)
    }
}

/// Read-only projection of the same subscription returned to the web client.
/// Missing data is unknown, never an inferred free plan or an entitlement grant.
struct HomeSubscriptionSnapshot {
    let status: String
    let plan: String
    let endsAt: Date?
    let renewalCancelled: Bool
    let sandbox: Bool
    init(_ value: NodeJSON) {
        status = ["active", "inactive"].contains(value["status"].text) ? value["status"].text : "unknown"
        plan = status == "active" ? value["plan"].text : ""
        if status == "active", case .number(let stamp) = value["ends_at"], stamp.isFinite, stamp > 0, stamp < 253402300800 {
            endsAt = Date(timeIntervalSince1970: stamp)
        } else { endsAt = nil }
        renewalCancelled = status == "active" && value["cancel_at_period_end"].flag
        sandbox = value["environment"].text.lowercased() == "sandbox"
    }
}

/// Same tier mapping and current-window quota rules as the legacy desktop rail.
struct HomeMembershipRailSnapshot {
    let tier: String
    let remainingFraction: Double
    let usedFraction: Double?
    init(_ value: NodeJSON, now: Date = Date()) {
        let subscription = HomeSubscriptionSnapshot(value["subscription"])
        let paid = subscription.status == "active" && (subscription.endsAt == nil || subscription.endsAt! > now)
        tier = paid ? (["starter": "PRO", "pro": "MAX", "ultra": "ULTRA", "founder": "FOUNDER"][subscription.plan] ?? "MEMBER") : ""
        let allowance = value[paid ? "membership" : "free_allowance"]
        var validWindow = !paid
        if paid, value["unified_usage"].flag {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.dateFormat = "yyyy-MM-dd HH:mm 'UTC'"
            formatter.isLenient = false
            let text = allowance["resetDate"].text
            if let reset = formatter.date(from: text), formatter.string(from: reset) == text { validWindow = reset > now }
        }
        if validWindow, case .number(let available) = allowance["available"], case .number(let limit) = allowance["limit"],
           available.isFinite, limit.isFinite, limit > 0 {
            remainingFraction = min(1, max(0, available / limit))
        } else { remainingFraction = 0 }
        if validWindow, case .number(let used) = allowance["used"], case .number(let limit) = allowance["limit"],
           used.isFinite, used >= 0, limit.isFinite, limit > 0 {
            usedFraction = min(1, used / limit)
        } else { usedFraction = nil }
    }
}

struct NodeFailure: Error {
    let status: Int
    let code: String
    let messageKey: String?
    init(status: Int, code: String, messageKey: String? = nil) {
        self.status = status; self.code = code; self.messageKey = messageKey
    }
    var definitive: Bool { [400,401,403,404,409,413,422,429].contains(status) }
}

@MainActor
final class HomeAPI {
    let configuration: AuthConfiguration
    private let session: URLSession
    private let credentials: () async throws -> AuthSession
    private let stillCurrent: (String) -> Bool
    private let onUnauthorized: () async -> Void
    init(configuration: AuthConfiguration = .current, protocolClasses: [AnyClass]? = nil,
         credentials: @escaping () async throws -> AuthSession, stillCurrent: @escaping (String) -> Bool, onUnauthorized: @escaping () async -> Void = {}) {
        self.configuration = configuration; self.credentials = credentials; self.stillCurrent = stillCurrent; self.onUnauthorized = onUnauthorized
        let settings = URLSessionConfiguration.ephemeral
        settings.httpCookieStorage = nil; settings.httpShouldSetCookies = false; settings.urlCache = nil
        settings.timeoutIntervalForRequest = 30; settings.timeoutIntervalForResource = 390
        settings.protocolClasses = protocolClasses ?? settings.protocolClasses
        session = URLSession(configuration: settings, delegate: RejectRedirects(pin: configuration.pin), delegateQueue: nil)
    }
    nonisolated static func component(_ text: String) -> String {
        text.addingPercentEncoding(withAllowedCharacters: CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~"))!
    }
    func request(_ path: String, query: [URLQueryItem] = [], method: String = "GET", body: NodeJSON? = nil, allowArray: Bool = false, captureRawResponse: ((Data) -> Void)? = nil) async throws -> NodeJSON {
        guard path.hasPrefix("/"), !path.hasPrefix("//"), let url = URL(string: path, relativeTo: configuration.base(for: path))?.absoluteURL,
              configuration.trusted(url, for: path) else { throw AuthFailure.invalidResponse }
        let credential = try await credentials()
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        var components = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        var request = URLRequest(url: components.url!)
        request.httpMethod = method
        // The node requires its configured origin for JSON mutations, including native clients.
        if (path == "/personal-ai/api/v1/chat" || path.hasPrefix("/organizations/api/")), method == "POST" {
            request.setValue(configuration.base(for: path).absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")), forHTTPHeaderField: "Origin")
        }
        request.setValue("Bearer " + credential.accessToken, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if path == "/personal-ai/api/v1/chat" {
            request.setValue("keys-v1", forHTTPHeaderField: "X-GuDuu-Error-Format")
        }
        // Signing out waits for this one; a server that is gone must not hold it for half a minute.
        if path == "/_matrix/client/v3/pushers/set" { request.timeoutInterval = 8 }
        if let body {
            request.httpBody = try JSONEncoder().encode(body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            if path == "/personal-ai/api/v1/chat" { request.timeoutInterval = 390 }
            if path == "/organizations/api/v1/workspace/channel-ai" {
                request.timeoutInterval = ["task_budget_confirm", "natural"].contains(body["action"].text) ? 300 : 65
            }
        }
        let (data, response) = try await session.data(for: request)
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        guard let response = response as? HTTPURLResponse, data.count <= 16_777_216 else { throw AuthFailure.invalidResponse }
        let value = (try? JSONDecoder().decode(NodeJSON.self, from: data)) ?? .null
        guard (200...299).contains(response.statusCode) else {
            if response.statusCode == 401 { await onUnauthorized() }
            throw NodeFailure(status: response.statusCode, code: value["errcode"].text.isEmpty ? value["error"].text : value["errcode"].text, messageKey: value["error_format"].text == "keys-v1" ? value["error_key"].text : nil)
        }
        if case .array = value, allowArray { return value }
        guard case .object = value else { throw AuthFailure.invalidResponse }
        captureRawResponse?(data)
        return value
    }
    /// Authenticated media only, with redirects rejected by the shared URLSession.
    func media(path: String, data: Data? = nil, contentType: String = "audio/mp4") async throws -> Data {
        let radioParts = path.split(separator: "/")
        let radioAudio = data == nil && radioParts.count == 5 && radioParts[0] == "radio" && radioParts[1] == "v1" && radioParts[2] == "jobs" && UUID(uuidString: String(radioParts[3])) != nil && radioParts[4] == "audio"
        guard (path.hasPrefix("/_matrix/") || radioAudio), let url = URL(string:path, relativeTo:configuration.origin)?.absoluteURL,
              configuration.trusted(url) else { throw AuthFailure.invalidResponse }
        let limit = radioAudio ? 4 * 1024 * 1024 : Self.mediaLimit
        let credential = try await credentials()
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        var request = URLRequest(url:url)
        request.setValue("Bearer " + credential.accessToken, forHTTPHeaderField:"Authorization")
        if let data {
            guard !data.isEmpty, data.count <= limit else { throw NodeFailure(status:413,code:"ATTACHMENT_SIZE") }
            request.httpMethod = "POST"; request.httpBody = data
            request.setValue(contentType,forHTTPHeaderField:"Content-Type")
        }
        // Stream the body so an oversized response is rejected without buffering it whole.
        let (stream,response) = try await session.bytes(for:request)
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        guard let response = response as? HTTPURLResponse, response.expectedContentLength <= Int64(limit) else { throw AuthFailure.invalidResponse }
        guard (200...299).contains(response.statusCode) else {
            if response.statusCode == 401 { await onUnauthorized() }
            throw NodeFailure(status:response.statusCode,code:"VOICE_MEDIA_UNAVAILABLE")
        }
        let bytes = try await Self.collect(stream, limit: limit)
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        return bytes
    }
    nonisolated static let mediaLimit = ComposerFile.roomLimit
    /// Reads at most `limit` bytes, failing as soon as the body exceeds it.
    nonisolated static func collect<S: AsyncSequence>(_ stream: S, limit: Int) async throws -> Data where S.Element == UInt8 {
        var bytes = Data()
        var chunk = [UInt8](); chunk.reserveCapacity(65536)
        for try await byte in stream {
            chunk.append(byte)
            if chunk.count == 65536 {
                bytes.append(contentsOf: chunk); chunk.removeAll(keepingCapacity: true)
                guard bytes.count <= limit else { throw AuthFailure.invalidResponse }
            }
        }
        bytes.append(contentsOf: chunk)
        guard bytes.count <= limit else { throw AuthFailure.invalidResponse }
        return bytes
    }
    nonisolated static func audioDownloadPath(_ uri: String) throws -> String {
        guard let url = URLComponents(string:uri), url.scheme == "mxc", let host = url.host,
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              url.path.count > 1, !url.path.dropFirst().contains("/") else { throw AuthFailure.invalidResponse }
        let server = host + (url.port.map { ":" + String($0) } ?? "")
        return "/_matrix/client/v1/media/download/" + component(server) + "/" + component(String(url.path.dropFirst()))
    }
    private var previewRequests: [String: Task<Data, Error>] = [:]

    /// Only explicit read-only attachment operations are cached. Revision is part of
    /// the key, so changed/deleted personal files cannot reuse an earlier projection.
    func previewAttachment(_ body: [String: NodeJSON]) async throws -> NodeJSON {
        guard ["attachment_download", "file_download", "personal_library_file"].contains(body["action"]?.text ?? ""),
              body["revision"] != nil, !(body["thread"]?.text ?? "").isEmpty else { throw AuthFailure.invalidResponse }
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        let locator = try encoder.encode(NodeJSON.object(body)).base64EncodedString()
        let bytes = try await cachedPreview(locator: locator) {
            let result = try await self.ai(body)
            let field = body["action"]?.text == "personal_library_file" ? "library_download" : body["action"]?.text == "attachment_download" ? "attachment_download" : "generated_download"
            let item = result[field]
            let data = item["encoding"].text == "base64" ? Data(base64Encoded: item["content"].text) : Data(item["content"].text.utf8)
            guard let data,
                  data.count <= 8_000_000,
                  Double(data.count) == item["size"].number,
                  SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == item["digest"].text else { throw AuthFailure.invalidResponse }
            return try encoder.encode(result)
        }
        return try JSONDecoder().decode(NodeJSON.self, from: bytes)
    }

    /// Small pictures have their own entry, so scrolling a library does not depend on whole files staying cached.
    /// "No picture for this file" is remembered as a single byte; download errors are not remembered.
    func previewThumbnail(identity: [String], render: @escaping @MainActor () async throws -> Data?) async throws -> Data? {
        let locator = try "thumbnail:" + JSONEncoder().encode(identity).base64EncodedString()
        let bytes = try await cachedPreview(locator: locator) { try await render() ?? Data([0]) }
        return bytes.count > 1 ? bytes : nil
    }

    func previewMedia(uri: String, room: String) async throws -> Data {
        let credential = try await credentials()
        // Recheck live membership even when bytes are already on this device.
        let membership = try await request("/_matrix/client/v3/rooms/" + Self.component(room) + "/state/m.room.member/" + Self.component(credential.userID))
        guard membership["membership"].text == "join" else { throw AuthFailure.invalidResponse }
        let path = try Self.audioDownloadPath(uri)
        return try await cachedPreview(locator: "matrix:" + room + ":" + uri) { try await self.media(path: path) }
    }

    private func cachedPreview(locator: String, fetch: @escaping @MainActor () async throws -> Data) async throws -> Data {
        let credential = try await credentials()
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        // Token-derived encryption keys are never stored. Another node/account or
        // renewed login cannot decrypt or address the previous session's cache.
        let scope = configuration.origin.absoluteString + "|" + credential.userID + "|" + credential.accessToken
        let key = PreviewDiskCache.key(scope: scope, locator: locator)
        let task: Task<Data, Error>
        if let existing = previewRequests[key] { task = existing }
        else {
            task = Task {
                if let bytes = await PreviewDiskCache.shared.read(scope: scope, locator: locator) { return bytes }
                let bytes = try await fetch()
                guard self.stillCurrent(credential.userID) else { throw AuthFailure.cancelled }
                await PreviewDiskCache.shared.write(bytes, scope: scope, locator: locator)
                return bytes
            }
            previewRequests[key] = task
        }
        defer { previewRequests[key] = nil }
        let bytes = try await task.value
        guard stillCurrent(credential.userID), !Task.isCancelled else { throw AuthFailure.cancelled }
        return bytes
    }

    func replaySnapshot(turn: String) async throws -> Data {
        var raw = Data()
        let value = try await request("/personal-ai/api/v1/chat", method: "POST",
            body: .object(["action":.string("execution_replay"),"turn":.string(turn)]),
            captureRawResponse: { raw = $0 })
        guard value["turn"].text == turn, value["original_content"].flag, !raw.isEmpty else { throw AuthFailure.invalidResponse }
        // Keep the server's original bytes: decoding/re-encoding through Double
        // would change large integers, numeric spelling and the archive digest.
        return raw
    }

    func ai(_ body: [String: NodeJSON]? = nil) async throws -> NodeJSON {
        try await request("/personal-ai/api/v1/chat", method: body == nil ? "GET" : "POST", body: body.map(NodeJSON.object))
    }
}

struct HomeRoom: Identifiable, Codable, Sendable {
    let id: String
    var state: [String: NodeJSON] = [:]
    var events: [NodeJSON] = []
    var previous = ""
    var unread = 0
    var markedUnread = false
    var fullyReadEvent = ""
    var readEvents: [String: String] = [:]
    var readEventTimes: [String: Double] = [:]
    /// Server `highlight_count`: mentions and keywords. Optional so cached rooms saved before it still decode.
    var mentions: Int?
    struct Typing: Codable, Sendable { var users: [String]; var until: Date }
    /// Optional for cached rooms. It expires by itself, in case the "stopped" update is missed.
    var typing: Typing?
    var unreadBadgeCount: Int { max(unread, markedUnread ? 1 : 0) }
    var mentionCount: Int { max(0, mentions ?? 0) }
    /// People waiting on you (a direct message or a mention in a channel) count in red;
    /// other channel activity, such as GuDuu's own progress notices, and a manual
    /// "mark as unread" show a quiet dot.
    var badge: GuDuuUnreadBadge {
        let people = direct ? max(0, unread) : mentionCount
        if people > 0 { return .count(people) }
        return unread > 0 || markedUnread ? .quiet : .none
    }
    var invited = false
    func content(_ type: String, key: String = "") -> NodeJSON { state[type + "|" + key]?["content"] ?? .null }
    var kind: String { content("m.room.create")["co.guduu.kind"].text }
    var encrypted: Bool { state["m.room.encryption|"] != nil }
    var direct: Bool { kind == "direct.v1" }
    /// A message to one person goes out on the first tap. A channel still shows who will receive it.
    var sendsWithoutReview: Bool { direct }
    func directPeer(me: String) -> String? {
        let pair = content("m.room.create")["co.guduu.direct.participants"].items.map(\.text)
        guard direct, pair.count == 2, Set(pair).count == 2, pair.contains(me),
              pair.allSatisfy({ $0.hasPrefix("@") && $0.contains(":") }) else { return nil }
        return pair.first { $0 != me }
    }
    /// A private chat holds its two people and their AI avatars, so any other sender is an avatar.
    func isAvatar(_ user: String, me: String) -> Bool {
        guard !user.isEmpty, let peer = directPeer(me: me) else { return false }
        return user != me && user != peer
    }
    /// Names of the avatars preparing an answer now: those the server shows as typing, and `asked`,
    /// the avatars this device is still waiting on.
    func answeringAvatars(me: String, asked: Set<String> = [], now: Date = Date()) -> [String] {
        let typing = typing.flatMap { now < $0.until ? Set($0.users) : nil } ?? []
        // An avatar whose answer is already the newest message has finished, even before its typing
        // stops: the answer then replaces this row in one step instead of moving the chat twice.
        let answered = events.last { $0["type"].text == "m.room.message" }?["sender"].text
        return typing.union(asked).filter { isAvatar($0, me: me) && $0 != answered }.sorted().map { content("m.room.member", key: $0)["displayname"].text.nonempty ?? "AI" }
    }

    var isWorkspace: Bool { content("m.room.create")["type"].text == "m.space" && kind == "organization" }
    func canEditWorkspace(me: String) -> Bool {
        guard isWorkspace, !invited, content("m.room.member",key:me)["membership"].text == "join" else { return false }
        let power = content("m.room.power_levels")
        let own = power["users"][me] == .null ? power["users_default"].number : power["users"][me].number
        return ["m.room.name","m.room.avatar","co.guduu.workspace.badge"].allSatisfy { type in
            let required = power["events"][type] == .null ? (power["state_default"] == .null ? 50 : power["state_default"].number) : power["events"][type].number
            return own >= required
        }
    }
    func canCreateWorkspaceChannel(me: String) -> Bool {
        guard isWorkspace, !invited, content("m.room.member",key:me)["membership"].text == "join" else { return false }
        let power = content("m.room.power_levels")
        let own = power["users"][me] == .null ? power["users_default"].number : power["users"][me].number
        let required = power["events"]["m.room.power_levels"] == .null ? (power["state_default"] == .null ? 50 : power["state_default"].number) : power["events"]["m.room.power_levels"].number
        return own >= required
    }
    // Server organization ownership takes precedence over generic Matrix space links.
    func workspaceIDs(in rooms: [HomeRoom]) -> Set<String> {
        let organization = content("m.room.create")["co.guduu.organization"].text
        if !organization.isEmpty { return [organization] }
        let parents = state.values.filter { $0["type"].text == "m.space.parent" && !$0["content"]["via"].items.isEmpty }.map { $0["state_key"].text }.filter { !$0.isEmpty }
        let owners = rooms.filter { !$0.invited && $0.content("m.room.create")["type"].text == "m.space" && !$0.content("m.space.child", key:id)["via"].items.isEmpty }.map(\.id)
        return Set(parents + owners)
    }

    var visible: Bool {
        !content("m.room.create").dictionary.isEmpty && content("m.room.create")["type"].text != "m.space" &&
        !["friend.v1", "group.v1"].contains(kind) && (kind.isEmpty || ["direct.v1", "personal", "channel"].contains(kind) || external)
    }
    /// Same owner/bound-identity gate as web personalTaskDispatch. No synthetic AI identity.
    func personalDispatch(me: String, text: String, identities: [NodeJSON]) -> NodeJSON? {
        guard kind == "personal", !encrypted, !invited,
              state["m.room.create|"]?["sender"].text == me,
              content("m.room.member",key:me)["membership"].text == "join",
              ["co.guduu.channel_expiry.v1","co.guduu.conversation_expiry.v1"].allSatisfy({ content($0)["mode"].text.isEmpty || content($0)["mode"].text == "off" }) else { return nil }
        let own = identities.filter { $0["owner"].text == me && $0["user_id"].text.hasPrefix("@") && content("m.room.member",key:$0["user_id"].text)["membership"].text == "join" }
        guard own.count == 1 else { return nil }
        var value = text.trimmingCharacters(in:.whitespacesAndNewlines)
        let pattern = #"^\[@(?:\\.|[^\]])+\]\(https://matrix\.to/#/([^\s)]+)\)\s*"#
        let expression = try? NSRegularExpression(pattern:pattern)
        if let match = expression?.firstMatch(in:value,range:NSRange(value.startIndex...,in:value)),
           let targetRange = Range(match.range(at:1),in:value), let prefix = Range(match.range,in:value) {
            guard String(value[targetRange]).removingPercentEncoding == own[0]["user_id"].text else { return nil }
            value = String(value[prefix.upperBound...]).trimmingCharacters(in:.whitespacesAndNewlines)
        } else {
            let members = state.filter { $0.key.hasPrefix("m.room.member|") && ["join","invite"].contains($0.value["content"]["membership"].text) }
            guard members.count == 2, members.allSatisfy({ $0.value["content"]["membership"].text == "join" }) else { return nil }
        }
        guard !value.isEmpty, value.utf16.count <= 4000 else { return nil }
        return .object(["version":.number(1),"target":own[0]["user_id"],"text":.string(value),"mode":.string("semantic")])
    }
    func title(me: String) -> String {
        let name = content("m.room.name")["name"].text
        if !name.isEmpty { return name }
        let pair = content("m.room.create")["co.guduu.direct.participants"].items.map(\.text)
        if direct, let peer = pair.first(where: { $0 != me && !$0.isEmpty }) {
            return content("m.room.member",key:peer)["displayname"].text.nonempty ?? "Direct messages"
        }
        if external, let peer = externalPeers(me: me).first {
            return content("m.room.member", key: peer)["displayname"].text.nonempty ?? peer
        }
        let members = state.values.filter { $0["type"].text == "m.room.member" && $0["state_key"].text != me && $0["content"]["membership"].text == "join" }
        return members.first?["content"]["displayname"].text.nonempty ?? (direct ? "Direct messages" : "Channel")
    }
    func canManagePersonal(me: String) -> Bool {
        let create = content("m.room.create")
        guard !invited, !encrypted, kind == "personal", create["m.federate"] == .bool(false),
              create["type"] == .null, create["co.guduu.organization"] == .null,
              state["m.room.create|"]?["sender"].text == me,
              content("m.room.member",key:me)["membership"].text == "join",
              content("m.room.join_rules")["join_rule"].text == "invite",
              !state.values.contains(where:{$0["type"].text == "m.space.parent" && !$0["content"]["via"].items.isEmpty}) else { return false }
        let powers = content("m.room.power_levels")
        let own = powers["users"][me] == .null ? powers["users_default"].number : powers["users"][me].number
        let required = powers["events"]["m.room.power_levels"] == .null ? (powers["state_default"] == .null ? 50 : powers["state_default"].number) : powers["events"]["m.room.power_levels"].number
        return own >= required && own >= (powers["invite"] == .null ? 0 : powers["invite"].number)
    }
    func canSend(me: String) -> Bool {
        guard !invited, !encrypted, content("m.room.member", key: me)["membership"].text == "join" else { return false }
        let power = content("m.room.power_levels")
        let own = power["users"][me] == .null ? power["users_default"].number : power["users"][me].number
        let needed = power["events"]["m.room.message"] == .null ? power["events_default"].number : power["events"]["m.room.message"].number
        return own >= needed
    }
    /// Messages in order, each showing its sender's newest edit. One pass over the events: this runs
    /// on every redraw of a conversation, so its cost must not grow with the square of its length.
    func messages(now: Date = Date()) -> [NodeJSON] {
        let time = now.timeIntervalSince1970 * 1000
        func visible(_ event: NodeJSON) -> Bool {
            let expiry = event["content"]["org.matrix.self_destruct_after"]
            return expiry == .null || expiry.number > time
        }
        var edits: [String: NodeJSON] = [:]
        for event in events where event["type"].text == "m.room.message" && event["content"]["m.relates_to"]["rel_type"].text == "m.replace"
            && !event["content"]["m.new_content"]["body"].text.isEmpty && visible(event) {
            // A later edit replaces an earlier one, as the timeline orders them.
            edits[event["content"]["m.relates_to"]["event_id"].text + "\u{0}" + event["sender"].text] = event
        }
        return events.compactMap { original in
            guard original["type"].text == "m.room.message", !original["content"]["body"].text.isEmpty,
                  original["content"]["m.relates_to"]["rel_type"].text != "m.replace", visible(original) else { return nil }
            guard let edit = edits[original["event_id"].text + "\u{0}" + original["sender"].text] else { return original }
            var value = original.dictionary; value["content"] = edit["content"]["m.new_content"]; return .object(value)
        }
    }
    /// The time of the newest message in `messages()`, found from the end. An edit never changes it.
    func latestMessageTime(now: Date = Date()) -> Double? {
        let time = now.timeIntervalSince1970 * 1000
        return events.last { event in
            let expiry = event["content"]["org.matrix.self_destruct_after"]
            return event["type"].text == "m.room.message" && !event["content"]["body"].text.isEmpty
                && event["content"]["m.relates_to"]["rel_type"].text != "m.replace" && (expiry == .null || expiry.number > time)
        }.map { $0["origin_server_ts"].number }
    }
    func firstUnreadMessage(me: String) -> String? {
        let rows = messages()
        let marker = readEvents[me] ?? fullyReadEvent
        guard let index = rows.firstIndex(where: { $0.eventID == marker }) else { return nil }
        return rows.dropFirst(index + 1).first(where: { $0["sender"].text != me })?.eventID
    }
    mutating func merge(_ update: NodeJSON) {
        for event in update["account_data"]["events"].items where event["type"].text == "m.fully_read" {
            fullyReadEvent = event["content"]["event_id"].text
        }
        for event in update["ephemeral"]["events"].items where event["type"].text == "m.typing" {
            let users = event["content"]["user_ids"].items.map(\.text)
            typing = users.isEmpty ? nil : Typing(users: users, until: Date().addingTimeInterval(75))
        }
        for event in update["ephemeral"]["events"].items where event["type"].text == "m.receipt" {
            for (id, types) in event["content"].dictionary {
                for kind in ["m.read", "m.read.private"] {
                    for (user, receipt) in types[kind].dictionary where receipt["ts"].number >= (readEventTimes[user] ?? 0) {
                        readEvents[user] = id; readEventTimes[user] = receipt["ts"].number
                    }
                }
            }
        }
        // Match the existing web adapter's room-level unread projection.
        // Incremental sync omits unchanged account data; omission must not clear it.
        for event in update["account_data"]["events"].items where event["type"].text == "m.marked_unread" {
            if case .bool(let value) = event["content"]["unread"] { markedUnread = value }
        }
        for event in update["state"]["events"].items + update["timeline"]["events"].items {
            if case .string(let key) = event["state_key"] { state[event["type"].text + "|" + key] = event }
        }
        if update["timeline"]["limited"].flag { events = []; previous = update["timeline"]["prev_batch"].text }
        if previous.isEmpty { previous = update["timeline"]["prev_batch"].text }
        append(update["timeline"]["events"].items)
        if update["unread_notifications"]["notification_count"] != .null { unread = Int(min(9999,max(0,update["unread_notifications"]["notification_count"].number))) }
        if update["unread_notifications"]["highlight_count"] != .null { mentions = Int(min(9999,max(0,update["unread_notifications"]["highlight_count"].number))) }
    }
    /// Shows a confirmed message at once. The next sync carries the server's copy in the server's order.
    mutating func appendSent(id: String, sender: String, content: NodeJSON, at date: Date = Date()) {
        append([.object(["event_id": .string(id), "type": .string("m.room.message"), "sender": .string(sender), "content": content,
                         "origin_server_ts": .number((date.timeIntervalSince1970 * 1000).rounded()), "unsigned": .object([Self.sentLocally: .bool(true)])])])
    }
    private static let sentLocally = "co.guduu.sent_locally"
    mutating func append(_ incoming: [NodeJSON], older: Bool = false) {
        let arriving = Set(incoming.filter { !$0["unsigned"][Self.sentLocally].flag }.map { $0["event_id"].text })
        events.removeAll { $0["unsigned"][Self.sentLocally].flag && arriving.contains($0["event_id"].text) }
        var seen = Set<String>()
        events = (older ? incoming + events : events + incoming).filter { event in
            let id = event["event_id"].text
            return !id.isEmpty && seen.insert(id).inserted
        }
        // Redactions remove content even when the target was loaded before this sync.
        let redacted = Set(events.filter { $0["type"].text == "m.room.redaction" }.map { $0["redacts"].text.nonempty ?? $0["content"]["redacts"].text })
        events = events.map { event in
            guard redacted.contains(event["event_id"].text) else { return event }
            var copy = event.dictionary; copy["content"] = .object([:]); return .object(copy)
        }
    }
}
extension String { var nonempty: String? { isEmpty ? nil : self } }

struct ChannelMentionCandidate: Identifiable, Equatable, Codable, Sendable {
    var id: String { userID }
    let userID: String
    let displayName: String
    let isAI: Bool
    let isOwnAI: Bool
}

enum ChannelMentionFormat {
    static func encode(displayName: String, userID: String) -> String {
        let escaped = displayName
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "[", with: "\\[")
            .replacingOccurrences(of: "]", with: "\\]")
        let encodedID = userID.addingPercentEncoding(withAllowedCharacters: CharacterSet.urlPathAllowed.subtracting(CharacterSet(charactersIn: "/:@"))) ?? userID
        return "[@\(escaped)](https://matrix.to/#/\(encodedID))"
    }

    static func activeQuery(in text: String) -> (range: Range<String.Index>, query: String)? {
        guard !text.isEmpty else { return nil }
        var idx = text.endIndex
        while idx > text.startIndex {
            let prev = text.index(before: idx)
            let ch = text[prev]
            if ch.isWhitespace || ch.isNewline { return nil }
            if ch == "@" || ch == "＠" {
                let validBoundary: Bool
                if prev == text.startIndex {
                    validBoundary = true
                } else {
                    let before = text[text.index(before: prev)]
                    validBoundary = before.isWhitespace || before.isNewline
                }
                guard validBoundary else { return nil }
                let query = String(text[text.index(after: prev)..<text.endIndex])
                guard query.count <= 24 else { return nil }
                return (prev..<text.endIndex, query)
            }
            idx = prev
        }
        return nil
    }

    static func displayBody(_ raw: String) -> String {
        guard raw.contains("matrix.to/#/") else { return raw }
        let pattern = #"\[@((?:\\.|[^\]])+)\]\(https://matrix\.to/#/[^\s)]+\)"#
        guard let regex = try? NSRegularExpression(pattern: pattern) else { return raw }
        let ns = raw as NSString
        let matches = regex.matches(in: raw, range: NSRange(location: 0, length: ns.length)).reversed()
        var out = raw
        for m in matches {
            guard let fullRange = Range(m.range, in: out),
                  let nameRange = Range(m.range(at: 1), in: out) else { continue }
            let cleanName = String(out[nameRange])
                .replacingOccurrences(of: "\\]", with: "]")
                .replacingOccurrences(of: "\\[", with: "[")
                .replacingOccurrences(of: "\\\\", with: "\\")
            out.replaceSubrange(fullRange, with: "@" + cleanName)
        }
        return out
    }
}

