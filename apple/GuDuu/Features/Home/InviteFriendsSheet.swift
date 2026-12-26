// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// What a friend receives: where to get GuDuu, and the number that adds the sender.
struct FriendInvitation {
    static let site = "https://www.guduu.co/"
    let number: String
    let language: String

    var text: String {
        number.isEmpty ? AuthCopy.format("Join me on GuDuu: %@", language: language, Self.site)
            : AuthCopy.format("Join me on GuDuu: %@\nMy GuDuu number: %@", language: language, Self.site, number)
    }
    private var encoded: String {
        text.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-._~"))) ?? ""
    }
    var messages: URL? { URL(string: "sms:&body=" + encoded) }
    var whatsApp: URL? { URL(string: "https://wa.me/?text=" + encoded) }
}

/// Opened from the top bar. Nothing is sent until the user finishes in the app they picked.
struct InviteFriendsSheet: View {
    let number: String
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var copied = ""
    @State private var showCode = false
    private var invitation: FriendInvitation { FriendInvitation(number: number, language: language) }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }

    var body: some View {
        ScrollView {
            VStack(spacing: 24) {
                HStack(spacing: 14) {
                    ForEach([GuDuuExpression.idea, .happy, .celebrating], id: \.self) { GuDuuFaceView(expression: $0, diameter: 84) }
                }.padding(.top, 12).accessibilityHidden(true)
                if !number.isEmpty { numberRow }
                Text(t(number.isEmpty ? "Send friends the link to get GuDuu." : "Friends can get GuDuu from the link, then add you with this number."))
                    .font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary)
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                Divider()
                ViewThatFits(in: .horizontal) {
                    destinations
                    ScrollView(.horizontal, showsIndicators: false) { destinations }
                }
            }.padding(.horizontal, 24).padding(.bottom, 24).frame(maxWidth: 560).frame(maxWidth: .infinity)
        }.scrollBounceBehavior(.basedOnSize)
            .safeAreaInset(edge: .top, spacing: 0) { title }
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .presentationDetents([.height(440), .large]).presentationDragIndicator(.visible)
            .sheet(isPresented: $showCode) { SocialMyCode(number: number) }
    }

    private var title: some View {
        Text(t("Invite friends")).font(.system(size: 18, weight: .semibold)).frame(maxWidth: .infinity)
            .overlay(alignment: .trailing) {
                Button { dismiss() } label: { TerminalControlIcon(symbol: "xmark") }
                    .buttonStyle(TerminalControlStyle()).dawnCircle()
                    .accessibilityLabel(HomeCopy.text("Close", language: language)).accessibilityIdentifier("invite.close")
            }.padding(.horizontal, 20).padding(.top, 24).padding(.bottom, 8)
    }

    private var numberRow: some View {
        Button { copy(number, as: "number") } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(t("My GuDuu number")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                    Text(number).font(.system(size: 20, weight: .semibold, design: .monospaced)).lineLimit(1).minimumScaleFactor(0.7)
                }
                Spacer(minLength: 8)
                Label(t(copied == "number" ? "Copied" : "Copy"), systemImage: copied == "number" ? "checkmark" : "doc.on.doc")
                    .font(.system(size: 14, weight: .medium)).foregroundStyle(TerminalTheme.accent)
            }.padding(.horizontal, 18).padding(.vertical, 14).contentShape(Rectangle())
                .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 20))
                .overlay(RoundedRectangle(cornerRadius: 20).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
        }.buttonStyle(.plain).accessibilityIdentifier("invite.number")
    }

    private var destinations: some View {
        HStack(alignment: .top, spacing: 12) {
            destination(t("Share"), "square.and.arrow.up") { GuDuuShare.present([invitation.text]) }
            destination(t("Messages"), "message") { if let url = invitation.messages { openURL(url) } }
            destination("WhatsApp", "phone.bubble") { if let url = invitation.whatsApp { openURL(url) } }
            destination(t(copied == "text" ? "Copied" : "Copy"), copied == "text" ? "checkmark" : "link") { copy(invitation.text, as: "text") }
            if !number.isEmpty { destination(t("QR code"), "qrcode") { showCode = true } }
        }
    }
    private func destination(_ title: String, _ symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 8) {
                Image(systemName: symbol).font(.system(size: 20)).frame(width: 52, height: 52)
                    .background(TerminalTheme.selection, in: Circle())
                Text(title).font(.system(size: 12)).lineLimit(1).minimumScaleFactor(0.8)
            }.frame(width: 58).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("invite." + symbol)
    }
    private func copy(_ value: String, as kind: String) {
        UIPasteboard.general.string = value
        copied = kind
        UIAccessibility.post(notification: .announcement, argument: t("Copied"))
    }
}
