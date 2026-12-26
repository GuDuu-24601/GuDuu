// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import AuthenticationServices
import UIKit
import OSLog

/// The outside accounts a server may accept. The server names them in its own sign-in page.
enum OutsideAccount: String, CaseIterable, Sendable {
    case google, apple
    var name: String { self == .google ? "Google" : "Apple" }
    var startPath: String { "/social/start/" + rawValue }
    /// The provider's own sign-in address; any other address is refused before it opens.
    var authorizationHost: String { self == .google ? "accounts.google.com" : "appleid.apple.com" }
    var authorizationPath: String { self == .google ? "/o/oauth2/v2/auth" : "/auth/authorize" }
    func callback(_ configuration: AuthConfiguration) -> URL {
        configuration.origin.appendingPathComponent("social/callback/" + rawValue)
    }
}

@MainActor
protocol SocialAuthenticationBrowser: AnyObject {
    func authenticateSocial(url: URL, state: String) async throws -> URL
    func cancel(error: AuthFailure)
}

@MainActor
final class SystemAuthentication: NSObject, SocialAuthenticationBrowser, ASWebAuthenticationPresentationContextProviding {
    private static weak var xSession: SystemAuthentication?
    private var expectedXState: String?
    private var session: ASWebAuthenticationSession?
    private var anchor: UIWindow?
    private var continuation: CheckedContinuation<URL, Error>?
    private var deadline: Task<Void, Never>?
    private var generation = UUID()

    /// Every device uses the system sign-in sheet, sharing Safari's sign-in so people pick a
    /// signed-in account instead of typing it again; iOS first asks to allow the provider's site.
    /// The app never reads the provider's page or credentials; the caller accepts only the state-bound return.
    func authenticateSocial(url: URL, state: String) async throws -> URL {
        try await authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false)
    }

    /// Use only the official HTTPS universal link, never an undocumented X scheme.
    /// iOS decides whether the installed X version supports this authorization path.
    func authenticateX(url: URL, state: String) async throws -> URL {
        guard url.scheme == "https", url.host == "x.com", url.path == "/i/oauth2/authorize",
              url.user == nil, url.password == nil, url.port == nil, url.fragment == nil,
              !state.isEmpty, Self.xSession == nil else { throw AuthFailure.invalidResponse }
        expectedXState = state
        Self.xSession = self
        defer {
            expectedXState = nil
            if Self.xSession === self { Self.xSession = nil }
        }
        return try await authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false, preferUniversalLink: true)
    }

    @discardableResult
    static func receiveXCallback(_ url: URL) -> Bool {
        guard let active = xSession, let state = active.expectedXState else { return false }
        do {
            _ = try HomeModel.xConnectorCode(url, state: state)
            active.finish(.success(url))
            return true
        } catch AuthFailure.cancelled {
            active.finish(.failure(AuthFailure.cancelled))
            return true
        } catch { return false }
    }

    func authenticate(url: URL, callbackScheme: String, ephemeral: Bool = true, preferUniversalLink: Bool = false) async throws -> URL {
        guard continuation == nil else { throw AuthFailure.busy }
        guard let window = UIApplication.shared.connectedScenes
            .compactMap({ $0 as? UIWindowScene })
            .filter({ $0.activationState == .foregroundActive })
            .flatMap(\.windows).first(where: \.isKeyWindow) else { throw AuthFailure.invalidResponse }
        anchor = window
        let current = UUID()
        generation = current
        return try await withCheckedThrowingContinuation { pending in
            continuation = pending
            deadline = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(600)) } catch { return }
                guard self?.generation == current else { return }
                self?.cancel(error: .expiredAttempt)
            }
            if preferUniversalLink {
                UIApplication.shared.open(url, options: [.universalLinksOnly: true]) { [weak self] opened in
                    Task { @MainActor in
                        guard let self, self.generation == current, self.continuation != nil else { return }
                        Logger(subsystem: "co.guduu.mobile", category: "NativeAuthentication")
                            .info("X authorization universal link opened: \(opened, privacy: .public)")
                        if !opened { self.startBrowser(url: url, callbackScheme: callbackScheme, ephemeral: ephemeral, current: current) }
                    }
                }
            } else {
                startBrowser(url: url, callbackScheme: callbackScheme, ephemeral: ephemeral, current: current)
            }
        }
    }

    private func startBrowser(url: URL, callbackScheme: String, ephemeral: Bool, current: UUID) {
            let auth = ASWebAuthenticationSession(url: url, callbackURLScheme: callbackScheme, completionHandler: Self.authenticationCompletion { [weak self] url, error in
                    guard let self, self.generation == current else { return }
                    if let error {
                        let diagnostic = error as NSError
                        Logger(subsystem: "co.guduu.mobile", category: "NativeAuthentication").error("System browser failed: \(diagnostic.domain, privacy: .public) code \(diagnostic.code, privacy: .public)")
                        let cancelled = (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin
                        self.finish(.failure(cancelled ? AuthFailure.cancelled : AuthFailure.invalidResponse))
                    } else if let url {
                        self.finish(.success(url))
                    } else {
                        self.finish(.failure(AuthFailure.invalidCallback))
                    }
            })
            auth.presentationContextProvider = self
            auth.prefersEphemeralWebBrowserSession = ephemeral
            session = auth
        if !auth.start() { finish(.failure(AuthFailure.invalidResponse)) }
    }

    /// The system may call back on its Safari XPC queue. Construct the outer
    /// closure outside actor isolation; entering an inherited MainActor closure
    /// would trap before an inner Task could perform the hop.
    nonisolated static func authenticationCompletion(
        _ deliver: @escaping @MainActor @Sendable (URL?, (any Error)?) -> Void
    ) -> @Sendable (URL?, (any Error)?) -> Void {
        { url, error in
            Task { @MainActor in deliver(url, error) }
        }
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { anchor ?? UIWindow() }

    func cancel(error: AuthFailure = .cancelled) {
        let current = session
        finish(.failure(error))
        current?.cancel()
    }

    private func finish(_ result: Result<URL, Error>) {
        guard let pending = continuation else { return }
        continuation = nil
        generation = UUID()
        expectedXState = nil
        if Self.xSession === self { Self.xSession = nil }
        deadline?.cancel()
        deadline = nil
        session = nil
        anchor = nil
        pending.resume(with: result)
    }
}

/// Native passkey UI; credential material is produced only by AuthenticationServices.
@MainActor
protocol NativePasskeyAuthorizing: AnyObject {
    func authorize(options: NativePasskeyOptions, registering: Bool) async throws -> String
    func cancel()
}

struct NativePasskeyOptions: Decodable, Sendable {
    struct PublicKey: Decodable, Sendable {
        struct RP: Decodable, Sendable { let id: String }
        struct User: Decodable, Sendable { let id: String; let name: String }
        struct Credential: Decodable, Sendable { let id: String }
        let challenge: String
        let rpId: String?
        let rp: RP?
        let user: User?
        let excludeCredentials: [Credential]?
    }
    let challenge_id: String
    let publicKey: PublicKey
    func validate(host: String, registering: Bool) throws {
        guard !challenge_id.isEmpty, challenge_id.count <= 64,
              (registering ? publicKey.rp?.id : publicKey.rpId) == host,
              try Self.decode(publicKey.challenge).count >= 16 else { throw AuthFailure.invalidResponse }
        if registering {
            guard let user = publicKey.user, !user.name.isEmpty,
                  try (1...64).contains(Self.decode(user.id).count) else { throw AuthFailure.invalidResponse }
        }
    }
    static func decode(_ value: String) throws -> Data {
        guard !value.isEmpty, value.count <= 8192,
              value.utf8.allSatisfy({ (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 95 }) else { throw AuthFailure.invalidResponse }
        let encoded = value.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        guard let result = Data(base64Encoded: encoded + String(repeating: "=", count: (4 - encoded.count % 4) % 4)) else { throw AuthFailure.invalidResponse }
        return result
    }
}

@MainActor
final class NativePasskeyAuthorization: NSObject, NativePasskeyAuthorizing, ASAuthorizationControllerDelegate, ASAuthorizationControllerPresentationContextProviding {
    private var controller: ASAuthorizationController?
    private var pending: CheckedContinuation<String, Error>?
    private var anchor: UIWindow?
    func authorize(options: NativePasskeyOptions, registering: Bool) async throws -> String {
        guard pending == nil else { throw AuthFailure.busy }
        guard let host = registering ? options.publicKey.rp?.id : options.publicKey.rpId else { throw AuthFailure.invalidResponse }
        let provider = ASAuthorizationPlatformPublicKeyCredentialProvider(relyingPartyIdentifier: host)
        let challenge = try NativePasskeyOptions.decode(options.publicKey.challenge)
        let request: ASAuthorizationRequest
        if registering {
            guard let user = options.publicKey.user else { throw AuthFailure.invalidResponse }
            let registration = provider.createCredentialRegistrationRequest(challenge: challenge, name: user.name, userID: try NativePasskeyOptions.decode(user.id))
            registration.userVerificationPreference = .required
            if #available(iOS 17.4, *) {
                registration.excludedCredentials = try (options.publicKey.excludeCredentials ?? []).map { ASAuthorizationPlatformPublicKeyCredentialDescriptor(credentialID: try NativePasskeyOptions.decode($0.id)) }
            }
            request = registration
        } else {
            let assertion = provider.createCredentialAssertionRequest(challenge: challenge)
            assertion.userVerificationPreference = .required
            request = assertion
        }
        guard let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .filter({ $0.activationState == .foregroundActive }).flatMap(\.windows).first(where: \.isKeyWindow) else { throw AuthFailure.invalidResponse }
        anchor = window
        let auth = ASAuthorizationController(authorizationRequests: [request])
        auth.delegate = self; auth.presentationContextProvider = self; controller = auth
        return try await withCheckedThrowingContinuation { continuation in pending = continuation; auth.performRequests() }
    }
    func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor { anchor ?? UIWindow() }
    func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization authorization: ASAuthorization) {
        guard controller === self.controller else { return }
        do {
            let id: Data
            let response: [String: Any]
            if let registration = authorization.credential as? ASAuthorizationPlatformPublicKeyCredentialRegistration,
               let attestation = registration.rawAttestationObject {
                id = registration.credentialID
                response = ["clientDataJSON": registration.rawClientDataJSON.base64URL, "attestationObject": attestation.base64URL, "transports": ["internal"]]
            } else if let assertion = authorization.credential as? ASAuthorizationPlatformPublicKeyCredentialAssertion {
                id = assertion.credentialID
                response = ["clientDataJSON": assertion.rawClientDataJSON.base64URL, "authenticatorData": assertion.rawAuthenticatorData.base64URL, "signature": assertion.signature.base64URL, "userHandle": assertion.userID.base64URL]
            } else { throw AuthFailure.invalidResponse }
            let bytes = try JSONSerialization.data(withJSONObject: ["id":id.base64URL, "rawId":id.base64URL, "type":"public-key", "response":response])
            guard let result = String(data:bytes,encoding:.utf8) else { throw AuthFailure.invalidResponse }
            finish(.success(result))
        } catch { finish(.failure(error)) }
    }
    func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        guard controller === self.controller else { return }
        let detail = error as NSError
        Logger(subsystem: "co.guduu.mobile", category: "Passkey").error("System authorization failed: \(detail.domain, privacy: .public) code=\(detail.code)")
        finish(.failure((error as? ASAuthorizationError)?.code == .canceled ? AuthFailure.cancelled : AuthFailure.passkeyFailed))
    }
    func cancel() { let current = controller; finish(.failure(AuthFailure.cancelled)); current?.cancel() }
    private func finish(_ result: Result<String, Error>) {
        let continuation = pending; pending = nil; controller = nil; anchor = nil
        continuation?.resume(with: result)
    }
}
