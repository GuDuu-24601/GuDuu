// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

// MARK: - Native Proactive Briefing Banner (Home Main AI Chat)

struct NativeProactiveBriefingBanner: View {
    let model: HomeModel
    let language: String

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    private var openCount: Int { Int(model.supervisorSystem["briefing"]["open_count"].number) }
    private var urgentCount: Int { Int(model.supervisorSystem["briefing"]["urgent_count"].number) }
    private var watchedCount: Int { Int(model.supervisorSystem["briefing"]["watched_count"].number) }
    private var pendingEscalations: Int { Int(model.authoritySystem["pending_count"].number) }
    private var proactiveEnabled: Bool {
        model.supervisorSystem["policy"] == .null || model.supervisorSystem["policy"]["proactive_briefings"].flag
    }

    var body: some View {
        Group {
            if proactiveEnabled && (openCount > 0 || pendingEscalations > 0) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 8) {
                        Image(systemName: "sparkle")
                            .foregroundStyle(TerminalTheme.accent)
                        Text(AuthCopy.format("format.MainAIControlViews.1", language: language, String(describing: openCount), String(describing: pendingEscalations)))
                        .font(.system(size: 13, weight: .semibold))
                        Spacer(minLength: 4)
                        if urgentCount > 0 {
                            Text(AuthCopy.format("format.MainAIControlViews.2", language: language, String(describing: urgentCount)))
                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                .padding(.horizontal, 7).padding(.vertical, 2)
                                .background(TerminalTheme.error.opacity(0.15), in: Capsule())
                                .foregroundStyle(TerminalTheme.error)
                        }
                    }

                    ForEach(Array(model.supervisorSystem["briefing"]["highlights"].items.prefix(3).enumerated()), id: \.offset) { _, item in
                        Text("• \(item["source_label"].text.nonempty ?? item["room_id"].text): \(item["title"].text)")
                            .font(.system(size: 12))
                            .foregroundStyle(TerminalTheme.ink.opacity(0.75))
                            .lineLimit(2)
                    }

                    HStack(spacing: 10) {
                        let prompt = model.supervisorSystem["briefing"]["discuss_prompt"].text
                        if !prompt.isEmpty {
                            Button {
                                model.discussBriefingInMainAI(prompt)
                            } label: {
                                Text(AuthCopy.interface("Discuss with Main AI", language: language))
                                    .font(.system(size: 12, weight: .semibold))
                                    .padding(.horizontal, 12).padding(.vertical, 6)
                                    .background(TerminalTheme.button, in: Capsule())
                                    .foregroundStyle(TerminalTheme.buttonInk)
                            }
                        }
                        Button {
                            Task { await model.scanSupervisorNow() }
                        } label: {
                            Text(AuthCopy.format("format.MainAIControlViews.3", language: language, String(describing: watchedCount)))
                                .font(.system(size: 12, weight: .medium))
                                .padding(.horizontal, 10).padding(.vertical, 6)
                                .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
                        }
                        .disabled(model.controlBusy)
                    }
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(TerminalTheme.accent.opacity(0.35), lineWidth: 0.75))
            }
        }
        .task {
            await model.loadMainAIControlState()
        }
    }
}

// MARK: - Native Permissions: Main AI Authority & Escalation Control Plane

struct MainAICapabilityCatalogView: View {
    let model: HomeModel
    let language: String
    @State private var query = ""
    private func l(_ values: [String]) -> String { values[["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1] }
    private var rows: [NodeJSON] {
        model.mainAICapabilities["items"].items.filter { item in
            query.isEmpty || (item["purpose"].text + " " + item["id"].text).localizedCaseInsensitiveContains(query)
        }
    }
    var body: some View {
        GuDuuDisclosure(AuthCopy.interface("Main AI capabilities", language: language)) {
            VStack(alignment: .leading, spacing: 12) {
                Text(AuthCopy.interface("Capabilities for this account. Opening a screen does not execute its operations; remote access still needs verification.", language: language)).font(.caption).foregroundStyle(.secondary)
                TextField(AuthCopy.interface("Search capabilities", language: language), text:$query)
                Button(AuthCopy.interface("MainAIControlViews.Check again", language: language)) { Task { await model.loadMainAICapabilities() } }.disabled(model.mainAICapabilitiesBusy)
                if let error = model.mainAICapabilitiesError { Text(error).font(.caption).foregroundStyle(TerminalTheme.error) }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(Array(rows.enumerated()),id: \.offset) { _, item in
                            GuDuuDisclosure {
                                Text(item["purpose"].text)
                                Text(item["limits"].text)
                                Text(item["verification"].text)
                            } label: {
                                VStack(alignment:.leading,spacing:3) {
                                    Text(item["id"].text).font(.caption.monospaced())
                                    Text(status(item["state"].text)).font(.caption).foregroundStyle(.secondary)
                                }
                            }.font(.caption)
                        }
                    }
                }.frame(maxHeight:360)
            }.padding(.top,8)
        }.task { await model.loadMainAICapabilities() }
    }
    private func status(_ value: String) -> String {
        switch value {
        case "available", "read_only": return AuthCopy.interface("Integrated; checked before execution", language: language)
        case "not_implemented", "planned", "unavailable": return AuthCopy.interface("Operation not available", language: language)
        case "connection_required", "requires_connection": return AuthCopy.interface("Connect an account", language: language)
        case "permission_required": return AuthCopy.interface("Additional permission required", language: language)
        case "not_configured": return AuthCopy.interface("Service setup required", language: language)
        case "account_disabled": return AuthCopy.interface("Main AI is disabled", language: language)
        default: return AuthCopy.interface("Device or service verification required", language: language)
        }
    }
}

struct HistoryRecallSettingsView: View {
    let model: HomeModel
    let language: String
    private func l(_ values: [String]) -> String { values[["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1] }
    var body: some View {
        if model.ai["history_recall"] != .null {
            VStack(alignment: .leading, spacing: 10) {
                GuDuuToggle(AuthCopy.interface("Recall retained private chats", language: language), isOn:Binding(get:{ model.ai["history_recall"]["enabled"].flag },set:{ enabled in
                    Task { await model.changeGoalWorkflow(["action":.string("history_recall_settings"),"revision":model.ai["revision"],"enabled":.bool(enabled)]) }
                })).disabled(model.goalWorkflowBusy || model.aiError != nil)
                Text(AuthCopy.interface("Main AI can find related excerpts in retained private chats and verify them before answering. Deleted or forgotten material is excluded. Turn off anytime.", language: language)).font(.caption).foregroundStyle(.secondary)
                if model.ai["history_recall"]["requires_review"].flag {
                    Text(AuthCopy.interface("Memory preferences changed, so historical recall stopped. Re-enabling excludes earlier history affected by this change.", language: language)).font(.caption)
                }
                if let error = model.goalWorkflowError { Text(error).font(.caption).foregroundStyle(TerminalTheme.error) }
            }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12))
        }
    }
}
