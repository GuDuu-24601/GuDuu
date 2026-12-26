// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Renders only server-projected, allowlisted recovery actions.
struct ConversationConnectionCard: View {
    let model: HomeModel
    let card: NodeJSON
    @State private var notice: String?
    @State private var connecting = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private var gmail: Bool { card["provider"].text == "google" && card["service"].text == "gmail" && card["action"].text == "google_gmail_start" }
    private var workspaceService: String? {
        let service = card["service"].text
        return card["provider"].text == "google" && ["calendar", "drive"].contains(service) && card["action"].text == "google_" + service + "_start" ? service : nil
    }
    private var x: Bool { card["provider"].text == "x" && card["action"].text == "x_start" }
    private var externalService: String? {
        let id = card["provider"].text
        guard ["notion","dropbox","slack"].contains(id), card["service"].text == id,
              card["action"].text == id + "_start" else { return nil }
        return id
    }
    private func connectExternal(_ service: String) async -> Bool {
        switch service {
        case "notion":
            await model.connectNotion()
            return model.notionConnection["readable"].flag
        case "dropbox":
            await model.connectDropbox()
            return model.dropboxConnection["readable"].flag
        case "slack":
            await model.connectSlack()
            return model.slackConnection["readable"].flag
        default: return false
        }
    }
    private func localized(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    static func isUnavailable(_ card: NodeJSON) -> Bool {
        card["kind"].text == "capability_unavailable" &&
        ["not_implemented", "unavailable"].contains(card["status"].text) &&
        !card["available"].flag && card["action"].text.isEmpty &&
        (card["capability"].text.hasPrefix("planned.") || card["capability"].text.hasPrefix("device.") || card["capability"].text.hasPrefix("mcp.") || card["capability"].text == "system.arbitrary_control")
    }
    private var serviceTitle: String {
        workspaceService.map { "Google " + $0.capitalized } ?? externalService?.capitalized ?? (gmail ? "Gmail" : "X")
    }
    var body: some View {
        if Self.isUnavailable(card) {
            VStack(alignment: .leading, spacing: 12) {
                ChatCardHeader(title: AuthCopy.interface("Not available yet", language: language), symbol: "hourglass")
                Text(card["capability"].text == "system.arbitrary_control"
                      ? AuthCopy.interface("System control", language: language)
                      : card["capability"].text == "planned.ai_standalone_mailbox"
                      ? AuthCopy.interface("inline.ConversationConnectionCard.AI mailbox", language: language)
                      : String(card["name"].text.prefix(100)))
                    .font(ChatCardFont.title(17))
                Text(AuthCopy.interface("This feature is not available yet. It cannot be authorized or run. Existing tasks remain unchanged.", language: language))
                    .font(.subheadline).foregroundStyle(.secondary)
            }.frame(maxWidth: .infinity, alignment: .leading).conversationActionSurface()
                .accessibilityIdentifier("conversation.capability.unavailable")
        }

        if gmail || x || externalService != nil || workspaceService != nil {
            VStack(alignment: .leading, spacing: 12) {
                ChatCardHeader(title: serviceTitle, symbol: "link")
                Text(workspaceService.map { "Google " + $0.capitalized } ?? externalService.map { AuthCopy.interface("Connect ", language: language) + $0.capitalized } ?? (gmail ? AuthCopy.interface("Authorize Gmail reading", language: language) : AuthCopy.interface("Connect X", language: language)))
                    .font(ChatCardFont.title(17))
                Text(externalService != nil || workspaceService != nil ? AuthCopy.interface("Authorize access to read the content allowed by your account.", language: language) : gmail ? AuthCopy.interface("A Google connection does not grant Gmail access. Authorize mail reading to proceed.", language: language) : AuthCopy.interface("Authorize your X account to proceed.", language: language)).font(.subheadline).foregroundStyle(TerminalTheme.secondary)
                if card["available"].flag {
                    Button(connecting ? AuthCopy.interface("inline.ConversationConnectionCard.Connecting…", language: language) : AuthCopy.interface("Connect and authorize", language: language)) {
                        Task {
                            connecting = true; defer { connecting = false }
                            do {
                                if let externalService {
                                    let ready = await connectExternal(externalService)
                                    notice = ready ? AuthCopy.interface("Read access confirmed.", language: language) : AuthCopy.interface("Read access has not been confirmed.", language: language)
                                    return
                                }
                                if let workspaceService { try await model.authorizeGoogleService(action: "google_" + workspaceService + "_start") }
                                else if gmail { try await model.authorizeGmailSending(readOnly: true) }
                                else { await model.connectX() }
                                notice = AuthCopy.interface("Connection status refreshed.", language: language)
                            } catch { notice = AuthCopy.interface("Authorization was not completed. Try again.", language: language) }
                        }
                    }.buttonStyle(TerminalActionStyle(primary: true, card: true)).disabled(connecting || model.controlBusy)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                } else { Text(AuthCopy.interface("This service is not configured on the node.", language: language)) }
                if let notice { Text(notice).font(ChatCardFont.caption) }
            }.frame(maxWidth: .infinity, alignment: .leading).conversationActionSurface()
                .accessibilityIdentifier("conversation.connection.recovery")
        }
    }
}
