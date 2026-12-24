// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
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
        await monitor.check()
        XCTAssertEqual(monitor.phase, .offline)
    }

    func testPreviewNeverProbesOrInventsAConnection() async {
        let monitor = ServiceConnection(preview: true, api: AuthAPI(protocolClasses: [SessionProtocol.self]))
        await monitor.check()
        XCTAssertEqual(monitor.phase, .unchecked)
    }

    func testColdStartOutageShowsRecoveryInsteadOfLoginAndCanRestore() async throws {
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
