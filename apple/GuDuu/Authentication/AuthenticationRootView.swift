// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct AuthenticationRootView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var model = AuthenticationModel()
    @State private var connection = ServiceConnection()
    @State private var initialRestoreFinished = false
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
                    .overlay(alignment: .top) {
                        if model.recoveryRequired {
                            // A failed background refresh keeps the account and retries with backoff;
                            // this lets the user retry now instead of waiting.
                            HStack(spacing: 10) {
                                Text(AuthCopy.interface("Couldn't refresh your session. Some requests may fail until it reconnects.", language: language))
                                    .font(.footnote).foregroundStyle(TerminalTheme.error)
                                Button(AuthCopy.interface("Try again", language: language)) { Task { await model.retrySessionRefresh() } }
                                    .font(.footnote.weight(.semibold)).disabled(model.isBusy)
                                    .accessibilityIdentifier("session.refresh.retry")
                            }.padding(12).background(TerminalTheme.background)
                        } else if let errorKey = model.errorKey, !ServiceConnection.isConnectionFailure(errorKey) {
                            Text(AuthCopy.localized(errorKey, language: language))
                                .font(.footnote).foregroundStyle(TerminalTheme.error).padding(12)
                                .background(TerminalTheme.background)
                        }
                    }
            } else if model.isCompletingSignIn {
                TerminalRestoreView(stage: 2)
            } else if model.isRestoring && !initialRestoreFinished {
                GuDuuLaunchView()
            } else if model.shouldShowSessionRecovery {
                TerminalSessionRecoveryView(errorKey: model.errorKey, busy: model.isBusy) {
                    Task { await model.restore() }
                }
            } else {
                TerminalLoginView(
                    onContinue: { try await model.login(identifier: $0) },
                    onGoogle: { Task { try? await model.loginWithGoogle() } },
                    googleAvailable: model.googleAvailable,
                    googleSigningIn: model.isGoogleSigningIn,
                    onPasskey: { Task { try? await model.loginWithPasskey() } },
                    passkeysAvailable: model.passkeysAvailable,
                    noticeKey: model.noticeKey,
                    externalErrorKey: model.errorKey,
                    externallyBusy: model.isBusy,
                    requestingCode: model.nativeEmail.requestingCode,
                    failureStage: model.loginFailureStage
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
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                await reconnect()
                do { try await Task.sleep(for: .seconds(30)) } catch { return }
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
    private func reconnect() async {
        await connection.check()
        // A failed first check would otherwise keep Google hidden on a self-hosted server.
        if connection.phase == .connected, model.account == nil, model.googleAvailable == nil { await model.checkProviders() }
        guard connection.phase == .connected, model.recoveryRequired,
              !model.isBusy, !model.nativeEmail.active else { return }
        connection.phase = .checking
        // Restore session only; never replay registration, email or verification POSTs.
        await model.restore()
        if model.recoveryRequired { connection.failed() }
        else { connection.phase = .connected }
    }

}
