// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct AuthenticationRootView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var model = AuthenticationModel()
    @State private var connection = ServiceConnection()
    @State private var initialRestoreFinished = false
    /// The launch screen gives way to the sign-in page when the server takes this long.
    @State private var restoreSlow = false
    @State private var noticeClosed = false
    @State private var showSignOutConfirmation = false
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            // Keep the identifier screen and its loading indicator until a real
            // verification/consent form is available, avoiding an empty extra page.
            if model.nativeEmail.active && (model.nativeEmail.page != nil || model.nativeEmail.failureKey != nil) {
                NativeVerificationView(authentication: model.nativeEmail)
            } else if let account = model.account {
                LiveHomeView(authentication:model, account:account, onSignOut: { showSignOutConfirmation = true }, signOutBusy: model.isBusy)
                    .id(account.userID + "|" + account.deviceID)
                    .overlay(alignment: .top) { appNotice }
            } else if model.isCompletingSignIn {
                TerminalRestoreView(stage: 2)
            } else if model.isRestoring && !initialRestoreFinished && !restoreSlow {
                GuDuuLaunchView()
            } else {
                // A saved sign-in whose server does not answer also lands here, not on a dead end:
                // it is kept and retried, and another server can be chosen.
                TerminalLoginView(
                    onContinue: { try await model.login(identifier: $0) },
                    onProvider: { provider in Task { try? await model.login(with: provider) } },
                    providers: model.socialProviders,
                    signingInWith: model.signingInWith,
                    onPasskey: { Task { try? await model.loginWithPasskey() } },
                    passkeysAvailable: model.passkeysAvailable,
                    noticeKey: model.noticeKey,
                    externalErrorKey: model.errorKey,
                    externallyBusy: model.isBusy,
                    requestingCode: model.nativeEmail.requestingCode,
                    failureStage: model.loginFailureStage,
                    recovery: recovery
                )
            }
        }
        .tint(TerminalTheme.accent)
        .modifier(AuthAppearance())
        .background(TerminalTheme.background.ignoresSafeArea())
        .environment(\.serviceConnection, connection)
        .environment(\.retryServiceConnection, { await reconnect() })
        .task {
            await model.restore()
            initialRestoreFinished = true
            async let providers: Void = model.checkProviders()
            await model.prepareEmailLogin()
            await providers
        }
        .task {
            do { try await Task.sleep(for: .seconds(6)) } catch { return }
            restoreSlow = true
        }
        .onChange(of: connection.phase) { _, phase in if phase == .connected { noticeClosed = false } }
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            // A first check that failed is asked again soon, a few times, so a button does not
            // stay grey for half a minute; after that the usual pace.
            var soon = 3
            while !Task.isCancelled {
                await reconnect()
                let unanswered = model.account == nil && model.socialProviders == nil && soon > 0
                if unanswered { soon -= 1 }
                do { try await Task.sleep(for: .seconds(unanswered ? 4 : 30)) } catch { return }
            }
        }
        .onChange(of: model.errorKey) { _, key in
            if ServiceConnection.isConnectionFailure(key) { connection.failed() }
        }
        .onChange(of: model.isBusy) { _, busy in
            if !busy, model.recoveryRequired, ServiceConnection.isConnectionFailure(model.errorKey) { connection.failed() }
        }
        .onChange(of: model.nativeEmail.failureKey) { _, key in
            if ServiceConnection.isConnectionFailure(key) { connection.failed() }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active, !model.isBusy, model.account != nil {
                Task { await model.restore() }
            }
        }
        .guduuDialog(AuthCopy.localized("auth.signOutConfirm", language: language), isPresented: $showSignOutConfirmation, titleVisibility: .visible) {
            Button(AuthCopy.localized("auth.signOut", language: language), role: .destructive) { Task { await model.logout() } }
        }
    }
    private var recovery: SignInRecovery? {
        guard model.shouldShowSessionRecovery || (model.isRestoring && !initialRestoreFinished) else { return nil }
        return SignInRecovery(server: ServerChoice.shared.server?.name, errorKey: model.errorKey, busy: model.isBusy) {
            Task { await model.restore() }
        }
    }

    /// One place for problems that concern the whole app: a card below the header, not over it.
    @ViewBuilder private var appNotice: some View {
        let own = ServerChoice.shared.server
        Group {
            if model.recoveryRequired || connection.phase == .offline {
                if !noticeClosed {
                    ConnectionNotice(server: own?.name, busy: model.isBusy, onClose: { noticeClosed = true },
                        onSwitch: own == nil ? nil : { showSignOutConfirmation = true }) {
                        Task { if model.recoveryRequired { await model.retrySessionRefresh() }; await reconnect() }
                    }.transition(.opacity)
                }
            } else if let errorKey = model.errorKey, !ServiceConnection.isConnectionFailure(errorKey) {
                GuDuuNotice(text: AuthCopy.localized(errorKey, language: language), boxed: true, onClose: { model.errorKey = nil }) { EmptyView() }
            }
        }.frame(maxWidth: 460).shadow(color: .black.opacity(0.10), radius: 14, y: 5)
            .padding(.horizontal, 16).padding(.top, 88)
            .animation(.easeOut(duration: 0.2), value: noticeClosed)
            .accessibilityIdentifier("app.notice")
    }

    private func reconnect() async {
        await connection.check()
        // A failed first check would otherwise keep Google hidden on a self-hosted server.
        if connection.phase == .connected, model.account == nil, model.socialProviders == nil { await model.checkProviders() }
        guard connection.phase == .connected, model.recoveryRequired,
              !model.isBusy, !model.nativeEmail.active else { return }
        connection.phase = .checking
        // Restore session only; never replay registration, email or verification POSTs.
        await model.restore()
        if model.recoveryRequired { connection.failed() }
        else { connection.phase = .connected }
    }

}
