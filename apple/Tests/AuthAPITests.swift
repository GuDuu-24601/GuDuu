// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

final class NodeDeniedProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: 403, httpVersion: nil,
            headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(#"{"errcode":"M_FORBIDDEN","error":"NODE_UNAUTHORIZED"}"#.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class RevokedProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(#"{"errcode":"M_UNKNOWN_TOKEN"}"#.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class MalformedProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data("<html>Sign in</html>".utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor
final class AuthAPITests: XCTestCase {
    func testNodeGateIsNotReportedAsInvalidCredentials() async {
        let api = AuthAPI(protocolClasses: [NodeDeniedProtocol.self])
        do { _ = try await api.metadata(); XCTFail("Expected a node authorization failure") }
        catch { XCTAssertEqual(error as? AuthFailure, .nodeUnauthorized) }
    }

    func testRevokedSessionIsRejected() async {
        let api = AuthAPI(protocolClasses: [RevokedProtocol.self])
        do { _ = try await api.whoami(token: "isolated-fixture"); XCTFail("Expected a revoked session") }
        catch { XCTAssertEqual(error as? AuthFailure, .invalidSession) }
    }

    func testHTMLSuccessResponseCannotAuthenticate() async {
        let api = AuthAPI(protocolClasses: [MalformedProtocol.self])
        do { _ = try await api.whoami(token: "isolated-fixture"); XCTFail("Expected invalid JSON rejection") }
        catch { XCTAssertEqual(error as? AuthFailure, .invalidResponse) }
    }
}
