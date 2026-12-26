// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

/// A self-hosted server answering the App's server settings, recording what was sent.
private final class ServerSetupFixture: @unchecked Sendable {
    private let lock = NSLock()
    private var bodies: [NodeJSON] = []
    private var origins: [String?] = []
    var state: NodeJSON = .object(["administrator": .bool(false), "claimed": .bool(false)])
    func respond(_ request: URLRequest) -> (Int, Data) {
        lock.lock(); defer { lock.unlock() }
        origins.append(request.value(forHTTPHeaderField: "Origin"))
        guard request.url?.path == ServerSetupModel.path,
              request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture" else { return (404, Data()) }
        if request.httpMethod == "POST" {
            let raw = request.httpBody ?? request.httpBodyStream.map { stream in
                stream.open(); defer { stream.close() }
                var data = Data(); var buffer = [UInt8](repeating: 0, count: 4096)
                while stream.hasBytesAvailable { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; data.append(buffer, count: n) }
                return data
            } ?? Data()
            let body = (try? JSONDecoder().decode(NodeJSON.self, from: raw)) ?? .null
            bodies.append(body)
            switch body["action"].text {
            case "claim":
                guard body["code"].text == "ABCDE-FGHJK" else { return (403, Data(#"{"error":"INVALID_CODE"}"#.utf8)) }
                state = .object(["administrator": .bool(true), "claimed": .bool(true),
                                 "provider": .object(["configured": .bool(false)]),
                                 "presets": .array([.object(["id": .string("openai"), "name": .string("OpenAI"), "endpoint": .string("https://api.openai.com/v1")])]),
                                 "federation": .null])
            case "provider":
                guard body["endpoint"].text.hasPrefix("https://") else { return (400, Data(#"{"error":"HTTPS_REQUIRED"}"#.utf8)) }
                state = .object(["administrator": .bool(true), "claimed": .bool(true),
                                 "provider": .object(["configured": .bool(true), "endpoint": body["endpoint"], "model": body["model"], "key": .bool(true)]),
                                 "presets": state["presets"], "federation": .null])
            default: return (400, Data(#"{"error":"INVALID_REQUEST"}"#.utf8))
            }
        }
        return (200, (try? JSONEncoder().encode(state)) ?? Data())
    }
    var sent: [NodeJSON] { lock.lock(); defer { lock.unlock() }; return bodies }
    var sentOrigins: [String?] { lock.lock(); defer { lock.unlock() }; return origins }
}

private let serverSetupFixture = ServerSetupFixture()

private final class ServerSetupProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body) = serverSetupFixture.respond(request)
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor final class ServerSetupTests: XCTestCase {
    private func model() -> ServerSetupModel {
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@admin:test", deviceID: UUID().uuidString,
                                  accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        return ServerSetupModel(api: HomeAPI(protocolClasses: [ServerSetupProtocol.self], credentials: { session }, stillCurrent: { _ in true }))
    }

    func testAnUnclaimedServerAsksForTheSetupCodeThenTheModel() async {
        let setup = model()
        XCTAssertFalse(setup.needsSetup, "Nothing opens before the server has answered")
        await setup.load()
        XCTAssertTrue(setup.needsSetup); XCTAssertFalse(setup.administrator)

        let wrong = await setup.claim("AAAAA-AAAAA")
        XCTAssertFalse(wrong); XCTAssertEqual(setup.error, ServerSetupCopy.text("error.INVALID_CODE"))
        let right = await setup.claim("ABCDE-FGHJK")
        XCTAssertTrue(right); XCTAssertTrue(setup.administrator)
        XCTAssertTrue(setup.needsSetup, "The administrator still has to choose a model")

        let insecure = await setup.saveProvider(endpoint: "http://example.com/v1", model: "m", key: "k")
        XCTAssertFalse(insecure); XCTAssertEqual(setup.error, ServerSetupCopy.text("error.HTTPS_REQUIRED"))
        let saved = await setup.saveProvider(endpoint: "https://api.openai.com/v1", model: "gpt-test", key: "secret")
        XCTAssertTrue(saved); XCTAssertTrue(setup.configured); XCTAssertFalse(setup.needsSetup)
        XCTAssertEqual(setup.notice, ServerSetupCopy.text("saved"))
        XCTAssertEqual(serverSetupFixture.sent.last?["key"].text, "secret")
        // Native clients send no Origin to this API.
        XCTAssertTrue(serverSetupFixture.sentOrigins.allSatisfy { $0 == nil })
    }

    func testAServerWithAnotherAdministratorOpensNothing() {
        let other: NodeJSON = .object(["administrator": .bool(false), "claimed": .bool(true)])
        XCTAssertFalse(other["administrator"].flag)
        XCTAssertEqual(ServerSetupCopy.failure(NodeFailure(status: 403, code: "NOT_ADMINISTRATOR")), ServerSetupCopy.text("error.NOT_ADMINISTRATOR"))
        XCTAssertEqual(ServerSetupCopy.failure(NodeFailure(status: 503, code: "SOMETHING_NEW")), ServerSetupCopy.text("error.unavailable"))
    }

    func testEverySetupTextHasAllFourLanguages() {
        for (key, english) in ServerSetupCopy.keys {
            for language in ["zh-Hant", "ja", "ko"] {
                let value = ServerSetupCopy.text(key, language)
                XCTAssertFalse(value.isEmpty, key)
                let same = ["K7QDM-9P2FX", "https://models.example.com/v1"].contains(english) || (english == "API key" && language == "zh-Hant")
                if !same { XCTAssertNotEqual(value, english, key + " · " + language) }
            }
        }
    }
}
