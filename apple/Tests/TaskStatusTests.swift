// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import SwiftUI
import UIKit
@testable import GuDuu

private let taskID = String(repeating:"a",count:32)
private let taskRevision = String(repeating:"b",count:32)
private let taskOther = String(repeating:"c",count:32)
private func taskPayload(state:String = "running", manager:Bool = true, identity:String = taskID) -> String {
    """
    {"revision":"\(taskRevision)","personal":true,"can_manage":\(manager),"turns":[{"id":"\(identity)","status":"succeeded","result":{"plan":{"goal":"Existing task"}}}],"execution":{"turn_id":"\(identity)","task_revision":"\(taskRevision)","state":"\(state)","can_continue":false,"run":{"steps":[]}}}
    """
}
private final class TaskFixtureLog: @unchecked Sendable {
    let lock = NSLock()
    var entries: [URLRequest] = []
    var mode = "normal"
    func reset(_ mode:String = "normal") { lock.lock(); defer {lock.unlock()}; self.mode = mode; entries = [] }
    func append(_ request:URLRequest) -> (String,Int) { lock.lock(); defer {lock.unlock()}; entries.append(request); return (mode, entries.count) }
    func requests() -> [URLRequest] { lock.lock(); defer {lock.unlock()}; return entries }
}
private let taskLog = TaskFixtureLog()
final class TaskFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request:URLRequest) -> Bool { true }
    override class func canonicalRequest(for request:URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (mode,count) = taskLog.append(request)
        if mode == "offline" || (mode == "unknown" && request.httpMethod == "POST") {
            client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return
        }
        let status = mode == "forbidden" ? 403 : mode == "recovery-unavailable" ? (request.httpMethod == "POST" ? 503 : 409) : mode == "missing" && count <= 2 ? 409 : 200
        var payload = mode == "changed" && count > 1 ? taskPayload(identity:taskOther) : taskPayload(state:request.httpMethod == "POST" ? "stopped":"running",manager:mode != "viewer")
        if mode == "context-recovery" {
            payload = "{\"revision\":\"\(taskRevision)\",\"thread\":\"saved-thread\",\"turns\":[{\"id\":\"\(taskID)\",\"status\":\"pending\"}]}"
        }
        if mode == "budget" || mode == "expired-budget" {
            var raw = try! JSONSerialization.jsonObject(with:Data(payload.utf8)) as! [String:Any]
            var execution = raw["execution"] as! [String:Any]
            execution["state"] = "budget"
            execution["budget_quote"] = ["generation":taskOther,"quote":["id":taskID,"revision":taskRevision,"title":"Existing quote","expiresAt":mode == "budget" ? 9999999999999.0 : 1.0,"minimum":2,"maximum":10,"available":100,"periodLimit":100,"spent":0,"approved":0,"additional":false]]
            raw["execution"] = execution
            payload = String(data:try! JSONSerialization.data(withJSONObject:raw),encoding:.utf8)!
        }
        if mode == "long-reason" {
            var raw = try! JSONSerialization.jsonObject(with: Data(payload.utf8)) as! [String: Any]
            var execution = raw["execution"] as! [String: Any]
            execution["can_continue"] = true
            execution["agent"] = ["completed_steps": 12, "reason": String(repeating: "Long recorded task explanation. ", count: 30)]
            raw["execution"] = execution
            payload = String(data: try! JSONSerialization.data(withJSONObject: raw), encoding: .utf8)!
        }
        if status == 503 { payload = #"{"error":"DIALOGUE_UNAVAILABLE"}"# }
        if status == 409 { payload = #"{"error":"TASK_CHANGED"}"# }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(payload.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor final class TaskStatusTests: XCTestCase {
    func api() -> HomeAPI {
        HomeAPI(protocolClasses:[TaskFixtureProtocol.self],credentials:{
            AuthSession(clientID:"fixture",issuer:AuthConfiguration.production.issuer,userID:"@me:test",deviceID:"D",accessToken:"fixture-only",refreshToken:nil,expiresAt:Date().addingTimeInterval(3600))
        },stillCurrent:{$0 == "@me:test"})
    }
    func testContextRecoveryUsesOriginalTurnAndDoesNotResubmit() async throws {
        taskLog.reset("context-recovery")
        let model = HomeModel(userID: "@me:test", deviceID: "D", api: api())
        model.ai = try decode("{\"revision\":\"\(taskRevision)\",\"thread\":\"saved-thread\",\"turns\":[{\"id\":\"\(taskID)\",\"status\":\"uncertain\",\"context_recovery\":true}]}")
        let original = model.turns[0]
        await model.resumeContext(original)
        await model.resumeContext(original)
        let posts = taskLog.requests().filter { $0.httpMethod == "POST" }
        XCTAssertEqual(posts.count, 1)
        let request = try XCTUnwrap(posts.first)
        var bytes = request.httpBody ?? Data()
        if bytes.isEmpty, let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let n = stream.read(&buffer, maxLength: buffer.count)
                if n <= 0 { break }
                bytes.append(contentsOf: buffer.prefix(n))
            }
        }
        let body = try JSONDecoder().decode(NodeJSON.self, from: bytes)
        XCTAssertEqual(body["action"].text, "context_resume")
        XCTAssertEqual(body["id"].text, taskID)
        XCTAssertEqual(body["thread"].text, "saved-thread")
        XCTAssertEqual(body["revision"].text, taskRevision)
        XCTAssertTrue(body["consent"].flag)
        XCTAssertEqual(model.turns.first?["status"].text, "pending")
        model.shutdown()
    }

    func testOffscreenTaskRefreshUsesStatusReadWithoutContinue() async throws {
        taskLog.reset()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        model.cacheTask(try decode(taskPayload()),room:"!task:test",source:nil)
        model.selectedRoom = nil
        await model.refreshOffscreenTaskCredentials()
        XCTAssertEqual(taskLog.requests().count,1)
        XCTAssertEqual(taskLog.requests().first?.httpMethod,"GET")
        await model.refreshOffscreenTaskCredentials()
        XCTAssertEqual(taskLog.requests().count,1)
        model.shutdown()
    }
    func testNewChatTaskRenewsWithoutOpeningDetailsEvenInSelectedRoom() async throws {
        taskLog.reset()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        model.cacheTask(try decode(taskPayload(state:"stopped")),room:"!task:test",source:nil)
        model.selectedRoom = "!task:test"
        let raw = try decode(taskPayload())
        _ = await model.recoverSavedChannelResult(room:"!task:test",event:"$new",raw:raw)
        XCTAssertEqual(model.cachedTask(room:"!task:test",source:nil),raw)
        XCTAssertTrue(taskLog.requests().isEmpty)
        await model.refreshOffscreenTaskCredentials()
        XCTAssertEqual(taskLog.requests().count,1)
        XCTAssertEqual(taskLog.requests().first?.httpMethod,"GET")
        model.shutdown()
    }
    func testCompletedAndStoppedTasksDoNotRenewInBackground() async throws {
        taskLog.reset()
        let model = HomeModel(userID:"@me:test",deviceID:UUID().uuidString,api:api(),store:CredentialStore(service:UUID().uuidString))
        for state in ["delivered","accepted","stopped","paused","uncertain"] {
            model.cacheTask(try decode(taskPayload(state:state)),room:"!\(state):test",source:nil)
        }
        await model.refreshOffscreenTaskCredentials()
        XCTAssertTrue(taskLog.requests().isEmpty)
        model.shutdown()
    }
    func testOnlyAuthenticationPauseIsEligibleForCredentialRefresh() throws {
        var raw = try decode(taskPayload(state:"paused"))
        var execution = raw["execution"].dictionary
        execution["waiting"] = .object(["kind":.string("authentication")])
        var object = raw.dictionary;object["execution"] = .object(execution);raw = .object(object)
        XCTAssertTrue(try TaskStatusSnapshot.parse(raw,source:nil).needsCredentialRefresh)
    }
    func controller() -> TaskStatusController { TaskStatusController(api:api(),room:"!task:test",source:taskID) }
    func decode(_ text:String) throws -> NodeJSON { try JSONDecoder().decode(NodeJSON.self,from:Data(text.utf8)) }
    func testOrdinaryChannelReplyIsNotAnUnconfirmedTask() throws {
        let raw = try decode("""
        {"revision":"\(taskRevision)","personal":true,"can_manage":true,"turns":[{"id":"327ce2a91f14297e0d3facdf546caf4b","status":"succeeded","result":{"reply":"Confirmed channel reply","plan":null}}],"execution":null}
        """)
        let snapshot = try TaskStatusSnapshot.parse(raw,source:nil)
        XCTAssertFalse(snapshot.hasTask)
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api())
        model.channelAITurns["!channel:test"] = raw["turns"].items
        XCTAssertEqual(model.channelAIReply(room:"!channel:test",event:"$channel-test-event"),"Confirmed channel reply")
        XCTAssertNil(model.channelAIReply(room:"!other:test",event:"$channel-test-event"))
        XCTAssertNil(model.channelAIReply(room:"!channel:test",event:"$different-event"))
        XCTAssertNil(model.channelAIReply(room:"!channel:test",event:"channel-test-event"))
        XCTAssertTrue(try TaskStatusSnapshot.parse(decode(taskPayload()),source:nil).hasTask)
    }
    func testChannelReplyDoesNotPresentUncertainOrPlanResultAsOrdinaryReply() throws {
        let model = HomeModel(userID:"@me:test",deviceID:"D",api:api())
        for status in ["running","uncertain","discarded","budget_paused"] {
            model.channelAITurns["!channel:test"] = [try decode("""
            {"id":"327ce2a91f14297e0d3facdf546caf4b","status":"\(status)","result":{"reply":"Unconfirmed","plan":null}}
            """)]
            XCTAssertNil(model.channelAIReply(room:"!channel:test",event:"$channel-test-event"))
        }
        model.channelAITurns["!channel:test"] = [try decode(#"{"id":"327ce2a91f14297e0d3facdf546caf4b","status":"succeeded","result":{"reply":"Planning","plan":{"goal":"A task"}}}"#)]
        XCTAssertNil(model.channelAIReply(room:"!channel:test",event:"$channel-test-event"))
    }
    func testUnconfirmedPlanningIsNotPresentedAsOrdinaryWaiting() throws {
        for (status, code) in [("uncertain","uncertain"),("running","preparing"),("discarded","expired"),("succeeded","planning")] {
            let raw = try decode("""
            {"revision":"\(taskRevision)","personal":true,"can_manage":true,"turns":[{"id":"\(taskID)","status":"\(status)"}],"execution":null}
            """)
            let snapshot = try TaskStatusSnapshot.parse(raw,source:taskID)
            XCTAssertEqual(snapshot.code,code)
            XCTAssertFalse(snapshot.canStop)
            XCTAssertFalse(snapshot.canContinue)
        }
    }
    func testTaskStartFailureSurvivesRefreshAndRecoveryKeepsOriginalIdentity() async throws {
        taskLog.reset("forbidden")
        let store = CredentialStore(service:"co.guduu.task-recovery." + UUID().uuidString)
        defer { try? store.remove(account:"https://app.guduu.co|@me:test|task-recovery-fixture|task-starts") }
        let model = HomeModel(userID:"@me:test",deviceID:"task-recovery-fixture",api:api(),store:store)
        model.ai = try decode("""
        {"thread":"test-thread","revision":"\(taskRevision)","turns":[{"id":"\(taskID)","status":"succeeded","task_route":{"state":"proposed","kind":"new","id":"\(taskOther)"}}]}
        """)
        await model.startTask(turnID:taskID)
        XCTAssertTrue(model.taskStartNotices[taskID]?.contains("403") == true)
        await model.refreshAI()
        XCTAssertNotNil(model.taskStartNotices[taskID])
        let restored = HomeModel(userID:"@me:test",deviceID:"task-recovery-fixture",api:api(),store:store)
        XCTAssertEqual(restored.taskStartNotices[taskID],model.taskStartNotices[taskID])
        let firstCount = taskLog.requests().filter { $0.httpMethod == "POST" }.count
        XCTAssertEqual(firstCount,1)
        await model.startTask(turnID:taskID)
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,2)
        XCTAssertEqual(model.turns.first?["id"].text,taskID)
    }
    func testRecoverReadsExistingReceiptWithoutPosting() async {
        taskLog.reset(); let c = controller(); await c.recover(event:"$original")
        XCTAssertTrue(c.fresh)
        XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testExplicitRecoveryUsesExistingCanonicalNaturalEndpoint() async {
        taskLog.reset("missing"); let c = controller(); await c.refresh(); await c.recover(event:"$original")
        XCTAssertTrue(c.fresh)
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,1)
        await c.recover(event:"$original")
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,1)
    }
    func testRecoveryFailureRemainsVisibleAcrossStatusRefresh() async {
        taskLog.reset("recovery-unavailable"); let c = controller()
        await c.refresh(); await c.recover(event:"$original")
        XCTAssertTrue(c.mutationUnknown)
        XCTAssertEqual(c.operationSupport,"HTTP 503 · DIALOGUE_UNAVAILABLE")
        await c.refresh()
        XCTAssertEqual(c.operationSupport,"HTTP 503 · DIALOGUE_UNAVAILABLE")
        XCTAssertNotNil(c.operationNotice)
        await c.recover(event:"$original")
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,1)
    }
    func testCachedTaskIsDisplayOnlyUntilVerifiedAndClearsOnAccessLoss() async throws {
        taskLog.reset("forbidden")
        var cached: NodeJSON? = try decode(taskPayload())
        let c = TaskStatusController(api: api(), room: "!task:test", source: taskID, cached: cached, didRead: { cached = $0 })
        XCTAssertNotNil(c.snapshot)
        XCTAssertFalse(c.fresh)
        XCTAssertFalse(c.actionable)
        await c.refresh(background: true)
        XCTAssertNil(c.snapshot)
        XCTAssertNil(cached)
        XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }

    func testBackgroundRefreshRetainsSnapshotAndUsesQuietProgress() async throws {
        taskLog.reset(); let c = controller()
        await c.refresh(background: true)
        XCTAssertTrue(c.fresh)
        XCTAssertEqual(c.refreshDelay, .seconds(10))
        c.reading = true
        XCTAssertFalse(c.showsReadProgress)
        XCTAssertNotNil(c.snapshot)
        c.reading = false
        await c.refresh()
        c.reading = true
        XCTAssertTrue(c.showsReadProgress)
        c.reading = false
        c.snapshot = try TaskStatusSnapshot.parse(decode(taskPayload(state: "stopped")), source: taskID)
        XCTAssertEqual(c.refreshDelay, .seconds(60))
        c.fresh = false
        XCTAssertEqual(c.refreshDelay, .seconds(30))
        XCTAssertTrue(taskLog.requests().allSatisfy { $0.httpMethod == "GET" })
    }
    func testResponsiveCardKeepsEnvelopeAndWholeFooterThroughLoadAndRefresh() async throws {
        for (width, typeSize) in [(CGFloat(320), DynamicTypeSize.large), (CGFloat(600), .large), (CGFloat(320), .accessibility2)] {
            taskLog.reset("long-reason")
            let model = HomeModel(userID: "@me:test", deviceID: UUID().uuidString, api: api(), store: CredentialStore(service: UUID().uuidString))
            var footer = CGRect.zero
            let card = LiveTaskStatusCard(model: model, room: "!task:test", source: taskID, canCompose: true)
                .environment(\.scenePhase, .active).environment(\.dynamicTypeSize, typeSize)
                .onPreferenceChange(TaskCardFooterBounds.self) { footer = $0 }
            let host = UIHostingController(rootView: card)
            host.safeAreaRegions = []
            let window = UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: 2000))
            window.rootViewController = host
            let proposal = CGSize(width: width, height: 4000)
            let initial = host.sizeThatFits(in: proposal)
            window.makeKeyAndVisible(); host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(350))
            host.view.layoutIfNeeded()
            let loaded = host.sizeThatFits(in: proposal)
            let loadedTask = try TaskStatusSnapshot.parse(XCTUnwrap(model.cachedTask(room: "!task:test", source: taskID)), source: taskID)
            XCTAssertTrue(loadedTask.canContinue && loadedTask.canStop)
            XCTAssertEqual(initial.height, loaded.height, accuracy: 1)
            XCTAssertEqual(initial.width, loaded.width, accuracy: 1)
            XCTAssertGreaterThan(footer.minY, 0)
            XCTAssertGreaterThanOrEqual(footer.height, 44)
            XCTAssertLessThanOrEqual(footer.maxY, loaded.height)
            if width == 600 {
                let initialFooter = footer
                try await Task.sleep(for: .milliseconds(10400))
                host.view.layoutIfNeeded()
                XCTAssertGreaterThanOrEqual(taskLog.requests().count, 2)
                XCTAssertEqual(host.sizeThatFits(in: proposal).height, initial.height, accuracy: 1)
                XCTAssertEqual(footer, initialFooter)
            }
            func hasNestedScroll(_ view: UIView) -> Bool { view is UIScrollView || view.subviews.contains(where: hasNestedScroll) }
            XCTAssertFalse(hasNestedScroll(host.view))
            XCTAssertTrue(taskLog.requests().allSatisfy { $0.httpMethod == "GET" })
            window.isHidden = true; window.rootViewController = nil
        }
    }

    func testReadOnlyRefreshUsesOriginalTaskAndNeverPosts() async {
        taskLog.reset(); let c = controller(); await c.refresh(); await c.refresh()
        XCTAssertTrue(c.fresh); XCTAssertEqual(c.snapshot?.taskID,taskID)
        XCTAssertTrue(taskLog.requests().allSatisfy { $0.httpMethod == "GET" })
        XCTAssertTrue(taskLog.requests().allSatisfy { URLComponents(url:$0.url!,resolvingAgainstBaseURL:false)?.queryItems?.contains(URLQueryItem(name:"source_turn",value:taskID)) == true })
    }
    func testStopUsesExistingEndpointOnceAndIncludesOrigin() async {
        taskLog.reset(); let c = controller(); await c.refresh(); await c.perform("stop")
        let posts = taskLog.requests().filter { $0.httpMethod == "POST" }
        XCTAssertEqual(posts.count,1)
        XCTAssertEqual(posts.first?.url?.path,"/organizations/api/v1/workspace/channel-ai")
        XCTAssertEqual(posts.first?.value(forHTTPHeaderField:"Origin"),"https://app.guduu.co")
        XCTAssertEqual(taskLog.requests().count,4)
    }
    func testNewerTaskPreventsHistoricalStop() async {
        taskLog.reset("changed"); let c = controller(); await c.refresh(); await c.perform("stop")
        XCTAssertFalse(c.fresh); XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testFailedReadRetainsLastRecordButDisablesActions() async {
        taskLog.reset(); let c = controller(); await c.refresh()
        taskLog.reset("offline"); await c.refresh(); await c.perform("stop")
        XCTAssertNotNil(c.snapshot); XCTAssertFalse(c.actionable)
        XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testRevokedPermissionClearsPrivateSnapshot() async {
        taskLog.reset(); let c = controller(); await c.refresh()
        taskLog.reset("forbidden"); await c.refresh()
        XCTAssertNil(c.snapshot); XCTAssertFalse(c.actionable)
    }
    func testUnknownStopDoesNotReplayOnRefreshOrSecondTap() async {
        taskLog.reset("unknown"); let c = controller(); await c.refresh(); await c.perform("stop")
        XCTAssertTrue(c.mutationUnknown)
        await c.refresh(); await c.perform("stop")
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,1)
        XCTAssertFalse(c.actionable)
    }
    func testReadOnlyUserCannotStop() async {
        taskLog.reset("viewer"); let c = controller(); await c.refresh(); await c.perform("stop")
        XCTAssertFalse(c.actionable); XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testRejectsMismatchedTaskAndUnknownState() throws {
        XCTAssertThrowsError(try TaskStatusSnapshot.parse(decode(taskPayload(identity:taskOther)),source:taskID))
        XCTAssertThrowsError(try TaskStatusSnapshot.parse(decode(taskPayload(state:"success-ish")),source:taskID))
    }
    func testSemanticFollowupReadsItsOriginalExecution() throws {
        var raw = try decode(taskPayload()).dictionary
        raw["turns"] = .array([.object(["id":.string(taskOther),"semantic_target":.string(taskID)])])
        XCTAssertEqual(try TaskStatusSnapshot.parse(.object(raw),source:taskOther).taskID,taskID)
    }
    func testObservationCannotReferToAnotherTask() throws {
        var raw = try decode(taskPayload()).dictionary
        var execution = raw["execution"]!.dictionary
        execution["observation"] = .object(["version":.number(1),"task":.string(taskOther),"revision":.string(taskRevision),"code":.string("running"),"sequence":.number(1),"events":.array([])])
        raw["execution"] = .object(execution)
        XCTAssertThrowsError(try TaskStatusSnapshot.parse(.object(raw),source:taskID))
    }
    func testExpiredBudgetCannotBeConfirmed() async {
        taskLog.reset("expired-budget"); let c = controller(); await c.refresh(); await c.perform("agent_budget_confirm")
        XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testBudgetUsesExistingConfirmAndDoesNotRepeatOnRead() async {
        taskLog.reset("budget"); let c = controller(); await c.refresh()
        XCTAssertTrue(c.snapshot?.validQuote == true)
        await c.perform("agent_budget_confirm"); await c.refresh()
        XCTAssertEqual(taskLog.requests().filter { $0.httpMethod == "POST" }.count,1)
    }
    func testWrongBudgetProtocolCannotPost() async {
        taskLog.reset("budget"); let c = controller(); await c.refresh(); await c.perform("task_budget_confirm")
        XCTAssertFalse(taskLog.requests().contains { $0.httpMethod == "POST" })
    }
    func testCancelledViewCannotLeaveActionsEnabled() async {
        taskLog.reset(); let c = controller(); await c.refresh(); c.invalidate()
        XCTAssertFalse(c.actionable)
    }
}

final class TaskUsageSnapshotTests: XCTestCase {
    func payload(_ patch: [String:Any] = [:]) throws -> NodeJSON {
        var value: [String:Any] = ["version":1,"scope":"plan_and_execution","coverage":"recorded_task_receipts_only","historical_gap":false,"complete":true,"known_input_tokens":20,"known_output_tokens":10,"known_total_tokens":30,"known_cached_input_tokens":5,"legacy_total_tokens":0,"reported_receipts":2,"unknown_receipts":0]
        value.merge(patch) { _,new in new }
        return try JSONDecoder().decode(NodeJSON.self,from:JSONSerialization.data(withJSONObject:value))
    }
    func testActualTokensAndUnknownRemainDistinct() throws {
        XCTAssertEqual(TaskUsageSnapshot.parse(try payload())?.total,30)
        let unknown = TaskUsageSnapshot.parse(try payload(["complete":false,"unknown_receipts":1]))
        XCTAssertEqual(unknown?.total,30); XCTAssertEqual(unknown?.unknown,1); XCTAssertEqual(unknown?.complete,false)
        XCTAssertNil(TaskUsageSnapshot.parse(.null))
    }
    func testMalformedOrContradictoryUsageIsNotDisplayedAsVerified() throws {
        for patch: [String:Any] in [["known_total_tokens":31],["known_input_tokens":-1],["known_cached_input_tokens":21],["unknown_receipts":1],["known_output_tokens":true],["unknown_receipts":1.5]] {
            XCTAssertNil(TaskUsageSnapshot.parse(try payload(patch)))
        }
    }
    func testLegacyTotalHasVisibleCoverageGap() throws {
        let value = TaskUsageSnapshot.parse(try payload(["complete":false,"historical_gap":true,"legacy_total_tokens":100,"known_total_tokens":130]))
        XCTAssertEqual(value?.legacy,100); XCTAssertEqual(value?.total,130); XCTAssertEqual(value?.historicalGap,true)
    }
}

final class ConversationProgressTests: XCTestCase {
    private func turn(_ id: String, source: String, state: String, status: String = "succeeded",
                      service: String = "gmail", thread: String = "chat") -> NodeJSON {
        .object(["id": .string(id), "status": .string(status), "connection_task": .object([
            "goal": .string("shared"), "service": .string(service), "state": .string(state),
            "source_turn": .string(source), "thread": .string(thread)
        ])])
    }

    func testRepeatedChecksShowOneConnectorLoaderAndNoGenericLoader() {
        for service in ["gmail", "dropbox", "notion", "slack", "youtube", "x", "drive", "calendar", "future"] {
            for state in ["reading", "awaiting_summary", "summarizing"] {
                let turns = ["first", "second", "latest"].map {
                    turn($0, source: "latest", state: state,
                         status: $0 == "latest" ? "pending" : "succeeded", service: service)
                }
                let progress = ConversationProgress(turns: turns, thread: "chat")
                XCTAssertEqual(turns.filter { progress.task(for: $0) != .null }.map(\.turnID), ["latest"])
                XCTAssertFalse(turns.contains { progress.showsGenericLoader(for: $0) })
            }
        }
    }

    func testHistoricalMessagesNeverBorrowActionsOrSummaries() {
        for state in ["completed", "failed", "waiting_authorization", "summary_unconfirmed"] {
            let old = turn("old", source: "new", state: state)
            let current = turn("new", source: "new", state: state)
            let progress = ConversationProgress(turns: [old, current], thread: "chat")
            XCTAssertEqual(progress.task(for: old), .null)
            XCTAssertEqual(progress.task(for: current), current["connection_task"])
            XCTAssertNil(progress.activeTurn)
        }
    }

    func testOlderActiveTaskStaysQuietAfterAnotherMessageFinishes() {
        let old = turn("first", source: "first", state: "reading")
        let newest = turn("last", source: "last", state: "completed")
        let progress = ConversationProgress(turns: [old, newest], thread: "chat")
        XCTAssertNil(progress.activeTurn)
        XCTAssertEqual(progress.task(for: old), .null)
        XCTAssertEqual(progress.task(for: newest), newest["connection_task"])
    }

    func testRetryAndOrdinaryMessageDoNotCompeteForProgress() {
        let retry = turn("retry", source: "retry", state: "reading")
        let pending = turn("last", source: "last", state: "reading", status: "pending", thread: "other")
        let progress = ConversationProgress(turns: [retry, pending], thread: "chat")
        XCTAssertEqual(progress.task(for: retry), .null)
        XCTAssertEqual(progress.task(for: pending), .null)
        XCTAssertTrue(progress.showsGenericLoader(for: pending))
        let alone = ConversationProgress(turns: [retry], thread: "chat")
        XCTAssertEqual(alone.activeTurn, "retry")
        XCTAssertEqual(alone.task(for: retry), retry["connection_task"])
    }
}
