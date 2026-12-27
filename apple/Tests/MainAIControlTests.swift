// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

private final class ControlRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var featureFailure = ""
    private var entries: [(method: String, path: String, query: String, origin: String?, body: [String: Any])] = []
    func clear() { lock.lock(); defer { lock.unlock() }; entries = []; featureFailure = "" }
    func setFeatureFailure(_ value: String) { lock.lock(); defer { lock.unlock() }; featureFailure = value }
    func getFeatureFailure() -> String { lock.lock(); defer { lock.unlock() }; return featureFailure }
    func append(method: String, path: String, query: String, origin: String?, body: [String: Any]) {
        lock.lock(); defer { lock.unlock() }
        entries.append((method, path, query, origin, body))
    }
    func snapshot() -> [(method: String, path: String, query: String, origin: String?, body: [String: Any])] {
        lock.lock(); defer { lock.unlock() }; return entries
    }
}
private let controlRecorder = ControlRecorder()

final class MainAIControlFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                bytes.append(contentsOf: buf.prefix(n))
            }
        }
        let parsed = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] ?? [:]
        let path = request.url?.path ?? ""
        let query = request.url?.query ?? ""
        controlRecorder.append(
            method: request.httpMethod ?? "GET",
            path: path,
            query: query,
            origin: request.value(forHTTPHeaderField: "Origin"),
            body: parsed
        )
        let payload: String
        if controlRecorder.getFeatureFailure() == "main_ai_missing", path.hasPrefix("/organizations/api/v1/workspace/main-ai-") {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(#"{"error":"NOT_FOUND"}"#.utf8))
            client?.urlProtocolDidFinishLoading(self)
            return
        }
        if path == "/organizations/api/v1/workspace/main-ai-authority" {
            let failure = controlRecorder.getFeatureFailure()
            if request.httpMethod == "POST", parsed["action"] as? String == "broker_execute", failure.hasPrefix("manage") {
                // channel.manage: a change without confirmation is a proposal; "manage_expired"
                // refuses the first confirmation, "manage_lost" loses the confirmed reply,
                // "manage_uncertain" answers uncertain. No change at all reconciles.
                let change = parsed["params"] as? [String: Any]
                let confirms = controlRecorder.snapshot().filter { $0.body["confirmation"] != nil }.count
                let proposals = controlRecorder.snapshot().filter { $0.body["params"] != nil && $0.body["confirmation"] == nil }.count
                var value: [String: Any] = ["system": ["ring": "system", "pending_count": 0, "escalations": [], "granted": []]]
                if change == nil {
                    value["status"] = "executed"; value["summary"] = "Verified channel !bug:test name is: Release room"
                } else if parsed["confirmation"] == nil {
                    value.merge(["status": "awaiting_confirmation", "capability": "channel.manage", "escalation_id": parsed["escalation_id"] ?? "",
                                 "change": ["room_id": "!bug:test", "channel": "!bug:test", "operation": change?["operation"] ?? "", "field": "name", "current": "Bug room", "proposed": change?["value"] ?? ""],
                                 "state_revision": String(repeating: "b", count: 64), "confirmation": "manage-\(proposals)", "expires_at": 1600]) { $1 }
                } else if failure == "manage_expired" && confirms == 1 || parsed["confirmation"] as? String != "manage-\(proposals)" {
                    client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 409, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
                    client?.urlProtocol(self, didLoad: Data(#"{"error":"CONFIRMATION_REQUIRED"}"#.utf8))
                    client?.urlProtocolDidFinishLoading(self); return
                } else if failure == "manage_lost" {
                    client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return
                } else {
                    value["status"] = failure == "manage_uncertain" ? "uncertain" : "executed"
                    value["summary"] = "Updated channel !bug:test name to: Release room"
                }
                payload = String(data: try! JSONSerialization.data(withJSONObject: value), encoding: .utf8)!
            } else if request.httpMethod == "POST" {
                payload = #"{"status":"executed","summary":"PR #512 verified","system":{"ring":"system","pending_count":0,"escalations":[],"granted":[]}}"#
            } else {
                payload = #"{"ring":"system","pending_count":1,"escalations":[{"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","room_id":"!bug:test","capability":"connector.github","tier":"L2","state":"pending_human","reason":"Check PR"}],"granted":[]}"#
            }
        } else if path == "/organizations/api/v1/workspace/main-ai-harness" {
            if controlRecorder.getFeatureFailure() == "harness_lost" {
                client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return
            }
            let failure = controlRecorder.getFeatureFailure()
            let intent = parsed["intent"] as? String ?? ""
            let confirmed = parsed["confirmed"] as? Bool ?? false
            func refuse(_ code: String) {
                client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 409, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
                client?.urlProtocol(self, didLoad: Data(#"{"error":"\#(code)"}"#.utf8))
                client?.urlProtocolDidFinishLoading(self)
            }
            if intent == "send_email_reply" { refuse("ACTION_UNAVAILABLE"); return }
            if ["watch_channel", "develop_in_terminal"].contains(intent) || failure == "harness_confirm_reads" {
                // Mirrors the node: a proposal issues token-N; only the latest token runs, and
                // "harness_expired" treats the first token as expired.
                let proposals = controlRecorder.snapshot().filter { $0.path.hasSuffix("main-ai-harness") && $0.body["confirmed"] as? Bool == false }.count
                if !confirmed {
                    let value: [String: Any] = ["status": "awaiting_confirmation", "intent": intent, "capability": "supervisor.watch", "tier": "L2",
                                                "title": "Update Main AI periodic channel watch", "isolated_worktree": false, "room_id": parsed["room_id"] ?? NSNull(),
                                                "channel": parsed["room_id"] ?? NSNull(), "params": ["source_type": "channel_state", "enabled": true, "interval_seconds": 900, "label": "Mail"],
                                                "confirmation": "token-\(proposals)", "expires_at": 1796586767]
                    payload = String(data: try! JSONSerialization.data(withJSONObject: value), encoding: .utf8)!
                } else if parsed["confirmation"] as? String != "token-\(proposals)" || (failure == "harness_expired" && proposals == 1) {
                    refuse("CONFIRMATION_REQUIRED"); return
                } else if failure == "harness_confirm_lost" {
                    client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return
                } else {
                    payload = #"{"status":"executed","intent":"watch_channel","summary":"Periodic watch enabled for Mail (channel_state)."}"#
                }
            } else {
                payload = #"{"status":"executed","summary":"Checked 3 unread emails"}"#
            }
        } else if path == "/organizations/api/v1/workspace/main-ai-supervisor" {
            if request.httpMethod == "POST" {
                payload = #"{"watch":{"room_id":"!mail:test","enabled":true},"system":{"ring":"system","policy":{"auto_broker_l1":true,"allow_channel_grants_l2":true,"proactive_briefings":true,"l3_isolated_worktree_required":true,"l3_human_approval_required":true},"watches":[{"room_id":"!mail:test","source_type":"connector.email","enabled":true,"interval_seconds":300,"label":"Email"}],"attention":[],"briefing":{"watched_count":1,"open_count":0,"urgent_count":0,"highlights":[],"discuss_prompt":""}}}"#
            } else {
                payload = #"{"ring":"system","policy":{"auto_broker_l1":true,"allow_channel_grants_l2":true,"proactive_briefings":true,"l3_isolated_worktree_required":true,"l3_human_approval_required":true},"watches":[],"attention":[{"id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","room_id":"!mail:test","state":"open","priority":"urgent","title":"Contract email","summary":"Reply needed","source_label":"Email"}],"briefing":{"watched_count":1,"open_count":1,"urgent_count":1,"highlights":[{"id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","room_id":"!mail:test","title":"Contract email","source_label":"Email"}],"discuss_prompt":"Review Email: Contract email"}}"#
            }
        } else if path == "/organizations/api/v1/workspace/main-ai-connectors" {
            if request.httpMethod == "POST" {
                payload = #"{"catalog":{"total_count":33,"supported_count":5,"connected_count":1,"categories":[]}}"#
            } else {
                payload = #"{"total_count":33,"supported_count":5,"connected_count":0,"categories":[]}"#
            }
        } else if path == "/organizations/api/v1/workspace/main-ai-surface" {
            payload = #"{"platform":"ios","navigation":[{"id":"main_chat","label":"Main AI Chat","capabilities":["proactive_briefing_banner"]}],"settings":[{"section":"services","items":["Connectors","Permissions","Channels"]}],"connectors":{"total":33,"connected_count":1},"supervisor":{"watched_channels":1,"open_attention_items":1}}"#
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "notion_disconnect" {
            payload = controlRecorder.getFeatureFailure() == "disconnect_unconfirmed"
                ? #"{"notion":{"status":"connected","readable":true}}"#
                : #"{"notion":{"status":"disconnected","readable":false}}"#
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "notion_start" {
            payload = #"{"already_connected":true,"notion":{"status":"connected","readable":true}}"#
        } else if path == "/personal-ai/api/v1/chat", (parsed["action"] as? String ?? "").hasPrefix("connector_write_") {
            let operation = parsed["action"] as? String ?? ""
            let sent = controlRecorder.snapshot().contains { $0.body["action"] as? String == "connector_write_confirm" }
            let record: [String: Any] = ["id": parsed["id"] ?? "", "operation": "slack.message", "payload": ["channel": "C123456789", "text": "Exact content"], "preview": ["channel_name": "general", "sender_id": "U123456789", "workspace_id": "T123456789"], "digest": String(repeating: "a", count: 64), "state": sent ? "verified" : "prepared", "can_confirm": !sent, "can_recover": false, "receipt": sent ? ["provider": "slack", "channel": "C123456789", "ts": "123.456", "sender_id": "U123456789"] : [:]]
            if operation == "connector_write_confirm", controlRecorder.getFeatureFailure() == "connector_lost" {
                client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return
            }
            payload = String(data: try! JSONSerialization.data(withJSONObject: ["connector_write": record]), encoding: .utf8)!
        } else if path == "/personal-ai/api/v1/chat", ["feature_card_state", "feature_card_apply"].contains(parsed["action"] as? String ?? "") {
            let wrote = controlRecorder.snapshot().contains { $0.body["action"] as? String == "feature_card_apply" }
            let failure = controlRecorder.getFeatureFailure()
            if failure == "lost", parsed["action"] as? String == "feature_card_apply" {
                client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return
            }
            let mismatch = failure == "changed" && wrote && parsed["action"] as? String == "feature_card_state"
            let token = String(repeating: mismatch ? "c" : (wrote ? "b" : "a"), count: 64)
            let operation = (parsed["command"] as? [String: Any])?["operation"] as? String ?? "folder_create"
            let feature = parsed["feature"] as? String ?? (operation.hasPrefix("routine_") ? "routines" : "library")
            let state: [String: Any] = ["feature": feature, "token": token, "version": 1, "value": ["revision": token, "folders": wrote ? [["id": "folder", "name": "Research"]] : [], "bookmarks": [],
                         "items": feature == "routines" ? [["id": "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b", "name": "Morning", "enabled": !wrote, "runs": []] as [String: Any]] : []] as [String: Any]]
            var value: [String: Any] = ["feature_state": state]
            if parsed["action"] as? String == "feature_card_apply" {
                value["feature_receipt"] = ["operation": operation, "status": "saved", "before_token": String(repeating: "a", count: 64), "after_token": token]
            }
            payload = String(data: try! JSONSerialization.data(withJSONObject: value), encoding: .utf8)!
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "native_action_receipt", parsed["turn"] as? String == "gone-turn" {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(#"{"error":"THREAD_NOT_FOUND"}"#.utf8))
            client?.urlProtocolDidFinishLoading(self)
            return
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "native_action_receipt" {
            let value: [String: Any] = ["receipt": ["status": parsed["status"] ?? "", "intent": parsed["intent"] ?? ""]]
            payload = String(data: try! JSONSerialization.data(withJSONObject: value), encoding: .utf8)!
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "execution_replay" {
            payload = #"{"turn":"fixture-turn","original_content":true,"large":9007199254740993,"fraction":1.0}"#
        } else if path == "/personal-ai/api/v1/chat", parsed["action"] as? String == "send" {
            let surface = parsed["client_surface"] as? [String: Any]
            let features = surface?["features"] as? [[String: Any]] ?? []
            if controlRecorder.getFeatureFailure() == "invalid_surface" || features.contains(where: { $0["id"] as? String == "sovereign_local" }) {
                client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 400, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
                client?.urlProtocol(self, didLoad: Data(#"{"error":"INVALID_CLIENT_SURFACE"}"#.utf8))
                client?.urlProtocolDidFinishLoading(self)
                return
            }
            let result: [String: Any] = ["thread": "thread1", "can_send": true, "turns": [["id": parsed["id"] ?? "", "text": parsed["text"] ?? "", "status": "succeeded", "reply": "fixture"]]]
            payload = String(data: try! JSONSerialization.data(withJSONObject: result), encoding: .utf8)!
        } else {
            payload = "{}"
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(payload.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor
final class MainAIControlTests: XCTestCase {
    func testInterestTagCardNamesTargetAndSetting() throws {
        let state: NodeJSON = .object(["value": .object(["profile": .object(["personal": .array([
            .object(["id": .string("tag"), "name": .string("Accessibility")])
        ])])])])
        for (operation, setting) in [("interest_tag_enabled", "Interest tag"), ("interest_tag_feed", "Feed recommendations")] {
            for enabled in [true, false] {
                let command = try NativeFeatureCommand([
                    "token": .string(String(repeating: "a", count: 64)),
                    "command": .object(["operation": .string(operation), "section": .string("personal"),
                                        "id": .string("tag"), "enabled": .bool(enabled)])
                ])
                XCTAssertEqual(command.summary(state: state, language: "en"),
                               ["Accessibility", setting, enabled ? "Enable" : "Disable"].joined(separator: " · "))
            }
        }
    }

    func testLegacyMemoryOriginRequiresExactActiveSourceAndHonorsServerDecision() {
        var fields: [String: NodeJSON] = ["id": .string("m"), "source": .string("chat"), "version": .number(1), "content": .string("blue cedar"), "source_turn": .string("t")]
        let snapshot: NodeJSON = .object(["thread": .string("side"), "turns": .array([.object(["id": .string("t"), "status": .string("succeeded"), "text": .string("記住：blue cedar")])])])
        XCTAssertEqual(HomeModel.memoryOrigin(.object(fields), snapshot: snapshot)["thread"].text, "side")
        XCTAssertEqual(HomeModel.memoryOrigin(.object(fields), snapshot: .object([:])), .null)
        fields["content"] = .string("different")
        XCTAssertEqual(HomeModel.memoryOrigin(.object(fields), snapshot: snapshot), .null)
        fields["origin"] = .object(["kind": .string("unavailable")])
        XCTAssertEqual(HomeModel.memoryOrigin(.object(fields), snapshot: snapshot)["kind"].text, "unavailable")
    }

    func testUnavailableCardCannotExposeAnAuthorizationAction() {
        var fields: [String: NodeJSON] = ["kind": .string("capability_unavailable"),
            "status": .string("not_implemented"), "capability": .string("planned.google_drive"),
            "available": .bool(false), "action": .string("")]
        XCTAssertTrue(ConversationConnectionCard.isUnavailable(.object(fields)))
        fields["action"] = .string("google_gmail_start")
        XCTAssertFalse(ConversationConnectionCard.isUnavailable(.object(fields)))
        fields["action"] = .string("")
        fields["available"] = .bool(true)
        XCTAssertFalse(ConversationConnectionCard.isUnavailable(.object(fields)))
        fields["available"] = .bool(false)
        fields["capability"] = .string("gmail.read")
        XCTAssertFalse(ConversationConnectionCard.isUnavailable(.object(fields)))
    }

    func testSendUsesFreshCapabilitySnapshotOnlyWithServerSupport() async throws {
        for supportsSurface in [false, true] {
            let model = try makeModel()
            model.ai = .object(["thread": .string("thread1"), "can_send": .bool(true), "runtime": .object(["surface_context": .bool(supportsSurface)])])
            model.uiSurface = .object(["platform": .string("stale")])
            model.writeDraft("What settings can you change?")
            await model.send()
            let posts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path == "/personal-ai/api/v1/chat" }
            XCTAssertEqual(posts.count, 1, model.error ?? "No request recorded")
            guard posts.count == 1 else { continue }
            XCTAssertEqual(posts[0].body["text"] as? String, "What settings can you change?")
            if supportsSurface {
                let surface = posts[0].body["client_surface"] as? [String: Any]
                XCTAssertEqual(surface?["platform"] as? String, "ios")
                XCTAssertNotNil(surface?["settings"])
                XCTAssertNil(surface?["messages"])
            } else { XCTAssertNil(posts[0].body["client_surface"]) }
        }
    }

    func testNativePreferencesRequireConfirmationAndVerifyReadback() throws {
        let name = "co.guduu.tests.preferences." + UUID().uuidString
        let defaults = UserDefaults(suiteName: name)!
        defer { defaults.removePersistentDomain(forName: name) }
        let params: [String: NodeJSON] = ["setting": .string("appearance"), "value": .string("light"), "expected": .string("dark")]
        XCTAssertThrowsError(try NativeAppCapabilities.apply(params, confirmed: false, defaults: defaults))
        XCTAssertEqual(NativeAppCapabilities.snapshot(defaults: defaults)["settings"]["appearance"].text, "dark")
        let receipt = try NativeAppCapabilities.apply(params, confirmed: true, defaults: defaults)
        XCTAssertEqual(receipt["status"].text, "verified")
        XCTAssertEqual(defaults.bool(forKey: "guduu.auth.dark"), false)
        XCTAssertEqual(NativeAppCapabilities.snapshot(defaults: defaults)["settings"]["appearance"].text, "light")
        XCTAssertNoThrow(try NativeAppCapabilities.apply(params, confirmed: true, defaults: defaults))
    }

    func testNativePreferencesRejectStaleOrUnsupportedChanges() throws {
        let name = "co.guduu.tests.preferences." + UUID().uuidString
        let defaults = UserDefaults(suiteName: name)!
        defer { defaults.removePersistentDomain(forName: name) }
        defaults.set("ja", forKey: "guduu.auth.language")
        XCTAssertThrowsError(try NativeAppCapabilities.apply(["setting": .string("language"), "value": .string("en"), "expected": .string("zh-Hant")], confirmed: true, defaults: defaults))
        XCTAssertEqual(defaults.string(forKey: "guduu.auth.language"), "ja")
        for params: [String: NodeJSON] in [
            ["setting": .string("notifications"), "value": .string("on"), "expected": .string("off")],
            ["setting": .string("language"), "value": .string("arbitrary"), "expected": .string("ja")],
            ["setting": .string("language"), "value": .string("en"), "expected": .string("ja"), "consent": .bool(true)]
        ] { XCTAssertThrowsError(try NativeAppCapabilities.apply(params, confirmed: true, defaults: defaults)) }
        XCTAssertEqual(try NativeAppCapabilities.apply(["setting": .string("language"), "value": .string("en"), "expected": .string("ja")], confirmed: true, defaults: defaults)["value"].text, "en")
    }

    func testCapabilitySnapshotContainsNoAccountOrMessageData() {
        let surface = NativeAppCapabilities.snapshot()
        XCTAssertEqual(surface["platform"].text, "ios")
        XCTAssertEqual(surface["features"].items.filter { $0["ai_access"].text == "confirm_on_device" }.map { $0["id"].text }, ["appearance", "language"])
        XCTAssertEqual(surface["features"].items.first { $0["id"].text == "notifications" }?["availability"].text, "unavailable")
        XCTAssertEqual(surface["user_id"], .null)
        XCTAssertEqual(surface["messages"], .null)
    }

    func testCommandCatalogAndRankingUseRealCapabilities() {
        let good: NodeJSON = .object(["id": .string("my-skill"), "name": .string("My skill"), "enabled": .bool(true), "content": .string("Hidden logic"), "missing": .array([])])
        let catalog = NativeSlashCommandItem.catalog(skills: [good], language: "en", context: .mainAI)
        let skill = catalog.first { $0.id == "my-skill" }!
        XCTAssertTrue(skill.available)
        let serverCommand: NodeJSON = .object(["id": .string("scan"), "enabled": .bool(true)])
        XCTAssertTrue(NativeSlashCommandItem.catalog(skills: [], commands: [serverCommand], language: "en", context: .mainAI).first { $0.id == "scan" }!.available)
        XCTAssertFalse(NativeSlashCommandItem.catalog(skills: [], commands: [serverCommand], language: "en", context: .direct).contains { $0.available })
        XCTAssertEqual(NativeSlashCommandItem.applying(skill, to: "/old previous request"), "/my-skill previous request")
        XCTAssertFalse(NativeSlashCommandItem.catalog(skills: [good], language: "en", context: .direct).first { $0.id == "my-skill" }!.available)
        let ranked = NativeSlashCommandItem.ordered(catalog, order: ["scan", "my-skill"], last: "", recommend: true)
        XCTAssertEqual(ranked.first?.id, "my-skill")
        XCTAssertEqual(NativeSlashCommandItem.ordered(catalog, order: [], last: "scan", recommend: true).first?.id, "scan")
    }
    func testPrivateCommandsAreDraftTemplatesAndPreserveExistingText() {
        let items = NativeSlashCommandItem.matches(for: "/", language: "en", context: .direct)
        XCTAssertEqual(items.map(\.command), ["/meeting", "/update", "/confirm"])
        XCTAssertTrue(NativeSlashCommandItem.matches(for: "/github", language: "en", context: .direct).isEmpty)
        XCTAssertEqual(NativeSlashCommandItem.matches(for: "/up", language: "en", context: .channel).map(\.command), ["/update"])
        XCTAssertTrue(NativeSlashCommandItem.matches(for: "hello /", language: "en", context: .direct).isEmpty)
        let item = items[0]
        XCTAssertEqual(NativeSlashCommandItem.applying(item, to: "/meet"), "/meeting ")
        XCTAssertEqual(NativeSlashCommandItem.applying(item, to: "Existing draft"), "/meeting Existing draft")
    }

    func testNativeSendKeepsLocalNavigationOutOfWireCatalog() async throws {
        let model = try makeModel()
        defer { model.shutdown() }
        model.ai = .object(["thread": .string("thread1"), "can_send": .bool(true), "runtime": .object(["surface_context": .bool(true), "surface_context_version": .number(2)])])
        model.writeDraft("Fixture message")
        await model.send()
        let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "send" }
        XCTAssertEqual(posts.count, 1)
        let surface = try XCTUnwrap(posts.first?.body["client_surface"] as? [String: Any])
        let features = try XCTUnwrap(surface["features"] as? [[String: Any]])
        XCTAssertEqual(features.count, 41)
        XCTAssertFalse(features.contains { $0["id"] as? String == "sovereign_local" })
        XCTAssertNil(model.error)
        XCTAssertTrue(model.draft.isEmpty)
        XCTAssertNil(model.pending[model.destination])
        #if targetEnvironment(macCatalyst)
        XCTAssertEqual(surface["platform"] as? String, "mac_catalyst")
        #endif
    }

    private func dataNoticeState(_ accepted: Bool, enabled: Bool = true) -> NodeJSON {
        .object(["thread": .string("thread1"), "revision": .string("r1"), "can_send": .bool(enabled),
                 "settings": .object(["enabled": .bool(enabled)]),
                 "ai_data_notice": .object(["policy_version": .string("guduu-ai-v1"), "accepted": .bool(accepted)])])
    }

    func testMainAIMessageWaitsForTheDataNoticeAndKeepsTheDraft() async throws {
        let model = try makeModel()
        defer { model.shutdown() }
        model.ai = dataNoticeState(false)
        model.writeDraft("Private question")
        await model.send()
        XCTAssertTrue(controlRecorder.snapshot().isEmpty, "Nothing may leave the device before the answer")
        XCTAssertEqual(model.aiDataNotice, AIDataNoticeRequest(policy: "guduu-ai-v1", destination: "ai:thread1"))
        XCTAssertEqual(model.draft, "Private question")
        XCTAssertNil(model.pending[model.destination])

        // Declining only closes the notice; the next attempt asks again.
        let request = try XCTUnwrap(model.aiDataNotice)
        model.aiDataNotice = nil
        await model.resumeAfterAIDataNotice(request)
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        await model.send()
        XCTAssertNotNil(model.aiDataNotice)

        // After agreement the same draft is sent once; from another conversation it is not.
        model.ai = dataNoticeState(true)
        await model.resumeAfterAIDataNotice(AIDataNoticeRequest(policy: "guduu-ai-v1", destination: "ai:other"))
        await model.resumeAfterAIDataNotice(AIDataNoticeRequest(policy: "guduu-ai-v1"))
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        await model.resumeAfterAIDataNotice(request)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "send" }.map { $0.body["text"] as? String }, ["Private question"])
    }

    func testDataNoticeAgreementNeedsNodeConfirmationOfTheShownVersion() async throws {
        let model = try makeModel()
        defer { model.shutdown() }
        model.ai = dataNoticeState(false)
        let changed = await model.agreeToAIDataNotice(AIDataNoticeRequest(policy: "older"))
        XCTAssertFalse(changed)
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        // The fixture node answers without recording the agreement.
        let unconfirmed = await model.agreeToAIDataNotice(AIDataNoticeRequest(policy: "guduu-ai-v1"))
        XCTAssertFalse(unconfirmed)
        let writes = controlRecorder.snapshot().filter { $0.body["action"] as? String == "ai_data_consent" }
        XCTAssertEqual(writes.count, 1, "An unclear answer is never sent again")
        XCTAssertEqual(writes.first?.body["policy_version"] as? String, "guduu-ai-v1")
        XCTAssertEqual(writes.first?.body["accepted"] as? Bool, true)

        let body: [String: NodeJSON] = ["action": .string("ai_data_consent"), "accepted": .bool(true), "policy_version": .string("guduu-ai-v1")]
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body, dataNoticeState(true)))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, dataNoticeState(false)))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, .object([:])))
        XCTAssertFalse(NativeCapabilityRegistry.aiActions.contains("ai_data_consent"), "Main AI must never propose agreeing for the person")
    }

    func testOlderNodesAreNotAskedAndNoticeIsLocalized() throws {
        let model = try makeModel()
        defer { model.shutdown() }
        XCTAssertFalse(model.needsAIDataNotice)
        for key in AIDataNoticeView.copyKeys + ["GuDuu AI data", "Agreed", "Not agreed yet", "Review notice"] {
            for language in ["zh-Hant", "ja", "ko"] { XCTAssertNotEqual(AuthCopy.interface(key, language: language), key, "\(language): \(key)") }
        }
        XCTAssertFalse(AIDataNoticeView.copyKeys.contains { $0.contains("Fable") })
    }

    func testRejectedNativeSurfaceRestoresDraftWithoutReplay() async throws {
        let model = try makeModel()
        defer { model.shutdown() }
        controlRecorder.setFeatureFailure("invalid_surface")
        model.ai = .object(["thread": .string("thread1"), "can_send": .bool(true)])
        model.writeDraft("Keep this rejected draft")
        await model.send()
        XCTAssertEqual(model.draft, "Keep this rejected draft")
        XCTAssertNil(model.pending[model.destination])
        XCTAssertEqual(model.error, NodeErrorCopy.message(NodeFailure(status: 400, code: "INVALID_CLIENT_SURFACE"), language: AuthCopy.language))
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "send" }.count, 1)
    }

    func testReplayConsentIsOneRequestAndRequiresServerSupport() async throws {
        let model = try makeModel()
        model.recordNextReplay = true
        XCTAssertFalse(model.recordNextReplay)
        model.ai = .object(["thread":.string("thread1"),"can_send":.bool(true),"runtime":.object(["original_replay":.bool(true)])])
        XCTAssertFalse(model.recordNextReplay)
        model.recordNextReplay = true
        model.writeDraft("Record only this request")
        await model.send()
        let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "send" }
        XCTAssertEqual(posts.count, 1)
        XCTAssertEqual(posts.first?.body["record_replay"] as? Bool, true)
        XCTAssertFalse(model.recordNextReplay)
        model.ai = .object(["thread":.string("thread1"),"can_send":.bool(true),"runtime":.object(["original_replay":.bool(true)])])
        model.writeDraft("Do not record this request")
        await model.send()
        let next = controlRecorder.snapshot().filter { $0.body["action"] as? String == "send" }
        XCTAssertEqual(next.count, 2)
        XCTAssertNil(next.last?.body["record_replay"])
    }

    func testReplayConsentDoesNotCrossConversationAndLegacyPendingDecodes() throws {
        let model = try makeModel()
        model.ai = .object(["thread":.string("thread1"),"runtime":.object(["original_replay":.bool(true)])])
        model.recordNextReplay = true
        model.ai = .object(["thread":.string("thread2"),"runtime":.object(["original_replay":.bool(true)])])
        XCTAssertFalse(model.recordNextReplay)
        let old = try JSONDecoder().decode(HomePending.self, from: Data(#"{"id":"old","destination":"ai:thread1","text":"request"}"#.utf8))
        XCTAssertNil(old.recordReplay)
    }

    func testReplayExportPreservesOriginalBytesAndAuthentication() async throws {
        let model = try makeModel()
        let raw = try await model.api.replaySnapshot(turn: "fixture-turn")
        XCTAssertEqual(String(data: raw, encoding: .utf8), #"{"turn":"fixture-turn","original_content":true,"large":9007199254740993,"fraction":1.0}"#)
        let post = try XCTUnwrap(controlRecorder.snapshot().last)
        XCTAssertEqual(post.body["action"] as? String, "execution_replay")
        XCTAssertEqual(post.origin, AuthConfiguration.production.origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")))
    }

    private func makeModel() throws -> HomeModel {
        controlRecorder.clear()
        let session = AuthSession(
            clientID: "fixture",
            issuer: AuthConfiguration.production.issuer,
            userID: "@owner:test",
            deviceID: "IOS1",
            accessToken: "fixture-token",
            refreshToken: nil,
            expiresAt: Date().addingTimeInterval(3600)
        )
        let api = HomeAPI(
            protocolClasses: [MainAIControlFixtureProtocol.self],
            credentials: { session },
            stillCurrent: { $0 == "@owner:test" }
        )
        let model = HomeModel(
            userID: "@owner:test",
            deviceID: UUID().uuidString,
            api: api,
            store: CredentialStore(service: "co.guduu.mobile.test.\(UUID().uuidString)")
        )
        model.ai = try JSONDecoder().decode(NodeJSON.self, from: Data(#"{"thread":"thread1","can_send":true}"#.utf8))
        return model
    }


    func testNotionSwitchRequiresConfirmedDisconnectAndFreshAuthorization() async throws {
        let model = try makeModel()
        controlRecorder.setFeatureFailure("disconnect_unconfirmed")
        await model.connectNotion(switchAccount: true)
        XCTAssertEqual(controlRecorder.snapshot().compactMap { $0.body["action"] as? String }, ["notion_disconnect"])
        XCTAssertNotNil(model.notionError)

        controlRecorder.clear()
        await model.connectNotion(switchAccount: true)
        XCTAssertEqual(controlRecorder.snapshot().compactMap { $0.body["action"] as? String }, ["notion_disconnect", "notion_start"])
        XCTAssertNotNil(model.notionError, "An existing connection cannot confirm an account switch")

        controlRecorder.clear()
        await model.connectNotion()
        XCTAssertEqual(controlRecorder.snapshot().compactMap { $0.body["action"] as? String }, ["notion_start"])
        XCTAssertNil(model.notionError)
    }

    func testConnectorWriteRequiresExactPreviewConsumesContextAndDoesNotReplay() async throws {
        let model = try makeModel()
        let thread = String(repeating: "a", count: 32), turn = String(repeating: "b", count: 32)
        model.ai = .object(["thread": .string(thread), "turns": .array([.object(["id": .string(turn), "status": .string("succeeded")])]), "goal_automation": .object(["connector_writes_version": .number(1)])])
        model.nativeActionThread = thread; model.nativeActionIssuedAt = Date()
        let action = HarnessActionProposal(intent: "app.connector_write", title: "Send", roomID: nil, channel: nil, params: ["context": .string(model.nativeActionContext), "operation": .string("slack.message"), "payload": .object(["channel": .string("C123456789"), "text": .string("Exact content")])])
        let proposal = try ConnectorWriteProposal(action: action, thread: thread, turn: turn)
        let prepared = try await model.connectorWrite(proposal, action: "connector_write_prepare")
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "connector_write_confirm" })
        let verified = try await model.connectorWrite(proposal, action: "connector_write_confirm", record: prepared)
        XCTAssertEqual(verified["state"].text, "verified")
        do { _ = try await model.connectorWrite(proposal, action: "connector_write_confirm", record: prepared); XCTFail("Old card replayed") } catch { }
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "connector_write_confirm" }.count, 1)
        let status = try await model.connectorWrite(proposal, action: "connector_write_status")
        XCTAssertEqual(status["state"].text, "verified")
    }

    func testConnectorWriteLostResponseAllowsReadbackButNeverResends() async throws {
        let model = try makeModel()
        let thread = String(repeating: "a", count: 32), turn = String(repeating: "b", count: 32)
        model.ai = .object(["thread": .string(thread), "turns": .array([.object(["id": .string(turn), "status": .string("succeeded")])]), "goal_automation": .object(["connector_writes_version": .number(1)])])
        model.nativeActionThread = thread; model.nativeActionIssuedAt = Date()
        let action = HarnessActionProposal(intent: "app.connector_write", title: "Send", roomID: nil, channel: nil, params: ["context": .string(model.nativeActionContext), "operation": .string("slack.message"), "payload": .object(["channel": .string("C123456789"), "text": .string("Exact content")])])
        let proposal = try ConnectorWriteProposal(action: action, thread: thread, turn: turn)
        let prepared = try await model.connectorWrite(proposal, action: "connector_write_prepare")
        controlRecorder.setFeatureFailure("connector_lost")
        do { _ = try await model.connectorWrite(proposal, action: "connector_write_confirm", record: prepared); XCTFail("Lost response accepted") } catch { }
        do { _ = try await model.connectorWrite(proposal, action: "connector_write_confirm", record: prepared); XCTFail("Write replayed") } catch { }
        let recovered = try await model.connectorWrite(proposal, action: "connector_write_recover")
        XCTAssertEqual(recovered["state"].text, "verified")
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "connector_write_confirm" }.count, 1)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "connector_write_recover" }.count, 1)
    }

    func testConnectorWriteRejectsDifferentPreviewAndUnownedConversation() async throws {
        let model = try makeModel()
        let thread = String(repeating: "a", count: 32), turn = String(repeating: "b", count: 32)
        model.ai = .object(["thread": .string(thread), "turns": .array([.object(["id": .string(turn), "status": .string("succeeded")])]), "goal_automation": .object(["connector_writes_version": .number(1)])])
        model.nativeActionThread = thread; model.nativeActionIssuedAt = Date()
        let action = HarnessActionProposal(intent: "app.connector_write", title: "Send", roomID: nil, channel: nil, params: ["context": .string(model.nativeActionContext), "operation": .string("slack.message"), "payload": .object(["channel": .string("C123456789"), "text": .string("Exact content")])])
        let proposal = try ConnectorWriteProposal(action: action, thread: thread, turn: turn)
        var fields = try await model.connectorWrite(proposal, action: "connector_write_prepare").dictionary
        fields["payload"] = .object(["channel": .string("C123456789"), "text": .string("Changed")])
        do { _ = try await model.connectorWrite(proposal, action: "connector_write_confirm", record: .object(fields)); XCTFail("Changed preview accepted") } catch { }
        model.ai = .object(["thread": .string("different")])
        do { _ = try await model.connectorWrite(proposal, action: "connector_write_status"); XCTFail("Changed conversation accepted") } catch { }
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "connector_write_confirm" })
    }

    func testGitHubIssueProposalKeepsExactContentAndRejectsHiddenChanges() throws {
        let fields: [String: NodeJSON] = ["repository": .string("owner/repo"), "title": .string("Exact title"), "text": .string("Exact body")]
        func proposal(_ fields: [String: NodeJSON]) throws -> ConnectorWriteProposal {
            try ConnectorWriteProposal(action: HarnessActionProposal(intent: "app.connector_write", title: "Create issue", roomID: nil, channel: nil, params: ["context": .string("context"), "operation": .string("github.issue"), "payload": .object(fields)]), thread: String(repeating: "a", count: 32), turn: String(repeating: "b", count: 32))
        }
        let value = try proposal(fields)
        XCTAssertEqual(value.payload, .object(fields))
        var changed = fields; changed["assignees"] = .array([.string("someone")])
        XCTAssertThrowsError(try proposal(changed))
        changed = fields; changed["repository"] = .string("https://example.com/owner/repo")
        XCTAssertThrowsError(try proposal(changed))
        changed = fields; changed["text"] = .string("Other content")
        XCTAssertNotEqual(value.id, try proposal(changed).id)
    }

    func testConnectorWriteProposalIsStableAndRejectsPrivateChannel() throws {
        let params: [String: NodeJSON] = ["context": .string("context"), "operation": .string("slack.message"), "payload": .object(["channel": .string("C123456789"), "text": .string("Exact content")])]
        let action = HarnessActionProposal(intent: "app.connector_write", title: "Send", roomID: nil, channel: nil, params: params)
        let thread = String(repeating: "a", count: 32), turn = String(repeating: "b", count: 32)
        XCTAssertEqual(try ConnectorWriteProposal(action: action, thread: thread, turn: turn).id, try ConnectorWriteProposal(action: action, thread: thread, turn: turn).id)
        var changed = params; changed["payload"] = .object(["channel": .string("D123456789"), "text": .string("Exact content")])
        XCTAssertThrowsError(try ConnectorWriteProposal(action: HarnessActionProposal(intent: "app.connector_write", title: "Send", roomID: nil, channel: nil, params: changed), thread: thread, turn: turn))
    }

    func testWorkspaceWriteCardsRequireExactIntentAndTypedPayload() throws {
        func proposal(_ operation: String, _ fields: [String: NodeJSON], intent: String = "app.workspace_publish") throws -> ConnectorWriteProposal {
            try ConnectorWriteProposal(action: HarnessActionProposal(intent: intent, title: "Review", roomID: nil, channel: nil, params: ["context": .string("context"), "operation": .string(operation), "payload": .object(fields)]), thread: String(repeating: "a", count: 32), turn: String(repeating: "b", count: 32))
        }
        let calendar: [String: NodeJSON] = ["calendar": .string("primary"), "title": .string("Fixture"), "text": .string("Exact description"), "start": .string("2027-01-01T10:00:00+00:00"), "end": .string("2027-01-01T11:00:00+00:00"), "timezone": .string("UTC")]
        XCTAssertNoThrow(try proposal("calendar.create", calendar))
        var update = calendar; update["event"] = .string("abcde12345")
        XCTAssertNoThrow(try proposal("calendar.update", update))
        XCTAssertNoThrow(try proposal("calendar.delete", ["calendar": .string("primary"), "event": .string("abcde12345"), "text": .string("Delete this event")]))
        XCTAssertNoThrow(try proposal("drive.create_text", ["parent": .string("root"), "name": .string("fixture.md"), "text": .string("Exact contents")]))
        for operation in ["drive.update_text", "drive.trash"] {
            XCTAssertNoThrow(try proposal(operation, ["file": .string("file123"), "text": .string("Confirmed contents or deletion")]))
        }
        XCTAssertThrowsError(try proposal("calendar.create", calendar, intent: "app.connector_publish"))
        var invalid = calendar; invalid["start"] = .number(123)
        XCTAssertThrowsError(try proposal("calendar.create", invalid))
        invalid = calendar; invalid["hidden_recipient"] = .string("unreviewed")
        XCTAssertThrowsError(try proposal("calendar.create", invalid))
    }

    func testDocumentWriteSchemaAndNoTraversal() throws {
        func proposal(_ operation: String, _ fields: [String: NodeJSON], intent: String = "app.connector_publish") throws -> ConnectorWriteProposal {
            try ConnectorWriteProposal(action: HarnessActionProposal(intent: intent, title: "Review", roomID: nil, channel: nil, params: ["context": .string("context"), "operation": .string(operation), "payload": .object(fields)]), thread: String(repeating: "a", count: 32), turn: String(repeating: "b", count: 32))
        }
        let page: [String: NodeJSON] = ["page": .string("11111111-1111-4111-8111-111111111111"), "text": .string("Exact paragraph")]
        XCTAssertEqual(try proposal("notion.append", page).operation, "notion.append")
        XCTAssertThrowsError(try proposal("notion.append", page, intent: "app.connector_write"))
        XCTAssertNoThrow(try proposal("dropbox.create_text", ["path": .string("/Report.md"), "text": .string("Exact content")]))
        for path in ["/../report.md", "/a//report.md", "/report.exe", "/a/./report.md", "/report.md/"] {
            XCTAssertThrowsError(try proposal("dropbox.create_text", ["path": .string(path), "text": .string("Text")]), path)
        }
    }

    func testExtendedFeatureCardsRequireTypedValuesAndShowFullInstructions() throws {
        let token = NodeJSON.string(String(repeating: "a", count: 64))
        let command = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("skill_save"), "id": .string(""), "name": .string("Research"), "description": .string("Summarize supplied sources"), "content": .string("Never send an external message."), "enabled": .bool(true)])])
        XCTAssertEqual(command.feature, "skills")
        XCTAssertTrue(command.summary(state: .null, language: "en").contains("Never send an external message."))
        XCTAssertThrowsError(try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("history_recall_settings"), "enabled": .string("true")])]))
        let reasoning = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("goal_reasoning_settings"), "enabled": .bool(true)])])
        XCTAssertEqual(reasoning.feature, "reasoning")
        XCTAssertTrue(reasoning.summary(state: .null, language: "en").contains("separate approval"))
    }

    func testFeatureCardConfirmsOnceAndReadsBackWithoutReplay() async throws {
        let model = try makeModel()
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(1)])])
        model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "token": .string(String(repeating: "a", count: 64)), "command": .object(["operation": .string("folder_create"), "name": .string("Research")])]
        let declined = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: false)
        XCTAssertNil(declined); XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        let result = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        let replay = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: true)
        XCTAssertNil(replay)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "feature_card_apply" }.count, 1)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "feature_card_state" }.count, 2)
    }

    private func routine(_ changes: [String: NodeJSON] = [:], weekdays: [Double] = [1, 3, 5]) -> NodeJSON {
        var value: [String: NodeJSON] = ["id": .string("6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"), "name": .string("晨\u{95f4}提醒"),
                                         "instruction": .string("每天早上\u{7ed9}我一句鼓\u{52b1}"),
                                         "schedule": .object(["timezone": .string("Asia/Shanghai"), "hour": .number(7), "minute": .number(30), "weekdays": .array(weekdays.map(NodeJSON.number))])]
        value.merge(changes) { $1 }
        return .object(value)
    }

    func testRoutineGrantDigestMatchesServerAndSignsOnlyAsciiParts() throws {
        // Same vector as the server's test_routines digest test.
        let grant = try RoutineGrant(routine())
        XCTAssertEqual(grant.digest, "4dffbd2cf0e684785dd440f42b2a681d79bb1b33e2bbb18c3cebafb34b207359")
        let message = try grant.message(binding: String(repeating: "b", count: 64), device: String(repeating: "d", count: 64), generation: "g1")
        XCTAssertEqual(String(data: message, encoding: .utf8),
                       #"["guduu-privacy-pair-v1","routine-grant","\#(String(repeating: "b", count: 64))","\#(String(repeating: "d", count: 64))","g1","6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b","4dffbd2cf0e684785dd440f42b2a681d79bb1b33e2bbb18c3cebafb34b207359"]"#)
        for invalid in [routine(["name": .string(" padded")]), routine(["instruction": .string("")]),
                        routine(["id": .string("6F1C2A3B-4D5E-4F60-8A7B-9C0D1E2F3A4B")]), routine(["extra": .bool(true)]),
                        routine(weekdays: [5, 1]), routine(weekdays: [1, 1]), routine(weekdays: [0]), routine(weekdays: []),
                        routine(["schedule": .object(["timezone": .string("Mars/Base"), "hour": .number(7), "minute": .number(0), "weekdays": .array([.number(1)])])]),
                        routine(["schedule": .object(["timezone": .string("UTC"), "hour": .number(24), "minute": .number(0), "weekdays": .array([.number(1)])])])] {
            XCTAssertThrowsError(try RoutineGrant(invalid))
        }
    }

    private let watched: [String: NodeJSON] = ["id": .string("00000000-0000-0000-0000-000000000001"), "name": .string("降\u{4ef7}提醒"), "instruction": .string("低\u{4e8e} 50 元\u{65f6}告\u{8bc9}我"),
                                               "page": .string("https://shop.example.com/kettle?size=2")]

    func testPageRoutineDigestMatchesServer() throws {
        // Same vector as the server's test_page_watch digest test.
        let grant = try RoutineGrant(routine(watched))
        XCTAssertEqual(grant.page, "https://shop.example.com/kettle?size=2")
        XCTAssertEqual(grant.digest, "6aba17ae5168180f545a44db91359dab89539ea29ae2d2b4444e95e232709eb2")
        for bad in ["http://example.com/", "https://user@example.com/", "https://example.com/#a", "https://example.com:8443/", "https://例子.com/",
                    "https://", "", " https://example.com/", "https://example.com/a b", "https://example.com/" + String(repeating: "a", count: 1500)] {
            XCTAssertThrowsError(try RoutineGrant(routine(["page": .string(bad)])), bad)
        }
        XCTAssertThrowsError(try RoutineGrant(routine(["page": .null])))
    }

    func testPageRoutineCardShowsTheAddressAndWhenItCosts() throws {
        let token = NodeJSON.string(String(repeating: "a", count: 64))
        let save = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("routine_save"), "routine": routine(watched)])])
        let text = save.summary(state: .null, language: "en")
        for part in ["降\u{4ef7}提醒", "低\u{4e8e} 50 元\u{65f6}告\u{8bc9}我", "https://shop.example.com/kettle?size=2", "An unchanged page makes no model call"] { XCTAssertTrue(text.contains(part), part) }
        XCTAssertFalse(text.contains("without tools, browsing"))
        let state: NodeJSON = .object(["value": .object(["items": .array([routine(watched)])])])
        let run = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("routine_run_now"), "id": watched["id"]!])])
        XCTAssertTrue(run.summary(state: state, language: "en").contains("at most one metered model call"))
    }

    func testRoutineCardsShowExactContentAndCost() throws {
        let token = NodeJSON.string(String(repeating: "a", count: 64))
        let save = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("routine_save"), "routine": routine()])])
        XCTAssertEqual(save.feature, "routines")
        let text = save.summary(state: .null, language: "en")
        for part in ["晨\u{95f4}提醒", "每天早上\u{7ed9}我一句鼓\u{52b1}", "07:30", "Asia/Shanghai", "one metered model call"] { XCTAssertTrue(text.contains(part), part) }
        XCTAssertTrue(save.summary(state: .null, language: "zh-Hant").contains("一次計費模型"))
        let state: NodeJSON = .object(["value": .object(["items": .array([.object(["id": .string("6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"), "name": .string("晨\u{95f4}提醒")])])])])
        let pause = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("routine_pause"), "id": .string("6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b")])])
        XCTAssertTrue(pause.summary(state: state, language: "en").hasSuffix("\n晨\u{95f4}提醒"))
        XCTAssertThrowsError(try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("routine_run_now"), "id": .string("not-a-uuid")])]))
    }

    func testRoutineSaveSignsOnlyWhenDeviceReviewIsRequired() async throws {
        let params = { (model: HomeModel) -> [String: NodeJSON] in
            ["context": .string(model.nativeActionContext), "token": .string(String(repeating: "a", count: 64)),
             "command": .object(["operation": .string("routine_save"), "routine": self.routine()])]
        }
        let open = try makeModel()
        open.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(4)])])
        open.nativeActionThread = "thread1"; open.nativeActionIssuedAt = Date()
        let result = await open.runNativeAction(intent: "app.feature_update", params: params(open), confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        let apply = try XCTUnwrap(controlRecorder.snapshot().first { $0.body["action"] as? String == "feature_card_apply" })
        XCTAssertNil(apply.body["device_proof"])
        controlRecorder.clear()
        // An unpaired device cannot produce the signature, so nothing is written.
        let guarded = try makeModel()
        guarded.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(4)]),
                              "privacy_pairing": .object(["required": .bool(true), "binding": .string("bind"), "devices": .array([])])])
        guarded.nativeActionThread = "thread1"; guarded.nativeActionIssuedAt = Date()
        let refused = await guarded.runNativeAction(intent: "app.feature_update", params: params(guarded), confirmed: true)
        XCTAssertNil(refused)
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "feature_card_apply" })
    }

    private func routineModel(version: Double = 4) throws -> HomeModel {
        let model = try makeModel()
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(version)])])
        return model
    }
    private var routineWrites: [[String: Any]] {
        controlRecorder.snapshot().map(\.body).filter { $0["action"] as? String == "feature_card_apply" }
    }

    func testScheduleListReadsRoutinesWithoutWriting() async throws {
        let old = try routineModel(version: 3)
        await old.refreshRoutines()
        XCTAssertEqual(old.routineState, .null)
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "feature_card_state" })
        let model = try routineModel()
        await model.refreshRoutines()
        XCTAssertEqual(model.routineState["value"]["items"].items.first?["name"].text, "Morning")
        XCTAssertNil(model.routineError)
        XCTAssertTrue(routineWrites.isEmpty)
    }

    func testRoutinePauseBindsTheStateTheOwnerSawAndNeverRepeats() async throws {
        let id = "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b"
        let model = try routineModel()
        await model.refreshRoutines()
        let token = model.routineState["token"].text
        let saved = await model.confirmedRoutineCommand("routine_pause", id: id, token: token)
        XCTAssertTrue(saved)
        XCTAssertEqual(routineWrites.count, 1)
        XCTAssertEqual(routineWrites.first?["token"] as? String, token)
        XCTAssertFalse(model.routineState["value"]["items"].items[0]["enabled"].flag)
        // The earlier state, an unknown routine and a save are all refused locally.
        for (operation, ident, seen) in [("routine_pause", id, token), ("routine_pause", "other", model.routineState["token"].text), ("routine_save", id, model.routineState["token"].text)] {
            let refused = await model.confirmedRoutineCommand(operation, id: ident, token: seen)
            XCTAssertFalse(refused)
        }
        XCTAssertEqual(routineWrites.count, 1)

        let lost = try routineModel()
        await lost.refreshRoutines()
        controlRecorder.setFeatureFailure("lost")
        let uncertain = await lost.confirmedRoutineCommand("routine_run_now", id: id, token: lost.routineState["token"].text)
        XCTAssertFalse(uncertain)
        XCTAssertEqual(routineWrites.count, 1)
        XCTAssertEqual(lost.routineError, "Result not confirmed. Check the routine below; nothing was sent again.")
        XCTAssertFalse(lost.routineBusy)
    }

    func testRoutineDatesUseTheAppLanguageAndTheRoutineTimeZone() {
        let monday = 1797206400.0  // 2026-12-14 00:00 UTC
        let chinese = RoutineScheduleSection.date(monday, timezone: "Asia/Shanghai", language: "zh-Hant")
        for part in ["12月14日", "週一", "08:00"] { XCTAssertTrue(chinese.contains(part), chinese) }
        let english = RoutineScheduleSection.date(monday, timezone: "America/Los_Angeles", language: "en")
        for part in ["Dec 13", "Sun", "16:00"] { XCTAssertTrue(english.contains(part), english) }
    }

    func testRoutineRunStatesNeverShowUnknownAsDone() {
        func key(_ state: String, _ reason: String = "") -> String { RoutineScheduleSection.status(.object(["state": .string(state), "reason": .string(reason)])) }
        XCTAssertEqual(key("succeeded"), "RoutineRun.Done")
        XCTAssertEqual(key("blocked", "budget_confirmation_required"), "RoutineRun.BlockedBudget")
        XCTAssertEqual(key("succeeded", "page_unchanged"), "RoutineRun.PageUnchanged")
        XCTAssertEqual(key("succeeded", "page_no_match"), "RoutineRun.PageNoMatch")
        XCTAssertEqual(key("blocked", "page:login_required"), "RoutineRun.PageLogin")
        XCTAssertEqual(key("blocked", "page:http_error"), "RoutineRun.PageUnreadable")
        for state in ["uncertain", "", "new_state"] { XCTAssertEqual(key(state), "RoutineRun.Uncertain") }
        for name in ["Done", "Waiting", "Running", "Missed", "Cancelled", "Blocked", "BlockedBudget", "BlockedPrivacy", "Uncertain", "PageUnchanged", "PageNoMatch", "PageLogin", "PageUnreadable"] {
            for language in ["zh-Hant", "en", "ja", "ko"] { XCTAssertFalse(AuthCopy.interface("RoutineRun." + name, language: language).hasPrefix("RoutineRun"), name + language) }
        }
    }

    func testRoutineCardsAreDeclaredOnlyToNodesThatSupportThem() throws {
        let model = try makeModel()
        model.nativeIdeaActions = ["app.idea_edit", "app.idea_delete"]
        for (version, expected, pages) in [(3.0, false, false), (4.0, true, false), (5.0, true, true)] {
            model.ai = .object(["runtime": .object(["surface_context_version": .number(3)]),
                                "goal_automation": .object(["feature_cards_version": .number(version)])])
            XCTAssertEqual(model.capabilitySnapshot()["routine_cards"].flag, expected)
            XCTAssertEqual(model.capabilitySnapshot()["routine_pages"].flag, pages)
        }
    }

    func testFeatureCardLostResponseOrChangedReadbackDoesNotReplayOrClaimSuccess() async throws {
        for failure in ["lost", "changed"] {
            let model = try makeModel()
            controlRecorder.setFeatureFailure(failure)
            model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(1)])])
            model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
            let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "token": .string(String(repeating: "a", count: 64)), "command": .object(["operation": .string("folder_create"), "name": .string("Research")])]
            let result = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: true)
            XCTAssertNil(result, failure)
            let retry = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: true)
            XCTAssertNil(retry, failure)
            XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "feature_card_apply" }.count, 1, failure)
            XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "native_action_receipt" && $0.body["status"] as? String == "verified" }, failure)
        }
    }

    func testFeatureCardChangedStateRejectsBeforeWrite() async throws {
        let model = try makeModel()
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "goal_automation": .object(["feature_cards_version": .number(1)])])
        model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "token": .string(String(repeating: "c", count: 64)), "command": .object(["operation": .string("folder_create"), "name": .string("Research")])]
        let result = await model.runNativeAction(intent: "app.feature_update", params: params, confirmed: true)
        XCTAssertNil(result)
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "feature_card_apply" })
    }

    func testFeatureCommandRejectsUnknownFieldsAndExplainsCollectionDeletion() throws {
        let token = NodeJSON.string(String(repeating: "a", count: 64))
        XCTAssertThrowsError(try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("shell"), "command": .string("anything")])]))
        XCTAssertThrowsError(try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("goal_delivery"), "enabled": .string("true")])]))
        let command = try NativeFeatureCommand(["token": token, "command": .object(["operation": .string("folder_delete"), "id": .string("folder")])])
        let state: NodeJSON = .object(["value": .object(["folders": .array([.object(["id": .string("folder"), "name": .string("Research")])])])])
        XCTAssertTrue(command.summary(state: state, language: "en").contains("Keep all files"))
        XCTAssertTrue(command.summary(state: state, language: "zh-Hant").contains("保留所有檔案"))
    }

    func testFriendInvitationKeepsItsWholeTextInEveryLink() throws {
        let invitation = FriendInvitation(number: "100 234&5", language: "en")
        XCTAssertEqual(invitation.text, "Join me on GuDuu: https://www.guduu.co/\nMy GuDuu number: 100 234&5")
        let whatsApp = try XCTUnwrap(invitation.url(.whatsApp).flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) })
        XCTAssertEqual(whatsApp.host, "wa.me")
        XCTAssertEqual(whatsApp.queryItems, [URLQueryItem(name: "text", value: invitation.text)])
        XCTAssertEqual(invitation.url(.messages)?.absoluteString.components(separatedBy: "&body=").last?.removingPercentEncoding, invitation.text)
        XCTAssertFalse(FriendInvitation(number: "", language: "en").text.contains("number"))
    }

    func testInviteCampaignUsesOnlyThisServersLinkAndOnlyWhileItWorks() throws {
        let origin = AuthConfiguration.production.origin
        func value(_ changes: [String: NodeJSON] = [:]) -> NodeJSON {
            .object(["state": .string("open"), "code": .string("ABCDEFGH"), "link": .string("https://app.guduu.co/i/ABCDEFGH"),
                     "cards": .number(5), "cards_used": .number(5), "active": .number(1), "unlock_at": .number(3), "public_open": .bool(false),
                     "rewards": .object(["friend": .number(1000), "card": .number(1000)]), "invited": .null, "next_opens": .null]
                .merging(changes) { $1 })
        }
        let full = try InviteCampaign(value(), origin: origin)
        XCTAssertFalse(full.usable)
        XCTAssertNotNil(full.notice)
        XCTAssertFalse(full.invited)
        XCTAssertTrue(try InviteCampaign(value(["public_open": .bool(true)]), origin: origin).postable)
        XCTAssertFalse(try InviteCampaign(value(["public_open": .bool(true), "state": .string("paused")]), origin: origin).postable)
        XCTAssertFalse(try InviteCampaign(value(["cards_used": .number(0)]), origin: origin).postable)
        let open = try InviteCampaign(value(["cards_used": .number(2)]), origin: origin)
        XCTAssertEqual(open.placesLeft, 3)
        XCTAssertNil(open.notice)
        XCTAssertFalse(try InviteCampaign(value(["state": .string("paused"), "cards_used": .number(0)]), origin: origin).usable)
        for link in ["https://evil.example/i/ABCDEFGH", "https://app.guduu.co/i/ABCDEFGJ", "http://app.guduu.co/i/ABCDEFGH"] {
            XCTAssertThrowsError(try InviteCampaign(value(["link": .string(link)]), origin: origin))
        }
        XCTAssertThrowsError(try InviteCampaign(value(["state": .string("other")]), origin: origin))
        XCTAssertEqual(InviteCampaign.code(" https://app.guduu.co/i/abcdefgh\n"), "ABCDEFGH")
        XCTAssertNil(InviteCampaign.code("ABCDEFG0"))
    }

    func testInviteRewardsShowWhatArrivedAndWhenProStarts() {
        func rewards(_ extra: [String: NodeJSON]) -> InviteRewards { InviteRewards(.object(extra)) }
        // Servers without rewards, and wrong values, show nothing instead of failing the page.
        XCTAssertFalse(rewards(["friend": .number(1000)]).visible)
        XCTAssertFalse(rewards(["received_credits": .number(-5), "pro_months": .object(["saved": .number(-1), "running":
            .object(["starts": .number(20), "ends": .number(10)])])]).visible)
        XCTAssertTrue(rewards(["paid_out": .bool(true)]).visible)
        let running = rewards(["received_credits": .number(3000), "pro_months": .object(["saved": .number(1), "running":
            .object(["starts": .number(1_801_526_400), "ends": .number(1_803_945_600)])])])
        XCTAssertEqual(running.credits, 3000)
        XCTAssertEqual(running.running?.upperBound.timeIntervalSince1970, 1_803_945_600)
        XCTAssertEqual(running.note(language: "en"), "The next one starts when this month ends.")
        func waiting(_ renews: Bool) -> InviteRewards {
            rewards(["pro_months": .object(["saved": .number(2), "partial_days": .number(12),
                                            "plan": .object(["ends": .number(1_801_526_400), "renews": .bool(renews)])])])
        }
        XCTAssertEqual(waiting(true).partialDays, 12)
        XCTAssertTrue(waiting(true).note(language: "en")?.contains("then renews") == true)
        XCTAssertTrue(waiting(false).note(language: "en")?.contains("Then a Pro month starts") == true)
        XCTAssertNil(rewards(["paid_out": .bool(true)]).note(language: "en"))
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let post = FriendInvitation(number: "66688", language: language, link: "https://guduu.co/66688", paying: true).post
            XCTAssertTrue(post.hasSuffix("https://guduu.co/66688"))
            XCTAssertNotEqual(post, FriendInvitation(number: "66688", language: language, link: "https://guduu.co/66688").post)
        }
    }

    func testEveryInvitePlaceOpensWithTheWholeTextFilledIn() throws {
        let invitation = FriendInvitation(number: "66688", language: "zh-Hant", link: "https://guduu.co/66688")
        func query(_ place: InvitePlace) throws -> [String: String] {
            let parts = try XCTUnwrap(invitation.url(place).flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }, place.name)
            return Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        }
        XCTAssertEqual(try query(.line), ["text": invitation.text])
        XCTAssertEqual(try query(.telegram), ["url": invitation.link, "text": "和我一起用 GuDuu\n我的 GuDuu 號: 66688"])
        XCTAssertEqual(try query(.x), ["text": invitation.post])
        XCTAssertEqual(try query(.threads), ["text": invitation.post])
        XCTAssertEqual(try query(.facebook), ["u": invitation.link])
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let post = FriendInvitation(number: "66688", language: language, link: invitation.link).post
            XCTAssertTrue(post.hasSuffix(invitation.link))
            // X allows 280, counts these scripts double and every link as 23.
            XCTAssertLessThanOrEqual(post.dropLast(invitation.link.count).unicodeScalars.reduce(23) { $0 + ($1.value > 0x10FF ? 2 : 1) }, 280, language)
        }
        XCTAssertEqual(Set(InvitePlace.friends + InvitePlace.everyone), Set(InvitePlace.allCases))
    }

    func testInviteLinkEndsWithTheGuDuuNumber() throws {
        func campaign(_ code: String, _ link: String, origin: URL = AuthConfiguration.production.origin) throws -> InviteCampaign {
            try InviteCampaign(.object(["state": .string("open"), "code": .string(code), "link": .string(link),
                                        "cards": .number(5), "cards_used": .number(0), "active": .number(0), "unlock_at": .number(3),
                                        "public_open": .bool(false), "rewards": .object(["friend": .number(1000)])]), origin: origin)
        }
        for code in ["66688-K7Q2", "66688", "23456789"] {
            XCTAssertEqual(try campaign(code, "https://guduu.co/" + code).link, "https://guduu.co/" + code)
            XCTAssertEqual(try campaign(code, "https://app.guduu.co/i/" + code).link, "https://app.guduu.co/i/" + code)
        }
        for (code, link) in [("66688", "https://guduu.co/77788"), ("66688", "https://guduu.co.evil.example/66688"),
                             ("66688", "http://guduu.co/66688"), ("ABCDEFGH", "https://guduu.co/ABCDEFGH")] {
            XCTAssertThrowsError(try campaign(code, link), link)
        }
        // Another server's numbers are its own; guduu.co would lead to somebody else.
        XCTAssertThrowsError(try campaign("66688", "https://guduu.co/66688", origin: XCTUnwrap(URL(string: "https://chat.example"))))
        XCTAssertEqual(InviteCampaign.code("guduu.co/66688-k7q2 "), "66688-K7Q2")
        XCTAssertEqual(InviteCampaign.code("https://guduu.co/66688/"), "66688")
        for wrong in ["66688-", "66688-K7Q", "66688-K7Q0", "01234", "K7Q2-66688", ""] { XCTAssertNil(InviteCampaign.code(wrong), wrong) }
    }

    func testGoalRemindersOfferOnlyConversationsTheServerAccepts() {
        func room(_ kind: String, _ members: [String: String], encrypted: Bool = false) -> HomeRoom {
            var room = HomeRoom(id: "!room:test")
            room.state["m.room.create|"] = .object(["type": .string("m.room.create"), "content": .object(["co.guduu.kind": .string(kind)])])
            if encrypted { room.state["m.room.encryption|"] = .object(["type": .string("m.room.encryption")]) }
            for (user, membership) in members {
                room.state["m.room.member|" + user] = .object(["type": .string("m.room.member"), "state_key": .string(user), "content": .object(["membership": .string(membership)])])
            }
            return room
        }
        let me = "@owner:test", ai = "@ai:test"
        let mine: [NodeJSON] = [.object(["owner": .string(me), "user_id": .string(ai)])]
        let pair = [me: "join", ai: "join"]
        XCTAssertTrue(GoalReminder.accepts(room("personal", pair), me: me, identities: mine))
        XCTAssertTrue(GoalReminder.accepts(room("personal", pair), me: me, identities: nil), "Not read yet: the server decides")
        XCTAssertTrue(GoalReminder.accepts(room("personal", pair.merging(["@left:test": "leave"]) { $1 }), me: me, identities: mine))
        XCTAssertFalse(GoalReminder.accepts(room("personal", pair.merging(["@friend:test": "join"]) { $1 }), me: me, identities: mine))
        XCTAssertFalse(GoalReminder.accepts(room("personal", pair.merging(["@friend:test": "invite"]) { $1 }), me: me, identities: mine))
        XCTAssertFalse(GoalReminder.accepts(room("personal", [me: "join", "@friend:test": "join"]), me: me, identities: mine), "A person is not the AI")
        XCTAssertFalse(GoalReminder.accepts(room("personal", pair), me: me, identities: []))
        XCTAssertFalse(GoalReminder.accepts(room("personal", pair, encrypted: true), me: me, identities: mine))
        for kind in ["direct.v1", "channel"] { XCTAssertFalse(GoalReminder.accepts(room(kind, pair), me: me, identities: mine)) }
    }

    func testGoalReminderStatusAndQuietHours() {
        XCTAssertEqual(GoalReminder.phone("Device registered"), .on)
        XCTAssertEqual(GoalReminder.phone("Disabled in iOS Settings"), .blocked)
        XCTAssertEqual(GoalReminder.phone("Push registration failed. Try again."), .off)
        XCTAssertEqual(GoalReminder.quietHours(.object(["quiet_start": .number(22), "quiet_end": .number(8)])), "22:00–08:00")
        XCTAssertNil(GoalReminder.quietHours(.object(["quiet_start": .number(9), "quiet_end": .number(9)])))
        XCTAssertNil(GoalReminder.quietHours(.null))
        let refused = NodeFailure(status: 409, code: "PRIVATE_PAIR_REQUIRED")
        for language in ["zh-Hant", "en", "ja", "ko"] { XCTAssertFalse(NodeErrorCopy.message(refused, language: language).contains("PRIVATE_PAIR")) }
    }

    func testScheduledMailBindsExactPreviewTimeRecipientsAndAttachments() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("draft-rev"), "state": .string("draft"), "to": .string("to@example.com"), "cc": .array([.string("cc@example.com")]), "attachments": .array([.object(["id": .string("file1"), "digest": .string("hash")])])])])
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["schedule_version": .number(1), "sendable": .bool(true), "binding": .string("bind")])])
        let date = Date().addingTimeInterval(3600)
        try await model.scheduleMail(turn: turn, date: date, timezone: "America/Los_Angeles", expectedBinding: .string("bind"), expectedRevision: .string("rev"))
        let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "gmail_schedule" }
        XCTAssertEqual(posts.count, 1)
        XCTAssertEqual(posts.first?.body["send_at"] as? Double, date.timeIntervalSince1970)
        XCTAssertEqual(posts.first?.body["timezone"] as? String, "America/Los_Angeles")
        XCTAssertEqual((posts.first?.body["recipient_review"] as? [String: Any])?["cc"] as? [String], ["cc@example.com"])
        XCTAssertEqual((posts.first?.body["attachment_review"] as? [[String: Any]])?.first?["digest"] as? String, "hash")
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "gmail_send" })
    }

    func testScheduledMailRejectsStaleDraftSenderAndPastTime() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("r"), "state": .string("draft")])])
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["schedule_version": .number(1), "sendable": .bool(true), "binding": .string("bind")])])
        for (date, binding) in [(Date().addingTimeInterval(-1), "bind"), (Date().addingTimeInterval(3600), "other")] {
            do { try await model.scheduleMail(turn: turn, date: date, timezone: "UTC", expectedBinding: .string(binding), expectedRevision: .string("rev")); XCTFail("Must reject stale confirmation") } catch {}
        }
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
    }

    func testScheduledMailCancellationDoesNotNeedSendPermission() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("r"), "state": .string("scheduled"), "schedule": .object(["revision": .string("schedule1")])])])
        model.ai = .object(["revision": .string("rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["schedule_version": .number(1), "sendable": .bool(false), "binding": .string("revoked")])])
        try await model.scheduleMail(turn: turn, date: nil, timezone: "UTC", expectedBinding: .string("old"), expectedRevision: .string("rev"))
        let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "gmail_schedule_cancel" }
        XCTAssertEqual(posts.count, 1)
        XCTAssertEqual(posts.first?.body["schedule_revision"] as? String, "schedule1")
        XCTAssertFalse(controlRecorder.snapshot().contains { $0.body["action"] as? String == "gmail_send" })
    }

    func testReviewOpensWithCompleteSnapshotAndRejectsPartialDrafts() async throws {
        let model = try makeModel()
        let attachment: NodeJSON = .object(["name": .string("Note.txt"), "size": .number(3), "id": .string("file"), "digest": .string("digest")])
        let fields: [String: NodeJSON] = ["revision": .string("r"), "state": .string("draft"), "to": .string("test@example.invalid"), "subject": .string("Subject"), "body": .string("Body"), "attachments": .array([attachment])]
        func turn(_ values: [String: NodeJSON]) -> NodeJSON {
            .object(["id": .string("turn"), "email_draft": .object(values)])
        }
        func install(_ current: NodeJSON) {
            model.ai = .object(["revision": .string("rev"), "turns": .array([current]), "gmail": .object(["sendable": .bool(true), "binding": .string("sender")])])
        }
        install(turn(fields))
        let review = try XCTUnwrap(GmailSendReview(turn: turn(fields), ai: model.ai))
        XCTAssertEqual(review.turn["email_draft"], .object(fields))
        XCTAssertTrue(review.canSend(using: model))
        for key in ["to", "subject", "body", "attachments"] {
            var partial = fields
            partial[key] = NodeJSON.null
            let current = turn(partial)
            install(current)
            XCTAssertNil(GmailSendReview(turn: current, ai: model.ai))
            XCTAssertFalse(review.canSend(using: model))
            do {
                try await model.gmailAction(turn: current, send: true, expectedConnection: review.binding, expectedRevision: review.revision)
                XCTFail("Incomplete draft reached send")
            } catch {}
        }
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        var partial = fields
        partial["attachments"] = .array([.object(["name": .string("Note.txt")])])
        XCTAssertNil(GmailSendReview(turn: turn(partial), ai: model.ai))
        partial.removeValue(forKey: "attachments")
        XCTAssertNotNil(GmailSendReview(turn: turn(partial), ai: model.ai))
    }

    func testGmailConfirmationBindsDraftAndConnectionAndPostsExactlyOnce() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("draft-rev"), "state": .string("draft"), "subject": .string("Subject"), "body": .string("Body"), "to": .string("to@example.com")])])
        model.ai = .object(["revision": .string("account-rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["sendable": .bool(true), "binding": .string("connection1")])])
        do {
            try await model.gmailAction(turn: turn, send: true, expectedConnection: .string("old-account"), expectedRevision: .string("account-rev"))
            XCTFail("Changed sender must reject confirmation")
        } catch { XCTAssertTrue(error is GmailNotSent, "A local refusal must be reported as not sent, not as an uncertain send") }
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
        try await model.gmailAction(turn: turn, send: true, expectedConnection: .string("connection1"), expectedRevision: .string("account-rev"))
        let sends = controlRecorder.snapshot().filter { $0.body["action"] as? String == "gmail_send" }
        XCTAssertEqual(sends.count, 1)
        XCTAssertEqual(sends.first?.body["consent"] as? Bool, true)
        XCTAssertEqual(sends.first?.body["draft_revision"] as? String, "draft-rev")
        XCTAssertEqual(sends.first?.body["connection_binding"] as? String, "connection1")
        XCTAssertNil(sends.first?.body["body"])
    }

    func testChangedBodyCannotSendFromOldReview() async throws {
        let model = try makeModel()
        func turn(_ body: String) -> NodeJSON {
            .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("r"), "state": .string("draft"), "subject": .string("Subject"), "to": .string("to@example.com"), "body": .string(body)])])
        }
        model.ai = .object(["revision": .string("rev"), "turns": .array([turn("Changed")]), "gmail": .object(["sendable": .bool(true), "binding": .string("sender")])])
        do {
            try await model.gmailAction(turn: turn("Reviewed"), send: true, expectedConnection: .string("sender"), expectedRevision: .string("rev"))
            XCTFail("A changed draft must require another review")
        } catch { XCTAssertTrue(error is GmailNotSent) }
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
    }

    func testGmailSendBindsExactlyTheDisplayedAttachments() async throws {
        let model = try makeModel()
        let files: NodeJSON = .array([.object(["id": .string("file1"), "name": .string("Review.md"), "size": .number(32), "digest": .string("sha256")])])
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("draft-rev"), "state": .string("draft"), "subject": .string("Subject"), "body": .string("Body"), "to": .string("to@example.com"), "attachments": files])])
        model.ai = .object(["revision": .string("account-rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["sendable": .bool(true), "binding": .string("connection1")])])
        try await model.gmailAction(turn: turn, send: true, expectedConnection: .string("connection1"), expectedRevision: .string("account-rev"))
        let sends = controlRecorder.snapshot().filter { $0.body["action"] as? String == "gmail_send" }
        XCTAssertEqual(sends.count, 1)
        let review = sends.first?.body["attachment_review"] as? [[String: Any]]
        XCTAssertEqual(review?.count, 1)
        XCTAssertEqual(review?.first?["name"] as? String, "Review.md")
        XCTAssertEqual(review?.first?["digest"] as? String, "sha256")
    }

    func testGmailRecoveryWithReadOnlyPermissionNeverSends() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object(["revision": .string("draft-rev"), "state": .string("uncertain")])])
        model.ai = .object(["revision": .string("account-rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["readable": .bool(true), "sendable": .bool(false), "binding": .string("connection1")])])
        try await model.recoverGmailResult(turn: turn)
        let requests = controlRecorder.snapshot()
        XCTAssertEqual(requests.filter { $0.body["action"] as? String == "gmail_check" }.count, 1)
        XCTAssertFalse(requests.contains { $0.body["action"] as? String == "gmail_send" })
        XCTAssertFalse(requests.contains { $0.body["action"] as? String == "google_gmail_send_start" })
    }

    func testGmailConfirmationIncludesExactlyTheDisplayedCopyRecipients() async throws {
        let model = try makeModel()
        let turn: NodeJSON = .object(["id": .string("draft1"), "email_draft": .object([
            "revision": .string("draft-rev"), "state": .string("draft"), "subject": .string("Subject"), "body": .string("Body"), "to": .string("to@example.com"),
            "cc": .array([.string("copy@example.com")]), "bcc": .array([.string("private@example.com")])])])
        model.ai = .object(["revision": .string("account-rev"), "thread": .string("thread1"), "turns": .array([turn]), "gmail": .object(["sendable": .bool(true), "binding": .string("connection1")])])
        try await model.gmailAction(turn: turn, send: true, expectedConnection: .string("connection1"), expectedRevision: .string("account-rev"))
        let sends = controlRecorder.snapshot().filter { $0.body["action"] as? String == "gmail_send" }
        XCTAssertEqual(sends.count, 1)
        let review = sends.first?.body["recipient_review"] as? [String: Any]
        XCTAssertEqual(review?["to"] as? String, "to@example.com")
        XCTAssertEqual(review?["cc"] as? [String], ["copy@example.com"])
        XCTAssertEqual(review?["bcc"] as? [String], ["private@example.com"])
    }

    func testLoadsControlStateSurfaceManifestAndHandlesBriefingDiscussion() async throws {
        let model = try makeModel()
        await model.loadMainAIControlState()

        XCTAssertEqual(Int(model.authoritySystem["pending_count"].number), 1)
        XCTAssertEqual(Int(model.supervisorSystem["briefing"]["open_count"].number), 1)
        XCTAssertEqual(Int(model.connectorsCatalog["total_count"].number), 33)
        XCTAssertTrue(["ios", "ipados", "mac_catalyst"].contains(model.uiSurface["platform"].text))
        XCTAssertEqual(model.uiSurface["version"].number, 2)

        model.selectedRoom = "!bug:test"
        model.discussBriefingInMainAI("Review Email: Contract email")
        XCTAssertNil(model.selectedRoom)
        XCTAssertEqual(model.selectedTab, "Main chat")
        XCTAssertEqual(model.draft, "Review Email: Contract email")
    }

    func testMutationsSendExplicitConsentAndOriginHeader() async throws {
        let model = try makeModel()
        await model.resolveEscalation(roomID: "!bug:test", escalationID: String(repeating: "a", count: 32), decision: "approve_once")
        await model.brokerExecuteEscalation(roomID: "!bug:test", escalationID: String(repeating: "a", count: 32))
        await model.upsertChannelWatch(roomID: "!mail:test", sourceType: "connector.email", enabled: true, intervalSeconds: 300, label: "Email")
        await model.connectService(connectorID: "gmail", config: ["email": "owner@gmail.com"], secret: ["password": "secret"])

        let posts = controlRecorder.snapshot().filter { $0.method == "POST" }
        XCTAssertEqual(posts.count, 4)
        let expectedOrigin = AuthConfiguration.production.origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        for post in posts {
            XCTAssertEqual(post.origin, expectedOrigin)
            XCTAssertEqual(post.body["consent"] as? Bool, true)
        }
        XCTAssertEqual(Int(model.connectorsCatalog["connected_count"].number), 1)
        XCTAssertEqual(model.controlNotice, AuthCopy.format("Connected %@.", language: AuthCopy.language, "gmail"))
    }

    func testChannelEscalationRequestAndRulesSaveReceipt() async throws {
        let model = try makeModel()
        await model.requestChannelEscalation(
            roomID: "!bug:test",
            capability: "connector.github",
            requestKind: "permission",
            scope: "channel",
            reason: "Inspect PR checks"
        )
        let reqPosts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-authority") }
        XCTAssertEqual(reqPosts.count, 1)
        XCTAssertEqual(reqPosts[0].body["action"] as? String, "request")
        XCTAssertEqual(reqPosts[0].body["consent"] as? Bool, true)

        let rulesBody: [String: NodeJSON] = ["action": .string("rules_save"), "enabled": .bool(true), "text": .string("Be concise")]
        let rulesResp = try JSONDecoder().decode(NodeJSON.self, from: Data(#"{"personal_rules":{"enabled":true,"text":"Be concise"}}"#.utf8))
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(rulesBody, rulesResp))
    }

    func testHarnessActionExtractAndOneClickRun() async throws {
        let reply = """
        Ready to check your inbox.
        ```guduu-action
        {"intent":"check_email","title":"Check unread emails","params":{}}
        ```
        """
        let extracted = HarnessActionProposal.extract(from: reply)
        XCTAssertEqual(extracted.cleanText, "Ready to check your inbox.")
        XCTAssertEqual(extracted.action?.intent, "check_email")
        XCTAssertEqual(extracted.action?.title, "Check unread emails")

        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-0")
        _ = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-0")
        let posts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }
        XCTAssertEqual(posts.count, 1)
        XCTAssertEqual(posts[0].body["intent"] as? String, "check_email")
        XCTAssertEqual(posts[0].body["confirmed"] as? Bool, true)
        XCTAssertEqual(posts[0].body["consent"] as? Bool, true)

        XCTAssertEqual(NativeSlashCommandItem.matches(for: "/", language: "en").count, 6)
        XCTAssertEqual(NativeSlashCommandItem.matches(for: "/git", language: "en").map(\.command), ["/github"])
        XCTAssertTrue(NativeSlashCommandItem.matches(for: "hello /scan", language: "en").isEmpty)
    }
}

extension MainAIControlTests {
    static func setCurrentTurn(_ model: HomeModel, _ turn: String) {
        model.ai = .object(["thread": .string("thread-h"), "turns": .array([.object(["id": .string(turn), "status": .string("succeeded")])])])
    }

    func testHarnessActionRequiresNewestTurnOfPrivateThread() async throws {
        let model = try makeModel()
        func harnessPosts() -> Int { controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }.count }
        model.ai = .object(["thread": .string("thread-h"), "turns": .array([
            .object(["id": .string("old"), "status": .string("succeeded")]),
            .object(["id": .string("new"), "status": .string("pending")]),
        ])])
        let missing = await model.runMainAIHarness(intent: "check_email", confirmed: true)
        let older = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "old")
        let pending = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "new")
        XCTAssertNil(missing); XCTAssertNil(older); XCTAssertNil(pending)
        XCTAssertFalse(model.harnessTurnIsCurrent("old"))
        Self.setCurrentTurn(model, "new")
        model.selectedRoom = "!other:test"
        let inRoom = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "new")
        XCTAssertNil(inRoom)
        model.selectedRoom = nil
        model.controlBusy = true
        let busy = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "new")
        XCTAssertNil(busy)
        XCTAssertEqual(harnessPosts(), 0, "Stale, foreign-room or concurrent cards must not reach the server")
        model.controlBusy = false
        XCTAssertTrue(model.harnessTurnIsCurrent("new"))
        let ran = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "new")
        XCTAssertNotNil(ran)
        XCTAssertEqual(harnessPosts(), 1)
    }

    func testMissingNodeServicesStayGreyAndRecoverWhenServed() async throws {
        let model = try makeModel()
        controlRecorder.setFeatureFailure("main_ai_missing")
        await model.loadAuthoritySystem()
        await model.loadSupervisorSystem()
        Self.setCurrentTurn(model, "turn-x")
        let missing = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-x")
        XCTAssertNil(missing)
        XCTAssertEqual(model.unavailableMainAIServices, ["authority", "supervisor", "harness"])
        XCTAssertEqual(model.authoritySystem, .null)
        XCTAssertEqual(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-x", intent: "check_email")]?["status"].text, nil,
                       "A 404 is definitive: nothing ran, so the card is not locked as unknown")
        let before = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }.count
        _ = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-x")
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }.count, before,
                       "Known-missing services are not called again")
        // A node that later serves the service clears the grey state on its next successful load.
        controlRecorder.setFeatureFailure("")
        await model.loadAuthoritySystem()
        await model.loadSupervisorSystem()
        XCTAssertEqual(model.unavailableMainAIServices, ["harness"])
        XCTAssertEqual(Int(model.authoritySystem["pending_count"].number), 1)
    }

    func testDuplicatedWatchEntriesDoNotTrap() {
        let watches: [NodeJSON] = [
            .object(["channel": .string("mail"), "label": .string("first")]),
            .object(["channel": .string("mail"), "label": .string("second")]),
            .object(["room_id": .string("!bug:test"), "label": .string("room")]),
        ]
        let keyed = HomeModel.watchesByChannel(watches)
        XCTAssertEqual(keyed.count, 2)
        XCTAssertEqual(keyed["mail"]?["label"].text, "first")
        XCTAssertEqual(keyed["!bug:test"]?["label"].text, "room")
    }

    func testControlMutationsAreDroppedWhileAnotherIsRunning() async throws {
        let model = try makeModel()
        model.controlBusy = true
        await model.resolveEscalation(roomID: "!bug:test", escalationID: String(repeating: "a", count: 32), decision: "approve_once")
        await model.brokerExecuteEscalation(roomID: "!bug:test", escalationID: String(repeating: "a", count: 32))
        await model.updateAutonomyPolicy(["auto_broker_l1": true])
        await model.revokeCapabilityGrant(roomID: "!bug:test", capability: "connector.github")
        XCTAssertTrue(controlRecorder.snapshot().filter { $0.method == "POST" }.isEmpty)
    }

    func testHarnessActionRunsOncePerTurnAndSurvivesModelRebuild() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-1")
        let first = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-1")
        XCTAssertEqual(first?["summary"].text, "Checked 3 unread emails")
        let second = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-1")
        XCTAssertNil(second)
        var posts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }
        XCTAssertEqual(posts.count, 1, "A completed turn must never replay its side effect")

        // A rebuilt model for the same account restores the outcome from storage.
        let deviceID = String(model.scope.split(separator: "|").last ?? "")
        let rebuilt = HomeModel(userID: "@owner:test", deviceID: deviceID, api: model.api, store: model.store)
        let key = HomeModel.harnessOutcomeKey(turn: "turn-1", intent: "check_email")
        XCTAssertEqual(rebuilt.harnessOutcomes[key]?["status"].text, "executed")
        let otherDevice = HomeModel(userID: "@owner:test", deviceID: deviceID + "-other", api: model.api, store: model.store)
        XCTAssertNil(otherDevice.harnessOutcomes[key], "Outcomes stay scoped to the account and device")

        // A different turn is a different proposal and may run.
        Self.setCurrentTurn(model, "turn-2")
        _ = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-2")
        posts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }
        XCTAssertEqual(posts.count, 2)
    }

    func testHarnessActionWithLostResponseIsLockedAsUnknown() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-lost")
        controlRecorder.setFeatureFailure("harness_lost")
        let result = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-lost")
        XCTAssertNil(result)
        let key = HomeModel.harnessOutcomeKey(turn: "turn-lost", intent: "check_email")
        XCTAssertEqual(model.harnessOutcomes[key]?["status"].text, "unknown")
        controlRecorder.setFeatureFailure("")
        _ = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-lost")
        let posts = controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }
        XCTAssertEqual(posts.count, 1, "An unknown outcome must be checked, not blindly retried")
    }

    func testNativeRegistryKeepsCatalogsAndServiceReadinessSeparate() throws {
        let model = try makeModel()
        model.authoritySystem = .object(["ring": .string("system")])
        let snapshot = model.capabilitySnapshot()
        let expectedCount = 41
        XCTAssertFalse(snapshot["features"].items.contains { $0["id"].text == "sovereign_local" })
        #if targetEnvironment(macCatalyst)
        XCTAssertEqual(NativeCapabilityRegistry.features.count, 41)
        #endif
        XCTAssertEqual(snapshot["features"].items.count, expectedCount)
        XCTAssertEqual(Set(snapshot["features"].items.map { $0["id"].text }).count, expectedCount)
        for id in ["skills", "ai_channels", "mcp", "device_data"] {
            let feature = try XCTUnwrap(snapshot["features"].items.first { $0["id"].text == id })
            XCTAssertEqual(feature["availability"].text, "planned")
            XCTAssertEqual(feature["service_state"].text, "not_implemented")
        }
        XCTAssertEqual(snapshot["features"].items.first { $0["id"].text == "connectors" }?["availability"].text, "requires_connection")
        XCTAssertEqual(snapshot["features"].items.first { $0["id"].text == "permissions" }?["service_state"].text, "unknown")
        for page in ["Account", "Plan", "GuDuu AI", "Appearance", "Language", "Sidebar", "Notifications", "Devices", "Connectors", "AI Channels", "MCP", "Skills", "Device Data", "Permissions", "Channels"] {
            XCTAssertNotNil(NativeCapabilityRegistry.settingsFeature(page), page)
        }
    }

    func testNativePreferenceRequiresConfirmationAndExactCurrentValue() throws {
        let suite = "co.guduu.native-capabilities.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        var fields: [String: NodeJSON] = ["setting": .string("channel_limit"), "value": .string("8"), "expected": .string("5")]
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: false, defaults: defaults))
        defaults.set(9, forKey: "guduu.sidebar.channelLimit")
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults))
        fields["expected"] = .string("9")
        XCTAssertEqual(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults)["status"].text, "verified")
        XCTAssertEqual(defaults.integer(forKey: "guduu.sidebar.channelLimit"), 8)
        fields["key"] = .string("arbitrary.defaults")
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults))
        XCTAssertNil(defaults.object(forKey: "arbitrary.defaults"))
    }

    func testMainAICanReadAndSwitchSkinOnlyWhenNegotiated() throws {
        let suite = "co.guduu.native-skin.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        // Older nodes accept exactly the v2 settings, so skin is reported only after negotiation.
        XCTAssertFalse(NativeCapabilityRegistry.snapshot(context: "c", defaults: defaults)["settings"].dictionary.keys.contains("skin"))
        XCTAssertEqual(NativeCapabilityRegistry.snapshot(context: "c", skins: true, defaults: defaults)["settings"]["skin"].text, "j")
        var fields: [String: NodeJSON] = ["setting": .string("skin"), "value": .string("l"), "expected": .string("j")]
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: false, defaults: defaults))
        XCTAssertEqual(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults)["status"].text, "verified")
        XCTAssertEqual(NativeCapabilityRegistry.snapshot(context: "c", skins: true, defaults: defaults)["settings"]["skin"].text, "l")
        fields["value"] = .string("neon"); fields["expected"] = .string("l")
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults))
        fields["value"] = .string("classic"); fields["expected"] = .string("j")
        XCTAssertThrowsError(try NativeCapabilityRegistry.applyPreference(fields, confirmed: true, defaults: defaults), "stale expected value")
    }

    func testNativeNavigationReceiptAndReplayIsolation() async throws {
        let model = try makeModel()
        model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "target": .string("skills")]
        let denied = await model.runNativeAction(intent: "app.open", params: params, confirmed: false)
        XCTAssertNil(denied); XCTAssertNil(model.nativePresentation)
        model.selectedRoom = "!other:test"
        let shared = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(shared)
        model.selectedRoom = nil
        let queued = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertEqual(queued?["status"].text, "awaiting_presentation")
        XCTAssertEqual(model.nativeLastReceipt, .null)
        let request = try XCTUnwrap(model.nativePresentation)
        model.acknowledgeNativePresentation(NativeAppPresentation(id: UUID(), target: "account", context: request.context))
        XCTAssertEqual(model.nativePresentation, request)
        model.acknowledgeNativePresentation(request)
        XCTAssertEqual(model.nativeLastReceipt["status"].text, "opened")
        XCTAssertEqual(model.nativeLastReceipt["target"].text, "skills")
        let replay = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(replay)
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
    }

    func testNativeActionsRejectExpiredUnknownAndShutdownContexts() async throws {
        let model = try makeModel(); model.nativeActionThread = "thread1"
        var params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "target": .string("settings")]
        let expired = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(expired)
        model.nativeActionIssuedAt = Date(); params["target"] = .string("wallet")
        let unavailable = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(unavailable)
        params["target"] = .string("https://attacker.invalid")
        let unknown = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(unknown)
        model.shutdown(); params["target"] = .string("settings")
        let shutdown = await model.runNativeAction(intent: "app.open", params: params, confirmed: true)
        XCTAssertNil(shutdown); XCTAssertTrue(controlRecorder.snapshot().isEmpty)
    }

    func testNativeAIFieldsCannotOverrideScopeOrRevision() {
        let fields: [String: NodeJSON] = ["action": .string("name"), "name": .string("Guide")]
        XCTAssertTrue(NativeCapabilityRegistry.validAIFields(fields))
        for key in ["revision", "thread", "user_id", "consent", "url"] {
            var injected = fields; injected[key] = .string("injected")
            XCTAssertFalse(NativeCapabilityRegistry.validAIFields(injected))
        }
        XCTAssertFalse(NativeCapabilityRegistry.validAIFields(["action": .string("send")]))
    }

    func testVersionTwoNegotiationSendsBoundedFreshNativeContext() async throws {
        let model = try makeModel()
        model.ai = .object(["thread": .string("thread1"), "can_send": .bool(true), "runtime": .object(["surface_context": .bool(true), "surface_context_version": .number(2)])])
        let previous = model.nativeActionContext
        model.writeDraft("Open settings")
        await model.send()
        let post = try XCTUnwrap(controlRecorder.snapshot().first { $0.path == "/personal-ai/api/v1/chat" && $0.method == "POST" })
        let surface = try XCTUnwrap(post.body["client_surface"] as? [String: Any])
        XCTAssertEqual(surface["version"] as? Int, 2)
        XCTAssertEqual(surface["context"] as? String, model.nativeActionContext)
        XCTAssertNotEqual(previous, model.nativeActionContext)
        XCTAssertTrue(surface["last_receipt"] is NSNull)
        XCTAssertEqual(model.nativeActionThread, "thread1")
    }
}

extension MainAIControlTests {
    func testNativeIdeaSaveIsLocalAndCannotReplay() async throws {
        let model = try makeModel(); model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        let text = "Isolated capability fixture \(UUID().uuidString)"
        let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "text": .string(text)]
        let result = await model.runNativeAction(intent: "app.idea_add", params: params, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        XCTAssertEqual(model.ideas.filter { $0.text == text }.count, 1)
        let repeated = await model.runNativeAction(intent: "app.idea_add", params: params, confirmed: true)
        XCTAssertNil(repeated)
        XCTAssertEqual(model.ideas.filter { $0.text == text }.count, 1)
        XCTAssertTrue(controlRecorder.snapshot().isEmpty)
    }

    func testUnverifiedAIWriteConsumesContextWithoutAutomaticReplay() async throws {
        let model = try makeModel(); model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        model.nativeActionAIRevision = "r1"
        model.ai = .object(["thread": .string("thread1"), "revision": .string("r1")])
        let params: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "fields": .object(["action": .string("name"), "name": .string("Fixture")])]
        let result = await model.runNativeAction(intent: "app.ai_update", params: params, confirmed: true)
        XCTAssertNil(result)
        XCTAssertEqual(model.nativeLastReceipt, .null)
        let repeated = await model.runNativeAction(intent: "app.ai_update", params: params, confirmed: true)
        XCTAssertNil(repeated)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "name" }.count, 1)
    }
}


extension MainAIControlTests {
    func testRejectedReceiptIsDroppedWithoutBlockingOtherReceipts() async throws {
        let model = try makeModel()
        for turn in ["gone-turn", "live-turn"] {
            model.queueNativeReceipt(.object(["action": .string("native_action_receipt"), "thread": .string("thread1"), "turn": .string(turn),
                                              "context": .string("ctx-" + turn), "intent": .string("app.open"), "consent": .bool(true)]), status: "opened")
        }
        await model.flushNativeReceipts()
        XCTAssertTrue(model.nativeReceiptOutbox.isEmpty, "A definitively rejected receipt must not stall the queue")
        let sent = controlRecorder.snapshot().filter { $0.body["action"] as? String == "native_action_receipt" }.compactMap { $0.body["turn"] as? String }
        XCTAssertEqual(Set(sent), ["gone-turn", "live-turn"])
        await model.flushNativeReceipts()
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "native_action_receipt" }.count, 2, "No repeated POSTs once resolved")
    }

    func testVerifiedActionSyncsReceiptWithoutPrivateContentOrReplay() async throws {
        let model = try makeModel(); model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        let context = model.nativeActionContext
        let fields: [String: NodeJSON] = ["context": .string(context), "text": .string("Private fixture idea")]
        let proposal = NodeJSON.object(["intent": .string("app.idea_add"), "title": .string("Save idea"), "params": .object(fields)])
        let json = String(data: try JSONEncoder().encode(proposal), encoding: .utf8)!
        model.ai = .object(["thread": .string("thread1"), "turns": .array([.object(["id": .string("fixture-turn"), "reply": .string("```guduu-action\n" + json + "\n```")])])])
        let result = await model.runNativeAction(intent: "app.idea_add", params: fields, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "native_action_receipt" }
        XCTAssertEqual(posts.count, 1)
        let post = try XCTUnwrap(posts.first)
        XCTAssertEqual(post.body["turn"] as? String, "fixture-turn")
        XCTAssertEqual(post.body["status"] as? String, "verified")
        XCTAssertNil(post.body["text"])
        XCTAssertTrue(model.nativeReceiptOutbox.isEmpty)
        await model.flushNativeReceipts()
        let repeated = await model.runNativeAction(intent: "app.idea_add", params: fields, confirmed: true)
        XCTAssertNil(repeated)
        XCTAssertEqual(controlRecorder.snapshot().count, 1)
        XCTAssertEqual(model.ideas.filter { $0.text == "Private fixture idea" }.count, 1)
    }
}


@MainActor
final class LocalFileExecutionTests: XCTestCase {
    func testConfirmedFileLifecycleAndReopenDoesNotRepeatMutation() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let engine = LocalFileExecution(journal: root.appendingPathComponent("journal/create.json"), key: Data(repeating: 7, count: 32))
        let command = try LocalFileCommand(operation: "create", path: "note.txt", text: "Exact content")
        XCTAssertEqual(try engine.prepare(command, folder: root).state, "prepared")
        let encrypted = try Data(contentsOf: root.appendingPathComponent("journal/create.json"))
        XCTAssertNil(encrypted.range(of: Data("Exact content".utf8)))
        XCTAssertThrowsError(try LocalFileExecution(journal: root.appendingPathComponent("journal/create.json"), key: Data(repeating: 9, count: 32)).status())
        XCTAssertFalse(FileManager.default.fileExists(atPath: root.appendingPathComponent("note.txt").path))
        XCTAssertThrowsError(try engine.perform(command, folder: root, confirmed: false))
        XCTAssertEqual(try engine.perform(command, folder: root, confirmed: true).state, "verified")
        try Data("Changed externally".utf8).write(to: root.appendingPathComponent("note.txt"))
        XCTAssertEqual(try engine.perform(command, folder: root, confirmed: true).state, "verified")
        XCTAssertEqual(try String(contentsOf: root.appendingPathComponent("note.txt"), encoding: .utf8), "Changed externally")
        XCTAssertEqual(try engine.recover(command, folder: root).state, "uncertain")
    }
    func testChangedVersionAndSymlinkCannotBeOverwritten() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let target = root.appendingPathComponent("note.txt")
        try Data("Before".utf8).write(to: target)
        let engine = LocalFileExecution(journal: root.appendingPathComponent("journal/update.json"), key: Data(repeating: 7, count: 32))
        let command = try LocalFileCommand(operation: "replace", path: "note.txt", text: "After")
        _ = try engine.prepare(command, folder: root)
        try Data("Concurrent edit".utf8).write(to: target)
        XCTAssertThrowsError(try engine.perform(command, folder: root, confirmed: true))
        XCTAssertEqual(try String(contentsOf: target, encoding: .utf8), "Concurrent edit")
        try FileManager.default.createSymbolicLink(at: root.appendingPathComponent("link.txt"), withDestinationURL: target)
        XCTAssertThrowsError(try LocalFileExecution(journal: root.appendingPathComponent("journal/link.json"), key: Data(repeating: 7, count: 32)).prepare(LocalFileCommand(operation: "replace", path: "link.txt", text: "No"), folder: root))
        for name in ["../outside", "/absolute", "a/b", "..", "a\\b"] {
            XCTAssertThrowsError(try LocalFileCommand(operation: "read", path: name, text: ""))
        }
    }
}

extension MainAIControlTests {
    private func harnessPosts() -> [[String: Any]] {
        controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-harness") }.map(\.body)
    }
    private static func plain(_ value: NodeJSON) -> String {
        switch value {
        case .number(let n): return String(Int(n))
        case .bool(let b): return String(b)
        default: return value.text
        }
    }

    func testHarnessWriteShowsNodeProposalAndConfirmsWithItsToken() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-w")
        XCTAssertTrue(model.harnessNeedsProposal("watch_channel"))
        XCTAssertTrue(model.harnessNeedsProposal("develop_in_terminal"))
        XCTAssertFalse(model.harnessNeedsProposal("check_email"), "Reads keep the single confirmation tap")
        let params: [String: NodeJSON] = ["enabled": .bool(true), "label": .string("Mail")]
        let proposalRaw = await model.proposeMainAIHarness(intent: "watch_channel", roomID: "!mail:test", params: params, turn: "turn-w")
        let proposal = try XCTUnwrap(proposalRaw)
        XCTAssertEqual(proposal["status"].text, "awaiting_confirmation")
        XCTAssertNil(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-w", intent: "watch_channel")], "A proposal runs nothing")
        let lines = NativeHarnessActionCard.proposalLines(proposal, label: { $0 }, value: Self.plain, text: { $0 })
        XCTAssertEqual(lines, ["Action: Update Main AI periodic channel watch (watch_channel)", "Capability: supervisor.watch · L2", "Channel: !mail:test",
                               "enabled: true", "interval_seconds: 900", "label: Mail", "source_type: channel_state"])
        var posts = harnessPosts()
        XCTAssertEqual(posts.count, 1)
        XCTAssertEqual(posts[0]["confirmed"] as? Bool, false); XCTAssertNil(posts[0]["confirmation"])

        let result = await model.runMainAIHarness(intent: "watch_channel", confirmed: true, roomID: "!mail:test", params: params, turn: "turn-w",
                                                  confirmation: proposal["confirmation"].text)
        XCTAssertEqual(result?["status"].text, "executed")
        posts = harnessPosts()
        XCTAssertEqual(posts.count, 2)
        XCTAssertEqual(posts[1]["confirmed"] as? Bool, true)
        XCTAssertEqual(posts[1]["confirmation"] as? String, "token-1")
        XCTAssertEqual(posts[1]["intent"] as? String, "watch_channel")
        XCTAssertEqual(posts[1]["room_id"] as? String, "!mail:test")
        XCTAssertEqual(posts[1]["params"] as? NSDictionary, posts[0]["params"] as? NSDictionary, "The confirmed request repeats the proposed one")
        XCTAssertEqual(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-w", intent: "watch_channel")]?["status"].text, "executed")
    }

    func testExpiredConfirmationIsNotResentAndNeedsAFreshProposal() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-e")
        controlRecorder.setFeatureFailure("harness_expired")
        let firstRaw = await model.proposeMainAIHarness(intent: "develop_in_terminal", roomID: "!dev:test", turn: "turn-e")
        let first = try XCTUnwrap(firstRaw)
        let refused = await model.runMainAIHarness(intent: "develop_in_terminal", confirmed: true, roomID: "!dev:test", turn: "turn-e", confirmation: first["confirmation"].text)
        XCTAssertNil(refused)
        XCTAssertEqual(model.harnessRejection, "CONFIRMATION_REQUIRED")
        XCTAssertNil(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-e", intent: "develop_in_terminal")], "Nothing ran, so the card is not locked")
        XCTAssertEqual(harnessPosts().count, 2, "An expired confirmation is never retried automatically")
        let freshRaw = await model.proposeMainAIHarness(intent: "develop_in_terminal", roomID: "!dev:test", turn: "turn-e")
        let fresh = try XCTUnwrap(freshRaw)
        XCTAssertEqual(fresh["confirmation"].text, "token-2")
        let ran = await model.runMainAIHarness(intent: "develop_in_terminal", confirmed: true, roomID: "!dev:test", turn: "turn-e", confirmation: fresh["confirmation"].text)
        XCTAssertNotNil(ran)
        XCTAssertEqual(harnessPosts().map { $0["confirmed"] as? Bool }, [false, true, false, true])
    }

    func testUncertainConfirmedWriteIsUnknownAndNeverRetried() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-u")
        controlRecorder.setFeatureFailure("harness_confirm_lost")
        let proposalRaw = await model.proposeMainAIHarness(intent: "watch_channel", roomID: "!mail:test", turn: "turn-u")
        let proposal = try XCTUnwrap(proposalRaw)
        let lost = await model.runMainAIHarness(intent: "watch_channel", confirmed: true, roomID: "!mail:test", turn: "turn-u", confirmation: proposal["confirmation"].text)
        XCTAssertNil(lost)
        XCTAssertEqual(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-u", intent: "watch_channel")]?["status"].text, "unknown")
        controlRecorder.setFeatureFailure("")
        let again = await model.runMainAIHarness(intent: "watch_channel", confirmed: true, roomID: "!mail:test", turn: "turn-u", confirmation: proposal["confirmation"].text)
        let reproposed = await model.proposeMainAIHarness(intent: "watch_channel", roomID: "!mail:test", turn: "turn-u")
        XCTAssertNil(again); XCTAssertNil(reproposed)
        XCTAssertEqual(harnessPosts().count, 2, "An unknown result is checked, never resent")
    }

    func testUnavailableAndUnexpectedConfirmationIntents() async throws {
        let model = try makeModel()
        Self.setCurrentTurn(model, "turn-g")
        let unavailable = await model.proposeMainAIHarness(intent: "send_email_reply", turn: "turn-g")
        XCTAssertNil(unavailable)
        XCTAssertTrue(model.unavailableHarnessIntents.contains("send_email_reply"))
        _ = await model.proposeMainAIHarness(intent: "send_email_reply", turn: "turn-g")
        XCTAssertEqual(harnessPosts().count, 1, "An unavailable intent stays grey and is not asked again")

        // A read the node insists on confirming switches to the proposal flow without running.
        controlRecorder.setFeatureFailure("harness_confirm_reads")
        let read = await model.runMainAIHarness(intent: "check_email", confirmed: true, turn: "turn-g")
        XCTAssertNil(read)
        XCTAssertTrue(model.harnessNeedsProposal("check_email"))
        XCTAssertNil(model.harnessOutcomes[HomeModel.harnessOutcomeKey(turn: "turn-g", intent: "check_email")])
    }

    func testBrokerKeepsActionsNeedingMissingInputGrey() async throws {
        let model = try makeModel()
        XCTAssertNotNil(NativeAuthorityHubView.brokerBlockedReason("channel.cross_read"))
        XCTAssertNil(NativeAuthorityHubView.brokerBlockedReason("channel.manage"), "channel.manage has its own two-step form")
        XCTAssertNil(NativeAuthorityHubView.brokerBlockedReason("connector.github"))
        let id = String(repeating: "a", count: 32)
        await model.brokerExecuteEscalation(roomID: "!bug:test", escalationID: id, capability: "channel.cross_read")
        XCTAssertTrue(controlRecorder.snapshot().filter { $0.method == "POST" }.isEmpty, "A request the node would refuse is not sent")
        XCTAssertNotNil(model.controlError)
        await model.brokerExecuteEscalation(roomID: "!bug:test", escalationID: id, capability: "connector.github")
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.method == "POST" }.count, 1)
    }
}

extension MainAIControlTests {
    private func brokerPosts() -> [[String: Any]] {
        controlRecorder.snapshot().filter { $0.method == "POST" && $0.path.hasSuffix("main-ai-authority") }.map(\.body)
    }
    private static let manageID = String(repeating: "c", count: 32)

    func testChannelChangeShowsCurrentAndProposedThenConfirmsWithToken() async throws {
        let model = try makeModel()
        controlRecorder.setFeatureFailure("manage")
        let proposalRaw = await model.proposeChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_name", value: "  Release room ")
        let proposal = try XCTUnwrap(proposalRaw)
        XCTAssertEqual(proposal["change"]["current"].text, "Bug room")
        XCTAssertEqual(proposal["change"]["proposed"].text, "Release room")
        let result = await model.confirmChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_name", value: "Release room", confirmation: proposal["confirmation"].text)
        XCTAssertEqual(result, .executed)
        let posts = brokerPosts()
        XCTAssertEqual(posts.count, 2)
        XCTAssertEqual(posts[0]["params"] as? NSDictionary, ["operation": "set_name", "value": "Release room"] as NSDictionary)
        XCTAssertNil(posts[0]["confirmation"])
        XCTAssertEqual(posts[1]["params"] as? NSDictionary, posts[0]["params"] as? NSDictionary)
        XCTAssertEqual(posts[1]["confirmation"] as? String, "manage-1")
        XCTAssertEqual(posts[1]["action"] as? String, "broker_execute")
    }

    func testExpiredChannelConfirmationIsNotResent() async throws {
        let model = try makeModel()
        controlRecorder.setFeatureFailure("manage_expired")
        let firstRaw = await model.proposeChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_topic", value: "Ship it")
        let first = try XCTUnwrap(firstRaw)
        let expired = await model.confirmChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_topic", value: "Ship it", confirmation: first["confirmation"].text)
        XCTAssertEqual(expired, .expired)
        XCTAssertEqual(brokerPosts().filter { $0["action"] as? String == "broker_execute" }.count, 2, "An expired confirmation is never retried by itself")
        XCTAssertFalse(model.brokerResultUnknown.contains(Self.manageID))
    }

    func testUnknownChannelChangeIsCheckedNeverResent() async throws {
        for mode in ["manage_lost", "manage_uncertain"] {
            let model = try makeModel()
            controlRecorder.setFeatureFailure(mode)
            let proposalRaw = await model.proposeChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_name", value: "Release room")
            let proposal = try XCTUnwrap(proposalRaw)
            let result = await model.confirmChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_name", value: "Release room", confirmation: proposal["confirmation"].text)
            XCTAssertEqual(result, .unknown, mode)
            XCTAssertTrue(model.brokerResultUnknown.contains(Self.manageID))
            let again = await model.confirmChannelChange(roomID: "!bug:test", escalationID: Self.manageID, operation: "set_name", value: "Release room", confirmation: proposal["confirmation"].text)
            XCTAssertEqual(again, .failed)
            let executes = brokerPosts().filter { $0["action"] as? String == "broker_execute" }
            XCTAssertEqual(executes.filter { $0["confirmation"] != nil }.count, 1, "\(mode): the change is never resent")
            // Checking asks the node to reconcile from room state, without a change or token.
            await model.checkChannelChange(roomID: "!bug:test", escalationID: Self.manageID, state: "uncertain")
            let check = try XCTUnwrap(brokerPosts().last)
            XCTAssertNil(check["params"]); XCTAssertNil(check["confirmation"])
            XCTAssertFalse(model.brokerResultUnknown.contains(Self.manageID))
        }
    }
}

// MARK: - Destructive and explicit confirmations

extension MainAIControlTests {
    func testDestructiveActionConfirmationsAreLocalizedAndStateUndo() {
        XCTAssertEqual(Set(ActionConfirmation.allCases), [.deleteSnapshot, .withdrawAIDataConsent, .declineChannelInvitation,
                                                          .declineFriendRequest, .revokeCapabilityGrant, .saveConnectorCredentials])
        for kind in ActionConfirmation.allCases {
            for key in [kind.titleKey, kind.messageKey, kind.confirmKey] {
                XCTAssertFalse(AuthCopy.interface(key, language: "en").isEmpty)
                for language in ["zh-Hant", "ja", "ko"] {
                    XCTAssertNotEqual(AuthCopy.interface(key, language: language), key, "\(kind) is not localized for \(language): \(key)")
                }
            }
            // Every dialog says whether the change can be undone (or how to reverse it).
            XCTAssertTrue(["cannot be undone", "again later", "disconnect later"].contains { kind.messageKey.contains($0) }, "\(kind)")
            XCTAssertNotEqual(kind.titleKey, kind.messageKey)
        }
        XCTAssertFalse(ActionConfirmation.saveConnectorCredentials.destructive, "Saving credentials is explicit, not destructive")
        XCTAssertTrue(ActionConfirmation.allCases.filter { $0 != .saveConnectorCredentials }.allSatisfy(\.destructive))
    }

    func testConfirmedRevokeAndCredentialSaveAreSentOnceWhileInFlight() async throws {
        let model = try makeModel()
        async let first: Void = model.revokeCapabilityGrant(roomID: "!bug:test", capability: "connector.github")
        async let second: Void = model.revokeCapabilityGrant(roomID: "!bug:test", capability: "connector.github")
        _ = await (first, second)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "revoke" }.count, 1)
        async let saveA = model.connectService(connectorID: "fixture", config: [:], secret: ["token": "fixture-secret"])
        async let saveB = model.connectService(connectorID: "fixture", config: [:], secret: ["token": "fixture-secret"])
        let saved = await [saveA, saveB]
        XCTAssertEqual(saved.filter { $0 }.count, 1)
        XCTAssertEqual(controlRecorder.snapshot().filter { $0.body["action"] as? String == "connect" }.count, 1)
    }
}

// MARK: - Unavailable slash commands

extension MainAIControlTests {
    func testUnavailableSlashCommandsCannotBeSelectedAndExplainWhy() throws {
        let catalog = NativeSlashCommandItem.catalog(skills: [], commands: [.object(["id": .string("scan"), "enabled": .bool(true)])], language: "en", context: .mainAI)
        let scan = try XCTUnwrap(catalog.first { $0.id == "scan" })
        let email = try XCTUnwrap(catalog.first { $0.id == "email" })
        XCTAssertEqual(NativeSlashCommandItem.selection(scan), scan)
        XCTAssertFalse(email.available)
        XCTAssertNil(NativeSlashCommandItem.selection(email), "A grey command must never be inserted")
        XCTAssertTrue(email.accessibilityHint(language: "en").contains(email.unavailableReason))
        XCTAssertNotEqual(email.accessibilityHint(language: "en"), scan.accessibilityHint(language: "en"))
        for item in NativeSlashCommandItem.catalog(skills: [], language: "en", context: .channel) {
            XCTAssertNil(NativeSlashCommandItem.selection(item), "\(item.id) is not connected in channels")
        }
    }
}

// MARK: - Mac and local file operation receipts

private final class FakeMacOperations: NSObject, GuDuuMacOperationsProtocol, @unchecked Sendable {
    private let lock = NSLock()
    private var pending: (@Sendable (String) -> Void)?
    func status() -> String { #"{"status":"ok","screen":"granted"}"# }
    func perform(_ request: String, completion: @escaping @Sendable (String) -> Void) {
        lock.lock(); pending = completion; lock.unlock()
    }
    func cancel(_ operation: String) {}
    var waiting: Bool { lock.lock(); defer { lock.unlock() }; return pending != nil }
    func finish(_ reply: String) { lock.lock(); let completion = pending; pending = nil; lock.unlock(); completion?(reply) }
}

extension MainAIControlTests {
    private func actionTurn(_ model: HomeModel, id: String, intent: String, params: [String: NodeJSON]) throws -> HarnessActionProposal {
        let proposal = NodeJSON.object(["intent": .string(intent), "title": .string("Fixture"), "params": .object(params)])
        let reply = "```guduu-action\n" + String(data: try JSONEncoder().encode(proposal), encoding: .utf8)! + "\n```"
        model.ai = .object(["thread": .string("thread1"), "turns": .array([.object(["id": .string(id), "status": .string("succeeded"), "reply": .string(reply)])])])
        model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        return try XCTUnwrap(HarnessActionProposal.extract(from: reply).action)
    }
    private func receiptPosts(turn: String, timeout: TimeInterval = 2) async throws -> [[String: Any]] {
        let deadline = Date().addingTimeInterval(timeout)
        while true {
            let posts = controlRecorder.snapshot().filter { $0.body["action"] as? String == "native_action_receipt" && $0.body["turn"] as? String == turn }.map(\.body)
            if !posts.isEmpty || Date() > deadline { return posts }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    func testMacOperationReceiptIsRecordedForOriginatingTurnAfterRoomSwitch() async throws {
        let model = try makeModel()
        let fake = FakeMacOperations()
        NativeMacOperations.testAdapter = fake
        defer { NativeMacOperations.testAdapter = nil }
        let action = try actionTurn(model, id: "mac-turn", intent: "app.mac_command",
                                    params: ["context": .string(model.nativeActionContext), "command": .string("echo ok")])
        let running = Task { try await model.performMacAction(action, turn: "mac-turn", confirmed: true) }
        let deadline = Date().addingTimeInterval(2)
        while !fake.waiting && Date() < deadline { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertTrue(fake.waiting)
        model.selectedRoom = "!elsewhere:test" // The user opens another room while the Mac runs it.
        fake.finish(#"{"status":"verified","output":"ok"}"#)
        let record = try await running.value
        XCTAssertEqual(record["state"].text, "verified")
        let posts = try await receiptPosts(turn: "mac-turn")
        XCTAssertEqual(posts.count, 1, "The receipt must reach the originating turn")
        XCTAssertEqual(posts.first?["status"] as? String, "verified")
        XCTAssertEqual(posts.first?["thread"] as? String, "thread1")
        XCTAssertEqual(posts.first?["intent"] as? String, "app.mac_command")
    }

    func testExpiredLocalFileOffersReadOnlyCheckThatNeverRunsTheOperation() async throws {
        let model = try makeModel()
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let note = root.appendingPathComponent("note.txt")
        let action = try actionTurn(model, id: "file-turn", intent: "app.local_file",
                                    params: ["context": .string(model.nativeActionContext), "operation": .string("create"), "path": .string("note.txt"), "text": .string("Exact")])
        let (command, engine) = try model.localFileExecution(action: action, turn: "file-turn")
        XCTAssertEqual(try engine.prepare(command, folder: root).state, "prepared")

        model.nativeActionIssuedAt = Date().addingTimeInterval(-11 * 60)
        XCTAssertFalse(model.localFileConfirmationOpen(action))
        XCTAssertThrowsError(try model.localFileExecution(action: action, turn: "file-turn"), "Confirmation stays limited to 10 minutes")
        XCTAssertEqual(model.localFileRecord(action: action, turn: "file-turn")?.state, "prepared")
        XCTAssertEqual(try model.checkLocalFileResult(action: action, turn: "file-turn", folder: root).state, "prepared")
        XCTAssertFalse(FileManager.default.fileExists(atPath: note.path), "Checking a prepared operation must never run it")

        model.nativeActionIssuedAt = Date()
        let (fresh, freshEngine) = try model.localFileExecution(action: action, turn: "file-turn")
        XCTAssertEqual(try freshEngine.perform(fresh, folder: root, confirmed: true).state, "verified")
        try Data("Changed externally".utf8).write(to: note)
        model.nativeActionIssuedAt = Date().addingTimeInterval(-11 * 60)
        XCTAssertEqual(try model.checkLocalFileResult(action: action, turn: "file-turn", folder: root).state, "uncertain")
        XCTAssertEqual(try String(contentsOf: note, encoding: .utf8), "Changed externally", "A check never rewrites the file")
        try Data("Exact".utf8).write(to: note)
        XCTAssertEqual(try model.checkLocalFileResult(action: action, turn: "file-turn", folder: root).state, "verified")
        let posts = try await receiptPosts(turn: "file-turn")
        XCTAssertEqual(posts.first?["status"] as? String, "verified")
        XCTAssertThrowsError(try model.checkLocalFileResult(action: action, turn: "file-turn", folder: FileManager.default.temporaryDirectory),
                             "A different folder is never checked")
    }
}

@MainActor final class MCPSignInTests: XCTestCase {
    func testOnlyTheMCPCallbackWithTheSameStateYieldsACode() throws {
        let state = String(repeating: "a", count: 43)
        XCTAssertEqual(try HomeModel.mcpConnectorCode(URL(string: "co.guduu.mobile://mcp-connector?state=\(state)&code=abc")!, state: state), "abc")
        for bad in ["co.guduu.mobile://notion-connector?state=\(state)&code=abc",
                    "co.guduu.mobile://mcp-connector?state=other&code=abc",
                    "co.guduu.mobile://mcp-connector?state=\(state)&code=abc&extra=1",
                    "co.guduu.mobile://mcp-connector/path?state=\(state)&code=abc",
                    "https://mcp-connector?state=\(state)&code=abc",
                    "co.guduu.mobile://mcp-connector?state=\(state)"] {
            XCTAssertThrowsError(try HomeModel.mcpConnectorCode(URL(string: bad)!, state: state), bad)
        }
        XCTAssertThrowsError(try HomeModel.mcpConnectorCode(URL(string: "co.guduu.mobile://mcp-connector?state=\(state)&error=cancelled")!, state: state)) {
            XCTAssertEqual($0 as? AuthFailure, AuthFailure.cancelled)
        }
    }

    func testEverySignInRefusalHasItsOwnMessageInEveryLanguage() {
        let english = ["MCP_OAUTH_UNSUPPORTED": "This server needs a sign-in GuDuu cannot use yet. Add it with a key instead.",
                       "MCP_OAUTH_ATTEMPT_EXPIRED": "This sign-in expired. Start it again.",
                       "MCP_OAUTH_TOKEN_REFUSED": "The sign-in did not complete. Try signing in again."]
        let codes = ["MCP_OAUTH_UNSUPPORTED", "MCP_OAUTH_PKCE_UNSUPPORTED", "MCP_OAUTH_REGISTRATION_UNSUPPORTED",
                     "MCP_OAUTH_REGISTRATION_FAILED", "MCP_OAUTH_CLIENT_UNSUPPORTED", "MCP_OAUTH_RESOURCE_MISMATCH",
                     "MCP_OAUTH_TOKEN_REFUSED", "MCP_OAUTH_UNAVAILABLE", "MCP_OAUTH_ATTEMPT_EXPIRED"]
        let generic = MCPServersView.message("SOMETHING_ELSE", status: 500)
        XCTAssertEqual(Set(codes.map { MCPServersView.message($0, status: 409) }).count, codes.count)
        XCTAssertFalse(codes.contains { MCPServersView.message($0, status: 409) == generic })
        for (_, key) in english {
            XCTAssertEqual(AuthCopy.text(key, language: "en"), key)
            for language in ["zh-Hant", "ja", "ko"] { XCTAssertNotEqual(AuthCopy.text(key, language: language), key, language) }
        }
    }

    func testOAuthPresetsAreOffered() {
        XCTAssertEqual(Set(MCPPreset.all.map(\.id)), ["context7", "linear", "notion"])
        XCTAssertTrue(MCPPreset.all.allSatisfy { $0.endpoint.hasPrefix("https://") })
    }
}

@MainActor final class CLIOnboardingTests: XCTestCase {
    func testTheTourOffersTheCLIOnlyWithASignedInAccountAndCanOpenIt() throws {
        XCTAssertEqual(OnboardingConnection.cli.state(nil), .comingSoon)
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D",
                                  accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [SocialPreviewProtocol.self], credentials: { session }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: session.userID, deviceID: "D", api: api,
                              store: CredentialStore(service: "co.guduu.cli-tour.tests." + UUID().uuidString))
        defer { model.shutdown() }
        XCTAssertEqual(OnboardingConnection.cli.state(model), .available)
        XCTAssertEqual(OnboardingConnection.skills.state(model), .comingSoon)
        XCTAssertEqual(model.terminalOpenRequest, 0)
        model.terminalOpenRequest += 1
        XCTAssertEqual(model.terminalOpenRequest, 1)
        XCTAssertNotEqual(AuthCopy.text(OnboardingConnection.cliHint, language: "ja"), OnboardingConnection.cliHint)
    }
}
