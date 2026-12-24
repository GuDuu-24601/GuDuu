// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

private final class HostRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var entries: [(host: String, path: String, origin: String?)] = []
    func append(_ host: String, _ path: String, _ origin: String?) { lock.lock(); defer { lock.unlock() }; entries.append((host, path, origin)) }
    func clear() { lock.lock(); defer { lock.unlock() }; entries = [] }
    func snapshot() -> [(host: String, path: String, origin: String?)] { lock.lock(); defer { lock.unlock() }; return entries }
}
private let hostRecorder = HostRecorder()

final class StagingHostProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        hostRecorder.append(request.url?.host ?? "", request.url?.path ?? "", request.value(forHTTPHeaderField: "Origin"))
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(#"{"ok":true}"#.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor
final class StagingServerTests: XCTestCase {
    private func api(_ configuration: AuthConfiguration) -> HomeAPI {
        HomeAPI(configuration: configuration, protocolClasses: [StagingHostProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: configuration.issuer, userID: "@me:test", deviceID: "STAGING-TEST",
                        accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { _ in true })
    }

    func testProductionIsUnchanged() {
        let production = AuthConfiguration.production
        XCTAssertEqual(production.personalAI, production.origin)
        XCTAssertEqual(production.base(for: "/personal-ai/api/v1/chat").absoluteString, "https://app.guduu.co")
        XCTAssertEqual(production.keychainAccount("session"), "session")
        XCTAssertEqual(production.keychainAccount("client"), "client")
    }

    func testStagingCandidateIsSelectedOnlyByExplicitLaunchChoice() throws {
        let suite = "StagingServerTests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertEqual(AuthConfiguration.selected(arguments: defaults, environment: [:]).origin, AuthConfiguration.production.origin)
        XCTAssertEqual(AuthConfiguration.selected(arguments: defaults, environment: ["GUDUU_SERVER": "staging"]).origin, AuthConfiguration.production.origin)
        XCTAssertEqual(AuthConfiguration.selected(arguments: defaults, environment: ["GUDUU_SERVER": "staging-candidate"]).personalAI.host, "personal-candidate.staging.example.com")
        defaults.set("staging-candidate", forKey: "GuDuuServer")
        let selected = AuthConfiguration.selected(arguments: defaults, environment: [:])
        XCTAssertEqual(selected.origin.host, "app.staging.example.com")
        XCTAssertEqual(selected.issuer.absoluteString, "https://app.staging.example.com/auth/")
        XCTAssertEqual(selected.callback, AuthConfiguration.production.callback)
    }

    func testStagingSessionUsesItsOwnKeychainEntries() {
        let staging = AuthConfiguration.stagingCandidate
        XCTAssertNotEqual(staging.keychainAccount("session"), AuthConfiguration.production.keychainAccount("session"))
        XCTAssertNotEqual(staging.keychainAccount("client"), AuthConfiguration.production.keychainAccount("client"))
    }

    func testPersonalAIGoesToCandidateAndEverythingElseToStaging() async throws {
        hostRecorder.clear()
        let api = api(.stagingCandidate)
        _ = try await api.request("/personal-ai/api/v1/chat", method: "POST", body: .object(["action": .string("status")]))
        _ = try await api.request("/organizations/api/v1/workspace/apply", method: "POST", body: .object(["action": .string("status")]))
        _ = try await api.request("/_matrix/client/v3/account/whoami")
        let calls = hostRecorder.snapshot()
        XCTAssertEqual(calls.count, 3)
        XCTAssertEqual(calls[0].host, "personal-candidate.staging.example.com")
        XCTAssertEqual(calls[0].origin, "https://personal-candidate.staging.example.com")
        XCTAssertEqual(calls[1].host, "app.staging.example.com")
        XCTAssertEqual(calls[1].origin, "https://app.staging.example.com")
        XCTAssertEqual(calls[2].host, "app.staging.example.com")
    }

    func testProductionKeepsEverythingOnTheOrigin() async throws {
        hostRecorder.clear()
        let api = api(.production)
        _ = try await api.request("/personal-ai/api/v1/chat", method: "POST", body: .object(["action": .string("status")]))
        let calls = hostRecorder.snapshot()
        XCTAssertEqual(calls.first?.host, "app.guduu.co")
        XCTAssertEqual(calls.first?.origin, "https://app.guduu.co")
    }

    func testPathsCannotEscapeTheirHost() async {
        let api = api(.stagingCandidate)
        for path in ["//evil.example/personal-ai/api/v1/chat", "personal-ai/api/v1/chat"] {
            do { _ = try await api.request(path); XCTFail("\(path) should be rejected") }
            catch { XCTAssertEqual(error as? AuthFailure, .invalidResponse) }
        }
    }
}
