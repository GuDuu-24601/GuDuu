// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

/// A small Matrix server for external conversations. `@bob:far.example` exists on the
/// other server; `@nobody:far.example` does not; `@carol:shut.example` refuses.
private final class ExternalLog: @unchecked Sendable {
    private let lock = NSLock()
    private var calls: [(method: String, path: String, body: [String: Any])] = []
    private var ignored: [String: Any]?
    var invited: String?
    var left = false
    func add(_ method: String, _ path: String, _ body: [String: Any]) { lock.lock(); calls.append((method, path, body)); lock.unlock() }
    func snapshot() -> [(method: String, path: String, body: [String: Any])] { lock.lock(); defer { lock.unlock() }; return calls }
    func setIgnored(_ value: [String: Any]) { lock.lock(); ignored = value; lock.unlock() }
    func readIgnored() -> [String: Any]? { lock.lock(); defer { lock.unlock() }; return ignored }
    func clear() { lock.lock(); calls = []; ignored = nil; invited = nil; left = false; lock.unlock() }
}
private let log = ExternalLog()

private final class ExternalProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let count = stream.read(&buffer, maxLength: buffer.count); if count <= 0 { break }; bytes.append(contentsOf: buffer.prefix(count)) }
        }
        let input = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] ?? [:]
        let path = request.url!.path, method = request.httpMethod ?? "GET"
        log.add(method, path, input)
        var status = 200, body = "{}"
        if path.hasSuffix("/createRoom") { body = #"{"room_id":"!ext:test"}"# }
        else if path == "/_matrix/client/v3/rooms/!ext:test/invite" {
            switch input["user_id"] as? String {
            case "@nobody:far.example": status = 404; body = #"{"errcode":"M_NOT_FOUND"}"#
            case "@carol:shut.example": status = 403; body = #"{"errcode":"M_FORBIDDEN"}"#
            case "@slow:far.example":
                // The answer is lost, but the other server took the invitation.
                log.invited = "@slow:far.example"
                client?.urlProtocol(self, didFailWithError: URLError(.timedOut)); return
            default: log.invited = input["user_id"] as? String
            }
        }
        else if path.hasPrefix("/_matrix/client/v3/rooms/!ext:test/state/m.room.member/") {
            let member = path.components(separatedBy: "/").last ?? ""
            if member == log.invited { body = #"{"membership":"invite"}"# } else { status = 404; body = #"{"errcode":"M_NOT_FOUND"}"# }
        }
        else if path.hasSuffix("/leave") { log.left = true }
        else if path.hasSuffix("/account_data/m.ignored_user_list") {
            if method == "PUT" { log.setIgnored(input) }
            else if let saved = log.readIgnored(), let data = try? JSONSerialization.data(withJSONObject: saved) { body = String(data: data, encoding: .utf8)! }
            else { status = 404; body = #"{"errcode":"M_NOT_FOUND"}"# }
        }
        else if path.hasSuffix("/sync") {
            if log.left { body = #"{"next_batch":"n","rooms":{"leave":{"!ext:test":{}}}}"# }
            else if let peer = log.invited {
                body = #"{"next_batch":"n","rooms":{"join":{"!ext:test":{"state":{"events":["#
                    + #"{"type":"m.room.create","state_key":"","sender":"@me:home.example","content":{"co.guduu.kind":"external.v1","m.federate":true}},"#
                    + #"{"type":"m.room.member","state_key":"@me:home.example","content":{"membership":"join"}},"#
                    + #"{"type":"m.room.member","state_key":""# + peer + #"","content":{"membership":"invite","displayname":"Bob"}}"#
                    + #"]},"timeline":{"events":[]}}}}}"#
            } else { body = #"{"next_batch":"n","rooms":{}}"# }
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor
final class ExternalConversationTests: XCTestCase {
    override func setUp() { super.setUp(); log.clear() }

    private func model(mode: String = "open", servers: [String] = [], blocked: [String] = [], federation: Bool = true) -> HomeModel {
        let api = HomeAPI(protocolClasses: [ExternalProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:home.example",
                        deviceID: "fixture", accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:home.example" })
        let model = HomeModel(userID: "@me:home.example", deviceID: UUID().uuidString, api: api, store: CredentialStore(service: UUID().uuidString))
        var runtime: [String: NodeJSON] = ["surface_context_version": .number(3), "channel_actions_version": .number(1)]
        if federation {
            runtime["external_conversations_version"] = .number(1)
            runtime["federation"] = .object(["version": .number(1), "mode": .string(mode),
                                             "servers": .array(servers.map(NodeJSON.string)), "blocked": .array(blocked.map(NodeJSON.string))])
        }
        model.ai = .object(["thread": .string("thread"), "revision": .string("rev"), "can_send": .bool(true), "runtime": .object(runtime)])
        model.nativeIdeaActions = ["app.idea_edit", "app.idea_delete"]
        model.nativeActionThread = "thread"; model.nativeActionIssuedAt = Date()
        return model
    }

    func testOnlyFullIDsOnAnotherServerAreAccepted() {
        let me = "@me:home.example"
        XCTAssertEqual(HomeFederation.externalUser(" @bob:Far.Example ", me: me), "@bob:far.example")
        XCTAssertEqual(HomeFederation.externalUser("@bob:far.example:8448", me: me), "@bob:far.example:8448")
        for bad in ["bob", "@bob", "@bob:", "@:far.example", "@Bob:far.example", "@bob:localhost", "@bob:home.example", "@bob:far..example", "#room:far.example"] {
            XCTAssertNil(HomeFederation.externalUser(bad, me: me), bad)
        }
    }

    func testFederationComesOnlyFromTheServerRuntime() throws {
        XCTAssertNil(model(federation: false).federation, "GuDuu's own service and IP installs report nothing")
        let open = try XCTUnwrap(model().federation)
        XCTAssertTrue(open.on)
        XCTAssertNil(open.refusal("far.example"))
        let list = try XCTUnwrap(model(mode: "allowlist", servers: ["far.example"], blocked: ["bad.example"]).federation)
        XCTAssertNil(list.refusal("far.example"))
        XCTAssertEqual(list.refusal("other.example"), ExternalCopy.notAllowed)
        XCTAssertEqual(list.refusal("bad.example"), ExternalCopy.blocked)
        XCTAssertEqual(try XCTUnwrap(model(mode: "off").federation).refusal("far.example"), ExternalCopy.off)
        let unknown = model()
        unknown.ai = .object(["runtime": .object(["external_conversations_version": .number(1), "federation": .object(["version": .number(1), "mode": .string("everyone")])])])
        XCTAssertNil(unknown.federation)
    }

    func testOnlyRoomsCreatedToFederateCountAsExternal() {
        var room = HomeRoom(id: "!x:test")
        room.state["m.room.create|"] = .object(["content": .object(["co.guduu.kind": .string("external.v1"), "m.federate": .bool(false)])])
        XCTAssertFalse(room.external)
        XCTAssertFalse(room.visible)
        room.state["m.room.create|"] = .object(["content": .object(["co.guduu.kind": .string("external.v1"), "m.federate": .bool(true)])])
        room.state["m.room.member|@me:home.example"] = .object(["type": .string("m.room.member"), "state_key": .string("@me:home.example"), "content": .object(["membership": .string("join")])])
        room.state["m.room.member|@bob:far.example"] = .object(["type": .string("m.room.member"), "state_key": .string("@bob:far.example"), "content": .object(["membership": .string("join"), "displayname": .string("Bob")])])
        XCTAssertTrue(room.external)
        XCTAssertTrue(room.visible)
        XCTAssertFalse(room.direct, "Never a direct chat: no avatars, no personal AI")
        XCTAssertEqual(room.externalPeers(me: "@me:home.example"), ["@bob:far.example"])
        XCTAssertEqual(room.title(me: "@me:home.example"), "Bob")
    }

    func testStartingCreatesAnInviteOnlyFederatedRoomAndShowsTheServer() async throws {
        let model = model()
        let id = await model.startExternal("@bob:far.example")
        XCTAssertEqual(id, "!ext:test")
        let create = try XCTUnwrap(log.snapshot().first { $0.path.hasSuffix("/createRoom") }?.body)
        XCTAssertEqual(create["preset"] as? String, "private_chat")
        XCTAssertEqual(create["visibility"] as? String, "private")
        XCTAssertNil(create["room_alias_name"])
        XCTAssertNil(create["invite"], "The invitation is sent separately so a refusal leaves nothing behind")
        let content = try XCTUnwrap(create["creation_content"] as? [String: Any])
        XCTAssertEqual(content["m.federate"] as? Bool, true)
        XCTAssertEqual(content["co.guduu.kind"] as? String, "external.v1")
        let state = try XCTUnwrap(create["initial_state"] as? [[String: Any]])
        XCTAssertTrue(state.contains { $0["type"] as? String == "m.room.join_rules" && ($0["content"] as? [String: Any])?["join_rule"] as? String == "invite" })
        let room = try XCTUnwrap(model.rooms["!ext:test"])
        XCTAssertEqual(model.conversationTitle(room), "Bob · far.example")
        XCTAssertEqual(model.selectedRoom, "!ext:test")
        // Asking again opens the same conversation.
        let again = await model.startExternal("@bob:far.example")
        XCTAssertEqual(again, "!ext:test")
        XCTAssertEqual(log.snapshot().filter { $0.path.hasSuffix("/createRoom") }.count, 1)
    }

    func testRefusalsLeaveNothingBehindAndSayWhy() async {
        let model = model()
        let missing = await model.startExternal("@nobody:far.example")
        XCTAssertNil(missing)
        XCTAssertEqual(model.socialError, ExternalCopy.noAccount)
        XCTAssertTrue(log.snapshot().contains { $0.path == "/_matrix/client/v3/rooms/!ext:test/leave" })
        XCTAssertTrue(log.snapshot().contains { $0.path == "/_matrix/client/v3/rooms/!ext:test/forget" })
        log.clear()
        let refused = await model.startExternal("@carol:shut.example")
        XCTAssertNil(refused)
        XCTAssertEqual(model.socialError, ExternalCopy.refused)
        XCTAssertEqual(log.snapshot().filter { $0.path.hasSuffix("/createRoom") }.count, 1, "A failed attempt does not reuse the removed room")
    }

    func testALostAnswerToADeliveredInvitationStillStartsTheConversation() async {
        let model = model()
        let id = await model.startExternal("@slow:far.example")
        XCTAssertEqual(id, "!ext:test")
        XCTAssertFalse(log.snapshot().contains { $0.path.hasSuffix("/leave") }, "Never leave a room the other person was invited to")
        XCTAssertNil(model.socialError)
    }

    func testAnInvitationThatNeverArrivedStillRemovesTheRoom() async {
        let model = model()
        let id = await model.startExternal("@nobody:far.example")
        XCTAssertNil(id)
        XCTAssertTrue(log.snapshot().contains { $0.path.hasSuffix("/forget") })
    }

    func testTheServerSettingIsCheckedBeforeAnythingIsSent() async {
        for (setting, user, reason) in [
            (model(mode: "off"), "@bob:far.example", ExternalCopy.off),
            (model(mode: "allowlist", servers: ["near.example"]), "@bob:far.example", ExternalCopy.notAllowed),
            (model(blocked: ["far.example"]), "@bob:far.example", ExternalCopy.blocked),
            (model(federation: false), "@bob:far.example", ExternalCopy.off),
            (model(), "@me:home.example", ExternalCopy.invalid),
        ] {
            let id = await setting.startExternal(user)
            XCTAssertNil(id)
            XCTAssertEqual(setting.socialError, reason)
        }
        XCTAssertTrue(log.snapshot().isEmpty)
    }

    func testBlockingIgnoresThePersonThenLeaves() async throws {
        let model = model()
        _ = await model.startExternal("@bob:far.example")
        let done = await model.blockExternal("!ext:test")
        XCTAssertTrue(done)
        XCTAssertNil(model.rooms["!ext:test"])
        let ignored = try XCTUnwrap(log.readIgnored()?["ignored_users"] as? [String: Any])
        XCTAssertNotNil(ignored["@bob:far.example"])
        let calls = log.snapshot()
        let put = try XCTUnwrap(calls.firstIndex { $0.method == "PUT" && $0.path.hasSuffix("/m.ignored_user_list") })
        let leave = try XCTUnwrap(calls.firstIndex { $0.path == "/_matrix/client/v3/rooms/!ext:test/leave" })
        XCTAssertLessThan(put, leave, "Ignored first, so nothing from them arrives after leaving")
    }

    func testMainAISeesExternalConversationsOnlyWhenTheServerFederates() async throws {
        XCTAssertFalse(model(federation: false).capabilitySnapshot()["actions"].items.contains(.string("app.external_start")))
        let model = model()
        _ = await model.startExternal("@bob:far.example")
        model.selectedRoom = nil
        let snapshot = model.capabilitySnapshot()
        XCTAssertEqual(Array(snapshot["actions"].items.suffix(4)).map(\.text), NativeChannelCommand.intents + NativeExternalCommand.intents)
        XCTAssertEqual(snapshot["external"]["version"], .number(1))
        // The other person is only invited so far; the conversation is listed with them as its peer.
        XCTAssertEqual(snapshot["external"]["items"].items.map { $0["peer"].text }, ["@bob:far.example"])
        XCTAssertEqual(snapshot["external"]["items"].items.map { $0["name"].text }, ["Bob · far.example"])
        XCTAssertFalse(snapshot["channels"]["items"].items.contains { $0["room"].text == "!ext:test" }, "Not offered as a channel")
    }

    func testMainAIStartsAndBlocksOnlyAfterConfirmationAndNeverReplays() async throws {
        let model = model()
        let card: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "user": .string("@bob:far.example")]
        let unconfirmed = await model.runNativeAction(intent: "app.external_start", params: card, confirmed: false)
        XCTAssertNil(unconfirmed)
        XCTAssertTrue(log.snapshot().isEmpty)
        let started = await model.runNativeAction(intent: "app.external_start", params: card, confirmed: true)
        XCTAssertEqual(started?["status"].text, "verified")
        let replay = await model.runNativeAction(intent: "app.external_start", params: card, confirmed: true)
        XCTAssertNil(replay)
        model.selectedRoom = nil
        let wrongPeer: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "room": .string("!ext:test"), "name": .string("Bob · far.example"), "peer": .string("@eve:far.example")]
        let stale = await model.runNativeAction(intent: "app.external_block", params: wrongPeer, confirmed: true)
        XCTAssertNil(stale)
        XCTAssertNil(log.readIgnored())
        let block: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "room": .string("!ext:test"), "name": .string("Bob · far.example"), "peer": .string("@bob:far.example")]
        let blocked = await model.runNativeAction(intent: "app.external_block", params: block, confirmed: true)
        XCTAssertEqual(blocked?["status"].text, "verified")
        XCTAssertNil(model.rooms["!ext:test"])
    }

    func testExternalCommandAcceptsOnlyItsOwnFields() {
        XCTAssertNoThrow(try NativeExternalCommand(intent: "app.external_start", params: ["user": .string("@bob:far.example")]))
        XCTAssertThrowsError(try NativeExternalCommand(intent: "app.external_start", params: ["user": .string("@bob:far.example"), "message": .string("hi")]))
        XCTAssertThrowsError(try NativeExternalCommand(intent: "app.external_block", params: ["room": .string("!ext:test"), "name": .string("Bob")]))
        XCTAssertThrowsError(try NativeExternalCommand(intent: "app.external_block", params: ["room": .string("ext"), "name": .string("Bob"), "peer": .string("@bob:far.example")]))
        XCTAssertThrowsError(try NativeExternalCommand(intent: "app.channel_leave", params: [:]))
    }
}
