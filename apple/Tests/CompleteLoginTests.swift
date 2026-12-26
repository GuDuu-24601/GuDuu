// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

private final class LoginFixtureState: @unchecked Sendable {
    let lock = NSLock()
    var state = ""
    var device = ""
    var consentCount = 0
}
private let completeLoginState = LoginFixtureState()
final class CompleteLoginProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        completeLoginState.lock.lock()
        defer { completeLoginState.lock.unlock() }
        let url = request.url!
        var status = 200
        var headers = ["Content-Type":"application/json"]
        var body = "{}"
        switch url.path {
        case "/_matrix/client/v1/auth_metadata":
            body = #"{"issuer":"https://app.guduu.co/auth/","authorization_endpoint":"https://app.guduu.co/auth/authorize","token_endpoint":"https://app.guduu.co/auth/oauth2/token","registration_endpoint":"https://app.guduu.co/auth/oauth2/registration","revocation_endpoint":"https://app.guduu.co/auth/oauth2/revoke","code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"]}"#
        case "/auth/authorize":
            let items = URLComponents(url:url,resolvingAgainstBaseURL:false)!.queryItems!
            completeLoginState.state = items.first { $0.name == "state" }!.value!
            completeLoginState.device = items.first { $0.name == "scope" }!.value!.components(separatedBy:"urn:matrix:org.matrix.msc2967.client:device:").last!
            headers["Set-Cookie"] = "fixture=attempt; Path=/; Secure"
            body = #"<form method=post action='/identity/login'><input type=hidden name=csrf value=fixture><input name=email><button>Continue</button></form>"#
        case "/identity/login":
            body = #"<form method=post action='/login/verify'><input type=hidden name=csrf value=fixture><input name=code required><button>Verify</button></form>"#
        case "/login/verify":
            status = 303; headers["Location"] = "/auth/consent/fixture"
        case "/auth/consent/fixture":
            if request.httpMethod == "POST" {
                completeLoginState.consentCount += 1
                status = 302
                headers["Location"] = "co.guduu.mobile:/oauth/callback?code=fixture&state=" + completeLoginState.state + "#"
            } else {
                body = #"<main><header class=page-heading><h1>Continue to GuDuu iOS</h1></header><p>Read and send messages</p><form method=post><input type=hidden name=csrf value=fixture><button>Continue</button></form></main>"#
            }
        case "/auth/oauth2/token":
            body = #"{"access_token":"fixture","token_type":"Bearer","expires_in":3600,"refresh_token":"fixture-refresh"}"#
        case "/_matrix/client/v3/account/whoami":
            body = "{\"user_id\":\"@fixture:example.test\",\"device_id\":\"" + completeLoginState.device + "\"}"
        default: status = 404
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:url,statusCode:status,httpVersion:nil,headerFields:headers)!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

/// A reinstalled server: its sign-in page refuses the client this device registered before.
final class ForgottenClientProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let url = request.url!
        var status = 200, body = "{}", type = "application/json"
        switch url.path {
        case "/_matrix/client/v1/auth_metadata":
            body = #"{"issuer":"https://app.guduu.co/auth/","authorization_endpoint":"https://app.guduu.co/auth/authorize","token_endpoint":"https://app.guduu.co/auth/oauth2/token","registration_endpoint":"https://app.guduu.co/auth/oauth2/registration","revocation_endpoint":"https://app.guduu.co/auth/oauth2/revoke","code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"]}"#
        case "/auth/authorize":
            status = 400; type = "text/html"; body = "<main><h1>Could not find client</h1></main>"
        default: status = 404
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:url,statusCode:status,httpVersion:nil,headerFields:["Content-Type":type])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

@MainActor final class CompleteLoginTests: XCTestCase {
    func testARefusedSignInPageForgetsTheSavedClient() async throws {
        let store = CredentialStore(service:"co.guduu.complete-login.tests." + UUID().uuidString)
        defer { try? store.remove(account:"client"); try? store.remove(account:"session") }
        try store.save(ClientRegistration(clientID:"from-the-old-install",issuer:AuthConfiguration.production.issuer,callback:AuthConfiguration.production.callback),account:"client")
        let flow = NativeEmailAuthentication(protocolClasses:[ForgottenClientProtocol.self])
        let model = AuthenticationModel(api:AuthAPI(protocolClasses:[ForgottenClientProtocol.self]),store:store,nativeEmail:flow)
        do { try await model.login(identifier:"fixture@example.test"); XCTFail("The refused page must not sign in") } catch {}
        XCTAssertNil(model.account)
        XCTAssertEqual(model.loginFailureStage, "authorization")
        XCTAssertNil(try store.load(ClientRegistration.self,account:"client"), "Starting again registers a new client")
    }

    func testEmailConsentTokenAndIdentityExposeHomeOnlyAfterConsent() async throws {
        let store = CredentialStore(service:"co.guduu.complete-login.tests." + UUID().uuidString)
        defer { try? store.remove(account:"client"); try? store.remove(account:"session") }
        try store.save(ClientRegistration(clientID:"fixture",issuer:AuthConfiguration.production.issuer,callback:AuthConfiguration.production.callback),account:"client")
        let flow = NativeEmailAuthentication(protocolClasses:[CompleteLoginProtocol.self])
        let model = AuthenticationModel(api:AuthAPI(protocolClasses:[CompleteLoginProtocol.self]),store:store,nativeEmail:flow)
        let login = Task { try await model.login(identifier:"fixture@example.test") }
        for _ in 0..<200 { if flow.page?.step == .emailCode && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        XCTAssertNil(model.account)
        let verify = try XCTUnwrap(flow.page?.actions.first)
        await flow.submit(verify,values:["code":"123456"])
        XCTAssertEqual(flow.page?.step,.consent)
        XCTAssertNil(model.account,"Email verification alone does not grant application access")
        let consent = try XCTUnwrap(flow.page?.actions.first)
        await flow.submit(consent,values:[:])
        try await login.value
        XCTAssertEqual(model.account?.userID,"@fixture:example.test")
        XCTAssertFalse(flow.active)
        XCTAssertFalse(model.isBusy)
        XCTAssertFalse(model.isCompletingSignIn)
        XCTAssertNil(model.errorKey)
        XCTAssertEqual(try store.load(AuthSession.self,account:"session")?.userID,model.account?.userID)
    }
}
