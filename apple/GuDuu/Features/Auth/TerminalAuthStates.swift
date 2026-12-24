// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// A moving block is an indeterminate wait indicator, never a percentage.
struct TerminalRestoreView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var stage: Int
    var preview = false
    @State private var demoStage = 0
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    private var current: Int { preview ? demoStage : stage }

    var body: some View {
        AdaptiveAuthLayout(preview:preview,singleColumn:true,introduction:"restore") { large, _ in
            VStack(alignment:.leading,spacing:24) {
                Text(AuthScreenCopy.text("restoring",language)).font(.system(size:large ? 40 : 30,weight:.semibold))
                AuthText("Restoring your session securely. Please wait.").font(.system(size:large ? 18 : 15)).foregroundStyle(.secondary).lineSpacing(5)
                TerminalLoading(AuthScreenCopy.text(current < 2 ? "reading" : "verifying", language))
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent).modifier(AuthAppearance())
        .task(id: scenePhase) {
            guard preview, scenePhase == .active else { return }
            if reduceMotion { demoStage = 2; return }
            // Offline demonstration only. Live progress always comes from restore().
            for next in 1...2 where demoStage < next {
                do { try await Task.sleep(for: .milliseconds(800)) } catch { return }
                demoStage = next
            }
        }
    }
}

/// Shown while the app opens and restores the saved session: the mark breathes in the middle,
/// the company name sits at the bottom. The system launch screen before it is the same plain colour.
struct GuDuuLaunchView: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var shown = false
    @State private var breathing = false
    var body: some View {
        GeometryReader { geometry in
            let side: CGFloat = geometry.size.width >= 600 ? 104 : 84
            ZStack {
                GuDuuAppCoin()
                    .frame(width: side, height: side)
                    .scaleEffect(breathing ? 1.06 : 0.96)
                    .opacity(shown ? 1 : 0)
                VStack {
                    Spacer()
                    Text("GUDUUOS").font(.system(size: 15, weight: .bold)).tracking(2.4)
                        .foregroundStyle(TerminalTheme.secondary).opacity(shown ? 1 : 0)
                        .padding(.bottom, 28)
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(TerminalTheme.background.ignoresSafeArea())
        .accessibilityElement(children: .ignore).accessibilityLabel("GuDuu")
        .onAppear {
            withAnimation(.easeOut(duration: 0.35)) { shown = true }
            guard !reduceMotion else { return }
            withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) { breathing = true }
        }
    }
}

/// A retained login awaiting verification is not a signed-out account.
struct TerminalSessionRecoveryView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let errorKey: String?
    let busy: Bool
    let retry: () -> Void
    var body: some View {
        AdaptiveAuthLayout(singleColumn: true, introduction: "restore") { large, _ in
            VStack(alignment: .leading, spacing: 24) {
                Text(AuthCopy.localized("auth.recovery.heading", language: language)).font(.system(size: large ? 40 : 30, weight: .semibold))
                Text(AuthCopy.localized("auth.recovery.retained", language: language)).font(.system(size: large ? 18 : 15)).foregroundStyle(.secondary)
                if let errorKey { Text(AuthCopy.localized(errorKey, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
                Button(action: retry) {
                    HStack { if busy { TerminalLoading(color: TerminalTheme.buttonInk) }; Text(AuthCopy.localized("auth.retry", language: language)) }.frame(maxWidth: .infinity).padding(.vertical, 12)
                }.buttonStyle(.borderedProminent).tint(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk).disabled(busy)
                    .accessibilityIdentifier("auth.recovery.retry")
            }
        }.foregroundStyle(TerminalTheme.ink).modifier(AuthAppearance())
    }
}

#if DEBUG
/// Local-only fixtures; never construct a production session or make requests.
struct TerminalAuthGallery: View {
    @State private var connection = ServiceConnection(preview: true)
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var resendAfter = Date().addingTimeInterval(60)
    @State private var selection = "Verification"
    private let cases = ["Verification", "Registration", "Authorization", "Error", "Loading", "Home"]
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                GuDuuPicker("Connection demo", selection: $connection.phase,
                            options: [(.unchecked, "demo / unchecked"), (.connected, "demo / connected"), (.offline, "demo / reconnect"), (.checking, "demo / connecting")])
            }
            GuDuuPicker("Preview", selection: $selection, options: cases.map { ($0, AuthCopy.text($0, language: language)) })
            if selection == "Loading" {
                TerminalRestoreView(stage: 0, preview: true)
            } else if selection == "Home" {
                HomePreviewView()

            } else {
                TerminalAuthStepView(page: fixture, resendAfter: resendAfter, preview: true)
                    .id(selection)
            }
        }.background(TerminalTheme.background).modifier(AuthAppearance())
            .environment(\.serviceConnection, connection)
    }

    private var fixture: NativeAuthPage {
        let origin = URL(string: "https://app.guduu.co")!
        if selection == "Authorization" {
            return NativeAuthPage(title: "Authorize GuDuu iOS", message: "Example permission: access this account’s messaging service. Actual permissions and terms come from the server.", error: nil,
                actions: [.init(id: "consent", title: "Agree and continue", url: origin.appendingPathComponent("auth/consent/preview"), method: "POST", hidden: [:], fields: [.init(name: "terms", label: "I agree to this authorization (preview example)", kind: "checkbox", value: "yes", required: true, readOnly: false)], resend: false)], legalLinks: [])
        }
        if selection == "Registration" {
            return NativeAuthPage(title: "Set up your profile", message: "Preview fields only. Actual registration fields are provided by your node.", error: nil,
                actions: [.init(id: "register", title: "Save and continue", url: origin.appendingPathComponent("login"), method: "POST", hidden: [:], fields: [.init(name: "display_name", label: "Nickname (example)", kind: "text", value: "", required: true, readOnly: false)], resend: false)], legalLinks: [])
        }
        return NativeAuthPage(title: "Enter your email verification code", message: "A code has been sent to your email. Use the latest code to verify.", error: selection == "Error" ? "The code is invalid or expired. Check it and try again." : nil,
            actions: [.init(id: "verify", title: "Verify and continue", url: origin.appendingPathComponent("login/verify"), method: "POST", hidden: [:], fields: [.init(name: "code", label: "verification_code", kind: "code", value: "", required: true, readOnly: false)], resend: false), .init(id: "resend", title: "resend_code", url: origin.appendingPathComponent("login/resend"), method: "POST", hidden: [:], fields: [], resend: true)], legalLinks: [])
    }
}
#Preview("認證界面集") { TerminalAuthGallery() }
#endif
