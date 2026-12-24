// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Native presentation of the existing passwordless identity entry screen.
/// The caller supplies the authentication action when transport is integrated.
struct LoginView: View {
    var onContinue: ((String) async throws -> Void)?
    var onSocialContinue: ((SocialProvider) async throws -> Void)?
    var noticeKey: String?
    var externalErrorKey: String?
    var externallyBusy = false

    @State private var identifier = ""
    @State private var isSubmitting = false
    @State private var validationKey: String?

    @State private var showingIntegrationNotice = false
    @State private var motionPaused = false
    @State private var language = "system"
    @FocusState private var identifierFocused: Bool
    @Environment(\.locale) private var systemLocale

    private var selectedLocale: Locale {
        language == "system" ? systemLocale : Locale(identifier: language)
    }

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    brandHeader
                    Spacer(minLength: 28)
                    welcome
                        .padding(.bottom, 30)
                    loginCard
                    Spacer(minLength: 28)
                    footer
                }
                .frame(maxWidth: 460)
                .frame(minHeight: max(0, geometry.size.height - 40), alignment: .top)
                .padding(.horizontal, 24)
                .padding(.vertical, 20)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .background { BinaryBackground(paused: motionPaused).ignoresSafeArea() }
        }
        .foregroundStyle(BrandTheme.body)
        .tint(BrandTheme.accent)
        .preferredColorScheme(.light)
        .environment(\.locale, selectedLocale)
        .guduuDialog("auth.previewTitle", isPresented: $showingIntegrationNotice) {
            Button("common.ok", role: .cancel) {}
        } message: {
            Text("auth.previewMessage")
        }
    }

    private var brandHeader: some View {
        HStack(spacing: 10) {
            Image("BrandMark")
                .resizable()
                .scaledToFit()
                .frame(width: 36, height: 36)
                .accessibilityHidden(true)
            Text(verbatim: "GuDuu OS")
                .font(.system(.title3, design: .default, weight: .semibold))
            Spacer()
            GuDuuMenu {
                Button { language = "system" } label: { Label("auth.systemLanguage", systemImage: language == "system" ? "checkmark" : "") }
                Button { language = "en" } label: { Label { Text(verbatim: "English") } icon: { Image(systemName: language == "en" ? "checkmark" : "") } }
                Button { language = "zh-Hans" } label: { Label("auth.chinese", systemImage: language == "zh-Hans" ? "checkmark" : "") }
            } label: {
                Image(systemName: "globe")
                    .font(.system(size: 20))
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("auth.language")
        }
    }

    private var welcome: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("auth.welcome")
                Text(verbatim: "GuDuu OS")
            }
            .font(.system(.largeTitle, design: .default, weight: .semibold))
            .foregroundStyle(BrandTheme.heading)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isHeader)

            Text("auth.tagline")
                .font(.body)
                .foregroundStyle(BrandTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var loginCard: some View {
        VStack(alignment: .leading, spacing: 20) {
            VStack(alignment: .leading, spacing: 10) {
                Text("auth.title")
                    .font(.system(.title2, design: .default, weight: .semibold))
                    .accessibilityAddTraits(.isHeader)
                Text("auth.identifierHelp")
                    .font(.subheadline)
                    .foregroundStyle(BrandTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            VStack(alignment: .leading, spacing: 8) {
                Text("auth.identifier")
                    .font(.subheadline.weight(.medium))
                TextField("auth.identifierPlaceholder", text: $identifier)
                    .font(.body)
                    .textContentType(.username)
                    .keyboardType(.emailAddress)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.continue)
                    .padding(.horizontal, 14)
                    .frame(minHeight: 50)
                    .background(.white, in: RoundedRectangle(cornerRadius: 6))
                    .overlay {
                        RoundedRectangle(cornerRadius: 6)
                            .stroke(identifierFocused ? BrandTheme.accent : BrandTheme.body.opacity(0.24), lineWidth: identifierFocused ? 2 : 1)
                    }
                    .focused($identifierFocused)
                    .disabled(isSubmitting || externallyBusy)
                    .accessibilityLabel("auth.identifier")
                    .accessibilityIdentifier("login.identifier")
                    .onSubmit { submit() }
                    .onChange(of: identifier) { _, _ in validationKey = nil }

                if let validationKey = validationKey ?? externalErrorKey {
                    Text(LocalizedStringKey(validationKey))
                        .font(.footnote)
                        .foregroundStyle(.red)
                        .accessibilityIdentifier("login.error")
                }
            }

            Button(action: submit) {
                HStack(spacing: 10) {
                    if isSubmitting { TerminalLoading(color: .white) }
                    Text(isSubmitting ? "auth.working" : "auth.continue")
                        .font(.body.weight(.semibold))
                }
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 50)
                .background(BrandTheme.accent, in: RoundedRectangle(cornerRadius: 6))
            }
            .buttonStyle(.plain)
            .disabled(isSubmitting || externallyBusy)
            .accessibilityIdentifier("login.continue")

            Text("auth.passwordless")
                .font(.footnote)
                .foregroundStyle(BrandTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)

            Text("auth.secureFlow")
                .font(.footnote)
                .foregroundStyle(BrandTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let noticeKey {
                Text(LocalizedStringKey(noticeKey)).font(.footnote).foregroundStyle(BrandTheme.secondary)
            }
            socialSignIn
        }
        .padding(24)
        .background(.white, in: RoundedRectangle(cornerRadius: 12))
        .overlay { RoundedRectangle(cornerRadius: 12).stroke(BrandTheme.body.opacity(0.08), lineWidth: 1) }
        .shadow(color: BrandTheme.heading.opacity(0.06), radius: 16, y: 6)
    }

    private var socialSignIn: some View {
        VStack(spacing: 12) {
            HStack(spacing: 12) {
                Rectangle().fill(BrandTheme.body.opacity(0.12)).frame(height: 1)
                Text("auth.or").font(.footnote).foregroundStyle(BrandTheme.secondary)
                Rectangle().fill(BrandTheme.body.opacity(0.12)).frame(height: 1)
            }
            .padding(.bottom, 2)

            Button { submitSocial(.google) } label: {
                HStack(spacing: 10) {
                    Image("GoogleMark")
                        .resizable().scaledToFit().frame(width: 20, height: 20)
                        .accessibilityHidden(true)
                    Text("auth.google").font(.body.weight(.medium))
                }
                .foregroundStyle(BrandTheme.heading)
                .frame(maxWidth: .infinity, minHeight: 50)
                .background(.white, in: RoundedRectangle(cornerRadius: 6))
                .overlay { RoundedRectangle(cornerRadius: 6).stroke(BrandTheme.body.opacity(0.24), lineWidth: 1) }
            }
            .accessibilityIdentifier("login.google")

            Button {} label: {
                HStack(spacing: 10) {
                    Image(systemName: "apple.logo")
                        .font(.system(size: 21)).accessibilityHidden(true)
                    Text("auth.appleLater").font(.body.weight(.medium))
                }
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 50)
                .background(.black, in: RoundedRectangle(cornerRadius: 6))
            }
            .accessibilityIdentifier("login.apple")
            .disabled(true)
            .opacity(0.45)
        }
        .buttonStyle(.plain)
        .disabled(isSubmitting || externallyBusy)
    }

    private func submitSocial(_ provider: SocialProvider) {
        guard !isSubmitting, !externallyBusy else { return }
        identifierFocused = false
        validationKey = nil
        guard let onSocialContinue else {
            showingIntegrationNotice = true
            return
        }
        isSubmitting = true
        Task { @MainActor in
            defer { isSubmitting = false }
            do {
                try await onSocialContinue(provider)
            } catch {
                validationKey = (error as? AuthFailure)?.messageKey ?? "auth.requestFailed"
            }
        }
    }

    private var footer: some View {
        VStack(spacing: 10) {
            Text("auth.footer")
                .font(.footnote)
            Text(verbatim: "© GUDUUOS INC.")
                .font(.caption2)
            Button {
                motionPaused.toggle()
            } label: {
                Label(motionPaused ? "auth.resumeMotion" : "auth.pauseMotion", systemImage: motionPaused ? "play.circle" : "pause.circle")
                    .font(.caption)
                    .frame(minHeight: 44)
            }
            .buttonStyle(.plain)
        }
        .foregroundStyle(BrandTheme.secondary)
        .frame(maxWidth: .infinity)
    }

    private func submit() {
        guard !isSubmitting, !externallyBusy else { return }
        let value = identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let isNumber = value.count == 12 && value.utf8.allSatisfy { (48...57).contains($0) }
        let isEmail = value.range(of: #"^[^\s@]+@[^\s@]+\.[^\s@]+$"#, options: .regularExpression) != nil
        guard value.count <= 254, isNumber || isEmail else {
            validationKey = "auth.invalidIdentifier"
            identifierFocused = true
            return
        }
        identifierFocused = false
        guard let onContinue else {
            showingIntegrationNotice = true
            return
        }
        isSubmitting = true
        Task { @MainActor in
            defer { isSubmitting = false }
            do {
                try await onContinue(value)
            } catch {
                validationKey = (error as? AuthFailure)?.messageKey ?? "auth.requestFailed"
            }
        }
    }
}

enum SocialProvider: String, Sendable {
    case google
    case apple
}

#Preview("Login - Chinese") {
    LoginView().environment(\.locale, Locale(identifier: "zh-Hans"))
}

#Preview("Login - English") {
    LoginView().environment(\.locale, Locale(identifier: "en"))
}

#Preview("Login - Accessibility") {
    LoginView()
        .environment(\.locale, Locale(identifier: "zh-Hans"))
        .environment(\.dynamicTypeSize, .accessibility2)
}
