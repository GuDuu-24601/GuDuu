// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Edits the existing schedule; notification delivery consent is independent.
struct GoalScheduleSettings: View {
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var revision = ""
    @State private var timezone = "UTC"
    @State private var hour = 9
    @State private var quietStart = 22
    @State private var quietEnd = 8
    @State private var enabled = true
    @State private var savedNotices = false
    @State private var interval = 3600
    @State private var paused = false
    @State private var resumeAt = Date().addingTimeInterval(3600)
    @State private var initialPolicy: NodeJSON = .null
    private var policy: NodeJSON {
        .object(["enabled": .bool(savedNotices), "min_interval": .number(Double(interval)),
                 "paused_until": .number(paused ? resumeAt.timeIntervalSince1970.rounded(.down) : 0)])
    }
    @State private var loaded = false
    @State private var failed = false
    private func t(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        [zh, en, ja, ko][["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    private var quietConflict: Bool {
        quietStart == quietEnd ? false : quietStart < quietEnd ? hour >= quietStart && hour < quietEnd : hour >= quietStart || hour < quietEnd
    }
    private func hours(_ title: String, value: Binding<Int>) -> some View {
        GuDuuPicker(title, selection: value, options: (0..<24).map { ($0, String(format: "%02d:00", $0)) }, showsTitle: true)
    }
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    GuDuuToggle(AuthCopy.interface("Daily review notices", language: language), isOn: $enabled)
                    GuDuuPicker(AuthCopy.interface("Time zone", language: language), selection: $timezone,
                                options: Array(Set(TimeZone.knownTimeZoneIdentifiers + [timezone])).sorted().map { ($0, $0) }, showsTitle: true)
                    hours(AuthCopy.interface("Daily review time", language: language), value: $hour)
                    hours(AuthCopy.interface("Quiet hours start", language: language), value: $quietStart)
                    hours(AuthCopy.interface("Quiet hours end", language: language), value: $quietEnd)
                } footer: {
                    Text(AuthCopy.interface("Completed and paused goals are excluded. Turning notices off does not delete tasks or stop approved execution.", language: language))
                }
                Section {
                    Text(model.ai["goal_delivery"]["enabled"].flag ? AuthCopy.interface("Reminder delivery is enabled; locked-device delivery still needs device verification.", language: language) : AuthCopy.interface("Phone reminders are not enabled. These settings adjust daily review and do not grant notification permission.", language: language))
                }
                Section("Slack") {
                    GuDuuToggle(AuthCopy.interface("Saved-message alerts", language: language), isOn: $savedNotices)
                    if savedNotices {
                        Button(AuthCopy.interface("Authorize Slack saved items", language: language)) {
                            Task { await model.connectSlack(events: true) }
                        }.disabled(model.slackBusy)
                        if let error = model.slackError { Text(error).foregroundStyle(TerminalTheme.error) }
                        GuDuuPicker(AuthCopy.interface("Minimum alert interval", language: language), selection: $interval,
                                    options: Array(Set([900, 3600, 86400, interval])).sorted().map { ($0, Duration.seconds($0).formatted(.units(allowed: [.days, .hours, .minutes, .seconds], width: .wide))) },
                                    showsTitle: true)
                        GuDuuToggle(AuthCopy.interface("Pause alerts", language: language), isOn: $paused)
                        if paused {
                            GuDuuDatePicker(AuthCopy.interface("Resume at", language: language), selection: $resumeAt)
                        }
                    }
                }
                if quietConflict { Text(AuthCopy.interface("Choose a review time outside quiet hours.", language: language)).foregroundStyle(TerminalTheme.error) }
                if failed { Text(AuthCopy.interface("Save unconfirmed. State was refreshed without resubmitting. Close and reopen to check.", language: language)).foregroundStyle(TerminalTheme.error) }
            }
            .guduuSheetBar(AuthCopy.interface("Daily follow-up", language: language)) {
                Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            } trailing: {
                    Button(AuthCopy.interface("Save", language: language)) {
                        Task {
                            do {
                                var settings: [String: NodeJSON] = ["timezone": .string(timezone), "hour": .number(Double(hour)), "enabled": .bool(enabled), "quiet_start": .number(Double(quietStart)), "quiet_end": .number(Double(quietEnd))]
                                if policy != initialPolicy {
                                    settings["saved_message_notices"] = policy
                                }
                                try await model.saveGoalSchedule(revision: revision, settings: settings)
                                dismiss()
                            } catch { failed = true }
                        }
                    }.buttonStyle(GuDuuBarButtonStyle(role: .primary)).disabled(!loaded || quietConflict || model.controlBusy || failed)
            }
            .onAppear {
                guard !loaded else { return }
                let value = model.ai["goal_schedule"]
                guard !value["timezone"].text.isEmpty else { return }
                revision = value["revision"].text; timezone = value["timezone"].text
                hour = Int(value["hour"].number); quietStart = Int(value["quiet_start"].number); quietEnd = Int(value["quiet_end"].number)
                let originalPolicy = value["saved_message_notices"]
                savedNotices = originalPolicy["enabled"].flag
                if case let .number(seconds) = originalPolicy["min_interval"], (60...2592000).contains(seconds) { interval = Int(seconds) }
                let expiry = originalPolicy["paused_until"].number
                if expiry > 0 {
                    resumeAt = Date(timeIntervalSince1970: expiry)
                    paused = expiry > Date().timeIntervalSince1970
                }
                initialPolicy = policy
                enabled = value["enabled"].flag; loaded = true
            }
        }
    }
}
