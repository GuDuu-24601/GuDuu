// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit
import Observation
import Security

/// A self-hosted GuDuu node the user chose on the sign-in page instead of GuDuu's own
/// service. Saved on this device only; its sessions use their own Keychain entries.
struct OwnServer: Codable, Equatable, Sendable {
    /// The node address the user entered, e.g. https://192.168.1.20 or https://node.example.com.
    let origin: URL
    let issuer: URL
    let name: String
    /// SHA-256 of the node's own certificate authority, when the node does not use a
    /// publicly trusted certificate. Confirmed by the user on first connection.
    let pin: Data?

    var configuration: AuthConfiguration {
        AuthConfiguration(origin: origin, issuer: issuer, callback: AuthConfiguration.production.callback,
                          personalAI: origin, keychainPrefix: "server." + Self.label(origin) + ".", pin: pin)
    }

    /// host or host:port, for display and Keychain names.
    static func label(_ url: URL) -> String {
        (url.host ?? "") + (url.port.map { ":\($0)" } ?? "")
    }

    /// An https origin from what the user typed: "192.168.1.20", "node.example.com:8443"
    /// or a full https URL. Paths, queries, credentials and http are refused.
    static func origin(from text: String) -> URL? {
        var value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while value.hasSuffix("/") { value.removeLast() }
        if !value.contains("://") { value = "https://" + value }
        guard let parts = URLComponents(string: value), parts.scheme?.lowercased() == "https",
              let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil,
              parts.path.isEmpty, parts.query == nil, parts.fragment == nil else { return nil }
        var clean = URLComponents()
        clean.scheme = "https"; clean.host = host.lowercased()
        if let port = parts.port, port != 443 { clean.port = port }
        return clean.url
    }
}

/// Which server the sign-in page uses. GuDuu's own service unless the user chose theirs.
@MainActor @Observable
final class ServerChoice {
    static let shared = ServerChoice()
    nonisolated static let key = "guduu.server.own"
    private let defaults: UserDefaults
    private(set) var server: OwnServer?
    /// Changes when the server changes, so the sign-in screens are rebuilt for it.
    private(set) var revision = 0

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        server = defaults.data(forKey: Self.key).flatMap { try? JSONDecoder().decode(OwnServer.self, from: $0) }
    }

    func use(_ server: OwnServer) {
        guard let data = try? JSONEncoder().encode(server) else { return }
        defaults.set(data, forKey: Self.key)
        self.server = server; revision += 1
    }

    func useOfficial() {
        defaults.removeObject(forKey: Self.key)
        server = nil; revision += 1
    }

    #if DEBUG
    /// For previews: shown, never saved.
    func sample(_ server: OwnServer?) { self.server = server }
    #endif

    /// Read outside the main actor by `AuthConfiguration.current`.
    nonisolated static func saved(_ defaults: UserDefaults = .standard) -> OwnServer? {
        defaults.data(forKey: key).flatMap { try? JSONDecoder().decode(OwnServer.self, from: $0) }
    }
}

enum ServerTrust {
    static func fingerprint(_ certificate: SecCertificate) -> Data {
        Data(SHA256.hash(data: SecCertificateCopyData(certificate) as Data))
    }

    /// "AB:CD:…" in the form the installer prints.
    static func formatted(_ fingerprint: Data) -> String {
        fingerprint.map { String(format: "%02X", $0) }.joined(separator: ":")
    }

    static func chain(_ trust: SecTrust) -> [SecCertificate] {
        (SecTrustCopyCertificateChain(trust) as? [SecCertificate]) ?? []
    }

    static func systemTrusted(_ trust: SecTrust) -> Bool {
        SecTrustEvaluateWithError(trust, nil)
    }

    /// Valid for this host with the pinned authority as the only root.
    static func pinned(_ trust: SecTrust, pin: Data) -> Bool {
        guard let anchor = chain(trust).first(where: { fingerprint($0) == pin }) else { return false }
        SecTrustSetAnchorCertificates(trust, [anchor] as CFArray)
        SecTrustSetAnchorCertificatesOnly(trust, true)
        return SecTrustEvaluateWithError(trust, nil)
    }

    /// A publicly trusted certificate, or one issued by the pinned authority.
    static func accept(_ trust: SecTrust, pin: Data?) -> Bool {
        if systemTrusted(trust) { return true }
        guard let pin else { return false }
        return pinned(trust, pin: pin)
    }
}

/// First contact with a self-hosted node: reads its discovery and sign-in metadata and
/// reports the certificate to confirm. Nothing is saved until the user confirms.
struct ServerProbe {
    struct Candidate: Equatable, Sendable {
        let server: OwnServer
        /// Needs the user to compare the fingerprint; false for publicly trusted certificates.
        var needsConfirmation: Bool { server.pin != nil }
    }

    enum Failure: Error, Equatable { case address, unreachable, certificate, notGuDuu }

    /// Remembers the first unknown authority and accepts only that one afterwards.
    private final class Observer: NSObject, URLSessionDelegate, URLSessionTaskDelegate, @unchecked Sendable {
        private let lock = NSLock()
        private var pin: Data?
        private var refused = false
        var result: (pin: Data?, refused: Bool) { lock.withLock { (pin, refused) } }

        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                        completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                  let trust = challenge.protectionSpace.serverTrust else { return completionHandler(.performDefaultHandling, nil) }
            let accepted: Bool = lock.withLock {
                if ServerTrust.systemTrusted(trust) { return true }
                if let pin { return ServerTrust.pinned(trust, pin: pin) }
                // The node's own authority is the last, self-signed certificate it sends.
                guard let root = ServerTrust.chain(trust).last else { refused = true; return false }
                let candidate = ServerTrust.fingerprint(root)
                guard ServerTrust.pinned(trust, pin: candidate) else { refused = true; return false }
                pin = candidate
                return true
            }
            accepted ? completionHandler(.useCredential, URLCredential(trust: trust)) : completionHandler(.cancelAuthenticationChallenge, nil)
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    var protocolClasses: [AnyClass]?
    var retryDelay: Duration = .seconds(2)

    func connect(_ text: String) async throws -> Candidate {
        guard let origin = OwnServer.origin(from: text) else { throw Failure.address }
        #if DEBUG
        if OwnServerSample.active { return Candidate(server: OwnServerSample.server) }
        #endif
        let observer = Observer()
        let settings = URLSessionConfiguration.ephemeral
        if let protocolClasses { settings.protocolClasses = protocolClasses }
        settings.httpCookieStorage = nil; settings.httpShouldSetCookies = false; settings.urlCache = nil
        settings.timeoutIntervalForRequest = 10; settings.timeoutIntervalForResource = 20
        settings.httpAdditionalHeaders = ["User-Agent": "GuDuu-iOS/0.1", "Accept": "application/json"]
        let session = URLSession(configuration: settings, delegate: observer, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        func json(_ url: URL) async throws -> [String: Any] {
            let data: Data, response: URLResponse
            do { (data, response) = try await session.data(from: url) } catch {
                if observer.result.refused { throw Failure.certificate }
                // A domain pointed at the server moments ago often fails the first lookup; try once more.
                try? await Task.sleep(for: retryDelay)
                do { (data, response) = try await session.data(from: url) } catch {
                    throw observer.result.refused ? Failure.certificate : Failure.unreachable
                }
            }
            guard (response as? HTTPURLResponse)?.statusCode == 200, data.count < 200_000,
                  let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw Failure.notGuDuu }
            return object
        }

        let node = try await json(origin.appendingPathComponent(".well-known/guduu-node"))
        let same = { (value: Any?) in (value as? String).flatMap(OwnServer.origin(from:)) == origin }
        guard same(node["origin"]), same(node["homeserver"]), same(node["authorization_origin"]),
              // Laid out like GuDuu's own service: identity pages on the same address.
              same(node["identity_origin"]),
              let clients = node["oauth_clients"] as? [String: Any], clients.keys.contains(where: { OwnServer.origin(from: $0) == origin })
        else { throw Failure.notGuDuu }
        let metadata = try await json(origin.appendingPathComponent("_matrix/client/v1/auth_metadata"))
        guard let issuerText = metadata["issuer"] as? String, let issuer = URL(string: issuerText),
              issuer.absoluteString == origin.absoluteString + "/auth/" else { throw Failure.notGuDuu }
        let name = (node["name"] as? String).map { String($0.prefix(60)) } ?? OwnServer.label(origin)
        return Candidate(server: OwnServer(origin: origin, issuer: issuer, name: name, pin: observer.result.pin))
    }
}
