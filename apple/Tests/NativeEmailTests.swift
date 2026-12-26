// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import os
import XCTest
import UIKit
@testable import GuDuu

private let entryHTML = #"<h2>Sign in</h2><form method="post" action="/identity/login"><input type="hidden" name="csrf" value="fixture-csrf"><input name="email" type="text"><button>Continue</button></form>"#
private let verifyHTML = #"<h2>Verify email</h2><p class="auth-description">Check your email</p><form method="post" action="/login/verify"><input type="hidden" name="csrf" value="fixture-csrf"><input type="hidden" name="flow" value="fixture-flow"><input name="code" type="text" required><button>Verify</button></form><form method="post" action="/login/resend"><input type="hidden" name="csrf" value="fixture-csrf"><button>Resend</button></form>"#

private final class EmailRequestLog: @unchecked Sendable {
    private let lock = NSLock()
    private var values: [(String,String)] = []
    private var urls: [URL] = []
    func add(_ request:URLRequest) { lock.lock(); defer { lock.unlock() }; values.append((request.httpMethod ?? "GET",request.url!.path)); urls.append(request.url!) }
    func reset() { lock.lock(); defer { lock.unlock() }; values = []; urls = [] }
    func authorizationStates() -> [String] { lock.lock(); defer { lock.unlock() }; return urls.filter { $0.path == "/auth/authorize" }.compactMap { URLComponents(url: $0, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "state" }?.value } }
    func snapshot() -> [(String,String)] { lock.lock(); defer { lock.unlock() }; return values }
}
private let emailRequests = EmailRequestLog()

final class EmailFlowProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        emailRequests.add(request)
        let url = request.url!
        var status = 200
        var headers = ["Content-Type": "text/html"]
        var body = entryHTML
        if url.path == "/auth/authorize" {
            let hint = URLComponents(url:url,resolvingAgainstBaseURL:false)?.queryItems?.first { $0.name == "login_hint" }?.value
            headers["Set-Cookie"] = "fixture=\(hint == nil ? "session" : "wrong-account-hint"); Path=/; Secure; HttpOnly"
        } else if url.path == "/identity/login" || url.path == "/login/resend" {
            // The first-party cookie must survive the isolated native transport.
            if ["fixture=session", "fixture=wrong-account-hint"].contains(request.value(forHTTPHeaderField: "Cookie") ?? "") { body = verifyHTML }
            else { status = 403; body = "cookie missing" }
        } else if url.path == "/login/verify" {
            // Identity's verified permanent address cannot equal an email/numeric hint.
            if request.value(forHTTPHeaderField:"Cookie") == "fixture=wrong-account-hint" { body = entryHTML }
            else {
                status = 302
                headers["Location"] = "co.guduu.mobile:/oauth/callback?code=fixture-code&state=fixture-state"
            }
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

private class GoogleFlowProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        emailRequests.add(request)
        let url = request.url!
        var headers = ["Content-Type": "text/html"]
        var status = 200
        var body = ""
        switch url.path {
        case "/auth/authorize":
            headers["Set-Cookie"] = "google_fixture=bound; Path=/; Secure; HttpOnly"
            body = #"<form method="post" action="/social/start/google"><input type="hidden" name="csrf" value="fixture"><button>Google</button></form>"#
        case "/social/start/google":
            guard request.value(forHTTPHeaderField: "Cookie") == "google_fixture=bound",
                  request.value(forHTTPHeaderField: "Accept") == "application/json" else { fail(); return }
            headers["Content-Type"] = "application/json"
            body = #"{"continuation":"https://accounts.google.com/o/oauth2/v2/auth?state=fixture&redirect_uri=https%3A%2F%2Fapp.guduu.co%2Fsocial%2Fcallback%2Fgoogle"}"#
        case "/social/callback/google":
            guard request.value(forHTTPHeaderField: "Cookie") == "google_fixture=bound",
                  url.query?.contains("native_return=1") == true,
                  url.query?.contains("code=a%2Bb") == true else { fail(); return }
            status = 303; headers["Location"] = "/auth/consent/fixture"
        case "/auth/consent/fixture":
            if request.httpMethod == "POST" {
                status = 302; headers["Location"] = "co.guduu.mobile:/oauth/callback?code=fixture-code&state=original-pkce-state"
            } else {
                body = #"<h1>Continue to GuDuu</h1><form method="post"><input type="hidden" name="csrf" value="consent-fixture"><button>Continue</button></form>"#
            }
        default: fail(); return
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    private func fail() { client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse)) }
    override func stopLoading() {}
}

private final class GoogleConflictProtocol: GoogleFlowProtocol, @unchecked Sendable {
    override func startLoading() {
        guard request.url?.path == "/auth/consent/fixture" else { super.startLoading(); return }
        emailRequests.add(request)
        let html = #"<h2>Unable to continue</h2><div class="auth-error" role="alert">Account linking is required.</div><a href="/login">Back to login</a>"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 409, httpVersion: nil, headerFields: ["Content-Type":"text/html"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(html.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

private final class GoogleExistingAccountProtocol: GoogleFlowProtocol, @unchecked Sendable {
    override func startLoading() {
        let url = request.url!
        var status = 200
        var headers = ["Content-Type":"text/html"]
        var body: String
        switch url.path {
        case "/social/callback/google":
            status = 409
            body = #"<h2>Verify existing account</h2><form method=post action='/identity/login'><input type=hidden name=csrf value=fixture><input type=hidden name=flow value=bound-flow><input type=hidden name=email value=existing@example.test><button>Send code</button></form>"#
        case "/identity/login":
            var sent = request.httpBody ?? Data()
            if let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }
                var buffer = [UInt8](repeating:0, count:1024)
                while stream.hasBytesAvailable {
                    let count = stream.read(&buffer,maxLength:buffer.count)
                    if count <= 0 { break }
                    sent.append(contentsOf:buffer.prefix(count))
                }
            }
            XCTAssertTrue(String(data:sent,encoding:.utf8)?.contains("email=existing%40example.test") == true)
            body = #"<form method=post action='/login/verify'><input type=hidden name=csrf value=fixture><input type=hidden name=flow value=bound-flow><input name=code required><button>Verify</button></form>"#
        case "/login/verify":
            status = 303; headers["Location"] = "/social/link-existing?state=fixture"; body = ""
        case "/social/link-existing":
            if request.httpMethod == "POST" {
                status = 303; headers["Location"] = "/auth/consent/fixture"; body = ""
            } else {
                body = #"<h2>Confirm Google link</h2><form method=post action='/social/link-existing'><input type=hidden name=csrf value=fixture><input type=hidden name=state value=fixture><button name=confirm value=link>Link Google and continue</button></form>"#
            }
        default: super.startLoading(); return
        }
        emailRequests.add(request)
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:url,statusCode:status,httpVersion:nil,headerFields:headers)!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
}

private final class AppleFlowProtocol: GoogleFlowProtocol, @unchecked Sendable {
    override func startLoading() {
        let url = request.url!
        var type = "text/html", status = 200, headers: [String: String] = [:]
        let body: String
        switch url.path {
        case "/auth/authorize", "/identity/login":
            headers["Set-Cookie"] = "google_fixture=bound; Path=/; Secure; HttpOnly"
            body = #"<form method="post" action="/social/start/google"><input type="hidden" name="csrf" value="fixture"><button disabled>Google</button></form><form method="post" action="/social/start/apple"><input type="hidden" name="csrf" value="fixture"><button>Apple</button></form>"#
        case "/social/start/apple":
            type = "application/json"
            body = #"{"continuation":"https://appleid.apple.com/auth/authorize?state=fixture&response_mode=form_post&redirect_uri=https%3A%2F%2Fapp.guduu.co%2Fsocial%2Fcallback%2Fapple"}"#
        case "/social/callback/apple":
            XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "google_fixture=bound")
            XCTAssertTrue(url.query?.contains("native_return=1") == true)
            status = 303; headers["Location"] = "/auth/consent/fixture"; body = ""
        default: super.startLoading(); return
        }
        emailRequests.add(request)
        headers["Content-Type"] = type
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: headers)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
}

@MainActor
private final class AppleBrowserFixture: SocialAuthenticationBrowser {
    var hosts: [String?] = []
    func authenticateSocial(url: URL, state: String) async throws -> URL {
        hosts.append(url.host)
        return URL(string: "co.guduu.mobile://social-callback?state=\(state)&code=apple-code#guduu-auth-return")!
    }
    func cancel(error: AuthFailure) {}
}

@MainActor
private final class GoogleBrowserFixture: SocialAuthenticationBrowser {
    var calls = 0
    var wrongState = false
    func authenticateSocial(url: URL, state: String) async throws -> URL {
        calls += 1
        XCTAssertEqual(url.host, "accounts.google.com")
        XCTAssertEqual(state, "fixture")
        return URL(string: "co.guduu.mobile://social-callback?state=\(wrongState ? "wrong" : state)&code=a%2Bb#guduu-auth-return")!
    }
    func cancel(error: AuthFailure) {}
}

@MainActor
final class NativeEmailTests: XCTestCase {
    func testGoogleFullNativeFlowPreservesBindingAndWaitsForConsent() async throws {
        emailRequests.reset()
        let browser = GoogleBrowserFixture()
        let flow = NativeEmailAuthentication(protocolClasses: [GoogleFlowProtocol.self])
        let result = Task { try await flow.authenticate(url: URL(string: "https://app.guduu.co/auth/authorize")!, identifier: "", socialBrowser: browser) }
        defer { flow.cancel() }
        for _ in 0..<200 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(browser.calls, 1)
        let consent = try XCTUnwrap(flow.page)
        XCTAssertEqual(consent.step, .consent)
        XCTAssertEqual(emailRequests.snapshot().filter { $0.0 == "POST" }.count, 1)
        await flow.submit(try XCTUnwrap(consent.actions.first), values: [:])
        let callback = try await result.value
        XCTAssertEqual(callback.absoluteString, "co.guduu.mobile:/oauth/callback?code=fixture-code&state=original-pkce-state")
        XCTAssertFalse(flow.active)
        XCTAssertEqual(emailRequests.snapshot().filter { $0.1 == "/social/callback/google" }.count, 1)
    }

    func testAppleUsesTheSameBoundFlowAndItsOwnAddresses() async throws {
        emailRequests.reset()
        let browser = AppleBrowserFixture()
        let flow = NativeEmailAuthentication(protocolClasses: [AppleFlowProtocol.self])
        let result = Task { try await flow.authenticate(url: URL(string: "https://app.guduu.co/auth/authorize")!, identifier: "", socialBrowser: browser, provider: .apple) }
        defer { flow.cancel() }
        for _ in 0..<200 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(browser.hosts, ["appleid.apple.com"])
        let consent = try XCTUnwrap(flow.page)
        XCTAssertEqual(consent.step, .consent)
        await flow.submit(try XCTUnwrap(consent.actions.first), values: [:])
        let callback = try await result.value
        XCTAssertEqual(callback.absoluteString, "co.guduu.mobile:/oauth/callback?code=fixture-code&state=original-pkce-state")
        XCTAssertEqual(emailRequests.snapshot().filter { $0.1 == "/social/callback/apple" }.count, 1)
        XCTAssertFalse(emailRequests.snapshot().contains { $0.1.contains("google") })
    }

    func testAppleAuthorizationRejectsOtherAddresses() throws {
        let base = "https://appleid.apple.com/auth/authorize?state=fixture&redirect_uri=https%3A%2F%2Fapp.guduu.co%2Fsocial%2Fcallback%2Fapple"
        func state(_ value: String, _ provider: OutsideAccount = .apple) throws -> String {
            try NativeEmailAuthentication.authorizationState(URL(string: value)!, provider: provider, configuration: .production)
        }
        XCTAssertEqual(try state(base), "fixture")
        XCTAssertThrowsError(try state(base, .google))
        for (from, to) in [("appleid.apple.com", "appleid.apple.com.evil.example"), ("callback%2Fapple", "callback%2Fgoogle"), ("https://appleid", "http://appleid")] {
            XCTAssertThrowsError(try state(base.replacingOccurrences(of: from, with: to)))
        }
    }

    func testOnlyProvidersTheServerEnabledAreOffered() async throws {
        let api = AuthAPI(protocolClasses: [AppleFlowProtocol.self])
        let providers = try await api.socialProviders()
        XCTAssertEqual(providers, [.apple])
    }

    @MainActor func testAFailedProviderCheckKeepsTheLastAnswer() async {
        let model = AuthenticationModel(api: AuthAPI(protocolClasses: [ProviderOutageProtocol.self]))
        ProviderOutageProtocol.down.withLock { $0 = true }
        await model.checkProviders()
        XCTAssertNil(model.socialProviders)
        ProviderOutageProtocol.down.withLock { $0 = false }
        await model.checkProviders()
        XCTAssertEqual(model.socialProviders, [.apple])
        ProviderOutageProtocol.down.withLock { $0 = true }
        await model.checkProviders()
        XCTAssertEqual(model.socialProviders, [.apple])
    }

    func testGoogleConflictPreservesServerExplanationWithoutReplay() async throws {
        emailRequests.reset()
        let flow = NativeEmailAuthentication(protocolClasses: [GoogleConflictProtocol.self])
        let result = Task { try await flow.authenticate(url: URL(string: "https://app.guduu.co/auth/authorize")!, identifier: "", socialBrowser: GoogleBrowserFixture()) }
        for _ in 0..<200 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for: .milliseconds(10)) }
        let page = try XCTUnwrap(flow.page)
        XCTAssertEqual(page.error, "Account linking is required.")
        XCTAssertTrue(page.actions.isEmpty)
        XCTAssertNil(flow.failureKey)
        XCTAssertEqual(emailRequests.snapshot().filter { $0.1 == "/social/callback/google" }.count, 1)
        XCTAssertEqual(emailRequests.snapshot().filter { $0.0 == "POST" }.count, 1)
        flow.cancel()
        do { _ = try await result.value; XCTFail("Cancelled flow must not authenticate") }
        catch { XCTAssertEqual(error as? AuthFailure, .cancelled) }
    }

    func testErrorOnlyPageRejectsUntrustedOrigin() {
        XCTAssertThrowsError(try NativeAuthPage.parse("<div role='alert'>Conflict</div>", at: URL(string:"https://attacker.invalid/login")!, configuration:.production))
    }

    func testLockedAccountPageReportsAccountProblem() throws {
        let locked = #"<main><header class="page-heading"><div class="icon invalid"><svg></svg></div><div class="header"><h1 class="title">Account locked</h1><p class="text">Locked</p></div><form method="POST" action="/auth/logout"><input type="hidden" name="csrf" value="fixture-csrf"><button type="submit">Sign in</button></form></header></main>"#
        let at = URL(string:"https://app.guduu.co/auth/upstream/link/fixture")!
        XCTAssertThrowsError(try NativeAuthPage.parse(locked, at: at, configuration: .production)) { XCTAssertEqual($0 as? AuthFailure, .accountUnavailable) }
        XCTAssertEqual(AuthFailure.accountUnavailable.messageKey, "auth.error.account")
        // Without the invalid marker the page stays an unverifiable response.
        XCTAssertThrowsError(try NativeAuthPage.parse(locked.replacingOccurrences(of: "icon invalid", with: "icon"), at: at, configuration: .production)) { XCTAssertEqual($0 as? AuthFailure, .invalidResponse) }
    }

    func testGoogleExistingAccountRequiresCodeLinkAndAppConsent() async throws {
        emailRequests.reset()
        let flow = NativeEmailAuthentication(protocolClasses:[GoogleExistingAccountProtocol.self])
        let result = Task { try await flow.authenticate(url:URL(string:"https://app.guduu.co/auth/authorize")!, identifier:"", socialBrowser:GoogleBrowserFixture()) }
        defer { flow.cancel() }
        for _ in 0..<200 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        XCTAssertEqual(emailRequests.snapshot().filter { $0.0 == "POST" }.count, 1)
        let send = try XCTUnwrap(flow.page?.actions.first)
        XCTAssertEqual(send.hidden["email"],"existing@example.test")
        await flow.submit(send, values:[:])
        XCTAssertEqual(flow.page?.step,.emailCode)
        await flow.submit(try XCTUnwrap(flow.page?.actions.first),values:["code":"123456"])
        XCTAssertEqual(flow.page?.step,.consent)
        XCTAssertFalse(emailRequests.snapshot().contains { $0.0 == "POST" && $0.1 == "/social/link-existing" })
        await flow.submit(try XCTUnwrap(flow.page?.actions.first),values:[:])
        XCTAssertEqual(flow.page?.actions.first?.url.path,"/auth/consent/fixture")
        XCTAssertTrue(flow.active)
        await flow.submit(try XCTUnwrap(flow.page?.actions.first),values:[:])
        let callback = try await result.value
        XCTAssertTrue(callback.absoluteString.contains("state=original-pkce-state"))
        XCTAssertEqual(emailRequests.snapshot().filter { $0.0 == "POST" && $0.1 == "/social/link-existing" }.count,1)
    }

    func testGoogleWrongStateNeverResumesIdentity() async throws {
        emailRequests.reset()
        let browser = GoogleBrowserFixture(); browser.wrongState = true
        let flow = NativeEmailAuthentication(protocolClasses: [GoogleFlowProtocol.self])
        do {
            _ = try await flow.authenticate(url: URL(string: "https://app.guduu.co/auth/authorize")!, identifier: "", socialBrowser: browser)
            XCTFail("Wrong state must fail")
        } catch { XCTAssertEqual(error as? AuthFailure, .invalidCallback) }
        XCTAssertFalse(emailRequests.snapshot().contains { $0.1 == "/social/callback/google" })
        XCTAssertFalse(flow.active)
    }

    func testSystemBrowserSuccessCallbackHopsFromBackgroundQueue() async throws {
        let returned = expectation(description: "Callback delivered on main actor")
        let url = URL(string: "co.guduu.mobile://social-callback?state=fixture&code=fixture")!
        let callback = SystemAuthentication.authenticationCompletion { received, error in
            MainActor.assertIsolated()
            XCTAssertEqual(received, url)
            XCTAssertNil(error)
            returned.fulfill()
        }
        await Task.detached { callback(url, nil) }.value
        await fulfillment(of: [returned], timeout: 3)
    }

    func testSystemBrowserFailureCallbackHopsFromBackgroundQueue() async throws {
        let returned = expectation(description: "Error delivered on main actor")
        let callback = SystemAuthentication.authenticationCompletion { received, error in
            MainActor.assertIsolated()
            XCTAssertNil(received)
            XCTAssertEqual(error as? AuthFailure, .cancelled)
            returned.fulfill()
        }
        await Task.detached { callback(nil, AuthFailure.cancelled) }.value
        await fulfillment(of: [returned], timeout: 3)
    }

    func testLocalSystemBrowserProbe() async throws {
        guard ProcessInfo.processInfo.environment["GUDUU_BROWSER_PROBE"] == "1" else { throw XCTSkip("Opt-in local system-browser integration probe") }
        let browser = SystemAuthentication()
        let result = try await browser.authenticate(url: URL(string: "http://127.0.0.1:18763/#browser-fragment")!, callbackScheme: "co.guduu.mobile")
        let parts = try XCTUnwrap(URLComponents(url: result, resolvingAgainstBaseURL: false))
        print("SYNTHETIC_CALLBACK", result.absoluteString)
        XCTAssertNoThrow(try NativeEmailAuthentication.socialReturn(result, state: "fixture", provider: .google, configuration: .production, callbackScheme: "co.guduu.mobile"))
        XCTAssertEqual(parts.host, "social-callback")
    }

    func testGoogleBridgeRejectsWrongOriginAndCallback() throws {
        let base = "https://accounts.google.com/o/oauth2/v2/auth?state=fixture&redirect_uri=https%3A%2F%2Fapp.guduu.co%2Fsocial%2Fcallback%2Fgoogle"
        XCTAssertEqual(try NativeEmailAuthentication.authorizationState(URL(string: base)!, provider: .google, configuration: .production), "fixture")
        XCTAssertThrowsError(try NativeEmailAuthentication.authorizationState(URL(string: base.replacingOccurrences(of: "accounts.google.com", with: "evil.example"))!, provider: .google, configuration: .production))
        XCTAssertThrowsError(try NativeEmailAuthentication.authorizationState(URL(string: base + "&state=other")!, provider: .google, configuration: .production))
        XCTAssertThrowsError(try NativeEmailAuthentication.authorizationState(URL(string: base.replacingOccurrences(of: "app.guduu.co", with: "evil.example"))!, provider: .google, configuration: .production))
    }

    func testGoogleBridgePreservesCodeAndRequiresExactState() throws {
        let callback = URL(string: "co.guduu.desktop.auth://social-callback?state=fixture&code=code123")!
        let result = try NativeEmailAuthentication.socialReturn(callback, state: "fixture", provider: .google, configuration: .production)
        XCTAssertEqual(result.host, "app.guduu.co")
        XCTAssertEqual(result.path, "/social/callback/google")
        XCTAssertTrue(result.query!.contains("native_return=1"))
        XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(callback, state: "wrong", provider: .google, configuration: .production))
        for value in ["co.guduu.desktop.auth://social-callback?state=fixture&code=a&code=b", "co.guduu.desktop.auth://evil?state=fixture&code=a", "co.guduu.desktop.auth://social-callback?state=fixture", "co.guduu.desktop.auth://social-callback?state=fixture&error=access_denied"] {
            XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(URL(string: value)!, state: "fixture", provider: .google, configuration: .production))
        }
    }

    func testGoogleBridgeAcceptsCanonicalRootButRejectsOtherPaths() throws {
        let root = URL(string: "co.guduu.desktop.auth://social-callback/?state=fixture&code=code123")!
        let bare = URL(string: "co.guduu.desktop.auth://social-callback?state=fixture&code=code123")!
        XCTAssertEqual(try NativeEmailAuthentication.socialReturn(root, state: "fixture", provider: .google, configuration: .production),
                       try NativeEmailAuthentication.socialReturn(bare, state: "fixture", provider: .google, configuration: .production))
        for path in ["/other", "//", "/oauth/callback"] {
            let url = URL(string: "co.guduu.desktop.auth://social-callback" + path + "?state=fixture&code=code123")!
            XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(url, state: "fixture", provider: .google, configuration: .production))
        }
        XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(root, state: "different", provider: .google, configuration: .production))
    }

    func testGoogleBridgeHandlesEmptyBrowserFragmentAndEscapedCode() throws {
        let callback = URL(string: "co.guduu.desktop.auth://social-callback/?state=fixture&code=a%2Bb%2Fc%3Dd#")!
        let result = try NativeEmailAuthentication.socialReturn(callback, state: "fixture", provider: .google, configuration: .production)
        let parts = try XCTUnwrap(URLComponents(url: result, resolvingAgainstBaseURL: false))
        XCTAssertNil(parts.fragment)
        XCTAssertEqual(parts.queryItems?.first(where: { $0.name == "code" })?.value, "a+b/c=d")
        XCTAssertTrue(parts.percentEncodedQuery?.contains("%2B") == true)
        for suffix in ["#secret", "#code=other", "#state=other", "&state=other#"] {
            let invalid = URL(string: "co.guduu.desktop.auth://social-callback?state=fixture&code=example" + suffix)!
            XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(invalid, state: "fixture", provider: .google, configuration: .production))
        }
        XCTAssertThrowsError(try NativeEmailAuthentication.socialReturn(callback, state: "wrong", provider: .google, configuration: .production))
    }

    func testPreparedLoginSendsNoCodeUntilExplicitAuthentication() async throws {
        emailRequests.reset()
        let flow = NativeEmailAuthentication(protocolClasses:[EmailFlowProtocol.self])
        let url = URL(string:"https://app.guduu.co/auth/authorize")!
        await flow.prepare(url:url)
        XCTAssertFalse(flow.active); XCTAssertFalse(flow.busy); XCTAssertNil(flow.page)
        XCTAssertEqual(emailRequests.snapshot().count,1)
        XCTAssertTrue(emailRequests.snapshot().allSatisfy { $0.0 == "GET" })
        let result = Task { try await flow.authenticate(url:url,identifier:"fixture@example.test") }
        for _ in 0..<100 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        XCTAssertEqual(flow.page?.step,.emailCode)
        XCTAssertEqual(emailRequests.snapshot().filter { $0.1 == "/auth/authorize" }.count,1,"Do not repeat warmed GET")
        XCTAssertEqual(emailRequests.snapshot().filter { $0.0 == "POST" }.count,1)
        flow.cancel()
        do { _ = try await result.value; XCTFail() } catch { XCTAssertEqual(error as? AuthFailure,.cancelled) }
    }
    func testPreparedFlowCannotBeReusedForAnotherAuthorizationURL() async throws {
        emailRequests.reset()
        let flow = NativeEmailAuthentication(protocolClasses:[EmailFlowProtocol.self])
        await flow.prepare(url:URL(string:"https://app.guduu.co/auth/authorize?state=old")!)
        let result = Task { try await flow.authenticate(url:URL(string:"https://app.guduu.co/auth/authorize?state=new")!,identifier:"fixture@example.test") }
        for _ in 0..<100 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        XCTAssertEqual(emailRequests.authorizationStates(), ["old", "new"])
        XCTAssertEqual(flow.page?.step,.emailCode)
        flow.cancel()
        do { _ = try await result.value; XCTFail() } catch { XCTAssertEqual(error as? AuthFailure,.cancelled) }
    }
    func testConsentExcludesBackgroundButKeepsAccountPermissionsAndTerms() throws {
        let html = """
        <body><div class="binary-field">\(String(repeating:"01100 ",count:4000))</div>
        <label class="binary-motion-label">Pause background</label>
        <main><section class="guduu-mas-intro"><h1>Welcome to GuDuu OS</h1></section>
        <header class="page-heading"><h1>Continue to GuDuu iOS</h1><p>Set up this device.</p></header>
        <section class="consent-scope-list">Read and send messages</section>
        <section>Account: fixture@example.test</section>
        <form method="post"><input type="hidden" name="csrf" value="fixture">
        <label for="terms">Accept <a href="https://guduu.co/terms">Terms</a></label>
        <input id="terms" type="checkbox" name="terms" required><button>Continue</button></form>
        </main><footer class="guduu-language-footer">Language</footer></body>
        """
        let page = try NativeAuthPage.parse(html,at:URL(string:"https://app.guduu.co/auth/consent/fixture")!,configuration:.production)
        XCTAssertEqual(page.title,"Continue to GuDuu iOS")
        XCTAssertEqual(page.step,.consent)
        XCTAssertFalse(page.message.contains("01100")); XCTAssertFalse(page.message.contains("Pause background"))
        XCTAssertTrue(page.message.contains("Read and send messages")); XCTAssertTrue(page.message.contains("fixture@example.test"))
        XCTAssertTrue(page.message.contains("Terms")); XCTAssertLessThan(page.message.count,500)
        XCTAssertFalse(page.message.contains("Continue to GuDuu iOS"))
        XCTAssertFalse(page.message.contains("Continue"))
        XCTAssertEqual(page.actions.first?.title,"Continue")
        XCTAssertEqual(page.actions.first?.hidden["csrf"],"fixture")
        XCTAssertEqual(page.actions.first?.fields.first?.kind,"checkbox")
        XCTAssertEqual(page.legalLinks.count,1)
    }
    func testNewAccountDisplayNameStepIsShownAsRegistration() throws {
        let html = #"<main><header class="page-heading"><h1>Choose a display name</h1></header><form method="POST"><input type="hidden" name="csrf" value="fixture-csrf"><input type="hidden" name="action" value="set"><label for="display_name">Display name</label><input id="display_name" type="text" name="display_name" required><button type="submit">Continue</button></form></main>"#
        let at = URL(string: "https://app.guduu.co/auth/register/steps/01MAP66JQ22RZ96MTP553J9B1G/display-name")!
        let page = try NativeAuthPage.parse(html, at: at, configuration: .production)
        XCTAssertEqual(page.step, .registration)
        XCTAssertEqual(page.actions.first?.url, at)
        XCTAssertEqual(page.actions.first?.fields.map(\.name), ["display_name"])
        XCTAssertEqual(page.actions.first?.hidden["csrf"], "fixture-csrf")
        // Other register steps and other hosts stay unsupported.
        XCTAssertFalse(NativeAuthPage.isDisplayNameStep(URL(string: "https://app.guduu.co/auth/register/steps/x/finish")!))
        XCTAssertThrowsError(try NativeAuthPage.parse(html, at: URL(string: "https://app.guduu.co/auth/register/steps/x/email")!, configuration: .production))
    }

    func testDisplayNameStepUsesTheLabelOfItsFieldBox() throws {
        // As MAS renders it: the label points at the field id, the input carries a fixed id of its own.
        let html = #"<main><header class="page-heading"><div class="header"><h1 class="title">Choose your display name</h1><p class="text">This is the name other people will see.</p></div></header><form method="POST"><input type="hidden" name="csrf" value="c"><input type="hidden" name="action" value="set"><div class="cpd-form-field"><label class="cpd-form-label" for="form-field-1">Display Name</label><input name="display_name" id="cpd-text-control" type="text" required></div><button type="submit">Continue</button></form></main>"#
        let at = URL(string: "https://app.guduu.co/auth/register/steps/01MAP66JQ22RZ96MTP553J9B1G/display-name")!
        let page = try NativeAuthPage.parse(html, at: at, configuration: .production)
        XCTAssertEqual(page.actions.first?.fields.first?.label, "Display Name")
        XCTAssertEqual(page.message, "This is the name other people will see.")
    }

    func testGuDuuNumberSignInMatchesTheServer() {
        for valid in ["66688", "1234567", "123456789012"] { XCTAssertTrue(TerminalLoginView.isGuDuuNumber(valid), valid) }
        for invalid in ["10", "1234", "01234", "1234567890123", "12a45", "１２３４５"] { XCTAssertFalse(TerminalLoginView.isGuDuuNumber(invalid), invalid) }
    }

    func testLoginAndUpstreamRecoveryAreNotRegistration() throws {
        let login = try NativeAuthPage.parse(entryHTML, at: AuthConfiguration.production.origin, configuration: .production)
        XCTAssertEqual(login.step, .signIn)
        let upstream = #"<h1>Continue</h1><a href='/auth/upstream/authorize/provider'>Continue with GuDuu</a>"#
        XCTAssertEqual(try NativeAuthPage.parse(upstream, at: AuthConfiguration.production.origin, configuration: .production).step, .continuation)
        let register = #"<form method=post><input type=hidden name=csrf value=x><input type=hidden name=action value=register><button>Create account</button></form>"#
        XCTAssertEqual(try NativeAuthPage.parse(register, at: URL(string:"https://app.guduu.co/auth/upstream/callback/provider")!, configuration: .production).step, .registration)
    }
    func testVerificationAndResendPreserveCSRFAndFlow() throws {
        let page = try NativeAuthPage.parse(verifyHTML, at: URL(string:"https://app.guduu.co/login/verify")!, configuration: .production)
        XCTAssertEqual(page.actions.count, 2)
        XCTAssertEqual(page.actions[0].hidden["flow"], "fixture-flow")
        XCTAssertEqual(page.actions[0].fields[0].kind, "code")
        XCTAssertTrue(page.actions[1].resend)
    }
    func testExternalCredentialFormRejected() {
        XCTAssertThrowsError(try NativeAuthPage.parse(entryHTML.replacingOccurrences(of: "/identity/login", with: "https://attacker.invalid/login"), at: AuthConfiguration.production.origin, configuration: .production))
    }
    func testMissingCSRFAndDuplicateFieldsRejected() {
        for html in [entryHTML.replacingOccurrences(of: "csrf", with: "other"), entryHTML.replacingOccurrences(of: "<button>", with: "<input name=csrf type=hidden value=duplicate><button>")] {
            XCTAssertThrowsError(try NativeAuthPage.parse(html, at: AuthConfiguration.production.origin, configuration: .production))
        }
    }
    func testSettingsFormsAreNotAuthenticationActions() {
        XCTAssertThrowsError(try NativeAuthPage.parse(entryHTML.replacingOccurrences(of: "/identity/login", with: "/node-admin/settings"), at: AuthConfiguration.production.origin, configuration: .production))
    }
    func testConsentCheckboxRemainsExplicit() throws {
        let html = #"<h1>Create account</h1><form method=post><input type=hidden name=csrf value=fixture><label for=terms>Accept terms <a href="https://guduu.co/terms">Terms</a></label><input id=terms type=checkbox name=terms required checked><button>Create</button></form>"#
        let page = try NativeAuthPage.parse(html, at: URL(string:"https://app.guduu.co/auth/upstream/callback/fixture")!, configuration: .production)
        XCTAssertEqual(page.actions[0].fields[0].kind, "checkbox")
        XCTAssertTrue(page.actions[0].fields[0].required)
        XCTAssertEqual(page.legalLinks.count, 1)
        XCTAssertNil(page.actions[0].hidden["terms"])
    }
    func testVerifiedEmailAndNumberDoNotReturnToIdentifierForm() async throws {
        for identifier in ["fixture@example.test", "123456789012"] {
            let flow = NativeEmailAuthentication(protocolClasses:[EmailFlowProtocol.self])
            let url = try AuthorizationAttempt().authorizationURL(endpoint:URL(string:"https://app.guduu.co/auth/authorize")!,clientID:"fixture",configuration:.production,language:"en")
            let result = Task { try await flow.authenticate(url:url,identifier:identifier) }
            for _ in 0..<100 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
            let action = try XCTUnwrap(flow.page?.actions.first)
            await flow.submit(action,values:["code":"123456"])
            XCTAssertFalse(flow.active, "Verified identifier must continue to callback")
            if flow.active { flow.cancel() }
            let callback = try await result.value
            XCTAssertEqual(callback.scheme,"co.guduu.mobile")
        }
    }
    func testEmailHintReproducesServerLoginLoop() async throws {
        let flow = NativeEmailAuthentication(protocolClasses:[EmailFlowProtocol.self])
        let result = Task { try await flow.authenticate(url:URL(string:"https://app.guduu.co/auth/authorize?login_hint=fixture%40example.test")!,identifier:"fixture@example.test") }
        for _ in 0..<100 { if flow.page != nil && !flow.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        let action = try XCTUnwrap(flow.page?.actions.first)
        await flow.submit(action,values:["code":"123456"])
        XCTAssertTrue(flow.active)
        XCTAssertEqual(flow.page?.step,.signIn)
        flow.cancel()
        do { _ = try await result.value; XCTFail() } catch { XCTAssertEqual(error as? AuthFailure,.cancelled) }
    }
    func testNativeEmailToCodeToCallbackAndCancel() async throws {
        let flow = NativeEmailAuthentication(protocolClasses: [EmailFlowProtocol.self])
        let result = Task { try await flow.authenticate(url: URL(string:"https://app.guduu.co/auth/authorize")!, identifier: "fixture@example.test") }
        for _ in 0..<100 {
            if flow.page != nil && !flow.busy { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertNil(flow.failureKey)
        let action = try XCTUnwrap(flow.page?.actions.first)
        XCTAssertEqual(action.fields.first?.kind, "code")
        XCTAssertGreaterThan(flow.resendAfter, Date())
        await flow.submit(action, values: ["code":"123456"])
        let callback = try await result.value
        XCTAssertEqual(callback.scheme, "co.guduu.mobile")
        XCTAssertFalse(flow.active)
        let cancelled = Task { try await flow.authenticate(url: URL(string:"https://app.guduu.co/auth/authorize")!, identifier: "fixture@example.test") }
        await Task.yield()
        flow.cancel()
        do { _ = try await cancelled.value; XCTFail("Expected cancellation") }
        catch { XCTAssertEqual(error as? AuthFailure, .cancelled) }
    }
}

@MainActor
private final class PasskeyFixtureAuthorizer: NativePasskeyAuthorizing {
    var calls = 0
    var cancelRequest = false
    func authorize(options: NativePasskeyOptions, registering: Bool) async throws -> String {
        calls += 1
        if cancelRequest { throw AuthFailure.cancelled }
        return "{\"fixture\":true}"
    }
    func cancel() {}
}

private final class PasskeyFlowProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        emailRequests.add(request)
        let url = request.url!
        var headers = ["Content-Type":"text/html"]
        var status = 200
        var body = ""
        switch url.path {
        case "/auth/authorize":
            headers["Set-Cookie"] = "passkey=fixture; Path=/; Secure; HttpOnly"
            body = entryHTML + #"<form data-passkey="login" method="post" action="/passkeys/login/finish"><input type="hidden" name="csrf" value="fixture"><input type="hidden" name="flow" value="flow"><button>Sign in with a passkey</button></form>"#
        case "/account/passkeys":
            if request.value(forHTTPHeaderField:"Cookie") == "passkey=verified" {
                body = #"<h2>Passkeys</h2><form data-passkey="register" method="post" action="/passkeys/register/finish"><input type="hidden" name="csrf" value="fixture"><button>Add a passkey</button></form>"#
            } else { headers["Set-Cookie"] = "passkey=fixture; Path=/; Secure; HttpOnly"; body = entryHTML }
        case "/identity/login": body = verifyHTML
        case "/login/verify":
            headers["Set-Cookie"] = "passkey=verified; Path=/; Secure; HttpOnly"
            status = 303; headers["Location"] = "/account/passkeys"
        case "/passkeys/register/options":
            headers["Content-Type"] = "application/json"
            body = #"{"challenge_id":"fixture","publicKey":{"challenge":"YWJjZGVmZ2hpamtsbW5vcA","rp":{"id":"app.guduu.co"},"user":{"id":"b3duZXI","name":"fixture@example.com"}}}"#
        case "/passkeys/register/finish":
            status = 303; headers["Location"] = "/account/passkeys"
        case "/passkeys/login/options":
            guard request.value(forHTTPHeaderField:"Cookie") == "passkey=fixture",
                  request.value(forHTTPHeaderField:"Origin") == "https://app.guduu.co" else { fatalError("Passkey cookie/origin isolation failed") }
            headers["Content-Type"] = "application/json"
            body = #"{"challenge_id":"fixture","publicKey":{"challenge":"YWJjZGVmZ2hpamtsbW5vcA","rpId":"app.guduu.co","userVerification":"required"}}"#
        case "/passkeys/login/finish":
            status = 302; headers["Location"] = "co.guduu.mobile:/oauth/callback?code=fixture&state=fixture"
        default: status = 400
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:url,statusCode:status,httpVersion:nil,headerFields:headers)!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor
final class NativePasskeyTests: XCTestCase {
    func testLoginUsesNativeCredentialPromptAndExistingCallback() async throws {
        emailRequests.reset()
        let authorizer = PasskeyFixtureAuthorizer()
        let auth = NativeEmailAuthentication(protocolClasses:[PasskeyFlowProtocol.self],passkeyAuthorizer:authorizer)
        let callback = try await auth.authenticate(url:URL(string:"https://app.guduu.co/auth/authorize")!,identifier:"",passkey:true)
        XCTAssertEqual(callback.scheme,"co.guduu.mobile")
        XCTAssertEqual(authorizer.calls,1)
        XCTAssertFalse(emailRequests.snapshot().contains { $0.1 == "/identity/login" })
        XCTAssertTrue(emailRequests.snapshot().contains { $0.1 == "/passkeys/login/finish" })
        XCTAssertFalse(auth.active)
    }
    func testCancelledSystemPromptDoesNotPostOrFallBackToWeb() async {
        emailRequests.reset()
        let authorizer = PasskeyFixtureAuthorizer(); authorizer.cancelRequest = true
        let auth = NativeEmailAuthentication(protocolClasses:[PasskeyFlowProtocol.self],passkeyAuthorizer:authorizer)
        do { _ = try await auth.authenticate(url:URL(string:"https://app.guduu.co/auth/authorize")!,identifier:"",passkey:true); XCTFail("Expected cancellation") }
        catch { XCTAssertEqual(error as? AuthFailure,.cancelled) }
        XCTAssertFalse(emailRequests.snapshot().contains { $0.1 == "/passkeys/login/finish" || $0.1 == "/identity/login" })
        XCTAssertFalse(auth.active)
    }
    func testBindingUsesNativeEmailCodeAndCredentialPrompt() async throws {
        emailRequests.reset()
        let authorizer = PasskeyFixtureAuthorizer()
        let auth = NativeEmailAuthentication(protocolClasses:[PasskeyFlowProtocol.self],passkeyAuthorizer:authorizer)
        let work = Task { try? await auth.managePasskeys(identifier:"94752") }
        for _ in 0..<100 { if auth.page?.step == .emailCode && !auth.busy { break }; try await Task.sleep(for:.milliseconds(10)) }
        XCTAssertEqual(auth.page?.step,.emailCode)
        let verify = try XCTUnwrap(auth.page?.actions.first { !$0.resend })
        await auth.submit(verify,values:["code":"123456"])
        XCTAssertEqual(auth.page?.step,.passkey)
        let register = try XCTUnwrap(auth.page?.actions.first)
        await auth.submit(register,values:[:])
        XCTAssertEqual(authorizer.calls,1)
        XCTAssertEqual(auth.page?.step,.passkey)
        XCTAssertTrue(auth.active)
        XCTAssertTrue(emailRequests.snapshot().contains { $0.1 == "/passkeys/register/finish" })
        auth.cancel(); await work.value
    }
    func testRejectForeignRelyingPartyAndMalformedChallenge() throws {
        let json = #"{"challenge_id":"fixture","publicKey":{"challenge":"YWJjZGVmZ2hpamtsbW5vcA","rpId":"other.example"}}"#
        let options = try JSONDecoder().decode(NativePasskeyOptions.self,from:Data(json.utf8))
        XCTAssertThrowsError(try options.validate(host:"app.guduu.co",registering:false))
        XCTAssertThrowsError(try NativePasskeyOptions.decode("%%%"))
    }
    func testManagementFormStaysInNativeGreenRenderer() throws {
        let html = #"<h2>Passkeys</h2><form data-passkey="register" method="post" action="/passkeys/register/finish"><input type="hidden" name="csrf" value="fixture"><button>Add a passkey</button></form><form method="post" action="/account/passkeys/remove"><button>Remove</button></form>"#
        let page = try NativeAuthPage.parse(html,at:URL(string:"https://app.guduu.co/account/passkeys")!,configuration:.production)
        XCTAssertEqual(page.step,.passkey)
        XCTAssertEqual(page.actions.count,1)
        XCTAssertEqual(page.actions[0].url.path,"/passkeys/register/finish")
        XCTAssertThrowsError(try NativeAuthPage.passkeyAction(html.replacingOccurrences(of:"/passkeys/register/finish",with:"https://evil.example/passkeys/register/finish"),at:URL(string:"https://app.guduu.co/account/passkeys")!,configuration:.production,registering:true))
    }
}

private final class ProviderOutageProtocol: URLProtocol, @unchecked Sendable {
    static let down = OSAllocatedUnfairLock(initialState: false)
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if Self.down.withLock({ $0 }) { client?.urlProtocol(self, didFailWithError: URLError(.timedOut)); return }
        let page = #"<form method="post" action="/social/start/apple"><button type="submit">Apple</button></form>"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(page.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
