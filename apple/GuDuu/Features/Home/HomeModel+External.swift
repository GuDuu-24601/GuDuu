// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

/// External conversations: invite-only rooms with people on other Matrix servers
/// (docs/design/SELFHOST_FEDERATION.md in GuDuu-Server). Only self-hosted nodes that
/// turned federation on offer them; GuDuu's own service does not federate.
///
/// Every other room keeps `m.federate: false`. An external conversation is created with
/// `co.guduu.kind: external.v1` and `m.federate: true`, never with an alias or a public
/// preset, and AI avatars and the personal AI are never invited into it.
extension HomeRoom {
    var external: Bool { kind == "external.v1" && content("m.room.create")["m.federate"] == .bool(true) }
    /// The people in an external conversation who are not this account, joined or invited.
    func externalPeers(me: String) -> [String] {
        guard external else { return [] }
        return state.values.filter {
            $0["type"].text == "m.room.member" && $0["state_key"].text != me
                && ["join", "invite"].contains($0["content"]["membership"].text)
        }.map { $0["state_key"].text }.filter { $0.hasPrefix("@") }.sorted()
    }
}

/// Federation as the node reports it in the personal service's runtime.
struct HomeFederation: Equatable {
    let mode: String
    let servers: [String]
    let blocked: [String]
    init?(_ value: NodeJSON) {
        guard value["version"].number == 1, ["off", "allowlist", "open"].contains(value["mode"].text) else { return nil }
        mode = value["mode"].text
        servers = value["servers"].items.map(\.text).filter { !$0.isEmpty }
        blocked = value["blocked"].items.map(\.text).filter { !$0.isEmpty }
    }
    var on: Bool { mode != "off" }

    nonisolated static let serverPattern = #"^(?=.{1,255}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?::[0-9]{1,5})?$"#
    /// A full Matrix ID on another server, such as `@bob:other.example`, or nil.
    nonisolated static func externalUser(_ text: String, me: String) -> String? {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.count <= 255, value.hasPrefix("@"), let colon = value.firstIndex(of: ":") else { return nil }
        let local = value[value.index(after: value.startIndex)..<colon]
        let server = value[value.index(after: colon)...].lowercased()
        guard !local.isEmpty, local.range(of: #"^[a-z0-9._=\-/+]+$"#, options: .regularExpression) != nil,
              server.range(of: serverPattern, options: .regularExpression) != nil,
              server != Self.server(of: me) else { return nil }
        return "@" + local + ":" + server
    }
    nonisolated static func server(of user: String) -> String {
        guard let colon = user.firstIndex(of: ":") else { return "" }
        return String(user[user.index(after: colon)...]).lowercased()
    }
    /// Why this server will not talk to `server`, or nil when it may.
    func refusal(_ server: String) -> String? {
        if !on { return ExternalCopy.off }
        if blocked.contains(server) { return ExternalCopy.blocked }
        if mode == "allowlist", !servers.contains(server) { return ExternalCopy.notAllowed }
        return nil
    }
}

extension HomeModel {
    /// Nil on GuDuu's own service and IP installs, where the node reports no federation.
    var federation: HomeFederation? {
        guard ai["runtime"]["external_conversations_version"].number >= 1 else { return nil }
        return HomeFederation(ai["runtime"]["federation"])
    }

    nonisolated static let externalLimit = 100
    /// External conversations this account has joined, as reported to Main AI: the room id,
    /// the name the list shows (at most 80 characters) and the other person.
    func nativeExternalConversations() -> [(room: String, name: String, peer: String)] {
        rooms.values.compactMap { room -> (room: String, name: String, peer: String)? in
            guard room.external, room.visible, !room.invited, Self.isNativeChannelID(room.id),
                  room.content("m.room.member", key: userID)["membership"].text == "join",
                  let peer = room.externalPeers(me: userID).first else { return nil }
            let title = conversationTitle(room).trimmingCharacters(in: .whitespacesAndNewlines)
            let name = String(String.UnicodeScalarView(title.unicodeScalars.prefix(80))).trimmingCharacters(in: .whitespacesAndNewlines)
            return (room.id, name.isEmpty ? peer : name, peer)
        }
        .sorted { ($0.name, $0.room) < ($1.name, $1.room) }
        .prefix(Self.externalLimit).map { $0 }
    }

    /// Start an external conversation with `user` and return its room, or nil with `socialError` set.
    ///
    /// The room is created first and the invitation sent separately: if the other server
    /// refuses or cannot be reached, the empty room is left and forgotten again, so a failed
    /// attempt leaves nothing behind. An existing conversation with the same person is reused.
    func startExternal(_ text: String) async -> String? {
        guard !socialBusy else { return nil }
        socialBusy = true; socialError = nil; socialNotice = nil
        defer { socialBusy = false }
        guard let user = HomeFederation.externalUser(text, me: userID) else { socialError = ExternalCopy.invalid; return nil }
        guard let federation else { socialError = ExternalCopy.off; return nil }
        if let reason = federation.refusal(HomeFederation.server(of: user)) { socialError = reason; return nil }
        do {
            await sync(force: true); try check()
            if let existing = rooms.values.first(where: { $0.external && !$0.invited && $0.externalPeers(me: userID) == [user]
                && $0.content("m.room.member", key: userID)["membership"].text == "join" }) {
                openRoom(existing.id); return existing.id
            }
            let id = try await createExternalRoom(user: user, body: externalRoomBody)
            let base = "/_matrix/client/v3/rooms/" + HomeAPI.component(id)
            do {
                _ = try await api.request(base + "/invite", method: "POST", body: .object(["user_id": .string(user)]))
                try check()
            } catch {
                // An invitation to a slow server can outlast this request and still go through.
                // Read the room again before treating it as failed, so a delivered invitation
                // never ends up in a room this account just left.
                if (error as? NodeFailure)?.definitive != true,
                   let state = try? await api.request(base + "/state/m.room.member/" + HomeAPI.component(user)),
                   ["invite", "join"].contains(state["membership"].text) {
                    await sync(force: true)
                    openRoom(id)
                    return id
                }
                // Nothing reached the other person: remove the empty room again.
                let reason = Self.externalFailure(error)
                _ = try? await api.request(base + "/leave", method: "POST", body: .object([:]))
                _ = try? await api.request(base + "/forget", method: "POST", body: .object([:]))
                try? forgetCreation("external:" + user)
                await sync(force: true)
                socialError = reason
                return nil
            }
            await sync(force: true)
            guard let room = rooms[id], room.external,
                  ["invite", "join"].contains(room.content("m.room.member", key: user)["membership"].text) else {
                socialError = "Result unconfirmed. Refresh before trying again."; return nil
            }
            openRoom(id)
            return id
        } catch { socialError = Self.externalFailure(error); return nil }
    }

    /// Block the other person of an external conversation: add them to this account's
    /// Matrix ignore list, which hides their messages and invitations, then leave and forget
    /// the conversation. The result counts only once both are confirmed.
    func blockExternal(_ id: String) async -> Bool {
        guard !socialBusy, let room = rooms[id], room.external else { return false }
        let peers = room.externalPeers(me: userID).filter { HomeFederation.server(of: $0) != HomeFederation.server(of: userID) }
        guard !peers.isEmpty else { return false }
        socialBusy = true; roomError = nil; defer { socialBusy = false }
        let path = "/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/account_data/m.ignored_user_list"
        do {
            var ignored: [String: NodeJSON]
            do { ignored = try await api.request(path)["ignored_users"].dictionary }
            catch let error as NodeFailure where error.status == 404 { ignored = [:] }
            try check()
            for peer in peers { ignored[peer] = .object([:]) }
            _ = try await api.request(path, method: "PUT", body: .object(["ignored_users": .object(ignored)])); try check()
            let saved = try await api.request(path)["ignored_users"].dictionary; try check()
            guard peers.allSatisfy({ saved[$0] != nil }) else { throw NodeFailure(status: 409, code: "IGNORE_UNCONFIRMED") }
            let base = "/_matrix/client/v3/rooms/" + HomeAPI.component(id)
            _ = try await api.request(base + "/leave", method: "POST", body: .object([:])); try check()
            _ = try await api.request(base + "/forget", method: "POST", body: .object([:])); try check()
            await sync(force: true)
            guard rooms[id] == nil else { roomError = "Result unconfirmed. Refresh before trying again."; return false }
            if selectedRoom == id { selectedRoom = nil }
            return true
        } catch { roomError = describe(error); await sync(force: true); return false }
    }

    /// The private-chat preset with no alias and joined-only history: what the server's
    /// federation guard requires of an external conversation.
    private var externalRoomBody: [String: NodeJSON] {
        ["preset": .string("private_chat"), "visibility": .string("private"), "room_version": .string("11"), "initial_state": .array([
            .object(["type": .string("m.room.history_visibility"), "state_key": .string(""), "content": .object(["history_visibility": .string("joined")])]),
            .object(["type": .string("m.room.guest_access"), "state_key": .string(""), "content": .object(["guest_access": .string("forbidden")])]),
            .object(["type": .string("m.room.join_rules"), "state_key": .string(""), "content": .object(["join_rule": .string("invite")])])])]
    }

    /// Copy keys for what went wrong, in the user's terms.
    nonisolated static func externalFailure(_ error: Error) -> String {
        guard let failure = error as? NodeFailure else { return ExternalCopy.unreachable }
        switch failure.status {
        case 403: return ExternalCopy.refused
        case 404: return ExternalCopy.noAccount
        case 400: return failure.code == "M_UNSUPPORTED_ROOM_VERSION" ? ExternalCopy.unreachable : ExternalCopy.invalid
        default: return ExternalCopy.unreachable
        }
    }
}

/// English catalog keys (AuthCopy.xcstrings) for external-conversation messages.
enum ExternalCopy {
    static let invalid = "Enter a full ID on another server, such as @name:example.com."
    static let off = "This server does not connect to other servers. Its administrator can turn this on in the setup page."
    static let blocked = "This server's administrator has blocked that server."
    static let notAllowed = "This server only connects to servers its administrator chose, and that server is not one of them."
    static let refused = "The other server refused the conversation, or does not connect to this server."
    static let noAccount = "No account with that ID was found on the other server."
    static let unreachable = "Couldn't reach the other server. Check the ID, or try again later."
}
