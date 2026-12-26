// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import SwiftSoup

/// Credential-bearing API requests never follow redirects or store cookies.
/// For a self-hosted node, also accepts only its pinned certificate authority.
final class RejectRedirects: NSObject, URLSessionTaskDelegate, Sendable {
    let pin: Data?
    init(pin: Data? = nil) { self.pin = pin }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard let pin, challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust else { return completionHandler(.performDefaultHandling, nil) }
        ServerTrust.accept(trust, pin: pin)
            ? completionHandler(.useCredential, URLCredential(trust: trust))
            : completionHandler(.cancelAuthenticationChallenge, nil)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class AuthAPI {
    let configuration: AuthConfiguration
    private let session: URLSession

    init(configuration: AuthConfiguration = .current, protocolClasses: [AnyClass]? = nil) {
        self.configuration = configuration
        let settings = URLSessionConfiguration.ephemeral
        if let protocolClasses { settings.protocolClasses = protocolClasses }
        settings.httpCookieStorage = nil
        settings.httpShouldSetCookies = false
        settings.urlCache = nil
        settings.requestCachePolicy = .reloadIgnoringLocalCacheData
        settings.timeoutIntervalForRequest = 20
        settings.timeoutIntervalForResource = 30
        settings.httpAdditionalHeaders = ["User-Agent": "GuDuu-iOS/0.1", "Accept": "application/json"]
        session = URLSession(configuration: settings, delegate: RejectRedirects(pin: configuration.pin), delegateQueue: nil)
    }

    func passkeysAvailable() async throws -> Bool {
        struct Capabilities: Decodable { let enabled: Bool }
        let value: Capabilities = try await get(configuration.origin.appendingPathComponent("passkeys/capabilities"))
        return value.enabled
    }

    /// The accounts this server accepts now; its sign-in page disables the others.
    func socialProviders() async throws -> Set<OutsideAccount> {
        var request = URLRequest(url:configuration.origin.appendingPathComponent("identity/login"))
        request.setValue("text/html",forHTTPHeaderField:"Accept")
        let bytes = try await data(request)
        guard let html = String(data:bytes,encoding:.utf8) else { throw AuthFailure.invalidResponse }
        let page = try SwiftSoup.parse(html)
        return Set(try OutsideAccount.allCases.filter { provider in
            try page.select("form[action$='\(provider.startPath)'] button").array().contains { !$0.hasAttr("disabled") }
        })
    }

    func metadata() async throws -> AuthMetadata {
        let url = configuration.origin.appendingPathComponent("_matrix/client/v1/auth_metadata")
        let result: AuthMetadata = try await get(url)
        try result.validate(configuration)
        return result
    }

    func register(metadata: AuthMetadata) async throws -> ClientRegistration {
        struct Response: Decodable {
            let client_id: String
            let token_endpoint_auth_method: String
            let redirect_uris: [String]
        }
        let body: [String: Any] = [
            "client_name": "GuDuu iOS", "client_uri": "https://guduu.co",
            "application_type": "native", "redirect_uris": [configuration.callback.absoluteString],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"
        ]
        var request = URLRequest(url: metadata.registration_endpoint)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        let response: Response = try await send(request)
        guard !response.client_id.isEmpty, response.token_endpoint_auth_method == "none",
              response.redirect_uris == [configuration.callback.absoluteString] else { throw AuthFailure.invalidResponse }
        return ClientRegistration(clientID: response.client_id, issuer: metadata.issuer, callback: configuration.callback)
    }

    func exchange(code: String, attempt: AuthorizationAttempt, client: ClientRegistration, metadata: AuthMetadata) async throws -> TokenResponse {
        try await post(metadata.token_endpoint, values: [
            "grant_type": "authorization_code", "code": code, "client_id": client.clientID,
            "redirect_uri": configuration.callback.absoluteString, "code_verifier": attempt.verifier
        ])
    }

    func refresh(_ stored: AuthSession, metadata: AuthMetadata) async throws -> TokenResponse {
        guard let token = stored.refreshToken, !token.isEmpty else { throw AuthFailure.invalidSession }
        return try await post(metadata.token_endpoint, values: [
            "grant_type": "refresh_token", "refresh_token": token, "client_id": stored.clientID
        ])
    }

    func whoami(token: String) async throws -> MatrixIdentity {
        var request = URLRequest(url: configuration.origin.appendingPathComponent("_matrix/client/v3/account/whoami"))
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        return try await send(request)
    }

    func revoke(_ stored: AuthSession, metadata: AuthMetadata) async throws {
        var failed = false
        for (token, hint) in [(stored.refreshToken, "refresh_token"), (Optional(stored.accessToken), "access_token")] {
            guard let token else { continue }
            var request = URLRequest(url: metadata.revocation_endpoint)
            request.httpMethod = "POST"
            request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
            request.httpBody = encodedForm(["client_id": stored.clientID, "token": token, "token_type_hint": hint])
            do { _ = try await data(request) } catch { failed = true }
        }
        if failed { throw AuthFailure.network }
    }

    private func post<T: Decodable>(_ url: URL, values: [String: String]) async throws -> T {
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.httpBody = encodedForm(values)
        return try await send(request)
    }

    private func get<T: Decodable>(_ url: URL) async throws -> T { try await send(URLRequest(url: url)) }

    private func send<T: Decodable>(_ request: URLRequest) async throws -> T {
        let bytes = try await data(request)
        do { return try JSONDecoder().decode(T.self, from: bytes) }
        catch { throw AuthFailure.invalidResponse }
    }

    private func data(_ request: URLRequest) async throws -> Data {
        guard let url = request.url, configuration.trusted(url) else { throw AuthFailure.invalidResponse }
        let bytes: Data
        let response: URLResponse
        do { (bytes, response) = try await session.data(for: request) }
        catch { throw AuthFailure.network }
        guard let http = response as? HTTPURLResponse, bytes.count <= 1_048_576 else { throw AuthFailure.invalidResponse }
        if !(200...299).contains(http.statusCode) {
            let json = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any]
            let code = json?["error"] as? String ?? json?["errcode"] as? String
            if code == "NODE_UNAUTHORIZED" { throw AuthFailure.nodeUnauthorized }
            if code == "invalid_grant" || code == "M_UNKNOWN_TOKEN" || code == "M_MISSING_TOKEN" {
                throw AuthFailure.invalidSession
            }
            if http.statusCode == 401 { throw AuthFailure.invalidSession }
            throw AuthFailure.serverUnavailable
        }
        return bytes
    }
}


enum PasskeyCopy {
    static func text(_ key: String, language: String) -> String {
        let values: [String: [String]] = AuthCopy.variantTable("PasskeyCopy.values", languages: ["zh-Hant", "en", "ja", "ko"])
        return values[key]?[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
}
