// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

/// Serves a self-hosted node's discovery and auth metadata, changed per test.
final class OwnNodeProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var node: [String: Any] = [:]
    nonisolated(unsafe) static var issuer = "https://10.0.0.5/auth/"
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let body: [String: Any] = switch request.url!.path {
        case "/.well-known/guduu-node": Self.node
        case "/_matrix/client/v1/auth_metadata": ["issuer": Self.issuer]
        default: [:]
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: body.isEmpty ? 404 : 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: body))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func single(_ origin: String) -> [String: Any] {
        ["origin": origin, "homeserver": origin, "authorization_origin": origin, "identity_origin": origin,
         "name": "Home", "oauth_clients": [origin: "client"]]
    }
}

/// Fails the first request with a network error, as a freshly pointed domain often does.
final class FlakyNodeProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var failures = 0
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if Self.failures > 0 {
            Self.failures -= 1
            client?.urlProtocol(self, didFailWithError: URLError(.cannotFindHost)); return
        }
        let body: [String: Any] = switch request.url!.path {
        case "/.well-known/guduu-node": OwnNodeProtocol.node
        case "/_matrix/client/v1/auth_metadata": ["issuer": OwnNodeProtocol.issuer]
        default: [:]
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: body.isEmpty ? 404 : 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: body))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class OwnServerTests: XCTestCase {
    func testAddressesBecomeHttpsOrigins() {
        XCTAssertEqual(OwnServer.origin(from: " 192.168.1.20 ")?.absoluteString, "https://192.168.1.20")
        XCTAssertEqual(OwnServer.origin(from: "https://Node.Example.com/")?.absoluteString, "https://node.example.com")
        XCTAssertEqual(OwnServer.origin(from: "node.example.com:8443")?.absoluteString, "https://node.example.com:8443")
        XCTAssertEqual(OwnServer.origin(from: "https://node.example.com:443")?.absoluteString, "https://node.example.com")
        for refused in ["", "http://192.168.1.20", "192.168.1.20/path", "https://user:pw@host", "host?x=1", "ftp://host"] {
            XCTAssertNil(OwnServer.origin(from: refused), refused)
        }
    }

    func testCopyComesFromTheStringCatalogInEveryLanguage() {
        XCTAssertEqual(OwnServerCopy.text("officialShort", "zh-Hant"), "GuDuu 官方")
        XCTAssertEqual(OwnServerCopy.text("chooseServer", "en"), "Choose server")
        XCTAssertEqual(OwnServerCopy.text("switch", "ja"), "切り替え")
        XCTAssertEqual(OwnServerCopy.text("emailOnly", "zh-Hant"), "此伺服器只能用電子郵件或 GuDuu 號碼登入。")
        XCTAssertEqual(OwnServerCopy.text("error.notGuDuu", "ko"), "이 주소는 GuDuu 자체 호스팅 서버가 아니거나 설치 버전이 너무 오래되었습니다.")
    }

    func testFingerprintIsPrintedLikeTheInstaller() {
        let value = Data((0..<32).map { UInt8($0) })
        let text = ServerTrust.formatted(value)
        XCTAssertTrue(text.hasPrefix("00:01:02:"))
        XCTAssertEqual(text.count, 32 * 3 - 1)
        XCTAssertEqual(OwnServerView.grouped(text).split(separator: "\n").count, 4)
    }

    @MainActor func testAppleIsHiddenOnAnOwnServer() {
        XCTAssertTrue(TerminalLoginView.showsApple(available: nil, ownServer: false))
        XCTAssertTrue(TerminalLoginView.showsApple(available: true, ownServer: true))
        XCTAssertFalse(TerminalLoginView.showsApple(available: false, ownServer: true))
    }

    @MainActor func testGoogleIsOfferedOnAnOwnServerOnlyOnceConfirmed() {
        XCTAssertTrue(TerminalLoginView.showsGoogle(available: nil, ownServer: false))
        XCTAssertTrue(TerminalLoginView.showsGoogle(available: false, ownServer: false))
        XCTAssertFalse(TerminalLoginView.showsGoogle(available: nil, ownServer: true))
        XCTAssertFalse(TerminalLoginView.showsGoogle(available: false, ownServer: true))
        XCTAssertTrue(TerminalLoginView.showsGoogle(available: true, ownServer: true))
    }

    func testOwnServerTextIsTranslatedAndNamesNoHostedProvider() {
        for key in ["This server's administrator chose the AI model. Your data is processed by that model's provider under its own rules.",
                    "This server's administrator chose the AI model. GuDuu plans and credits do not apply here."] {
            XCTAssertFalse(key.contains("Google") || key.contains("Anthropic"))
            for language in ["zh-Hant", "ja", "ko"] {
                XCTAssertNotEqual(AuthCopy.interface(key, language: language), key, "\(language): \(key)")
            }
        }
    }

    @MainActor func testChoiceIsSavedAndClearedWithItsOwnKeychainEntries() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "own-server-tests"))
        defaults.removePersistentDomain(forName: "own-server-tests")
        let choice = ServerChoice(defaults: defaults)
        XCTAssertNil(choice.server)
        let server = OwnServer(origin: URL(string: "https://10.0.0.5")!, issuer: URL(string: "https://10.0.0.5/auth/")!,
                               name: "Home", pin: Data(repeating: 7, count: 32))
        choice.use(server)
        XCTAssertEqual(ServerChoice(defaults: defaults).server, server)
        XCTAssertEqual(ServerChoice.saved(defaults), server)
        let configuration = server.configuration
        XCTAssertEqual(configuration.keychainAccount("session"), "server.10.0.0.5.session")
        XCTAssertEqual(configuration.personalAI, server.origin)
        XCTAssertEqual(configuration.callback, AuthConfiguration.production.callback)
        XCTAssertEqual(configuration.pin, server.pin)
        XCTAssertNotEqual(configuration.keychainAccount("session"), AuthConfiguration.production.keychainAccount("session"))
        let revision = choice.revision
        choice.useOfficial()
        XCTAssertNil(choice.server); XCTAssertNil(ServerChoice.saved(defaults)); XCTAssertEqual(choice.revision, revision + 1)
        XCTAssertNil(AuthConfiguration.production.pin)
    }

    func testProbeAcceptsOnlyTheSingleAddressLayout() async throws {
        let probe = ServerProbe(protocolClasses: [OwnNodeProtocol.self])
        OwnNodeProtocol.node = OwnNodeProtocol.single("https://10.0.0.5")
        OwnNodeProtocol.issuer = "https://10.0.0.5/auth/"
        let candidate = try await probe.connect("10.0.0.5")
        XCTAssertEqual(candidate.server.origin.absoluteString, "https://10.0.0.5")
        XCTAssertEqual(candidate.server.issuer.absoluteString, "https://10.0.0.5/auth/")
        XCTAssertEqual(candidate.server.name, "Home")

        var split = OwnNodeProtocol.single("https://10.0.0.5"); split["identity_origin"] = "https://10.0.0.5:8443"
        OwnNodeProtocol.node = split
        await assertFailure(.notGuDuu) { try await probe.connect("10.0.0.5") }

        OwnNodeProtocol.node = OwnNodeProtocol.single("https://other.example")
        await assertFailure(.notGuDuu) { try await probe.connect("10.0.0.5") }

        OwnNodeProtocol.node = OwnNodeProtocol.single("https://10.0.0.5"); OwnNodeProtocol.issuer = "https://10.0.0.5/"
        await assertFailure(.notGuDuu) { try await probe.connect("10.0.0.5") }

        await assertFailure(.address) { try await probe.connect("http://10.0.0.5") }
    }

    func testProbeRetriesOnceWhenTheAddressIsNotReachableYet() async throws {
        var probe = ServerProbe(protocolClasses: [FlakyNodeProtocol.self]); probe.retryDelay = .zero
        OwnNodeProtocol.node = OwnNodeProtocol.single("https://10.0.0.5"); OwnNodeProtocol.issuer = "https://10.0.0.5/auth/"
        FlakyNodeProtocol.failures = 1
        let candidate = try await probe.connect("10.0.0.5")
        XCTAssertEqual(candidate.server.origin.absoluteString, "https://10.0.0.5")
        FlakyNodeProtocol.failures = 2
        await assertFailure(.unreachable) { try await probe.connect("10.0.0.5") }
        FlakyNodeProtocol.failures = 0
    }

    private func assertFailure(_ expected: ServerProbe.Failure, _ body: () async throws -> ServerProbe.Candidate,
                               file: StaticString = #filePath, line: UInt = #line) async {
        do { _ = try await body(); XCTFail("expected \(expected)", file: file, line: line) }
        catch { XCTAssertEqual(error as? ServerProbe.Failure, expected, file: file, line: line) }
    }
}
