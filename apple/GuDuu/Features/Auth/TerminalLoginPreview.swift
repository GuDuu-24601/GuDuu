// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Shared terminal login presentation. Missing callbacks keep canvas previews offline.
struct TerminalLoginView: View {
    @State private var identifier = ""
    @State private var showNotice = false
    @FocusState private var inputFocused: Bool
    @AppStorage("guduu.auth.dark") private var isDark = true
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func copy(_ chinese: String, _ english: String, language override: String? = nil) -> String {
        AuthCopy.text(english, language: override ?? language)
    }

    var onContinue: ((String) async throws -> Void)?
    var onGoogle: (() -> Void)?
    var googleAvailable: Bool?
    /// The Google sheet is open over this page; its button spins until the sheet returns.
    var googleSigningIn = false
    var onPasskey: (() -> Void)?
    var passkeysAvailable = false
    var noticeKey: String?
    var failureStage: String?
    var externalErrorKey: String?
    @Environment(\.serviceConnection) private var connection
    var requestingCode: Bool
    var externallyBusy: Bool
    @State private var submitting = false
    @State private var validationKey: String?
    private var busy: Bool { submitting || externallyBusy }


    init(isDark: Bool = true, onContinue: ((String) async throws -> Void)? = nil,
         onGoogle: (() -> Void)? = nil, googleAvailable: Bool? = nil, googleSigningIn: Bool = false, onPasskey: (() -> Void)? = nil, passkeysAvailable: Bool = false, noticeKey: String? = nil,
         externalErrorKey: String? = nil, externallyBusy: Bool = false, requestingCode: Bool = false, failureStage: String? = nil) {
        _isDark = AppStorage(wrappedValue: isDark, "guduu.auth.dark")
        self.onContinue = onContinue
        self.onGoogle = onGoogle
        self.onPasskey = onPasskey
        self.passkeysAvailable = passkeysAvailable
        self.googleAvailable = googleAvailable
        self.googleSigningIn = googleSigningIn
        self.noticeKey = noticeKey
        self.externalErrorKey = externalErrorKey
        self.externallyBusy = externallyBusy
        self.requestingCode = requestingCode
        self.failureStage = failureStage
    }

    var body: some View {
        GeometryReader { geometry in
            let pad = geometry.size.width >= 600
            let column: CGFloat = pad ? 520 : .infinity
            VStack(spacing: 0) {
                TerminalAuthHeader(minimal: true).padding(.horizontal, 24).padding(.top, 8)
                ScrollView {
                    VStack(spacing: 0) {
                        Spacer(minLength: pad ? 48 : 24)
                        // The brand, title and promise sit in the middle; a moving mark replaces this later.
                        VStack(spacing: pad ? 20 : 16) {
                            GuDuuAppCoin()
                                .frame(width: pad ? 112 : 84, height: pad ? 112 : 84)
                                .padding(.bottom, pad ? 12 : 8)
                            Text(AuthScreenCopy.text("greeting", language))
                                .font(.system(size: pad ? 36 : 30, weight: .semibold, design: .serif))
                            Text(AuthScreenCopy.text("subtitle", language))
                                .font(.system(size: pad ? 20 : 17)).foregroundStyle(.secondary).lineSpacing(5)
                        }.multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: pad ? 520 : 340)
                        Spacer(minLength: pad ? 64 : 40)
                        signIn(pad: pad).frame(maxWidth: column)
                    }.padding(.horizontal, 24).padding(.bottom, 12)
                        .frame(maxWidth: .infinity, minHeight: max(0, geometry.size.height - 76))
                }.scrollDismissesKeyboard(.interactively).scrollBounceBehavior(.basedOnSize)
            }
        }
        .background(alignment: .top) { if Dawn.active { DawnHaze().frame(height: 430) } }
        .background(TerminalTheme.background.ignoresSafeArea())
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent).modifier(AuthAppearance())
        .onAppear { if !["zh-Hant", "en", "ja", "ko"].contains(language) { language = "zh-Hant" } }
        .environment(\.locale,Locale(identifier:language))
        .guduuDialog(copy("", "Preview"),isPresented:$showNotice) {
            Button(copy("", "Keep editing"),role:.cancel) {}
        } message: { Text(copy("", "This preview does not send codes or start third-party sign-in.")) }
    }
    /// A self-hosted server may have no Google sign-in; it is offered there only once confirmed.
    static func showsGoogle(available: Bool?, ownServer: Bool) -> Bool { !ownServer || available == true }

    /// Every way in, stacked at the bottom: Google, Apple, then email or GuDuu ID.
    @ViewBuilder private func signIn(pad: Bool) -> some View {
        let height: CGFloat = pad ? 60 : 54
        let font = Font.system(size: pad ? 18 : 17, weight: .semibold)
        VStack(spacing: 12) {
            Text(AuthScreenCopy.text("welcome", language)).font(.system(size: pad ? 16 : 14)).foregroundStyle(.secondary)
                .padding(.bottom, 4)
            if Self.showsGoogle(available: googleAvailable, ownServer: ServerChoice.shared.server != nil) {
                Button { if let onGoogle { onGoogle() } else { showNotice = true } } label: {
                    HStack(spacing: 10) {
                        if googleSigningIn { TerminalLoading(color: TerminalTheme.buttonInk) }
                        else {
                            Image("GoogleMark").resizable().scaledToFit().frame(width: 20, height: 20)
                            Text(copy("", "Continue with Google")).font(font)
                        }
                    }.frame(maxWidth: .infinity, minHeight: height)
                        .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
                }.buttonStyle(.plain).disabled(busy || connection?.phase == .offline || googleAvailable == false)
                    .opacity(googleAvailable == false ? 0.4 : 1).accessibilityIdentifier("login.google")
            }
            // Not available yet: grey and disabled until Apple sign-in ships.
            HStack(spacing: 8) {
                Image(systemName: "apple.logo")
                Text("Apple · " + copy("", "Coming soon")).font(font)
            }.frame(maxWidth: .infinity, minHeight: height).foregroundStyle(.secondary)
                .background(TerminalTheme.ink.opacity(0.06), in: Capsule()).opacity(0.6)
                .accessibilityLabel("Apple · " + copy("", "Coming soon"))
            HStack(spacing: 8) {
                TextField(copy("", "Email / 12-digit GuDuu ID"), text: $identifier)
                    .font(.system(size: pad ? 18 : 17)).keyboardType(.emailAddress).textContentType(.username)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .multilineTextAlignment(identifier.isEmpty && !inputFocused ? .center : .leading)
                    .focused($inputFocused).submitLabel(.go).onSubmit { submit() }.disabled(busy)
                    .accessibilityIdentifier("login.identifier")
                    .accessibilityLabel(copy("", "Email / 12-digit GuDuu ID"))
                // Spins only for an email sign-in; Google shows its own progress on its button.
                if !identifier.isEmpty || (busy && !googleSigningIn) {
                    Button { submit() } label: {
                        Group {
                            if busy && !googleSigningIn { TerminalLoading(color: TerminalTheme.buttonInk) }
                            else { Image(systemName: "arrow.right").font(.system(size: 16, weight: .semibold)) }
                        }.frame(width: height - 14, height: height - 14)
                            .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Circle())
                    }.buttonStyle(.plain).disabled(busy || connection?.phase == .offline)
                        .accessibilityLabel(copy("", busy ? (requestingCode ? "Sending code…" : "Connecting…") : "Continue"))
                        .accessibilityIdentifier("login.continue")
                }
            }.padding(.leading, 22).padding(.trailing, identifier.isEmpty && !(busy && !googleSigningIn) ? 22 : 7)
                .frame(maxWidth: .infinity, minHeight: height)
                .background(TerminalTheme.panel, in: Capsule())
                .overlay(Capsule().stroke(TerminalTheme.ink.opacity(inputFocused ? 0.35 : 0.14)))
                .animation(.easeOut(duration: 0.15), value: identifier.isEmpty)
            if let key = validationKey ?? externalErrorKey {
                Label(AuthCopy.localized(key, language: language), systemImage: "exclamationmark.circle")
                    .font(.system(size: 14)).foregroundStyle(TerminalTheme.error).accessibilityIdentifier("login.error")
            }
            if let noticeKey { Text(AuthCopy.localized(noticeKey, language: language)).font(.system(size: 14)).foregroundStyle(.secondary) }
            // The row keeps its place while the service check runs, so the page does not
            // jump when passkeys turn out to be available; it only fades in.
            Button { onPasskey?() } label: {
                Label(PasskeyCopy.text("login", language: language), systemImage: "person.badge.key")
                    .font(.system(size: pad ? 16 : 15, weight: .medium)).frame(minHeight: 40)
            }.buttonStyle(.plain).disabled(!passkeysAvailable || busy || connection?.phase == .offline)
                .opacity(passkeysAvailable ? 1 : 0)
                .animation(.easeOut(duration: 0.2), value: passkeysAvailable)
                .accessibilityHidden(!passkeysAvailable)
                .accessibilityIdentifier("login.passkey")
                .guduuHelp(PasskeyCopy.text("help", language: language))
            Text(LegalLinks.agreement(language: language))
                .font(.system(size: 13)).foregroundStyle(.secondary).tint(TerminalTheme.ink)
                .multilineTextAlignment(.center).lineSpacing(3).padding(.top, 4)
                .accessibilityIdentifier("login.legal")
            // Only for people who installed GuDuu themselves; GuDuu's own service is the default.
            if onContinue != nil { OwnServerEntry(language: language) }
            Text("© GUDUUOS INC.").font(.system(size: 11)).foregroundStyle(.secondary).padding(.top, 8)
        }
    }

    private func submit() {
        guard !busy, connection?.phase != .offline else { return }
        validationKey = nil
        let value = identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let isNumber = value.count == 12 && value.utf8.allSatisfy { (48...57).contains($0) }
        let isEmail = value.range(of: #"^[^\s@]+@[^\s@]+\.[^\s@]+$"#, options: .regularExpression) != nil
        guard value.count <= 254, isNumber || isEmail else {
            validationKey = "auth.invalidIdentifier"
            inputFocused = true
            return
        }
        inputFocused = false
        guard let onContinue else { showNotice = true; return }
        submitting = true
        Task { @MainActor in
            defer { submitting = false }
            do { try await onContinue(value) }
            catch { validationKey = (error as? AuthFailure) == .cancelled ? nil : (error as? AuthFailure)?.messageKey ?? "auth.requestFailed" }
        }
    }

}

#Preview("Terminal · 亮色登入") { TerminalLoginView(isDark: false) }
#Preview("Terminal · 暗色登入") { TerminalLoginView(isDark: true) }

/// The App icon itself (dark tile, green brackets), drawn with the system icon's rounded corners.
/// Used where the brand greets people: the sign-in page and the launch screen.
struct GuDuuAppCoin: View {
    var body: some View {
        GeometryReader { proxy in
            let side = min(proxy.size.width, proxy.size.height)
            Image("AppCoin").resizable().interpolation(.high).scaledToFit()
                .clipShape(RoundedRectangle(cornerRadius: side * 0.2237, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: side * 0.2237, style: .continuous)
                    .strokeBorder(Color.white.opacity(0.08), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.16), radius: side * 0.08, y: side * 0.04)
                .frame(width: side, height: side)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }.aspectRatio(1, contentMode: .fit).accessibilityLabel("GuDuu")
    }
}

/// Approved bracket-G vector mark; raster App icon is exported from the same geometry.
struct GuDuuTerminalMark: View {
    @Environment(\.colorScheme) private var colorScheme
    var ink: Color
    var accent: Color
    var signal: Color? = nil

    var body: some View {
        Image("TerminalBrand").renderingMode(colorScheme == .dark ? .original : .template)
            .resizable().scaledToFit().foregroundStyle(accent)
            .overlay {
                if let signal {
                    Image("TerminalBrand").renderingMode(.template).resizable().scaledToFit()
                        .foregroundStyle(signal)
                        .mask {
                            GeometryReader { proxy in
                                HStack(spacing: 0) {
                                    Rectangle().frame(width: proxy.size.width * 0.32)
                                    Spacer(minLength: 0)
                                    Rectangle().frame(width: proxy.size.width * 0.32)
                                }
                            }
                        }
                }
            }
    }
}

/// Decorative cursor; static for reduced motion, background scenes and active input.
struct TerminalCursor: View {
    var active = true
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var visible = true
    private var blinking: Bool { active && !reduceMotion && scenePhase == .active }

    var body: some View {
        Text("_").opacity(visible ? 1 : 0)
            .accessibilityHidden(true)
            .task(id: blinking) {
                visible = true
                guard blinking else { return }
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .milliseconds(600)) }
                    catch { return }
                    visible.toggle()
                }
            }
    }
}

/// Where the sign-in agreement links. One place, so documents managed on the server can replace these later.
enum LegalLinks {
    static let consumerTerms = URL(string: "https://www.guduu.co/terms/")!
    static let usagePolicy = URL(string: "https://www.guduu.co/usage-policy/")!
    static let privacy = URL(string: "https://www.guduu.co/privacy/")!

    /// The agreement sentence with its three documents linked and underlined.
    static func agreement(language: String) -> AttributedString {
        let template = AuthCopy.text("By continuing, you agree to GuDuu's [Consumer Terms](%1$@) and [Usage Policy](%2$@), and acknowledge its [Privacy Policy](%3$@).", language: language)
        let markdown = String(format: template, consumerTerms.absoluteString, usagePolicy.absoluteString, privacy.absoluteString)
        var text = (try? AttributedString(markdown: markdown)) ?? AttributedString(markdown)
        for run in text.runs where run.link != nil {
            text[run.range].underlineStyle = .single
            text[run.range].foregroundColor = TerminalTheme.ink
        }
        return text
    }
}
