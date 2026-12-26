// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import os
@testable import GuDuu

class SessionProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let path = request.url!.path
        let body: String
        if path.contains("auth_metadata") {
            body = #"{"issuer":"https://app.guduu.co/auth/","authorization_endpoint":"https://app.guduu.co/auth/authorize","token_endpoint":"https://app.guduu.co/auth/oauth2/token","registration_endpoint":"https://app.guduu.co/auth/oauth2/registration","revocation_endpoint":"https://app.guduu.co/auth/oauth2/revoke","code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"]}"#
        } else if path.contains("token") {
            body = #"{"access_token":"rotated-test-access","refresh_token":"rotated-test-refresh","expires_in":3600,"token_type":"Bearer"}"#
        } else {
            body = #"{"user_id":"@fixture:example.test","device_id":"TESTDEVICE","is_guest":false}"#
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class EarlyExpiryProtocol: SessionProtocol, @unchecked Sendable {
    override func startLoading() {
        if request.url!.path.hasSuffix("/whoami") && request.value(forHTTPHeaderField: "Authorization") == "Bearer test-access" {
            client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(#"{"errcode":"M_UNKNOWN_TOKEN"}"#.utf8))
            client?.urlProtocolDidFinishLoading(self)
        } else { super.startLoading() }
    }
}

@MainActor
final class SessionLifecycleTests: XCTestCase {
    private func fixture(expires: Date = Date().addingTimeInterval(3600), user: String = "@fixture:example.test") -> AuthSession {
        AuthSession(clientID: "test-public-client", issuer: AuthConfiguration.production.issuer,
            userID: user, deviceID: "TESTDEVICE", accessToken: "test-access",
            refreshToken: "test-refresh", expiresAt: expires)
    }

    private func isolatedStore() -> CredentialStore {
        CredentialStore(service: "co.guduu.mobile.tests." + UUID().uuidString)
    }

    func testKeychainRoundTripAndDeletion() throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        XCTAssertEqual(try store.load(AuthSession.self, account: "session")?.accessToken, "test-access")
        try store.remove(account: "session")
        XCTAssertNil(try store.load(AuthSession.self, account: "session"))
    }

    func testExpiredSessionRotatesAndPersistsRefreshToken() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(expires: Date().addingTimeInterval(-1)), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [SessionProtocol.self]), store: store)
        await model.restore()
        XCTAssertEqual(model.account?.userID, "@fixture:example.test")
        XCTAssertEqual(model.account?.accessToken, "rotated-test-access")
        XCTAssertEqual(model.restoreStage, 3, "Ready only after authoritative identity validation")
        XCTAssertEqual(try store.load(AuthSession.self, account: "session")?.refreshToken, "rotated-test-refresh")
    }

    func testEarlyAccessExpiryUsesRefreshInsteadOfDeletingLogin() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [EarlyExpiryProtocol.self]), store: store)
        await model.restore()
        XCTAssertEqual(model.account?.accessToken, "rotated-test-access")
        XCTAssertEqual(try store.load(AuthSession.self, account: "session")?.refreshToken, "rotated-test-refresh")
        XCTAssertFalse(model.recoveryRequired)
    }

    func testRevocationRemovesStoredSession() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [RevokedProtocol.self]), store: store)
        await model.restore()
        XCTAssertNil(model.account)
        XCTAssertFalse(model.recoveryRequired)
        XCTAssertNil(try store.load(AuthSession.self, account: "session"))
    }

    func testNodeOutagePreservesCredentialsBehindRecoveryScreen() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [NodeDeniedProtocol.self]), store: store)
        await model.restore()
        XCTAssertNil(model.account)
        XCTAssertTrue(model.recoveryRequired)
        XCTAssertEqual(model.restoreStage, 2, "A failed verification must not show session ready")
        XCTAssertNotNil(try store.load(AuthSession.self, account: "session"))
    }

    func testAccountMismatchNeverExposesRestoredIdentity() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(user: "@different:example.test"), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [SessionProtocol.self]), store: store)
        await model.restore()
        XCTAssertNil(model.account)
        XCTAssertEqual(model.restoreStage, 2, "Account mismatch must never complete verification")
        XCTAssertNil(try store.load(AuthSession.self, account: "session"))
    }

    func testEmptyStoreReturnsToLoginWithoutClaimingVerifiedSession() async {
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [SessionProtocol.self]), store: isolatedStore())
        await model.restore()
        XCTAssertEqual(model.restoreStage, 0)
        XCTAssertNil(model.account)
        XCTAssertFalse(model.isRestoring)
        XCTAssertFalse(model.recoveryRequired)
    }

    func testLogoutClearsLocalCredentialsEvenWhenRevocationUnavailable() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [NodeDeniedProtocol.self]), store: store)
        await model.logout()
        XCTAssertNil(model.account)
        XCTAssertNil(try store.load(AuthSession.self, account: "session"))
        XCTAssertEqual(model.noticeKey, "auth.localSignOutOnly")
    }

    func testLogoutCompletesWhenPushUnsubscribeCannotReachServer() async throws {
        let store = isolatedStore()
        defer { try? store.remove(account: "session") }
        try store.save(fixture(), account: "session")
        // A home whose credential lookup fails, as in the recovery-required state.
        let homeAPI = HomeAPI(protocolClasses: [NodeDeniedProtocol.self],
                              credentials: { throw AuthFailure.invalidSession },
                              stillCurrent: { _ in true })
        let home = HomeModel(userID: "@fixture:example.test", deviceID: "TESTDEVICE", api: homeAPI,
                             store: CredentialStore(service: "co.guduu.mobile.tests." + UUID().uuidString))
        await PhoneNotifications.shared.attach(home)
        let owner = PhoneNotifications.ownerTag("@fixture:example.test", origin: homeAPI.configuration.origin)
        let key = "guduu.push.token." + PhoneNotifications.appID + "." + owner
        UserDefaults.standard.set(String(repeating: "a", count: 64), forKey: key)
        defer { UserDefaults.standard.removeObject(forKey: key); PhoneNotifications.shared.detach(home) }

        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [NodeDeniedProtocol.self]), store: store)
        await model.logout()
        XCTAssertNil(model.account)
        XCTAssertNil(try store.load(AuthSession.self, account: "session"), "An unreachable push service must not keep the account on the device")
        XCTAssertNotEqual(model.errorKey, "auth.error.network")
    }
}

final class ToggleOutageProtocol: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var outage = false
    static func setOutage(_ value: Bool) { lock.lock(); outage = value; lock.unlock() }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Self.lock.lock(); let unavailable = Self.outage; Self.lock.unlock()
        let response = HTTPURLResponse(url: request.url!, statusCode: unavailable ? 503 : 200, httpVersion: nil, headerFields: nil)!
        let body = unavailable ? #"{"error":"unavailable"}"# : #"{"user_id":"@fixture:example.test","device_id":"TESTDEVICE","is_guest":false}"#
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

extension SessionLifecycleTests {
    func testServiceConnectionRequiresValidatedServerResponse() async {
        let monitor = ServiceConnection(api: AuthAPI(protocolClasses: [SessionProtocol.self]))
        XCTAssertEqual(monitor.phase, .unchecked)
        await monitor.check()
        XCTAssertEqual(monitor.phase, .connected)
        monitor.failed()
        XCTAssertEqual(monitor.phase, .offline)
        await monitor.check()
        XCTAssertEqual(monitor.phase, .connected)
    }

    func testServiceFailureCannotReportConnected() async {
        let monitor = ServiceConnection(api: AuthAPI(protocolClasses: [NodeDeniedProtocol.self]))
        monitor.retryDelay = .milliseconds(1)
        await monitor.check()
        XCTAssertEqual(monitor.phase, .offline)
    }

    func testOneDroppedAnswerDoesNotLookOffline() async {
        OneDropProtocol.dropped.withLock { $0 = false }
        let monitor = ServiceConnection(api: AuthAPI(protocolClasses: [OneDropProtocol.self]))
        monitor.retryDelay = .milliseconds(1)
        monitor.phase = .connected
        await monitor.check()
        XCTAssertTrue(OneDropProtocol.dropped.withLock { $0 })
        XCTAssertEqual(monitor.phase, .connected)
    }

    func testPreviewNeverProbesOrInventsAConnection() async {
        let monitor = ServiceConnection(preview: true, api: AuthAPI(protocolClasses: [SessionProtocol.self]))
        await monitor.check()
        XCTAssertEqual(monitor.phase, .unchecked)
    }

    func testColdStartOutageKeepsTheSignInAndCanRestore() async throws {
        let store = isolatedStore()
        ToggleOutageProtocol.setOutage(true)
        defer { try? store.remove(account: "session"); ToggleOutageProtocol.setOutage(false) }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [ToggleOutageProtocol.self]), store: store)
        await model.restore()
        XCTAssertTrue(model.shouldShowSessionRecovery)
        XCTAssertNotNil(try store.load(AuthSession.self, account: "session"))
        ToggleOutageProtocol.setOutage(false)
        await model.restore()
        XCTAssertFalse(model.shouldShowSessionRecovery)
        XCTAssertEqual(model.account?.userID, "@fixture:example.test")
    }

    /// A removed own server must name itself and suggest another one; GuDuu's service only waits.
    @MainActor func testRecoveryOnTheSignInPageNamesTheServer() {
        let own = SignInRecovery(server: "192.168.1.20", errorKey: "auth.error.network", busy: false) {}
        XCTAssertEqual(own.title("zh-Hant"), "連不上 192.168.1.20")
        XCTAssertTrue(own.detail("zh-Hant").contains("切換"))
        let official = SignInRecovery(server: nil, errorKey: "auth.error.server", busy: false) {}
        XCTAssertEqual(official.title("en"), "Can’t reach GuDuu")
        XCTAssertFalse(official.detail("en").contains("removed"))
        XCTAssertEqual(SignInRecovery(server: nil, errorKey: nil, busy: true) {}.title("en"), "Still connecting to GuDuu")
    }

    func testNewMessagesStartAfterWhatWasAlreadyLast() {
        let seen = ConversationArrivals(destination: "ai:a", ids: ["1", "2"])
        XCTAssertEqual(ConversationArrivals(destination: "ai:a", ids: ["1", "2", "3", "4"]).firstNew(since: seen), "3")
        XCTAssertNil(ConversationArrivals(destination: "ai:a", ids: ["0", "1", "2"]).firstNew(since: seen), "Older history is not new")
        XCTAssertNil(ConversationArrivals(destination: "ai:b", ids: ["1", "2", "3"]).firstNew(since: seen), "Another conversation")
        XCTAssertNil(seen.firstNew(since: ConversationArrivals(destination: "ai:a", ids: [])), "The first load is not new")
    }

    @MainActor func testTheEndOfAConversationCountsTheHeader() {
        // Measured at the very bottom on an iPhone with the header and composer in place.
        XCTAssertTrue(ConversationScrollTracking.reachesEnd(offset: 3548, container: 564, top: 144, content: 4272))
        XCTAssertFalse(ConversationScrollTracking.reachesEnd(offset: 3300, container: 564, top: 144, content: 4272))
    }

    @MainActor func testOnboardingFitsShortWindowsAndKeepsItsButtonOffTheEdge() {
        XCTAssertEqual(OnboardingMetrics.scale(CGSize(width: 402, height: 700)), 1)
        XCTAssertEqual(OnboardingMetrics.scale(CGSize(width: 1330, height: 900)), 1.3)
        XCTAssertEqual(OnboardingMetrics.scale(CGSize(width: 800, height: 480)), 0.8, accuracy: 0.001)
        XCTAssertEqual(OnboardingMetrics.bottomMargin(width: 1330, safeArea: 0), 44)
        XCTAssertEqual(OnboardingMetrics.bottomMargin(width: 402, safeArea: 34), 0)
        // The Back button is 36 pt tall in a 28 pt row, so a sheet without a safe area needs room above it.
        XCTAssertEqual(OnboardingMetrics.topMargin(safeArea: 0), 16)
        XCTAssertEqual(OnboardingMetrics.topMargin(safeArea: 59), 0)
    }

    @MainActor func testReplyStepsFollowReportedWork() throws {
        func turn(_ json: String) throws -> NodeJSON { try JSONDecoder().decode(NodeJSON.self, from: Data(json.utf8)) }
        XCTAssertEqual(ReplyStep(turn: try turn(#"{"status":"pending"}"#)), .thinking)
        XCTAssertEqual(ReplyStep(turn: try turn(#"{"attachments":[{"id":"a"}]}"#)), .files(1))
        let making = ReplyStep(turn: try turn(#"{"generation_progress":{"phase":"generating","completed":1,"total":4}}"#))
        XCTAssertEqual(making.label("en"), "Writing the file, part 2 of 4")
        XCTAssertEqual(ReplyStep.making(done: 4, total: 4).label("en"), "Writing the file, part 4 of 4")

        let log = ReplyProgressLog(), start = Date(timeIntervalSince1970: 1000)
        log.note(.sending, for: "sent", at: start)
        log.note(.making(done: 0, total: 4), for: "sent", at: start.addingTimeInterval(3))
        log.note(.making(done: 1, total: 4), for: "sent", at: start.addingTimeInterval(9))
        XCTAssertEqual(log.entries["sent"]?.count, 2, "A new count is the same step")
        XCTAssertEqual(log.entries["sent"]?.last?.started, start.addingTimeInterval(3))
        XCTAssertEqual(log.start("sent"), start)
        log.note(.thinking, for: "elsewhere", at: start)
        XCTAssertNil(log.start("elsewhere"), "No time for a message sent from another device")
        XCTAssertEqual(ReplyProgressLog.duration(217, language: "zh-Hant"), "3 分 37 秒")
        XCTAssertEqual(ReplyProgressLog.duration(9, language: "en"), "9 s")
    }

    func testTransientOutagePreservesAlreadyVerifiedHomeSession() async throws {
        let store = isolatedStore()
        ToggleOutageProtocol.setOutage(false)
        defer { try? store.remove(account: "session"); ToggleOutageProtocol.setOutage(false) }
        try store.save(fixture(), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [ToggleOutageProtocol.self]), store: store)
        await model.restore()
        XCTAssertNotNil(model.account)
        ToggleOutageProtocol.setOutage(true)
        await model.restore()
        XCTAssertEqual(model.account?.userID, "@fixture:example.test", "Keep the existing home instead of unmounting its draft")
        XCTAssertTrue(model.recoveryRequired)
        XCTAssertEqual(model.restoreStage, 2)
        XCTAssertNotNil(try store.load(AuthSession.self, account: "session"))
        ToggleOutageProtocol.setOutage(false)
        await model.restore()
        XCTAssertFalse(model.recoveryRequired)
        XCTAssertEqual(model.restoreStage, 3)
    }
}

private final class DelayedConnectionProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.3) { [self] in
            let response = HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data("{}".utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }
    override func stopLoading() {}
}
extension SessionLifecycleTests {
    func testBackgroundProbeKeepsVerifiedColorUntilFailure() async throws {
        let monitor = ServiceConnection(api: AuthAPI(protocolClasses: [DelayedConnectionProtocol.self]))
        monitor.retryDelay = .milliseconds(1)
        monitor.phase = .connected
        let pending = Task { await monitor.check() }
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(monitor.phase, .connected, "A pending health probe must not look like a disconnect")
        await pending.value
        XCTAssertEqual(monitor.phase, .offline, "An actual failed response must still turn the indicator offline")
    }
}

final class RefreshScheduleTests: XCTestCase {
    func testShortLivedTokensDoNotRefreshEveryFiveSeconds() {
        XCTAssertEqual(AuthenticationModel.refreshDelay(remaining: 3600), 3540)
        XCTAssertEqual(AuthenticationModel.refreshDelay(remaining: 65), 48.75, accuracy: 0.01)
        XCTAssertEqual(AuthenticationModel.refreshDelay(remaining: 4), 5)
        XCTAssertEqual(AuthenticationModel.refreshDelay(remaining: -10), 5)
    }
}

/// Refresh endpoint that can be switched between success, a network outage and a revoked grant.
final class RefreshOutageProtocol: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var mode = "ok"
    nonisolated(unsafe) private static var lifetime: Double = 30
    nonisolated(unsafe) private static var tokenCalls = 0
    static func reset(lifetime value: Double = 30) { lock.lock(); mode = "ok"; lifetime = value; tokenCalls = 0; lock.unlock() }
    static func setMode(_ value: String) { lock.lock(); mode = value; lock.unlock() }
    static var tokenRequests: Int { lock.lock(); defer { lock.unlock() }; return tokenCalls }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let path = request.url!.path
        Self.lock.lock(); let mode = Self.mode; let lifetime = Self.lifetime
        if !path.contains("auth_metadata") && path.contains("token") { Self.tokenCalls += 1 }
        Self.lock.unlock()
        var status = 200
        let body: String
        if path.contains("auth_metadata") {
            body = #"{"issuer":"https://app.guduu.co/auth/","authorization_endpoint":"https://app.guduu.co/auth/authorize","token_endpoint":"https://app.guduu.co/auth/oauth2/token","registration_endpoint":"https://app.guduu.co/auth/oauth2/registration","revocation_endpoint":"https://app.guduu.co/auth/oauth2/revoke","code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"]}"#
        } else if path.contains("token") {
            if mode == "outage" { client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet)); return }
            if mode == "revoked" { status = 400; body = #"{"error":"invalid_grant"}"# }
            else { body = #"{"access_token":"short-access","refresh_token":"short-refresh","expires_in":\#(lifetime),"token_type":"Bearer"}"# }
        } else {
            body = #"{"user_id":"@fixture:example.test","device_id":"TESTDEVICE","is_guest":false}"#
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

extension SessionLifecycleTests {
    /// Signed in with a short-lived token, then a background refresh fails during an outage.
    private func modelAfterFailedRefresh(lifetime: Double = 30) async throws -> (AuthenticationModel, CredentialStore) {
        let store = isolatedStore()
        RefreshOutageProtocol.reset(lifetime: lifetime)
        try store.save(fixture(expires: Date().addingTimeInterval(-1)), account: "session")
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [RefreshOutageProtocol.self]), store: store)
        await model.restore()
        XCTAssertEqual(model.account?.accessToken, "short-access")
        RefreshOutageProtocol.setMode("outage")
        await model.restore() // What the background refresh timer runs.
        XCTAssertNotNil(model.account, "An outage keeps the signed-in account")
        XCTAssertTrue(model.recoveryRequired)
        XCTAssertEqual(model.refreshFailures, 1)
        XCTAssertTrue(model.refreshBackingOff)
        return (model, store)
    }

    func testFailedBackgroundRefreshDoesNotPoisonRequestsWithValidToken() async throws {
        let (model, store) = try await modelAfterFailedRefresh()
        defer { try? store.remove(account: "session") }
        let calls = RefreshOutageProtocol.tokenRequests
        for _ in 0..<3 {
            let session = try await model.currentSession(expectedUser: "@fixture:example.test")
            XCTAssertEqual(session.accessToken, "short-access", "A still-valid token keeps working after a failed refresh")
        }
        XCTAssertEqual(RefreshOutageProtocol.tokenRequests, calls, "Requests do not each start a refresh while it backs off")
        do { _ = try await model.currentSession(expectedUser: "@other:example.test"); XCTFail("Another account must never get this session") }
        catch { XCTAssertEqual(error as? AuthFailure, .invalidSession) }
    }

    func testUserRetryRecoversAfterFailedRefresh() async throws {
        let (model, store) = try await modelAfterFailedRefresh()
        defer { try? store.remove(account: "session") }
        RefreshOutageProtocol.setMode("ok")
        await model.retrySessionRefresh()
        XCTAssertFalse(model.recoveryRequired)
        XCTAssertEqual(model.refreshFailures, 0)
        XCTAssertFalse(model.refreshBackingOff)
        XCTAssertEqual(model.account?.userID, "@fixture:example.test")
        XCTAssertEqual(try store.load(AuthSession.self, account: "session")?.refreshToken, "short-refresh")
    }

    func testExpiredTokenDuringOutageIsTransientButRevokedSessionReturnsToSignIn() async throws {
        let (model, store) = try await modelAfterFailedRefresh(lifetime: 0.2)
        defer { try? store.remove(account: "session") }
        try await Task.sleep(for: .milliseconds(300))
        do { _ = try await model.currentSession(expectedUser: "@fixture:example.test"); XCTFail("An expired token is never sent") }
        catch { XCTAssertEqual(error as? AuthFailure, .network, "A retryable outage, not a lost account") }
        XCTAssertNotNil(model.account)
        XCTAssertNotNil(try store.load(AuthSession.self, account: "session"))
        RefreshOutageProtocol.setMode("revoked")
        await model.retrySessionRefresh()
        XCTAssertNil(model.account, "An expired or revoked session still leads to sign-in")
        XCTAssertFalse(model.recoveryRequired)
        XCTAssertFalse(model.shouldShowSessionRecovery)
        XCTAssertNil(try store.load(AuthSession.self, account: "session"))
    }
}

extension RefreshScheduleTests {
    func testFailedRefreshRetryBackoffIsBounded() {
        XCTAssertEqual([1, 2, 3, 4, 5, 6, 50].map(AuthenticationModel.refreshRetryDelay(failures:)), [5, 10, 20, 40, 60, 60, 60])
        XCTAssertEqual(AuthenticationModel.refreshRetryDelay(failures: 0), 5)
    }
}

/// Fails the first request, then answers like a healthy server.
final class OneDropProtocol: URLProtocol, @unchecked Sendable {
    static let dropped = OSAllocatedUnfairLock(initialState: false)
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        if !Self.dropped.withLock({ old in defer { old = true }; return old }) {
            client?.urlProtocol(self, didFailWithError: URLError(.timedOut)); return
        }
        let body = #"{"issuer":"https://app.guduu.co/auth/","authorization_endpoint":"https://app.guduu.co/auth/authorize","token_endpoint":"https://app.guduu.co/auth/oauth2/token","registration_endpoint":"https://app.guduu.co/auth/oauth2/registration","revocation_endpoint":"https://app.guduu.co/auth/oauth2/revoke","code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"]}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}
