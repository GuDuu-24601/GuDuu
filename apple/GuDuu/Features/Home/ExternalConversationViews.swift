// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Start an external conversation by a full ID on another server. Shown only when this
/// node's federation is on; the notice says what leaving GuDuu's server means.
struct HomeExternalStart: View {
    let model: HomeModel
    let onOpen: () -> Void
    @State private var input = ""
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var valid: Bool { HomeFederation.externalUser(input, me: model.userID) != nil }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text(t("Enter the full ID of someone on another GuDuu or Matrix server."))
                    .font(.subheadline).foregroundStyle(.secondary)
                TextField(t("e.g. @name:example.com"), text: $input)
                    .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.emailAddress)
                    .padding(12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                    .disabled(model.socialBusy).accessibilityIdentifier("external.id")
                ExternalConversationNotice(language: language)
                if let federation = model.federation, federation.mode == "allowlist" {
                    Text(t("This server only connects to: ") + federation.servers.joined(separator: ", "))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Button {
                    Task { if await model.startExternal(input) != nil { onOpen() } }
                } label: {
                    Text(model.socialBusy ? t("Connecting…") : t("Start conversation")).frame(maxWidth: .infinity, minHeight: 48)
                }
                .buttonStyle(TerminalActionStyle(primary: true)).disabled(model.socialBusy || !valid)
                .accessibilityIdentifier("external.start")
                if let error = model.socialError {
                    Text(AuthCopy.interface(error, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error)
                        .fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("external.error")
                }
            }.padding(24)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(TerminalSheetNavigation(title: t("Chat with another server")))
            .onAppear { model.socialError = nil }
    }
}

/// What everyone should know before and during an external conversation.
struct ExternalConversationNotice: View {
    let language: String
    var body: some View {
        Label {
            Text(AuthCopy.interface("Messages here are kept on every server taking part and cannot be withdrawn from them. AI avatars and your personal AI do not take part.", language: language))
                .fixedSize(horizontal: false, vertical: true)
        } icon: { Image(systemName: "globe") }
            .font(.footnote).foregroundStyle(.secondary)
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            .accessibilityIdentifier("external.notice")
    }
}
