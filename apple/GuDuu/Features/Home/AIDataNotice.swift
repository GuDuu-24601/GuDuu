// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// One general agreement about how GuDuu AI uses data, asked before the first Main AI message.
/// It names the outside AI providers; premium models such as Fable need no separate question.
struct AIDataNoticeRequest: Identifiable, Equatable {
    let policy: String
    /// The conversation whose waiting draft is sent after agreement; nil when opened from settings.
    var destination: String?
    var id: String { policy }
}

extension HomeModel {
    /// False for older nodes that do not publish the notice, so nothing is asked there.
    var needsAIDataNotice: Bool {
        let notice = ai["ai_data_notice"]
        return !notice["policy_version"].text.isEmpty && notice["accepted"] == .bool(false)
    }

    /// Shows the notice and returns true when Main AI must wait for an answer. The draft is kept.
    func waitForAIDataNotice(sending destination: String) -> Bool {
        guard needsAIDataNotice else { return false }
        aiDataNotice = AIDataNoticeRequest(policy: ai["ai_data_notice"]["policy_version"].text, destination: destination)
        return true
    }

    /// True only when the node confirms agreement to the exact version that was shown.
    func agreeToAIDataNotice(_ request: AIDataNoticeRequest) async -> Bool {
        if needsAIDataNotice, ai["ai_data_notice"]["policy_version"].text == request.policy {
            _ = await saveAIPreference(["action": .string("ai_data_consent"), "accepted": .bool(true),
                                        "policy_version": .string(request.policy)], revision: ai["revision"].text)
        }
        return ai["ai_data_notice"]["accepted"].flag && ai["ai_data_notice"]["policy_version"].text == request.policy
    }

    /// Sends the draft the person was already sending, unless they have moved elsewhere since.
    func resumeAfterAIDataNotice(_ request: AIDataNoticeRequest) async {
        guard let target = request.destination, target == destination, !needsAIDataNotice else { return }
        await send()
    }
}

/// Closing the notice is the same as "Not now": nothing is sent.
struct AIDataNoticeView: View {
    static let copyKeys = ["How GuDuu AI uses your data", "GuDuu AI needs your agreement before it answers.",
                           "Your messages, the files you add, and related memories and connected content are sent to AI services to answer you.",
                           "Data is processed by providers such as Google Cloud and Anthropic under their own rules. Some content may be kept for safety checks, usually for up to 30 days.",
                           "You can withdraw at any time in AI settings. GuDuu AI then stops.",
                           "AI models and data", "Privacy Policy", "Agree and continue", "Not now",
                           "Your answer was not saved. Close this and try again.",
                           "This server's administrator chose the AI model. Your data is processed by that model's provider under its own rules."]
    let language: String
    /// A self-hosted server uses its own model, so GuDuu's provider list does not apply.
    var ownServer = ServerChoice.shared.server != nil
    let agree: () async -> Bool
    var agreed: () -> Void = {}
    @Environment(\.dismiss) private var dismiss
    @State private var saving = false
    @State private var failed = false
    private func t(_ index: Int) -> String { AuthCopy.interface(Self.copyKeys[index], language: language) }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text(t(0)).font(.system(size: 22, weight: .medium)).accessibilityAddTraits(.isHeader)
                    Text(t(1)).font(.system(size: 14)).foregroundStyle(TerminalTheme.ink.opacity(0.7))
                    VStack(alignment: .leading, spacing: 14) {
                        point("text.bubble", t(2))
                        point("server.rack", t(ownServer ? 10 : 3))
                        point("arrow.uturn.backward", t(4))
                    }
                    if let terms = URL(string: "https://www.guduu.co/terms/ai-models/"), let privacy = URL(string: "https://www.guduu.co/privacy/") {
                        VStack(alignment: .leading, spacing: 4) {
                            if !ownServer { Link(t(5), destination: terms).frame(minHeight: 44) }
                            Link(t(6), destination: privacy).frame(minHeight: 44)
                        }.font(.system(size: 14, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                    }
                    if failed {
                        Text(t(9)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error)
                            .accessibilityIdentifier("ai.data.failed")
                    }
                }.padding(24).frame(maxWidth: 560, alignment: .leading).frame(maxWidth: .infinity)
            }
            VStack(spacing: 8) {
                Button {
                    saving = true
                    Task {
                        let saved = await agree()
                        saving = false
                        if saved { dismiss(); agreed() } else { failed = true }
                    }
                } label: {
                    HStack {
                        if saving { TerminalLoading(color: TerminalTheme.buttonInk) }
                        Text(t(7)); Spacer(); Image(systemName: "checkmark")
                    }.padding(.vertical, 8)
                }.buttonStyle(TerminalActionStyle(primary: true)).disabled(saving || failed)
                    .accessibilityIdentifier("ai.data.agree")
                Button { dismiss() } label: { Text(t(8)).frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle()) }
                    .font(.system(size: 14, weight: .medium)).disabled(saving)
                    .accessibilityIdentifier("ai.data.decline")
            }.padding(.horizontal, 24).padding(.vertical, 16).frame(maxWidth: 560)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .buttonStyle(TerminalControlStyle()).modifier(AuthAppearance())
            .interactiveDismissDisabled(saving)
            #if os(macOS)
            .frame(width: 480, height: 560)
            #endif
    }

    private func point(_ icon: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon).font(.system(size: 15)).foregroundStyle(TerminalTheme.accent).frame(width: 24).accessibilityHidden(true)
            Text(text).font(.system(size: 14)).fixedSize(horizontal: false, vertical: true)
        }
    }
}
