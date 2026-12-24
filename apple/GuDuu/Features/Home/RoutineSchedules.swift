// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

@MainActor
extension HomeModel {
    var routinesSupported: Bool { ai["goal_automation"]["feature_cards_version"].number >= 4 }

    /// Read only. The server returns next run, recent runs and why runs may be blocked.
    func refreshRoutines() async {
        guard alive, routinesSupported, !routineBusy else { return }
        do {
            let result = try await api.ai(["action": .string("feature_card_state"), "revision": ai["revision"], "feature": .string("routines")])
            try check()
            guard result["feature_state"]["feature"].text == "routines" else { throw AuthFailure.invalidResponse }
            routineState = result["feature_state"]; routineError = nil
        } catch {
            if alive, !Task.isCancelled { routineError = "Could not read routines. Retrying." }
        }
    }

    /// Pause, delete or run one routine once, after the owner confirmed on screen.
    /// Creating or resuming a routine needs the signed confirmation card in Main AI.
    @discardableResult
    func confirmedRoutineCommand(_ operation: String, id: String, token: String) async -> Bool {
        guard alive, routinesSupported, !routineBusy, ["routine_pause", "routine_delete", "routine_run_now"].contains(operation),
              token == routineState["token"].text, routineState["value"]["items"].items.contains(where: { $0["id"].text == id }),
              let command = try? NativeFeatureCommand(["token": .string(token), "command": .object(["operation": .string(operation), "id": .string(id)])]) else {
            routineError = "The routine changed. Check it and try again."
            await refreshRoutines(keepingError: true); return false
        }
        routineBusy = true; routineError = nil
        do {
            let saved = try await api.ai(["action": .string("feature_card_apply"), "revision": ai["revision"], "token": .string(token),
                                          "command": command.command, "consent": .bool(true)])
            try check()
            let receipt = saved["feature_receipt"]
            guard receipt["status"].text == "saved", receipt["operation"].text == operation, receipt["before_token"].text == token,
                  saved["feature_state"]["feature"].text == "routines",
                  receipt["after_token"] == saved["feature_state"]["token"] else { throw AuthFailure.invalidResponse }
            routineState = saved["feature_state"]; routineBusy = false
            return true
        } catch {
            guard alive else { return false }
            routineBusy = false
            // Read back only. An uncertain command is never sent again automatically.
            if let failure = error as? NodeFailure, failure.status == 409 {
                routineError = failure.code == "ROUTINE_RUN_LIMIT" ? "This routine reached today's manual run limit." : "The routine changed. Check it and try again."
            } else {
                routineError = "Result not confirmed. Check the routine below; nothing was sent again."
            }
            await refreshRoutines(keepingError: true)
            return false
        }
    }

    private func refreshRoutines(keepingError: Bool) async {
        let notice = routineError
        await refreshRoutines()
        if keepingError, let notice { routineError = notice }
    }
}

/// Routines created through Main AI. Creation and resuming stay in the signed card.
struct RoutineScheduleSection: View {
    let model: HomeModel
    let language: String
    private struct Request: Identifiable { let operation: String, routine: NodeJSON, token: String; var id: String { operation + routine["id"].text } }
    @State private var request: Request?
    @State private var expanded: String?
    private func copy(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var items: [NodeJSON] { model.routineState["value"]["items"].items }

    var body: some View {
        if model.routinesSupported {
            VStack(alignment: .leading, spacing: 14) {
                Text(copy("Routines")).font(.headline)
                if let error = model.routineError { Text(copy(error)).font(.footnote).foregroundStyle(TerminalTheme.error).accessibilityIdentifier("routine.error") }
                let availability = model.routineState["value"]["availability"]
                if !availability["state"].text.isEmpty, availability["state"].text != "available" {
                    Text(copy("Routines cannot run: metered account usage is unavailable.")).font(.footnote).foregroundStyle(TerminalTheme.error)
                }
                if items.isEmpty, model.routineState != .null {
                    Text(copy("No routines yet. Ask Main AI, for example: every weekday at 8:00, write me one line of encouragement."))
                        .foregroundStyle(.secondary).padding(20).frame(maxWidth: .infinity, alignment: .leading)
                        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16)).accessibilityIdentifier("routine.empty")
                }
                ForEach(items, id: \.dictionaryID) { card($0) }
            }
            .guduuDialog(request.map { $0.routine["name"].text } ?? "", isPresented: Binding(get: { request != nil }, set: { if !$0 { request = nil } }),
                                titleVisibility: .visible, presenting: request) { item in
                Button(copy(Self.title(item.operation)), role: item.operation == "routine_delete" ? .destructive : nil) {
                    Task { await model.confirmedRoutineCommand(item.operation, id: item.routine["id"].text, token: item.token) }
                }
                Button(copy("RoutineSchedules.Cancel"), role: .cancel) {}
            } message: { Text(copy(Self.detail($0.operation, page: !$0.routine["page"].text.isEmpty))) }
        }
    }

    private static func title(_ operation: String) -> String {
        ["routine_pause": "ScheduleCenter.Pause", "routine_delete": "RoutineSchedules.Delete"][operation] ?? "RoutineSchedules.RunNow"
    }
    private static func detail(_ operation: String, page: Bool) -> String {
        ["routine_pause": "Pause routine; resuming needs your confirmation again.",
         "routine_delete": "Delete routine; past run results stay in history."][operation] ?? (page ? "Check this page once now (at most one metered model call)." : "Run routine once now (one metered model call).")
    }

    private func card(_ routine: NodeJSON) -> some View {
        let schedule = routine["schedule"]
        let days = schedule["weekdays"].items.map { RoutineGrant.weekday(Int($0.number), language: language) }.joined(separator: " ")
        let clock = String(format: "%02d:%02d", Int(schedule["hour"].number), Int(schedule["minute"].number))
        let enabled = routine["enabled"].flag
        let identifier = routine["id"].text
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(routine["name"].text, systemImage: routine["page"].text.isEmpty ? "clock.arrow.circlepath" : "globe").font(.headline)
                Spacer()
                Text(copy(enabled ? "Enabled" : "ScheduleCenter.Paused")).font(.caption).foregroundStyle(.secondary)
            }
            Text(routine["instruction"].text).font(.system(size: 15)).lineLimit(3)
            if !routine["page"].text.isEmpty {
                Text(routine["page"].text).font(.footnote).foregroundStyle(.secondary).lineLimit(2).textSelection(.enabled).accessibilityIdentifier("routine.page." + identifier)
            }
            Text([days, clock, schedule["timezone"].text].joined(separator: " · ")).font(.footnote)
            if routine["next_run_at"].number > 0 {
                Text(copy("Next run") + " · " + Self.date(routine["next_run_at"].number, timezone: schedule["timezone"].text, language: language))
                    .font(.caption).foregroundStyle(.secondary)
            } else if !enabled {
                Text(copy("To resume, ask Main AI and confirm the new card.")).font(.caption).foregroundStyle(.secondary)
            }
            ForEach(routine["runs"].items, id: \.dictionaryID) { run in
                VStack(alignment: .leading, spacing: 6) {
                    Text(Self.date(run["created"].number, timezone: schedule["timezone"].text, language: language) + " · " + copy(Self.status(run)))
                        .font(.caption).foregroundStyle(.secondary)
                    if !run["output"].text.isEmpty {
                        Button { expanded = expanded == run["id"].text ? nil : run["id"].text } label: {
                            Text(run["output"].text).font(.footnote).lineLimit(expanded == run["id"].text ? nil : 2)
                                .multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                        }.buttonStyle(.plain)
                    }
                }
            }
            HStack(spacing: 18) {
                if enabled {
                    Button(copy("RoutineSchedules.RunNow")) { ask("routine_run_now", routine) }.accessibilityIdentifier("routine.run." + identifier)
                    Button(copy("ScheduleCenter.Pause")) { ask("routine_pause", routine) }.accessibilityIdentifier("routine.pause." + identifier)
                }
                Spacer()
                Button(copy("RoutineSchedules.Delete"), role: .destructive) { ask("routine_delete", routine) }.accessibilityIdentifier("routine.delete." + identifier)
            }.disabled(model.routineBusy)
        }.padding(20).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16)).accessibilityIdentifier("routine.card." + identifier)
    }
    private func ask(_ operation: String, _ routine: NodeJSON) {
        request = Request(operation: operation, routine: routine, token: model.routineState["token"].text)
    }

    /// App language and the routine's own time zone, so it agrees with the schedule line above it.
    static func date(_ seconds: Double, timezone: String, language: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: language.hasPrefix("zh") ? "zh-Hant" : language)
        formatter.timeZone = TimeZone(identifier: timezone) ?? .current
        formatter.setLocalizedDateFormatFromTemplate("MMMdEHHmm")
        return formatter.string(from: Date(timeIntervalSince1970: seconds))
    }

    /// Copy key for a run. Unknown states are never shown as success.
    static func status(_ run: NodeJSON) -> String {
        switch run["state"].text {
        case "succeeded":
            return ["page_unchanged": "RoutineRun.PageUnchanged", "page_no_match": "RoutineRun.PageNoMatch"][run["reason"].text] ?? "RoutineRun.Done"
        case "claimed": return "RoutineRun.Waiting"
        case "running": return "RoutineRun.Running"
        case "missed": return "RoutineRun.Missed"
        case "cancelled": return "RoutineRun.Cancelled"
        case "blocked":
            if run["reason"].text == "page:login_required" { return "RoutineRun.PageLogin" }
            if run["reason"].text.hasPrefix("page:") { return "RoutineRun.PageUnreadable" }
            return ["budget_confirmation_required": "RoutineRun.BlockedBudget", "privacy_gateway_rejected": "RoutineRun.BlockedPrivacy"][run["reason"].text] ?? "RoutineRun.Blocked"
        default: return "RoutineRun.Uncertain"
        }
    }
}
