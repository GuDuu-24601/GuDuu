// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit
import Security

struct AuthConfiguration: Sendable {
    let origin: URL
    let issuer: URL
    let callback: URL
    /// Base for `/personal-ai/` requests. Production serves them from `origin`.
    let personalAI: URL
    /// Prefix for Keychain entries, so a test server's session never replaces or reuses
    /// the production one. Production keeps the original unprefixed entries.
    let keychainPrefix: String
    /// SHA-256 of a self-hosted node's own certificate authority, confirmed by the user.
    let pin: Data?

    init(origin: URL, issuer: URL, callback: URL, personalAI: URL? = nil, keychainPrefix: String = "",
         pin: Data? = nil) {
        self.origin = origin; self.issuer = issuer; self.callback = callback
        self.personalAI = personalAI ?? origin; self.keychainPrefix = keychainPrefix
        self.pin = pin
    }

    static let production = AuthConfiguration(
        origin: URL(string: "https://app.guduu.co")!,
        issuer: URL(string: "https://app.guduu.co/auth/")!,
        callback: URL(string: "co.guduu.mobile:/oauth/callback")!
    )

    #if DEBUG
    /// Debug builds only: staging sign-in, chat and organizations, with personal AI served by
    /// the side-by-side candidate. Selected by `-GuDuuServer staging-candidate` or the
    /// `GUDUU_SERVER=staging-candidate` launch environment; never persisted.
    static let stagingCandidate = AuthConfiguration(
        origin: URL(string: "https://app.staging.example.com")!,
        issuer: URL(string: "https://app.staging.example.com/auth/")!,
        callback: URL(string: "co.guduu.mobile:/oauth/callback")!,
        personalAI: URL(string: "https://personal-candidate.staging.example.com")!,
        keychainPrefix: "staging-candidate."
    )

    static func selected(arguments: UserDefaults = .standard, environment: [String: String] = ProcessInfo.processInfo.environment) -> AuthConfiguration {
        let choice = arguments.string(forKey: "GuDuuServer") ?? environment["GUDUU_SERVER"]
        return choice == "staging-candidate" ? .stagingCandidate : .production
    }
    #endif

    /// The server this build talks to: GuDuu's own service, or the user's own server chosen
    /// on the sign-in page. Debug builds may still select staging at launch.
    static var current: AuthConfiguration {
        #if DEBUG
        if (UserDefaults.standard.string(forKey: "GuDuuServer") ?? ProcessInfo.processInfo.environment["GUDUU_SERVER"]) != nil {
            return selected()
        }
        #endif
        return ServerChoice.saved()?.configuration ?? production
    }

    func keychainAccount(_ name: String) -> String { keychainPrefix + name }

    /// The base a request path is resolved against: personal AI may live on its own host.
    func base(for path: String) -> URL { path.hasPrefix("/personal-ai/") ? personalAI : origin }

    func trusted(_ url: URL) -> Bool { Self.same(url, as: origin) }

    /// A `/personal-ai/` request URL must stay on the personal AI host; others on the origin.
    func trusted(_ url: URL, for path: String) -> Bool { Self.same(url, as: base(for: path)) }

    private static func same(_ url: URL, as base: URL) -> Bool {
        url.scheme == "https" && url.host == base.host && url.port == base.port &&
        url.user == nil && url.password == nil && url.fragment == nil
    }
}

enum AuthFailure: Error, Equatable {
    case network, serverUnavailable, nodeUnauthorized, invalidResponse, invalidCallback
    case expiredAttempt, cancelled, keychain, invalidSession, busy, providerUnavailable, passkeyFailed
    case accountUnavailable

    var messageKey: String {
        switch self {
        case .network: "auth.error.network"
        case .serverUnavailable: "auth.error.server"
        case .nodeUnauthorized: "auth.error.node"
        case .invalidResponse, .invalidCallback: "auth.error.security"
        case .expiredAttempt: "auth.error.expired"
        case .cancelled: "auth.error.cancelled"
        case .keychain: "auth.error.storage"
        case .invalidSession: "auth.error.session"
        case .busy: "auth.working"
        case .providerUnavailable: "auth.error.provider"
        case .passkeyFailed: "auth.error.passkey"
        case .accountUnavailable: "auth.error.account"
        }
    }
}

struct AuthorizationAttempt: Sendable {
    let state: String
    let verifier: String
    let deviceID: String
    let createdAt: Date

    init(now: Date = Date()) throws {
        state = try Self.random()
        verifier = try Self.random()
        deviceID = "GUDUUIOS" + UUID().uuidString.replacingOccurrences(of: "-", with: "")
        createdAt = now
    }

    static func random() throws -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else {
            throw AuthFailure.invalidResponse
        }
        return Data(bytes).base64URL
    }

    var challenge: String { Data(SHA256.hash(data: Data(verifier.utf8))).base64URL }

    func authorizationURL(endpoint: URL, clientID: String, configuration: AuthConfiguration, language: String) throws -> URL {
        guard configuration.trusted(endpoint), var components = URLComponents(url: endpoint, resolvingAgainstBaseURL: false) else { throw AuthFailure.invalidResponse }
        // Identity compares login_hint to its permanent account address, NOT an
        // email or numeric GuDuu ID. Those are submitted only to the email form.
        // Forwarding them as an OAuth hint makes successful OTP verification loop.
        components.queryItems = [
            URLQueryItem(name: "response_type", value: "code"),
            URLQueryItem(name: "client_id", value: clientID),
            URLQueryItem(name: "redirect_uri", value: configuration.callback.absoluteString),
            URLQueryItem(name: "scope", value: "urn:matrix:org.matrix.msc2967.client:api:* urn:matrix:org.matrix.msc2967.client:device:" + deviceID),
            URLQueryItem(name: "state", value: state),
            URLQueryItem(name: "code_challenge", value: challenge),
            URLQueryItem(name: "code_challenge_method", value: "S256"),
            URLQueryItem(name: "prompt", value: "login"),
            URLQueryItem(name: "ui_locales", value: language)
        ]
        guard let url = components.url else { throw AuthFailure.invalidResponse }
        return url
    }

    func code(from url: URL, configuration: AuthConfiguration, now: Date = Date()) throws -> String {
        guard now >= createdAt, now.timeIntervalSince(createdAt) < 600 else { throw AuthFailure.expiredAttempt }
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme == configuration.callback.scheme,
              parts.host == configuration.callback.host,
              parts.path == configuration.callback.path,
              parts.port == nil, parts.user == nil, parts.password == nil,
              (parts.fragment == nil || parts.fragment == ""),
              let items = parts.queryItems, Set(items.map(\.name)).count == items.count,
              items.allSatisfy({ ["code", "state", "iss", "error", "error_description", "session_state"].contains($0.name) && ($0.value?.count ?? 0) <= 4096 }),
              items.first(where: { $0.name == "state" })?.value == state else {
            throw AuthFailure.invalidCallback
        }
        if let issuer = items.first(where: { $0.name == "iss" })?.value,
           issuer != configuration.issuer.absoluteString { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) {
            guard !items.contains(where: { $0.name == "code" }) else { throw AuthFailure.invalidCallback }
            throw AuthFailure.cancelled
        }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty else {
            throw AuthFailure.invalidCallback
        }
        return code
    }
}

extension Data {
    var base64URL: String {
        base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}

func encodedForm(_ values: [String: String]) -> Data {
    let safe = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
    return Data(values.sorted(by: { $0.key < $1.key }).map {
        $0.key.addingPercentEncoding(withAllowedCharacters: safe)! + "=" +
        $0.value.addingPercentEncoding(withAllowedCharacters: safe)!
    }.joined(separator: "&").utf8)
}

struct AuthMetadata: Decodable, Sendable {
    let issuer: URL
    let authorization_endpoint: URL
    let token_endpoint: URL
    let registration_endpoint: URL
    let revocation_endpoint: URL
    let code_challenge_methods_supported: [String]
    let token_endpoint_auth_methods_supported: [String]

    func validate(_ configuration: AuthConfiguration) throws {
        guard issuer == configuration.issuer,
              [authorization_endpoint, token_endpoint, registration_endpoint, revocation_endpoint].allSatisfy(configuration.trusted),
              code_challenge_methods_supported.contains("S256"),
              token_endpoint_auth_methods_supported.contains("none") else { throw AuthFailure.invalidResponse }
    }
}

struct ClientRegistration: Codable, Sendable {
    let clientID: String
    let issuer: URL
    let callback: URL
}

struct AuthSession: Codable, Sendable {
    let clientID: String
    let issuer: URL
    let userID: String
    let deviceID: String
    let accessToken: String
    let refreshToken: String?
    let expiresAt: Date
}

struct TokenResponse: Decodable, Sendable {
    let access_token: String
    let token_type: String
    let expires_in: Double
    let refresh_token: String?
    let scope: String?

    func validate(deviceID: String) throws {
        guard token_type.lowercased() == "bearer", !access_token.isEmpty,
              expires_in.isFinite, expires_in > 0,
              refresh_token == nil || refresh_token?.isEmpty == false else { throw AuthFailure.invalidResponse }
        if let scope {
            let scopes = Set(scope.split(separator: " ").map(String.init))
            guard scopes.contains("urn:matrix:org.matrix.msc2967.client:api:*"),
                  scopes.contains("urn:matrix:org.matrix.msc2967.client:device:" + deviceID) else {
                throw AuthFailure.invalidResponse
            }
        }
    }
}

struct MatrixIdentity: Decodable, Sendable {
    let user_id: String
    let device_id: String
    let is_guest: Bool?

    func validate(deviceID: String, expectedUser: String? = nil) throws {
        guard user_id.hasPrefix("@"), user_id.contains(":"), device_id == deviceID,
              is_guest != true, expectedUser == nil || user_id == expectedUser else {
            throw AuthFailure.invalidSession
        }
    }
}
