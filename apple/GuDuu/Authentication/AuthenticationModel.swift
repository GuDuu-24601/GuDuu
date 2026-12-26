// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation

@MainActor @Observable
final class AuthenticationModel {
    private(set) var account: AuthSession?
    private(set) var isRestoring = true
    private(set) var restoreStage = 0
    private(set) var isCompletingSignIn = false
    /// The outside account whose sign-in sheet is open, if any.
    private(set) var signingInWith: OutsideAccount?
    private(set) var isBusy = false
    private(set) var recoveryRequired = false
    var shouldShowSessionRecovery: Bool { account == nil && recoveryRequired }
    /// nil until the server has answered.
    private(set) var socialProviders: Set<OutsideAccount>?
    private(set) var passkeysAvailable = false
    private(set) var loginFailureStage: String?
    private var loginStage = "prepare"
    var errorKey: String?
    var noticeKey: String?
    private let api: AuthAPI
    private let store: CredentialStore
    let nativeEmail: NativeEmailAuthentication
    private let browser = SystemAuthentication()
    private struct PreparedSignIn {
        let metadata: AuthMetadata
        let registration: ClientRegistration
        let attempt: AuthorizationAttempt
        let url: URL
        let language: String
    }
    private var preparation: Task<PreparedSignIn?, Never>?
    private var refreshTimer: Task<Void, Never>?
    /// Consecutive failed refreshes of a signed-in session, and when the next automatic
    /// attempt may run. A user action (`retrySessionRefresh`) skips the wait.
    private(set) var refreshFailures = 0
    private var refreshRetryAt: Date?
    var refreshBackingOff: Bool { (refreshRetryAt ?? .distantPast) > Date() }
    private var operationID = UUID()
    private var signingOut = false

    init(api: AuthAPI = AuthAPI(), store: CredentialStore = CredentialStore(), nativeEmail: NativeEmailAuthentication = NativeEmailAuthentication()) {
        self.api = api
        self.store = store
        self.nativeEmail = nativeEmail
    }

    func prepareEmailLogin() async {
        guard account == nil, !isBusy, preparation == nil else { return }
        let task = Task<PreparedSignIn?, Never> { [self] in
            do {
                // Only an already registered installation is warmed. First install
                // still registers its OAuth client after the explicit login tap.
                guard let registration = try store.load(ClientRegistration.self,account:"client"),
                      registration.issuer == api.configuration.issuer,
                      registration.callback == api.configuration.callback else { return nil }
                let metadata = try await api.metadata()
                let attempt = try AuthorizationAttempt()
                let language = AuthCopy.language
                let url = try attempt.authorizationURL(endpoint:metadata.authorization_endpoint,clientID:registration.clientID,configuration:api.configuration,language:language)
                await nativeEmail.prepare(url:url)
                return PreparedSignIn(metadata:metadata,registration:registration,attempt:attempt,url:url,language:language)
            } catch { return nil }
        }
        preparation = task
        _ = await task.value
    }

    func login(identifier: String? = nil, provider: OutsideAccount? = nil, passkey: Bool = false) async throws {
        guard !isBusy else { throw AuthFailure.busy }
        isBusy = true
        signingInWith = provider
        errorKey = nil
        noticeKey = nil
        loginFailureStage = nil; loginStage = "prepare"
        let operation = UUID()
        operationID = operation
        defer { if operationID == operation { isBusy = false; isCompletingSignIn = false; signingInWith = nil } }
        do {
            let warmed = await preparation?.value
            preparation = nil
            try ensureCurrent(operation)
            let context: PreparedSignIn
            if let warmed, identifier != nil, warmed.language == AuthCopy.language,
               Date().timeIntervalSince(warmed.attempt.createdAt) < 120 {
                context = warmed
            } else {
                let metadata = try await api.metadata()
                let registration = try await client(metadata)
                try ensureCurrent(operation)
                let attempt = try AuthorizationAttempt()
                let url = try attempt.authorizationURL(endpoint: metadata.authorization_endpoint,
                    clientID: registration.clientID, configuration: api.configuration, language: AuthCopy.language)
                context = PreparedSignIn(metadata:metadata,registration:registration,attempt:attempt,url:url,language:AuthCopy.language)
            }
            let metadata = context.metadata, registration = context.registration
            let attempt = context.attempt, url = context.url
            guard let scheme = api.configuration.callback.scheme else { throw AuthFailure.invalidResponse }
            loginStage = "authorization"
            let callback: URL
            if passkey {
                callback = try await nativeEmail.authenticate(url: url, identifier: "", passkey: true)
            } else if let provider {
                callback = try await nativeEmail.authenticate(url: url, identifier: "", socialBrowser: browser, provider: provider)
            } else if let identifier {
                callback = try await nativeEmail.authenticate(url: url, identifier: identifier)
            } else {
                callback = try await browser.authenticate(url: url, callbackScheme: scheme)
            }
            try ensureCurrent(operation)
            isCompletingSignIn = true
            loginStage = "callback"
            let code = try attempt.code(from: callback, configuration: api.configuration)
            loginStage = "token_exchange"
            let tokens = try await api.exchange(code: code, attempt: attempt, client: registration, metadata: metadata)
            let provisional = AuthSession(clientID: registration.clientID, issuer: metadata.issuer,
                userID: "", deviceID: attempt.deviceID, accessToken: tokens.access_token,
                refreshToken: tokens.refresh_token, expiresAt: Date())
            let saved: AuthSession
            do {
                try ensureCurrent(operation)
                loginStage = "token_validation"
                try tokens.validate(deviceID: attempt.deviceID)
                loginStage = "account_request"
                let identity = try await api.whoami(token: tokens.access_token)
                try ensureCurrent(operation)
                loginStage = "account_validation"
                try identity.validate(deviceID: attempt.deviceID)
                saved = AuthSession(clientID: registration.clientID, issuer: metadata.issuer,
                    userID: identity.user_id, deviceID: identity.device_id, accessToken: tokens.access_token,
                    refreshToken: tokens.refresh_token, expiresAt: Date().addingTimeInterval(tokens.expires_in))
                loginStage = "session_save"
                try store.save(saved, account: api.configuration.keychainAccount("session"))
            } catch {
                try? await api.revoke(provisional, metadata: metadata)
                throw error
            }
            account = saved
            recoveryRequired = false
            resetRefreshBackoff()
            scheduleRefresh(saved)
        } catch {
            if operationID == operation {
                // A reinstalled server no longer knows the client this device registered, and its sign-in
                // page then refuses it. Forget the saved client so that starting again registers a new one.
                if loginStage == "authorization", [.invalidResponse, .invalidCallback].contains(error as? AuthFailure) {
                    try? store.remove(account: api.configuration.keychainAccount("client"))
                }
                loginFailureStage = (error as? AuthFailure) == .cancelled ? nil : loginStage
                errorKey = (error as? AuthFailure) == .cancelled ? nil : (error as? AuthFailure ?? .network).messageKey
            }
            throw error
        }
    }

    func restore() async {
        guard !isBusy else { return }
        isBusy = true
        isRestoring = true
        restoreStage = 0
        let operation = UUID()
        operationID = operation
        defer {
            if operationID == operation { isBusy = false; isRestoring = false }
        }
        do {
            guard var saved = try store.load(AuthSession.self, account: api.configuration.keychainAccount("session")) else {
                account = nil
                recoveryRequired = false
                return
            }
            restoreStage = 1
            guard saved.issuer == api.configuration.issuer, !saved.clientID.isEmpty,
                  !saved.accessToken.isEmpty else { throw AuthFailure.invalidSession }
            restoreStage = 2
            var refreshed = false
            if saved.expiresAt.timeIntervalSinceNow < 60 {
                let metadata = try await api.metadata()
                let fresh = try await api.refresh(saved, metadata: metadata)
                try ensureCurrent(operation)
                try fresh.validate(deviceID: saved.deviceID)
                saved = AuthSession(clientID: saved.clientID, issuer: saved.issuer, userID: saved.userID,
                    deviceID: saved.deviceID, accessToken: fresh.access_token,
                    refreshToken: fresh.refresh_token ?? saved.refreshToken,
                    expiresAt: Date().addingTimeInterval(fresh.expires_in))
                // Save a rotated refresh token before a subsequent network request can fail.
                // The account is not exposed until the authoritative identity check passes.
                try store.save(saved, account: api.configuration.keychainAccount("session"))
                refreshed = true
            }
            let identity: MatrixIdentity
            do {
                identity = try await api.whoami(token: saved.accessToken)
            } catch AuthFailure.invalidSession where !refreshed && saved.refreshToken != nil {
                // An access token can expire server-side before the local timestamp.
                // Try the refresh grant once; never retry a revoked refresh grant.
                let metadata = try await api.metadata()
                let fresh = try await api.refresh(saved, metadata: metadata)
                try ensureCurrent(operation)
                try fresh.validate(deviceID: saved.deviceID)
                saved = AuthSession(clientID: saved.clientID, issuer: saved.issuer, userID: saved.userID,
                    deviceID: saved.deviceID, accessToken: fresh.access_token,
                    refreshToken: fresh.refresh_token ?? saved.refreshToken,
                    expiresAt: Date().addingTimeInterval(fresh.expires_in))
                try store.save(saved, account: api.configuration.keychainAccount("session"))
                identity = try await api.whoami(token: saved.accessToken)
            }
            try ensureCurrent(operation)
            try identity.validate(deviceID: saved.deviceID, expectedUser: saved.userID)
            restoreStage = 3
            account = saved
            errorKey = nil
            recoveryRequired = false
            resetRefreshBackoff()
            scheduleRefresh(saved)
        } catch {
            guard operationID == operation else { return }
            let failure = error as? AuthFailure ?? .network
            errorKey = failure.messageKey
            if failure == .invalidSession {
                // An expired or revoked session always returns to sign-in.
                account = nil
                refreshTimer?.cancel(); resetRefreshBackoff()
                do { try store.remove(account: api.configuration.keychainAccount("session")); recoveryRequired = false }
                catch { errorKey = AuthFailure.keychain.messageKey; recoveryRequired = true }
            } else {
                // Keep credentials after an outage and require a retry, not a new account.
                recoveryRequired = true
                if account != nil {
                    // A signed-in session retries in the background with a bounded backoff
                    // instead of waiting for the next connection check.
                    refreshFailures += 1
                    let delay = Self.refreshRetryDelay(failures: refreshFailures)
                    refreshRetryAt = Date().addingTimeInterval(delay)
                    scheduleRestore(after: delay)
                }
            }
        }
    }

    func logout() async {
        guard !isBusy, !signingOut else { return }
        signingOut = true
        defer { signingOut = false }
        // Best effort: an outage or recovery state must never keep the account on the device.
        // A revoked session also loses its pushers server-side.
        await PhoneNotifications.shared.beforeLogout(serverReachable: !recoveryRequired)
        isBusy = true
        operationID = UUID()
        refreshTimer?.cancel()
        resetRefreshBackoff()
        browser.cancel()
        defer { isBusy = false }
        do {
            let saved = try store.load(AuthSession.self, account: api.configuration.keychainAccount("session"))
            try store.remove(account: api.configuration.keychainAccount("session"))
            // Mac terminal pairing secrets must not outlive the signed-in account.
            MobileCLIClient.removeAllTokens()
            account = nil
            recoveryRequired = false
            errorKey = nil
            noticeKey = nil
            guard let saved else { return }
            do {
                let metadata = try await api.metadata()
                try await api.revoke(saved, metadata: metadata)
                noticeKey = "auth.signedOut"
            } catch {
                noticeKey = "auth.localSignOutOnly"
            }
        } catch {
            errorKey = AuthFailure.keychain.messageKey
        }
    }

    func checkProviders() async {
        // A failed check keeps the last answer; the sign-in page asks again while there is none.
        if let accepted = try? await api.socialProviders() { socialProviders = accepted }
        if let available = try? await api.passkeysAvailable() { passkeysAvailable = available }
    }
    func loginWithPasskey() async throws {
        guard passkeysAvailable else { throw AuthFailure.providerUnavailable }
        try await login(passkey: true)
    }
    func login(with provider: OutsideAccount) async throws {
        if socialProviders == nil { await checkProviders() }
        guard socialProviders?.contains(provider) != false else { errorKey = AuthFailure.providerUnavailable.messageKey; throw AuthFailure.providerUnavailable }
        try await login(provider: provider)
    }

    /// Refresh before a credential-bearing request; never use a stale account after sign-out.
    /// A failed background refresh does not fail requests whose access token is still valid,
    /// and requests do not each start a new refresh while the retry is backing off.
    func currentSession(expectedUser: String) async throws -> AuthSession {
        guard account?.userID == expectedUser else { throw AuthFailure.invalidSession }
        if let saved = account, saved.expiresAt.timeIntervalSinceNow < 60 {
            let usable = saved.expiresAt.timeIntervalSinceNow > 5
            if !(usable && (isBusy || refreshBackingOff)) {
                while isBusy {
                    try await Task.sleep(for: .milliseconds(100))
                    guard account?.userID == expectedUser else { throw AuthFailure.invalidSession }
                }
                if (account?.expiresAt.timeIntervalSinceNow ?? 0) < 60, !refreshBackingOff { await restore() }
            }
        }
        guard let value = account, value.userID == expectedUser else { throw AuthFailure.invalidSession }
        // An expired token while a refresh is still being retried is a connection problem
        // (retry or reconnect), not a reason to discard the account.
        guard value.expiresAt > Date() else { throw recoveryRequired ? AuthFailure.network : AuthFailure.invalidSession }
        return value
    }

    /// User-initiated retry after a failed refresh: skips the backoff wait, never re-signs in.
    func retrySessionRefresh() async {
        guard account != nil else { return }
        refreshRetryAt = nil
        await restore()
    }

    private func client(_ metadata: AuthMetadata) async throws -> ClientRegistration {
        if let saved = try store.load(ClientRegistration.self, account: api.configuration.keychainAccount("client")),
           saved.issuer == api.configuration.issuer, saved.callback == api.configuration.callback {
            return saved
        }
        let registered = try await api.register(metadata: metadata)
        try store.save(registered, account: api.configuration.keychainAccount("client"))
        return registered
    }

    private func ensureCurrent(_ operation: UUID) throws {
        guard operationID == operation, !Task.isCancelled else { throw AuthFailure.cancelled }
    }

    /// Refresh a minute early for normal tokens. Short-lived tokens (about a minute or less)
    /// refresh at three quarters of their remaining life instead of every five seconds.
    nonisolated static func refreshDelay(remaining: TimeInterval) -> TimeInterval {
        guard remaining.isFinite, remaining > 0 else { return 5 }
        return remaining > 120 ? remaining - 60 : max(5, remaining * 0.75)
    }

    /// Backoff after a failed refresh of a signed-in session: 5, 10, 20, 40, then every 60 seconds.
    nonisolated static func refreshRetryDelay(failures: Int) -> TimeInterval {
        min(60, 5 * pow(2, Double(min(max(failures, 1), 8) - 1)))
    }

    private func resetRefreshBackoff() { refreshFailures = 0; refreshRetryAt = nil }

    private func scheduleRefresh(_ session: AuthSession) {
        scheduleRestore(after: Self.refreshDelay(remaining: session.expiresAt.timeIntervalSinceNow))
    }

    private func scheduleRestore(after interval: TimeInterval) {
        refreshTimer?.cancel()
        refreshTimer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(interval)) } catch { return }
            await self?.restore()
        }
    }
}
