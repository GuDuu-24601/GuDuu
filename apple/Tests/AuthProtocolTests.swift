// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import CryptoKit
@testable import GuDuu

final class AuthProtocolTests: XCTestCase {
    private let configuration = AuthConfiguration.production

    func testAuthorizationDoesNotConstrainEmailToPermanentAccountAddress() throws {
        let attempt = try AuthorizationAttempt()
        let url = try attempt.authorizationURL(endpoint: URL(string:"https://app.guduu.co/auth/authorize")!, clientID:"fixture", configuration:configuration, language:"zh-Hant")
        let items = try XCTUnwrap(URLComponents(url:url,resolvingAgainstBaseURL:false)?.queryItems)
        XCTAssertFalse(items.contains { $0.name == "login_hint" })
        XCTAssertEqual(items.first { $0.name == "prompt" }?.value, "login")
        XCTAssertEqual(items.first { $0.name == "state" }?.value, attempt.state)
        XCTAssertEqual(items.first { $0.name == "code_challenge" }?.value, attempt.challenge)
        XCTAssertEqual(items.first { $0.name == "redirect_uri" }?.value, configuration.callback.absoluteString)
    }
    func testMASCallbackAllowsEmptyFragmentButRejectsFragmentContent() throws {
        let attempt = try AuthorizationAttempt()
        let callback = "co.guduu.mobile:/oauth/callback?code=fixture&state=" + attempt.state
        XCTAssertEqual(try attempt.code(from:URL(string:callback + "#")!,configuration:configuration),"fixture")
        for suffix in ["#code=other", "#state=other", "#%20"] {
            XCTAssertThrowsError(try attempt.code(from:URL(string:callback + suffix)!,configuration:configuration))
        }
        XCTAssertThrowsError(try attempt.code(from:URL(string:"co.guduu.mobile:/oauth/callback?code=fixture&state=wrong#")!,configuration:configuration))
    }
    func testPKCEHasIndependentHighEntropyStateAndVerifier() throws {
        let attempt = try AuthorizationAttempt()
        XCTAssertEqual(attempt.verifier.count, 43)
        XCTAssertEqual(attempt.state.count, 43)
        XCTAssertNotEqual(attempt.state, attempt.verifier)
        XCTAssertEqual(attempt.challenge, Data(SHA256.hash(data: Data(attempt.verifier.utf8))).base64URL)
        XCTAssertFalse(attempt.challenge.contains("="))
    }

    func testValidCallback() throws {
        let attempt = try AuthorizationAttempt()
        let callback = URL(string: "co.guduu.mobile:/oauth/callback?code=one-use-code&state=\(attempt.state)")!
        XCTAssertEqual(try attempt.code(from: callback, configuration: configuration), "one-use-code")
    }

    func testCallbackRejectsWrongOriginStateDuplicatesAndMixedResults() throws {
        let attempt = try AuthorizationAttempt()
        let invalid = [
            "co.guduu.mobile:/oauth/callback?code=a&state=other",
            "co.guduu.mobile:/oauth/callback?code=a&code=b&state=\(attempt.state)",
            "co.guduu.mobile://attacker/oauth/callback?code=a&state=\(attempt.state)",
            "co.guduu.mobile:/oauth/callback?code=a&state=\(attempt.state)#fragment",
            "co.guduu.mobile:/oauth/callback?code=a&state=\(attempt.state)&iss=https://evil.test",
            "co.guduu.mobile:/oauth/callback?error=access_denied&code=a&state=\(attempt.state)",
            "co.guduu.mobile:/oauth/callback?state=\(attempt.state)",
            "co.guduu.mobile:/oauth/other?code=a&state=\(attempt.state)"
        ]
        for raw in invalid {
            XCTAssertThrowsError(try attempt.code(from: URL(string: raw)!, configuration: configuration), raw)
        }
    }

    func testCallbackExpiresAndRejectsClockRewind() throws {
        let start = Date(timeIntervalSince1970: 1000)
        let attempt = try AuthorizationAttempt(now: start)
        let url = URL(string: "co.guduu.mobile:/oauth/callback?code=a&state=\(attempt.state)")!
        XCTAssertThrowsError(try attempt.code(from: url, configuration: configuration, now: start.addingTimeInterval(600)))
        XCTAssertThrowsError(try attempt.code(from: url, configuration: configuration, now: start.addingTimeInterval(-1)))
    }

    func testCancellationRequiresMatchingState() throws {
        let attempt = try AuthorizationAttempt()
        let url = URL(string: "co.guduu.mobile:/oauth/callback?error=access_denied&state=\(attempt.state)")!
        XCTAssertThrowsError(try attempt.code(from: url, configuration: configuration)) {
            XCTAssertEqual($0 as? AuthFailure, .cancelled)
        }
    }

    func testMetadataDoesNotAllowOffOriginTokenEndpoint() throws {
        let metadata = AuthMetadata(issuer: configuration.issuer,
            authorization_endpoint: URL(string: "https://app.guduu.co/auth/authorize")!,
            token_endpoint: URL(string: "https://evil.test/token")!,
            registration_endpoint: URL(string: "https://app.guduu.co/auth/register")!,
            revocation_endpoint: URL(string: "https://app.guduu.co/auth/revoke")!,
            code_challenge_methods_supported: ["S256"], token_endpoint_auth_methods_supported: ["none"])
        XCTAssertThrowsError(try metadata.validate(configuration))
        XCTAssertFalse(configuration.trusted(URL(string: "http://app.guduu.co/token")!))
        XCTAssertFalse(configuration.trusted(URL(string: "https://attacker@app.guduu.co/token")!))
    }

    func testIdentityMustMatchDeviceAndRestoredAccount() throws {
        let identity = MatrixIdentity(user_id: "@fixture:example.test", device_id: "DEVICE", is_guest: false)
        XCTAssertNoThrow(try identity.validate(deviceID: "DEVICE", expectedUser: "@fixture:example.test"))
        XCTAssertThrowsError(try identity.validate(deviceID: "OTHER"))
        XCTAssertThrowsError(try identity.validate(deviceID: "DEVICE", expectedUser: "@other:example.test"))
    }

    func testTokenRejectsWrongTypeExpiryAndMissingScope() throws {
        let wrongType = TokenResponse(access_token: "fixture", token_type: "Basic", expires_in: 60, refresh_token: nil, scope: nil)
        XCTAssertThrowsError(try wrongType.validate(deviceID: "DEVICE"))
        let expired = TokenResponse(access_token: "fixture", token_type: "Bearer", expires_in: 0, refresh_token: nil, scope: nil)
        XCTAssertThrowsError(try expired.validate(deviceID: "DEVICE"))
        let wrongScope = TokenResponse(access_token: "fixture", token_type: "Bearer", expires_in: 60, refresh_token: nil, scope: "email")
        XCTAssertThrowsError(try wrongScope.validate(deviceID: "DEVICE"))
    }

    func testFormEncodingDoesNotInjectParameters() {
        let result = String(data: encodedForm(["code": "a&b=+ c"]), encoding: .utf8)
        XCTAssertEqual(result, "code=a%26b%3D%2B%20c")
    }
}
