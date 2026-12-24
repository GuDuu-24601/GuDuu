// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import SwiftUI
@testable import GuDuu

private final class GoalFixture: @unchecked Sendable {
    static let shared = GoalFixture()
    private let lock = NSLock()
    private var item: [String: Any] = [:]
    private var grant: [String: Any] = [:]
    var lastGrant: [String: Any] { lock.lock(); defer { lock.unlock() }; return grant }
    private var writes = 0
    private var lose = false
    private var ignore = false
    func reset(_ item: [String: Any], lose: Bool = false, ignore: Bool = false) {
        lock.lock(); defer { lock.unlock() }
        self.item = item; grant = [:]; writes = 0; self.lose = lose; self.ignore = ignore
    }
    var count: Int { lock.lock(); defer { lock.unlock() }; return writes }
    func reply(_ body: [String: Any]) throws -> [String: Any] {
        lock.lock(); defer { lock.unlock() }
        if body["action"] as? String == "goal_automation" {
            grant = body
            if let id = body["expected_grant"] as? String {
                return ["goal_automation": ["grants": [["goal": body["goal"] ?? "", "grant_id": id, "enabled": ignore]]]]
            }
            return [:]
        }
        if body["action"] as? String == "personal_ideas" {
            if body["mode"] as? String == "list" { return ["idea_board": ["items": item.isEmpty ? [] : [item], "operations": ["edit", "delete"], "native_actions": ["app.idea_edit", "app.idea_delete"]]] }
            writes += 1
            if body["mode"] as? String == "edit" || body["mode"] as? String == "delete" {
                let id = item["id"] ?? ""
                if !ignore {
                    if body["mode"] as? String == "delete" { item = [:] }
                    else { item["text"] = body["text"]; item["revision"] = UUID().uuidString.lowercased() }
                }
                if lose { throw URLError(.networkConnectionLost) }
                return body["mode"] as? String == "delete" ? ["deleted_idea": id] : ["idea": item]
            }
            if !ignore {
                var goal = item["goal"] as! [String: Any]
                if let status = body["status"] { goal["status"] = status }
                if let id = body["milestone_id"] as? String {
                    var steps = goal["milestones"] as! [[String: Any]]
                    for i in steps.indices where steps[i]["id"] as? String == id { steps[i]["completed"] = true }
                    goal["milestones"] = steps
                }
                item["goal"] = goal; item["revision"] = UUID().uuidString.lowercased()
            }
            if lose { throw URLError(.networkConnectionLost) }
            return ["idea": item]
        }
        return ["thread": "thread1", "revision": "account-revision", "runtime": ["surface_context_version": 3], "turns": []]
    }
}
private final class GoalFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var bytes = request.httpBody ?? Data()
        if let stream = request.httpBodyStream, bytes.isEmpty {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let count = stream.read(&buffer, maxLength: buffer.count)
                if count <= 0 { break }; bytes.append(contentsOf: buffer.prefix(count))
            }
        }
        do {
            let body = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] ?? [:]
            let data = try JSONSerialization.data(withJSONObject: GoalFixture.shared.reply(body))
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data); client?.urlProtocolDidFinishLoading(self)
        } catch { client?.urlProtocol(self, didFailWithError: error) }
    }
    override func stopLoading() {}
}

@MainActor final class NativeGoalTests: XCTestCase {
    func testWakeTimeOnlyAppearsForOutstandingTimerReceipts() {
        func event(_ name: String, _ state: String, _ deadline: NodeJSON) -> NodeJSON {
            .object(["operation": .object(["name": .string(name)]), "state": .string(state), "wake_at": deadline])
        }
        let timestamp: NodeJSON = .number(1796586767)
        for state in ["waiting_timer", "polling"] {
            XCTAssertEqual(GoalActionControls.scheduledWake(for: event("runtime.wait", state, timestamp))?.timeIntervalSince1970, 1796586767)
        }
        XCTAssertNil(GoalActionControls.scheduledWake(for: event("runtime.wait", "cancelled", timestamp)))
        XCTAssertNil(GoalActionControls.scheduledWake(for: event("cloud.command", "polling", timestamp)))
        XCTAssertNil(GoalActionControls.scheduledWake(for: event("runtime.wait", "waiting_timer", .null)))
    }

    func testIdeaEditDeleteReconcileLostRepliesWithoutReplay() async throws {
        let model = makeModel(); defer { model.shutdown() }
        GoalFixture.shared.reset(["id": ideaID, "text": "Original", "created": 1, "stage": "inbox", "revision": revision, "goal": NSNull()], lose: true)
        await model.refreshIdeas()
        let first = try XCTUnwrap(model.ideas.first)
        let edited = await model.changeIdea(first, text: "Edited")
        XCTAssertTrue(edited); XCTAssertEqual(model.ideas.first?.text, "Edited")
        XCTAssertEqual(GoalFixture.shared.count, 1)
        let current = try XCTUnwrap(model.ideas.first)
        let stale = await model.changeIdea(first, text: "Stale")
        XCTAssertFalse(stale); XCTAssertEqual(GoalFixture.shared.count, 1)
        let deleted = await model.changeIdea(current, delete: true)
        XCTAssertTrue(deleted); XCTAssertTrue(model.ideas.isEmpty)
        XCTAssertEqual(GoalFixture.shared.count, 2)
    }
    func testIdeaManagementRejectsLinkedGoalsAndUnavailableServer() async throws {
        let model = makeModel(); defer { model.shutdown() }
        await model.refreshIdeas()
        let linked = try XCTUnwrap(model.ideas.first)
        let deleted = await model.changeIdea(linked, delete: true)
        XCTAssertFalse(deleted); XCTAssertEqual(GoalFixture.shared.count, 0)
        GoalFixture.shared.reset(["id": ideaID, "text": "Original", "created": 1, "stage": "inbox", "revision": revision, "goal": NSNull()])
        await model.refreshIdeas(); model.ideaOperations = []
        let item = try XCTUnwrap(model.ideas.first)
        let edited = await model.changeIdea(item, text: "Changed")
        XCTAssertFalse(edited); XCTAssertEqual(GoalFixture.shared.count, 0)
    }
    func testIdeaCardRequiresConfirmationReconcilesLostReplyAndCannotReplay() async throws {
        let model = makeModel(); defer { model.shutdown() }
        GoalFixture.shared.reset(["id": ideaID, "text": "Original", "created": 1, "stage": "inbox", "revision": revision, "goal": NSNull()], lose: true)
        await model.refreshIdeas()
        let p: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "id": .string(ideaID), "revision": .string(revision), "text": .string("Changed")]
        let denied = await model.runNativeAction(intent: "app.idea_edit", params: p, confirmed: false)
        XCTAssertNil(denied); XCTAssertEqual(GoalFixture.shared.count, 0)
        let result = await model.runNativeAction(intent: "app.idea_edit", params: p, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified"); XCTAssertEqual(model.ideas.first?.text, "Changed")
        let replay = await model.runNativeAction(intent: "app.idea_edit", params: p, confirmed: true)
        XCTAssertNil(replay); XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testIdeaDeleteCardProtectsLinkedGoalAndWrongThread() async {
        let model = makeModel(); defer { model.shutdown() }
        let p: [String: NodeJSON] = ["context": .string(model.nativeActionContext), "id": .string(ideaID), "revision": .string(revision)]
        let linked = await model.runNativeAction(intent: "app.idea_delete", params: p, confirmed: true)
        XCTAssertNil(linked); XCTAssertEqual(GoalFixture.shared.count, 0)
        model.nativeActionThread = "another-thread"
        let wrong = await model.runNativeAction(intent: "app.idea_delete", params: p, confirmed: true)
        XCTAssertNil(wrong); XCTAssertEqual(GoalFixture.shared.count, 0)
    }
    func testIdeaCommandRejectsExtraFieldsAndInvalidText() throws {
        let p: [String: NodeJSON] = ["id": .string(ideaID), "revision": .string(revision)]
        XCTAssertNoThrow(try NativeIdeaCommand(intent: "app.idea_delete", params: p))
        var edit = p; edit["text"] = .string(" ")
        XCTAssertThrowsError(try NativeIdeaCommand(intent: "app.idea_edit", params: edit))
        edit["text"] = .string("Valid")
        XCTAssertNoThrow(try NativeIdeaCommand(intent: "app.idea_edit", params: edit))
        XCTAssertThrowsError(try NativeIdeaCommand(intent: "app.idea_delete", params: edit))
    }
    func testPlanningRecoveryStateSurvivesDecode() throws {
        let value = try JSONDecoder().decode(NodeJSON.self, from: Data(#"{"id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","text":"Report","created":1,"stage":"converted","revision":"r","goal":{"id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","title":"Report","status":"planned","planning":{"state":"needs_input","reason":"budget_confirmation_required"}}}"#.utf8))
        let idea = try XCTUnwrap(HomeIdea.decode(value))
        XCTAssertEqual(idea.goal?.planningState, "needs_input")
        XCTAssertEqual(idea.goal?.planningReason, "budget_confirmation_required")
        XCTAssertEqual(idea.goal?.steps.count, 0)
        XCTAssertEqual(idea.goal?.currentStatus, "planned")
    }
    let ideaID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    let revision = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    let stepID = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    private func makeModel(lose: Bool = false, ignore: Bool = false, owner: String = "user") -> HomeModel {
        GoalFixture.shared.reset(["id": ideaID, "text": "Review", "created": 1, "stage": "converted", "revision": revision,
            "goal": ["id": ideaID, "title": "Review", "status": "active", "milestones": [["id": stepID, "title": "Read", "completed": false, "owner": owner, "depends_on": []]]]], lose: lose, ignore: ignore)
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D", accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [GoalFixtureProtocol.self], credentials: { session }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api, store: CredentialStore(service: UUID().uuidString))
        model.ai = .object(["thread": .string("thread1"), "runtime": .object(["surface_context_version": .number(3)])])
        model.nativeActionThread = "thread1"; model.nativeActionIssuedAt = Date()
        return model
    }
    private func params(_ model: HomeModel) -> [String: NodeJSON] {
        ["context": .string(model.nativeActionContext), "id": .string(ideaID), "revision": .string(revision), "mode": .string("state"), "status": .string("paused")]
    }
    func testStopChecksReceiptForTheDisplayedGrant() async throws {
        for ignore in [false, true] {
            let model = makeModel(ignore: ignore)
            defer { model.shutdown() }
            await model.refreshIdeas()
            let idea = try XCTUnwrap(model.ideas.first)
            let id = String(repeating: "a", count: 32)
            do {
                try await model.stopGoalPlan(idea, grantID: id)
                XCTAssertFalse(ignore)
            } catch {
                XCTAssertTrue(ignore)
            }
            XCTAssertEqual(GoalFixture.shared.lastGrant["expected_grant"] as? String, id)
            XCTAssertEqual(GoalFixture.shared.lastGrant["enabled"] as? Bool, false)
        }
    }

    func testAnalysisBudgetOnlySentToSupportingNodes() async throws {
        let model = makeModel()
        defer { model.shutdown() }
        let steps: [[String: Any]] = ["gmail.read", "dropbox.list"].map { name in
            ["id": UUID().uuidString, "title": name, "completed": false, "owner": "ai", "operation": ["name": name]]
        }
        GoalFixture.shared.reset(["id": ideaID, "revision": revision, "text": "Analyze", "created": 1, "stage": "converted",
                                  "goal": ["id": ideaID, "title": "Analyze", "status": "active", "milestones": steps]])
        await model.refreshIdeas()
        let idea = try XCTUnwrap(model.ideas.first)
        for limit in [21, 0] {
            model.ai = .object(["goal_automation": .object(["investigation_version": .number(2), "analysis_call_limit": .number(Double(limit))])])
            try await model.approveGoalPlan(idea, enabled: true, synthesize: true, parallelAnalysis: true, analysisCalls: limit == 0 ? 3 : 5, analysisWidth: 2)
            let grant = GoalFixture.shared.lastGrant
            XCTAssertEqual(grant["parallel_analysis"] as? Bool, true)
            XCTAssertEqual(grant["max_analysis_calls"] as? Int, limit == 0 ? nil : 5)
            XCTAssertEqual(grant["max_parallel_analysts"] as? Int, limit == 0 ? nil : 2)
        }
    }

    func testPauseRequiresConfirmationAndReadbackAndCannotReplay() async {
        let model = makeModel(); defer { model.shutdown() }
        let p = params(model)
        let denied = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: false)
        XCTAssertNil(denied); XCTAssertEqual(GoalFixture.shared.count, 0)
        let result = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified")
        XCTAssertEqual(model.ideas.first?.goal?.currentStatus, "paused")
        let replay = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(replay); XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testLostWriteIsReadBackButNeverReplayedOrReportedVerified() async {
        let model = makeModel(lose: true); defer { model.shutdown() }
        let p = params(model)
        let result = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(result); XCTAssertEqual(model.ideas.first?.goal?.currentStatus, "paused")
        let replay = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(replay); XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testHTTP200WithoutMatchingReadbackIsNotCompletion() async {
        let model = makeModel(ignore: true); defer { model.shutdown() }
        let result = await model.runNativeAction(intent: "app.goal_update", params: params(model), confirmed: true)
        XCTAssertNil(result); XCTAssertEqual(model.nativeLastReceipt, .null)
        XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testManualStepCannotVerifyAIWork() async {
        let model = makeModel(owner: "ai"); defer { model.shutdown() }
        var p = params(model); p.removeValue(forKey: "status")
        p["mode"] = .string("manual_step"); p["milestone_id"] = .string(stepID)
        let result = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(result); XCTAssertEqual(GoalFixture.shared.count, 0)
    }
    func testManualUserStepReadback() async {
        let model = makeModel(); defer { model.shutdown() }
        var p = params(model); p.removeValue(forKey: "status")
        p["mode"] = .string("manual_step"); p["milestone_id"] = .string(stepID)
        let result = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertEqual(result?["status"].text, "verified"); XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testGoalSchemaRejectsAuthorityAndUnsupportedOperations() throws {
        let base: [String: NodeJSON] = ["id": .string(ideaID), "revision": .string(revision), "mode": .string("state"), "status": .string("paused")]
        XCTAssertNoThrow(try NativeGoalCommand(params: base))
        for key in ["actor", "thread", "url", "consent", "enabled"] {
            var p = base; p[key] = .string("injected")
            XCTAssertThrowsError(try NativeGoalCommand(params: p))
        }
        var p = base; p["status"] = .string("completed")
        XCTAssertThrowsError(try NativeGoalCommand(params: p))
    }
    func testOldServerAndStaleRevisionCannotWrite() async {
        let model = makeModel(); defer { model.shutdown() }
        var p = params(model)
        model.ai = .object(["thread": .string("thread1"), "runtime": .object(["surface_context_version": .number(2)])])
        let legacy = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(legacy); XCTAssertEqual(GoalFixture.shared.count, 0)
        model.ai = .object(["thread": .string("thread1"), "runtime": .object(["surface_context_version": .number(3)])])
        p["revision"] = .string(UUID().uuidString)
        let stale = await model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        XCTAssertNil(stale); XCTAssertEqual(GoalFixture.shared.count, 0)
    }
    func testConcurrentConfirmationDoesNotDuplicateWrite() async {
        let model = makeModel(); defer { model.shutdown() }
        let p = params(model)
        async let first = model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        async let second = model.runNativeAction(intent: "app.goal_update", params: p, confirmed: true)
        let results = await [first, second]
        XCTAssertEqual(results.compactMap { $0 }.count, 1)
        XCTAssertEqual(GoalFixture.shared.count, 1)
    }
    func testVersionThreeReportsOnlyBoundedPermissionsAndNegotiatedAction() {
        let legacy = NativeCapabilityRegistry.snapshot(context: "context")
        XCTAssertEqual(legacy["permissions"], .null)
        XCTAssertFalse(legacy["actions"].items.contains(.string("app.goal_update")))
        let current = NativeCapabilityRegistry.snapshot(context: "context", version: 3, permissions: ["microphone": "denied"])
        XCTAssertEqual(current["permissions"]["microphone"].text, "denied")
        XCTAssertEqual(current["permissions"]["speech"].text, "unknown")
        XCTAssertTrue(current["actions"].items.contains(.string("app.goal_update")))
    }
    func testGoalConfirmationCardRendersFourLanguages() async throws {
        let model = makeModel(); defer { model.shutdown() }
        await model.refreshIdeas()
        let action = HarnessActionProposal(intent: "app.goal_update", title: "Pause", roomID: nil, channel: nil, params: params(model))
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let renderer = ImageRenderer(content: NativeHarnessActionCard(model: model, action: action, language: language).frame(width: 330).padding(20))
            renderer.scale = 2
            let image = try XCTUnwrap(renderer.uiImage)
            XCTAssertGreaterThan(image.size.height, 80)
            let attachment = XCTAttachment(image: image)
            attachment.name = "native-goal-card-" + language; attachment.lifetime = .keepAlways; add(attachment)
        }
    }
    func testVoiceRecoveryUsesOnlyNecessaryPermissions() {
        XCTAssertFalse(NativeVoicePermissions.needsRecovery(target: "voice_messages", microphoneGranted: true, speechGranted: false))
        XCTAssertTrue(NativeVoicePermissions.needsRecovery(target: "voice_transcription", microphoneGranted: true, speechGranted: false))
        XCTAssertTrue(NativeVoicePermissions.needsRecovery(target: "voice_messages", microphoneGranted: false, speechGranted: true))
        XCTAssertFalse(NativeVoicePermissions.needsRecovery(target: "voice_transcription", microphoneGranted: true, speechGranted: true))
    }
}

@MainActor final class HeartbeatPresentationTests: XCTestCase {
    func testHeartbeatStatesRenderFourLanguages() throws {
        for language in ["zh-Hant", "en", "ja", "ko"] {
            for state in ["scheduled", "checking", "unavailable", "disabled"] {
                let value: NodeJSON = .object(["state": .string(state), "interval_seconds": .number(1800), "next_check_at": .number(1796209200)])
                let connection = ServiceConnection(preview: true)
                connection.phase = .connected
                let content = VStack(spacing: 24) {
                    GuDuuCompanion(heartbeatState: state, stageWidth: 300)
                    HeartbeatStatusView(value: value, language: language)
                    Text(HeartbeatCopy.reason("authorization_required", language: language))
                }.padding(24).frame(width: 360).background(TerminalTheme.background).environment(\.serviceConnection, connection)
                let renderer = ImageRenderer(content: content)
                let image = try XCTUnwrap(renderer.uiImage)
                XCTAssertGreaterThan(image.size.height, 150)
                let attachment = XCTAttachment(image: image)
                attachment.name = "heartbeat-" + language + "-" + state
                attachment.lifetime = .keepAlways
                add(attachment)
            }
        }
    }
}

final class IdeaPresentationTests: XCTestCase {
    func testSingleLineTitleAndSummaryUseContentBoundary() {
        let body = "Compare three museum audio guides on one page, record three accessibility observations, and suggest exactly ONE improvement in total."
        let idea = HomeIdea(id: UUID(), text: "PR72 Museum Comparison: " + body, created: Date())
        XCTAssertEqual(idea.listPresentation.title, "PR72 Museum Comparison")
        XCTAssertEqual(idea.listPresentation.summary, body)
        XCTAssertEqual(idea.text, "PR72 Museum Comparison: " + body)
    }
    func testMultilineTitleIsNotCutAndBodyStaysSeparate() {
        let title = String(repeating: "Complete title words ", count: 6).trimmingCharacters(in: .whitespaces)
        let idea = HomeIdea(id: UUID(), text: "Title: " + title + "\n\nContent: Complete summary.\nSecond paragraph.", created: Date())
        XCTAssertEqual(idea.listPresentation.title, title)
        XCTAssertEqual(idea.listPresentation.summary, "Complete summary. Second paragraph.")
    }
    func testChineseInlineTitleAndSummary() {
        let idea = HomeIdea(id: UUID(), text: "標題：博物館導覽：比較三個導覽，只提出一項建議。", created: Date())
        XCTAssertEqual(idea.listPresentation.title, "博物館導覽")
        XCTAssertEqual(idea.listPresentation.summary, "比較三個導覽，只提出一項建議。")
    }
    func testUnstructuredTextDoesNotInventSummaryOrSplitWords() {
        for text in ["Meet at 12:30", "https://example.com/ideas", String(repeating: "Longword", count: 20)] {
            let idea = HomeIdea(id: UUID(), text: text, created: Date())
            XCTAssertEqual(idea.listPresentation.title, text)
            XCTAssertEqual(idea.listPresentation.summary, "")
        }
    }
    func testLegacyLabelsAreRemovedWithoutChangingStoredText() {
        let original = "標題：Reading notes\n\n內容：Three insights, one action."
        let idea = HomeIdea(id: UUID(), text: original, created: Date())
        XCTAssertEqual(idea.displayText, "Reading notes\n\nThree insights, one action.")
        XCTAssertEqual(idea.text, original)
    }
    func testOrdinaryColonAndBodyLabelsArePreserved() {
        let text = "Reading: a new approach\nSummary\nContent: a quoted heading"
        XCTAssertEqual(HomeIdea(id: UUID(), text: text, created: Date()).displayText, text)
    }
}

@MainActor final class AdaptiveHeartbeatPresentationTests: XCTestCase {
    func testAdaptiveScheduleAndChatPriorityRender() throws {
        let periods: [NodeJSON] = [(0,180),(8,30),(12,60),(14,30),(20,60),(23,180)].map {
            .object(["start": .number(Double($0.0)), "minutes": .number(Double($0.1))])
        }
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let value: NodeJSON = .object(["state": .string("scheduled"), "interval_seconds": .number(1800), "timezone": .string("America/Los_Angeles"), "review_periods": .array(periods)])
            let content = VStack(alignment: .leading) {
                HeartbeatStatusView(value: value, language: language)
                Text(HeartbeatCopy.reason("chat_active", language: language))
            }.padding(24).frame(width: 440).background(TerminalTheme.background)
            let image = try XCTUnwrap(ImageRenderer(content: content).uiImage)
            XCTAssertGreaterThan(image.size.height, 150)
            let attachment = XCTAttachment(image: image)
            attachment.name = "adaptive-heartbeat-" + language
            attachment.lifetime = .keepAlways
            add(attachment)
        }
    }
}

final class GoalStepConfirmationRuleTests: XCTestCase {
    func testOnlyActiveUserOwnedStepsWithMetPrerequisitesAreConfirmable() {
        let first = HomeGoalMilestone(id: UUID(), title: "Draft", completed: false, owner: "user")
        var aiStep = HomeGoalMilestone(id: UUID(), title: "Read mail", completed: false, owner: "ai")
        aiStep.operation = .object(["name": .string("gmail.read")])
        var dependent = HomeGoalMilestone(id: UUID(), title: "Send", completed: false, owner: "user")
        dependent.dependencies = [first.id]
        let done = HomeGoalMilestone(id: UUID(), title: "Done", completed: true, owner: "user")
        let goal = HomeIdeaGoal(id: UUID(), title: "Goal", milestones: [first, aiStep, dependent, done], status: "active")
        XCTAssertTrue(HomeModel.canConfirmManually(first, in: goal))
        XCTAssertFalse(HomeModel.canConfirmManually(aiStep, in: goal), "AI-owned steps complete only from verified results")
        XCTAssertFalse(HomeModel.canConfirmManually(dependent, in: goal), "Prerequisites must be complete first")
        XCTAssertFalse(HomeModel.canConfirmManually(done, in: goal), "Completed steps are not re-confirmed")
        var paused = goal; paused.status = "paused"
        XCTAssertFalse(HomeModel.canConfirmManually(first, in: paused))
        XCTAssertFalse(HomeModel.canConfirmManually(first, in: nil))
    }
}
