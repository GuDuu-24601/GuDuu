// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import OSLog
import UIKit
import SwiftSoup

/// Per-attempt cookies and forms never enter a browser or shared cookie store.
@MainActor @Observable
final class NativeEmailAuthentication {
    private(set) var active = false
    private(set) var busy = false
    private(set) var page: NativeAuthPage?
    private(set) var failureKey: String?
    private(set) var resendAfter = Date.distantPast
    private var socialBrowser: (any SocialAuthenticationBrowser)?
    private var socialProvider = OutsideAccount.google
    private var socialStarted = false
    private var passkeyLogin = false
    private var passkeyAttempted = false
    private(set) var managingPasskeys = false
    private let passkeyAuthorizer: any NativePasskeyAuthorizing
    private let logger = Logger(subsystem: "co.guduu.mobile", category: "NativeAuthentication")
    private var preparing = false
    private var preparedURL: URL?
    private var preparedAt = Date.distantPast
    private var preparedAction: NativeAuthPage.Action?
    private(set) var requestingCode = false
    private var pending: CheckedContinuation<URL, Error>?
    private var transport: URLSession?
    private var cookies: [HTTPCookie] = []
    private var identifier = ""
    private var identifierSubmitted = false
    private var generation = UUID()
    private var timeout: Task<Void, Never>?
    private let protocolClasses: [AnyClass]?
    private let configuration: AuthConfiguration

    init(configuration: AuthConfiguration = .current, protocolClasses: [AnyClass]? = nil, passkeyAuthorizer: (any NativePasskeyAuthorizing)? = nil) { self.configuration = configuration; self.protocolClasses = protocolClasses; self.passkeyAuthorizer = passkeyAuthorizer ?? NativePasskeyAuthorization() }

    private func startTransport() {
        transport?.invalidateAndCancel()
        cookies.removeAll()
        let config = URLSessionConfiguration.ephemeral
        if let protocolClasses { config.protocolClasses = protocolClasses }
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 30
        config.httpAdditionalHeaders = ["User-Agent": "GuDuu-iOS/0.1", "Accept": "text/html", "Accept-Language": AuthCopy.language]
        transport = URLSession(configuration: config, delegate: RejectRedirects(pin: configuration.pin), delegateQueue: nil)
    }

    /// Prepare only GET redirects and CSRF form. Never submit an identifier,
    /// send a code, accept consent, or register an account before a user tap.
    func prepare(url: URL) async {
        guard !active, !preparing else { return }
        startTransport()
        generation = UUID(); identifierSubmitted = false
        preparedAction = nil; preparedURL = nil; preparing = true
        let deadline = Task { [weak self] in
            do { try await Task.sleep(for:.seconds(8)) } catch { return }
            guard let self, self.preparing else { return }
            self.transport?.invalidateAndCancel()
        }
        defer { deadline.cancel(); preparing = false; busy = false }
        await load(URLRequest(url:url),generation:generation)
        if preparedAction != nil { preparedURL = url; preparedAt = Date() }
    }

    func authenticate(url: URL, identifier: String, socialBrowser: (any SocialAuthenticationBrowser)? = nil, provider: OutsideAccount = .google, passkey: Bool = false, management: Bool = false) async throws -> URL {
        guard !active, !preparing else { throw AuthFailure.busy }
        self.socialBrowser = socialBrowser; socialProvider = provider
        passkeyLogin = passkey; passkeyAttempted = false; managingPasskeys = management
        socialStarted = false
        let ready = !passkey && !management && socialBrowser == nil && preparedURL == url && Date().timeIntervalSince(preparedAt) < 120 ? preparedAction : nil
        if ready == nil { startTransport() }
        preparedURL = nil; preparedAction = nil
        self.identifier = identifier
        identifierSubmitted = false
        resendAfter = .distantPast
        generation = UUID()
        let current = generation
        active = true
        page = nil
        failureKey = nil
        return try await withCheckedThrowingContinuation { continuation in
            pending = continuation
            timeout = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(600)) } catch { return }
                guard let self, self.generation == current else { return }
                self.finish(.failure(AuthFailure.expiredAttempt))
            }
            Task {
                if let ready {
                    self.identifierSubmitted = true; self.requestingCode = true
                    self.resendAfter = Date().addingTimeInterval(60)
                    var values = ready.hidden
                    for field in ready.fields where field.kind == "identifier" { values[field.name] = identifier }
                    await self.load(self.request(ready,values:values),generation:current)
                } else { await self.load(URLRequest(url:url),generation:current) }
            }
        }
    }

    func managePasskeys(identifier: String) async throws {
        guard !identifier.isEmpty else { throw AuthFailure.invalidSession }
        _ = try await authenticate(url: configuration.origin.appendingPathComponent("account/passkeys"), identifier: identifier, management: true)
    }

    func submit(_ action: NativeAuthPage.Action, values supplied: [String: String]) async {
        guard active, !busy, page?.actions.contains(where: { $0.id == action.id }) == true else { return }
        if action.url.path == "/passkeys/register/finish" {
            busy = true
            let current = generation
            defer { if generation == current { busy = false } }
            do { await load(try await passkeyRequest(action, registering: true, current: current), generation: current) }
            catch { if generation == current { failureKey = (error as? AuthFailure ?? .network).messageKey } }
            return
        }
        if action.resend && resendAfter > Date() { return }
        var values = action.hidden
        for field in action.fields {
            if field.kind == "identifier" { values[field.name] = identifier }
            else if field.kind == "checkbox" {
                if supplied[field.name] == "true" { values[field.name] = field.value.isEmpty ? "on" : field.value }
                else if field.required { failureKey = "auth.native.required"; return }
            } else {
                let value = field.readOnly ? field.value : (supplied[field.name] ?? field.value).trimmingCharacters(in: .whitespacesAndNewlines)
                guard (!field.required || !value.isEmpty), value.count <= 1024 else { failureKey = "auth.native.enterCode"; return }
                if field.kind == "code" {
                    guard value.count == 6, value.utf8.allSatisfy({ (48...57).contains($0) }) else { failureKey = "auth.native.enterCode"; return }
                }
                values[field.name] = value
            }
        }
        if action.resend { resendAfter = Date().addingTimeInterval(60) }
        await load(request(action, values: values), generation: generation)
    }

    func cancel() { finish(.failure(AuthFailure.cancelled)) }

    private func request(_ action: NativeAuthPage.Action, values: [String: String]) -> URLRequest {
        var result = URLRequest(url: action.url)
        result.httpMethod = action.method
        if action.method == "POST" {
            result.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
            result.setValue(configuration.origin.absoluteString, forHTTPHeaderField: "Origin")
            result.httpBody = encodedForm(values)
        }
        return result
    }

    private func load(_ initial: URLRequest, generation current: UUID) async {
        guard current == generation, (active || preparing) else { return }
        busy = true
        failureKey = nil
        defer { if current == generation { busy = false } }
        var diagnosticStage = "request"
        do {
            var next = initial
            for _ in 0..<20 {
                guard current == generation, (active || preparing), let session = transport, let url = next.url,
                      configuration.trusted(url) else { throw AuthFailure.invalidResponse }
                cookies.removeAll { $0.expiresDate.map { $0 <= Date() } ?? false }
                let matching = cookies.filter {
                    let host = url.host ?? ""
                    let domain = $0.domain.hasPrefix(".") ? String($0.domain.dropFirst()) : $0.domain
                    return host == domain && (url.path == $0.path || url.path.hasPrefix($0.path.hasSuffix("/") ? $0.path : $0.path + "/"))
                }
                if !matching.isEmpty { next.setValue(HTTPCookie.requestHeaderFields(with: matching)["Cookie"], forHTTPHeaderField: "Cookie") }
                diagnosticStage = socialStarted ? "social_resume_request" : "prepare_request"
                let (data, response) = try await session.data(for: next)
                guard current == generation, (active || preparing) else { return }
                guard let http = response as? HTTPURLResponse, data.count < 2_000_000 else { throw AuthFailure.invalidResponse }
                logger.info("Authentication response status: \(http.statusCode, privacy: .public)")
                let headers = http.allHeaderFields.reduce(into: [String: String]()) { if let key = $1.key as? String, let value = $1.value as? String { $0[key] = value } }
                for cookie in HTTPCookie.cookies(withResponseHeaderFields: headers, for: url) {
                    let domain = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))
                    guard domain == configuration.origin.host else { continue }
                    cookies.removeAll { $0.name == cookie.name && $0.domain == cookie.domain && $0.path == cookie.path }
                    cookies.append(cookie)
                }
                if [301,302,303,307,308].contains(http.statusCode) {
                    guard let location = http.value(forHTTPHeaderField: "Location"), let target = URL(string: location, relativeTo: url)?.absoluteURL else { throw AuthFailure.invalidResponse }
                    if target.scheme == configuration.callback.scheme {
                        // AuthenticationModel verifies exact redirect, state, issuer and lifetime.
                        guard !preparing else { throw AuthFailure.invalidResponse }
                        finish(.success(target)); return
                    }
                    guard configuration.trusted(target) else { throw AuthFailure.invalidResponse }
                    if [307,308].contains(http.statusCode) { next.url = target; next.setValue(nil, forHTTPHeaderField: "Cookie") }
                    else { next = URLRequest(url: target) }
                    continue
                }
                if let socialBrowser, url.path == socialProvider.startPath, socialStarted {
                    guard http.statusCode == 200,
                          let payload = try JSONSerialization.jsonObject(with: data) as? [String: String],
                          let value = payload["continuation"], let authorization = URL(string: value) else { throw AuthFailure.invalidResponse }
                    let state = try Self.authorizationState(authorization, provider: socialProvider, configuration: configuration)
                    diagnosticStage = "social_system_browser"
                    let returned = try await socialBrowser.authenticateSocial(url: authorization, state: state)
                    guard current == generation, active else { return }
                    diagnosticStage = "social_return_validation"
                    next = URLRequest(url: try Self.socialReturn(returned, state: state, provider: socialProvider, configuration: configuration, callbackScheme: "co.guduu.mobile"))
                    continue
                }
                guard let html = String(data: data, encoding: .utf8) else { throw AuthFailure.invalidResponse }
                if html.contains("NODE_UNAUTHORIZED") { throw AuthFailure.nodeUnauthorized }
                guard [200,400,401,403,409,422,429].contains(http.statusCode) else { throw AuthFailure.serverUnavailable }
                if socialBrowser != nil, !socialStarted {
                    let document = try SwiftSoup.parse(html)
                    if let form = try document.select("form[action$='\(socialProvider.startPath)']").first() {
                        guard http.statusCode == 200,
                              let button = try form.select("button").first(), !button.hasAttr("disabled"),
                              try form.attr("method").lowercased() == "post",
                              let target = URL(string: try form.attr("action"), relativeTo: url)?.absoluteURL,
                              configuration.trusted(target), target.path == socialProvider.startPath else { throw AuthFailure.providerUnavailable }
                        var values: [String: String] = [:]
                        for input in try form.select("input[type=hidden]").array() {
                            let name = try input.attr("name")
                            guard !name.isEmpty, values[name] == nil else { throw AuthFailure.invalidResponse }
                            values[name] = try input.attr("value")
                        }
                        guard values["csrf"]?.isEmpty == false else { throw AuthFailure.invalidResponse }
                        values["mode"] = "login"; values["native_mobile"] = "1"
                        let action = NativeAuthPage.Action(id: socialProvider.rawValue, title: socialProvider.name, url: target, method: "POST", hidden: values, fields: [], resend: false)
                        next = request(action, values: values)
                        // Ask for an explicit continuation URL, not a rendered webpage.
                        next.setValue("application/json", forHTTPHeaderField: "Accept")
                        socialStarted = true; identifierSubmitted = true
                        continue
                    }
                }
                diagnosticStage = socialStarted ? "social_resume_form" : "prepare_form"
                if passkeyLogin && !passkeyAttempted,
                   let action = try NativeAuthPage.passkeyAction(html, at: url, configuration: configuration, registering: false) {
                    passkeyAttempted = true
                    next = try await passkeyRequest(action, registering: false, current: current)
                    continue
                }
                let parsed = try NativeAuthPage.parse(html, at: url, configuration: configuration)
                if passkeyLogin && !passkeyAttempted && parsed.step == .signIn { throw AuthFailure.providerUnavailable }
                if !identifierSubmitted, let entry = parsed.actions.first(where: { $0.fields.contains { $0.kind == "identifier" } }) {
                    if socialBrowser != nil { throw AuthFailure.providerUnavailable }
                    if preparing { preparedAction = entry; return }
                    identifierSubmitted = true
                    requestingCode = true
                    resendAfter = Date().addingTimeInterval(60)
                    var values = entry.hidden
                    for field in entry.fields where field.kind == "identifier" { values[field.name] = identifier }
                    next = request(entry, values: values)
                    continue
                }
                if !identifierSubmitted, parsed.actions.count == 1, let upstream = parsed.actions.first,
                   upstream.method == "GET", upstream.url.path.hasPrefix("/auth/upstream/authorize/") {
                    next = URLRequest(url: upstream.url)
                    continue
                }
                if preparing { return }
                requestingCode = false
                page = parsed
                return
            }
            throw AuthFailure.invalidResponse
        } catch {
            guard current == generation else { return }
            if preparing { preparedAction = nil; return }
            logger.error("Authentication failed at \(diagnosticStage, privacy: .public)")
            requestingCode = false
            // Unknown POST outcomes are never automatically retried.
            let failure = error as? AuthFailure ?? .network
            failureKey = failure.messageKey
            // Before the first form, return to the existing identifier view.
            // With a form, preserve its values and require an explicit resubmit.
            if page == nil { finish(.failure(failure)) }
        }
    }

    private func passkeyRequest(_ action: NativeAuthPage.Action, registering: Bool, current: UUID) async throws -> URLRequest {
        guard current == generation, active, let session = transport,
              action.url == configuration.origin.appendingPathComponent(registering ? "passkeys/register/finish" : "passkeys/login/finish") else { throw AuthFailure.invalidResponse }
        var values = action.hidden
        if registering { guard managingPasskeys, !identifier.isEmpty else { throw AuthFailure.invalidSession }; values["expected_number"] = identifier }
        var options = request(action, values: values)
        options.url = configuration.origin.appendingPathComponent(registering ? "passkeys/register/options" : "passkeys/login/options")
        options.setValue("application/json", forHTTPHeaderField: "Accept")
        let matching = cookies.filter { cookie in
            let domain = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))
            return domain == configuration.origin.host && (options.url!.path == cookie.path || options.url!.path.hasPrefix(cookie.path.hasSuffix("/") ? cookie.path : cookie.path + "/")) && (cookie.expiresDate.map { $0 > Date() } ?? true)
        }
        if !matching.isEmpty { options.setValue(HTTPCookie.requestHeaderFields(with:matching)["Cookie"], forHTTPHeaderField:"Cookie") }
        let (data, response) = try await session.data(for:options)
        guard current == generation, active else { throw AuthFailure.cancelled }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, data.count < 65536 else { throw AuthFailure.invalidResponse }
        let challenge = try JSONDecoder().decode(NativePasskeyOptions.self, from:data)
        try challenge.validate(host:configuration.origin.host ?? "", registering:registering)
        let credential = try await passkeyAuthorizer.authorize(options:challenge, registering:registering)
        guard current == generation, active else { throw AuthFailure.cancelled }
        values["challenge_id"] = challenge.challenge_id; values["credential"] = credential
        return request(action, values:values)
    }

    static func authorizationState(_ url: URL, provider: OutsideAccount, configuration: AuthConfiguration) throws -> String {
        guard let p = URLComponents(url: url, resolvingAgainstBaseURL: false),
              p.scheme == "https", p.host == provider.authorizationHost, p.port == nil,
              p.user == nil, p.password == nil, p.fragment == nil, p.path == provider.authorizationPath,
              let items = p.queryItems, Set(items.map(\.name)).count == items.count,
              items.first(where: { $0.name == "redirect_uri" })?.value == provider.callback(configuration).absoluteString,
              let state = items.first(where: { $0.name == "state" })?.value, !state.isEmpty, state.count <= 128 else { throw AuthFailure.invalidResponse }
        return state
    }

    static func socialReturn(_ url: URL, state: String, provider: OutsideAccount, configuration: AuthConfiguration, callbackScheme: String = "co.guduu.desktop.auth") throws -> URL {
        // Browsers may canonicalize an authority-only URL to a root slash.
        // Both spellings identify the same callback; other paths stay forbidden.
        let diagnostic = Logger(subsystem: "co.guduu.mobile", category: "NativeAuthentication")
        guard let p = URLComponents(url: url, resolvingAgainstBaseURL: false),
              p.scheme == callbackScheme, p.host == "social-callback", ["", "/"].contains(p.path),
              p.user == nil, p.password == nil, p.port == nil else {
            diagnostic.error("Social callback rejected: address")
            throw AuthFailure.invalidCallback
        }
        // Empty fragments carry no data. The fixed mobile marker deliberately
        // replaces provider-page fragments; arbitrary fragments stay forbidden.
        guard p.fragment == nil || p.fragment == "" || (callbackScheme == "co.guduu.mobile" && p.fragment == "guduu-auth-return") else {
            diagnostic.error("Social callback rejected: nonempty fragment")
            throw AuthFailure.invalidCallback
        }
        guard let items = p.queryItems, Set(items.map(\.name)).count == items.count,
              items.allSatisfy({ ["state", "code", "error"].contains($0.name) && ($0.value?.count ?? 0) <= 4096 }),
              items.first(where: { $0.name == "state" })?.value == state else {
            diagnostic.error("Social callback rejected: parameters")
            throw AuthFailure.invalidCallback
        }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty else { throw AuthFailure.invalidCallback }
        var target = URLComponents(url: provider.callback(configuration), resolvingAgainstBaseURL: false)!
        target.queryItems = items + [URLQueryItem(name: "native_return", value: "1")]
        // The server parses query parameters using form rules (+ means space).
        target.percentEncodedQuery = target.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        guard let result = target.url else { throw AuthFailure.invalidCallback }
        return result
    }

    private func finish(_ result: Result<URL, Error>) {
        guard let continuation = pending else { return }
        pending = nil
        generation = UUID()
        timeout?.cancel(); timeout = nil
        passkeyAuthorizer.cancel(); passkeyLogin = false; passkeyAttempted = false
        socialBrowser?.cancel(error: .cancelled); socialBrowser = nil; socialStarted = false
        transport?.invalidateAndCancel(); transport = nil
        cookies.removeAll(); identifier = ""
        active = false; busy = false; requestingCode = false; page = nil
        continuation.resume(with: result)
    }
}
