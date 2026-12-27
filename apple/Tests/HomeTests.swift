// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import CryptoKit
import XCTest
import WebKit
import AVFoundation
import UIKit
import SwiftUI
@testable import GuDuu

private final class HomeRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var requests: [URLRequest] = []
    private var creations: [[String:Any]] = []
    private var workspaceState: [[String:Any]] = []
    func setWorkspaceState(_ events:[[String:Any]]) { lock.lock(); defer { lock.unlock() }; workspaceState = events }
    func readWorkspaceState() -> [[String:Any]] { lock.lock(); defer { lock.unlock() }; return workspaceState }
    func editWorkspaceState(_ type:String,_ content:[String:Any]) {
        lock.lock(); defer { lock.unlock() }
        workspaceState.removeAll { $0["type"] as? String == type }
        workspaceState.append(["type":type,"state_key":"","content":content])
    }
    private var avatarData = Data()
    func setAvatar(_ data: Data) { lock.lock(); defer { lock.unlock() }; avatarData = data }
    func readAvatar() -> Data { lock.lock(); defer { lock.unlock() }; return avatarData }
    private var loseNext = false
    func loseNextMessage() { lock.lock(); defer {lock.unlock()}; loseNext = true }
    func consumeLostMessage() -> Bool { lock.lock(); defer {lock.unlock()}; let value = loseNext; loseNext = false; return value }
    private var refuseNext = false
    func refuseNextMessage() { lock.lock(); defer {lock.unlock()}; refuseNext = true }
    func consumeRefusedMessage() -> Bool { lock.lock(); defer {lock.unlock()}; let value = refuseNext; refuseNext = false; return value }
    func create(_ value:[String:Any]) -> Int { lock.lock(); defer {lock.unlock()}; creations.append(value); return creations.count - 1 }
    func created() -> [[String:Any]] { lock.lock(); defer {lock.unlock()}; return creations }
    func append(_ request:URLRequest) { lock.lock(); defer { lock.unlock() }; requests.append(request) }
    func clear() { lock.lock(); defer { lock.unlock() }; requests = []; creations = [] }
    func snapshot() -> [URLRequest] { lock.lock(); defer { lock.unlock() }; return requests }
}
private let recorder = HomeRecorder()
class HomeFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request:URLRequest) -> Bool { true }
    override class func canonicalRequest(for request:URLRequest) -> URLRequest { request }
    override func startLoading() {
        recorder.append(request)
        let path = request.url!.path
        if path.hasSuffix("/download/test/cache-avatar") {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "image/png"])!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: recorder.readAvatar())
            client?.urlProtocolDidFinishLoading(self)
            return
        }
        var status = 200
        var body = "{}"
        if path == "/_matrix/client/v3/rooms/!editable:test/state" {
            body = String(data:try! JSONSerialization.data(withJSONObject:recorder.readWorkspaceState()),encoding:.utf8)!
        }
        else if path.hasPrefix("/_matrix/client/v3/rooms/!editable:test/state/"), request.httpMethod == "PUT" {
            var bytes = request.httpBody ?? Data()
            if bytes.isEmpty, let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }
                var buffer = [UInt8](repeating:0,count:4096)
                while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
            }
            let content = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
            recorder.editWorkspaceState(path.components(separatedBy:"/").last!,content)
            body = #"{"event_id":"$updated"}"#
        }
        else if path.hasSuffix("/createRoom") {
            var bytes = request.httpBody ?? Data()
            if bytes.isEmpty, let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }
                var buffer = [UInt8](repeating:0,count:4096)
                while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
            }
            let value = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
            let index = recorder.create(value)
            if value["name"] as? String == "Unknown" { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
            body = "{\"room_id\":\"!created\(index):test\"}"
        }
        else if path == "/_matrix/client/v3/rooms/!room:test/state" {
            body = #"[{"type":"m.room.create","sender":"@me:test","state_key":"","content":{"co.guduu.kind":"personal"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.name","state_key":"","content":{"name":"Notes"}}]"#
        }
        else if path == "/_matrix/client/v3/rooms/!personal:test/state" {
            body = #"[{"type":"m.room.create","state_key":"","sender":"@me:test","content":{"co.guduu.kind":"personal","m.federate":false}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.join_rules","state_key":"","content":{"join_rule":"invite"}},{"type":"m.room.power_levels","state_key":"","content":{"users":{"@me:test":100},"state_default":50}}]"#
        }
        else if path == "/_matrix/client/v3/rooms/!personal:test/members" {
            body = #"{"chunk":[{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@peer:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@guest:test","content":{"membership":"invite"}},{"type":"m.room.member","state_key":"@gone:test","content":{"membership":"leave"}}]}"#
        }
        else if path == "/_matrix/client/v3/rooms/!friend:test/state" {
            body = #"[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"friend.v1","m.federate":false,"co.guduu.friend.participants":["@me:test","@peer:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@peer:test","content":{"membership":"join"}}]"#
        }
        else if path == "/organizations/api/v1/workspace" { body = #"{"status":"prepared","manager":true}"# }
        else if path.hasSuffix("/workspace/executions") {
            let posts = recorder.snapshot().filter { $0.url?.path.hasSuffix("/workspace/executions") == true && $0.httpMethod == "POST" }.count
            body = posts < 2 ? #"{"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","status":"queued"}"# : #"{"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","status":"succeeded","result":{"channel_id":"!orgchannel:test"}}"#
            if request.httpMethod == "GET" { body = "{\"task\":" + body + "}" }
        }
        else if path.hasSuffix("/join-applications") { body = #"{"name":"Team","room_id":"!workspace:test","available":true,"application":{"status":"pending"}}"# }
        else if path.hasSuffix("/channel-invite-use") { body = #"{"name":"Design review","room_id":"!workspace:test","channel":"!invited:test","mode":"approval","expires_at":2000000000,"available":true,"request":null}"# }
        else if path.hasSuffix("/people/search") { body = #"{"people":[{"id":"@peer:test","name":"Peer","number":"12345"},{"id":"@ai:test","name":"AI","number":"54321"}]}"# }
        else if path.hasSuffix("/people/numbers") { body = #"{"people":[{"id":"@peer:test","number":"12345"}]}"# }
        else if path.hasSuffix("/state/m.room.member/@peer:test") { body = #"{"membership":"join"}"# }
        else if request.value(forHTTPHeaderField:"Authorization") != "Bearer fixture-access" { status = 401 }
        else if path == "/expired" { status = 401; body = #"{"errcode":"M_UNKNOWN_TOKEN"}"# }
        else if path == "/failure" { status = 403; body = #"{"errcode":"M_FORBIDDEN"}"# }
        else if path.hasSuffix("/profile/@me:test") { body = #"{"displayname":"Alice"}"# }
        else if path.hasSuffix("/people/profile") { body = #"{"number":"123456789012"}"# }
        else if path.hasSuffix("/sync") {
            let forgotten = recorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!personal:test/forget" }
            body = #"{"next_batch":"cursor-1","rooms":{"# + (forgotten ? #""leave":{"!personal:test":{}},"# : "") + #""join":{"!room:test":{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"personal"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.name","state_key":"","content":{"name":"Notes"}}]},"timeline":{"events":[],"prev_batch":"older-1"}}}}}"#
        } else if path.hasSuffix("/state/m.room.member/@me:test") { body = #"{"membership":"join"}"# }
        else if path.contains("/state/m.room.encryption") { status = 404; body = #"{"errcode":"M_NOT_FOUND"}"# }
        else if path.contains("/state/m.room.power_levels") { body = #"{"users":{"@me:test":100},"events_default":0}"# }
        else if path == "/_matrix/media/v3/upload" { body = #"{"content_uri":"mxc://test/voice"}"# }
        else if path.contains("/send/m.room.message/") {
            if recorder.consumeLostMessage() { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
            body = #"{"event_id":"$sent"}"#
            if recorder.consumeRefusedMessage() { status = 403; body = #"{"errcode":"M_FORBIDDEN"}"# }
        }
        else if path == "/_synapse/client/guduu-direct-privacy" {
            let room = URLComponents(url:request.url!,resolvingAgainstBaseURL:false)?.queryItems?.first(where:{$0.name == "room"})?.value
            body = room == "!allowed:test" ? #"{"version":1,"enforced":true,"allowed":true}"# : #"{"version":1,"enforced":true,"allowed":false}"#
        }
        else if path.hasSuffix("/personal-ai/api/v1/chat") {
            if request.httpMethod == "POST", request.value(forHTTPHeaderField:"Origin") != "https://app.guduu.co" { status = 403 }
            body = #"{"revision":"revision","thread":"thread","threads":[],"turns":[],"can_send":true,"platform_models":[]}"#
        }
        if path.hasSuffix("/sync"), status == 200 {
            var payload = try! JSONSerialization.jsonObject(with:Data(body.utf8)) as! [String:Any]
            var rooms = payload["rooms"] as! [String:Any]
            let joined = recorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!invited:test/join" }
            let declined = recorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!invited:test/leave" }
            let events: [[String:Any]] = [
                ["type":"m.room.create","state_key":"","content":["co.guduu.kind":"channel"]],
                ["type":"m.room.name","state_key":"","content":["name":"Invited channel"]],
                ["type":"m.room.member","state_key":"@me:test","content":["membership":joined ? "join" : "invite"]]
            ]
            if joined {
                var joinedRooms = rooms["join"] as! [String:Any]
                joinedRooms["!invited:test"] = ["state":["events":events]]
                rooms["join"] = joinedRooms
            } else if !declined { rooms["invite"] = ["!invited:test":["invite_state":["events":events]]] }
            var joinedRooms = rooms["join"] as! [String:Any]
            for (index,created) in recorder.created().enumerated() where created["name"] as? String != "Unknown" {
                var events:[[String:Any]] = [
                    ["type":"m.room.create","state_key":"","content":created["creation_content"] ?? [:]],
                    ["type":"m.room.member","state_key":"@me:test","content":["membership":"join"]]
                ]
                if let name = created["name"] { events.append(["type":"m.room.name","state_key":"","content":["name":name]]) }
                for peer in created["invite"] as? [String] ?? [] { events.append(["type":"m.room.member","state_key":peer,"content":["membership":"invite"]]) }
                joinedRooms["!created\(index):test"] = ["state":["events":events]]
            }
            if recorder.snapshot().filter({ $0.url?.path.hasSuffix("/workspace/executions") == true && $0.httpMethod == "POST" }).count >= 2 {
                joinedRooms["!orgchannel:test"] = ["state":["events":[
                    ["type":"m.room.create","state_key":"","content":["co.guduu.organization":"!workspace:test"]],
                    ["type":"m.room.member","state_key":"@me:test","content":["membership":"join"]]
                ]]]
            }
            rooms["join"] = joinedRooms
            payload["rooms"] = rooms
            body = String(data:try! JSONSerialization.data(withJSONObject:payload),encoding:.utf8)!
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

private final class DevicePairWire: @unchecked Sendable {
    let lock=NSLock()
    var confirmations = [[String:Any]]()
    var registrations = [[String:Any]]()
    var publicKey=Data(); var device=""; var state="pending"; var challenge=Data()
    func reset() { lock.withLock { confirmations=[]; registrations=[]; publicKey=Data(); device=""; state="pending"; challenge=Data() } }
    func reply(_ body:[String:Any]) throws -> [String:Any] {
        try lock.withLock {
            let binding=String(repeating:"b",count:64);let generation="pair-generation"
            let action=body["action"] as? String ?? ""
            if action == "privacy_confirm" { confirmations.append(body) }
            if action.hasPrefix("privacy_enroll_") { registrations.append(body) }
            if action == "privacy_pair_begin" || action == "privacy_enroll_begin" {
                publicKey=Data(base64Encoded:body["public_key"] as! String)!;device=body["device"] as! String;state="pending"
                let fingerprint=SHA256.hash(data:publicKey).map { String(format:"%02x",$0) }.joined()
                challenge=try JSONSerialization.data(withJSONObject:["guduu-privacy-pair-v1","pair",binding,device,generation,fingerprint,"nonce"])
            }
            if action == "privacy_pair_activate" || action == "privacy_enroll_activate" {
                let key=try Curve25519.Signing.PublicKey(rawRepresentation:publicKey)
                guard key.isValidSignature(Data(base64Encoded:body["signature"] as! String)!,for:challenge) else { throw AuthFailure.invalidResponse }
                state="paired"
            }
            if action == "privacy_pair_revoke" { state="revoked" }
            let fingerprint=SHA256.hash(data:publicKey).map { String(format:"%02x",$0) }.joined()
            return ["revision":"rev","thread":"thread","turns":[],"privacy_pairing":["schema":"guduu-privacy-pair-v1","required":true,"automatic_registration":"first-device-record-v1","binding":binding,"devices":[["device":device,"generation":generation,"state":state,"fingerprint":fingerprint]]],
                    "challenge":["device":device,"generation":generation,"binding":binding,"fingerprint":fingerprint,"challenge":challenge.base64EncodedString(),"expires_at":Date().timeIntervalSince1970+300]]
        }
    }
    func keyBytes() -> Data { lock.withLock { publicKey } }
}
private let devicePairWire=DevicePairWire()
/// Answers the request that adds both AI avatars to a private chat; everything else uses the usual fixtures.
private final class AvatarFixtureProtocol: HomeFixtureProtocol, @unchecked Sendable {
    override func startLoading() {
        guard request.url!.path.hasPrefix("/personal-ai/") else { super.startLoading(); return }
        recorder.append(request)
        let body = #"{"channel_identities":[{"owner":"@me:test","user_id":"@myai:test","state":"joined"},{"owner":"@friend:test","user_id":"@friendai:test","state":"joined"}],"unavailable_owners":[]}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
}

private final class DevicePairFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request:URLRequest) -> Bool { true }
    override class func canonicalRequest(for request:URLRequest) -> URLRequest { request }
    override func startLoading() {
        do {
            var bytes=request.httpBody ?? Data()
            if let stream=request.httpBodyStream { stream.open();defer { stream.close() };var buffer=[UInt8](repeating:0,count:4096);while stream.hasBytesAvailable { let n=stream.read(&buffer,maxLength:buffer.count);if n<=0 { break };bytes.append(contentsOf:buffer.prefix(n)) } }
            let body=(try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
            let data=try JSONSerialization.data(withJSONObject:devicePairWire.reply(body))
            client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:200,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
            client?.urlProtocol(self,didLoad:data);client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self,didFailWithError:error) }
    }
    override func stopLoading() {}
}

@MainActor final class HomeTests:XCTestCase {
    private func session() -> AuthSession {
        AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture-access",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
    }
    private func api() -> HomeAPI {
        HomeAPI(protocolClasses:[HomeFixtureProtocol.self],credentials:{ self.session() },stillCurrent:{$0 == "@me:test"})
    }
    private func json(_ source:String) throws -> NodeJSON { try JSONDecoder().decode(NodeJSON.self,from:Data(source.utf8)) }
    private func home(_ protocolType: AnyClass = HomeFixtureProtocol.self) -> HomeModel {
        let api = HomeAPI(protocolClasses: [protocolType], credentials: {
            AuthSession(clientID:"fixture", issuer:AuthConfiguration.production.issuer, userID:"@me:test",
                deviceID:"fixture", accessToken:"fixture", refreshToken:nil, expiresAt:Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID:"@me:test", deviceID:UUID().uuidString, api:api,
                              store:CredentialStore(service:UUID().uuidString))
        model.ai = .object(["thread":.string("thread"), "revision":.string("rev"), "can_send":.bool(true)])
        return model
    }
    func testFirstAuthenticatedSnapshotAutomaticallyRegistersDeviceWithoutManualReview() async throws {
        devicePairWire.reset()
        let model=home(DevicePairFixtureProtocol.self)
        model.ai = .object(["revision":.string("rev"),"thread":.string("thread"),"privacy_pairing":.object([
            "required":.bool(true),"automatic_registration":.string("first-device-record-v1"),
            "binding":.string(String(repeating:"b",count:64)),"devices":.array([])])])
        await model.refreshAI()
        XCTAssertTrue(model.privacyDeviceReady)
        XCTAssertEqual(devicePairWire.registrations.count,2)
        XCTAssertTrue(devicePairWire.registrations.allSatisfy { $0["reviewed"] == nil })
        await model.registerPrivacyDeviceIfNeeded()
        XCTAssertEqual(devicePairWire.registrations.count,2)
    }
    func testAPairedDeviceSignsTheExactPrivateChatMention() async throws {
        devicePairWire.reset()
        let model = home(DevicePairFixtureProtocol.self), binding = String(repeating: "b", count: 64)
        model.ai = .object(["revision":.string("rev"),"thread":.string("thread"),"privacy_pairing":.object([
            "required":.bool(true),"automatic_registration":.string("first-device-record-v1"),"binding":.string(binding),"devices":.array([])])])
        XCTAssertThrowsError(try model.privateChatProof(room: "!a:test", event: "$e", avatar: "@ai:test"))
        await model.refreshAI(); XCTAssertTrue(model.privacyDeviceReady)
        let proof = try model.privateChatProof(room: "!a:test", event: "$e", avatar: "@ai:test")
        XCTAssertEqual(Set(proof.dictionary.keys), ["device", "generation", "signature"])
        // The same bytes the server rebuilds with json.dumps(separators=(',', ':')).
        func signed(_ event: String) -> Data {
            Data("[\"guduu-privacy-pair-v1\",\"private-chat-mention\",\"\(binding)\",\"\(model.privacyDeviceID)\",\"\(proof["generation"].text)\",\"!a:test\",\"\(event)\",\"@ai:test\"]".utf8)
        }
        let key = try Curve25519.Signing.PublicKey(rawRepresentation: devicePairWire.keyBytes())
        let signature = try XCTUnwrap(Data(base64Encoded: proof["signature"].text))
        XCTAssertTrue(key.isValidSignature(signature, for: signed("$e")))
        XCTAssertFalse(key.isValidSignature(signature, for: signed("$other")))
    }
    func testAutomaticRegistrationPreservesRecoveryStatesAndOldServerCompatibility() async {
        for state in ["pending","expired","revoked","paired","unsupported"] {
            devicePairWire.reset()
            let model=home(DevicePairFixtureProtocol.self)
            model.writeDraft("Keep this draft")
            model.ai = .object(["revision":.string("rev"),"thread":.string("thread"),"privacy_pairing":.object([
                "required":.bool(true),"automatic_registration":.string(state == "unsupported" ? "" : "first-device-record-v1"),
                "binding":.string(String(repeating:"b",count:64)),
                "devices":.array(state == "unsupported" ? [] : [.object(["device":.string(model.privacyDeviceID),"state":.string(state)])])])])
            await model.registerPrivacyDeviceIfNeeded()
            XCTAssertTrue(devicePairWire.registrations.isEmpty,state)
            XCTAssertEqual(model.draft,"Keep this draft")
        }
    }
    func testDevicePairingSignsOnlyCurrentNodeTaskPayloadAndRevocationBlocksSigning() async throws {
        devicePairWire.reset();let model=home(DevicePairFixtureProtocol.self)
        let binding=String(repeating:"b",count:64)
        model.ai = .object(["revision":.string("rev"),"thread":.string("thread"),"privacy_pairing":.object(["required":.bool(true),"binding":.string(binding),"devices":.array([])])])
        let challenge=try await model.pairPrivacyDevice("privacy_pair_begin")
        XCTAssertEqual(model.privacyDevice["state"].text,"pending")
        XCTAssertEqual(model.currentPairChallenge, challenge)
        // Re-entering the settings page must render the pending confirmation on both layouts.
        for (width, scheme) in [(375.0, ColorScheme.light), (768.0, ColorScheme.dark)] {
            let card = PrivacyDevicePairCard(model: model).padding(16)
                .frame(width: width).background(TerminalTheme.background)
                .environment(\.colorScheme, scheme)
            let renderer = ImageRenderer(content: card)
            let picture = try XCTUnwrap(renderer.uiImage)
            XCTAssertGreaterThan(picture.size.height, 180)
            let attachment = XCTAttachment(image: picture)
            attachment.name = "Pairing-confirm-\(Int(width))"
            attachment.lifetime = .keepAlways
            add(attachment)
        }

        _ = try await model.pairPrivacyDevice("privacy_pair_activate",challenge:challenge)
        XCTAssertEqual(model.privacyDevice["state"].text,"paired")
        XCTAssertEqual(model.currentPairChallenge, .null)
        XCTAssertTrue(model.privacyDeviceReady)
        // Expiration belongs to the registration challenge, not the paired device.
        var pairedState = model.ai.dictionary
        var pairing = model.ai["privacy_pairing"].dictionary
        var device = model.privacyDevice.dictionary
        device["expires_at"] = .number(1)
        pairing["devices"] = .array([.object(device)])
        pairedState["privacy_pairing"] = .object(pairing)
        model.ai = .object(pairedState)
        XCTAssertTrue(model.privacyDeviceReady)
        XCTAssertFalse(model.needsPrivacyDevicePairing)
        var card=outboundReceipt().dictionary
        let fields=["guduu-privacy-pair-v1","approve",binding,model.privacyDeviceID,"pair-generation","thread","original","rev",card["id"]!.text,card["digest"]!.text]
        let bytes=try JSONSerialization.data(withJSONObject:fields)
        card["device_challenges"] = .array([.object(["device":.string(model.privacyDeviceID),"generation":.string("pair-generation"),"fingerprint":challenge["fingerprint"],"message":.string(bytes.base64EncodedString())])])
        let turn:NodeJSON = .object(["id":.string("original")])
        let proof=try model.privacyDeviceProof(turn:turn,review:try XCTUnwrap(OutboundPrivacyReview(.object(card))))
        XCTAssertTrue(try Curve25519.Signing.PublicKey(rawRepresentation:devicePairWire.keyBytes()).isValidSignature(try XCTUnwrap(Data(base64Encoded:proof["signature"].text)),for:bytes))
        XCTAssertThrowsError(try model.privacyDeviceProof(turn:.object(["id":.string("other")]),review:try XCTUnwrap(OutboundPrivacyReview(.object(card)))))
        let pending = NodeJSON.object(["id":turn["id"],"privacy_review":.object(card),"status":.string("privacy_paused")])
        var snapshot = model.ai.dictionary
        snapshot["turns"] = .array([pending]); model.ai = .object(snapshot)
        let review = try XCTUnwrap(OutboundPrivacyReview(.object(card)))
        let resumed = await model.resolvePrivacy("privacy_confirm",turn:pending,review:review)
        XCTAssertTrue(resumed)
        let duplicate = await model.resolvePrivacy("privacy_confirm",turn:pending,review:review)
        XCTAssertFalse(duplicate)
        XCTAssertEqual(devicePairWire.confirmations.count,1)
        XCTAssertEqual(devicePairWire.confirmations.first?["id"] as? String,"original")
        XCTAssertEqual(devicePairWire.confirmations.first?["digest"] as? String,card["digest"]!.text)
        _ = try await model.pairPrivacyDevice("privacy_pair_revoke")
        XCTAssertThrowsError(try model.privacyDeviceProof(turn:turn,review:try XCTUnwrap(OutboundPrivacyReview(.object(card)))))
    }
    private func outboundReceipt() -> NodeJSON {
        .object(["schema":.string("sovereign-egress-v1"), "cloud_sent":.bool(false), "review_required":.bool(true),
                 "id":.string("synthetic-review"), "digest":.string(String(repeating:"a",count:64)),
                 "target":.string("https://provider.invalid/v1/chat/completions"), "expires_at":.number(Date().timeIntervalSince1970+600),
                 "payload":.object(["model":.string("synthetic"),"messages":.array([.object(["role":.string("system"),"content":.string(String(repeating:"history ",count:7000)+"END-OF-FULL-PAYLOAD")])]),"max_tokens":.number(100),"stream":.bool(false)])])
    }
    func testOutboundCardIncludesUntruncatedPayloadAndRejectsInvalidReceipt() throws {
        let value=outboundReceipt();let review=try XCTUnwrap(OutboundPrivacyReview(value))
        XCTAssertTrue(review.payload.contains("END-OF-FULL-PAYLOAD"));XCTAssertGreaterThan(review.payload.count,49000);XCTAssertFalse(review.expired)
        for (key,item) in [("cloud_sent",NodeJSON.bool(true)),("review_required",.bool(false)),("digest",.string("wrong")),("target",.string("http://provider.invalid")),("payload",.null)] {
            var invalid=value.dictionary;invalid[key]=item;XCTAssertNil(OutboundPrivacyReview(.object(invalid)))
        }
    }
    private func browserModel(ownerStep: String) -> HomeModel {
        let model = home(CloudBrowserFixtureProtocol.self)
        model.ai = .object(["thread": .string("thread"), "revision": .string("rev"), "can_send": .bool(true), "turns": .array([.object([
            "id": .string("turn"), "status": .string(ownerStep.isEmpty ? "pending" : "privacy_paused"), "text": .string("Book a table"),
            "cloud_browser": .object(["live": .bool(true), "owner_step": .string(ownerStep)])])])])
        return model
    }
    private func chatListModel() -> HomeModel {
        let model = home(ChatDeleteFixtureProtocol.self)
        model.ai = .object(["thread": .string("thread"), "main_thread": .string("main"), "revision": .string("rev"), "can_send": .bool(true),
                            "threads": .array(ChatDeleteFixtureProtocol.threads.map { .object(["id": .string($0.0), "title": .string($0.1)]) })])
        return model
    }
    func testDeleteAnyRecentConversationExceptTheMainOne() async throws {
        ChatDeleteFixtureProtocol.reset()
        let model = chatListModel(); defer { model.shutdown() }
        XCTAssertFalse(model.canDeleteChat("main"))
        XCTAssertFalse(model.canDeleteChat("missing"))
        XCTAssertTrue(model.canDeleteChat("old"))
        XCTAssertEqual(model.chatDeletionBlock("main"), "The main conversation cannot be deleted.")
        XCTAssertNil(model.chatDeletionBlock("old"))
        var deleted = await model.deleteChat("main")
        XCTAssertFalse(deleted)
        XCTAssertTrue(ChatDeleteFixtureProtocol.bodies().isEmpty)
        deleted = await model.deleteChat("old")
        XCTAssertTrue(deleted)
        let body = try XCTUnwrap(ChatDeleteFixtureProtocol.bodies().last)
        XCTAssertEqual(body["action"] as? String, "delete_thread")
        XCTAssertEqual(body["thread"] as? String, "old")
        XCTAssertEqual(body["previous_title"] as? String, "Old plan")
        XCTAssertEqual(body["revision"] as? String, "rev")
        XCTAssertEqual(body["consent"] as? Bool, true)
        XCTAssertEqual(Set(body.keys), ["action", "revision", "thread", "previous_title", "consent"])
        XCTAssertEqual(model.ai["thread"].text, "thread", "Deleting another conversation keeps the open one")
        XCTAssertFalse(model.recentAIThreads.contains { $0["id"].text == "old" })
    }
    func testMainChatIsListedOnceAndEveryListedConversationCanBeDeleted() async throws {
        ChatDeleteFixtureProtocol.reset()
        let model = chatListModel(); defer { model.shutdown() }
        XCTAssertEqual(Set(model.subAIThreads.map { $0["id"].text }), ["thread", "old"])
        XCTAssertTrue(model.subAIThreads.allSatisfy { model.canDeleteChat($0["id"].text) })
        XCTAssertFalse(model.showingMainChat, "A conversation under Main chat is open")
        await model.openMainChat()
        let body = try XCTUnwrap(ChatDeleteFixtureProtocol.bodies().last)
        XCTAssertEqual(body["action"] as? String, "select")
        XCTAssertEqual(body["thread"] as? String, "main", "The Main chat row opens the main conversation itself")
        model.ai = .object(["thread": .string("main"), "main_thread": .string("main"), "threads": .array([])])
        XCTAssertTrue(model.showingMainChat)
    }
    func testNewConversationNeverShowsTheMainOneWhileItStarts() async throws {
        ChatDeleteFixtureProtocol.reset()
        let model = chatListModel(); defer { model.shutdown() }
        model.ai = .object(["thread": .string("main"), "main_thread": .string("main"), "revision": .string("r"), "threads": .array([])])
        XCTAssertTrue(model.showingMainChat)
        model.startingNewChat = true
        XCTAssertFalse(model.showingMainChat, "The Main chat row is not selected while a new conversation starts")
        model.startingNewChat = false
        await model.openAI(new: true)
        XCTAssertEqual(ChatDeleteFixtureProtocol.bodies().last?["action"] as? String, "restart")
        XCTAssertFalse(model.startingNewChat)
    }
    func testDeleteTheOpenConversationReturnsToTheMainOne() async throws {
        ChatDeleteFixtureProtocol.reset()
        let model = chatListModel(); defer { model.shutdown() }
        let deleted = await model.deleteChat("thread")
        XCTAssertTrue(deleted)
        XCTAssertEqual(ChatDeleteFixtureProtocol.bodies().last?["previous_title"] as? String, "Background colour")
        XCTAssertEqual(model.ai["thread"].text, "main")
    }
    func testNoDeletionWhileAReplyRuns() async throws {
        ChatDeleteFixtureProtocol.reset()
        let model = chatListModel(); defer { model.shutdown() }
        var running = model.ai.dictionary
        running["active_runs"] = .array([.string("run")])
        model.ai = .object(running)
        XCTAssertFalse(model.canDeleteChat("old"))
        XCTAssertEqual(model.chatDeletionBlock("old"), "A task is running or waiting for your confirmation. Finish or cancel it first.")
        let deleted = await model.deleteChat("old")
        XCTAssertFalse(deleted)
        XCTAssertTrue(ChatDeleteFixtureProtocol.bodies().isEmpty)
    }
    func testCloudBrowserFrameAndTapPosition() throws {
        XCTAssertNil(CloudBrowserFrame(.object(["state": .string("no_picture")])))
        let same = try XCTUnwrap(CloudBrowserFrame(.object(["state": .string("live"), "number": .string("3"), "control": .string("offline")])))
        XCTAssertNil(same.image)
        let point = try XCTUnwrap(CloudBrowserFrame.point(CGPoint(x: 150, y: 183.4), in: CGSize(width: 300, height: 366.67)))
        XCTAssertEqual(point.x, "450"); XCTAssertEqual(point.y, "550")
        XCTAssertNil(CloudBrowserFrame.point(CGPoint(x: 300, y: 1), in: CGSize(width: 300, height: 366)))
        XCTAssertNil(CloudBrowserFrame.point(.zero, in: .zero))
    }
    func testCloudBrowserInputOnlyDuringTheOwnersOwnStep() async throws {
        CloudBrowserFixtureProtocol.reset()
        let watching = browserModel(ownerStep: ""); defer { watching.shutdown() }
        let frame = try await watching.cloudBrowserFrame(turn: "turn", after: "0")
        XCTAssertNotNil(frame?.image)
        var sent = await watching.cloudBrowserInput(turn: "turn", kind: "tap", x: "1", y: "1")
        XCTAssertFalse(sent)
        XCTAssertEqual(CloudBrowserFixtureProtocol.actions(), ["cloud_browser_view"])
        let operating = browserModel(ownerStep: "Please sign in"); defer { operating.shutdown() }
        sent = await operating.cloudBrowserInput(turn: "turn", kind: "text", text: "hunter2")
        XCTAssertTrue(sent)
        XCTAssertEqual(CloudBrowserFixtureProtocol.bodies().last, ["action": "cloud_browser_input", "revision": "rev", "thread": "thread", "id": "turn", "kind": "text", "x": "", "y": "", "text": "hunter2"])
        sent = await operating.cloudBrowserInput(turn: "other", kind: "take")
        XCTAssertFalse(sent)
        XCTAssertEqual(CloudBrowserFixtureProtocol.actions().count, 2)
    }
    func testCloudBrowserCardRendersLivePictureAndOwnerControls() async throws {
        CloudBrowserFixtureProtocol.reset()
        let model = browserModel(ownerStep: "\u{8bf7}登\u{5f55}，完成\u{540e}交\u{8fd8}\u{7f51}\u{9875}"); defer { model.shutdown() }
        var receipt = outboundReceipt().dictionary
        receipt["target"] = .string("https://table.example.com/book")
        receipt["payload"] = .object(["operation": .string("owner_browser_step"), "url": .string("https://table.example.com/book"), "request": .string("\u{8bf7}登\u{5f55}，完成\u{540e}交\u{8fd8}\u{7f51}\u{9875}")])
        let review = try XCTUnwrap(OutboundPrivacyReview(.object(receipt)))
        for size in [CGSize(width: 390, height: 1500), CGSize(width: 1024, height: 1500)] {
            let window = UIWindow(frame: CGRect(origin: .zero, size: size))
            let host = UIHostingController(rootView: VStack(spacing: 16) {
                CloudBrowserLiveCard(model: model, turn: model.turns[0], language: "zh-Hant")
                OutboundPrivacyCard(model: model, turn: model.turns[0], review: review)
            }.padding(16))
            window.rootViewController = host; window.makeKeyAndVisible()
            host.view.frame = window.bounds; host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(900))
            let format = UIGraphicsImageRendererFormat(); format.scale = 2
            let image = UIGraphicsImageRenderer(size: size, format: format).image { _ in host.view.drawHierarchy(in: window.bounds, afterScreenUpdates: true) }
            let shot = XCTAttachment(image: image); shot.name = "cloud-browser-\(Int(size.width))"; shot.lifetime = .keepAlways; add(shot)
        }
        XCTAssertTrue(CloudBrowserFixtureProtocol.actions().allSatisfy { $0 == "cloud_browser_view" })
        XCTAssertGreaterThan(CloudBrowserFixtureProtocol.actions().count, 1)
    }
    func testOutboundConfirmationRejectsStaleTurnBeforeNetwork() async throws {
        let model=HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString));let review=try XCTUnwrap(OutboundPrivacyReview(outboundReceipt()))
        let result=await model.resolvePrivacy("privacy_confirm",turn:.object(["id":.string("missing")]),review:review)
        XCTAssertFalse(result)
    }
    func testTaskExecutionDetailRendersPhoneAndTabletFromVerifiedProjection() async throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        defer { model.shutdown() }
        let ideaID = UUID()
        let events: [NodeJSON] = [
            .object(["id":.string("1"),"at":.number(100),"operation":.string("task"),"state":.string("started")]),
            .object(["id":.string("2"),"at":.number(101),"operation":.string("read"),"state":.string("succeeded"),"count":.number(50)]),
            .object(["id":.string("3"),"at":.number(102),"operation":.string("detail"),"state":.string("succeeded"),"count":.number(1)]),
            .object(["id":.string("4"),"at":.number(103),"operation":.string("summary"),"state":.string("succeeded")])]
        let idea = HomeIdea(id: ideaID, text: "Check mail", created: Date(), goal: HomeIdeaGoal(id: UUID(), title: "Check new Gmail messages", status: "completed", executionEvents: events))
        model.ideas = [idea]
        model.ai = .object(["turns":.array([.object(["id":.string("fixture"),"connection_task":.object([
            "goal":.string(ideaID.uuidString.lowercased()),"state":.string("completed"),
            "summary":.string("已檢查本次 50 封未讀郵件。\n\n需要處理：一封專案郵件要求確認交付時間，已查閱正文核實。\n\n其餘主要是例行通知。更早的郵件未包含在本次檢查範圍內。")])])])])
        for size in [CGSize(width: 390, height: 844), CGSize(width: 1024, height: 768)] {
            let window = UIWindow(frame: CGRect(origin: .zero, size: size))
            let host = UIHostingController(rootView: GoalExecutionDetail(model: model, idea: idea, refreshOnOpen: false))
            window.rootViewController = host; window.makeKeyAndVisible()
            host.view.frame = window.bounds; host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(200))
            let format = UIGraphicsImageRendererFormat(); format.scale = 1
            let image = UIGraphicsImageRenderer(size: size, format: format).image { _ in
                host.view.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            window.isHidden = true; window.rootViewController = nil
            XCTAssertEqual(image.size, size)
            let attachment = XCTAttachment(image: image)
            attachment.name = "task-detail-\(Int(size.width))"
            attachment.lifetime = .keepAlways
            add(attachment)
        }
    }

    func testGoalActionsRejectStalePlanAndUnfinishedCompletionWithoutPosting() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        let goal = HomeIdeaGoal(id: UUID(), title: "Review", milestones: [HomeGoalMilestone(id: UUID(), title: "Read", completed: false)], status: "active")
        let original = HomeIdea(id: UUID(), text: "Review", created: Date(), revision: "old", goal: goal)
        var latest = original; latest.revision = "new"
        model.ideas = [latest]; model.ideasReady = true
        do { try await model.setGoalState(original, status: "paused"); XCTFail("Stale plan") } catch {}
        do { try await model.setGoalState(latest, status: "completed"); XCTFail("Unfinished goal") } catch {}
        do { try await model.readGoalResult("foreign"); XCTFail("Foreign result") } catch {}
        XCTAssertTrue(recorder.snapshot().isEmpty)
        model.shutdown()
        do { try await model.setGoalState(latest, status: "paused"); XCTFail("Signed out") } catch {}
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }

    func testGoalOperationAndDependencySurvivePersistedProjection() throws {
        let value = try json(#"{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Read","created":1,"stage":"converted","revision":"r","goal":{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","title":"Read","status":"active","milestones":[{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Read mail","completed":false,"owner":"ai","depends_on":[],"operation":{"name":"gmail.read","arguments":{},"acceptance":"read_ready"}}]}}"#)
        let idea = try XCTUnwrap(HomeIdea.decode(value))
        let saved = try JSONDecoder().decode(HomeIdea.self, from: JSONEncoder().encode(idea))
        XCTAssertEqual(saved.goal?.steps.first?.operation?["name"].text, "gmail.read")
        XCTAssertEqual(saved.goal?.steps.first?.dependencies, [])
    }

    func testManualGoalStepRejectsUnfinishedDependenciesAndAIResult() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        defer { model.shutdown() }
        let first = HomeGoalMilestone(id: UUID(), title: "Read mail", completed: false, owner: "ai")
        let second = HomeGoalMilestone(id: UUID(), title: "Review", completed: false, owner: "user", dependencies: [first.id])
        let goal = HomeIdeaGoal(id: UUID(), title: "Review", milestones: [first, second], status: "active")
        let idea = HomeIdea(id: UUID(), text: "Review", created: Date(), revision: "r", goal: goal)
        model.ideas = [idea]; model.ideasReady = true
        do { try await model.confirmManualGoalStep(idea, step: first); XCTFail("AI evidence cannot be bypassed") } catch {}
        do { try await model.confirmManualGoalStep(idea, step: second); XCTFail("Dependency incomplete") } catch {}
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }

    func testGoalActionCardsRenderInFourLanguages() throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        defer { model.shutdown() }
        let prior = UserDefaults.standard.object(forKey: "guduu.auth.language")
        defer { UserDefaults.standard.set(prior, forKey: "guduu.auth.language") }
        let step = HomeGoalMilestone(id: UUID(), title: "Review the draft", completed: false, criteria: "Check the recipient and content", owner: "user", dependencies: [])
        let idea = HomeIdea(id: UUID(), text: "Review", created: Date(), revision: "r", goal: HomeIdeaGoal(id: UUID(), title: "Review", milestones: [step], status: "active"))
        model.ideas = [idea]; model.ideasReady = true
        for language in ["zh-Hant", "en", "ja", "ko"] {
            UserDefaults.standard.set(language, forKey: "guduu.auth.language")
            let renderer = ImageRenderer(content: GoalActionControls(model: model, idea: idea).frame(width: 330).padding(20).background(TerminalTheme.panel))
            renderer.scale = 2
            let image = try XCTUnwrap(renderer.uiImage)
            XCTAssertGreaterThan(image.size.height, 100)
            let attachment = XCTAttachment(image: image); attachment.name = "goal-controls-\(language)"; attachment.lifetime = .keepAlways; add(attachment)
        }
    }

    func testGoalScheduleRejectsStaleSettingsBeforeNetwork() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        defer { model.shutdown() }
        model.ai = try json(#"{"goal_schedule":{"revision":"current","timezone":"UTC"}}"#)
        do {
            try await model.saveGoalSchedule(revision: "old", settings: ["timezone": .string("UTC"), "hour": .number(9), "enabled": .bool(true), "quiet_start": .number(22), "quiet_end": .number(8)])
            XCTFail("Stale settings must not overwrite current settings")
        } catch {}
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }

    func testConnectionTaskCardRendersRecoveryAndPartialResults() throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        let prior = UserDefaults.standard.object(forKey: "guduu.auth.language")
        defer { UserDefaults.standard.set(prior, forKey: "guduu.auth.language") }
        let samples = [
            #"{"goal":"fixture","state":"waiting_authorization","status":"blocked","configured":true,"steps":[{"completed":false},{"completed":false},{"completed":false}]}"#,
            #"{"goal":"fixture","state":"waiting_authorization","configured":true,"readable":true}"#,
            #"{"goal":"fixture","state":"review_required","status":"blocked","steps":[{"completed":true},{"completed":true},{"completed":true},{"completed":false,"title":"Review remaining mail"}],"result":{"status":"ready","partial":true,"items":[{"subject":"Project update","from":"sender@example.invalid","snippet":"The draft is ready for review."}]}}"#
        ]
        for language in ["zh-Hant", "en", "ja", "ko"] {
            UserDefaults.standard.set(language, forKey: "guduu.auth.language")
            for (index, sample) in samples.enumerated() {
                let card = ConnectionTaskCard(model: model, task: try json(sample))
                    .frame(width: 350).padding(20).background(TerminalTheme.background)
                let renderer = ImageRenderer(content: card)
                renderer.scale = 2
                let image = try XCTUnwrap(renderer.uiImage)
                XCTAssertEqual(image.size.width, 390)
                XCTAssertGreaterThanOrEqual(image.size.height, 44 + 40)
                let attachment = XCTAttachment(image: image)
                attachment.name = "connection-task-\(language)-\(index)"
                attachment.lifetime = .keepAlways
                add(attachment)
            }
        }
    }
    func testProgressPollingContinuesAfterOutboxAcknowledgement() throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        model.ai = try json(#"{"thread":"t","revision":"r","turns":[{"id":"a","status":"pending"}]}"#)
        XCTAssertTrue(model.pending.isEmpty)
        model.busy = true
        XCTAssertTrue(model.hasActiveAIWork)
        model.ai = try json(#"{"thread":"t","revision":"r","turns":[{"id":"a","status":"succeeded","connection_task":{"state":"reading"}}]}"#)
        XCTAssertTrue(model.hasActiveAIWork)
        model.ai = try json(#"{"thread":"t","revision":"r","turns":[{"id":"a","status":"succeeded","connection_task":{"state":"completed"}}]}"#)
        XCTAssertFalse(model.hasActiveAIWork)
    }
    func testConnectionTaskResumeRejectsDifferentThreadBeforeRequest() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        model.ai = try json(#"{"thread":"new","revision":"r","turns":[]}"#)
        let task = try json(#"{"thread":"old","goal":"g","source_turn":"a"}"#)
        do { try await model.resumeConnectionTask(task); XCTFail("Stale task must not be resumed") }
        catch { XCTAssertTrue(recorder.snapshot().isEmpty) }
    }
    func testFeedForwardPreservesDraftAndDoesNotDispatchAI() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync()
        let story = try json(#"{"title":"Article","source":"News","url":"https://example.com/story"}"#)
        model.drafts["!room:test"] = "Unsent draft"
        let sent = await model.forwardFeed(story, to: "!room:test")
        XCTAssertTrue(sent)
        XCTAssertEqual(model.drafts["!room:test"], "Unsent draft")
        XCTAssertNil(model.pending["!room:test"])
        let requests = recorder.snapshot()
        XCTAssertEqual(requests.filter { $0.url!.path.contains("/send/m.room.message/") }.count, 1)
        XCTAssertFalse(requests.contains { $0.url!.path.hasSuffix("/channel-ai") })
        XCTAssertFalse(requests.contains { $0.url!.path.hasSuffix("/chat") && $0.httpMethod == "POST" })
    }
    func testFeedForwardUnknownDeliveryKeepsSameTransactionAndBlocksDuplicate() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync()
        let story = try json(#"{"title":"Article","url":"https://example.com/story"}"#)
        recorder.loseNextMessage()
        let first = await model.forwardFeed(story, to: "!room:test")
        XCTAssertFalse(first)
        let pending = try XCTUnwrap(model.pending["!room:test"])
        XCTAssertEqual(pending.forwardedFeed, true)
        let duplicate = await model.forwardFeed(story, to: "!room:test")
        XCTAssertFalse(duplicate)
        XCTAssertEqual(recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }.count, 1)
        model.openRoom("!room:test")
        await model.retryRoom()
        let sends = recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }
        XCTAssertEqual(sends.count, 2)
        XCTAssertEqual(sends.first?.url, sends.last?.url)
    }
    func testFeedForwardRechecksDirectPrivacyBeforeWriting() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        var room = HomeRoom(id:"!direct:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]}}"#))
        model.rooms[room.id] = room
        model.directPermissions[room.id] = true // Stale cached permission must not authorize a write.
        let story = try json(#"{"title":"Article","url":"https://example.com/story"}"#)
        let sent = await model.forwardFeed(story, to: room.id)
        XCTAssertFalse(sent)
        XCTAssertNil(model.pending[room.id])
        XCTAssertTrue(recorder.snapshot().contains { $0.url!.path == "/_synapse/client/guduu-direct-privacy" })
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "PUT" })
    }
    func testFeedForwardRejectsUnsafeURLAndUnavailableRoom() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync(); recorder.clear()
        let unsafe = try json(#"{"title":"Article","url":"javascript:alert(1)"}"#)
        let rejected = await model.forwardFeed(unsafe, to: "!room:test")
        XCTAssertFalse(rejected)
        let story = try json(#"{"title":"Article","url":"https://example.com/story"}"#)
        let missing = await model.forwardFeed(story, to: "!missing:test")
        XCTAssertFalse(missing)
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testWorkspaceCreationUsesPrivateSpaceAndRejectsDuplicateName() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let id = await model.createWorkspace("Design",badgeSymbol:"paintbrush",badgeText:"設計")
        XCTAssertEqual(id, "!created0:test")
        XCTAssertEqual(model.joinedWorkspaces.count, 1)
        let content = try XCTUnwrap(recorder.created().first?["creation_content"] as? [String:Any])
        XCTAssertEqual(content["type"] as? String, "m.space")
        XCTAssertEqual(content["co.guduu.kind"] as? String, "organization")
        let states = try XCTUnwrap(recorder.created().first?["initial_state"] as? [[String:Any]])
        let badge = try XCTUnwrap(states.first { $0["type"] as? String == "co.guduu.workspace.badge" }?["content"] as? [String:Any])
        XCTAssertEqual(badge["symbol"] as? String, "paintbrush")
        XCTAssertEqual(badge["text"] as? String, "設計")
        XCTAssertTrue(states.contains { $0["type"] as? String == "m.room.history_visibility" })
        XCTAssertNil(model.selectedRoom)
        let duplicate = await model.createWorkspace("design")
        XCTAssertNil(duplicate)
        XCTAssertEqual(recorder.created().count, 1)
    }
    private func editableWorkspace(power:Int = 100) throws -> HomeRoom {
        let events: [[String:Any]] = [
            ["type":"m.room.create","state_key":"","content":["type":"m.space","co.guduu.kind":"organization"]],
            ["type":"m.room.member","state_key":"@me:test","content":["membership":"join"]],
            ["type":"m.room.power_levels","state_key":"","content":["users":["@me:test":power],"state_default":50]],
            ["type":"m.room.name","state_key":"","content":["name":"Before"]],
            ["type":"m.room.avatar","state_key":"","content":["url":"mxc://test/original"]],
            ["type":"co.guduu.workspace.badge","state_key":"","content":["symbol":"paintbrush","text":""]]
        ]
        recorder.setWorkspaceState(events)
        var room = HomeRoom(id:"!editable:test")
        let node = try JSONDecoder().decode(NodeJSON.self,from:JSONSerialization.data(withJSONObject:events))
        room.merge(.object(["state":.object(["events":node])]))
        return room
    }
    func testWorkspaceRenamePreservesImageAndIconChangeClearsImage() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let room = try editableWorkspace(); model.rooms[room.id] = room
        let renamed = await model.updateWorkspace(room.id,title:"After",badgeSymbol:"paintbrush",badgeText:"",badgeImage:nil,keepImage:true,expected:room)
        XCTAssertTrue(renamed)
        XCTAssertEqual(model.rooms[room.id]?.content("m.room.avatar")["url"].text,"mxc://test/original")
        let updated = try XCTUnwrap(model.rooms[room.id])
        let icon = await model.updateWorkspace(room.id,title:"After",badgeSymbol:"briefcase",badgeText:"",badgeImage:nil,keepImage:false,expected:updated)
        XCTAssertTrue(icon)
        XCTAssertEqual(model.rooms[room.id]?.content("m.room.avatar"),.object([:]))
        XCTAssertEqual(model.rooms[room.id]?.content("co.guduu.workspace.badge")["symbol"].text,"briefcase")
    }
    func testWorkspaceEditRejectsStaleAndUnauthorizedWrites() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let room = try editableWorkspace()
        recorder.editWorkspaceState("m.room.name",["name":"Remote edit"])
        let stale = await model.updateWorkspace(room.id,title:"After",badgeSymbol:"paintbrush",badgeText:"",badgeImage:nil,keepImage:true,expected:room)
        XCTAssertFalse(stale)
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "PUT" })
        recorder.clear()
        let member = try editableWorkspace(power:0)
        let denied = await model.updateWorkspace(member.id,title:"After",badgeSymbol:"paintbrush",badgeText:"",badgeImage:nil,keepImage:true,expected:member)
        XCTAssertFalse(denied)
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "PUT" })
    }
    func testEncryptedHistoryCacheRestoresDisplayAndIsolatesAccounts() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CredentialStore(service: UUID().uuidString)
        let device = UUID().uuidString
        let model = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        model.ai = try json(#"{"thread":"cached","can_send":true,"turns":[{"id":"first","text":"private-cache-marker","reply":"cached reply","status":"succeeded"}]}"#)
        model.markAIHistoryVisible()
        model.cacheTask(.object(["note": .string("private-task-cache")]), room: "!cache:test", source: "original")
        model.saveHistoryCache()
        // Multiple writes in one burst must preserve the newest snapshot on flush.
        model.ai = try json(#"{"thread":"cached","can_send":true,"turns":[{"id":"latest","text":"private-cache-marker","reply":"latest cached reply","status":"succeeded"}]}"#)
        model.saveHistoryCache()
        await model.flushHistoryCache()
        let restored = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        XCTAssertEqual(restored.turns, model.turns)
        XCTAssertEqual(restored.cachedTask(room: "!cache:test", source: "original"), model.cachedTask(room: "!cache:test", source: "original"))
        XCTAssertTrue(restored.restoringCachedAI)
        restored.writeDraft("Do not authorize a write from cached capabilities")
        XCTAssertFalse(restored.canSend)
        XCTAssertFalse(restored.canAttach)
        let file = try XCTUnwrap(FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil).first)
        XCTAssertNil(try Data(contentsOf: file).range(of: Data("private-cache-marker".utf8)))
        let other = HomeModel(userID: "@other:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        XCTAssertTrue(other.turns.isEmpty)
        let otherDevice = HomeModel(userID: "@me:test", deviceID: "OTHER", api: api(), store: store, historyDirectory: directory)
        XCTAssertTrue(otherDevice.turns.isEmpty)
        try Data("corrupt cache".utf8).write(to: file)
        let corrupt = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        XCTAssertTrue(corrupt.turns.isEmpty)
        XCTAssertNil(corrupt.error)
    }

    func testCachedMatrixHistoryResumesItsSyncCursor() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CredentialStore(service: UUID().uuidString)
        let device = UUID().uuidString
        let model = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        await model.sync()
        await model.flushHistoryCache()
        let restored = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, historyDirectory: directory)
        XCTAssertNotNil(restored.rooms["!room:test"])
        XCTAssertTrue(restored.restoringCachedRooms)
        recorder.clear()
        await restored.sync()
        XCTAssertFalse(restored.restoringCachedRooms)
        let request = try XCTUnwrap(recorder.snapshot().first { $0.url?.path.hasSuffix("/sync") == true })
        XCTAssertEqual(URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "since" }?.value, "cursor-1")
    }

    func testMembershipRailMatchesDesktopTierAndExpiryRules() throws {
        let data = try json(#"{"subscription":{"status":"active","plan":"starter","ends_at":2000000000},"unified_usage":true,"membership":{"available":25,"used":60,"held":15,"limit":100,"resetDate":"2030-01-01 00:00 UTC"}}"#)
        let current = HomeMembershipRailSnapshot(data, now: Date(timeIntervalSince1970: 1800000000))
        XCTAssertEqual(current.tier, "PRO")
        XCTAssertEqual(current.remainingFraction, 0.25)
        XCTAssertEqual(current.usedFraction, 0.60)
        let stale = HomeMembershipRailSnapshot(data, now: Date(timeIntervalSince1970: 1950000000))
        XCTAssertEqual(stale.tier, "PRO")
        XCTAssertEqual(stale.remainingFraction, 0)
        XCTAssertNil(stale.usedFraction)
        XCTAssertNil(HomeMembershipRailSnapshot(.null).usedFraction)
        XCTAssertEqual(HomeMembershipRailSnapshot(.null).tier, "")
        XCTAssertEqual(HomeMembershipRailSnapshot(data, now: Date(timeIntervalSince1970: 2100000000)).tier, "")
    }

    func testUnreadEntryUsesReadMarkerAndOlderPagesPrepend() throws {
        var room = HomeRoom(id: "!unread:test")
        room.merge(try json(#"{"timeline":{"events":[{"event_id":"$read","type":"m.room.message","sender":"@peer:test","content":{"body":"seen"}},{"event_id":"$own","type":"m.room.message","sender":"@me:test","content":{"body":"mine"}},{"event_id":"$new","type":"m.room.message","sender":"@peer:test","content":{"body":"unread"}}]},"account_data":{"events":[{"type":"m.fully_read","content":{"event_id":"$read"}}]}}"#))
        XCTAssertEqual(room.firstUnreadMessage(me: "@me:test"), "$new")
        room.append([try json(#"{"event_id":"$older","type":"m.room.message","sender":"@peer:test","content":{"body":"older"}}"#)], older: true)
        XCTAssertEqual(room.messages().map(\.eventID), ["$older", "$read", "$own", "$new"])
        XCTAssertEqual(room.firstUnreadMessage(me: "@me:test"), "$new")
        room.readEvents["@me:test"] = "$new"
        XCTAssertNil(room.firstUnreadMessage(me: "@me:test"))
    }

    func testPrivacyPayloadWrapsLongStringsWithoutLosingContent() async throws {
        let payload = "{\"messages\":[{\"content\":\"" + String(repeating: "\u{9a8c}收privacy", count: 8_000) + "END-MARKER\"}]}"
        for width in [320.0, 820.0] {
            let window = UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: 300))
            let host = UIHostingController(rootView: PrivacyPayloadView(payload: payload).frame(height: 200))
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer { window.isHidden = true; window.rootViewController = nil }
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(150))
            func textView(in view: UIView) -> UITextView? {
                if let text = view as? UITextView { return text }
                return view.subviews.compactMap { textView(in: $0) }.first
            }
            let text = try XCTUnwrap(textView(in: host.view))
            text.layoutIfNeeded()
            XCTAssertEqual(text.text, payload)
            XCTAssertFalse(text.isEditable)
            XCTAssertTrue(text.isSelectable)
            XCTAssertGreaterThan(text.bounds.width, 0)
            XCTAssertLessThanOrEqual(text.contentSize.width, text.bounds.width + 1)
            XCTAssertGreaterThan(text.contentSize.height, text.bounds.height)
            text.scrollRangeToVisible(NSRange(location: (payload as NSString).length - 1, length: 1))
            try await Task.sleep(for: .milliseconds(350))
            XCTAssertGreaterThan(text.contentOffset.y, 0)
            let end = text.caretRect(for: text.endOfDocument)
            XCTAssertTrue(text.bounds.insetBy(dx: -1, dy: -20).intersects(end))
        }
    }

    func testHistorySyncIndicatorDoesNotResizeMessages() async throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString,
                              api: api(), store: CredentialStore(service: UUID().uuidString))
        model.ai = try json(#"{"thread":"layout-fixture","can_send":true,"turns":[{"id":"one","text":"Hello","reply":"Stable history","status":"succeeded"}]}"#)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 820, height: 900))
        let host = UIHostingController(rootView: LiveConversationPane(model: model))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        func scrollView(in view: UIView) -> UIScrollView? {
            if let scroll = view as? UIScrollView { return scroll }
            return view.subviews.compactMap { scrollView(in: $0) }.first
        }
        host.view.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(250))
        let scroll = try XCTUnwrap(scrollView(in: host.view))
        let originalHeight = scroll.contentSize.height
        let originalOffset = scroll.contentOffset.y
        XCTAssertGreaterThan(originalHeight, 0)
        for loading in [true, false, true, false] {
            model.loading = loading
            try await Task.sleep(for: .milliseconds(200))
            host.view.layoutIfNeeded()
            XCTAssertEqual(scroll.contentSize.height, originalHeight, accuracy: 1)
            XCTAssertEqual(scroll.contentOffset.y, originalOffset, accuracy: 1)
        }
    }

    private func sourceTestWindow(frame: CGRect) throws -> UIWindow {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first(where: { $0.activationState == .foregroundActive }) ?? scenes.first)
        let window = UIWindow(windowScene: scene)
        window.frame = frame
        return window
    }

    private func waitForSourceReveal(_ model: HomeModel, host: UIViewController) async throws {
        // XCTest windows do not have a regular display cadence on every simulator.
        // Await the view's geometry acknowledgement rather than assuming a fixed
        // sleep means ScrollViewReader has applied its requested position.
        let deadline = ContinuousClock.now.advanced(by: .seconds(3))
        while model.revealedTurn != nil && ContinuousClock.now < deadline {
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(20))
        }
        host.view.layoutIfNeeded()
        XCTAssertNil(model.revealedTurn, "Source navigation must acknowledge a visible target")
    }

    func testConversationReadPositionOnlyChangesAtVisibilityOrMessageBoundaries() {
        let target = ConversationReadPosition(destination: "!room", room: "!room", latestID: "$one")
        var changes = [ConversationReadPosition?]()
        var previous: ConversationReadPosition?
        for y in Array(1...800) + Array((1...800).reversed()) {
            let current = target.visible(bottom: CGFloat(y), height: 600, tracking: true)
            if current != previous { changes.append(current) }
            previous = current
        }
        XCTAssertEqual(changes, [target, nil, target])
        XCTAssertEqual(target.visible(bottom: 601, height: 600, tracking: true), target)
        XCTAssertNil(target.visible(bottom: 601.01, height: 600, tracking: true))
        XCTAssertNil(target.visible(bottom: 200, height: 600, tracking: false))
        XCTAssertNil(target.visible(bottom: 1, height: 0, tracking: true))
        for y in [CGFloat.zero, -1, .infinity, .nan] {
            XCTAssertNil(target.visible(bottom: y, height: 600, tracking: true))
        }
        let next = ConversationReadPosition(destination: "!room", room: "!room", latestID: "$two")
        XCTAssertNotEqual(target.visible(bottom: 500, height: 600, tracking: true),
                          next.visible(bottom: 500, height: 600, tracking: true))
        let ai = ConversationReadPosition(destination: "ai:a", room: nil, latestID: "turn")
        XCTAssertNotEqual(ai, ConversationReadPosition(destination: "ai:b", room: nil, latestID: "turn"))
        XCTAssertNotEqual(ai, ConversationReadPosition(destination: "ai:a", room: nil, latestID: "next"))
    }

    func testHistoryScrollUpdatesQuickMenuExclusions() async throws {
        let model = home()
        let turns: [NodeJSON] = (0..<30).map { i in
            .object(["id": .string("row-\(i)"), "text": .string("Question \(i)"),
                     "reply": .string(String(repeating: "History content. ", count: 20)), "status": .string("succeeded")])
        }
        model.ai = .object(["thread": .string("history"), "can_send": .bool(true), "turns": .array(turns)])
        let window = try sourceTestWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        let host = UIHostingController(rootView: HomePreviewView(model: model))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }

        func find<T: UIView>(_ view: UIView, matching: (T) -> Bool) -> T? {
            if let candidate = view as? T, matching(candidate) { return candidate }
            for child in view.subviews {
                if let match = find(child, matching: matching) { return match }
            }
            return nil
        }
        // Initial bottom anchoring and lazy row measurement can still move the
        // viewport after its first nonzero offset. Compare settled positions.
        let deadline = ContinuousClock.now.advanced(by: .seconds(6))
        var priorFrames = [CGRect]()
        var priorOffset: CGFloat = 0
        while ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(100))
            host.view.layoutIfNeeded()
            guard let scroll: UIScrollView = find(host.view, matching: { $0.contentOffset.y > 500 }),
                  let observer: BlankAreaLongPress.ObserverView = find(host.view, matching: { !$0.exclusions.isEmpty })
            else { continue }
            let frames = observer.exclusions
            let offset = scroll.contentOffset.y
            if offset == priorOffset && frames == priorFrames {
                scroll.setContentOffset(CGPoint(x: 0, y: offset - 120), animated: false)
            } else if abs(priorOffset - offset - 120) < 2 {
                // A change to an unrelated control must not count as a moving bubble.
                if frames.contains(where: { current in
                    priorFrames.contains { old in
                        old.size == current.size && old.minX == current.minX &&
                            abs(current.minY - old.minY - 120) < 2
                    }
                }) { return }
            }
            priorFrames = frames
            priorOffset = offset
        }
        XCTFail("No message exclusion tracked the 120 pt scroll (offset \(priorOffset), \(priorFrames.count) exclusions)")
    }

    func testReadingOlderMessagesSurvivesBackgroundContentGrowth() async throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString,
                              api: api(), store: CredentialStore(service: UUID().uuidString))
        let turns: [NodeJSON] = (0..<30).map { i in
            .object(["id": .string("turn-\(i)"), "text": .string("Question \(i)"),
                     "reply": .string(String(repeating: "History content. ", count: 20)), "status": .string("succeeded")])
        }
        model.ai = .object(["thread": .string("long-history"), "can_send": .bool(true), "turns": .array(turns)])
        let window = try sourceTestWindow(frame: CGRect(x: 0, y: 0, width: 1180, height: 820))
        struct DestinationPane: View {
            let model: HomeModel
            var body: some View { LiveConversationPane(model: model).id(model.destination) }
        }
        let host = UIHostingController(rootView: DestinationPane(model: model))
        window.rootViewController = host; window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        func findScroll(_ view: UIView) -> UIScrollView? {
            if let scroll = view as? UIScrollView { return scroll }
            return view.subviews.compactMap { findScroll($0) }.first
        }
        host.view.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(300))
        let scroll = try XCTUnwrap(findScroll(host.view))
        model.revealedTurn = "turn-10"
        try await waitForSourceReveal(model, host: host)
        let readingOffset = scroll.contentOffset.y
        XCTAssertGreaterThan(readingOffset, 100)
        XCTAssertLessThan(readingOffset, scroll.contentSize.height - scroll.bounds.height - 100)
        for index in 0..<4 {
            var value = model.ai.dictionary
            value["revision"] = .string("poll-\(index)")
            value["turns"] = .array(turns + [.object(["id": .string("new"), "text": .string("New message"), "reply": .string(String(repeating: "New content. ", count: 30 + index * 20)), "status": .string("succeeded")])])
            model.ai = .object(value)
            try await Task.sleep(for: .milliseconds(200))
            host.view.layoutIfNeeded()
            XCTAssertEqual(scroll.contentOffset.y, readingOffset, accuracy: 2)
        }
        // Switching from a short answer to its long source loads the destination
        // while its messages and initial scroll position are still being laid out.
        model.ai = .object(["thread": .string("answer"), "turns": .array([turns[0]])])
        try await Task.sleep(for: .milliseconds(250))
        model.ai = .object(["thread": .string("source"), "turns": .array([])])
        model.revealedTurn = "turn-10"
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(model.revealedTurn, "turn-10", "Keep the requested source until the message is loaded")
        model.ai = .object(["thread": .string("source"), "turns": .array(turns)])
        try await waitForSourceReveal(model, host: host)
        let sourceScroll = try XCTUnwrap(findScroll(host.view))
        XCTAssertEqual(sourceScroll.contentOffset.y, readingOffset, accuracy: 2)

    }

    func testNewestRowsStayOutOfTheLazyStackAndTheBoundaryMovesInSteps() {
        XCTAssertEqual([0, 1, 8, 15, 16, 23, 24, 41].map { ConversationRows<EmptyView>.lazyCount(total: $0, newest: 8) },
                       [0, 0, 0, 0, 8, 8, 16, 32])
        for total in 0...200 {
            let lazy = ConversationRows<EmptyView>.lazyCount(total: total, newest: 20)
            XCTAssertGreaterThanOrEqual(total - lazy, min(total, 20))
            XCTAssertLessThan(total - lazy, 40)
        }
    }

    /// Share of pixel rows between the header and the composer with something drawn in them.
    private func drawnShare(_ window: UIWindow) throws -> Double {
        let format = UIGraphicsImageRendererFormat(); format.scale = 1
        let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: false)
        }
        let cg = try XCTUnwrap(image.cgImage)
        let width = cg.width, height = cg.height
        var data = [UInt8](repeating: 0, count: width * height * 4)
        let context = try XCTUnwrap(CGContext(data: &data, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        context.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))
        let rows = 140..<(height - 260)
        let drawn = rows.filter { y in
            let values = stride(from: 20, to: width - 20, by: 2).map { Int(data[(y * width + $0) * 4 + 1]) }
            return values.max()! - values.min()! > 60
        }
        return Double(drawn.count) / Double(rows.count)
    }

    /// Opening a conversation could leave a blank page until the next message was sent: the lazy
    /// stack sat at the end of its estimated height with no row drawn there.
    func testOpeningConversationShowsItsNewestMessages() async throws {
        let lengths = [(156, 847), (2, 35), (393, 383), (7, 0), (7, 0), (8, 0), (8, 268), (8, 249), (4, 25), (12, 0), (12, 204), (12, 0),
                       (12, 35), (12, 499), (12, 837), (16, 616), (13, 711), (2, 72), (9, 716), (2, 0), (2, 18)]
        func words(_ count: Int) -> String {
            String(String(repeating: "Layout fixture text, no real content.\n\n- First\n- Second\n\n", count: count / 20 + 1).prefix(count * 2))
        }
        let turns: [NodeJSON] = lengths.enumerated().map { index, length in
            .object(["id": .string("turn-\(index)"), "text": .string(words(length.0)),
                     "reply": length.1 == 0 ? .null : .string(words(length.1)),
                     "status": .string(length.1 == 0 ? "stopped" : "succeeded")])
        }
        func snapshot(_ revision: String, _ turns: [NodeJSON]) -> NodeJSON {
            .object(["thread": .string("opening"), "revision": .string(revision), "can_send": .bool(true), "turns": .array(turns)])
        }
        func room(_ count: Int) -> HomeRoom {
            var room = HomeRoom(id: "!opening:test")
            func event(_ id: String, _ type: String, _ content: [String: NodeJSON], state: String? = nil) -> NodeJSON {
                var value: [String: NodeJSON] = ["event_id": .string(id), "type": .string(type), "sender": .string("@me:test"),
                                                 "origin_server_ts": .number(1_700_000_000_000), "content": .object(content)]
                if let state { value["state_key"] = .string(state) }
                return .object(value)
            }
            room.merge(.object([
                "state": .object(["events": .array([
                    event("$create", "m.room.create", ["co.guduu.kind": .string("channel")], state: ""),
                    event("$join", "m.room.member", ["membership": .string("join")], state: "@me:test")])]),
                "timeline": .object(["events": .array((0..<count).map {
                    event("$\($0)", "m.room.message", ["msgtype": .string("m.text"), "body": .string(words([4, 30, 220, 12, 600, 8, 90][$0 % 7]))])
                })])]))
            return room
        }
        for mode in ["saved copy, newer server history", "no saved copy", "server error, then history", "channel"] {
            let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString,
                                  api: api(), store: CredentialStore(service: UUID().uuidString))
            model.loading = true
            if mode.hasPrefix("saved") { model.ai = snapshot("saved", Array(turns.prefix(17))); model.restoringCachedAI = true }
            if mode == "channel" { model.rooms = ["!opening:test": room(5)]; model.selectedRoom = "!opening:test" }
            let window = try sourceTestWindow(frame: CGRect(x: 0, y: 0, width: 402, height: 874))
            let host = UIHostingController(rootView: HomePreviewView(model: model))
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer { window.isHidden = true; window.rootViewController = nil }
            try await Task.sleep(for: .milliseconds(150))
            if mode.hasPrefix("server error") {
                model.aiError = "The server is unavailable."; model.loading = false
                try await Task.sleep(for: .milliseconds(400))
            }
            if mode == "channel" { model.rooms = ["!opening:test": room(21)] }
            else { model.ai = snapshot("server", turns) }
            model.aiError = nil; model.restoringCachedAI = false; model.loading = false

            func history(_ view: UIView) -> UIScrollView? {
                ([view as? UIScrollView].compactMap { $0 }.filter { $0.bounds.height > 300 } + view.subviews.compactMap { history($0) })
                    .max { $0.contentSize.height < $1.contentSize.height }
            }
            // Let any late row measurement happen before judging the settled page.
            try await Task.sleep(for: .milliseconds(1200))
            var share = 0.0, below = CGFloat.infinity
            let deadline = ContinuousClock.now.advanced(by: .seconds(5))
            repeat {
                share = try drawnShare(window)
                if let scroll = history(host.view) {
                    below = scroll.contentSize.height + scroll.adjustedContentInset.bottom - scroll.bounds.height - scroll.contentOffset.y
                }
                if share > 0.2 && below <= 24 { break }
                try await Task.sleep(for: .milliseconds(100))
            } while ContinuousClock.now < deadline
            XCTAssertGreaterThan(share, 0.2, "Blank conversation: \(mode)")
            XCTAssertLessThanOrEqual(below, 24, "Newest message is off screen: \(mode)")
        }
    }

    func testHistoryCacheKeepsOldCopiesSeparatesAvatarsAndDegradesWhenFull() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CredentialStore(service: UUID().uuidString)
        let ai = try json(#"{"thread":"cached","turns":[{"id":"one","text":"hello","reply":"saved reply","status":"succeeded"}]}"#)
        func snapshot(scope: String, task: String = "note") -> HomeHistorySnapshot {
            HomeHistorySnapshot(savedAt: Date().addingTimeInterval(-40 * 24 * 3600), scope: scope, ai: ai, rooms: ["!room:test": HomeRoom(id: "!room:test")],
                                since: "cursor", selectedRoom: "!room:test", seenAI: [:], taskHistory: ["!room:test|latest": .string(task)])
        }
        // Weeks without new content must not empty the conversation on opening.
        let avatar = Data(repeating: 7, count: 4096)
        let cache = HomeHistoryCache(scope: "full", store: store, directory: directory)
        cache.save(snapshot(scope: "full"), avatars: ["!room:test|mxc://a": avatar])
        await cache.flush()
        let restored = try XCTUnwrap(HomeHistoryCache(scope: "full", store: store, directory: directory).load())
        XCTAssertEqual(restored.ai, ai)
        XCTAssertEqual(restored.since, "cursor")
        XCTAssertEqual(restored.avatarBytes, ["!room:test|mxc://a": avatar])
        XCTAssertNil(HomeHistoryCache(scope: "other", store: store, directory: directory).load())
        let files = try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
        XCTAssertEqual(files.count, 2)
        for file in files { XCTAssertNil(try Data(contentsOf: file).range(of: avatar.prefix(64))) }

        // Oversized avatars cannot stop the conversation from being saved.
        let images = HomeHistoryCache(scope: "images", store: store, directory: directory, limit: 2048)
        images.save(snapshot(scope: "images"), avatars: ["!room:test|mxc://a": avatar])
        await images.flush()
        let withoutImages = try XCTUnwrap(HomeHistoryCache(scope: "images", store: store, directory: directory, limit: 2048).load())
        XCTAssertEqual(withoutImages.ai, ai)
        XCTAssertEqual(withoutImages.rooms.count, 1)
        XCTAssertNil(withoutImages.avatarBytes)

        // Nor can other saved details: they go first, main AI history last.
        let full = HomeHistoryCache(scope: "tasks", store: store, directory: directory, limit: 2048)
        full.save(snapshot(scope: "tasks", task: String(repeating: "x", count: 4096)), avatars: [:])
        await full.flush()
        let withoutTasks = try XCTUnwrap(HomeHistoryCache(scope: "tasks", store: store, directory: directory, limit: 2048).load())
        XCTAssertEqual(withoutTasks.ai, ai)
        XCTAssertNil(withoutTasks.taskHistory)
        XCTAssertEqual(withoutTasks.since, "cursor")
        var crowded = snapshot(scope: "rooms")
        crowded.rooms["!room:test"]?.events = [.object(["body": .string(String(repeating: "y", count: 4096))])]
        let rooms = HomeHistoryCache(scope: "rooms", store: store, directory: directory, limit: 2048)
        rooms.save(crowded, avatars: [:])
        await rooms.flush()
        let withoutRooms = try XCTUnwrap(HomeHistoryCache(scope: "rooms", store: store, directory: directory, limit: 2048).load())
        XCTAssertEqual(withoutRooms.ai, ai)
        XCTAssertTrue(withoutRooms.rooms.isEmpty)
        XCTAssertEqual(withoutRooms.since, "", "Dropped rooms must sync in full, not from their old cursor")
        XCTAssertNil(withoutRooms.selectedRoom)
    }

    private func sentBody(_ request: URLRequest) throws -> NodeJSON {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 65536)
            while stream.hasBytesAvailable { let count = stream.read(&buffer, maxLength: buffer.count); if count <= 0 { break }; bytes.append(buffer, count: count) }
        }
        return try JSONDecoder().decode(NodeJSON.self, from: bytes)
    }
    private func chatModel(kind: String, directory: URL? = nil) throws -> HomeModel {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString), attachmentDirectory: directory)
        var room = HomeRoom(id: "!allowed:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"\#(kind)","co.guduu.direct.participants":["@me:test","@friend:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@friend:test","content":{"membership":"join"}}]}}"#))
        model.rooms[room.id] = room; model.selectedRoom = room.id; model.directPermissions[room.id] = true
        model.ai = .object(["thread": .string("t"), "revision": .string("r"), "can_send": .bool(true), "runtime": .object(["room_memory": .bool(true)])])
        return model
    }
    private func picture(_ side: CGFloat, noise: Bool = false) -> UIImage {
        let format = UIGraphicsImageRendererFormat(); format.scale = 1
        return UIGraphicsImageRenderer(size: CGSize(width: side, height: side / 2), format: format).image { context in
            UIColor.red.setFill(); context.fill(CGRect(x: 0, y: 0, width: side, height: side / 2))
            guard noise else { return }
            var generator = SystemRandomNumberGenerator()
            for x in stride(from: 0, to: side, by: 4) { for y in stride(from: 0, to: side / 2, by: 4) {
                UIColor(hue: .random(in: 0...1, using: &generator), saturation: 1, brightness: .random(in: 0...1, using: &generator), alpha: 1).setFill()
                context.fill(CGRect(x: x, y: y, width: 4, height: 4))
            } }
        }
    }
    private func aiCalls() -> [URLRequest] { recorder.snapshot().filter { $0.url!.path.hasPrefix("/personal-ai/") || $0.url!.path.contains("channel-ai") } }
    func testPrivateMessagesNeverContactAI() async throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"
        recorder.clear()
        model.writeDraft("@GuDuu hello"); XCTAssertTrue(model.canSend); await model.send()
        let spoken = await model.sendVoice(VoiceMessageDraft(data: Data([1, 2, 3]), duration: 2), text: "spoken words", destination: room)
        XCTAssertTrue(spoken)
        await model.refreshRoomMemories(room)
        try await Task.sleep(for: .milliseconds(400))
        let sends = recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }
        XCTAssertEqual(try sends.map { try sentBody($0)["msgtype"].text }, ["m.text", "m.audio"])
        XCTAssertTrue(aiCalls().isEmpty, aiCalls().map { $0.url!.path }.joined(separator: " "))
        // Control: a shared channel still asks for its own conversation memory.
        let channel = try chatModel(kind: "channel"); recorder.clear()
        channel.writeDraft("hello"); await channel.send()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertFalse(aiCalls().isEmpty)
    }
    private func addAvatars(_ model: HomeModel, state: String = "join") throws {
        model.rooms["!allowed:test"]!.merge(try json(#"{"state":{"events":[{"type":"m.room.member","state_key":"@friend:test","content":{"membership":"join","displayname":"Friend"}},{"type":"m.room.member","state_key":"@myai:test","content":{"membership":"\#(state)","displayname":"Nova"}},{"type":"m.room.member","state_key":"@friendai:test","content":{"membership":"\#(state)","displayname":"Echo（Friend的 AI 分身）"}}]}}"#))
    }
    func testPrivateChatOffersOnlyTheTwoAvatarsForAMention() throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"
        XCTAssertTrue(model.mentionCandidates(for: room).isEmpty)
        try addAvatars(model, state: "invite"); XCTAssertTrue(model.mentionCandidates(for: room).isEmpty)
        try addAvatars(model)
        model.channelDirectories[room] = [try json(#"{"owner":"@me:test","user_id":"@myai:test"}"#), try json(#"{"owner":"@friend:test","user_id":"@friendai:test"}"#)]
        let found = model.mentionCandidates(for: room)
        XCTAssertEqual(found.map(\.userID), ["@myai:test", "@friendai:test"])
        XCTAssertEqual(found.map(\.isAI), [true, true]); XCTAssertEqual(found.map(\.isOwnAI), [true, false])
        XCTAssertEqual(model.mentionCandidates(for: room, query: "Echo").map(\.userID), ["@friendai:test"])
        // With four members it is still a private chat with that one person.
        let chat = try XCTUnwrap(model.rooms[room])
        XCTAssertTrue(chat.direct); XCTAssertTrue(chat.sendsWithoutReview)
        XCTAssertEqual(chat.title(me: "@me:test"), "Friend"); XCTAssertEqual(chat.directPeer(me: "@me:test"), "@friend:test")
        XCTAssertEqual(["@me:test", "@friend:test", "@myai:test", "@friendai:test", ""].map { chat.isAvatar($0, me: "@me:test") }, [false, false, true, true, false])
        XCTAssertFalse(try XCTUnwrap(chatModel(kind: "channel").rooms[room]).isAvatar("@myai:test", me: "@me:test"))
    }
    func testOnlyAChosenAvatarIsMentionedInAPrivateChat() async throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"; try addAvatars(model)
        func sent() throws -> NodeJSON { try sentBody(XCTUnwrap(recorder.snapshot().last { $0.url!.path.contains("/send/m.room.message/") })) }
        recorder.clear(); model.writeDraft("@Echo hello"); await model.send()
        XCTAssertEqual(try sent()["m.mentions"], .null)
        let avatar = try XCTUnwrap(model.mentionCandidates(for: room, query: "Echo").first)
        recorder.clear(); model.selectMention(avatar, in: room); model.writeDraft("summarize"); await model.send()
        let content = try sent()
        XCTAssertEqual(content["m.mentions"], try json(#"{"user_ids":["@friendai:test"]}"#))
        XCTAssertEqual(ChannelMentionFormat.displayBody(content["body"].text), "@Echo（Friend的 AI 分身） summarize")
        XCTAssertNil(model.selectedMentions[room]); XCTAssertEqual(model.draft, "")
        // Exactly that avatar is asked, once, about the delivered message; no text travels with the request.
        for _ in 0..<60 where aiCalls().isEmpty { try await Task.sleep(for: .milliseconds(50)) }
        XCTAssertEqual(aiCalls().count, 1)
        let request = try sentBody(XCTUnwrap(aiCalls().first))
        XCTAssertEqual(Set(request.dictionary.keys), ["action", "revision", "room", "event", "avatar"])
        XCTAssertEqual(["action", "room", "avatar"].map { request[$0].text }, ["private_chat_answer", room, "@friendai:test"])
        XCTAssertFalse(request["event"].text.isEmpty)
        // The waiting row lasts only until the request has finished.
        for _ in 0..<60 where model.askedAvatars[room] != nil { try await Task.sleep(for: .milliseconds(50)) }
        XCTAssertNil(model.askedAvatars[room])
        // The next message is ordinary again.
        recorder.clear(); model.writeDraft("thanks"); await model.send()
        XCTAssertEqual(try sent()["m.mentions"], .null)
        try await Task.sleep(for: .milliseconds(300)); XCTAssertTrue(aiCalls().isEmpty)
    }
    func testAskingAnAvatarWaitsForTheAIDataNoticeButAnOrdinaryMessageDoesNot() async throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"; try addAvatars(model)
        var ai = model.ai.dictionary
        ai["ai_data_notice"] = .object(["policy_version": .string("guduu-ai-v1"), "accepted": .bool(false)]); model.ai = .object(ai)
        func sends() -> Int { recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }.count }
        recorder.clear(); model.writeDraft("hello"); await model.send()
        XCTAssertEqual(sends(), 1); XCTAssertNil(model.aiDataNotice)
        let avatar = try XCTUnwrap(model.mentionCandidates(for: room).first)
        model.selectMention(avatar, in: room); model.writeDraft("summarize"); await model.send()
        XCTAssertEqual(sends(), 1); XCTAssertEqual(model.aiDataNotice?.destination, room)
        XCTAssertEqual(model.draft, "summarize"); XCTAssertEqual(model.selectedMentions[room], avatar)
    }
    func testOpeningAPrivateChatAddsItsAvatarsOnceWithoutAnyMessage() async throws {
        let api = HomeAPI(protocolClasses: [AvatarFixtureProtocol.self], credentials: { self.session() }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api, store: CredentialStore(service: UUID().uuidString))
        let room = "!allowed:test"; var waiting = try XCTUnwrap(chatModel(kind: "direct.v1").rooms[room])
        waiting.state["m.room.member|@friend:test"] = try json(#"{"type":"m.room.member","state_key":"@friend:test","content":{"membership":"invite"}}"#)
        model.rooms[room] = waiting; recorder.clear()
        await model.connectPrivateChatAvatars(room)
        XCTAssertTrue(aiCalls().isEmpty, "Nobody is added before both people have joined")
        model.rooms[room] = try chatModel(kind: "direct.v1").rooms[room]; try addAvatars(model)
        await model.connectPrivateChatAvatars(room); await model.loadChannelDirectory(room)
        XCTAssertEqual(aiCalls().count, 1)
        XCTAssertEqual(try sentBody(XCTUnwrap(aiCalls().first)), try json(#"{"action":"personal_channel_ensure","revision":"","room":"!allowed:test"}"#))
        XCTAssertEqual(model.mentionCandidates(for: room).map(\.isOwnAI), [true, false])
        // Channels keep their own path.
        model.rooms["!other:test"] = try chatModel(kind: "personal").rooms[room]; recorder.clear()
        await model.connectPrivateChatAvatars("!other:test"); XCTAssertTrue(aiCalls().isEmpty)
    }
    func testMessagesShowEachSendersNewestEditInOnePass() throws {
        var room = HomeRoom(id: "!t:test")
        func message(_ id: String, _ sender: String, _ body: String, edits target: String? = nil, expires: Double? = nil) -> NodeJSON {
            var content: [String: NodeJSON] = ["msgtype": .string("m.text"), "body": .string(body)]
            if let target {
                content["m.relates_to"] = .object(["rel_type": .string("m.replace"), "event_id": .string(target)])
                content["m.new_content"] = .object(["msgtype": .string("m.text"), "body": .string(body)])
            }
            if let expires { content["org.matrix.self_destruct_after"] = .number(expires) }
            return .object(["type": .string("m.room.message"), "event_id": .string(id), "sender": .string(sender),
                            "origin_server_ts": .number(Double(id.dropFirst()) ?? 0), "content": .object(content)])
        }
        room.append([message("$1", "@me:test", "first"), message("$2", "@friend:test", "second"),
                     message("$3", "@me:test", "first, fixed", edits: "$1"), message("$4", "@me:test", "first, fixed again", edits: "$1"),
                     message("$5", "@friend:test", "not theirs to change", edits: "$1"),
                     message("$6", "@friend:test", "gone", edits: "$2", expires: 1),
                     message("$7", "@me:test", "")])
        XCTAssertEqual(room.messages().map { $0["content"]["body"].text }, ["first, fixed again", "second"])
        XCTAssertEqual(room.messages().map(\.eventID), ["$1", "$2"])
        XCTAssertEqual(room.latestMessageTime(), 2)
        XCTAssertNil(HomeRoom(id: "!empty:test").latestMessageTime())
        // A long chat stays cheap to redraw.
        var long = HomeRoom(id: "!long:test")
        long.append((0..<2000).map { message("$\($0)", $0 % 2 == 0 ? "@me:test" : "@friend:test", "line \($0)") })
        let start = Date(); XCTAssertEqual(long.messages().count, 2000)
        XCTAssertLessThan(Date().timeIntervalSince(start), 0.5)
    }
    func testAnAvatarShowsThatItIsAnsweringAndThenStops() throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"; try addAvatars(model)
        func typing(_ users: String) throws { model.rooms[room]!.merge(try json(#"{"ephemeral":{"events":[{"type":"m.typing","content":{"user_ids":[\#(users)]}}]}}"#)) }
        try typing(#""@friend:test","@friendai:test""#)
        let chat = try XCTUnwrap(model.rooms[room])
        XCTAssertEqual(chat.answeringAvatars(me: "@me:test"), ["Echo（Friend的 AI 分身）"])
        XCTAssertTrue(chat.answeringAvatars(me: "@me:test", now: Date().addingTimeInterval(120)).isEmpty)
        try typing(""); XCTAssertTrue(try XCTUnwrap(model.rooms[room]).answeringAvatars(me: "@me:test").isEmpty)
        // While this device waits on the avatar it asked, the waiting row shows even without the server's typing.
        let waiting = try XCTUnwrap(model.rooms[room])
        XCTAssertEqual(waiting.answeringAvatars(me: "@me:test", asked: ["@friendai:test"]), ["Echo（Friend的 AI 分身）"])
        XCTAssertTrue(waiting.answeringAvatars(me: "@me:test", asked: ["@me:test", "@friend:test"]).isEmpty, "Only an avatar can be answering")
        // Once its answer is the newest message the row goes, even while typing has not stopped yet.
        var answered = waiting
        answered.append([try json(#"{"type":"m.room.message","event_id":"$answer","sender":"@friendai:test","content":{"msgtype":"m.notice","body":"Hi"}}"#)])
        answered.merge(try json(#"{"ephemeral":{"events":[{"type":"m.typing","content":{"user_ids":["@friendai:test"]}}]}}"#))
        XCTAssertTrue(answered.answeringAvatars(me: "@me:test", asked: ["@friendai:test"]).isEmpty)
        answered.append([try json(#"{"type":"m.room.message","event_id":"$again","sender":"@me:test","content":{"msgtype":"m.text","body":"one more"}}"#)])
        XCTAssertEqual(answered.answeringAvatars(me: "@me:test", asked: ["@friendai:test"]), ["Echo（Friend的 AI 分身）"])
        for language in ["zh-Hant", "en", "ja", "ko"] {
            XCTAssertTrue(AuthCopy.format("%@ is answering…", language: language, "Echo").contains("Echo"))
            XCTAssertNotEqual(AuthCopy.text("Answering…", language: language), language == "en" ? "" : "Answering…")
        }
    }
    func testPrivateChatSendsPicturesAudioArchivesAndLargeFiles() async throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"
        let small = try XCTUnwrap(picture(40).pngData())
        let cases: [(String, Data, String)] = [("a.png", small, "m.image"), ("a.gif", small, "m.image"), ("a.mp3", Data([1]), "m.file"), ("a.m4a", Data([1]), "m.file"),
            ("a.aac", Data([1]), "m.file"), ("a.zip", Data([1]), "m.file"), ("a.pdf", Data(count: ComposerFile.roomLimit), "m.file")]
        for (name, data, type) in cases {
            recorder.clear()
            XCTAssertTrue(model.stageFiles([try ComposerFile(name: name, data: data, room: true)], thread: room), name)
            await model.send()
            let send = try XCTUnwrap(recorder.snapshot().first { $0.url!.path.contains("/send/m.room.message/") }, name)
            let body = try sentBody(send)
            XCTAssertEqual(body["msgtype"].text, type, name)
            XCTAssertEqual(body["info"]["size"].number, Double(data.count), name)
            XCTAssertNil(model.pending[room]); XCTAssertNil(model.error)
            if type == "m.image" { XCTAssertEqual(body["info"]["w"].number, 40); XCTAssertEqual(body["info"]["h"].number, 20) }
            XCTAssertEqual(body["info"]["thumbnail_url"], .null, name)
        }
        XCTAssertTrue(aiCalls().isEmpty)
        XCTAssertThrowsError(try ComposerFile(name: "a.pdf", data: Data(count: ComposerFile.roomLimit + 1), room: true)) { XCTAssertEqual(($0 as? NodeFailure)?.code, "ATTACHMENT_SIZE_ROOM") }
        XCTAssertThrowsError(try ComposerFile(name: "a.exe", data: Data([1]), room: true))
        // Main AI keeps its own formats and limit.
        XCTAssertThrowsError(try ComposerFile(name: "a.zip", data: Data([1])))
        model.selectedRoom = nil
        XCTAssertFalse(model.stageFiles([try ComposerFile(name: "a.pdf", data: Data(count: ComposerFile.limit + 1), room: true)], thread: "t"))
        XCTAssertEqual(model.attachmentError, "ATTACHMENT_SIZE")
        for language in ["zh-Hant", "en", "ja", "ko"] { XCTAssertTrue(AttachmentCopy.text("ATTACHMENT_SIZE_ROOM", language: language).contains("25 MB")) }
    }
    func testVideoAndLargePictureCarryASmallPreview() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".mp4")
        defer { try? FileManager.default.removeItem(at: url) }
        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: 320, AVVideoHeightKey: 640])
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
        writer.add(input); XCTAssertTrue(writer.startWriting()); writer.startSession(atSourceTime: .zero)
        for frame in 0..<10 {
            while !input.isReadyForMoreMediaData { try await Task.sleep(for: .milliseconds(5)) }
            var buffer: CVPixelBuffer?
            CVPixelBufferCreate(nil, 320, 640, kCVPixelFormatType_32BGRA, nil, &buffer)
            XCTAssertTrue(adaptor.append(try XCTUnwrap(buffer), withPresentationTime: CMTime(value: CMTimeValue(frame), timescale: 5)))
        }
        input.markAsFinished(); await writer.finishWriting()
        let large = try XCTUnwrap(picture(1600, noise: true).pngData()); XCTAssertGreaterThan(large.count, RoomMedia.smallImage)
        let model = try chatModel(kind: "direct.v1")
        for (name, data, width, height) in [("clip.mp4", try Data(contentsOf: url), 320.0, 640.0), ("large.png", large, 1600.0, 800.0)] {
            recorder.clear()
            XCTAssertTrue(model.stageFiles([try ComposerFile(name: name, data: data, room: true)], thread: "!allowed:test"))
            await model.send()
            let body = try sentBody(try XCTUnwrap(recorder.snapshot().first { $0.url!.path.contains("/send/m.room.message/") }))
            let info = body["info"]
            XCTAssertEqual(info["w"].number, width, name); XCTAssertEqual(info["h"].number, height, name)
            XCTAssertEqual(info["thumbnail_info"]["mimetype"].text, "image/jpeg")
            XCTAssertLessThanOrEqual(max(info["thumbnail_info"]["w"].number, info["thumbnail_info"]["h"].number), 800)
            XCTAssertEqual(RoomAttachmentCard.automaticPreview(body), info["thumbnail_url"].text)
            XCTAssertEqual(info["duration"].number > 0, name == "clip.mp4")
            XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/media/v3/upload" }.count, 2)
        }
        // Without a sender preview, only images of up to 4 MB load by themselves.
        func content(_ type: String, _ size: Int) -> NodeJSON { .object(["msgtype": .string(type), "url": .string("mxc://test/x"), "info": .object(["size": .number(Double(size))])]) }
        XCTAssertEqual(RoomAttachmentCard.automaticPreview(content("m.image", 1000)), "mxc://test/x")
        XCTAssertNil(RoomAttachmentCard.automaticPreview(content("m.image", ComposerFile.limit + 1)))
        XCTAssertNil(RoomAttachmentCard.automaticPreview(content("m.video", 1000)))
    }
    func testLargePhotosAreCompressedAndTilesKeepTheirShape() throws {
        let raw = try XCTUnwrap(picture(3000, noise: true).pngData())
        let copy = try XCTUnwrap(RoomMedia.compressPhoto(raw, limit: 1_000_000))
        XCTAssertLessThanOrEqual(copy.count, 1_000_000)
        let image = try XCTUnwrap(UIImage(data: copy)); XCTAssertEqual(image.size.width / image.size.height, 2, accuracy: 0.01)
        XCTAssertNil(RoomMedia.compressPhoto(Data([1, 2, 3])))
        XCTAssertEqual(RoomMedia.tile(width: 1600, height: 800), CGSize(width: 240, height: 120))
        XCTAssertEqual(RoomMedia.tile(width: 320, height: 640), CGSize(width: 150, height: 300))
        XCTAssertEqual(RoomMedia.tile(width: 0, height: 0), CGSize(width: 220, height: 165))
        XCTAssertEqual(RoomMedia.tile(width: 1, height: 100_000), CGSize(width: 120, height: 300))
    }
    func testAttachmentDraftsKeepBytesOutsideTheIndexAndReadOldDrafts() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CredentialStore(service: UUID().uuidString), device = UUID().uuidString
        func open() -> HomeModel { HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store, attachmentDirectory: directory) }
        let seed = try chatModel(kind: "direct.v1"), room = "!allowed:test"
        let model = open(); model.rooms = seed.rooms; model.selectedRoom = room; model.directPermissions[room] = true
        let file = try ComposerFile(name: "big.zip", data: Data(count: 5_000_000), room: true)
        XCTAssertTrue(model.stageFiles([file], thread: room))
        let index = try XCTUnwrap(FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil).first { $0.pathExtension == "json" })
        XCTAssertLessThan(try Data(contentsOf: index).count, 1000)
        XCTAssertEqual(open().localAttachments[room]?.first?.id, file.id)
        XCTAssertEqual(open().localAttachments[room]?.first?.data.count, 5_000_000)
        // The format written by earlier versions.
        let old = try ComposerFile(name: "old.txt", data: Data("old".utf8))
        try JSONEncoder().encode([room: [old]]).write(to: index)
        XCTAssertEqual(open().localAttachments[room]?.first?.data, Data("old".utf8))
        XCTAssertEqual(open().localAttachments[room]?.first?.id, old.id)
    }
    func testCompactCitationRevealsFirstOriginalMessage() async throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString,
                              api: api(), store: CredentialStore(service: UUID().uuidString))
        struct CompactChat: View {
            let model: HomeModel
            var body: some View {
                LiveConversationPane(model: model).id(model.destination)
                    .environment(\.horizontalSizeClass, .compact)
            }
        }
        let rows: [NodeJSON] = (0..<24).map { index in
            .object(["id": .string("original-\(index)"), "text": .string("Original note \(index)"),
                     "reply": .string(String(repeating: "Variable reply length. ", count: 2 + index % 8)),
                     "status": .string("succeeded")])
        }
        model.ai = .object(["thread": .string("answer"), "turns": .array([rows[23]])])
        let window = try sourceTestWindow(frame: CGRect(x: 0, y: 0, width: 440, height: 956))
        let host = UIHostingController(rootView: CompactChat(model: model))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        try await Task.sleep(for: .milliseconds(250))
        model.ai = .object(["thread": .string("source"), "turns": .array(rows)])
        // Opening a different thread may lay it out at its latest message
        // before the asynchronous citation action delivers the turn ID.
        try await Task.sleep(for: .milliseconds(200))
        model.revealedTurn = "original-0"
        try await waitForSourceReveal(model, host: host)
        func findScroll(_ view: UIView) -> UIScrollView? {
            if let scroll = view as? UIScrollView { return scroll }
            return view.subviews.compactMap { findScroll($0) }.first
        }
        let scroll = try XCTUnwrap(findScroll(host.view))
        XCTAssertGreaterThan(scroll.contentSize.height, 2 * scroll.bounds.height)
        XCTAssertNil(model.revealedTurn)
        XCTAssertLessThan(scroll.contentOffset.y + scroll.adjustedContentInset.top, 150)
    }

    func testSignedInHomeRendersIPadSidebarAtCompactAndLandscapeWidths() async throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString,
                              api: api(), store: CredentialStore(service: UUID().uuidString))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 820, height: 1180))
        let host = UIHostingController(rootView: HomePreviewView(model: model))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        for size in [CGSize(width: 820, height: 1180), CGSize(width: 1180, height: 820)] {
            window.frame.size = size
            host.view.frame = window.bounds
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(300))
            XCTAssertFalse(host.view.bounds.isEmpty)
        }
    }

    func testAvatarCacheDeduplicatesRestoresAndRejectsChangedMembershipOrURI() async throws {
        recorder.clear()
        let image = UIGraphicsImageRenderer(size: CGSize(width: 20, height: 20)).image { context in
            UIColor.green.setFill(); context.fill(CGRect(x: 0, y: 0, width: 20, height: 20))
        }
        recorder.setAvatar(try XCTUnwrap(image.pngData()))
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CredentialStore(service: UUID().uuidString)
        let model = HomeModel(userID: "@me:test", deviceID: "avatar-device", api: api(), store: store, historyDirectory: directory)
        var room = HomeRoom(id: "!avatar:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.avatar","state_key":"","content":{"url":"mxc://test/cache-avatar"}}]}}"#))
        model.rooms[room.id] = room
        let roomID = room.id
        async let first = model.loadAvatar(room: roomID, uri: "mxc://test/cache-avatar")
        async let second = model.loadAvatar(room: roomID, uri: "mxc://test/cache-avatar")
        let results = await (first, second)
        XCTAssertNotNil(results.0); XCTAssertNotNil(results.1)
        let repeated = await model.loadAvatar(room: room.id, uri: "mxc://test/cache-avatar")
        XCTAssertNotNil(repeated)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.hasSuffix("/download/test/cache-avatar") == true }.count, 1)
        await model.flushHistoryCache()
        let restored = HomeModel(userID: "@me:test", deviceID: "avatar-device", api: api(), store: store, historyDirectory: directory)
        XCTAssertNotNil(restored.cachedAvatar(room: room.id, uri: "mxc://test/cache-avatar"))
        let other = HomeModel(userID: "@other:test", deviceID: "avatar-device", api: api(), store: store, historyDirectory: directory)
        other.rooms[room.id] = room
        XCTAssertNil(other.cachedAvatar(room: room.id, uri: "mxc://test/cache-avatar"))
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.avatar","state_key":"","content":{"url":"mxc://test/new-avatar"}}]}}"#))
        restored.rooms[room.id] = room
        XCTAssertNil(restored.cachedAvatar(room: room.id, uri: "mxc://test/cache-avatar"))
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.member","state_key":"@me:test","content":{"membership":"leave"}}]}}"#))
        restored.rooms[room.id] = room
        XCTAssertNil(restored.cachedAvatar(room: room.id, uri: "mxc://test/cache-avatar"))
        restored.shutdown()
        XCTAssertNil(restored.cachedAvatar(room: room.id, uri: "mxc://test/cache-avatar"))
    }

    func testNavigationBadgesSeparateDirectAndChannelsAndManualUnread() throws {
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        var direct = HomeRoom(id: "!direct:test")
        direct.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1"}}]},"unread_notifications":{"notification_count":3,"highlight_count":0}}"#))
        var channel = HomeRoom(id: "!channel:test")
        channel.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"channel"}}]},"unread_notifications":{"notification_count":102,"highlight_count":0}}"#))
        model.rooms = [direct.id: direct, channel.id: channel]
        // Direct messages count in red; channel activity without a mention is a quiet dot.
        XCTAssertEqual(direct.badge, .count(3))
        XCTAssertEqual(channel.badge, .quiet)
        XCTAssertEqual(model.navigationBadge(direct: true), .count(3))
        XCTAssertEqual(model.navigationBadge(direct: false), .quiet)
        // A mention in a channel counts in red, capped at 99+.
        channel.merge(try json(#"{"unread_notifications":{"notification_count":102,"highlight_count":120}}"#)); model.rooms[channel.id] = channel
        XCTAssertEqual(model.navigationBadge(direct: false), .count(120))
        XCTAssertEqual(model.navigationBadge(direct: false).countText, "99+")
        // A manual "mark as unread" is a quiet dot, not a count.
        direct.unread = 0; direct.markedUnread = true; model.rooms[direct.id] = direct
        XCTAssertEqual(direct.badge, .quiet)
        XCTAssertEqual(model.navigationBadge(direct: true), .quiet)
        direct.markedUnread = false; model.rooms[direct.id] = direct
        XCTAssertEqual(model.navigationBadge(direct: true), .none)
        // An invitation is a red dot.
        channel.invited = true; model.rooms[channel.id] = channel
        XCTAssertEqual(model.navigationBadge(direct: false), .alert)
        model.rooms = [:]
        XCTAssertEqual(model.navigationBadge(direct: false), .none)
    }

    func testCachedRoomWithoutMentionsStillDecodes() throws {
        var room = HomeRoom(id: "!cached:test")
        room.unread = 2
        var object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(room)) as? [String: Any])
        object.removeValue(forKey: "mentions")
        let decoded = try JSONDecoder().decode(HomeRoom.self, from: JSONSerialization.data(withJSONObject: object))
        XCTAssertEqual(decoded.unread, 2)
        XCTAssertEqual(decoded.mentionCount, 0)
    }

    func testWorkspaceAvatarStartsLoadingBeforeImageExists() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        var room = HomeRoom(id:"!avatar:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.avatar","state_key":"","content":{"url":"mxc://test/avatar"}}]}}"#))
        model.rooms[room.id] = room
        let window = UIWindow(frame:CGRect(x:0,y:0,width:100,height:100))
        window.rootViewController = UIHostingController(rootView:WorkspaceAvatar(model:model,room:room))
        window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        for _ in 0..<30 {
            if recorder.snapshot().contains(where: { $0.url?.path.hasSuffix("/download/test/avatar") == true }) { break }
            try await Task.sleep(for:.milliseconds(50))
        }
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.hasSuffix("/download/test/avatar") == true }.count,1)
    }
    func testWorkspaceImageUploadsAndPersistsRoomAvatar() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let image = UIGraphicsImageRenderer(size:CGSize(width:32,height:32)).image { ctx in
            UIColor.green.setFill(); ctx.fill(CGRect(x:0,y:0,width:32,height:32))
        }
        let data = try XCTUnwrap(image.jpegData(compressionQuality:0.8))
        let id = await model.createWorkspace("Image workspace",badgeImage:data)
        XCTAssertEqual(id,"!created0:test")
        let states = try XCTUnwrap(recorder.created().first?["initial_state"] as? [[String:Any]])
        let avatar = try XCTUnwrap(states.first { $0["type"] as? String == "m.room.avatar" }?["content"] as? [String:Any])
        XCTAssertEqual(avatar["url"] as? String,"mxc://test/voice")
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/media/v3/upload" }.count,1)
        recorder.clear()
        let invalid = await model.createWorkspace("Invalid image",badgeImage:Data("not an image".utf8))
        XCTAssertNil(invalid)
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testWorkspaceImageUncertainCreationDoesNotReupload() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let image = UIGraphicsImageRenderer(size:CGSize(width:16,height:16)).image { ctx in
            UIColor.green.setFill(); ctx.fill(CGRect(x:0,y:0,width:16,height:16))
        }
        let data = try XCTUnwrap(image.jpegData(compressionQuality:0.8))
        let first = await model.createWorkspace("Unknown",badgeImage:data)
        let retry = await model.createWorkspace("Unknown",badgeImage:data)
        XCTAssertNil(first); XCTAssertNil(retry)
        XCTAssertEqual(recorder.created().count,1)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/media/v3/upload" }.count,1)
    }
    @MainActor func testLongPressOnAMessageLeavesThePetalMenuToOpen() throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        func owner(_ view: some View) throws -> GuDuuAnchorView {
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 390, height: 300)
            window.rootViewController = UIHostingController(rootView: view.frame(width: 390, height: 300))
            window.isHidden = false
            window.layoutIfNeeded()
            defer { window.isHidden = true }
            return try XCTUnwrap(GuDuuAnchorView.owner(at: CGPoint(x: 195, y: 150), in: window))
        }
        let reply = ConversationMessage(value: String(repeating: "A reply long enough to cover the middle. ", count: 4),
                                        own: false, label: "GuDuu", language: "en", richText: true)
        XCTAssertFalse(try owner(reply).opensByTouch, "Right click still offers copy; a finger's hold opens the petals")
        XCTAssertTrue(try owner(Color.red.guduuContextMenu { Button("Rename") {} }).opensByTouch, "Other rows keep their menu")
    }

    func testOnlyLongCardTextScrolls() {
        XCTAssertFalse(ChatCardText.scrolls("To: ann@example.invalid\nThanks"))
        XCTAssertTrue(ChatCardText.scrolls(String(repeating: "line\n", count: 12)))
        XCTAssertTrue(ChatCardText.scrolls(String(repeating: "確認內容", count: 60)))
        XCTAssertFalse(ChatCardText.scrolls(String(repeating: "確認內容", count: 20)))
    }

    func testShortRepliesHugTheirTextAndStructuredOnesFillTheColumn() {
        XCTAssertTrue(ConversationMarkdown.hugs("Sent. Anything else?"))
        XCTAssertTrue(ConversationMarkdown.hugs("Two things:\n- One\n- Two"))
        XCTAssertFalse(ConversationMarkdown.hugs("| A | B |\n|---|---|\n| 1 | 2 |"))
        XCTAssertFalse(ConversationMarkdown.hugs("```\nmake build\n```"))
        XCTAssertFalse(ConversationMarkdown.hugs(String(repeating: "A long answer. ", count: 120)))
    }

    func testSidebarClosesOnlyForASidewaysSwipeToTheLeft() {
        XCTAssertEqual(HomeDrawer.axis(CGSize(width: -6, height: 2)), .undecided)
        XCTAssertEqual(HomeDrawer.axis(CGSize(width: -14, height: 5)), .closing)
        XCTAssertEqual(HomeDrawer.axis(CGSize(width: -12, height: 14)), .ignored, "Scrolling the list never closes it")
        XCTAssertEqual(HomeDrawer.axis(CGSize(width: 14, height: 2)), .ignored)

        XCTAssertFalse(HomeDrawer.closes(width: 330, translation: -40, velocity: 0), "A small slow pull springs back")
        XCTAssertTrue(HomeDrawer.closes(width: 330, translation: -120, velocity: 0))
        XCTAssertTrue(HomeDrawer.closes(width: 330, translation: -30, velocity: -900), "A short quick flick closes")
        XCTAssertFalse(HomeDrawer.closes(width: 330, translation: -200, velocity: 900), "Moving back before letting go keeps it open")
    }

    func testSidebarHeadingShowsUnreadConversationsBelowTheLimit() {
        XCTAssertEqual(SidebarRooms.badge(hidden: [], invited: false), .none)
        XCTAssertEqual(SidebarRooms.badge(hidden: [.none, .quiet], invited: false), .quiet)
        XCTAssertEqual(SidebarRooms.badge(hidden: [.quiet], invited: true), .alert)
        XCTAssertEqual(SidebarRooms.badge(hidden: [.count(2), .quiet, .count(3)], invited: true), .count(5))
    }

    func testDecliningAWorkspaceOnlyLeavesThatInvitation() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        var joined = try editableWorkspace(); joined.invited = false
        var invited = try editableWorkspace(); invited.invited = true
        model.rooms["!editable:test"] = joined
        _ = await model.declineWorkspace("!editable:test")
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/leave") == true }, "A joined workspace is never left from an invitation")
        model.rooms["!editable:test"] = invited
        XCTAssertEqual(model.workspaceInvitations.map(\.id), ["!editable:test"])
        _ = await model.declineWorkspace("!editable:test")
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/client/v3/rooms/!editable:test/leave" }.count, 1)
    }
    func testWorkspaceUnknownCreationDoesNotReplay() async {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let first = await model.createWorkspace("Unknown")
        let second = await model.createWorkspace("Unknown")
        XCTAssertNil(first); XCTAssertNil(second)
        XCTAssertEqual(recorder.created().count,1)
    }
    func testWorkspaceChannelCreationUsesExecutionAndOwnership() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        var room = HomeRoom(id:"!workspace:test")
        room.state["m.room.create|"] = try json(#"{"content":{"type":"m.space","co.guduu.kind":"organization"}}"#)
        room.state["m.room.member|@me:test"] = try json(#"{"content":{"membership":"join"}}"#)
        room.state["m.room.power_levels|"] = try json(#"{"content":{"users":{"@me:test":100}}}"#)
        model.rooms[room.id] = room
        let result = await model.createChannel("Planning",topic:"",workspace:room.id)
        XCTAssertTrue(result)
        XCTAssertEqual(model.selectedRoom,"!orgchannel:test")
        XCTAssertEqual(recorder.created().count,0)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.hasSuffix("/workspace/executions") == true && $0.httpMethod == "POST" }.count,2)
    }
    func testWorkspaceChannelCreationDeniesNonManager() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let result = await model.createChannel("Planning",topic:"",workspace:"!notJoined:test")
        XCTAssertFalse(result)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/workspace/executions") == true })
    }
    func testWorkspaceApplicationDoesNotClaimMembership() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        let value = try await model.workspaceApplication(code:String(repeating:"a",count:43),submit:true)
        XCTAssertEqual(value["application"]["status"].text,"pending")
        XCTAssertTrue(model.joinedWorkspaces.isEmpty)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/join") == true })
        do { _ = try await model.workspaceApplication(code:"bad",submit:true); XCTFail("Invalid code accepted") } catch {}
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.hasSuffix("/join-applications") == true }.count,1)
    }

    func testWorkspaceOwnershipKeepsChannelsInTheirOwnWorkspace() throws {
        var channel = HomeRoom(id: "!channel:test")
        var space = HomeRoom(id: "!space:test")
        space.state["m.room.create|"] = try json(#"{"content":{"type":"m.space"}}"#)
        space.state["m.space.child|!channel:test"] = try json(#"{"content":{"via":["test"]}}"#)
        XCTAssertEqual(channel.workspaceIDs(in: [space]), ["!space:test"])
        space.invited = true
        XCTAssertTrue(channel.workspaceIDs(in: [space]).isEmpty)
        channel.state["m.space.parent|!parent:test"] = try json(#"{"type":"m.space.parent","state_key":"!parent:test","content":{"via":["test"]}}"#)
        XCTAssertEqual(channel.workspaceIDs(in: []), ["!parent:test"])
        channel.state["m.room.create|"] = try json(#"{"content":{"co.guduu.organization":"!organization:test"}}"#)
        XCTAssertEqual(channel.workspaceIDs(in: [space]), ["!organization:test"])
        channel.state = [:]
        XCTAssertTrue(channel.workspaceIDs(in: []).isEmpty)
    }

    func testChannelInvitationInputRejectsForeignNodesAndMalformedLinks() {
        let origin = URL(string: "https://app.guduu.co")!
        let code = String(repeating: "a", count: 43)
        XCTAssertEqual(SocialInvitationInput.channelCode(code, origin: origin), code)
        XCTAssertEqual(SocialInvitationInput.channelCode("https://app.guduu.co/apply#channel=" + code, origin: origin), code)
        for value in ["https://evil.example/apply#channel=" + code, "https://app.guduu.co@evil.example/apply#channel=" + code,
                      "http://app.guduu.co/apply#channel=" + code, "https://app.guduu.co/apply#channel=" + code + "&other=x", "123", "https://app.guduu.co/apply?token=x#channel=" + code] {
            XCTAssertNil(SocialInvitationInput.channelCode(value, origin: origin))
        }
    }
    func testChannelInvitationPreviewDoesNotJoinOrSubmit() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api(), store: CredentialStore(service: UUID().uuidString))
        let result = try await model.channelInvitation(String(repeating: "a", count: 43), submit: false)
        XCTAssertEqual(result["name"].text, "Design review")
        XCTAssertEqual(result["mode"].text, "approval")
        XCTAssertEqual(recorder.snapshot().count, 1)
        XCTAssertFalse(recorder.snapshot().contains { $0.url!.path.hasSuffix("/join") })
        XCTAssertFalse(model.socialBusy)
    }
    func testInvalidChannelInvitationMakesNoRequest() async {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api(), store: CredentialStore(service: UUID().uuidString))
        do { _ = try await model.channelInvitation("foreign-link", submit: true); XCTFail("must reject") } catch {}
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testChannelDescriptionIncludedWithoutChangingPrivacy() async {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
        let ok = await model.createPersonalChannel("Design discussion", topic: "Weekly design notes")
        XCTAssertTrue(ok)
        XCTAssertEqual(recorder.created().first?["topic"] as? String, "Weekly design notes")
        XCTAssertEqual(recorder.created().first?["preset"] as? String, "private_chat")
        XCTAssertNil(recorder.created().first?["invite"])
    }
    func testVoiceSendUploadsOnceAndLostResponseRetriesSameTransaction() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:"voice-fixture-" + UUID().uuidString))
        await model.sync(); model.openRoom("!room:test")
        recorder.loseNextMessage()
        let confirmed = await model.sendVoice(VoiceMessageDraft(data:Data([1,2,3]),duration:1),text:"test",destination:"!room:test")
        XCTAssertFalse(confirmed)
        let pending = try XCTUnwrap(model.pending["!room:test"])
        XCTAssertEqual(pending.audio?.uri,"mxc://test/voice")
        await model.retryRoom()
        XCTAssertNil(model.pending["!room:test"])
        let requests = recorder.snapshot()
        XCTAssertEqual(requests.filter { $0.url?.path == "/_matrix/media/v3/upload" }.count,1)
        let sends = requests.filter { $0.url?.path.contains("/send/m.room.message/") == true }
        XCTAssertEqual(sends.count,2)
        XCTAssertEqual(sends.first?.url,sends.last?.url)
        XCTAssertTrue(sends.first?.url?.path.hasSuffix(pending.id) == true)
        XCTAssertTrue(sends.allSatisfy { $0.value(forHTTPHeaderField:"Authorization") == "Bearer fixture-access" })
    }
    func testRoomFilesPersistAcrossRestartAndRetrySameTransaction() async throws {
        recorder.clear()
        let store = CredentialStore(service:"file-fixture-" + UUID().uuidString)
        let device = UUID().uuidString
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:directory) }
        let model = HomeModel(userID:"@me:test",deviceID:device,api:api(),store:store,attachmentDirectory:directory)
        await model.sync(); model.selectedRoom = "!room:test"
        let files = [try ComposerFile(name:"first.txt",data:Data("first".utf8)),try ComposerFile(name:"second.txt",data:Data("second".utf8))]
        XCTAssertTrue(model.stageFiles(files,thread:"!room:test"))
        XCTAssertTrue(model.canSend)
        recorder.loseNextMessage(); await model.send()
        let pending = try XCTUnwrap(model.pending["!room:test"])
        XCTAssertEqual(pending.uploadedFiles?.count,1)
        let restored = HomeModel(userID:"@me:test",deviceID:device,api:api(),store:store,attachmentDirectory:directory)
        await restored.sync(); restored.selectedRoom = "!room:test"
        XCTAssertEqual(restored.pending["!room:test"]?.id,pending.id)
        XCTAssertEqual(restored.stagedFiles.count,2)
        await restored.retryRoom()
        XCTAssertNil(restored.pending["!room:test"])
        XCTAssertTrue(restored.stagedFiles.isEmpty)
        let calls = recorder.snapshot()
        let uploads = calls.filter { $0.url?.path == "/_matrix/media/v3/upload" }
        XCTAssertEqual(uploads.count,2)
        XCTAssertTrue(uploads.allSatisfy { $0.value(forHTTPHeaderField:"Content-Type") == "text/plain" })
        let sends = calls.filter { $0.url?.path.contains("/send/m.room.message/") == true }
        XCTAssertEqual(sends.count,3)
        XCTAssertEqual(sends[0].url,sends[1].url)
        XCTAssertNotEqual(sends[1].url,sends[2].url)
    }
    func testBlockedPrivateRoomCannotStageOrUploadFiles() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        var room = HomeRoom(id:"!blocked:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]}}"#))
        model.rooms[room.id] = room; model.selectedRoom = room.id
        await model.refreshDirectPermission()
        XCTAssertFalse(model.stageFiles([try ComposerFile(name:"private.txt",data:Data("private".utf8))],thread:room.id))
        await model.send()
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "POST" || $0.httpMethod == "PUT" })
    }
    func testVoiceBlockedRoomNeverUploads() async {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:"voice-denied-" + UUID().uuidString))
        await model.sync(); model.openRoom("!room:test")
        model.rooms["!room:test"]?.state["m.room.encryption|"] = .object(["content":.object(["algorithm":.string("m.megolm.v1.aes-sha2")])])
        let confirmed = await model.sendVoice(VoiceMessageDraft(data:Data([1]),duration:1),text:"",destination:"!room:test")
        XCTAssertFalse(confirmed)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.contains("/upload") == true })
    }
    func testMemoryProfileReceiptVerifiesAssignmentAndRemoval() {
        let profile: NodeJSON = .object(["kind":.string("group"),"name":.string("Atlas"),"field":.string("meeting")])
        let id = NodeJSON.string("fixture")
        var body: [String:NodeJSON] = ["action":.string("memory_save"),"id":id,"profile":profile]
        let saved = NodeJSON.object(["memories":.array([.object(["id":id,"profile":profile])])])
        let cleared = NodeJSON.object(["memories":.array([.object(["id":id])])])
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body,saved))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body,cleared))
        body["profile"] = NodeJSON.null
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body,cleared))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body,saved))
    }
    func testAdvancedMemoryReceiptRequiresExpiryPinAndReplacementConfirmation() throws {
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("memory_delete"),"id":.string("missing")],.object([:])))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("memory_reject"),"id":.string("missing")],.object([:])))
        let body = try json(#"{"action":"memory_accept","id":"new","content":"Test only","enabled":false,"pinned":false,"expires_at":2000000000,"replaces":["old"]}"#).dictionary
        let good = try json(#"{"memories":[{"id":"new","content":"Test only","enabled":false,"pinned":false,"expires_at":2000000000}],"memory_suggestions":[]}"#)
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body,good))
        var wrong = good.dictionary
        wrong["memory_suggestions"] = try json(#"[{"id":"new"}]"#)
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body,.object(wrong)))
        wrong = good.dictionary; wrong["memories"] = try json(#"[{"id":"new","content":"Test only","enabled":false,"pinned":false,"expires_at":2000000000},{"id":"old"}]"#)
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body,.object(wrong)))
        var expiry = body; expiry["expires_at"] = .null
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(expiry,good))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("memory_delete"),"id":.string("new")],good))
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(["action":.string("memory_delete"),"id":.string("old")],good))
    }
    func testModelAndAvatarReceiptsCannotReportUnappliedChangesAsSaved() throws {
        let result = try json(#"{"settings":{"selection":"manual","platform_model":"model-a"},"model_controls":{"auto_premium_pools":["opus"],"fable_consented":false}}"#)
        var fields = try json(#"{"action":"model_preferences","selection":"manual","platform_model":"model-a","auto_premium_pools":["opus"]}"#).dictionary
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(fields,result))
        fields["platform_model"] = .string("model-b")
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(fields,result))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("model_consent"),"accepted":.bool(true)],result))
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(["action":.string("model_consent"),"accepted":.bool(false)],result))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("avatar")],result))
    }
    func testModelCatalogRecoveryClearsPreviousFailureNotice() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.refreshAI()
        model.preferenceNotice = "Previous failed catalogue read"
        await model.loadAIModels()
        XCTAssertTrue(model.aiModelsLoaded)
        XCTAssertNil(model.preferenceNotice)
        XCTAssertEqual(recorder.snapshot().filter{$0.httpMethod == "POST"}.count,1)
    }
    func testPreferenceEditsRejectStaleRevisionAndActiveRequestsBeforeNetwork() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        model.ai = try json(#"{"revision":"current","thread":"thread","turns":[],"active_runs":[]}"#)
        let stale = await model.saveAIPreference(["action":.string("name"),"name":.string("Example")],revision:"old")
        XCTAssertFalse(stale); XCTAssertTrue(recorder.snapshot().isEmpty)
        model.ai = try json(#"{"revision":"current","thread":"thread","turns":[],"active_runs":[{"id":"active"}]}"#)
        let active = await model.saveAIPreference(["action":.string("memory_save")],revision:"current")
        XCTAssertFalse(active); XCTAssertTrue(recorder.snapshot().isEmpty)
        // A save already in flight blocks a second submit before it reaches the network.
        model.ai = try json(#"{"revision":"current","thread":"thread","turns":[],"active_runs":[]}"#)
        model.busy = true
        let doubled = await model.saveAIPreference(["action":.string("name"),"name":.string("Example")],revision:"current")
        XCTAssertFalse(doubled); XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testUnconfirmedPreferenceReceiptDoesNotAutomaticallyRetryOrClaimSaved() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.refreshAI()
        let saved = await model.saveAIPreference(["action":.string("name"),"name":.string("Example")],revision:"revision")
        XCTAssertFalse(saved); XCTAssertTrue(model.preferencesUnknown)
        let second = await model.saveAIPreference(["action":.string("name"),"name":.string("Example")],revision:"revision")
        XCTAssertFalse(second)
        XCTAssertEqual(recorder.snapshot().filter{$0.httpMethod == "POST"}.count,1)
        XCTAssertEqual(model.aiName,"GuDuu")
    }
    func testRemoteManualUnreadSurvivesIncrementalSyncAndTimelineReset() throws {
        var room = HomeRoom(id:"!room:test")
        room.merge(try json(#"{"account_data":{"events":[{"type":"m.marked_unread","content":{"unread":true}}]},"unread_notifications":{"notification_count":0}}"#))
        XCTAssertEqual(room.unreadBadgeCount,1)
        room.merge(try json(#"{"timeline":{"limited":true,"events":[]},"unread_notifications":{"notification_count":0}}"#))
        XCTAssertTrue(room.markedUnread)
        XCTAssertEqual(room.unreadBadgeCount,1)
        room.merge(try json(#"{"account_data":{"events":[{"type":"m.marked_unread","content":{"unread":false}}]}}"#))
        XCTAssertEqual(room.unreadBadgeCount,0)
    }
    func testReadingMarkedRoomClearsExistingServerMarkerWithoutResendingMessages() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync()
        model.rooms["!room:test"]?.append([try json(#"{"event_id":"$read-marker","type":"m.room.message","sender":"@peer:test","content":{"body":"Unread test"}}"#)])
        model.rooms["!room:test"]?.markedUnread = true
        model.selectedRoom = "!room:test"
        model.selectedTab = "Main chat"
        await model.sync()
        XCTAssertTrue(model.rooms["!room:test"]!.markedUnread)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.contains("/receipt/m.read/") == true })
        await model.setVisibleRoomEvent(room:"!room:test", event:"$read-marker")
        XCTAssertFalse(model.rooms["!room:test"]!.markedUnread)
        let markerPath = "/_matrix/client/v3/user/@me:test/rooms/!room:test/account_data/m.marked_unread"
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == markerPath && $0.httpMethod == "PUT" }.count,1)
        await model.sync()
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == markerPath }.count,1)
        // Another device can mark the same already-read event unread again.
        model.rooms["!room:test"]?.markedUnread = true
        await model.sync()
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == markerPath }.count,2)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.contains("/receipt/m.read/") == true }.count,1)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.contains("/send/") == true })
    }
    func testUnseenNewMessageAndBackgroundNeverMarkedRead() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync(); model.selectedRoom = "!room:test"
        model.rooms["!room:test"]?.append([try json(#"{"event_id":"$first","type":"m.room.message","sender":"@peer:test","content":{"body":"First"}}"#)])
        await model.setVisibleRoomEvent(room:"!room:test",event:"$first")
        model.rooms["!room:test"]?.append([try json(#"{"event_id":"$unseen","type":"m.room.message","sender":"@peer:test","content":{"body":"New"}}"#)])
        await model.sync()
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/receipt/m.read/$unseen") == true })
        await model.setVisibleRoomEvent(room:nil,event:nil)
        await model.sync()
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.contains("/receipt/m.read/") == true }.count,1)
        await model.setVisibleRoomEvent(room:"!room:test",event:"$unseen")
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.contains("/receipt/m.read/") == true }.count,2)
    }
    /// Runs `send` and returns as soon as the message is in the outbox, before the server has answered.
    private func queue(_ model: HomeModel) async -> Task<Void, Never> {
        let send = Task { await model.send() }
        for _ in 0..<1000 { if model.pending[model.destination] != nil { break }; await Task.yield() }
        return send
    }
    func testRoomMessageLeavesTheComposerBeforeTheServerAnswers() async throws {
        for kind in ["direct.v1", "channel"] {
            recorder.clear()
            let model = try chatModel(kind: kind); let room = "!allowed:test"
            model.writeDraft("你好")
            let send = await queue(model)
            XCTAssertEqual(model.pending[room]?.text, "你好", kind)
            XCTAssertEqual(model.draft, "", kind); XCTAssertFalse(model.canSend, kind)
            model.writeDraft("你好") // The same words typed again are a new message.
            await send.value
            XCTAssertNil(model.pending[room], kind); XCTAssertNil(model.error, kind)
            XCTAssertEqual(model.draft, "你好", kind)
            XCTAssertEqual(recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }.count, 1, kind)
        }
    }
    func testSentMessageNeverLeavesTheScreenWhileTheServerCopyIsFetched() async throws {
        for kind in ["direct.v1", "channel"] {
            recorder.clear()
            let model = try chatModel(kind: kind); let room = "!allowed:test"
            model.writeDraft("你好")
            let send = await queue(model)
            XCTAssertNotNil(model.pending[room], kind)
            var gaps = 0, finished = false
            let watch = Task { while !finished { if model.pending[room] == nil, model.currentRoom?.messages().isEmpty != false { gaps += 1 }; await Task.yield() } }
            await send.value; finished = true; await watch.value
            XCTAssertEqual(gaps, 0, kind)
            XCTAssertEqual(model.currentRoom?.messages().map { $0["content"]["body"].text }, ["你好"], kind)
        }
    }
    func testServerCopyReplacesTheLocalOneInTheServersOrder() throws {
        func message(_ id: String, _ body: String) -> NodeJSON {
            .object(["event_id": .string(id), "type": .string("m.room.message"), "sender": .string("@a:test"), "origin_server_ts": .number(1), "content": .object(["body": .string(body)])])
        }
        var room = HomeRoom(id: "!room:test")
        room.append([message("$1", "one")])
        room.appendSent(id: "$3", sender: "@me:test", content: .object(["body": .string("three")]))
        XCTAssertEqual(room.messages().map(\.eventID), ["$1", "$3"])
        room.append([message("$2", "two"), message("$3", "three")])
        XCTAssertEqual(room.messages().map(\.eventID), ["$1", "$2", "$3"])
        XCTAssertEqual(room.messages().last?["origin_server_ts"].number, 1)
        room.appendSent(id: "$3", sender: "@me:test", content: .object(["body": .string("late")])) // Sync arrived first.
        XCTAssertEqual(room.messages().map { $0["content"]["body"].text }, ["one", "two", "three"])
    }
    func testWaitingMessageIsAsTallAsTheSentOne() throws {
        let model = try chatModel(kind: "direct.v1"); let room = try XCTUnwrap(model.currentRoom)
        func height(_ view: some View) -> CGFloat { UIHostingController(rootView: view).sizeThatFits(in: CGSize(width: 360, height: 4000)).height }
        for (text, language) in [("你好", "zh-Hant"), (String(repeating: "A longer message that wraps. ", count: 8), "en")] {
            let pending = HomePending(id: "x", destination: room.id, text: text)
            var sent = room; sent.appendSent(id: "$x", sender: model.userID, content: .object(["msgtype": .string("m.text"), "body": .string(text)]))
            let before = height(RoomPendingMessage(pending: pending, files: [], sending: true, language: language, refresh: {}, retry: {}))
            let after = height(RoomConversationMessage(event: try XCTUnwrap(sent.messages().first), room: room, model: model, language: language))
            XCTAssertGreaterThan(before, 40); XCTAssertEqual(before, after, accuracy: 0.5)
        }
    }
    func testRefusedRoomMessageReturnsToTheComposerWithoutLosingNewText() async throws {
        let model = try chatModel(kind: "direct.v1"); let room = "!allowed:test"
        recorder.clear(); recorder.refuseNextMessage()
        model.writeDraft("first"); await model.send()
        XCTAssertNil(model.pending[room]); XCTAssertNotNil(model.error)
        XCTAssertEqual(model.draft, "first"); XCTAssertTrue(model.canSend)
        recorder.refuseNextMessage()
        let send = await queue(model)
        model.writeDraft("second"); await send.value
        XCTAssertEqual(model.draft, "first\nsecond")
        // A refused mention comes back with the person it was addressed to.
        let channel = try chatModel(kind: "channel")
        let peer = ChannelMentionCandidate(userID: "@friend:test", displayName: "Friend", isAI: false, isOwnAI: false)
        channel.selectedMentions[room] = peer; channel.writeDraft("hello")
        recorder.refuseNextMessage()
        let mention = await queue(channel)
        XCTAssertNil(channel.selectedMentions[room]); XCTAssertEqual(channel.draft, "")
        await mention.value
        XCTAssertEqual(channel.selectedMentions[room], peer); XCTAssertEqual(channel.draft, "hello")
    }
    func testUnconfirmedRoomMessageStaysQueuedAfterRestartAndRetriesOnce() async throws {
        recorder.clear()
        let store = CredentialStore(service: UUID().uuidString), device = UUID().uuidString
        let model = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store)
        await model.sync(); model.selectedRoom = "!room:test"
        model.writeDraft("hello"); recorder.loseNextMessage(); await model.send()
        XCTAssertEqual(model.draft, "")
        let restored = HomeModel(userID: "@me:test", deviceID: device, api: api(), store: store)
        await restored.sync(); restored.selectedRoom = "!room:test"
        XCTAssertEqual(restored.pending["!room:test"]?.text, "hello"); XCTAssertEqual(restored.draft, "")
        await restored.retryRoom()
        XCTAssertNil(restored.pending["!room:test"]); XCTAssertEqual(restored.draft, "")
        let sends = recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }
        XCTAssertEqual(sends.count, 2); XCTAssertEqual(sends.first?.url, sends.last?.url)
    }
    func testQueuedFilesLeaveTheComposerAndReturnWhenRefused() async throws {
        recorder.clear()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = try chatModel(kind: "direct.v1", directory: directory)
        XCTAssertTrue(model.stageFiles([try ComposerFile(name: "note.txt", data: Data("x".utf8), room: true)], thread: "!allowed:test"))
        XCTAssertEqual(model.composerFiles.map(\.name), ["note.txt"]); XCTAssertTrue(model.queuedFileNames.isEmpty)
        let send = await queue(model)
        XCTAssertTrue(model.composerFiles.isEmpty); XCTAssertEqual(model.queuedFileNames, ["note.txt"])
        XCTAssertEqual(model.stagedFiles.count, 1) // The bytes remain for a retry.
        await send.value
        XCTAssertTrue(model.stagedFiles.isEmpty); XCTAssertTrue(model.queuedFileNames.isEmpty)
        // Refused before anything was uploaded: the file is back in the composer.
        XCTAssertTrue(model.stageFiles([try ComposerFile(name: "again.txt", data: Data("y".utf8), room: true)], thread: "!allowed:test"))
        let blocked = "!blocked:test"
        var room = try XCTUnwrap(model.rooms["!allowed:test"]); room = HomeRoom(id: blocked, state: room.state)
        model.rooms[blocked] = room; model.directPermissions[blocked] = true; model.selectedRoom = blocked
        XCTAssertTrue(model.stageFiles([try ComposerFile(name: "private.txt", data: Data("z".utf8), room: true)], thread: blocked))
        await model.send()
        XCTAssertNil(model.pending[blocked]); XCTAssertEqual(model.composerFiles.map(\.name), ["private.txt"])
    }
    func testMentionDraftClearsOnConfirmationButNewDraftSurvivesRetry() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync(); model.selectedRoom = "!room:test"
        model.selectedMentions["!room:test"] = ChannelMentionCandidate(userID:"@peer:test",displayName:"Peer",isAI:false,isOwnAI:false)
        model.writeDraft("hello")
        recorder.loseNextMessage()
        await model.send()
        let pending = try XCTUnwrap(model.pending["!room:test"])
        XCTAssertEqual(pending.sourceDraft,"hello")
        XCTAssertTrue(pending.text.contains("matrix.to"))
        model.writeDraft("Next message")
        await model.retryRoom()
        XCTAssertEqual(model.draft,"Next message")
        model.selectedMentions["!room:test"] = ChannelMentionCandidate(userID:"@peer:test",displayName:"Peer",isAI:false,isOwnAI:false)
        await model.send()
        XCTAssertEqual(model.draft,"")
    }
    func testUnreadCountsDoNotDoubleCountMarkerOrAcceptMalformedMarker() throws {
        var room = HomeRoom(id:"!room:test")
        room.merge(try json(#"{"account_data":{"events":[{"type":"m.marked_unread","content":{"unread":true}}]},"unread_notifications":{"notification_count":4}}"#))
        XCTAssertEqual(room.unreadBadgeCount,4)
        room.merge(try json(#"{"account_data":{"events":[{"type":"m.marked_unread","content":{"unread":"false"}},{"type":"unrelated","content":{"unread":false}}]}}"#))
        XCTAssertTrue(room.markedUnread)
        room.merge(try json(#"{"account_data":{"events":[{"type":"m.marked_unread","content":{"unread":false}}]}}"#))
        XCTAssertEqual(room.unreadBadgeCount,4)
        room.merge(try json(#"{"unread_notifications":{"notification_count":0}}"#))
        XCTAssertEqual(room.unreadBadgeCount,0)
    }
    func testSubscriptionSnapshotDistinguishesMissingInactiveAndSandbox() throws {
        XCTAssertEqual(HomeSubscriptionSnapshot(.null).status, "unknown")
        let inactive = HomeSubscriptionSnapshot(try json(#"{"status":"inactive","plan":"pro","ends_at":1800000000,"cancel_at_period_end":true}"#))
        XCTAssertEqual(inactive.status, "inactive")
        XCTAssertEqual(inactive.plan, "")
        XCTAssertNil(inactive.endsAt)
        XCTAssertFalse(inactive.renewalCancelled)
        let active = HomeSubscriptionSnapshot(try json(#"{"status":"active","plan":"starter","ends_at":1800000000,"cancel_at_period_end":true,"environment":"sandbox"}"#))
        XCTAssertEqual(active.plan, "starter")
        XCTAssertEqual(active.endsAt?.timeIntervalSince1970, 1800000000)
        XCTAssertTrue(active.renewalCancelled)
        XCTAssertTrue(active.sandbox)
        XCTAssertFalse(HomeSubscriptionSnapshot(try json(#"{"status":"active"}"#)).sandbox)
    }
    func testAppleExtensionChangesOnlyServerExpiryAndKeepsSandboxMarker() throws {
        let before = try json(#"{"status":"active","plan":"ultra","ends_at":1796152225,"environment":"Sandbox"}"#)
        var after = before.dictionary
        after["ends_at"] = .number(1796152285)
        let old = HomeSubscriptionSnapshot(before)
        let new = HomeSubscriptionSnapshot(.object(after))
        XCTAssertEqual(new.endsAt!.timeIntervalSince(old.endsAt!), 60)
        XCTAssertEqual(new.plan, old.plan)
        XCTAssertEqual(new.status, old.status)
        XCTAssertTrue(old.sandbox)
        XCTAssertTrue(new.sandbox)
        XCTAssertFalse(new.renewalCancelled)
    }
    func testSubscriptionSnapshotDoesNotInventDatesOrEntitlements() throws {
        for value in [NodeJSON.string("1800000000"), .number(-1), .number(.infinity), .number(253402300800), .null] {
            XCTAssertNil(HomeSubscriptionSnapshot(.object(["status":.string("active"),"ends_at":value])).endsAt)
        }
        let unknown = HomeSubscriptionSnapshot(try json(#"{"status":"unexpected","membership":{"available":7000},"plan":"pro"}"#))
        XCTAssertEqual(unknown.status,"unknown")
        XCTAssertEqual(unknown.plan,"")
    }
    func testRejectsExternalCredentialDestinationBeforeNetwork() async {
        recorder.clear()
        do { _ = try await api().request("//attacker.invalid/profile"); XCTFail() }
        catch { XCTAssertEqual(error as? AuthFailure,.invalidResponse) }
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testRejectsChangedAccountBeforeRequest() async {
        recorder.clear()
        let api = HomeAPI(protocolClasses:[HomeFixtureProtocol.self],credentials:{ self.session() },stillCurrent:{_ in false})
        do { _ = try await api.request("/profile"); XCTFail() }
        catch { XCTAssertEqual(error as? AuthFailure,.cancelled) }
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testUnauthorizedRevalidatesWithoutReplayingMutation() async {
        recorder.clear()
        var revalidations = 0
        let api = HomeAPI(protocolClasses:[HomeFixtureProtocol.self],credentials:{ self.session() },stillCurrent:{_ in true},onUnauthorized:{ revalidations += 1 })
        do { _ = try await api.request("/expired",method:"POST",body:.object([:])); XCTFail() }
        catch { XCTAssertEqual((error as? NodeFailure)?.status,401) }
        // Other model tests can finish background read/memory requests on the shared
        // recorder. Assert this mutation and its revalidation, not unrelated traffic.
        let attempts = recorder.snapshot().filter { $0.url?.path == "/expired" && $0.httpMethod == "POST" }
        XCTAssertEqual(revalidations, 1)
        XCTAssertEqual(attempts.count, 1)
    }
    func testForbiddenPostIsNotRetried() async {
        recorder.clear()
        do { _ = try await api().request("/failure",method:"POST",body:.object([:])); XCTFail() }
        catch { XCTAssertEqual((error as? NodeFailure)?.status,403) }
        XCTAssertEqual(recorder.snapshot().count,1)
    }
    func testAIMutationsMeetNodeOriginBoundary() async throws {
        recorder.clear()
        for action in ["send", "restart", "select", "stop", "task_overview", "personal_library"] {
            _ = try await api().ai(["action":.string(action), "revision":.string("revision")])
        }
        let mutations = recorder.snapshot().filter { $0.url?.path == "/personal-ai/api/v1/chat" && $0.httpMethod == "POST" }
        XCTAssertEqual(mutations.count,6)
        XCTAssertTrue(mutations.allSatisfy { $0.value(forHTTPHeaderField:"Origin") == "https://app.guduu.co" && $0.value(forHTTPHeaderField:"Content-Type") == "application/json" })
    }
    func testDeniedDirectRoomNeverEnablesSending() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.home.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        var room = HomeRoom(id:"!direct:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]}}"#))
        model.rooms[room.id] = room; model.selectedRoom = room.id; model.writeDraft("Do not send")
        XCTAssertFalse(model.canSend)
        await model.refreshDirectPermission()
        XCTAssertEqual(model.directPermissions[room.id],false)
        await model.send()
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "PUT" })
        for suffix in ["drafts","outbox","ideas"] { try store.remove(account:"https://app.guduu.co|@me:test|D|" + suffix) }
    }
    func testAllowedDirectMessageChecksPrivacyAgainBeforeSend() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.home.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        var room = HomeRoom(id:"!allowed:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]}}"#))
        model.rooms[room.id] = room; model.selectedRoom = room.id; model.writeDraft("Fixture only")
        await model.refreshDirectPermission(); XCTAssertTrue(model.canSend)
        await model.send()
        XCTAssertNil(model.error); XCTAssertTrue(model.pending.isEmpty)
        let calls = recorder.snapshot()
        XCTAssertEqual(calls.filter { $0.url!.path.contains("/send/m.room.message/") }.count,1)
        XCTAssertGreaterThanOrEqual(calls.filter { $0.url!.path == "/_synapse/client/guduu-direct-privacy" }.count,2)
        for suffix in ["drafts","outbox","ideas"] { try store.remove(account:"https://app.guduu.co|@me:test|D|" + suffix) }
    }
    func testInvitationRequiresExplicitJoinBeforeOpening() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync()
        XCTAssertEqual(model.roomInvitations.map(\.id),["!invited:test"])
        XCTAssertFalse(model.sortedRooms.contains { $0.id == "!invited:test" })
        model.openRoom("!invited:test"); XCTAssertNil(model.selectedRoom)
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "POST" })
        await model.respondToInvitation("!invited:test",accept:true)
        XCTAssertEqual(model.selectedRoom,"!invited:test")
        XCTAssertTrue(model.roomInvitations.isEmpty)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path.hasSuffix("/join") == true }.count,1)
    }
    func testEncryptedInvitationCannotBeJoined() async {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.sync()
        model.rooms["!invited:test"]?.state["m.room.encryption|"] = .object([:])
        await model.respondToInvitation("!invited:test",accept:true)
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "POST" })
        XCTAssertTrue(model.roomInvitations.first?.invited == true)
    }
    func testDirectTitleUsesDeclaredPeerInsteadOfExtraIdentity() throws {
        var room = HomeRoom(id:"!direct:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1","co.guduu.direct.participants":["@me:test","@peer:test"]}},{"type":"m.room.member","state_key":"@ai:test","content":{"membership":"join","displayname":"AI"}},{"type":"m.room.member","state_key":"@peer:test","content":{"membership":"join","displayname":"Peer"}}]}}"#))
        XCTAssertEqual(room.title(me:"@me:test"),"Peer")
    }
    func testChannelCreationOpensSyncedPrivateRoomWithoutInvitingOthers() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.social.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        let result = await model.createPersonalChannel("My channel")
        XCTAssertTrue(result); XCTAssertEqual(model.selectedRoom,"!created0:test")
        XCTAssertEqual(model.currentRoom?.kind,"personal")
        XCTAssertNil(recorder.created().first?["invite"])
        XCTAssertEqual(recorder.created().first?["preset"] as? String,"private_chat")
        try store.remove(account:"https://app.guduu.co|@me:test|D|creations")
    }
    func testUnknownCreateResultSurvivesRelaunchWithoutDuplicate() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.social.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        let first = await model.createPersonalChannel("Unknown"); XCTAssertFalse(first)
        let restored = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        let second = await restored.createPersonalChannel("Unknown"); XCTAssertFalse(second)
        XCTAssertEqual(recorder.created().count,1)
        try store.remove(account:"https://app.guduu.co|@me:test|D|creations")
    }
    func testUnknownCreateIsReleasedOnlyAfterALaterSyncProvesItAbsent() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.social.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        let first = await model.createPersonalChannel("Unknown"); XCTAssertFalse(first)
        XCTAssertNotNil(model.creationReceipts["channel:Unknown"]?.created)
        // A legacy receipt without a timestamp first gets one; it still never resends at once.
        model.creationReceipts["channel:Unknown"]?.created = nil
        let legacy = await model.createPersonalChannel("Unknown"); XCTAssertFalse(legacy)
        XCTAssertNotNil(model.creationReceipts["channel:Unknown"]?.created)
        XCTAssertEqual(recorder.created().count,1)
        // Once a successful sync started long after the request and the room is absent, it failed.
        model.creationReceipts["channel:Unknown"]?.created = Date().addingTimeInterval(-HomeCreationReceipt.settleInterval - 60)
        let retried = await model.createPersonalChannel("Unknown"); XCTAssertFalse(retried)
        XCTAssertEqual(recorder.created().count,2, "A proven-absent create may be requested again")
        let receipt = HomeCreationReceipt(request:"r",room:nil,created:Date())
        XCTAssertFalse(receipt.provenAbsent(lastSyncStart: Date().addingTimeInterval(60)), "A sync inside the settle window proves nothing")
        XCTAssertFalse(receipt.provenAbsent(lastSyncStart: nil))
        try store.remove(account:"https://app.guduu.co|@me:test|D|creations")
    }
    func testSearchFiltersNonHumanAndDoesNotSendFriendRequest() async {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        await model.searchPeople("12345")
        XCTAssertEqual(model.people.map(\.id),["@peer:test"])
        XCTAssertTrue(recorder.created().isEmpty)
        await model.requestFriend("@ai:test")
        XCTAssertTrue(recorder.created().isEmpty)
    }
    func testFriendRequestExplicitAndDuplicateProtected() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.social.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        await model.searchPeople("12345"); await model.requestFriend("@peer:test")
        XCTAssertEqual(model.friendCandidates.first?.status,"outgoing")
        await model.requestFriend("@peer:test")
        XCTAssertEqual(recorder.created().count,1)
        XCTAssertEqual(recorder.created().first?["invite"] as? [String],["@peer:test"])
        try store.remove(account:"https://app.guduu.co|@me:test|D|creations")
    }
    func testAcceptedFriendCreatesOneDirectRoomAndReusesIt() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.social.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        var friendship = HomeRoom(id:"!friend:test")
        friendship.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"friend.v1","m.federate":false,"co.guduu.friend.participants":["@me:test","@peer:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@peer:test","content":{"membership":"join","displayname":"Peer"}}]}}"#))
        model.rooms[friendship.id] = friendship
        let first = await model.startDirect("@peer:test"); XCTAssertTrue(first)
        XCTAssertEqual(model.currentRoom?.kind,"direct.v1")
        let second = await model.startDirect("@peer:test"); XCTAssertTrue(second)
        XCTAssertEqual(recorder.created().count,1)
        XCTAssertEqual(recorder.created().first?["is_direct"] as? Bool,true)
        XCTAssertTrue(recorder.snapshot().contains { $0.url?.path.hasSuffix("/account_data/co.guduu.direct.friendships.v1") == true && $0.httpMethod == "PUT" })
        try store.remove(account:"https://app.guduu.co|@me:test|D|creations")
    }
    func testDirectDirectoryGroupsByIdentityWithoutLosingHistoryOrUnread() throws {
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api(), store: CredentialStore(service: UUID().uuidString))
        for (id, peer, stamp) in [("!old:test", "@peer:test", 1.0), ("!active:test", "@peer:test", 10.0), ("!other:test", "@other:test", 5.0)] {
            var room = HomeRoom(id: id)
            room.state["m.room.create|"] = .object(["content": .object(["co.guduu.kind": .string("direct.v1"), "co.guduu.direct.participants": .array([.string("@me:test"), .string(peer)])])])
            room.state["m.room.member|" + peer] = .object(["content": .object(["displayname": .string("Same name"), "avatar_url": .string("mxc://test/avatar")])])
            room.events = [.object(["origin_server_ts": .number(stamp)])]
            room.unread = 1
            model.rooms[id] = room
        }
        XCTAssertEqual(model.conversationRooms.map(\.id), ["!active:test", "!other:test"])
        XCTAssertEqual(model.conversationRooms.first?.unreadBadgeCount, 2)
        XCTAssertEqual(model.rooms.count, 3)
        XCTAssertEqual(model.directHistory(for: model.rooms["!active:test"]!).count, 2)
        XCTAssertNotEqual(model.conversationTitle(model.rooms["!active:test"]!), model.conversationTitle(model.rooms["!other:test"]!))
        XCTAssertEqual(model.rooms["!active:test"]?.directPeer(me: "@me:test"), "@peer:test")
        XCTAssertNil(model.rooms["!active:test"]?.directPeer(me: "@outsider:test"))
    }
    func testInvalidDirectPairsAreNotCollapsedTogether() {
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api(), store: CredentialStore(service: UUID().uuidString))
        for id in ["!one:test", "!two:test"] {
            var room = HomeRoom(id: id)
            room.state["m.room.create|"] = .object(["content": .object(["co.guduu.kind": .string("direct.v1")])])
            model.rooms[id] = room
        }
        XCTAssertEqual(model.conversationRooms.count, 2)
    }

    func testStartingDMReusesMostRecentExistingConversation() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        let state = try await api().request("/_matrix/client/v3/rooms/!friend:test/state", allowArray: true)
        var friend = HomeRoom(id:"!friend:test")
        friend.merge(.object(["state":.object(["events":state])]))
        model.rooms[friend.id] = friend
        for (id, stamp) in [("!aaa-old:test", 1.0), ("!zzz-active:test", 10.0)] {
            var room = HomeRoom(id:id)
            room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1","co.guduu.direct.participants":["@me:test","@peer:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]}}"#))
            room.events = [.object(["type":.string("m.room.message"),"origin_server_ts":.number(stamp)])]
            model.rooms[id] = room
        }
        let opened = await model.startDirect("@peer:test")
        XCTAssertTrue(opened)
        XCTAssertEqual(model.selectedRoom, "!zzz-active:test")
        XCTAssertTrue(recorder.created().isEmpty)
    }
    func testAcceptingFriendDMStoresOwnProofBeforeJoin() async throws {
        recorder.clear()
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api(), store: CredentialStore(service: UUID().uuidString))
        let state = try await api().request("/_matrix/client/v3/rooms/!friend:test/state", allowArray: true)
        var friend = HomeRoom(id: "!friend:test")
        friend.merge(.object(["state": .object(["events": state])]))
        model.rooms[friend.id] = friend
        var room = HomeRoom(id: "!invited:test")
        room.invited = true
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1","co.guduu.direct.participants":["@peer:test","@me:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"invite"}}]}}"#))
        model.rooms[room.id] = room
        await model.respondToInvitation(room.id, accept: true)
        let calls = recorder.snapshot()
        let proof = try XCTUnwrap(calls.firstIndex { $0.httpMethod == "PUT" && $0.url!.path.hasSuffix("/account_data/co.guduu.direct.friendships.v1") })
        let join = try XCTUnwrap(calls.firstIndex { $0.httpMethod == "POST" && $0.url!.path.hasSuffix("/!invited:test/join") })
        XCTAssertLessThan(proof, join)
        XCTAssertNil(model.roomActionError)
    }
    func testChannelInviteRevalidatesLiveChannelAndFriendship() async throws {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        let state = try await api().request("/_matrix/client/v3/rooms/!friend:test/state",allowArray:true)
        var friend = HomeRoom(id:"!friend:test")
        friend.merge(.object(["state":.object(["events":state])]))
        model.rooms[friend.id] = friend
        let result = await model.inviteFriendToChannel("@peer:test",channel:"!personal:test")
        XCTAssertTrue(result)
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/client/v3/rooms/!personal:test/invite" && $0.httpMethod == "POST" }.count,1)
        let denied = await model.inviteFriendToChannel("@peer:test",channel:"!unknown:test")
        XCTAssertFalse(denied)
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!unknown:test/invite" })
    }
    func testPersonalManagementRequiresCreatorAndLivePower() async throws {
        let raw = try await api().request("/_matrix/client/v3/rooms/!personal:test/state",allowArray:true)
        var room = HomeRoom(id:"!personal:test")
        room.merge(.object(["state":.object(["events":raw])]))
        XCTAssertTrue(room.canManagePersonal(me:"@me:test"))
        XCTAssertFalse(room.canManagePersonal(me:"@peer:test"))
        room.state["m.room.power_levels|"] = .object(["content":.object(["users_default":.number(0)])])
        XCTAssertFalse(room.canManagePersonal(me:"@me:test"))
    }
    private func personalChannelModel() async throws -> HomeModel {
        let raw = try await api().request("/_matrix/client/v3/rooms/!personal:test/state",allowArray:true)
        var room = HomeRoom(id:"!personal:test")
        room.merge(.object(["state":.object(["events":raw])]))
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        model.rooms[room.id] = room
        return model
    }
    func testCreatorDeletesPersonalChannelAfterRemovingEveryMember() async throws {
        recorder.clear()
        let model = try await personalChannelModel()
        let room = try XCTUnwrap(model.rooms["!personal:test"])
        XCTAssertTrue(room.canLeaveChannel(me:"@me:test"))
        XCTAssertTrue(room.canDeleteChannel(me:"@me:test"))
        XCTAssertFalse(room.canDeleteChannel(me:"@peer:test"))
        let deleted = await model.deleteChannel(room.id)
        XCTAssertTrue(deleted)
        XCTAssertNil(model.rooms[room.id])
        let posts = recorder.snapshot().filter { $0.httpMethod == "POST" }.map { $0.url!.path }
        let base = "/_matrix/client/v3/rooms/!personal:test/"
        XCTAssertEqual(posts.filter { $0 == base + "kick" }.count, 2, "Joined and invited members are removed; the creator and departed members are not")
        let kicked = recorder.snapshot().filter { $0.url?.path == base + "kick" }.compactMap { request -> String? in
            var bytes = request.httpBody ?? Data()
            if bytes.isEmpty, let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }
                var buffer = [UInt8](repeating:0,count:4096)
                while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
            }
            return ((try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any])?["user_id"] as? String
        }
        XCTAssertEqual(Set(kicked), ["@peer:test", "@guest:test"])
        let leave = try XCTUnwrap(posts.firstIndex(of: base + "leave"))
        XCTAssertLessThan(try XCTUnwrap(posts.lastIndex(of: base + "kick")), leave, "Members are removed before the creator leaves")
        XCTAssertGreaterThan(try XCTUnwrap(posts.firstIndex(of: base + "forget")), leave)
    }
    func testLeavingAChannelForgetsItWithoutRemovingOthers() async throws {
        recorder.clear()
        let model = try await personalChannelModel()
        let left = await model.leaveChannel("!personal:test")
        XCTAssertTrue(left)
        XCTAssertNil(model.rooms["!personal:test"])
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/kick") == true })
        XCTAssertTrue(recorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!personal:test/forget" && $0.httpMethod == "POST" })
    }
    private func mainAIChannelModel(channelActions: Bool = true) async throws -> HomeModel {
        let model = try await personalChannelModel()
        model.rooms["!personal:test"]?.state["m.room.name|"] = .object(["content": .object(["name": .string("Trip")])])
        var workspaceChannel = HomeRoom(id:"!org:test")
        workspaceChannel.state = [
            "m.room.create|": .object(["sender": .string("@service:test"), "content": .object(["co.guduu.kind": .string("channel"), "co.guduu.organization": .string("!workspace:test")])]),
            "m.room.member|@me:test": .object(["content": .object(["membership": .string("join")])]),
            "m.room.name|": .object(["content": .object(["name": .string("Team")])])]
        model.rooms[workspaceChannel.id] = workspaceChannel
        var direct = HomeRoom(id:"!dm:test")
        direct.state = [
            "m.room.create|": .object(["sender": .string("@me:test"), "content": .object(["co.guduu.kind": .string("direct.v1")])]),
            "m.room.member|@me:test": .object(["content": .object(["membership": .string("join")])])]
        model.rooms[direct.id] = direct
        var runtime: [String: NodeJSON] = ["surface_context_version": .number(3)]
        if channelActions { runtime["channel_actions_version"] = .number(1) }
        model.ai = .object(["thread": .string("thread"), "revision": .string("rev"), "runtime": .object(runtime)])
        model.nativeIdeaActions = ["app.idea_edit", "app.idea_delete"]
        model.nativeActionThread = "thread"; model.nativeActionIssuedAt = Date()
        return model
    }
    private func channelCard(_ model: HomeModel, room: String, name: String) -> [String: NodeJSON] {
        ["context": .string(model.nativeActionContext), "room": .string(room), "name": .string(name)]
    }
    func testMainAISeesJoinedChannelsOnlyWhenTheServerSupportsChannelActions() async throws {
        let older = try await mainAIChannelModel(channelActions: false)
        XCTAssertFalse(older.capabilitySnapshot()["actions"].items.contains(.string("app.channel_leave")))
        XCTAssertEqual(older.capabilitySnapshot()["channels"], .null)
        let model = try await mainAIChannelModel()
        let snapshot = model.capabilitySnapshot()
        XCTAssertEqual(Array(snapshot["actions"].items.suffix(2)), [.string("app.channel_leave"), .string("app.channel_delete")])
        XCTAssertEqual(snapshot["channels"]["version"], .number(1))
        let items = snapshot["channels"]["items"].items
        XCTAssertEqual(items.map { $0["room"].text }, ["!org:test", "!personal:test"], "Joined channels only, never direct chats")
        XCTAssertEqual(items.map { $0["name"].text }, ["Team", "Trip"])
        XCTAssertEqual(items.map { $0["delete"] }, [.bool(false), .bool(true)], "Only the creator's personal channel can be deleted")
        model.rooms["!personal:test"]?.state["m.room.name|"] = .object(["content": .object(["name": .string(String(repeating: "名", count: 120))])])
        XCTAssertEqual(model.nativeChannels().first { $0.room == "!personal:test" }?.name.unicodeScalars.count, 80)
    }
    func testMainAIChannelLeaveRunsOnlyAfterConfirmationWithTheSameNameAndNeverReplays() async throws {
        recorder.clear()
        let model = try await mainAIChannelModel()
        let leaves = { recorder.snapshot().filter { $0.url?.path.hasSuffix("/leave") == true }.count }
        let unconfirmed = await model.runNativeAction(intent: "app.channel_leave", params: channelCard(model, room: "!personal:test", name: "Trip"), confirmed: false)
        XCTAssertNil(unconfirmed)
        let renamed = await model.runNativeAction(intent: "app.channel_leave", params: channelCard(model, room: "!personal:test", name: "Old name"), confirmed: true)
        XCTAssertNil(renamed)
        let unknown = await model.runNativeAction(intent: "app.channel_leave", params: channelCard(model, room: "!dm:test", name: "Channel"), confirmed: true)
        XCTAssertNil(unknown)
        var extra = channelCard(model, room: "!personal:test", name: "Trip"); extra["delete"] = .bool(true)
        let invalid = await model.runNativeAction(intent: "app.channel_leave", params: extra, confirmed: true)
        XCTAssertNil(invalid)
        XCTAssertEqual(leaves(), 0)
        let card = channelCard(model, room: "!personal:test", name: "Trip")
        let result = await model.runNativeAction(intent: "app.channel_leave", params: card, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        XCTAssertNil(model.rooms["!personal:test"], "Verified only once sync no longer lists the room")
        XCTAssertFalse(recorder.snapshot().contains { $0.url?.path.hasSuffix("/kick") == true }, "Leaving removes nobody else")
        let replay = await model.runNativeAction(intent: "app.channel_leave", params: card, confirmed: true)
        XCTAssertNil(replay)
        XCTAssertEqual(leaves(), 1)
    }
    func testMainAIDeletesOnlyThePersonalChannelThisAccountCreated() async throws {
        recorder.clear()
        let model = try await mainAIChannelModel()
        let workspace = await model.runNativeAction(intent: "app.channel_delete", params: channelCard(model, room: "!org:test", name: "Team"), confirmed: true)
        XCTAssertNil(workspace)
        XCTAssertNotNil(model.rooms["!org:test"])
        XCTAssertFalse(recorder.snapshot().contains { $0.httpMethod == "POST" && $0.url?.path.contains("/rooms/") == true })
        let deleted = await model.runNativeAction(intent: "app.channel_delete", params: channelCard(model, room: "!personal:test", name: "Trip"), confirmed: true)
        XCTAssertEqual(deleted?["status"].text, "verified")
        XCTAssertNil(model.rooms["!personal:test"])
        XCTAssertEqual(recorder.snapshot().filter { $0.url?.path == "/_matrix/client/v3/rooms/!personal:test/kick" }.count, 2)
    }
    func testChannelCommandAcceptsOnlyRoomAndName() {
        XCTAssertNoThrow(try NativeChannelCommand(intent: "app.channel_delete", params: ["room": .string("!a:test"), "name": .string("A")]))
        for params: [String: NodeJSON] in [["room": .string("a:test"), "name": .string("A")], ["room": .string("!a/b"), "name": .string("A")],
                                          ["room": .string("!a:test"), "name": .string(" ")], ["room": .string("!a:test"), "name": .string(String(repeating: "x", count: 81))],
                                          ["room": .string("!a:test")], ["room": .string("!a:test"), "name": .string("A"), "extra": .string("x")]] {
            XCTAssertThrowsError(try NativeChannelCommand(intent: "app.channel_leave", params: params))
        }
        XCTAssertThrowsError(try NativeChannelCommand(intent: "app.idea_delete", params: ["room": .string("!a:test"), "name": .string("A")]))
    }
    func testWorkspaceAndDirectRoomsOfferNoChannelDeletion() {
        var workspaceChannel = HomeRoom(id:"!org:test")
        workspaceChannel.state = [
            "m.room.create|": .object(["sender": .string("@service:test"), "content": .object(["co.guduu.kind": .string("channel"), "co.guduu.organization": .string("!workspace:test")])]),
            "m.room.member|@me:test": .object(["content": .object(["membership": .string("join")])])]
        XCTAssertTrue(workspaceChannel.canLeaveChannel(me:"@me:test"))
        XCTAssertFalse(workspaceChannel.canDeleteChannel(me:"@me:test"))
        var direct = HomeRoom(id:"!dm:test")
        direct.state = [
            "m.room.create|": .object(["sender": .string("@me:test"), "content": .object(["co.guduu.kind": .string("direct.v1")])]),
            "m.room.member|@me:test": .object(["content": .object(["membership": .string("join")])])]
        XCTAssertFalse(direct.canLeaveChannel(me:"@me:test"))
        XCTAssertFalse(direct.canDeleteChannel(me:"@me:test"))
    }
    func testDirectCreationRequiresAcceptedFriendship() async {
        recorder.clear()
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        let result = await model.startDirect("@peer:test")
        XCTAssertFalse(result); XCTAssertTrue(recorder.created().isEmpty)
    }
    func testTabChangeClearsUnrelatedErrors() async {
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:CredentialStore(service:UUID().uuidString))
        model.error = "old"; model.resourceError = "old resource"
        await model.loadResource("Ideas")
        XCTAssertNil(model.error); XCTAssertNil(model.resourceError)
        XCTAssertFalse(model.resourceLoading)
    }
    func testProfileRoomLoadAndExplicitSendUseLiveContracts() async throws {
        recorder.clear()
        let store = CredentialStore(service:"co.guduu.home.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        await model.loadProfile(); await model.refreshAI(); await model.sync()
        XCTAssertTrue(model.profileLoaded)
        XCTAssertEqual(model.number,"123456789012")
        XCTAssertEqual(model.sortedRooms.first?.title(me:"@me:test"),"Notes")
        model.openRoom("!room:test"); model.writeDraft("Hello")
        XCTAssertTrue(model.canSend)
        await model.send()
        XCTAssertNil(model.error); XCTAssertEqual(model.draft,"")
        XCTAssertTrue(model.pending.isEmpty)
        let sends = recorder.snapshot().filter { $0.url!.path.contains("/send/m.room.message/") }
        XCTAssertEqual(sends.count,1); XCTAssertEqual(sends.first?.httpMethod,"PUT")
        XCTAssertTrue(recorder.snapshot().allSatisfy { $0.value(forHTTPHeaderField:"Cookie") == nil })
        for suffix in ["drafts","outbox","ideas"] { try store.remove(account:"https://app.guduu.co|@me:test|D|" + suffix) }
    }
    func testAuthenticatedChatDoesNotRequireNicknameOrProfileLoad() async throws {
        let store = CredentialStore(service:"co.guduu.home.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        await model.refreshAI()
        model.writeDraft("Ready")
        // Profile retrieval may still be pending or unavailable after authentication.
        XCTAssertFalse(model.profileLoaded)
        for name in ["", "@me:test", "guduu123456789012", "Alice"] {
            model.profileName = name
            XCTAssertTrue(model.canSend, "Optional nickname must not gate authenticated chat")
        }
        for suffix in ["drafts","outbox","ideas"] { try store.remove(account:"https://app.guduu.co|@me:test|D|" + suffix) }
    }
    func testEncryptedAndAnnouncementRoomsCannotSend() throws {
        var room = HomeRoom(id:"!room:test")
        room.merge(try json(#"{"state":{"events":[{"type":"m.room.create","state_key":"","content":{}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.power_levels","state_key":"","content":{"events_default":50}}]}}"#))
        XCTAssertFalse(room.canSend(me:"@me:test"))
        room.state["m.room.power_levels|"] = try json(#"{"content":{"users":{"@me:test":100}}}"#)
        XCTAssertTrue(room.canSend(me:"@me:test"))
        room.state["m.room.encryption|"] = .object([:])
        XCTAssertFalse(room.canSend(me:"@me:test"))
    }
    func testIncrementalRedactionRemovesPreviouslyLoadedText() throws {
        var room = HomeRoom(id:"!room:test")
        room.append([try json(#"{"event_id":"$one","type":"m.room.message","content":{"body":"private"}}"#)])
        room.append([try json(#"{"event_id":"$redact","type":"m.room.redaction","content":{"redacts":"$one"}}"#)])
        XCTAssertEqual(room.events.first?["content"]["body"].text,"")
    }
    func testDraftsAreSeparatedByConversationAndAccount() async throws {
        let store = CredentialStore(service:"co.guduu.home.tests." + UUID().uuidString)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        await model.refreshAI(); model.writeDraft("private draft")
        let restored = HomeModel(userID:"@me:test",deviceID:"D",api:api(),store:store)
        await restored.refreshAI(); XCTAssertEqual(restored.draft,"private draft")
        let other = HomeModel(userID:"@other:test",deviceID:"D",api:api(),store:store)
        XCTAssertTrue(other.drafts.isEmpty)
        for suffix in ["drafts","outbox","ideas"] { try store.remove(account:"https://app.guduu.co|@me:test|D|" + suffix) }
    }
    func testEditsRequireSameSenderAndExpiredMessagesAreHidden() throws {
        var room = HomeRoom(id:"!room:test")
        room.append([
            try json(#"{"event_id":"$one","sender":"@a:test","type":"m.room.message","content":{"body":"original"}}"#),
            try json(#"{"event_id":"$edit","sender":"@b:test","type":"m.room.message","content":{"body":"edit","m.new_content":{"body":"forged"},"m.relates_to":{"rel_type":"m.replace","event_id":"$one"}}}"#),
            try json(#"{"event_id":"$expired","type":"m.room.message","content":{"body":"expired","org.matrix.self_destruct_after":1000}}"#)
        ])
        XCTAssertEqual(room.messages().map { $0["content"]["body"].text },["original"])
    }
    func testMFARecoveryCodeIsNotAnEmailCode() throws {
        let html = #"<form method=post action='/login/mfa'><input type=hidden name=csrf value=x><input name=code required><button>Verify</button></form>"#
        let page = try NativeAuthPage.parse(html,at:AuthConfiguration.production.origin,configuration:.production)
        XCTAssertEqual(page.actions.first?.fields.first?.kind,"mfa")
    }
}

final class ChatFileTests: XCTestCase {
    private func json(_ value: String) throws -> NodeJSON { try JSONDecoder().decode(NodeJSON.self, from: Data(value.utf8)) }
    func testProjectionKeepsBundlesPDFAndUploadsWithoutEditSourceDuplicates() throws {
        let turns = try json(#"[{"id":"one","generated_file":{"name":"original.txt"},"exported_pdf":{"name":"original.pdf"},"attachments":[{"id":"a","name":"upload.txt","original_available":true},{"id":"b","name":"edit.txt","source_turn":"old"}]},{"id":"two","file_bundle":[{"generated_file":{"name":"one.docx"}},{"generated_file":{"name":"two.xlsx"},"exported_pdf":{"name":"two.pdf"}}]}]"#).items
        let files = ChatFile.collect(turns)
        XCTAssertEqual(files.map(\.name), ["one.docx","two.xlsx","two.pdf","original.txt","original.pdf","upload.txt"])
        XCTAssertEqual(Set(files.map(\.id)).count, 6)
        XCTAssertEqual(files[1].index, 1)
        XCTAssertTrue(files[2].pdf)
        XCTAssertTrue(files[5].upload)
    }
    func testDownloadRejectsWrongConversationTamperedBytesAndBundleIndex() throws {
        let digest = "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
        let value = try json("{\"name\":\"note.txt\",\"size\":5,\"digest\":\"\(digest)\"}")
        let file = ChatFile(turn:"turn",index:nil,pdf:false,upload:false,value:value)
        let response = try json("{\"generated_download\":{\"name\":\"note.txt\",\"size\":5,\"digest\":\"\(digest)\",\"content\":\"hello\",\"thread\":\"thread\",\"turn\":\"turn\"}}")
        XCTAssertEqual(try file.verifiedBytes(response,thread:"thread"), Data("hello".utf8))
        XCTAssertThrowsError(try file.verifiedBytes(response,thread:"other"))
        var bad = response["generated_download"].dictionary; bad["content"] = .string("wrong")
        XCTAssertThrowsError(try file.verifiedBytes(.object(["generated_download":.object(bad)]),thread:"thread"))
        bad = response["generated_download"].dictionary; bad["file_index"] = .number(1)
        XCTAssertThrowsError(try file.verifiedBytes(.object(["generated_download":.object(bad)]),thread:"thread"))
    }
}

final class ConversationRenderingTests: XCTestCase {
    func testReplyKeepsStructuralBlocksAndOriginalText() {
        let source = "Intro\n\nNext\n## Heading\n- First\n- Second\n> Quote\n> More\n---\n~~~swift\n  let n = 1\n~~~\nLast"
        let blocks = ConversationBlock.parse(source)
        XCTAssertEqual(blocks.map(\.kind), ["paragraph", "paragraph", "heading", "list", "list", "quote", "rule", "code", "paragraph"])
        XCTAssertEqual(blocks.map(\.text), ["Intro", "Next", "Heading", "First", "Second", "Quote\nMore", "", "  let n = 1", "Last"])
    }

    func testListItemKeepsItsTextAndNesting() {
        let source = "- **Title**\n  Details\nmore\n\n  Second part\n  - Child\n    1. Grandchild\n- Next\n\nAfter"
        let blocks = ConversationBlock.parse(source)
        XCTAssertEqual(blocks.map(\.kind), ["list", "list", "list", "list", "paragraph"])
        XCTAssertEqual(blocks.map(\.level), [0, 1, 2, 0, 0])
        XCTAssertEqual(blocks.map(\.text), ["**Title**\nDetails\nmore\nSecond part", "Child", "Grandchild", "Next", "After"])
        XCTAssertEqual(ConversationBlock.parse("1. One\n    - Child\n2. Two").map(\.level), [0, 1, 0])
    }

    func testTableIsParsedAndAnUnfinishedOneStaysText() {
        let blocks = ConversationBlock.parse("Before\n| A | B |\n|---|:-:|\n| 1 | x \\| y |\n| 2 |\n\nAfter")
        XCTAssertEqual(blocks.map(\.kind), ["paragraph", "table", "paragraph"])
        XCTAssertEqual(blocks[1].cells, [["A", "B"], ["1", "x | y"], ["2", ""]])
        XCTAssertEqual(ConversationBlock.parse("| A | B |").map(\.kind), ["paragraph"])
        XCTAssertEqual(ConversationBlock.parse("a | b").map(\.kind), ["paragraph"])
    }

    func testInlineLinksEmphasisAndCode() throws {
        let text = ConversationInline.styled("**進度** [詳情](https://example.org/1) `value` `**raw** https://example.org/raw`")
        XCTAssertEqual(String(text.characters), "進度 詳情 value **raw** https://example.org/raw")
        XCTAssertEqual(text.runs.compactMap { $0.link?.absoluteString }, ["https://example.org/1"])
        XCTAssertTrue(text.runs.contains { $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true })
        XCTAssertTrue(text.runs.contains { $0.inlinePresentationIntent?.contains(.code) == true })
    }

    func testPlainAddressBecomesALinkWithoutTheTextAfterIt() {
        let text = ConversationInline.styled("看 https://example.org/a_b?c=1，或 (https://example.org/x_(y)). 完")
        XCTAssertEqual(text.runs.compactMap { $0.link?.absoluteString }, ["https://example.org/a_b?c=1", "https://example.org/x_(y)"])
        XCTAssertEqual(String(text.characters), "看 https://example.org/a_b?c=1，或 (https://example.org/x_(y)). 完")
        let marked = ConversationInline.styled("[https://example.org/shown](https://example.org/target)")
        XCTAssertEqual(marked.runs.compactMap { $0.link?.absoluteString }, ["https://example.org/target"])
    }

    func testOnlyWebAndMailLinksCanBeOpened() {
        let text = ConversationInline.styled("[a](javascript:alert(1)) [b](file:///etc/hosts) [c](tel:1) [d](guduu://x) [e](relative) [f](mailto:a@example.org)")
        XCTAssertEqual(text.runs.compactMap { $0.link?.absoluteString }, ["mailto:a@example.org"])
        XCTAssertEqual(String(text.characters), "a b c d e f")
    }

    func testStrongEmphasisClosesBeforeChineseText() {
        func strong(_ value: String) -> [String] {
            let text = ConversationInline.styled(value)
            return text.runs.filter { $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true }.map { String(text[$0.range].characters) }
        }
        XCTAssertEqual(strong("**重點：**內容，再看**「第二點」**結尾"), ["重點：", "「第二點」"])
        XCTAssertEqual(String(ConversationInline.styled("**重點：**內容").characters), "重點：內容")
        XCTAssertEqual(strong("**[連結](https://example.org)：**後文 `**code**` \\**x**"), ["連結", "："])
        XCTAssertEqual(strong("**open"), [])
        XCTAssertEqual(String(ConversationInline.styled("**open").characters), "**open")
        XCTAssertEqual(String(ConversationInline.styled("a ** b ** c").characters), "a ** b ** c")
    }

    func testPrivateMessageNeedsNoReviewButChannelDoes() {
        func room(_ kind: String) -> HomeRoom {
            var room = HomeRoom(id: "!r:example.org")
            room.state["m.room.create|"] = .object(["type": .string("m.room.create"), "content": .object(["co.guduu.kind": .string(kind)])])
            return room
        }
        XCTAssertTrue(room("direct.v1").sendsWithoutReview)
        XCTAssertFalse(room("personal").sendsWithoutReview)
        XCTAssertFalse(room("organization").sendsWithoutReview)
    }

    func testFencedCodeKeepsIndentationAndMarkdownLiteral() {
        let value = "Intro\n\n````swift\n  let x = \"**literal**\"\n```\n# not a heading\n````\n\nAfter"
        let blocks = ConversationBlock.parse(value)
        XCTAssertEqual(blocks.map(\.kind), ["paragraph", "code", "paragraph"])
        XCTAssertEqual(blocks[1].text, "  let x = \"**literal**\"\n```\n# not a heading")
        XCTAssertEqual(blocks[1].marker, "swift")
        XCTAssertEqual(blocks.last?.text, "After")
    }
    func testIncompleteReplyKeepsUnclosedCodeVisible() {
        let blocks = ConversationBlock.parse("## Example\n\n- first\n2. second\n\n```python\n  print('hello')")
        XCTAssertEqual(blocks.map(\.kind), ["heading", "list", "list", "code"])
        XCTAssertEqual(blocks.last?.text, "  print('hello')")
        XCTAssertEqual(blocks[2].marker, "2.")
    }
}

private final class ComposerFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let count = stream.read(&buffer, maxLength: buffer.count); if count <= 0 { break }; bytes.append(contentsOf: buffer.prefix(count)) }
        }
        var recorded = request; recorded.httpBody = bytes; recorder.append(recorded)
        let input = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] ?? [:]
        let uploads = recorder.snapshot().compactMap { row -> [String: Any]? in
            guard let bytes = row.httpBody, let body = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any],
                  body["action"] as? String == "attachment_upload", body["name"] as? String != "bad.pdf" else { return nil }
            return ["id":body["id"]!, "name":body["name"]!, "kind":"text", "size":4]
        }
        var payload: [String: Any] = ["thread":"thread", "revision":"next", "can_send":true, "turns":[], "attachments":uploads]
        let failed = input["name"] as? String == "bad.pdf"
        if failed { payload = ["error":"ATTACHMENT_INVALID"] }
        else if input["action"] as? String == "send" {
            payload["turns"] = [["id":input["id"]!, "text":input["text"]!, "status":"succeeded", "reply":"Fixture reply"]]
            payload["attachments"] = []
        }
        if input["action"] as? String == "personal_library_file" {
            let source = input["turn"] as? String ?? ""
            payload = ["library_download": ["thread": input["thread"]!, "turn": source, "kind": input["kind"]!, "index": input["index"]!,
                        "name": "note.md", "original_name": "note.md", "rendition": source == "copy" ? "extracted_text" : "original",
                        "size": 5, "encoding": "base64", "content": source == "corrupt" ? "d3Jvbmc=" : "aGVsbG8=",
                        "digest": "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"]]
        }
        let data = try! JSONSerialization.data(withJSONObject: payload)
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: failed ? 400 : 200, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

/// Loses the reply to every send; reads answer with whatever the node has by then.
private final class LostReplyProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var nodeHasMessage = false
    nonisolated(unsafe) static var readsFail = false
    nonisolated(unsafe) static var posts = 0
    nonisolated(unsafe) static var holdSend: DispatchSemaphore?
    /// The node answers the send with 401 after committing it (sign-in recheck at the end).
    nonisolated(unsafe) static var lateSignIn = false
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if request.httpMethod == "POST" {
            Self.posts += 1
            if Self.lateSignIn {
                Self.nodeHasMessage = true
                let data = Data(#"{"error":"LOGIN_REQUIRED"}"#.utf8)
                client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
                client?.urlProtocol(self, didLoad: data); client?.urlProtocolDidFinishLoading(self)
                return
            }
            guard let hold = Self.holdSend else { return lose() }
            DispatchQueue.global().async { hold.wait(); self.lose() }
            return
        }
        if Self.readsFail { return lose() }
        let turns: [[String: Any]] = Self.nodeHasMessage ? [["id": "sent1", "text": "Hello", "status": "pending"]] : []
        let data = try! JSONSerialization.data(withJSONObject: ["thread": "thread", "revision": "next", "can_send": true, "turns": turns] as [String: Any])
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data); client?.urlProtocolDidFinishLoading(self)
    }
    private func lose() { client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)) }
    override func stopLoading() {}
}

@MainActor final class LostReplyTests: XCTestCase {
    private func makeModel(nodeHasMessage: Bool, readsFail: Bool = false) throws -> HomeModel {
        LostReplyProtocol.nodeHasMessage = nodeHasMessage; LostReplyProtocol.readsFail = readsFail
        LostReplyProtocol.posts = 0; LostReplyProtocol.holdSend = nil; LostReplyProtocol.lateSignIn = false
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [LostReplyProtocol.self], credentials: { session }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: session.userID, deviceID: "D", api: api, store: CredentialStore(service: "co.guduu.lostreply.tests." + UUID().uuidString), attachmentDirectory: FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString))
        model.ai = try JSONDecoder().decode(NodeJSON.self, from: Data(#"{"thread":"thread","revision":"r1","can_send":true,"turns":[]}"#.utf8))
        model.pending["ai:thread"] = HomePending(id: "sent1", destination: "ai:thread", text: "Hello")
        return model
    }
    func testLostReplyLeavesNoWarningWhenTheNodeHasTheMessage() async throws {
        let model = try makeModel(nodeHasMessage: true); defer { model.shutdown() }
        await model.retryAI()
        XCTAssertNil(model.error)
        XCTAssertTrue(model.pending.isEmpty)
        XCTAssertTrue(model.hasActiveAIWork, "Polling must continue until the reply is read")
        XCTAssertEqual(LostReplyProtocol.posts, 1)
    }
    func testReplyLostAfterAPollConfirmedTheMessageShowsNothing() async throws {
        let model = try makeModel(nodeHasMessage: true); defer { model.shutdown() }
        let hold = DispatchSemaphore(value: 0); LostReplyProtocol.holdSend = hold
        let send = Task { await model.retryAI() }
        while LostReplyProtocol.posts == 0 { try await Task.sleep(for: .milliseconds(5)) }
        await model.refreshAI()
        XCTAssertTrue(model.pending.isEmpty)
        LostReplyProtocol.readsFail = true
        hold.signal(); await send.value
        XCTAssertNil(model.error)
        XCTAssertEqual(LostReplyProtocol.posts, 1)
    }
    func testUnsettledDeliveryIsCheckedThenReportedAndClearsLater() async throws {
        let model = try makeModel(nodeHasMessage: false, readsFail: true); defer { model.shutdown() }
        await model.retryAI()
        XCTAssertEqual(model.error, HomeModel.checkingDelivery)
        XCTAssertEqual(model.pending["ai:thread"]?.id, "sent1")
        LostReplyProtocol.readsFail = false
        await model.refreshAI()
        XCTAssertEqual(model.error, HomeModel.deliveryUnconfirmed)
        XCTAssertNotNil(model.pending["ai:thread"])
        LostReplyProtocol.nodeHasMessage = true
        await model.refreshAI()
        XCTAssertNil(model.error)
        XCTAssertTrue(model.pending.isEmpty)
        XCTAssertEqual(LostReplyProtocol.posts, 1, "Reading the result never sends again")
    }
    func testSignInRecheckAfterTheReplyIsReconciledNotReturnedToTheComposer() async throws {
        let model = try makeModel(nodeHasMessage: false); defer { model.shutdown() }
        LostReplyProtocol.lateSignIn = true
        await model.retryAI()
        XCTAssertTrue(model.pending.isEmpty, "The node has the message, so it counts as sent")
        XCTAssertNil(model.error)
        XCTAssertNotEqual(model.draft, "Hello", "The sent text is not put back into the composer")
        XCTAssertEqual(LostReplyProtocol.posts, 1, "Nothing is sent again")
    }
    func testAReadKeepsUnrelatedErrors() async throws {
        let model = try makeModel(nodeHasMessage: true); defer { model.shutdown() }
        model.error = "Service unavailable. Try refreshing later."
        await model.refreshAI()
        XCTAssertTrue(model.pending.isEmpty)
        XCTAssertEqual(model.error, "Service unavailable. Try refreshing later.")
    }
    func testDeliveryNoticesAreTranslated() {
        for key in [HomeModel.checkingDelivery, HomeModel.deliveryUnconfirmed] {
            XCTAssertEqual(HomeCopy.text(key, language: "en"), key)
            for language in ["zh-Hant", "ja", "ko"] { XCTAssertNotEqual(HomeCopy.text(key, language: language), key, language) }
        }
    }
}

@MainActor final class ComposerAttachmentTests: XCTestCase {
    private func makeModel(directory: URL = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)) throws -> HomeModel {
        let session = AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture-access",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses:[ComposerFixtureProtocol.self],credentials:{ session },stillCurrent:{$0 == "@me:test"})
        let model = HomeModel(userID:session.userID,deviceID:"D",api:api,store:CredentialStore(service:"co.guduu.composer.tests." + UUID().uuidString), attachmentDirectory: directory)
        model.ai = try JSONDecoder().decode(NodeJSON.self,from:Data(#"{"thread":"thread","revision":"r1","can_send":true,"attachments":[],"turns":[]}"#.utf8))
        return model
    }
    func testUnconfirmedMainAIMessageRetriesOnceWithTheSameID() async throws {
        recorder.clear()
        let model = try makeModel(); defer { model.shutdown() }
        model.pending["ai:thread"] = HomePending(id: "unconfirmed1", destination: "ai:thread", text: "Open the page")
        await model.retryAI()
        let bodies = try recorder.snapshot().map { try JSONDecoder().decode(NodeJSON.self, from: $0.httpBody!) }
        XCTAssertEqual(bodies.map { $0["action"].text }, ["send"])
        XCTAssertEqual(bodies.first?["id"].text, "unconfirmed1")
        XCTAssertEqual(bodies.first?["text"].text, "Open the page")
        XCTAssertTrue(model.pending.isEmpty)
        // Nothing left to retry, and a channel retry never sends a Main AI message.
        await model.retryAI(); await model.retryRoom()
        XCTAssertEqual(recorder.snapshot().count, 1)
    }
    func testLibraryOriginalStagesDurablyWithoutUploadOrSendAndPreservesDraft() async throws {
        recorder.clear()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = try makeModel(directory: directory); defer { model.shutdown() }
        model.writeDraft("Keep this draft")
        model.selectedTab = "Library"
        let old = try ComposerFile(name: "other.md", data: Data("existing".utf8))
        XCTAssertTrue(model.stageFiles([old], thread: "thread"))
        let added = await model.attachLibraryOriginal(thread: "old-thread", turn: "original", kind: "uploads", index: 0, name: "note.md")
        XCTAssertTrue(added)
        XCTAssertEqual(model.draft, "Keep this draft")
        XCTAssertEqual(model.selectedTab, "Main chat")
        XCTAssertEqual(model.stagedFiles.map(\.name), ["other.md", "note.md"])
        XCTAssertEqual(model.stagedFiles.last?.data, Data("hello".utf8))
        let restored = try makeModel(directory: directory); defer { restored.shutdown() }
        XCTAssertEqual(restored.stagedFiles.map(\.id), model.stagedFiles.map(\.id))
        let requests = try recorder.snapshot().compactMap(\.httpBody).map { try JSONDecoder().decode(NodeJSON.self, from: $0) }
        XCTAssertEqual(requests.map { $0["action"].text }, ["personal_library_file"])
    }
    func testLibraryOriginalRejectsCopiesCorruptionAndWrongNameWithoutDraftChanges() async throws {
        recorder.clear()
        let model = try makeModel(); defer { model.shutdown() }
        model.writeDraft("Keep")
        for (turn, name) in [("copy", "note.md"), ("corrupt", "note.md"), ("original", "wrong.md")] {
            let added = await model.attachLibraryOriginal(thread: "old-thread", turn: turn, kind: "uploads", index: 0, name: name)
            XCTAssertFalse(added); XCTAssertTrue(model.stagedFiles.isEmpty)
            XCTAssertEqual(model.draft, "Keep"); XCTAssertFalse(model.attachmentBusy)
        }
    }
    func testLibraryOriginalCannotStageIntoRoomOrFullDraft() async throws {
        recorder.clear()
        let model = try makeModel(); defer { model.shutdown() }
        model.selectedRoom = "!room:test"
        let roomAdded = await model.attachLibraryOriginal(thread: "old", turn: "original", kind: "uploads", index: 0, name: "note.md")
        XCTAssertFalse(roomAdded)
        model.selectedRoom = nil
        let files = try (0..<9).map { try ComposerFile(name: "file\($0).md", data: Data("hi".utf8)) }
        XCTAssertTrue(model.stageFiles(files, thread: "thread"))
        let fullAdded = await model.attachLibraryOriginal(thread: "old", turn: "original", kind: "uploads", index: 0, name: "note.md")
        XCTAssertFalse(fullAdded); XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testQueuedAIMessageClearsDraftAndAcknowledgementPreservesRetypedText() async throws {
        recorder.clear()
        let model = try makeModel()
        model.writeDraft("\u{68c0}查下我的\u{90ae}箱")
        let send = Task { await model.send() }
        for _ in 0..<1000 {
            if !model.pending.isEmpty { break }
            await Task.yield()
        }
        XCTAssertFalse(model.pending.isEmpty)
        XCTAssertEqual(model.draft, "")
        model.writeDraft("\u{68c0}查下我的\u{90ae}箱")
        await send.value
        XCTAssertTrue(model.pending.isEmpty)
        XCTAssertEqual(model.draft, "\u{68c0}查下我的\u{90ae}箱")
    }
    func testMixedDraftIsLocalDurableAndSentAsOneMessage() async throws {
        recorder.clear()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = try makeModel(directory: directory)
        let files = try [ComposerFile(name:"notes.md",data:Data("test".utf8)), ComposerFile(name:"photo.jpg",data:Data([1,2,3])), ComposerFile(name:"brief.pdf",data:Data([4,5,6]))]
        XCTAssertTrue(model.stageFiles(files, thread: "thread"))
        XCTAssertEqual(model.stagedFiles.count, 3)
        XCTAssertTrue(recorder.snapshot().isEmpty)
        let restored = try makeModel(directory: directory)
        XCTAssertEqual(restored.stagedFiles.map(\.id), files.map(\.id))
        restored.writeDraft("Compare these attachments")
        await restored.send()
        let bodies = try recorder.snapshot().compactMap(\.httpBody).filter { !$0.isEmpty }.map { try JSONDecoder().decode(NodeJSON.self,from:$0) }
        XCTAssertEqual(bodies.map { $0["action"].text }, ["attachment_upload","attachment_upload","attachment_upload","send"])
        XCTAssertEqual(Set(bodies.last!["attachments"].items.map(\.text)), Set(files.map(\.id)))
        XCTAssertEqual(bodies.last!["text"].text, "Compare these attachments")
        XCTAssertTrue(restored.stagedFiles.isEmpty)
    }
    func testPartialUploadDoesNotSendAndKeepsWholeDraft() async throws {
        recorder.clear()
        let model = try makeModel()
        let files = try [ComposerFile(name:"ok.md",data:Data("test".utf8)), ComposerFile(name:"bad.pdf",data:Data([1,2,3]))]
        XCTAssertTrue(model.stageFiles(files, thread:"thread"))
        model.writeDraft("Keep this text")
        await model.send()
        XCTAssertEqual(model.stagedFiles.map(\.id), files.map(\.id))
        XCTAssertEqual(model.draft,"Keep this text")
        XCTAssertTrue(model.pending.isEmpty)
        let actions = recorder.snapshot().compactMap(\.httpBody).compactMap { try? JSONDecoder().decode(NodeJSON.self,from:$0) }.map { $0["action"].text }
        XCTAssertFalse(actions.contains("send"))
        XCTAssertFalse(model.sendingBatch)
    }
    func testMissingPairingPreservesDraftAndAttachmentsWithoutSending() async throws {
        for stateName in ["pending", "expired", "revoked", "paired"] {
            recorder.clear()
            let model = try makeModel()
            defer { model.shutdown() }
            let file = try ComposerFile(name: "draft.txt", data: Data("Keep local".utf8))
            XCTAssertTrue(model.stageFiles([file], thread: "thread"))
            var state = model.ai.dictionary
            state["runtime"] = .object(["current_conversation_send": .bool(true), "private_context_send": .bool(true)])
            // Even a server-side paired record cannot authorize a missing local key.
            state["privacy_pairing"] = .object(["required": .bool(true), "devices": .array([
                .object(["device": .string(model.privacyDeviceID), "state": .string(stateName),
                         "fingerprint": .string(String(repeating: "a", count: 64))])
            ])])
            model.ai = .object(state)
            model.writeDraft("Keep this question")
            XCTAssertTrue(model.needsPrivacyDevicePairing)
            XCTAssertFalse(model.canSend)
            await model.send()
            XCTAssertEqual(model.draft, "Keep this question")
            XCTAssertEqual(model.stagedFiles.map(\.id), [file.id])
            XCTAssertTrue(model.pending.isEmpty)
            XCTAssertTrue(recorder.snapshot().isEmpty)
        }
    }
    func testOnlyFreshPlainSendOnCapableNodeCarriesConversationScope() async throws {
        for (capable, strict) in [(true,false), (true,true), (false,false)] {
            recorder.clear()
            let model = try makeModel()
            let previous = model.strictSendReview
            defer { model.strictSendReview = previous }
            model.strictSendReview = strict
            var state = model.ai.dictionary
            state["runtime"] = .object(["current_conversation_send":.bool(capable)])
            model.ai = .object(state)
            model.writeDraft("hello")
            await model.send()
            let bodies = try recorder.snapshot().compactMap(\.httpBody).map { try JSONDecoder().decode(NodeJSON.self,from:$0) }
            let send = try XCTUnwrap(bodies.first { $0["action"].text == "send" })
            XCTAssertEqual(send["send_scope"].text, capable && !strict ? "current_conversation" : "")
        }
    }

    func testSelectedFileUsesPrivateScopeOnlyOutsideStrictMode() async throws {
        for strict in [false, true] {
            recorder.clear()
            let model = try makeModel()
            let previous = model.strictSendReview
            defer { model.strictSendReview = previous }
            model.strictSendReview = strict
            let file = try ComposerFile(name: "selected.txt", data: Data("Friday".utf8))
            let uploaded = await model.uploadAttachment(file, thread: "thread")
            XCTAssertTrue(uploaded)
            var state = model.ai.dictionary
            state["runtime"] = .object(["current_conversation_send":.bool(true), "private_context_send":.bool(true)])
            model.ai = .object(state)
            model.writeDraft("Read selected file")
            await model.send()
            let bodies = try recorder.snapshot().compactMap(\.httpBody).map { try JSONDecoder().decode(NodeJSON.self, from: $0) }
            let send = try XCTUnwrap(bodies.first { $0["action"].text == "send" })
            XCTAssertEqual(send["attachments"].items.map(\.text), [file.id])
            XCTAssertEqual(send["send_scope"].text, strict ? "" : "private_context")
        }
    }

    func testUploadAttachesExactIDsOnlyWhenUserSends() async throws {
        recorder.clear()
        let model = try makeModel()
        let file = try ComposerFile(name:"fixture.txt",data:Data("test".utf8))
        let uploaded = await model.uploadAttachment(file, thread:"thread")
        XCTAssertTrue(uploaded)
        XCTAssertEqual(recorder.snapshot().count, 1)
        XCTAssertFalse(model.canSend) // No fabricated prompt or automatic AI request.
        var state = model.ai.dictionary
        state["runtime"] = .object(["current_conversation_send":.bool(true)])
        model.ai = .object(state)
        model.writeDraft("Read fixture")
        await model.send()
        let requests = recorder.snapshot()
        let bodies = try requests.map { try JSONDecoder().decode(NodeJSON.self, from: $0.httpBody!) }
        XCTAssertEqual(bodies.map { $0["action"].text }, ["attachment_upload", "send"])
        let send = try XCTUnwrap(bodies.first { $0["action"].text == "send" })
        XCTAssertEqual(send["send_scope"].text, "")
        XCTAssertEqual(send["attachments"].items.map(\.text), [file.id])
        XCTAssertEqual(send["thread"].text, "thread")
        XCTAssertTrue(model.pending.isEmpty)
        XCTAssertEqual(model.draft, "")
    }
    func testNineLocalAttachmentsAllowedAndTenthRejectedWithoutNetwork() throws {
        recorder.clear()
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let model = try makeModel(directory: directory)
        let files = try (0..<9).map { try ComposerFile(name:"sample-\($0).txt",data:Data("sample".utf8)) }
        XCTAssertTrue(model.stageFiles(files,thread:"thread"))
        XCTAssertEqual(model.attachmentCount,9)
        XCTAssertFalse(model.canAttach)
        XCTAssertFalse(model.stageFiles([try ComposerFile(name:"tenth.txt",data:Data([1]))],thread:"thread"))
        XCTAssertEqual(model.stagedFiles.count,9)
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }
    func testWrongThreadAndLimitNeverUpload() async throws {
        recorder.clear()
        let model = try makeModel()
        let file = try ComposerFile(name:"fixture.txt", data:Data("test".utf8))
        let accepted = await model.uploadAttachment(file, thread:"other-thread")
        XCTAssertFalse(accepted)
        XCTAssertTrue(recorder.snapshot().isEmpty)
        model.ai = .object(["thread":.string("thread"), "can_send":.bool(true), "attachments":.array((0..<9).map { .object(["id":.string("file-\($0)")]) }), "turns":.array([])])
        XCTAssertFalse(model.canAttach)
    }
    func testVideoFilesShareTheMixedAttachmentDraftContract() throws {
        for name in ["clip.mp4", "clip.MOV", "clip.m4v"] {
            let file = try ComposerFile(name: name, data: Data([0, 0, 0, 24]))
            XCTAssertEqual(file.name, name)
            XCTAssertEqual(try JSONDecoder().decode(ComposerFile.self, from: JSONEncoder().encode(file)).id, file.id)
        }
        XCTAssertThrowsError(try ComposerFile(name: "clip.mp4", data: Data(count: ComposerFile.limit + 1)))
        XCTAssertThrowsError(try ComposerFile(name: "../clip.mp4", data: Data([1])))
    }

    func testFilesRejectOversizeUnsupportedAndEmpty() throws {
        XCTAssertThrowsError(try ComposerFile(name:"empty.txt",data:Data()))
        XCTAssertThrowsError(try ComposerFile(name:"payload.exe",data:Data([1])))
        XCTAssertThrowsError(try ComposerFile(name:"../escape.txt",data:Data([1])))
        XCTAssertThrowsError(try ComposerFile(name:"large.pdf",data:Data(repeating:0,count:ComposerFile.limit + 1)))
        XCTAssertNoThrow(try ComposerFile(name:"文件.PDF",data:Data([1])))
    }
    func testSuggestionDoesNotOverwriteOrSendAndOldOutboxDecodes() throws {
        recorder.clear()
        let model = try makeModel()
        model.ai = try JSONDecoder().decode(NodeJSON.self,from:Data(#"{"thread":"thread","can_send":true,"turns":[{"id":"t","status":"succeeded","prompt_suggestion":"Explain more"}]}"#.utf8))
        XCTAssertEqual(model.replySuggestion,"Explain more")
        model.writeDraft("Keep my draft")
        model.useSuggestion("Explain more")
        XCTAssertEqual(model.draft,"Keep my draft")
        model.writeDraft(""); model.useSuggestion("Explain more")
        XCTAssertEqual(model.draft,"Explain more")
        XCTAssertTrue(recorder.snapshot().isEmpty)
        let old = try JSONDecoder().decode(HomePending.self,from:Data(#"{"id":"old","destination":"ai:thread","text":"old draft"}"#.utf8))
        XCTAssertNil(old.attachmentIDs)
    }
}

private let channelState = #"[{"type":"m.room.create","state_key":"","sender":"@me:test","content":{"co.guduu.kind":"personal"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@ai:test","content":{"membership":"join"}}]"#
private final class ChannelSendProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request:URLRequest) -> Bool { true }
    override class func canonicalRequest(for request:URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating:0,count:4096)
            while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
        }
        var row = request; row.httpBody = bytes; recorder.append(row)
        let input = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
        let path = request.url!.path
        var status = 200, body = "{}"
        if path.hasSuffix("/state") { body = channelState }
        else if path.contains("/state/m.room.member/") { body = #"{"membership":"join"}"# }
        else if path.contains("/state/m.room.encryption") { status = 404 }
        else if path.contains("/send/m.room.message/") { body = #"{"event_id":"$channel-test-event"}"# }
        else if path.hasSuffix("/sync") { body = #"{"next_batch":"test","rooms":{}}"# }
        else if input["action"] as? String == "personal_channel_directory" {
            body = #"{"channel_identities":[{"owner":"@me:test","user_id":"@ai:test"}]}"#
        } else if input["action"] as? String == "room_memory_extract" {
            body = #"{"room_memory_receipt":{"state":"no_change"}}"#
        } else if input["action"] as? String == "room_memory_list" {
            body = #"{"room_memory":{"room":"!channel:test","revision":"r","enabled":true,"memories":[]}}"#
        } else if path.hasSuffix("/channel-ai") {
            if input["action"] as? String == "natural" {
                // Deliberately lose the mutation response after the server accepted it.
                client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return
            }
            body = #"{"revision":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","personal":true,"can_manage":true,"turns":[{"id":"327ce2a91f14297e0d3facdf546caf4b","status":"succeeded","result":{"reply":"Saved reply","plan":null}}],"execution":null}"#
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class ChannelSendTests: XCTestCase {
    func json(_ value:String) throws -> NodeJSON { try JSONDecoder().decode(NodeJSON.self,from:Data(value.utf8)) }
    func room() throws -> HomeRoom {
        var room = HomeRoom(id:"!channel:test")
        for event in try json(channelState).items { room.state[event["type"].text + "|" + event["state_key"].text] = event }
        return room
    }
    func testSavedResultRecoveryUsesOnlyReadbackEndpoint() async throws {
        recorder.clear()
        let api = HomeAPI(protocolClasses:[ChannelSendProtocol.self],credentials:{ AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600)) },stillCurrent:{$0 == "@me:test"})
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api,store:CredentialStore(service:UUID().uuidString))
        let raw = try json(#"{"turns":[{"id":"327ce2a91f14297e0d3facdf546caf4b","status":"uncertain","result_recoverable":true}]}"#)
        let result = await model.recoverSavedChannelResult(room:"!channel:test",event:"$channel-test-event",raw:raw)
        XCTAssertEqual(result.first?["status"].text,"succeeded")
        let writes = recorder.snapshot().filter { $0.httpMethod == "POST" }
        XCTAssertEqual(writes.count,1)
        let body = try JSONDecoder().decode(NodeJSON.self,from:XCTUnwrap(writes.first?.httpBody))
        XCTAssertEqual(body["action"].text,"recover_result")
        XCTAssertEqual(body["event"].text,"$channel-test-event")
        recorder.clear()
        _ = await model.recoverSavedChannelResult(room:"!channel:test",event:"$different-event",raw:raw)
        _ = await model.recoverSavedChannelResult(room:"!channel:test",event:"$channel-test-event",raw:try json(#"{"turns":[{"id":"327ce2a91f14297e0d3facdf546caf4b","status":"uncertain"}]}"#))
        XCTAssertTrue(recorder.snapshot().isEmpty)
    }

    func testOwnerDispatchMatchesWebAndNeverAddressesOtherIdentityImplicitly() throws {
        var room = try room()
        let identities = try json(#"[{"owner":"@me:test","user_id":"@ai:test"}]"#).items
        XCTAssertEqual(room.personalDispatch(me:"@me:test",text:"hello",identities:identities)?["target"].text,"@ai:test")
        XCTAssertNil(room.personalDispatch(me:"@other:test",text:"hello",identities:identities))
        XCTAssertNil(room.personalDispatch(me:"@me:test",text:"hello",identities:[]))
        room.state["m.room.member|@peer:test"] = try json(#"{"content":{"membership":"join"}}"#)
        XCTAssertNil(room.personalDispatch(me:"@me:test",text:"hello",identities:identities))
        XCTAssertEqual(room.personalDispatch(me:"@me:test",text:"[@AI](https://matrix.to/#/@ai:test) hello",identities:identities)?["text"].text,"hello")
        XCTAssertNil(room.personalDispatch(me:"@me:test",text:"[@Other](https://matrix.to/#/@other:test) hello",identities:identities))
        room.state["co.guduu.channel_expiry.v1|"] = try json(#"{"content":{"mode":"timed"}}"#)
        XCTAssertNil(room.personalDispatch(me:"@me:test",text:"[@AI](https://matrix.to/#/@ai:test) hello",identities:identities))
    }
    func testLostAIResponseReadsReceiptWithoutResendingMessageOrAI() async throws {
        recorder.clear()
        let api = HomeAPI(protocolClasses:[ChannelSendProtocol.self],credentials:{ AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600)) },stillCurrent:{$0 == "@me:test"})
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api,store:CredentialStore(service:"co.guduu.channel.tests." + UUID().uuidString))
        model.rooms["!channel:test"] = try room(); model.selectedRoom = "!channel:test"; model.writeDraft("hello")
        await model.send()
        XCTAssertTrue(model.pending.isEmpty); XCTAssertEqual(model.draft,"")
        XCTAssertEqual(model.channelAIReply(room:"!channel:test",event:"$channel-test-event"),"Saved reply")
        await model.sync(); await model.retryRoom()
        let rows = recorder.snapshot()
        XCTAssertEqual(rows.filter{$0.url!.path.contains("/send/m.room.message/")}.count,1)
        let writes = rows.filter{$0.url!.path.hasSuffix("/channel-ai") && $0.httpMethod == "POST"}
        XCTAssertEqual(writes.count,1)
        let request = try JSONDecoder().decode(NodeJSON.self,from:XCTUnwrap(writes.first?.httpBody))
        XCTAssertEqual(request["event"].text,"$channel-test-event")
        XCTAssertEqual(request["action"].text,"natural")
        let message = try JSONDecoder().decode(NodeJSON.self,from:XCTUnwrap(rows.first{$0.url!.path.contains("/send/m.room.message/")}?.httpBody))
        XCTAssertEqual(message["co.guduu.personal_task_dispatch.v1"]["mode"].text,"semantic")
        XCTAssertEqual(message["co.guduu.personal_task_dispatch.v1"]["target"].text,"@ai:test")
    }

    func testRoomMemoryRunsOnlyAfterConfirmedSendAndUsesEventNotClientText() async throws {
        recorder.clear()
        let api = HomeAPI(protocolClasses:[ChannelSendProtocol.self],credentials:{ AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600)) },stillCurrent:{$0 == "@me:test"})
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api,store:CredentialStore(service:UUID().uuidString))
        model.ai = try json(#"{"runtime":{"room_memory":true}}"#)
        model.rooms["!channel:test"] = try room(); model.selectedRoom = "!channel:test"; model.writeDraft("I prefer concise replies")
        await model.send()
        for _ in 0..<50 {
            if model.roomMemories["!channel:test"] != nil { break }
            try await Task.sleep(for:.milliseconds(20))
        }
        XCTAssertNotNil(model.roomMemories["!channel:test"])
        await model.sync(); await model.retryRoom(); await model.refreshRoomMemories("!channel:test")
        let requests = recorder.snapshot().compactMap { request -> NodeJSON? in
            guard let body = request.httpBody else { return nil }
            return try? JSONDecoder().decode(NodeJSON.self,from:body)
        }.filter { $0["action"].text == "room_memory_extract" }
        XCTAssertEqual(requests.count,1)
        XCTAssertEqual(requests.first?["event"].text,"$channel-test-event")
        XCTAssertEqual(requests.first?["room"].text,"!channel:test")
        XCTAssertEqual(requests.first?["text"],.null)
    }
    func testRoomPetalsPersistIdentityAndAccountLayoutsIndependently() throws {
        let channel = QuickMenuLayout.roomAction(scope: "account-a", id: "!channel:test", name: "Team / \u{9891}道", direct: false)
        let direct = QuickMenuLayout.roomAction(scope: "account-b", id: "!direct:test", name: "Alex", direct: true)
        let a = try XCTUnwrap(QuickMenuLayout.replacing("", slot: 6, action: channel))
        let b = try XCTUnwrap(QuickMenuLayout.replacing("", slot: 6, action: direct))
        var stored = QuickMenuLayout.saving(a, in: "", scope: "account-a")
        stored = QuickMenuLayout.saving(b, in: stored, scope: "account-b")
        XCTAssertEqual(QuickMenuLayout.decode(QuickMenuLayout.scoped(stored, scope: "account-a", fallback: ""))[6], channel)
        XCTAssertEqual(QuickMenuLayout.decode(QuickMenuLayout.scoped(stored, scope: "account-b", fallback: ""))[6], direct)
        XCTAssertEqual(QuickMenuLayout.scoped(stored, scope: "account-c", fallback: "legacy"), "legacy")
        XCTAssertEqual(QuickMenuLayout.roomTarget(channel)?.id, "!channel:test")
        XCTAssertEqual(QuickMenuLayout.title(channel, language: "en"), "Team / \u{9891}道")
        XCTAssertEqual(QuickMenuLayout.icon(direct), "bubble.left.and.bubble.right")
        XCTAssertNil(QuickMenuLayout.replacing(a, slot: 0, action: "room:broken"))
        for action in QuickMenuLayout.actions { XCTAssertNotEqual(QuickMenuLayout.icon(action), "plus") }
    }

    func testCustomPetalsPersistEveryPositionAndUseConfiguredHitTargets() throws {
        var raw = ""
        for slot in 0..<7 {
            raw = try XCTUnwrap(QuickMenuLayout.replacing(raw, slot: slot, action: "Settings"))
            let angle = Double(slot) * 2 * .pi / 7 - .pi / 2
            let point = CGPoint(x: 150 + cos(angle) * 106.5, y: 150 + sin(angle) * 106.5)
            let loaded = QuickMenuLayout.decode(raw)
            XCTAssertEqual(loaded[slot], "Settings")
            XCTAssertEqual(QuickMenuSelection.index(point: point, center: CGPoint(x: 150, y: 150), titles: loaded), slot)
        }
        XCTAssertEqual(QuickMenuLayout.decode(raw), Array(repeating: "Settings", count: 7))
    }

    func testCustomPetalEmptySlotAcceptsDropButDoesNotNavigate() throws {
        let raw = try XCTUnwrap(QuickMenuLayout.replacing("", slot: 0, action: ""))
        let titles = QuickMenuLayout.decode(raw)
        let point = CGPoint(x: 150, y: 43.5), center = CGPoint(x: 150, y: 150)
        XCTAssertNil(QuickMenuSelection.index(point: point, center: center, titles: titles))
        XCTAssertEqual(QuickMenuSelection.index(point: point, center: center, titles: titles, includeEmpty: true), 0)
        XCTAssertNil(QuickMenuSelection.index(point: center, center: center, titles: titles, includeEmpty: true))
        XCTAssertNil(QuickMenuSelection.index(point: .zero, center: center, titles: titles, includeEmpty: true))
    }

    func testPetalEditorFitsPhoneTabletAndDesktopWidths() {
        for width in [272.0, 327.0, 480.0, 650.0, 700.0, 900.0, 1100.0] {
            let metrics = PetalEditorMetrics(width: width)
            XCTAssertLessThanOrEqual(metrics.wheelSize, width)
            if metrics.horizontal {
                XCTAssertGreaterThanOrEqual(width - metrics.wheelSize - 32, 280)
            }
        }
        XCTAssertEqual(PetalEditorMetrics(width: 327).columns, 3)
        XCTAssertEqual(PetalEditorMetrics(width: 650).wheelSize, 400)
        XCTAssertEqual(PetalEditorMetrics(width: 900).columns, 2)
        XCTAssertEqual(PetalEditorMetrics(width: 1100).wheelSize, 480)
    }

    func testPetalDropCoordinatesRespectScaledOffsetWheelAndRejectCenterAndOutside() {
        for side in [272.0, 300.0, 400.0, 480.0] {
            let frame = CGRect(x: 24, y: 80, width: side, height: side)
            for slot in 0..<7 {
                let angle = Double(slot) * 2 * .pi / 7 - .pi / 2
                let point = CGPoint(x: frame.midX + cos(angle) * 106.5 * side / 300,
                                    y: frame.midY + sin(angle) * 106.5 * side / 300)
                XCTAssertEqual(QuickMenuLayout.dropSlot(at: point, wheelFrame: frame), slot)
            }
            XCTAssertNil(QuickMenuLayout.dropSlot(at: CGPoint(x: frame.midX, y: frame.midY), wheelFrame: frame))
            XCTAssertNil(QuickMenuLayout.dropSlot(at: frame.origin, wheelFrame: frame))
            XCTAssertNil(QuickMenuLayout.dropSlot(at: CGPoint(x: frame.midX, y: frame.maxY + 10), wheelFrame: frame))
        }
        XCTAssertNil(QuickMenuLayout.dropSlot(at: .zero, wheelFrame: .zero))
    }

    func testCustomPetalsRejectMalformedSettings() {
        XCTAssertEqual(QuickMenuLayout.decode("not-json"), QuickMenuSelection.titles)
        XCTAssertEqual(QuickMenuLayout.decode("[]"), QuickMenuSelection.titles)
        XCTAssertEqual(QuickMenuLayout.decode("[\"unknown\",\"\",\"\",\"\",\"\",\"\",\"\"]"), Array(repeating: "", count: 7))
        XCTAssertNil(QuickMenuLayout.replacing("", slot: 7, action: "Settings"))
        XCTAssertNil(QuickMenuLayout.replacing("", slot: 0, action: "unknown"))
    }

    func testQuickMenuIncludesCLIAfterGoals() {
        XCTAssertEqual(QuickMenuSelection.titles, ["Main chat", "Feed", "Ideas", "Goals", "CLI", "Library", ""])
    }

    func testChannelMentionEncodesThreeMemberPersonalAIDispatch() {
        var room = HomeRoom(id: "!collab:guduu")
        room.state["m.room.create|"] = .object(["sender": .string("@me:guduu"), "content": .object(["co.guduu.kind": .string("personal")])])
        room.state["m.room.member|@me:guduu"] = .object(["content": .object(["membership": .string("join"), "displayname": .string("Me")])])
        room.state["m.room.member|@friend:guduu"] = .object(["content": .object(["membership": .string("join"), "displayname": .string("Friend")])])
        room.state["m.room.member|@ai_me:guduu"] = .object(["content": .object(["membership": .string("join"), "displayname": .string("GuDuu")])])
        let directory: [NodeJSON] = [.object(["owner": .string("@me:guduu"), "user_id": .string("@ai_me:guduu")])]

        // In a 3-person room, plain text without @mention does not trigger personal AI
        XCTAssertNil(room.personalDispatch(me: "@me:guduu", text: "幫我整理會議重點", identities: directory))

        // Selecting @GuDuu via ChannelMentionFormat triggers semantic dispatch with clean stripped text
        let encoded = ChannelMentionFormat.encode(displayName: "GuDuu", userID: "@ai_me:guduu") + " 幫我整理會議重點"
        let dispatch = room.personalDispatch(me: "@me:guduu", text: encoded, identities: directory)
        XCTAssertEqual(dispatch?["target"].text, "@ai_me:guduu")
        XCTAssertEqual(dispatch?["text"].text, "幫我整理會議重點")
        XCTAssertEqual(dispatch?["mode"].text, "semantic")
        XCTAssertEqual(ChannelMentionFormat.displayBody(encoded), "@GuDuu 幫我整理會議重點")

        // Supports both ASCII @ and full-width Chinese ＠ while ignoring email addresses
        XCTAssertEqual(ChannelMentionFormat.activeQuery(in: "請 ＠咕")?.query, "咕")
        XCTAssertEqual(ChannelMentionFormat.activeQuery(in: "@gu")?.query, "gu")
        XCTAssertNil(ChannelMentionFormat.activeQuery(in: "user@example.com"))
    }
}


private final class SavedSuggestionProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        recorder.append(request)
        let allowed = request.httpMethod == "GET" && request.url?.path.hasSuffix("/personal-ai/api/v1/chat") == true
        let body = #"{"revision":"saved-revision","thread":"saved-thread","can_send":true,"turns":[{"id":"saved-turn","status":"succeeded","prompt_suggestion":"Explain the saved result"}]}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: allowed ? 200 : 405, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor final class SavedSuggestionRefreshTests: XCTestCase {
    func testRefreshAndRecreatedClientOnlyReadSavedSuggestion() async throws {
        recorder.clear()
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        for _ in 0..<2 {
            let api = HomeAPI(protocolClasses: [SavedSuggestionProtocol.self], credentials: { session }, stillCurrent: { $0 == "@me:test" })
            let model = HomeModel(userID: session.userID, deviceID: "D", api: api, store: CredentialStore(service: "co.guduu.suggestion.tests." + UUID().uuidString))
            for _ in 0..<3 {
                await model.refreshAI()
                XCTAssertEqual(model.replySuggestion, "Explain the saved result")
                for _ in 0..<20 { XCTAssertEqual(model.replySuggestion, "Explain the saved result") }
                model.selectedRoom = "!room:test"
                XCTAssertNil(model.replySuggestion)
                model.selectedRoom = nil
                XCTAssertEqual(model.replySuggestion, "Explain the saved result")
            }
        }
        let requests = recorder.snapshot()
        XCTAssertEqual(requests.count, 6)
        XCTAssertTrue(requests.allSatisfy { $0.httpMethod == "GET" && $0.url?.path.hasSuffix("/personal-ai/api/v1/chat") == true })
        XCTAssertFalse(requests.contains { $0.httpMethod == "POST" })
    }
}

@MainActor
final class PersonalizationReceiptTests: XCTestCase {
    func testReceiptMustMatchSectionAndPayload() {
        let value = NodeJSON.array([.object(["id": .string("a"), "name": .string("iOS"), "enabled": .bool(true), "feed": .bool(false)])])
        let body: [String: NodeJSON] = ["action": .string("personalization_save"), "section": .string("work"), "value": value]
        let result = NodeJSON.object(["personalization_supported": .bool(true), "personalization": .object(["work": value])])
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body, result))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, .object(["personalization_supported": .bool(true), "personalization": .object(["personal": value]) ])))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, .object(["personalization": .object(["work": value]) ])))
    }
    func testMissingReceiptCannotMasqueradeAsSuccessfulClear() {
        let body: [String: NodeJSON] = ["action": .string("personalization_save"), "section": .string("work"), "value": .array([])]
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, .object(["personalization_supported": .bool(true)])))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action": .string("personalization_save"), "section": .string("other")], .null))
    }
}

final class InterfaceLocalizationTests: XCTestCase {
    private func table(_ name: String, _ language: String) throws -> [String: String] {
        let path = try XCTUnwrap(Bundle.main.path(forResource: name, ofType: "strings", inDirectory: nil, forLocalization: language))
        return try XCTUnwrap(NSDictionary(contentsOfFile: path) as? [String: String])
    }

    /// Fails when a visible entry still shows its English text in another language.
    /// Add to the allowlist only names that are written the same way everywhere.
    func testEveryVisibleEntryIsTranslated() throws {
        let sameEverywhere: Set<String> = ["CLI", "GitHub", "Gmail", "Notion", "Slack", "GuDuu Code"]
        let sameInLanguage: [String: Set<String>] = ["ja": ["OK"], "zh-Hant": ["credits", "%@ credits"]]
        for name in ["AuthCopy", "Localizable"] {
            let english = try table(name, "en")
            for language in AuthCopy.languages where language != "en" {
                let translated = try table(name, language)
                XCTAssertEqual(Set(english.keys).subtracting(translated.keys), [], "\(name) entries missing in \(language)")
                let allowed = sameEverywhere.union(sameInLanguage[language] ?? [])
                let untranslated = english.filter { key, text in
                    let words = text.replacingOccurrences(of: "%([0-9]+\\$)?[@d]", with: "", options: .regularExpression)
                    return words.range(of: "[A-Za-z]", options: .regularExpression) != nil
                        && translated[key] == text && !allowed.contains(text)
                }.keys.sorted()
                XCTAssertEqual(untranslated, [], "\(name) entries still in English in \(language)")
            }
        }
    }

    func testPositionalFormatArgumentsMatchEnglish() throws {
        // These two pick different arguments per language on purpose, such as a lowercased English topic.
        let exempt: Set<String> = ["format.LegacyDesktopWorkspaceView.3", "ui.HomeGoalData.1"]
        func arguments(_ text: String) throws -> [String] {
            let pattern = try NSRegularExpression(pattern: "%[0-9]+\\$[@d]")
            return pattern.matches(in: text, range: NSRange(text.startIndex..., in: text))
                .compactMap { Range($0.range, in: text).map { String(text[$0]) } }.sorted()
        }
        let english = try table("AuthCopy", "en")
        for language in AuthCopy.languages where language != "en" {
            for (key, text) in try table("AuthCopy", language) where !exempt.contains(key) {
                XCTAssertEqual(try arguments(text), try arguments(english[key] ?? ""), "\(language): \(key)")
            }
        }
    }

    func testTranslationVariantsAreCompleteAndKeepFormatArguments() throws {
        let englishPath = try XCTUnwrap(Bundle.main.path(forResource: "AuthCopy", ofType: "strings", inDirectory: nil, forLocalization: "en"))
        let english = try XCTUnwrap(NSDictionary(contentsOfFile: englishPath) as? [String: String])
        XCTAssertGreaterThan(english.count, 500)
        for language in AuthCopy.languages {
            let path = try XCTUnwrap(Bundle.main.path(forResource: "AuthCopy", ofType: "strings", inDirectory: nil, forLocalization: language))
            let variants = try XCTUnwrap(NSDictionary(contentsOfFile: path) as? [String: String])
            XCTAssertEqual(Set(variants.keys), Set(english.keys))
            for (key, text) in variants {
                XCTAssertFalse(text.isEmpty, key)
                XCTAssertEqual(text.components(separatedBy: "%@").count, english[key, default: key].components(separatedBy: "%@").count, key)
                XCTAssertEqual(AuthCopy.text(key, language: language), text)
            }
        }
        XCTAssertEqual(AuthCopy.text("Unknown translation key", language: "ja"), "Unknown translation key")
        XCTAssertEqual(AuthCopy.text("Add friend", language: "unsupported"), AuthCopy.text("Add friend", language: "zh-Hant"))
    }

    func testDomainTablesAndDynamicArgumentsPreserveLocaleBehavior() {
        XCTAssertEqual(AuthCopy.variantTable("GmailDraftCard.values", languages: ["zh-Hant", "en", "ja", "ko"])["draft"],
                       ["郵件草稿", "Email draft", "メール下書き", "이메일 초안"])
        XCTAssertEqual(AuthCopy.scalarTable("HomeCopy.ja", language: "ja")["Account"], "アカウント")
        XCTAssertTrue(AuthCopy.scalarTable("MissingDomain", language: "ja").isEmpty)
        XCTAssertEqual(AuthCopy.format("format.ConnectorCatalogViews.1", language: "en", "2", "7"), "2 / 7 connected")
        XCTAssertEqual(AuthCopy.format("format.ConnectorCatalogViews.1", language: "zh-Hant", "2", "7"), "已連接 2 / 7 項服務")
        // Some locales use different arguments, including an English-only fallback.
        XCTAssertEqual(AuthCopy.format("format.LegacyDesktopWorkspaceView.3", language: "en", "Host", "新終端", "terminal"),
                       "Open terminal on Mac and sync immediately.")
        XCTAssertEqual(AuthCopy.format("format.LegacyDesktopWorkspaceView.3", language: "zh-Hant", "Host", "新終端", "terminal"),
                       "在 Host 開啟 新終端，成功後指示燈轉綠並建立即時同步。")
        XCTAssertEqual(HomeCopy.unconfirmedReply(language: "unsupported"), HomeCopy.unconfirmedReply(language: "en"))
    }

    func testReservationDeniedExplainsHoldAndBalanceWithoutCharging() {
        let tokens: NodeJSON = .object(["code": .string("WEEKLY_BUDGET_EXCEEDED"), "required_tokens": .number(80281),
                                        "remaining_units": .number(51688), "unit": .string("tokens")])
        let lines = HomeCopy.reservationDenied(tokens, language: "en")
        XCTAssertEqual(lines.count, 2)
        XCTAssertTrue(lines[0].contains("nothing was charged"))
        XCTAssertTrue(lines[1].contains("80,281") && lines[1].contains("51,688"), lines[1])
        let zh = HomeCopy.reservationDenied(tokens, language: "zh-Hant")
        XCTAssertTrue(zh[0].contains("沒有扣費") && zh[1].contains("80,281"), zh.joined())
        // A non-token ledger never shows its balance as tokens.
        let paid: NodeJSON = .object(["required_tokens": .number(1200), "remaining_units": .number(5), "unit": .string("retail_nanodollar")])
        let other = HomeCopy.reservationDenied(paid, language: "en")
        XCTAssertEqual(other.count, 2); XCTAssertFalse(other[1].contains("remain"))
        // Older servers send no detail: only the reason.
        XCTAssertEqual(HomeCopy.reservationDenied(.null, language: "en").count, 1)
    }

    func testTaskAndDirectoryActionsUseSelectedLanguage() {
        XCTAssertEqual(AuthCopy.text("任務進度", language: "zh-Hant"), "任務進度")
        XCTAssertEqual(AuthCopy.text("任務進度", language: "en"), "Task progress")
        XCTAssertEqual(AuthCopy.text("Add friend", language: "ja"), "友だちを追加")
        XCTAssertEqual(AuthCopy.text("Create channel", language: "ko"), "채널 만들기")
        XCTAssertEqual(AuthCopy.format("Input %@ · Output %@", language: "zh-Hant", "12", "3"), "輸入 12 · 輸出 3")
        XCTAssertEqual(AuthCopy.format("Input %@ · Output %@", language: "ja", "12", "3"), "入力 12 · 出力 3")
    }

    func testPackagedAuthenticationAndPermissionResourcesHaveAllLocales() throws {
        let bundle = Bundle.main
        for language in AuthCopy.languages {
            let path = try XCTUnwrap(bundle.path(forResource: language, ofType: "lproj"), language)
            let locale = try XCTUnwrap(Bundle(path: path))
            for key in ["auth.title", "auth.native.code", "auth.error.security", "auth.chinese"] {
                XCTAssertNotEqual(locale.localizedString(forKey: key, value: nil, table: nil), key, language)
            }
            for key in ["NSCameraUsageDescription", "NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription"] {
                XCTAssertNotEqual(locale.localizedString(forKey: key, value: nil, table: "InfoPlist"), key, language)
            }
        }
    }
}

final class AccountBalancePresentationTests: XCTestCase {
    func testProductionBucketsNeverUseSandboxPurchases() {
        let value = AccountBalancePresentation(usage: .object([
            "plan": .object(["available": .number(12)]),
            "purchased": .object(["available": .number(34)]),
            "manual_gift": .object(["available": .number(56)]),
            "free": .object(["available": .number(78)])
        ]), ai: .object(["membership": .object(["purchased": .object(["available": .number(999)])])]))
        XCTAssertEqual(value.plan["available"].number, 12)
        XCTAssertEqual(value.purchased["available"].number, 34)
        XCTAssertEqual(value.manualGift["available"].number, 56)
        XCTAssertEqual(value.free["available"].number, 78)
        XCTAssertFalse(value.canClaim)
    }
    func testSandboxMembershipIsNotCountedAsProductionGift() {
        func bucket(_ n: Double) -> NodeJSON {
            .object(["available": .number(n), "limit": .number(n), "used": .number(0), "held": .number(0)])
        }
        var usage: [String: NodeJSON] = ["environment": .string("Sandbox"), "manual_gift": bucket(200000),
            "free": bucket(100), "daily_claim": .object(["rules": .object(["balance_cap": .number(100)])])]
        let ai = NodeJSON.object(["membership": .object(["gift": bucket(999)])])
        XCTAssertEqual(AccountBalancePresentation(usage: .object(usage), ai: ai).gifts, .null)
        usage["production"] = .object(["manual_gift": bucket(30), "gift": bucket(10)])
        let balances = AccountBalancePresentation(usage: .object(usage), ai: ai)
        XCTAssertEqual(balances.gifts["available"], .number(40))
        XCTAssertEqual(balances.free["available"], .number(100))
    }
    func testMissingBalancesRemainUnknown() {
        let value = AccountBalancePresentation(usage: .null, ai: .null)
        XCTAssertEqual(value.purchased, .null)
        XCTAssertEqual(value.free, .null)
        XCTAssertEqual(value.subscription, .null)
        XCTAssertFalse(value.canClaim)
    }
    func testClaimUsesAuthoritativeStatusAndRejectsInvalidDay() {
        var daily: [String: NodeJSON] = ["claims_enabled": .bool(true), "claimed_today": .bool(false), "claimable": .number(60), "claim_day": .number(123)]
        let ai: NodeJSON = .object(["revision": .string("current"), "free_allowance": .object(["claims_enabled": .bool(true), "claimable": .number(40)])])
        func view() -> AccountBalancePresentation { AccountBalancePresentation(usage: .object(["daily_claim": .object(daily)]), ai: ai) }
        XCTAssertTrue(view().canClaim)
        daily["claimed_today"] = .bool(true); XCTAssertFalse(view().canClaim)
        daily["claimed_today"] = .bool(false); daily["claims_enabled"] = .bool(false); XCTAssertFalse(view().canClaim)
        daily["claims_enabled"] = .bool(true); daily["claim_day"] = .number(1.5); XCTAssertFalse(view().canClaim)
        daily["claim_day"] = .number(123); daily["claimable"] = .number(.nan); XCTAssertFalse(view().canClaim)
    }
}

private final class DailyClaimProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        recorder.append(request)
        if request.httpMethod == "POST" {
            client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost))
            return
        }
        let body = #"{"revision":"after","thread":"fixture","free_allowance":{"tier":"free","claims_enabled":true,"claimed_today":true,"claimable":0,"claim_day":123},"turns":[]}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class DailyClaimReconciliationTests: XCTestCase {
    func testLostResponseReconcilesWithoutRepeatingGrant() async throws {
        recorder.clear()
        let session = AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses:[DailyClaimProtocol.self],credentials:{session},stillCurrent:{$0 == "@me:test"})
        let model = HomeModel(userID:session.userID,deviceID:"D",api:api,store:CredentialStore(service:UUID().uuidString))
        model.ai = .object(["revision":.string("before"),"free_allowance":.object(["claims_enabled":.bool(true),"claimed_today":.bool(false),"claimable":.number(40),"claim_day":.number(123)])])
        let result = await model.claimDailyAllowance()
        XCTAssertTrue(result)
        let second = await model.claimDailyAllowance()
        XCTAssertFalse(second)
        XCTAssertEqual(recorder.snapshot().filter{$0.httpMethod == "POST"}.count,1)
        XCTAssertFalse(model.claimingDailyAllowance)
    }
}

// Serve the authenticated startup snapshot separately from action requests.
private extension URLProtocol {
    func serveChatSnapshot() -> Bool {
        guard request.httpMethod == "GET", let url = request.url,
              url.path == "/personal-ai/api/v1/chat" else { return false }
        let json = #"{"thread":"fixture","revision":"1","chat_contract":{"version":1,"executor":"none","background":["apple_subscription_catalog","personal_ideas","task_overview","personal_library","personal_library_collection"]}}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(json.utf8))
        client?.urlProtocolDidFinishLoading(self)
        return true
    }
}

private final class RuleRefreshProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if serveChatSnapshot() { return }
        recorder.append(request)
        let updated = recorder.snapshot().count > 1
        let body = "{\"available\":false,\"usage\":{\"free\":{\"available\":40},\"plan\":{\"available\":25000},\"daily_claim\":{\"rules\":{\"balance_cap\":\(updated ? 120 : 100),\"daily_claim\":\(updated ? 30 : 40)}}}}"
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
private final class CatalogStoreFailureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if serveChatSnapshot() { return }
        recorder.append(request)
        let status = recorder.snapshot().count > 2 ? 503 : 200
        let body = "{\"available\":true,\"app_account_token\":\"6F1C2A3B-4D5E-4F60-8A7B-9C0D1E2F3A4B\",\"usage\":{\"free\":{\"available\":40}}}"
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: ["Content-Type":"application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class FreeRuleRefreshTests: XCTestCase {
    func testStoreProductFailureIsNotReportedAsAUsageFailure() async throws {
        recorder.clear()
        let session = AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@store:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses:[CatalogStoreFailureProtocol.self],credentials:{session},stillCurrent:{$0 == "@store:test"})
        let model = HomeModel(userID:session.userID,deviceID:"D",api:api,store:CredentialStore(service:UUID().uuidString))
        let store = model.appleSubscriptions
        var productReads = 0
        store.fetchProducts = { _ in productReads += 1; throw URLError(.notConnectedToInternet) }
        await model.refreshAI()
        store.attach(model)
        defer { store.detach() }
        for _ in 0..<100 where store.notice.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        await store.load()
        XCTAssertGreaterThan(productReads,0)
        XCTAssertEqual(store.notice,"unavailable")
        XCTAssertEqual(store.usage["free"]["available"].number,40)
        XCTAssertFalse(store.usageReadFailed)
        await store.load()  // The server read itself now fails.
        XCTAssertTrue(store.usageReadFailed)
        XCTAssertEqual(store.usage["free"]["available"].number,40)
    }
    func testCatalogRefreshUpdatesRulesWithoutChangingBalances() async throws {
        recorder.clear()
        let session = AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@rules:test",deviceID:"D",accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses:[RuleRefreshProtocol.self],credentials:{session},stillCurrent:{$0 == "@rules:test"})
        let model = HomeModel(userID:session.userID,deviceID:"D",api:api,store:CredentialStore(service:UUID().uuidString))
        model.appleSubscriptions.attach(model)
        XCTAssertTrue(recorder.snapshot().isEmpty)
        await model.refreshAI()
        defer { model.appleSubscriptions.detach() }
        for _ in 0..<100 {
            if model.appleSubscriptions.usage != .null { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        let before = AccountBalancePresentation(usage:model.appleSubscriptions.usage,ai:.null)
        XCTAssertEqual(before.daily["rules"]["balance_cap"].number,100)
        XCTAssertEqual(before.daily["rules"]["daily_claim"].number,40)
        await model.appleSubscriptions.load(refreshProducts: false)
        let after = AccountBalancePresentation(usage:model.appleSubscriptions.usage,ai:.null)
        XCTAssertEqual(after.daily["rules"]["balance_cap"].number,120)
        XCTAssertEqual(after.daily["rules"]["daily_claim"].number,30)
        XCTAssertEqual(after.free,before.free)
        XCTAssertEqual(after.plan,before.plan)
        XCTAssertFalse(model.appleSubscriptions.usageReadFailed)
        XCTAssertEqual(recorder.snapshot().count,2)
    }
}

private final class LibraryFixtureState: @unchecked Sendable {
    let lock = NSLock()
    var snapshot: [String: Any] = ["revision":"", "folders":[], "bookmarks":[]]
    var writes = 0
    var behavior = "ok"
    func reset(_ mode: String = "ok") { lock.lock(); defer { lock.unlock() }; snapshot = ["revision":"", "folders":[], "bookmarks":[]]; writes = 0; behavior = mode }
    func response(_ body: [String: Any]) -> (Int, [String: Any], Bool) {
        lock.lock(); defer { lock.unlock() }
        if body["mode"] as? String == "write" {
            writes += 1
            if behavior == "conflict" { snapshot = ["revision":"remote", "folders":[["id":String(repeating:"b", count:32),"name":"Other device"]],"bookmarks":[]]; return (409,["code":"CHANGED"],false) }
            snapshot = ["revision":"saved", "folders":body["folders"]!, "bookmarks":body["bookmarks"]!]
            if behavior == "lost" { return (200,[:],true) }
        }
        return (200,["library_collection":snapshot],false)
    }
    func writeCount() -> Int { lock.lock(); defer { lock.unlock() }; return writes }
}
private let libraryFixture = LibraryFixtureState()
private final class LibraryFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if serveChatSnapshot() { return }
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }; var buffer = [UInt8](repeating:0,count:4096)
            while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
        }
        let body = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
        let (status, value, lost) = libraryFixture.response(body)
        if lost { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:try! JSONSerialization.data(withJSONObject:value)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class LibraryCollectionTests: XCTestCase {
    private func model() -> HomeModel {
        let api = HomeAPI(protocolClasses:[LibraryFixtureProtocol.self],credentials:{
            AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@library:test",deviceID:"D",accessToken:"fixture-access",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        },stillCurrent:{$0 == "@library:test"})
        return HomeModel(userID:"@library:test",deviceID:UUID().uuidString,api:api,store:CredentialStore(service:UUID().uuidString))
    }
    func testFolderSaveMoveRenameDeletePreservesBookmarkAndRestoresOnNewDevice() async {
        libraryFixture.reset(); let m = model(); await m.refreshAI(); await m.refreshLibraryCollection()
        let folder = String(repeating:"a",count:32), turn = String(repeating:"c",count:32)
        let created = await m.saveLibraryFolder(id:folder,name:"Research"); XCTAssertTrue(created)
        await m.setLibraryBookmark(turn:turn,folder:folder)
        let renamed = await m.saveLibraryFolder(id:folder,name:"Reading"); XCTAssertTrue(renamed)
        let second = model(); await second.refreshAI(); await second.refreshLibraryCollection()
        XCTAssertEqual(second.libraryCollection,m.libraryCollection)
        let removed = await m.removeLibraryFolder(folder); XCTAssertTrue(removed)
        XCTAssertTrue(m.libraryCollection["folders"].items.isEmpty)
        XCTAssertEqual(m.libraryCollection["bookmarks"].items.first?["turn"].text,turn)
        XCTAssertEqual(m.libraryCollection["bookmarks"].items.first?["folder"].text,"")
        await m.setLibraryBookmark(turn:turn,folder:nil)
        XCTAssertTrue(m.libraryCollection["bookmarks"].items.isEmpty)
    }
    func testLostWriteReadsBackWithoutReplay() async {
        libraryFixture.reset("lost"); let m = model(); await m.refreshAI(); await m.refreshLibraryCollection()
        let saved = await m.saveLibraryFolder(id:String(repeating:"a",count:32),name:"Research")
        XCTAssertTrue(saved); XCTAssertEqual(libraryFixture.writeCount(),1)
        XCTAssertEqual(m.libraryCollection["folders"].items.first?["name"].text,"Research")
    }
    func testConflictLoadsRemoteSnapshotAndDoesNotOverwrite() async {
        libraryFixture.reset("conflict"); let m = model(); await m.refreshAI(); await m.refreshLibraryCollection()
        let saved = await m.saveLibraryFolder(id:String(repeating:"a",count:32),name:"My draft")
        XCTAssertFalse(saved); XCTAssertEqual(libraryFixture.writeCount(),1)
        XCTAssertEqual(m.libraryCollection["folders"].items.first?["name"].text,"Other device")
        XCTAssertNotNil(m.libraryCollectionNotice)
    }
    func testNoMutationBeforeSuccessfulReadOrAfterShutdown() async {
        libraryFixture.reset(); let m = model()
        let saved = await m.saveLibraryFolder(id:String(repeating:"a",count:32),name:"Not loaded")
        XCTAssertFalse(saved); XCTAssertEqual(libraryFixture.writeCount(),0)
        m.shutdown(); await m.refreshLibraryCollection(); XCTAssertFalse(m.libraryCanEdit)
    }
}

private final class IdeasFixtureState: @unchecked Sendable {
    let lock = NSLock()
    var items: [String:[String:Any]] = [:]
    var creates = 0
    var mutations = 0
    var behavior = "ok"
    var historyRecall = false
    var lastIdeaWrite: [String:Any] = [:]
    var goalOverviewReads = 0
    func reset(_ mode: String = "ok") { lock.lock(); defer { lock.unlock() }; items = [:]; creates = 0; mutations = 0; behavior = mode; historyRecall = false; lastIdeaWrite = [:]; goalOverviewReads = 0 }
    func setBehavior(_ mode: String) { lock.lock(); defer { lock.unlock() }; behavior = mode }
    func snapshot() -> (write: [String:Any], goalReads: Int) { lock.lock(); defer { lock.unlock() }; return (lastIdeaWrite, goalOverviewReads) }
    func response(_ body: [String:Any]) -> (Int,[String:Any],Bool) {
        lock.lock(); defer { lock.unlock() }
        // refreshFeed now checks connector status alongside the public feed.
        // These fixtures remain disconnected and never perform provider reads.
        if body["action"] as? String == "google_status" { return (200,["google":["status":"disconnected","youtube_readable":false]],false) }
        if body["action"] as? String == "x_status" { return (200,["x":["status":"disconnected","timeline_readable":false]],false) }
        if body["action"] as? String == "external_feed" {
            if behavior == "lost" { return (200,[:],true) }
            if behavior == "invalid" { return (200,["external_feed":[:]],false) }
            return (200,["external_feed":["items":[["id":"story","title":"Public story","url":"https://example.com/story","kind":"news"]],"sources":[["id":"test","status":"ready"]],"checked_at":Date().timeIntervalSince1970]],false)
        }
        if body["action"] as? String == "history_recall_settings" {
            mutations += 1; historyRecall = body["enabled"] as? Bool ?? false
            return (200,[:],behavior == "workflow-lost")
        }
        if body["action"] as? String == "capability_catalog" {
            if behavior == "catalog-unavailable" { return (503,["error":"UNAVAILABLE"],false) }
            return (200,["capability_catalog":["version":1,"items":[["id":"gmail.read","state":"permission_required"]]]],false)
        }
        if body["action"] as? String == "goal_report_read" {
            if behavior == "revoked" { return (409,["error":"GOAL_CAPABILITY_UNAVAILABLE"],false) }
            return (200,["goal_report":["id":body["report"] ?? "", "summary":"Mail requires action; folder contents were not read.", "evidence_ids":["mail","folder"],"followups":[],"sources":[],"history":[],"accepted":[:]]],false)
        }
        if ["goal_report_accept", "goal_report_resume"].contains(body["action"] as? String ?? "") {
            mutations += 1
            return (200,["goal":"confirmed", "execution_authorized":false],behavior == "workflow-lost")
        }
        if body["action"] as? String == "goal_automation" {
            mutations += 1
            return (200,[:],behavior == "workflow-lost")
        }
        if body["action"] as? String == "goal_automation_result" {
            if behavior == "revoked" { return (409,["error":"GOAL_CAPABILITY_UNAVAILABLE"],false) }
            return (200,["goal_result":["state":"succeeded","result":["status":"ready"]]],false)
        }
        if body.isEmpty { return (200,["thread":"fixture-thread","revision":"fixture-revision","compatible":true,"goal_execution_events":[],"history_recall":["enabled":historyRecall]],false) }
        if body["action"] as? String == "goal_execution_review" {
            mutations += 1
            let id = items.keys.sorted().first!
            var item = items[id]!
            var goal = item["goal"] as! [String:Any]
            var steps = goal["milestones"] as! [[String:Any]]
            steps[0]["completed"] = true; goal["milestones"] = steps
            item["goal"] = goal; item["revision"] = "reviewed"; items[id] = item
            return (200,["idea":item],behavior == "review-lost")
        }
        if body["action"] as? String == "task_overview" { goalOverviewReads += 1; return (200,["task_overview":["items":[]]],false) }
        let mode = body["mode"] as? String ?? ""
        if mode == "list" {
            let operations = behavior == "no-delete-goal" ? ["edit","delete"] : ["edit","delete","delete_goal"]
            return (200,["idea_board":["items":Array(items.values),"limit":500,"operations":operations]],false)
        }
        guard body["action"] as? String == "personal_ideas", let id = body["id"] as? String else {
            return (400,["error":"UNEXPECTED_FIXTURE_REQUEST"],false)
        }
        if mode == "create" {
            creates += 1
            if items[id] == nil { items[id] = ["id":id,"text":body["text"]!,"created":body["created"]!,"stage":"inbox","revision":"created","goal":NSNull()] }
            return (200,["idea":items[id]!],behavior == "lost-create")
        }
        mutations += 1
        var item = items[id]!
        if mode == "delete_goal" {
            lastIdeaWrite = body
            if behavior == "goal-busy" { return (409,["error":"GOAL_EXECUTION_UNCONFIRMED"],false) }
            guard body["revision"] as? String == item["revision"] as? String, let goal = item["goal"] as? [String:Any] else { return (409,["error":"CHANGED"],false) }
            items[id] = nil
            return (200,["deleted_idea":id,"deleted_goal":goal["id"] ?? ""],behavior == "lost-delete-goal")
        }
        if behavior == "conflict" {
            item["stage"] = "aside"; item["revision"] = "remote"; items[id] = item
            return (409,["error":"CHANGED"],false)
        }
        if mode == "stage" { item["stage"] = body["stage"]! }
        else if mode == "milestone" {
            var goal = item["goal"] as! [String:Any]
            var steps = goal["milestones"] as? [[String:Any]] ?? []
            steps.removeAll { ($0["id"] as? String) == (body["milestone_id"] as? String) }
            steps.append(["id":body["milestone_id"]!,"title":body["title"]!,"completed":body["completed"]!])
            goal["milestones"] = steps; item["goal"] = goal
        }
        else { item["stage"] = "converted"; if item["goal"] is NSNull { item["goal"] = ["id":UUID().uuidString.lowercased(),"title":body["title"]!,"status":"planned"] } }
        item["revision"] = "updated-\(mutations)"; items[id] = item
        return (200,["idea":item],behavior == "lost")
    }
    func counts() -> (Int,Int) { lock.lock(); defer { lock.unlock() }; return (creates,mutations) }
}
private let ideasFixture = IdeasFixtureState()
private final class IdeasFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }; var buffer = [UInt8](repeating:0,count:4096)
            while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
        }
        let body = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
        let (status,value,lost) = ideasFixture.response(body)
        if lost { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:try! JSONSerialization.data(withJSONObject:value)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class IdeaBoardTests: XCTestCase {
    private func model() -> HomeModel {
        let api = HomeAPI(protocolClasses:[IdeasFixtureProtocol.self],credentials:{
            AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@ideas:test",deviceID:"D",accessToken:"fixture-access",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        },stillCurrent:{$0 == "@ideas:test"})
        return HomeModel(userID:"@ideas:test",deviceID:UUID().uuidString,api:api,store:CredentialStore(service:UUID().uuidString))
    }
    private func reportEvent(_ state: String = "ready") -> NodeJSON {
        .object(["id":.string("analysis"),"goal":.string("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),"state":.string(state),"revision":.string("r"),"thread":.string("fixture-thread")])
    }
    private func installReport(_ m: HomeModel, event: NodeJSON) {
        m.ai = .object(["revision":.string("account-r"),"goal_automation":.object(["reports":.array([event])])])
    }
    func testInvestigationReadsVerifiedSummaryWithoutMutation() async throws {
        ideasFixture.reset(); let m = model(); defer { m.shutdown() }
        let event = reportEvent(); installReport(m,event:event)
        let report = try await m.readInvestigation(event)
        XCTAssertTrue(report["summary"].text.contains("not read")); XCTAssertEqual(ideasFixture.counts().1,0)
    }
    func testInvestigationRevocationDoesNotReturnOldSummary() async throws {
        ideasFixture.reset("revoked"); let m = model(); defer { m.shutdown() }
        let event = reportEvent(); installReport(m,event:event)
        do { _ = try await m.readInvestigation(event); XCTFail("Revoked source") } catch {}
        XCTAssertEqual(ideasFixture.counts().1,0)
    }
    func testInvestigationLostConfirmationDoesNotRepeatPost() async {
        ideasFixture.reset("workflow-lost"); let m = model(); defer { m.shutdown() }
        let event = reportEvent(); installReport(m,event:event)
        do { try await m.changeInvestigation(event,proposal:0); XCTFail("Lost acknowledgement") } catch {}
        XCTAssertEqual(ideasFixture.counts().1,1); XCTAssertFalse(m.controlBusy)
    }
    func testInvestigationLostResumeDoesNotRepeatPost() async {
        ideasFixture.reset("workflow-lost"); let m = model(); defer { m.shutdown() }
        let event = reportEvent("uncertain"); installReport(m,event:event)
        do { try await m.changeInvestigation(event); XCTFail("Lost acknowledgement") } catch {}
        XCTAssertEqual(ideasFixture.counts().1,1)
    }
    func testInvestigationRejectsForeignStaleAndRunningActions() async {
        ideasFixture.reset(); let m = model(); defer { m.shutdown() }
        let event = reportEvent("running"); installReport(m,event:event)
        do { try await m.changeInvestigation(reportEvent(),proposal:0); XCTFail("Stale") } catch {}
        do { try await m.changeInvestigation(event); XCTFail("Already running") } catch {}
        do { _ = try await m.readInvestigation(event); XCTFail("No report") } catch {}
        XCTAssertEqual(ideasFixture.counts().1,0)
        m.shutdown()
        do { try await m.changeInvestigation(event); XCTFail("Signed out") } catch {}
    }
    func testInvestigationEligibilityExcludesWritesAndSingleService() {
        let read = HomeGoalMilestone(id:UUID(),title:"Mail",completed:false,operation:.object(["name":.string("gmail.read")]))
        let second = HomeGoalMilestone(id:UUID(),title:"Folder",completed:false,operation:.object(["name":.string("dropbox.list")]))
        let write = HomeGoalMilestone(id:UUID(),title:"Command",completed:false,operation:.object(["name":.string("cloud.command")]))
        XCTAssertTrue(HomeIdeaGoal(id:UUID(),title:"Check",milestones:[read,second]).supportsInvestigation)
        XCTAssertFalse(HomeIdeaGoal(id:UUID(),title:"Check",milestones:[read,read]).supportsInvestigation)
        XCTAssertFalse(HomeIdeaGoal(id:UUID(),title:"Check",milestones:[read,write]).supportsInvestigation)
    }
    func testInvestigationRecoveryCardRendersAtPhoneAndTabletWidths() throws {
        let m = model(); defer { m.shutdown() }
        let prior = UserDefaults.standard.object(forKey:"guduu.auth.language")
        defer { UserDefaults.standard.set(prior,forKey:"guduu.auth.language") }
        for language in ["zh-Hant","en","ja","ko"] {
            UserDefaults.standard.set(language,forKey:"guduu.auth.language")
            for width: CGFloat in [330,600] {
                let renderer=ImageRenderer(content:GoalInvestigationCard(model:m,event:reportEvent("uncertain")).padding(16).frame(width:width).background(TerminalTheme.panel))
                renderer.scale=2
                let image=try XCTUnwrap(renderer.uiImage)
                XCTAssertGreaterThan(image.size.height,100)
                let attachment=XCTAttachment(image:image);attachment.name="cross-service-\(language)-\(Int(width))";attachment.lifetime = .keepAlways;add(attachment)
            }
        }
    }

    func testHistoryRecallLostAcknowledgementReconcilesWithoutReplay() async {
        ideasFixture.reset("workflow-lost"); let m = model()
        await m.changeGoalWorkflow(["action":.string("history_recall_settings"),"revision":.string("fixture"),"enabled":.bool(true)])
        XCTAssertEqual(ideasFixture.counts().1,1)
        XCTAssertTrue(m.ai["history_recall"]["enabled"].flag)
    }
    func testCapabilityRefreshDoesNotRetainStaleReadinessAfterFailure() async {
        ideasFixture.reset(); let m = model()
        await m.loadMainAICapabilities()
        XCTAssertEqual(m.mainAICapabilities["items"].items.first?["state"].text,"permission_required")
        ideasFixture.reset("catalog-unavailable"); await m.loadMainAICapabilities()
        XCTAssertEqual(m.mainAICapabilities,.null)
        XCTAssertNotNil(m.mainAICapabilitiesError); XCTAssertFalse(m.mainAICapabilitiesBusy)
        XCTAssertEqual(ideasFixture.counts().1,0)
    }
    func testWorkflowLostResponseNeverReplaysApproval() async {
        ideasFixture.reset("workflow-lost"); let m = model()
        await m.changeGoalWorkflow(["action":.string("goal_automation"),"enabled":.bool(true)])
        XCTAssertEqual(ideasFixture.counts().1,1)
        XCTAssertFalse(m.goalWorkflowBusy); XCTAssertNotNil(m.goalWorkflowError)
    }
    func testRevokedResultReadClearsCachedContent() async {
        ideasFixture.reset(); let m = model(); let run = String(repeating:"a",count:32)
        await m.readGoalOperation(run)
        XCTAssertEqual(m.goalOperationResults[run]?["result"]["status"].text,"ready")
        ideasFixture.reset("revoked"); await m.readGoalOperation(run)
        XCTAssertNil(m.goalOperationResults[run]); XCTAssertNotNil(m.goalWorkflowError)
    }
    func testOperationDecodingPreservesExactCommandAndReviewPredicate() throws {
        let data = Data("""
        {"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","title":"Run checks","completed":false,"operation":{"name":"cloud.command","arguments":{"command":"pytest -q","workspace":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"acceptance":"review"}}
        """.utf8)
        let step = try JSONDecoder().decode(HomeGoalMilestone.self,from:data)
        XCTAssertEqual(step.operation?["arguments"]["command"].text,"pytest -q")
        XCTAssertEqual(step.operation?["acceptance"].text,"review")
    }
    func testOldLocalFormatDecodesAndMigratesWithoutDuplicates() async throws {
        ideasFixture.reset(); let m = model()
        let raw = "{\"id\":\"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\",\"text\":\"Legacy idea\",\"created\":100}"
        m.ideas = [try JSONDecoder().decode(HomeIdea.self,from:Data(raw.utf8))]
        XCTAssertEqual(m.ideas[0].state,"inbox")
        await m.refreshIdeas(); await m.refreshIdeas()
        XCTAssertEqual(m.ideas.count,1); XCTAssertNotNil(m.ideas[0].revision); XCTAssertEqual(ideasFixture.counts().0,1)
    }
    func testSetAsideRestoreConvertAndSecondModelRead() async {
        ideasFixture.reset(); let m = model(); m.addIdea("Plan a reading habit"); await m.refreshIdeas()
        let original = m.ideas[0]
        let aside = await m.updateIdea(original,stage:"aside"); XCTAssertTrue(aside); XCTAssertEqual(m.ideas[0].state,"aside")
        let restored = await m.updateIdea(original,stage:"inbox"); XCTAssertTrue(restored)
        let converted = await m.updateIdea(original,goalTitle:"Read every week"); XCTAssertTrue(converted)
        let goal = m.ideas[0].goal!.id
        let repeated = await m.updateIdea(original,goalTitle:"Read every week"); XCTAssertTrue(repeated)
        XCTAssertEqual(m.ideas[0].goal?.id,goal); XCTAssertEqual(m.ideas[0].text,original.text)
        let second = model(); await second.refreshIdeas()
        XCTAssertEqual(second.ideas[0].goal?.id,goal); XCTAssertEqual(second.ideas[0].state,"converted")
    }
    func testIdeaSearchLooksThroughEveryListAndGoalTitles() {
        let goal = HomeIdeaGoal(id: UUID(), title: "Read every week", milestones: [])
        let inbox = HomeIdea(id: UUID(), text: "Pottery class", created: Date())
        var aside = HomeIdea(id: UUID(), text: "Share pottery tools", created: Date()); aside.stage = "aside"
        var converted = HomeIdea(id: UUID(), text: "Notes for friends", created: Date()); converted.stage = "converted"; converted.goal = goal
        let all = [inbox, aside, converted]
        XCTAssertEqual(HomeIdea.matching(all, stage: "inbox", query: "  ").map(\.id), [inbox.id])
        XCTAssertEqual(HomeIdea.matching(all, stage: "converted", query: "").map(\.id), [converted.id])
        XCTAssertEqual(HomeIdea.matching(all, stage: "inbox", query: " POTTERY ").map(\.id), [inbox.id, aside.id])
        XCTAssertEqual(HomeIdea.matching(all, stage: "inbox", query: "every week").map(\.id), [converted.id])
        XCTAssertTrue(HomeIdea.matching(all, stage: "inbox", query: "garden").isEmpty)
    }
    func testGoalSummaryNamesTheNextStepAndWhoMustAct() {
        let first = HomeGoalMilestone(id: UUID(), title: "Pick", completed: true, owner: "user")
        let second = HomeGoalMilestone(id: UUID(), title: "Write", completed: false, owner: "user", dependencies: [first.id])
        let third = HomeGoalMilestone(id: UUID(), title: "Format", completed: false, owner: "ai", dependencies: [second.id])
        var goal = HomeIdeaGoal(id: UUID(), title: "Notes", milestones: [first, third, second], status: "active")
        XCTAssertEqual(goal.nextStep?.id, second.id); XCTAssertTrue(goal.needsUser); XCTAssertFalse(goal.awaitsConfirmation)
        XCTAssertEqual(GoalStatusText.label(goal, language: "en"), "Needs your action")
        goal.status = "paused"
        XCTAssertFalse(goal.needsUser); XCTAssertEqual(GoalStatusText.toggle(goal, language: "en"), "Resume goal")
        goal.status = "active"; goal.milestones = [first]
        XCTAssertNil(goal.nextStep); XCTAssertTrue(goal.awaitsConfirmation); XCTAssertFalse(goal.needsUser)
        goal.milestones = [HomeGoalMilestone(id: UUID(), title: "Read", completed: false, owner: "ai")]
        XCTAssertFalse(goal.needsUser); XCTAssertEqual(GoalStatusText.label(goal, language: "en"), "In progress")
        goal.milestones = []; XCTAssertFalse(goal.awaitsConfirmation)
    }
    func testGoalBlockerNeverShowsABareCode() {
        for language in ["en", "zh-Hant", "ja", "ko"] {
            XCTAssertFalse(GoalStatusText.blocker("CAPABILITY_NOT_RELEASED", language: language).contains("_"))
        }
        XCTAssertEqual(GoalStatusText.blocker("Waiting for Lin's reply", language: "en"), "Waiting for Lin's reply")
    }
    func testReopeningAStepSavesItOnceAndRefusesAnUnfinishedStep() async throws {
        ideasFixture.reset(); let m = model(); defer { m.shutdown() }
        m.addIdea("Read more"); await m.refreshIdeas()
        let converted = await m.updateIdea(m.ideas[0], goalTitle: "Read every week"); XCTAssertTrue(converted)
        let step = HomeGoalMilestone(id: UUID(), title: "Pick a book", completed: false)
        let added = await m.saveMilestone(m.ideas[0], milestone: step); XCTAssertTrue(added)
        do { try await m.reopenManualGoalStep(m.ideas[0], step: m.ideas[0].goal!.steps[0]); XCTFail("Not finished") } catch {}
        try await m.goalAction(m.ideas[0], fields: ["action": .string("personal_ideas"), "mode": .string("milestone"), "milestone_id": .string(step.id.uuidString.lowercased()), "title": .string(step.title), "completed": .bool(true)])
        XCTAssertEqual(m.ideas[0].goal?.steps.first?.completed, true)
        let before = ideasFixture.counts().1
        try await m.reopenManualGoalStep(m.ideas[0], step: m.ideas[0].goal!.steps[0])
        XCTAssertEqual(m.ideas[0].goal?.steps.first?.completed, false)
        XCTAssertEqual(ideasFixture.counts().1, before + 1)
    }
    func testOnlyUserReportedStepsWithoutFinishedFollowersCanBeReopened() {
        let first = HomeGoalMilestone(id: UUID(), title: "Pick", completed: true, owner: "user")
        let second = HomeGoalMilestone(id: UUID(), title: "Write", completed: true, dependencies: [first.id])
        let verified = HomeGoalMilestone(id: UUID(), title: "Read", completed: true, owner: "ai")
        let open = HomeGoalMilestone(id: UUID(), title: "Send", completed: false, owner: "user")
        let goal = HomeIdeaGoal(id: UUID(), title: "Notes", milestones: [first, second, verified, open], status: "completed")
        XCTAssertFalse(HomeModel.canReopenManually(first, in: goal))
        XCTAssertTrue(HomeModel.canReopenManually(second, in: goal))
        XCTAssertFalse(HomeModel.canReopenManually(verified, in: goal))
        XCTAssertFalse(HomeModel.canReopenManually(open, in: goal))
        XCTAssertFalse(HomeModel.canReopenManually(second, in: nil))
    }
    func testIdeaConversationReportsWhenMainAIIsBusyAndKeepsTheDraft() async {
        ideasFixture.reset(); let m = model(); defer { m.shutdown() }
        m.selectedTab = "Ideas"; m.writeDraft("Unsent"); m.busy = true
        let refused = await m.prepareConversationIntent("Discuss this idea")
        XCTAssertFalse(refused); XCTAssertEqual(m.draft, "Unsent"); XCTAssertEqual(m.selectedTab, "Ideas")
        m.busy = false
        let opened = await m.prepareConversationIntent("Discuss this idea")
        XCTAssertTrue(opened); XCTAssertEqual(m.draft, "Unsent\n\nDiscuss this idea"); XCTAssertEqual(m.selectedTab, "Main chat")
        XCTAssertEqual(ideasFixture.counts().1, 0)
    }
    func testLostConversionReadsBackWithoutReplay() async {
        ideasFixture.reset("lost"); let m = model(); m.addIdea("Draft"); await m.refreshIdeas()
        let success = await m.updateIdea(m.ideas[0],goalTitle:"My goal")
        XCTAssertTrue(success); XCTAssertEqual(ideasFixture.counts().1,1); XCTAssertEqual(m.ideas.count,1)
    }
    func testInterruptedMigrationReadsExistingIdeaBeforeRetry() async {
        ideasFixture.reset("lost-create"); let m = model(); m.addIdea("Draft"); await m.refreshIdeas()
        XCTAssertNil(m.ideas[0].revision); XCTAssertNotNil(m.ideasError)
        await m.refreshIdeas(); XCTAssertNotNil(m.ideas[0].revision); XCTAssertEqual(ideasFixture.counts().0,1)
    }
    func testConflictingConversionDoesNotOverwriteRemoteStage() async {
        ideasFixture.reset("conflict"); let m = model(); m.addIdea("Draft"); await m.refreshIdeas()
        let success = await m.updateIdea(m.ideas[0],goalTitle:"My goal")
        XCTAssertFalse(success); XCTAssertEqual(m.ideas[0].state,"aside"); XCTAssertNil(m.ideas[0].goal)
        XCTAssertNotNil(m.ideasNotice); XCTAssertEqual(ideasFixture.counts().1,1)
    }
    func testMilestoneLifecycleAndSecondModelRead() async {
        ideasFixture.reset(); let m = model(); m.addIdea("Plan"); await m.refreshIdeas()
        _ = await m.updateIdea(m.ideas[0],goalTitle:"Goal")
        let id = UUID()
        let created = await m.saveMilestone(m.ideas[0],milestone:HomeGoalMilestone(id:id,title:"Step",completed:false)); XCTAssertTrue(created)
        let stale = m.ideas[0]
        // Editing must never complete a step: that only happens through verified results or
        // the confirmed manual path.
        let writes = ideasFixture.counts()
        let toggled = await m.saveMilestone(m.ideas[0],milestone:HomeGoalMilestone(id:id,title:"Step",completed:true)); XCTAssertFalse(toggled)
        XCTAssertEqual(ideasFixture.counts().1, writes.1, "A refused completion change must not reach the server")
        let edited = await m.saveMilestone(m.ideas[0],milestone:HomeGoalMilestone(id:id,title:"Edited",completed:false)); XCTAssertTrue(edited)
        let rejected = await m.saveMilestone(stale,milestone:HomeGoalMilestone(id:id,title:"Stale",completed:false)); XCTAssertFalse(rejected)
        let second = model(); await second.refreshIdeas()
        XCTAssertEqual(second.ideas[0].goal?.steps,[HomeGoalMilestone(id:id,title:"Edited",completed:false)])
        XCTAssertEqual(second.ideas[0].text,"Plan")
    }
    func testLostMilestoneReadbackDoesNotReplay() async {
        ideasFixture.reset("lost"); let m = model(); m.addIdea("Plan"); await m.refreshIdeas()
        _ = await m.updateIdea(m.ideas[0],goalTitle:"Goal")
        let saved = await m.saveMilestone(m.ideas[0],milestone:HomeGoalMilestone(id:UUID(),title:"Step",completed:false))
        XCTAssertTrue(saved); XCTAssertEqual(ideasFixture.counts().1,2); XCTAssertEqual(m.ideas[0].goal?.steps.count,1)
    }
    func testGoalProgressRetainsServerStateAndDoesNotCompleteUnfinishedSteps() throws {
        let raw = """
        {"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Read mail","created":1,"stage":"converted","revision":"r1","goal":{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Read mail","status":"blocked","completion_criteria":"Summarize new mail","blocker":"Gmail permission required","followup_enabled":true,"milestones":[{"id":"cccccccc-cccc-cccc-cccc-cccccccccccc","title":"Connect Gmail","completed":false,"criteria":"Read permission granted","owner":"user"}]}}
        """
        let value = try JSONDecoder().decode(NodeJSON.self, from: Data(raw.utf8))
        let goal = try XCTUnwrap(HomeIdea.decode(value)?.goal)
        XCTAssertEqual(goal.currentStatus, "blocked")
        XCTAssertEqual(goal.blocker, "Gmail permission required")
        XCTAssertEqual(goal.completionCriteria, "Summarize new mail")
        XCTAssertEqual(goal.steps.first?.owner, "user")
        XCTAssertEqual(goal.steps.first?.criteria, "Read permission granted")
        var inconsistent = goal; inconsistent.status = "completed"
        XCTAssertEqual(inconsistent.currentStatus, "blocked")
        let restored = try JSONDecoder().decode(HomeIdeaGoal.self, from: JSONEncoder().encode(goal))
        XCTAssertEqual(restored.steps, goal.steps)
        XCTAssertEqual(restored.currentStatus, goal.currentStatus)
    }
    func testExecutionReviewUpdatesStepWithoutCompletingWholeGoal() async {
        ideasFixture.reset(); let m = model(); m.addIdea("Report"); await m.refreshIdeas()
        _ = await m.updateIdea(m.ideas[0], goalTitle:"Report goal")
        _ = await m.saveMilestone(m.ideas[0], milestone:HomeGoalMilestone(id:UUID(),title:"Draft",completed:false))
        let before = ideasFixture.counts().1
        await m.reviewGoalExecution(.object(["turn":.string("run"),"revision":.string(m.ideas[0].revision!)]))
        XCTAssertTrue(m.ideas[0].goal!.steps[0].completed)
        XCTAssertNotEqual(m.ideas[0].goal!.status,"completed")
        XCTAssertEqual(ideasFixture.counts().1,before+1)
    }
    func testLostExecutionReviewReadsBackWithoutRepeatingWrite() async {
        ideasFixture.reset("review-lost"); let m = model(); m.addIdea("Report"); await m.refreshIdeas()
        _ = await m.updateIdea(m.ideas[0], goalTitle:"Report goal")
        _ = await m.saveMilestone(m.ideas[0], milestone:HomeGoalMilestone(id:UUID(),title:"Draft",completed:false))
        let before = ideasFixture.counts().1
        await m.reviewGoalExecution(.object(["turn":.string("run"),"revision":.string(m.ideas[0].revision!)]))
        XCTAssertTrue(m.ideas[0].goal!.steps[0].completed)
        XCTAssertEqual(ideasFixture.counts().1,before+1)
    }
    func testConversationGoalCompletionAndFollowupDecode() throws {
        let payload = #"{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Finish the report","created":100,"stage":"converted","revision":"r","goal":{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Report","status":"completed","followup_enabled":false}}"#
        let value = try JSONDecoder().decode(NodeJSON.self, from: Data(payload.utf8))
        let idea = try XCTUnwrap(HomeIdea.decode(value))
        XCTAssertEqual(idea.goal?.status, "completed")
        XCTAssertEqual(idea.goal?.followupEnabled, false)
    }
    func testConversationPlanPreservesCriteriaOwnersAndDependencies() throws {
        let payload = #"{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Report","created":100,"stage":"converted","revision":"r","goal":{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Report","status":"active","completion_criteria":"Delivered","blocker":"Needs review","milestones":[{"id":"cccccccc-cccc-cccc-cccc-cccccccccccc","title":"Draft","completed":true,"criteria":"Draft exists","owner":"ai","depends_on":[]},{"id":"dddddddd-dddd-dddd-dddd-dddddddddddd","title":"Review","completed":false,"criteria":"Reviewed","owner":"user","depends_on":["cccccccc-cccc-cccc-cccc-cccccccccccc"]}]}}"#
        let value = try JSONDecoder().decode(NodeJSON.self, from: Data(payload.utf8))
        let goal = try XCTUnwrap(HomeIdea.decode(value)?.goal)
        XCTAssertEqual(goal.completionCriteria, "Delivered")
        XCTAssertEqual(goal.blocker, "Needs review")
        XCTAssertEqual(goal.steps[0].criteria, "Draft exists")
        XCTAssertEqual(goal.steps[0].owner, "ai")
        XCTAssertEqual(goal.steps[1].dependencies, [goal.steps[0].id])
        XCTAssertTrue(goal.steps[0].completed)
        XCTAssertFalse(goal.steps[1].completed)
    }
    func testExecutionHistorySurvivesDecodeAndCacheWithoutCompletingPlan() throws {
        let payload = #"{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Check mail","created":100,"stage":"converted","revision":"r","goal":{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Mail","status":"active","execution_events":[{"id":"e1","operation":"read","state":"succeeded","at":100,"count":50}],"milestones":[{"id":"cccccccc-cccc-cccc-cccc-cccccccccccc","title":"Deliver","completed":false}]}}"#
        let value = try JSONDecoder().decode(NodeJSON.self, from: Data(payload.utf8))
        let goal = try XCTUnwrap(HomeIdea.decode(value)?.goal)
        let cached = try JSONDecoder().decode(HomeIdeaGoal.self, from: JSONEncoder().encode(goal))
        XCTAssertEqual(cached.executionEvents?.first?["count"].number, 50)
        XCTAssertEqual(cached.executionEvents?.first?["operation"].text, "read")
        XCTAssertEqual(cached.currentStatus, "active")
        XCTAssertFalse(cached.steps[0].completed)
    }
    func testLegacyGoalWithoutMilestonesStillDecodes() throws {
        let old = try JSONDecoder().decode(HomeIdeaGoal.self,from:Data("{\"id\":\"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa\",\"title\":\"Goal\"}".utf8))
        XCTAssertTrue(old.steps.isEmpty)
    }
    private func convertedIdea(_ m: HomeModel) async -> HomeIdea {
        m.addIdea("Plan"); await m.refreshIdeas()
        _ = await m.updateIdea(m.ideas[0],goalTitle:"Goal")
        return m.ideas[0]
    }
    func testDeleteIdeaGoalIsOfferedOnlyWhenNodeListsOperation() async {
        ideasFixture.reset("no-delete-goal"); let m = model(); let idea = await convertedIdea(m)
        XCTAssertFalse(m.canDeleteIdeaGoals)
        let before = ideasFixture.counts().1
        let deleted = await m.deleteIdeaGoal(idea)
        XCTAssertFalse(deleted); XCTAssertEqual(ideasFixture.counts().1,before,"A node without delete_goal is never asked")
        XCTAssertEqual(m.ideas.count,1)
        ideasFixture.setBehavior("ok")
        await m.refreshIdeas()
        XCTAssertTrue(m.canDeleteIdeaGoals)
    }
    func testDeleteIdeaGoalSendsRevisionBoundRequestAndRefreshesBothLists() async throws {
        ideasFixture.reset(); let m = model(); let idea = await convertedIdea(m)
        let revision = try XCTUnwrap(idea.revision)
        let deleted = await m.deleteIdeaGoal(idea)
        XCTAssertTrue(deleted); XCTAssertTrue(m.ideas.isEmpty)
        let (write, goalReads) = ideasFixture.snapshot()
        XCTAssertEqual(write as NSDictionary, ["action":"personal_ideas","mode":"delete_goal","revision":revision,"id":idea.id.uuidString.lowercased()] as NSDictionary)
        XCTAssertEqual(goalReads,1,"The goals overview is re-read after deletion")
        XCTAssertNil(m.ideasNotice); XCTAssertNil(m.ideasError)
    }
    func testDeleteIdeaGoalOpenExecutionShowsClearCopyAndKeepsGoal() async {
        ideasFixture.reset(); let m = model(); let idea = await convertedIdea(m)
        ideasFixture.setBehavior("goal-busy")
        let before = ideasFixture.counts().1
        let deleted = await m.deleteIdeaGoal(idea)
        XCTAssertFalse(deleted); XCTAssertEqual(m.ideas.count,1); XCTAssertNotNil(m.ideas[0].goal)
        XCTAssertEqual(m.ideasNotice,HomeModel.goalStillRunningNotice)
        XCTAssertEqual(ideasFixture.counts().1,before+1,"A refused delete is not retried")
        XCTAssertNotEqual(HomeCopy.text(HomeModel.goalStillRunningNotice,language:"zh-Hant"),HomeModel.goalStillRunningNotice)
        XCTAssertEqual(HomeCopy.text(HomeModel.goalStillRunningNotice,language:"en"),HomeModel.goalStillRunningNotice)
    }
    func testDeleteIdeaGoalLostReplyReadsBackWithoutReplayAndRejectsStaleRevision() async {
        ideasFixture.reset(); let m = model(); let stale = await convertedIdea(m)
        _ = await m.saveMilestone(m.ideas[0],milestone:HomeGoalMilestone(id:UUID(),title:"Step",completed:false))
        let before = ideasFixture.counts().1
        let refused = await m.deleteIdeaGoal(stale)
        XCTAssertFalse(refused); XCTAssertEqual(ideasFixture.counts().1,before,"A stale revision is never sent")
        ideasFixture.setBehavior("lost-delete-goal")
        let deleted = await m.deleteIdeaGoal(m.ideas[0])
        XCTAssertTrue(deleted); XCTAssertTrue(m.ideas.isEmpty); XCTAssertEqual(ideasFixture.counts().1,before+1)
    }
    func testShutdownPreventsMutations() async {
        ideasFixture.reset(); let m = model(); m.addIdea("Draft"); await m.refreshIdeas(); m.shutdown()
        let success = await m.updateIdea(m.ideas[0],stage:"aside")
        XCTAssertFalse(success); XCTAssertEqual(ideasFixture.counts().1,0)
    }
}

@MainActor final class ExternalFeedTests: XCTestCase {
    private func model(device: String) -> HomeModel {
        let api = HomeAPI(protocolClasses:[IdeasFixtureProtocol.self],credentials:{
            AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@feed:test",deviceID:device,accessToken:"fixture",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        },stillCurrent:{$0 == "@feed:test"})
        return HomeModel(userID:"@feed:test",deviceID:device,api:api,store:CredentialStore(service:UUID().uuidString))
    }
    func testFixtureHandlesConnectorStatusWithoutIdeaIdentifiers() {
        ideasFixture.reset()
        for action in ["google_status", "x_status"] {
            let (status, _, lost) = ideasFixture.response(["action":action])
            XCTAssertEqual(status,200); XCTAssertFalse(lost)
        }
        XCTAssertEqual(ideasFixture.response(["action":"unknown"]).0,400)
        XCTAssertEqual(ideasFixture.response(["action":"personal_ideas","mode":"create"]).0,400)
        XCTAssertEqual(ideasFixture.counts().0,0); XCTAssertEqual(ideasFixture.counts().1,0)
    }
    func testLoadsPublicFeedAndRestoresCacheOnFailure() async {
        ideasFixture.reset(); let device = UUID().uuidString; let first = model(device:device)
        await first.refreshFeed(); XCTAssertEqual(first.feedSnapshot["items"].items.count,1); XCTAssertFalse(first.feedFromCache)
        ideasFixture.reset("lost"); let second = model(device:device); await second.refreshFeed()
        XCTAssertEqual(second.feedSnapshot,first.feedSnapshot); XCTAssertTrue(second.feedFromCache); XCTAssertNotNil(second.feedError)
        let other = model(device:UUID().uuidString); await other.refreshFeed(); XCTAssertEqual(other.feedSnapshot,.null)
    }
    func testMalformedResponseDoesNotEraseExistingFeed() async {
        ideasFixture.reset(); let m = model(device:UUID().uuidString); await m.refreshFeed(); let snapshot = m.feedSnapshot
        ideasFixture.reset("invalid"); await m.refreshFeed()
        XCTAssertEqual(m.feedSnapshot,snapshot); XCTAssertNotNil(m.feedError); XCTAssertTrue(m.feedFromCache)
    }
    func testShutdownDoesNotReadFeed() async {
        ideasFixture.reset(); let m = model(device:UUID().uuidString); m.shutdown(); await m.refreshFeed()
        XCTAssertEqual(m.feedSnapshot,.null); XCTAssertFalse(m.feedBusy)
    }
}
private final class P1PreviewSnapshots: @unchecked Sendable {
    static let shared = P1PreviewSnapshots()
    private let lock = NSLock()
    private var rows: [String] = []
    func set(_ values: [String]) { lock.lock(); defer { lock.unlock() }; rows = values }
    func next() -> String { lock.lock(); defer { lock.unlock() }; return rows.isEmpty ? "{}" : rows.removeFirst() }
}
private final class P1PreviewProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let allowed = request.httpMethod == "GET" && request.url?.path == "/personal-ai/api/v1/chat"
        let body = allowed ? P1PreviewSnapshots.shared.next() : "{}"
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: allowed ? 200 : 405, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class P1PreviewContractTests: XCTestCase {
    private func model() -> HomeModel {
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@p1:test", deviceID: "D", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [P1PreviewProtocol.self], credentials: { session }, stillCurrent: { $0 == "@p1:test" })
        return HomeModel(userID: session.userID, deviceID: "D", api: api, store: CredentialStore(service: "co.guduu.p1.preview.tests." + UUID().uuidString))
    }
    private func snapshot(_ turn: String) -> String {
        "{\"revision\":\"r\",\"thread\":\"t\",\"runtime\":{\"streaming\":true},\"turns\":[" + turn + "]}"
    }
    func testPendingDeltasAreReplacedAndRevocationRemovesPreview() async {
        P1PreviewSnapshots.shared.set([
            snapshot(#"{"id":"a","status":"pending","partial_reply":"Hel"}"#),
            snapshot(#"{"id":"a","status":"pending","partial_reply":"Hello"}"#),
            snapshot(#"{"id":"a","status":"discarded"}"#)
        ])
        let client = model()
        await client.refreshAI(); XCTAssertEqual(client.turns.first?["partial_reply"].text, "Hel")
        XCTAssertEqual(client.turns.first?["reply"], .null)
        await client.refreshAI(); XCTAssertEqual(client.turns.first?["partial_reply"].text, "Hello")
        await client.refreshAI(); XCTAssertEqual(client.turns.first?["status"].text, "discarded")
        XCTAssertEqual(client.turns.first?["partial_reply"].text, "")
        XCTAssertEqual(client.turns.first?["reply"], .null)
        XCTAssertNil(client.replySuggestion)
    }
    func testOnlyAuthoritativeFinalSnapshotSuppliesReplyAndSuggestion() async {
        P1PreviewSnapshots.shared.set([
            snapshot(#"{"id":"b","status":"pending","partial_reply":"Draft"}"#),
            snapshot(#"{"id":"b","status":"succeeded","reply":"Verified final","prompt_suggestion":"Continue"}"#)
        ])
        let client = model(); await client.refreshAI()
        XCTAssertEqual(client.turns.first?["reply"], .null); XCTAssertNil(client.replySuggestion)
        await client.refreshAI()
        XCTAssertEqual(client.turns.first?["reply"].text, "Verified final")
        XCTAssertEqual(client.turns.first?["partial_reply"].text, "")
        XCTAssertEqual(client.replySuggestion, "Continue")
    }
}

private final class PageReadFixture: @unchecked Sendable {
    let lock = NSLock()
    var bodies: [[String: Any]] = []
    var failure = 0
    func reset() { lock.lock(); defer { lock.unlock() }; bodies = []; failure = 0 }
    func fail(_ value: Int) { lock.lock(); defer { lock.unlock() }; failure = value }
    func snapshot() -> [[String: Any]] { lock.lock(); defer { lock.unlock() }; return bodies }
    func respond(_ body: [String: Any]) -> (Int, [String: Any]) {
        lock.lock(); defer { lock.unlock() }; bodies.append(body)
        if failure != 0 { return (failure, ["error": "UNAVAILABLE"]) }
        switch body["action"] as? String {
        case "personal_ideas": return (200, ["idea_board": ["items": []]])
        case "personal_library_collection": return (200, ["library_collection": ["folders": [], "bookmarks": [], "revision": "r1"]])
        case "task_overview": return (200, ["task_overview": ["items": [["title": "Fixture goal"]]]])
        case "personal_library": return (200, ["personal_library": ["items": [["turn": body["query"] as? String ?? "", "title": "Fixture file"]], "next_cursor": ""]])
        default: return (400, ["error": "UNEXPECTED_ACTION"])
        }
    }
}
private let pageReadFixture = PageReadFixture()
private final class PageReadProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if serveChatSnapshot() { return }
        var data = request.httpBody ?? Data()
        if data.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }; data.append(contentsOf: buffer.prefix(count))
            }
        }
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        let (status, result) = pageReadFixture.respond(body)
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: result))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class PagePreloadTests: XCTestCase {
    private func model() -> HomeModel {
        let api = HomeAPI(protocolClasses: [PageReadProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@pages:test", deviceID: "D", accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@pages:test" })
        return HomeModel(userID: "@pages:test", deviceID: UUID().uuidString, api: api, store: CredentialStore(service: UUID().uuidString))
    }
    func testWarmupDoesNotNavigateOrWriteAndNavigationUsesSnapshots() async {
        pageReadFixture.reset(); let m = model(); defer { m.shutdown() }
        m.selectedTab = "Ideas"
        await m.preloadPersonalPages()
        XCTAssertTrue(pageReadFixture.snapshot().isEmpty)
        await m.refreshAI()
        await m.preloadPersonalPages()
        XCTAssertEqual(m.selectedTab, "Ideas"); XCTAssertEqual(m.resource, .null)
        XCTAssertEqual(pageReadFixture.snapshot().count, 4)
        XCTAssertEqual(pageReadFixture.snapshot().first?["mode"] as? String, "list")
        await m.loadResource("Goals", force: false)
        XCTAssertEqual(m.resource["task_overview"]["items"].items.count, 1)
        await m.loadResource("Library", force: false)
        XCTAssertEqual(m.resource["personal_library"]["items"].items.count, 1)
        await m.loadResource("Goals", force: false)
        XCTAssertEqual(m.resource["task_overview"]["items"].items.count, 1)
        XCTAssertEqual(pageReadFixture.snapshot().count, 4)
    }
    func testManualRefreshPreservesSnapshotOnServiceFailureButClearsDeniedData() async {
        pageReadFixture.reset(); let m = model(); defer { m.shutdown() }
        await m.loadResource("Goals")
        let snapshot = m.resource
        pageReadFixture.fail(503); await m.loadResource("Goals")
        XCTAssertEqual(m.resource, snapshot); XCTAssertNotNil(m.resourceError); XCTAssertFalse(m.resourceLoading)
        pageReadFixture.fail(403); await m.loadResource("Goals")
        XCTAssertEqual(m.resource, .null); XCTAssertNotNil(m.resourceError)
    }
    func testSearchKeysAndModelInstancesDoNotShareSnapshots() async {
        pageReadFixture.reset(); let m = model(); let other = model()
        defer { m.shutdown(); other.shutdown() }
        await m.loadResource("Library", query: "one", force: false)
        await m.loadResource("Library", query: "two", force: false)
        XCTAssertEqual(m.resource["personal_library"]["items"].items.first?["turn"].text, "two")
        await m.loadResource("Library", query: "one", force: false)
        XCTAssertEqual(m.resource["personal_library"]["items"].items.first?["turn"].text, "one")
        XCTAssertEqual(pageReadFixture.snapshot().count, 2)
        await other.loadResource("Library", query: "one", force: false)
        XCTAssertEqual(pageReadFixture.snapshot().count, 3)
    }
    func testShutdownDoesNotRestoreCachedPages() async {
        pageReadFixture.reset(); let m = model()
        await m.preloadPersonalPages(); let count = pageReadFixture.snapshot().count
        m.shutdown(); await m.loadResource("Goals", force: false)
        XCTAssertEqual(pageReadFixture.snapshot().count, count); XCTAssertEqual(m.resource, .null)
    }
    func testConversationEntryRejectsEmptyBusyAndStoppedSession() async {
        pageReadFixture.reset(); let m = model()
        m.writeDraft("Original draft")
        let empty = await m.prepareConversationIntent("  ")
        XCTAssertFalse(empty)
        m.busy = true
        let busy = await m.prepareConversationIntent("New idea")
        XCTAssertFalse(busy)
        m.busy = false
        XCTAssertEqual(m.draft, "Original draft")
        let accepted = await m.prepareConversationIntent("New idea")
        XCTAssertTrue(accepted)
        XCTAssertEqual(m.draft, "Original draft\n\nNew idea")
        m.shutdown()
        let stopped = await m.prepareConversationIntent("Another idea")
        XCTAssertFalse(stopped)
        XCTAssertTrue(pageReadFixture.snapshot().isEmpty)
    }
    func testSettingsEntryUsesAllowlistAndNeverMutatesSettings() async {
        pageReadFixture.reset(); let m = model(); defer { m.shutdown() }
        XCTAssertNil(SettingsConversationStarter(rawValue: "Permissions"))
        XCTAssertNil(SettingsConversationStarter(rawValue: "Account"))
        XCTAssertNil(SettingsConversationStarter(rawValue: "Connectors"))
        for starter in SettingsConversationStarter.allCases {
            for language in ["zh-Hant", "en", "ja", "ko"] {
                XCTAssertFalse(starter.prompt(language).isEmpty)
            }
            m.writeDraft("")
            let prepared = await m.prepareConversationIntent(starter.prompt("en"))
            XCTAssertTrue(prepared)
            XCTAssertTrue(m.draft.contains("confirmation action card"))
        }
        XCTAssertTrue(pageReadFixture.snapshot().isEmpty)
    }
    func testGoalEntryPreservesDraftAndDoesNotSendOrCreate() async {
        pageReadFixture.reset(); let m = model(); defer { m.shutdown() }
        m.writeDraft("Keep my draft")
        let prepared = await m.prepareGoalConversation(.health, language: "zh-Hant")
        XCTAssertTrue(prepared); XCTAssertTrue(m.draft.hasPrefix("Keep my draft\n\n"))
        XCTAssertTrue(m.draft.contains("健康")); XCTAssertTrue(m.draft.contains("確認"))
        XCTAssertEqual(m.selectedTab, "Main chat"); XCTAssertTrue(pageReadFixture.snapshot().isEmpty)
    }
}

final class FilePreviewTests: XCTestCase {
    func testCSVPreservesQuotesCommasNewlinesAndEmptyCells() {
        XCTAssertEqual(PreviewContent.csv("name,note,last\r\nA,\"one,two\",\r\nB,\"two\nlines and \"\"quotes\"\"\",end\r\n"), [["name","note","last"],["A","one,two",""],["B","two\nlines and \"quotes\"","end"]])
        XCTAssertEqual(PreviewContent.csv("=1+1,@formula"), [["=1+1","@formula"]])
    }
    func testCSVPreviewLimitDoesNotParseUnboundedRows() {
        XCTAssertLessThanOrEqual(PreviewContent.csv(String(repeating: "a,b\n", count: 5000)).count, 2001)
    }
    func testTextBOMAndInvalidEncoding() {
        XCTAssertEqual(PreviewContent.text(Data([0xef,0xbb,0xbf])+Data("# 中文".utf8)), "# 中文")
        XCTAssertEqual(PreviewContent.text("中文".data(using: .utf16)!), "中文")
        XCTAssertNil(PreviewContent.text(Data([0xff,0x00,0x81])))
    }
    func testThumbnailsForPicturesAndTextButNotForDamagedOrAudioFiles() async throws {
        let png = UIGraphicsImageRenderer(size: CGSize(width: 800, height: 400)).pngData { UIColor.red.setFill(); $0.fill(CGRect(x: 0, y: 0, width: 800, height: 400)) }
        let rendered = try await FileThumbnail.render(png, ext: "PNG")
        let picture = try XCTUnwrap(rendered.flatMap { UIImage(data: $0) })
        XCTAssertEqual(picture.size.width / picture.size.height, 2, accuracy: 0.02)
        XCTAssertLessThanOrEqual(picture.size.width, FileThumbnail.side * 6)
        let note = try await FileThumbnail.render(Data("# Plan\n- one".utf8), ext: "md")
        XCTAssertNotNil(note)
        for (bytes, ext) in [(Data("broken".utf8), "png"), (Data("broken".utf8), "pdf"), (Data("broken".utf8), "mp4"), (Data(" \n".utf8), "txt"), (png, "wav"), (png, "zip")] {
            let none = try await FileThumbnail.render(bytes, ext: ext)
            XCTAssertNil(none, ext)
        }
    }
    func testFileTypesHaveDistinctIcons() {
        let symbols = ["png", "mp4", "wav", "pdf", "docx", "xlsx", "pptx", "md", "json", "txt", "zip", "unknown"].map(FileThumbnail.symbol)
        XCTAssertEqual(Set(symbols).count, symbols.count)
        for symbol in symbols { XCTAssertNotNil(UIImage(systemName: symbol), symbol) }
        XCTAssertEqual(FileThumbnail.symbol("JPG"), "photo")
    }
    @MainActor func testOfficePreviewNetworkBlockCompiles() async throws {
        let list = try await WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "test-office-offline", encodedContentRuleList: OfficePreviewRules.offline)
        XCTAssertNotNil(list)
    }
    func testLibraryBytesRejectWrongScopeNameAndCorruption() throws {
        var item: [String: NodeJSON] = ["thread":.string("thread"),"turn":.string("turn"),"kind":.string("files"),"index":.number(0),"name":.string("note.md"),"original_name":.string("note.md"),"rendition":.string("original"),"size":.number(5),"encoding":.string("base64"),"content":.string("aGVsbG8="),"digest":.string("2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")]
        func read() throws -> Data { try PreviewContent.libraryBytes(.object(["library_download":.object(item)]), thread:"thread",turn:"turn",kind:"files",index:0,name:"note.md").1 }
        XCTAssertEqual(try read(),Data("hello".utf8))
        for (key, wrong): (String, NodeJSON) in [("thread",.string("other")),("turn",.string("other")),("kind",.string("uploads")),("index",.number(1)),("name",.string("../secret.md")),("original_name",.string("other.md")),("content",.string("d3Jvbmc=")),("size",.number(6))] {
            let before = item[key]; item[key] = wrong; XCTAssertThrowsError(try read(), key); item[key] = before
        }
    }
}

final class PreviewDiskCacheTests: XCTestCase {
    func testEncryptedPersistenceScopeExpiryAndCorruption() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let cache = PreviewDiskCache(root: root, lifetime: 60)
        let bytes = Data("private fixture attachment".utf8)
        await cache.write(bytes, scope: "node/account/token", locator: "file/revision1")
        let hit = await cache.read(scope: "node/account/token", locator: "file/revision1")
        XCTAssertEqual(hit, bytes)
        let persisted = PreviewDiskCache(root: root, lifetime: 60)
        let restored = await persisted.read(scope: "node/account/token", locator: "file/revision1")
        XCTAssertEqual(restored, bytes)
        for scope in ["other/account/token", "node/other/token", "node/account/renewed"] {
            let miss = await cache.read(scope: scope, locator: "file/revision1")
            XCTAssertNil(miss)
        }
        let revisionMiss = await cache.read(scope: "node/account/token", locator: "file/revision2")
        XCTAssertNil(revisionMiss)
        let disk = root.appendingPathComponent(PreviewDiskCache.key(scope: "node/account/token", locator: "file/revision1"))
        XCTAssertNotEqual(try Data(contentsOf: disk), bytes)
        let expired = await cache.read(scope: "node/account/token", locator: "file/revision1", now: Date().addingTimeInterval(61))
        XCTAssertNil(expired)
        await cache.write(bytes, scope: "node/account/token", locator: "file/revision1")
        try Data("corrupted".utf8).write(to: disk)
        let corrupt = await cache.read(scope: "node/account/token", locator: "file/revision1")
        XCTAssertNil(corrupt)
    }
    func testCacheHasHardDiskBudget() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let cache = PreviewDiskCache(root: root, limit: 1000)
        for index in 0..<10 { await cache.write(Data(repeating: 42, count: 400), scope: "test", locator: String(index)) }
        let total = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: [.fileSizeKey]).reduce(0) { sum, url in sum + ((try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
        XCTAssertLessThanOrEqual(total, 1000)
    }
}

private final class PreviewRequestRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    private var status = 200
    func reset(_ status: Int = 200) { lock.lock(); defer { lock.unlock() }; count = 0; self.status = status }
    func record() -> Int { lock.lock(); defer { lock.unlock() }; count += 1; return status }
    func total() -> Int { lock.lock(); defer { lock.unlock() }; return count }
}
private let previewRequestRecorder = PreviewRequestRecorder()
private final class PreviewDownloadProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let status = previewRequestRecorder.record()
        if request.url!.path.contains("/state/m.room.member/") || request.url!.path.contains("/media/download/") {
            let bytes = request.url!.path.contains("/state/") ? Data("{\"membership\":\"join\"}".utf8) : Data("hello".utf8)
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: bytes); client?.urlProtocolDidFinishLoading(self)
            return
        }
        let value: [String: Any] = ["generated_download": ["thread": "t", "turn": "turn", "name": "test.txt", "encoding": "utf8", "content": "hello", "size": 5, "digest": "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"]]
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: value))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
@MainActor final class PreviewDownloadTests: XCTestCase {
    private func api(token: String, current: @escaping (String) -> Bool = { _ in true }) -> HomeAPI {
        HomeAPI(protocolClasses: [PreviewDownloadProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@preview:test", deviceID: "D", accessToken: token, refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: current)
    }
    func testConcurrentAndRepeatedReadsDownloadOnceAndRevisionMisses() async throws {
        previewRequestRecorder.reset()
        let token = UUID().uuidString, api = api(token: UUID().uuidString)
        let body: [String: NodeJSON] = ["action": .string("file_download"), "thread": .string("t"), "turn": .string("turn"), "revision": .number(1)]
        async let first = api.previewAttachment(body)
        async let second = api.previewAttachment(body)
        let (one, two) = try await (first, second)
        XCTAssertEqual(one, two)
        _ = try await api.previewAttachment(body)
        XCTAssertEqual(previewRequestRecorder.total(), 1)
        var changed = body; changed["revision"] = .number(2)
        _ = try await api.previewAttachment(changed)
        XCTAssertEqual(previewRequestRecorder.total(), 2)
        _ = try await self.api(token: token).previewAttachment(body)
        XCTAssertEqual(previewRequestRecorder.total(), 3)
        _ = try await self.api(token: token).previewAttachment(body)
        XCTAssertEqual(previewRequestRecorder.total(), 3, "A fresh API instance reuses encrypted disk data")
    }
    func testMediaBodyIsCappedWhileStreaming() async throws {
        func stream(_ count: Int) -> AsyncStream<UInt8> {
            AsyncStream { continuation in for _ in 0..<count { continuation.yield(7) }; continuation.finish() }
        }
        let small = try await HomeAPI.collect(stream(100_000), limit: 200_000)
        XCTAssertEqual(small.count, 100_000)
        let exact = try await HomeAPI.collect(stream(131_072), limit: 131_072)
        XCTAssertEqual(exact.count, 131_072)
        do { _ = try await HomeAPI.collect(stream(300_000), limit: 200_000); XCTFail("Oversized body accepted") } catch {}
        do { _ = try await HomeAPI.collect(stream(200_001), limit: 200_000); XCTFail("Body one byte over the limit accepted") } catch {}
    }
    func testAttachmentPreviewGateLimitsConcurrentDownloads() async {
        let gate = AttachmentPreviewGate(limit: 2)
        await gate.acquire(); await gate.acquire()
        let third = Task { await gate.acquire(); return true }
        try? await Task.sleep(for: .milliseconds(50))
        let runningBefore = await gate.running
        XCTAssertEqual(runningBefore, 2)
        await gate.release()
        let admitted = await third.value
        XCTAssertTrue(admitted, "A waiting preview starts once a slot frees")
        await gate.release(); await gate.release()
        let idle = await gate.running
        XCTAssertEqual(idle, 0)
    }
    func testRoomMembershipIsRecheckedBeforeCachedMedia() async throws {
        previewRequestRecorder.reset()
        let api = api(token: UUID().uuidString)
        let first = try await api.previewMedia(uri: "mxc://test/file", room: "!room:test")
        let second = try await api.previewMedia(uri: "mxc://test/file", room: "!room:test")
        XCTAssertEqual(first, second)
        XCTAssertEqual(previewRequestRecorder.total(), 3, "Two membership checks, one download")
        previewRequestRecorder.reset(403)
        do { _ = try await api.previewMedia(uri: "mxc://test/file", room: "!room:test"); XCTFail("Revoked membership must not expose cache") } catch {}
        XCTAssertEqual(previewRequestRecorder.total(), 1)
    }
    func testFailuresAndNonDownloadActionsAreNeverCached() async throws {
        previewRequestRecorder.reset(403)
        let api = api(token: UUID().uuidString)
        let body: [String: NodeJSON] = ["action": .string("file_download"), "thread": .string("t"), "revision": .number(1)]
        for _ in 0..<2 {
            do { _ = try await api.previewAttachment(body); XCTFail("Expected denial") } catch {}
        }
        XCTAssertEqual(previewRequestRecorder.total(), 2)
        do { _ = try await api.previewAttachment(["action": .string("natural"), "thread": .string("t"), "revision": .number(1)]); XCTFail("Writes must not enter cache") } catch {}
        XCTAssertEqual(previewRequestRecorder.total(), 2)
        do { _ = try await self.api(token: UUID().uuidString, current: { _ in false }).previewAttachment(body); XCTFail("Wrong account") } catch {}
        XCTAssertEqual(previewRequestRecorder.total(), 2)
    }
}

final class MobileCLIProtocolSafetyTests: XCTestCase {
    private func response(_ head: String, _ body: String = "") -> Data { Data((head + "\r\n\r\n" + body).utf8) }

    func testParsesCompleteResponse() {
        let data = response("HTTP/1.1 200 OK\r\nContent-Length: 11", #"{"ok":true}"#)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: false), .response(200, Data(#"{"ok":true}"#.utf8)))
    }

    func testWaitsForMissingBodyAndRejectsTruncation() {
        let data = response("HTTP/1.1 200 OK\r\nContent-Length: 20", "short")
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: false), .incomplete)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: true), .invalid)
    }

    func testRejectsNegativeOrHugeContentLengthWithoutTrapping() {
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(response("HTTP/1.1 200 OK\r\nContent-Length: -5", "{}"), complete: false), .invalid)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(response("HTTP/1.1 200 OK\r\nContent-Length: 99999999999", "{}"), complete: false), .invalid)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(response("HTTP/1.1 200 OK\r\nContent-Length: abc", "{}"), complete: true), .invalid)
    }

    func testRejectsOversizedBuffer() {
        let data = Data(count: MobileCLIClient.maxHTTPResponseBytes + 1)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: false), .invalid)
    }

    func testBodyWithoutLengthEndsAtConnectionClose() {
        let data = response("HTTP/1.1 200 OK", #"{"a":1}"#)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: false), .incomplete)
        XCTAssertEqual(MobileCLIClient.parseHTTPResponse(data, complete: true), .response(200, Data(#"{"a":1}"#.utf8)))
    }

    func testDecisionRetriesOnlyOnDefinitiveRevisionConflict() {
        XCTAssertTrue(MobileCLIClient.mayRetryDecision(after: NodeFailure(status: 409, code: "REVISION")))
        XCTAssertFalse(MobileCLIClient.mayRetryDecision(after: URLError(.timedOut)))
        XCTAssertFalse(MobileCLIClient.mayRetryDecision(after: URLError(.networkConnectionLost)))
        XCTAssertFalse(MobileCLIClient.mayRetryDecision(after: NodeFailure(status: 502, code: "GATEWAY")))
    }
}

@MainActor
final class MobileCLITokenStorageTests: XCTestCase {
    func testLegacyTokensMoveToKeychainPerAccountAndSignOutRemovesAll() throws {
        let store = CredentialStore(service: "co.guduu.mobile.tests.mobilecli." + UUID().uuidString)
        let suite = "co.guduu.tests.mobilecli." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { try? store.removeAll(); defaults.removePersistentDomain(forName: suite) }
        let prefix = MobileCLIClient.legacyTokenPrefix
        defaults.set("token-a", forKey: prefix + "@a:test.mac-1")
        defaults.set("token-b", forKey: prefix + "@b:test.mac-1")

        XCTAssertEqual(MobileCLIClient.loadTokens(actor: "@a:test", store: store, defaults: defaults), ["mac-1": "token-a"])
        XCTAssertNil(defaults.string(forKey: prefix + "@a:test.mac-1"), "Legacy plain copy must be removed")
        XCTAssertEqual(try store.load([String: String].self, account: "@a:test"), ["mac-1": "token-a"])
        XCTAssertEqual(MobileCLIClient.loadTokens(actor: "@a:test", store: store, defaults: defaults), ["mac-1": "token-a"])
        XCTAssertTrue(MobileCLIClient.loadTokens(actor: "", store: store, defaults: defaults).isEmpty, "No shared empty-account scope")

        MobileCLIClient.removeAllTokens(store: store, defaults: defaults)
        XCTAssertNil(try store.load([String: String].self, account: "@a:test"))
        XCTAssertNil(defaults.string(forKey: prefix + "@b:test.mac-1"))
    }
}

@MainActor
final class ReviewLowPriorityTests: XCTestCase {
    func testFullSyncPrunesRoomsLeftWhileTokenWasInvalid() async throws {
        let api = HomeAPI(protocolClasses: [UnknownPositionSyncProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D",
                        accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api, store: CredentialStore(service: UUID().uuidString))
        await model.sync(force: true)
        XCTAssertNotNil(model.rooms["!room:test"])
        // Left during the gap: a full sync omits it from join/invite.
        model.rooms["!left:test"] = HomeRoom(id: "!left:test")
        await model.sync(force: true)   // token rejected with M_UNKNOWN_POS
        XCTAssertNotNil(model.rooms["!left:test"], "Nothing is pruned without an authoritative full sync")
        await model.sync(force: true)   // full resync
        XCTAssertNil(model.rooms["!left:test"], "The full resync after a reset must prune rooms no longer joined")
        XCTAssertNotNil(model.rooms["!room:test"])
    }

    func testFeedStoriesFromDifferentSourcesNeverShareAnIdentity() {
        let a: NodeJSON = .object(["id": .string("1"), "source_id": .string("x")])
        let b: NodeJSON = .object(["id": .string("1"), "source_id": .string("youtube")])
        XCTAssertNotEqual(HomeModel.feedIdentity(a), HomeModel.feedIdentity(b))
        XCTAssertEqual(HomeModel.orderFeed([a, b], mode: "latest").count, 2)
    }

    func testLibraryNeverClaimsNothingWhileOlderConversationsRemain() {
        for filter in ["all", "generated", "uploads", "saved"] {
            XCTAssertEqual(HomeModel.libraryEmpty(filter: filter, searching: false, hasMore: true).title, "Nothing in your recent conversations")
        }
        XCTAssertEqual(HomeModel.libraryEmpty(filter: "all", searching: true, hasMore: true).title, "Nothing in your recent conversations")
        XCTAssertEqual(HomeModel.libraryEmpty(filter: "all", searching: true, hasMore: false).title, "No matching resources")
        let endings = ["all", "generated", "uploads", "saved", String(repeating: "a", count: 32)].map { HomeModel.libraryEmpty(filter: $0, searching: false, hasMore: false).title }
        XCTAssertEqual(Set(endings).count, 5, "Each filter explains its own empty list")
    }
    func testLibraryFoldersSortByNameAndHeadingIsNotRepeated() {
        let folders: [NodeJSON] = [("1", "Travel"), ("2", "invoices"), ("3", "Work")].map { .object(["id": .string($0.0), "name": .string($0.1)]) }
        XCTAssertEqual(HomeModel.libraryFolders(folders).map { $0["name"].text }, ["invoices", "Travel", "Work"])
        let cut = HomeModel.libraryHeading(title: "Return only the deadline weekday fr", excerpt: "Return only the deadline weekday from the file.")
        XCTAssertEqual(cut.title, "Return only the deadline weekday from the file."); XCTAssertEqual(cut.excerpt, "")
        let named = HomeModel.libraryHeading(title: "Kyoto", excerpt: "Plan three days.")
        XCTAssertEqual(named.title, "Kyoto"); XCTAssertEqual(named.excerpt, "Plan three days.")
        XCTAssertEqual(HomeModel.libraryHeading(title: "", excerpt: "Draw a poster").title, "Draw a poster")
    }

    func testLibraryRowsKeyByTurnNotPosition() {
        let a: NodeJSON = .object(["turn": .string("t1")]), b: NodeJSON = .object(["turn": .string("t2")])
        let keys = Dictionary(uniqueKeysWithValues: HomeModel.libraryRowKeys([a, b]).map { ($0.item["turn"].text, $0.key) })
        let moved = Dictionary(uniqueKeysWithValues: HomeModel.libraryRowKeys([b, a]).map { ($0.item["turn"].text, $0.key) })
        XCTAssertEqual(keys, moved)
        let duplicated = HomeModel.libraryRowKeys([a, a, .object([:]), .object([:])]).map(\.key)
        XCTAssertEqual(Set(duplicated).count, 4, "Repeated or missing turns still get distinct row identities")
        let files = HomeModel.libraryFileKeys(turn: "t1", kind: "files", files: [.string("a.txt"), .string("a.txt")]).map(\.key)
        XCTAssertEqual(files, ["t1|files|0|a.txt", "t1|files|1|a.txt"])
    }

    func testGoalRowsKeyByRoomAndTaskNotPosition() {
        let first: NodeJSON = .object(["room_id": .string("!a:test"), "id": .string("t1")])
        let second: NodeJSON = .object(["room_id": .string("!b:test"), "id": .string("t2")])
        let keys = PersonalGoalsPane.keyedTasks([first, second]).map(\.key)
        let reordered = PersonalGoalsPane.keyedTasks([second, first]).map(\.key)
        XCTAssertEqual(keys, ["!a:test|t1", "!b:test|t2"])
        XCTAssertEqual(reordered, ["!b:test|t2", "!a:test|t1"], "Keys follow the goal, not its position")
        let duplicates = PersonalGoalsPane.keyedTasks([first, first, .object([:])]).map(\.key)
        XCTAssertEqual(Set(duplicates).count, 3, "Keys stay unique")
    }
}

final class UnknownPositionSyncProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let url = request.url!
        var status = 200
        var body = "{}"
        if url.path.hasSuffix("/sync") {
            if url.query?.contains("since=") == true {
                status = 400; body = #"{"errcode":"M_UNKNOWN_POS","error":"Unknown position"}"#
            } else {
                body = #"{"next_batch":"cursor-1","rooms":{"join":{"!room:test":{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"personal"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}}]},"timeline":{"events":[]}}}}}"#
            }
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

/// Answers the live view like the node: a picture once, then only its number.
final class CloudBrowserFixtureProtocol: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var seen: [[String: String]] = []
    static func reset() { lock.withLock { seen = [] } }
    static func bodies() -> [[String: String]] { lock.withLock { seen } }
    static func actions() -> [String] { bodies().map { $0["action"] ?? "" } }
    static let picture: String = {
        let format = UIGraphicsImageRendererFormat(); format.scale = 1
        return UIGraphicsImageRenderer(size: CloudBrowserFrame.size, format: format).jpegData(withCompressionQuality: 0.6) { context in
            UIColor.white.setFill(); context.fill(CGRect(origin: .zero, size: CloudBrowserFrame.size))
            let large: [NSAttributedString.Key: Any] = [.font: UIFont.boldSystemFont(ofSize: 44)]
            let small: [NSAttributedString.Key: Any] = [.font: UIFont.systemFont(ofSize: 28)]
            ("Sign in to Table Example" as NSString).draw(at: CGPoint(x: 80, y: 120), withAttributes: large)
            for (row, name) in ["Email", "Password"].enumerated() {
                (name as NSString).draw(at: CGPoint(x: 80, y: 260 + row * 160), withAttributes: small)
                UIColor.lightGray.setStroke(); UIBezierPath(rect: CGRect(x: 80, y: 305 + row * 160, width: 740, height: 70)).stroke()
            }
        }.base64EncodedString()
    }()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var part = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let count = stream.read(&part, maxLength: part.count); if count <= 0 { break }; bytes.append(contentsOf: part.prefix(count)) }
        }
        let body = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: String] ?? [:]
        Self.lock.withLock { Self.seen.append(body) }
        var answer: [String: Any] = ["state": "owner_control"]
        if body["action"] == "cloud_browser_view" {
            answer = ["state": "live", "number": "2", "control": "owner"]
            if body["after"] != "2" { answer["image"] = Self.picture }
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: ["cloud_browser": answer]))
        client?.urlProtocolDidFinishLoading(self)
    }
}

final class ChatDeleteFixtureProtocol: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var seen: [[String: Any]] = []
    static let threads = [("main", "GuDuu"), ("thread", "Background colour"), ("old", "Old plan")]
    static func reset() { lock.withLock { seen = [] } }
    static func bodies() -> [[String: Any]] { lock.withLock { seen } }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var part = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let count = stream.read(&part, maxLength: part.count); if count <= 0 { break }; bytes.append(contentsOf: part.prefix(count)) }
        }
        let body = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] ?? [:]
        Self.lock.withLock { Self.seen.append(body) }
        let gone = body["thread"] as? String ?? ""
        let answer: [String: Any] = ["thread": gone == "thread" ? "main" : "thread", "main_thread": "main", "revision": "rev2", "can_send": true,
                                     "threads": Self.threads.filter { $0.0 != gone }.map { ["id": $0.0, "title": $0.1] }]
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: answer))
        client?.urlProtocolDidFinishLoading(self)
    }
}

extension HomeTests {
    func testSkinsAreCompleteAndDefaultIsClearBlue() {
        XCTAssertEqual(Skin.standard, .clearBlue)
        XCTAssertEqual(Set(Skin.allCases.map(\.rawValue)).count, Skin.allCases.count)
        for skin in Skin.allCases {
            XCTAssertEqual(skin.palette.ansiDark.count, 16, skin.rawValue)
            XCTAssertEqual(skin.palette.ansiLight.count, 16, skin.rawValue)
            for language in ["zh-Hant", "en", "ja", "ko"] { XCTAssertFalse(skin.name(language).isEmpty) }
        }
        XCTAssertNil(Skin(rawValue: "unknown"), "an unknown saved value falls back to the default")
    }
}

extension HomeTests {
    func testGuDuuPopupsStayOnScreenAndFlipAboveNearTheBottom() {
        let bounds = CGRect(x: 0, y: 0, width: 800, height: 600)
        let size = CGSize(width: 200, height: 120)
        // Below and leading-aligned when it fits.
        XCTAssertEqual(GuDuuPopupLayout.origin(anchor: CGRect(x: 100, y: 100, width: 40, height: 30), size: size, bounds: bounds), CGPoint(x: 100, y: 134))
        // Flips above a control near the bottom edge.
        XCTAssertEqual(GuDuuPopupLayout.origin(anchor: CGRect(x: 100, y: 540, width: 40, height: 30), size: size, bounds: bounds).y, 540 - 4 - 120)
        // Trailing-aligned near the right edge, never off screen.
        XCTAssertEqual(GuDuuPopupLayout.origin(anchor: CGRect(x: 780, y: 10, width: 0, height: 0), size: size, bounds: bounds).x, 580)
        let huge = GuDuuPopupLayout.origin(anchor: .zero, size: CGSize(width: 900, height: 900), bounds: bounds)
        XCTAssertEqual(huge, CGPoint(x: 8, y: 8))
    }
}

extension HomeTests {
    func testGuDuuControlsMapPositionsToValues() {
        XCTAssertEqual(GuDuuControlMetrics.switchSize, CGSize(width: 34, height: 20))
        XCTAssertEqual(GuDuuControlMetrics.knob, 16)
        let range = 0.0...200.0
        XCTAssertEqual(GuDuuControlMetrics.sliderValue(x: 50, width: 100, range: range), 100)
        XCTAssertEqual(GuDuuControlMetrics.sliderValue(x: -20, width: 100, range: range), 0)
        XCTAssertEqual(GuDuuControlMetrics.sliderValue(x: 140, width: 100, range: range), 200)
        XCTAssertEqual(GuDuuControlMetrics.sliderValue(x: 30, width: 0, range: range), 0)
        XCTAssertEqual(GuDuuControlMetrics.fraction(150, in: range), 0.75)
        XCTAssertEqual(GuDuuControlMetrics.fraction(500, in: range), 1)
        XCTAssertEqual(GuDuuControlMetrics.fraction(3, in: 5.0...5.0), 0)
    }

    func testGuDuuDisclosureDescribesStateAndCount() {
        XCTAssertFalse(GuDuuDisclosureCopy.state(true).isEmpty)
        XCTAssertNotEqual(GuDuuDisclosureCopy.state(true), GuDuuDisclosureCopy.state(false))
        XCTAssertTrue(GuDuuDisclosureCopy.count(3).contains("3"))
    }

    func testGuDuuTooltipPlacementPointsAtTheControl() {
        let bounds = CGRect(x: 0, y: 0, width: 800, height: 600)
        let size = CGSize(width: 120, height: 24)
        let place = { (anchor: CGRect, edge: GuDuuTooltipEdge) in
            GuDuuTooltipLayout.place(anchor: anchor, size: size, bounds: bounds, edge: edge)
        }
        // Centred under the control, 8 points below it, arrow on its top edge at the control.
        let below = place(CGRect(x: 340, y: 100, width: 40, height: 30), .bottom)
        XCTAssertEqual(below.origin, CGPoint(x: 300, y: 138))
        XCTAssertEqual(below.arrow, CGPoint(x: 360, y: 138))
        // Kept inside the left edge; the arrow still points at the control.
        let left = place(CGRect(x: 0, y: 100, width: 40, height: 30), .bottom)
        XCTAssertEqual(left.origin.x, 8)
        XCTAssertEqual(left.arrow.x, 20)
        // Flipped above when there is no room below, arrow on the bottom edge.
        let above = place(CGRect(x: 340, y: 560, width: 40, height: 30), .bottom)
        XCTAssertEqual(above.origin.y, 528)
        XCTAssertEqual(above.arrow.y, 552)
        // Beside a navigation rail icon, vertically centred, arrow on the left edge.
        let rail = place(CGRect(x: 14, y: 300, width: 40, height: 40), .trailing)
        XCTAssertEqual(rail.origin, CGPoint(x: 62, y: 308))
        XCTAssertEqual(rail.arrow, CGPoint(x: 62, y: 320))
        // No room on the right: falls back to below.
        XCTAssertEqual(place(CGRect(x: 740, y: 300, width: 40, height: 40), .trailing).origin.y, 348)
    }

    func testGuDuuDatePickerKeepsTimeAndStaysInRange() throws {
        let zone = try XCTUnwrap(TimeZone(identifier: "Asia/Tokyo"))
        let calendar = GuDuuDateMath.calendar(zone)
        let start = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 14, hour: 9, minute: 30)))
        let range = start...(calendar.date(byAdding: .day, value: 30, to: start) ?? start)
        // Picking another day keeps 09:30.
        let day = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 20)))
        let moved = GuDuuDateMath.combine(day: day, time: start, calendar: calendar, range: range)
        XCTAssertEqual(calendar.dateComponents([.day, .hour, .minute], from: moved), DateComponents(day: 20, hour: 9, minute: 30))
        // An earlier hour on the first day is clamped to the start of the range.
        XCTAssertEqual(GuDuuDateMath.setting(hour: 8, of: start, calendar: calendar, range: range), start)
        // Days before the range are unavailable; the first day is available.
        XCTAssertFalse(GuDuuDateMath.dayAllowed(try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 13))), calendar: calendar, range: range))
        XCTAssertTrue(GuDuuDateMath.dayAllowed(try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 14))), calendar: calendar, range: range))
        // December 2026 starts on a Tuesday.
        let grid = GuDuuDateMath.grid(month: start, calendar: calendar)
        XCTAssertEqual(grid.compactMap { $0 }.count, 31)
        XCTAssertEqual(grid.prefix { $0 == nil }.count, (3 - calendar.firstWeekday + 7) % 7)
    }
}

final class DawnChapterTests: XCTestCase {
    func testPaperFallbackPreservesEveryExplicitSkinAcrossLaunches() throws {
        let suite = "DawnChapterTests." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = SkinStore(defaults: defaults)
        XCTAssertTrue(store.usesPaper)
        for choice in Skin.allCases {
            store.skin = choice
            let reopened = SkinStore(defaults: defaults)
            XCTAssertFalse(reopened.usesPaper)
            XCTAssertEqual(reopened.skin, choice)
        }
        store.restorePaper()
        XCTAssertTrue(SkinStore(defaults: defaults).usesPaper)
    }

    func testCoverBoundsAndAdaptivePaper() {
        XCTAssertEqual(Dawn.coverWidth(320), 150)
        XCTAssertEqual(Dawn.coverWidth(402), 168.84, accuracy: 0.01)
        XCTAssertEqual(Dawn.coverWidth(1024), 184)
        XCTAssertEqual(Dawn.palette.background.1, 0xFAF8F5)
        XCTAssertEqual(Dawn.palette.background.0, 0x15130F)
        XCTAssertEqual(Dawn.palette.button.0, 0x5AA5FF)
        XCTAssertEqual(Dawn.palette.buttonInk.1, 0xFFFFFF)
    }

    @MainActor func testRulerUsesRealDayLength() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(identifier: "America/Los_Angeles"))
        for month in [3, 11] {
            let date = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: month, day: month == 3 ? 8 : 1)))
            let day = try XCTUnwrap(calendar.dateInterval(of: .day, for: date))
            XCTAssertEqual(DawnWelcome.elapsed(date, calendar: calendar), 0)
            XCTAssertEqual(DawnWelcome.elapsed(date.addingTimeInterval(day.duration / 2), calendar: calendar), 0.5)
        }
    }
}

final class DuetLayoutTests: XCTestCase {
    func testSkeletonKeepsCachedContentAndErrorsVisible() {
        XCTAssertTrue(DuetSkeleton.needsHistory(switching: false, loading: true, hasContent: false, failed: false))
        XCTAssertFalse(DuetSkeleton.needsHistory(switching: false, loading: true, hasContent: true, failed: false))
        XCTAssertFalse(DuetSkeleton.needsHistory(switching: false, loading: true, hasContent: false, failed: true))
        XCTAssertFalse(DuetSkeleton.needsHistory(switching: false, loading: false, hasContent: false, failed: false))
        XCTAssertTrue(DuetSkeleton.needsHistory(switching: true, loading: false, hasContent: true, failed: false))
    }

    func testShimmerTravelsLeftToRightAndResetsOffscreen() {
        let positions = (0...174).map { DuetSkeleton.center(at: Double($0) / 100) }
        XCTAssertEqual(positions, positions.sorted())
        XCTAssertLessThan(DuetSkeleton.center(at: 0), -0.31)
        XCTAssertGreaterThan(DuetSkeleton.center(at: 1.74), 1.31)
        XCTAssertEqual(DuetSkeleton.center(at: 0), DuetSkeleton.center(at: 1.75))
    }


    func testDuetAndDawnRemainDistinctAcrossLaunches() throws {
        let suite = "DuetLayoutTests." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = SkinStore(defaults: defaults)
        XCTAssertTrue(store.usesDuet)
        store.restorePaper()
        XCTAssertFalse(SkinStore(defaults: defaults).usesDuet)
        store.selectDuet()
        XCTAssertTrue(SkinStore(defaults: defaults).usesDuet)
        for skin in Skin.allCases {
            store.skin = skin
            XCTAssertFalse(SkinStore(defaults: defaults).usesDuet)
            XCTAssertEqual(SkinStore(defaults: defaults).skin, skin)
        }
    }
    func testNavigationAndContrast() {
        for locale in ["zh-Hant", "zh-Hans", "ko", "ja", "en"] {
            XCTAssertEqual(Set(Duet.labels(locale)).count, 3)
        }
        XCTAssertEqual(Duet.palette.background.1, 0xF9F9F7)
        XCTAssertEqual(Duet.palette.button.1, 0x005EC8)
        XCTAssertNotEqual(Duet.palette.ink.0, Duet.palette.selection.0)
        XCTAssertNotEqual(Duet.palette.ink.1, Duet.palette.selection.1)
    }
}

final class ChatContractTests: XCTestCase {
    func testStartupCompatibility() {
        var state: [String:NodeJSON] = ["thread":.string("a"), "revision":.string("b")]
        XCTAssertFalse(ChatContract(.null).allows("goal_schedule"))
        XCTAssertTrue(ChatContract(.object(state)).allows("apple_subscription_catalog"))
        state["resident_read_version"] = .string("aggregate-v1")
        XCTAssertFalse(ChatContract(.object(state)).allows("personal_library"))
        state["chat_contract"] = .object(["version":.number(2), "background":.array([.string("goal_schedule")])])
        XCTAssertFalse(ChatContract(.object(state)).allows("goal_schedule"))
        state["chat_contract"] = .object(["version":.number(1), "executor":.string("read-v1"),
                                          "background":.array([.string("personal_library")])])
        let current = ChatContract(.object(state))
        XCTAssertTrue(current.allows("personal_library"))
        XCTAssertFalse(current.allows("goal_schedule"))
        XCTAssertFalse(current.allows("apple_subscription_catalog"))
        let card = NodeJSON.object(["state":.string("active"), "goal":.string("id"), "simulation":.bool(false)])
        XCTAssertTrue(current.executing(.object(["goal_receipt":.string("id"),"goal_progress":card])))
        XCTAssertFalse(current.executing(.object(["goal_receipt":.string("other"),"goal_progress":card])))
    }
}

/// The Mac's back and forward buttons.
final class DeskTrailTests: XCTestCase {
    func testBackAndForwardReturnToVisitedPages() {
        var trail = DeskTrail()
        trail.moved(from: "chat:a", to: "tab:Goals")
        trail.moved(from: "tab:Goals", to: "tab:Ideas")
        XCTAssertEqual(trail.step(back: true, from: "tab:Ideas"), "tab:Goals")
        // Arriving at the requested page is not a new visit.
        trail.moved(from: "tab:Ideas", to: "tab:Goals")
        XCTAssertEqual(trail.back, ["chat:a"])
        XCTAssertEqual(trail.forward, ["tab:Ideas"])
        XCTAssertEqual(trail.step(back: false, from: "tab:Goals"), "tab:Ideas")
        trail.moved(from: "tab:Goals", to: "tab:Ideas")
        XCTAssertEqual(trail.back, ["chat:a", "tab:Goals"])
        XCTAssertTrue(trail.forward.isEmpty)
    }

    func testOpeningAPageClearsForwardAndLoadingChatsAreSkipped() {
        var trail = DeskTrail()
        trail.moved(from: "", to: "chat:a")
        XCTAssertTrue(trail.back.isEmpty)
        trail.moved(from: "chat:a", to: "tab:Goals")
        _ = trail.step(back: true, from: "tab:Goals")
        trail.moved(from: "tab:Goals", to: "chat:a")
        trail.moved(from: "chat:a", to: "room:r")
        XCTAssertEqual(trail.back, ["chat:a"])
        XCTAssertTrue(trail.forward.isEmpty)
        XCTAssertNil(trail.step(back: false, from: "room:r"))
    }

    func testMacLayoutStaysOffOnPhonesAndPads() {
        XCTAssertFalse(Duet.desk)
        XCTAssertEqual(Duet.columnWidth, Duet.maxWidth)
    }
}
