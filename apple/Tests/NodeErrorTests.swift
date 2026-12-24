// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

private final class ErrorFixtureProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let negotiated = request.value(forHTTPHeaderField: "X-GuDuu-Error-Format") == "keys-v1"
        let body = negotiated ? #"{"error":"CHANGED","error_key":"state.changed","error_format":"keys-v1"}"# : #"{"error":"CHANGED"}"#
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 409, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor final class NodeErrorTests: XCTestCase {
    func testOldAndNewServersProduceSameLocalizedRecovery() {
        for (code, key) in NodeErrorCopy.keys {
            for language in ["zh-Hant", "en", "ja", "ko"] {
                let old = NodeFailure(status: 409, code: code)
                let new = NodeFailure(status: 409, code: code, messageKey: key)
                XCTAssertEqual(NodeErrorCopy.message(old, language: language), NodeErrorCopy.message(new, language: language))
                XCTAssertFalse(NodeErrorCopy.message(new, language: language).isEmpty)
                XCTAssertTrue(new.definitive)
            }
        }
    }
    func testUnrecognizedOrMismatchedKeyCannotOverrideCode() {
        let expected = NodeErrorCopy.message(NodeFailure(status: 409, code: "CHANGED"), language: "ja")
        for key in ["access.denied", "evil server text", "unknown.key"] {
            XCTAssertEqual(NodeErrorCopy.message(NodeFailure(status: 409, code: "CHANGED", messageKey: key), language: "ja"), expected)
        }
        XCTAssertFalse(NodeFailure(status: 503, code: "UNKNOWN", messageKey: "state.changed").definitive)
    }
    func testRefusalWithoutCopyNamesItsCodeInsteadOfAnotherDevice() {
        let changed = NodeErrorCopy.message(NodeFailure(status: 409, code: "CHANGED"), language: "en")
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let message = NodeErrorCopy.message(NodeFailure(status: 409, code: "MODEL_BUDGET_OR_PRICE_UNAVAILABLE"), language: language)
            XCTAssertTrue(message.hasSuffix(" (MODEL_BUDGET_OR_PRICE_UNAVAILABLE)"))
            XCTAssertNotEqual(message, NodeErrorCopy.message(NodeFailure(status: 409, code: "CHANGED"), language: language))
        }
        XCTAssertEqual(changed, NodeErrorCopy.text("state.changed", language: "en"))
        // Server text never reaches the screen: only a plain code is shown.
        XCTAssertFalse(NodeErrorCopy.message(NodeFailure(status: 409, code: "<b>hi</b>"), language: "en").contains("<b>"))
    }
    func testCreditRefusalsOpenTheClaimAndPlansPrompt() {
        XCTAssertEqual(CreditsPrompt.Reason(code: "MODEL_FREE_EXHAUSTED"), .credits)
        XCTAssertEqual(CreditsPrompt.Reason(code: "MODEL_BUDGET_EXCEEDED"), .credits)
        XCTAssertEqual(CreditsPrompt.Reason(code: "MODEL_FREE_UPGRADE_REQUIRED"), .plan)
        XCTAssertEqual(CreditsPrompt.Reason(code: "MODEL_SUBSCRIPTION_REQUIRED"), .plan)
        // A route or price problem cannot be fixed by claiming or subscribing.
        XCTAssertNil(CreditsPrompt.Reason(code: "MODEL_BUDGET_OR_PRICE_UNAVAILABLE"))
        XCTAssertNil(CreditsPrompt.Reason(code: "CHANGED"))
        for language in ["zh-Hant", "en", "ja", "ko"] {
            let message = NodeErrorCopy.message(NodeFailure(status: 409, code: "MODEL_FREE_EXHAUSTED"), language: language)
            XCTAssertEqual(message, NodeErrorCopy.text("credits.insufficient", language: language))
            XCTAssertFalse(message.contains("credits.insufficient"))
        }
    }
    func testAllFourLocalesHaveDistinctCompleteCopy() {
        for values in NodeErrorCopy.messages.values {
            XCTAssertEqual(values.count, 4)
            XCTAssertEqual(Set(values).count, 4)
        }
    }
    func testAPIOptsInOnlyForPersonalChatAndKeepsLegacyCode() async throws {
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "D", accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [ErrorFixtureProtocol.self], credentials: { session }, stillCurrent: { $0 == "@me:test" })
        for path in ["/personal-ai/api/v1/chat", "/_matrix/client/v3/account/whoami"] {
            do { _ = try await api.request(path); XCTFail("Expected rejection") }
            catch let failure as NodeFailure {
                XCTAssertEqual(failure.code, "CHANGED")
                XCTAssertEqual(failure.messageKey, path.hasPrefix("/personal-ai/") ? "state.changed" : nil)
            }
        }
    }
}
