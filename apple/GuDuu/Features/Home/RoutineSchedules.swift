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
    /// Opens Main AI with this text in the message box. Nothing is sent.
    let askMainAI: (String) -> Void
    private struct Request: Identifiable { let operation: String, routine: NodeJSON, token: String; var id: String { operation + routine["id"].text } }
    @State private var request: Request?
    @State private var expanded: String?
    private func copy(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var items: [NodeJSON] { model.routineState["value"]["items"].items }

    var body: some View {
        if model.routinesSupported {
            VStack(alignment: .leading, spacing: 12) {
                Text(copy("Routines")).font(.system(size: 17, weight: .semibold)).accessibilityAddTraits(.isHeader)
                if let error = model.routineError { Text(copy(error)).font(.system(size: 13)).foregroundStyle(TerminalTheme.error).accessibilityIdentifier("routine.error") }
                let availability = model.routineState["value"]["availability"]
                if !availability["state"].text.isEmpty, availability["state"].text != "available" {
                    Text(copy("Routines cannot run: metered account usage is unavailable.")).font(.system(size: 13)).foregroundStyle(TerminalTheme.error)
                }
                if model.routineState == .null, model.routineError == nil { TerminalLoading(copy("Loading…")) }
                if items.isEmpty, model.routineState != .null {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(copy("No routines yet. Ask Main AI, for example: every weekday at 8:00, write me one line of encouragement."))
                            .font(.system(size: 14)).foregroundStyle(.secondary).accessibilityIdentifier("routine.empty")
                        Button(copy("Ask Main AI")) { askMainAI(copy("I want to set up a routine. Ask me what it should do, on which days and at what time, then show me the card to confirm.")) }
                            .buttonStyle(TerminalActionStyle()).accessibilityIdentifier("routine.create")
                    }.modifier(ScheduleCard())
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
        let zone = schedule["timezone"].text
        let clock = String(format: "%02d:%02d", Int(schedule["hour"].number), Int(schedule["minute"].number))
        let away = RadioSchedule.zone(zone).secondsFromGMT() != TimeZone.current.secondsFromGMT()
        let enabled = routine["enabled"].flag
        let identifier = routine["id"].text
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Label(routine["name"].text, systemImage: routine["page"].text.isEmpty ? "clock.arrow.circlepath" : "globe").font(.system(size: 16, weight: .medium)).lineLimit(2)
                Spacer(minLength: 8)
                ScheduleBadge(text: copy(enabled ? "Enabled" : "ScheduleCenter.Paused"), on: enabled)
            }
            Text([Self.days(schedule["weekdays"].items.map { Int($0.number) }, language: language), clock].joined(separator: " · ") + (away ? " · " + RadioSchedule.zoneName(zone, language: language) : ""))
                .font(.system(size: 15))
            Text(routine["instruction"].text).font(.system(size: 14)).foregroundStyle(.secondary).lineLimit(3)
            if !routine["page"].text.isEmpty {
                Text(routine["page"].text).font(.system(size: 13)).foregroundStyle(.secondary).lineLimit(2).textSelection(.enabled).accessibilityIdentifier("routine.page." + identifier)
            }
            if enabled, routine["next_run_at"].number > 0 {
                Text(copy(away ? "Next, in your time" : "ScheduleCenter.Next") + " · " + Self.date(routine["next_run_at"].number, timezone: TimeZone.current.identifier, language: language))
                    .font(.system(size: 13)).foregroundStyle(.secondary)
            }
            if !routine["runs"].items.isEmpty { runs(routine) }
            HStack(spacing: 10) {
                if enabled {
                    Button(copy("RoutineSchedules.RunNow")) { ask("routine_run_now", routine) }.accessibilityIdentifier("routine.run." + identifier)
                    Button(copy("ScheduleCenter.Pause")) { ask("routine_pause", routine) }.accessibilityIdentifier("routine.pause." + identifier)
                } else {
                    Button(copy("Resume with Main AI")) {
                        askMainAI(copy("I want to resume this paused routine unchanged. Show me the card to confirm.") + "\nID: " + identifier + "\n\n" + routine["name"].text)
                    }.accessibilityIdentifier("routine.resume." + identifier)
                }
                Spacer(minLength: 0)
                Button(role: .destructive) { ask("routine_delete", routine) } label: { Image(systemName: "trash") }
                    .accessibilityLabel(copy("RoutineSchedules.Delete")).accessibilityIdentifier("routine.delete." + identifier)
            }.buttonStyle(TerminalActionStyle()).disabled(model.routineBusy).padding(.top, 2)
        }.modifier(ScheduleCard()).accessibilityIdentifier("routine.card." + identifier)
    }
    private func runs(_ routine: NodeJSON) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(routine["runs"].items, id: \.dictionaryID) { run in
                let open = expanded == run["id"].text
                VStack(alignment: .leading, spacing: 4) {
                    Text(Self.date(run["created"].number, timezone: TimeZone.current.identifier, language: language) + " · " + copy(Self.status(run)))
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                    if !run["output"].text.isEmpty {
                        Button { expanded = open ? nil : run["id"].text } label: {
                            Text(run["output"].text).font(.system(size: 13)).lineLimit(open ? nil : 2)
                                .multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                        }.buttonStyle(.plain)
                    }
                }
            }
        }.padding(.leading, 10).overlay(alignment: .leading) { Capsule().fill(TerminalTheme.ink.opacity(0.12)).frame(width: 2) }
    }
    /// "Every day" and "Weekdays" where they fit, otherwise the days themselves.
    static func days(_ weekdays: [Int], language: String) -> String {
        if weekdays == Array(1...7) { return AuthCopy.interface("Every day", language: language) }
        if weekdays == Array(1...5) { return AuthCopy.interface("Weekdays", language: language) }
        return weekdays.map { RoutineGrant.weekday($0, language: language) }.joined(separator: " ")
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
