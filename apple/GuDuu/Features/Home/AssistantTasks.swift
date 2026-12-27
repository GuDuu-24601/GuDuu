// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Something the AI did or tried, with the time the server recorded. Never inferred from a chat reply.
struct AssistantActivity: Identifiable, Equatable {
    let id: String
    let title: String
    let detail: String
    let date: Date
    let symbol: String
    var thread = ""
    var turn = ""

    /// Newest first, one group for each day, without entries that carry no time.
    static func days(_ items: [AssistantActivity], limit: Int = 30, calendar: Calendar = .current) -> [(day: Date, items: [AssistantActivity])] {
        let recent = items.filter { $0.date.timeIntervalSince1970 > 0 }.sorted { $0.date > $1.date }.prefix(limit)
        return Dictionary(grouping: recent) { calendar.startOfDay(for: $0.date) }.map { ($0.key, $0.value) }.sorted { $0.day > $1.day }
    }

    /// One line for each conversation and day. It says what a chat was about, not that anything was carried out.
    static func chats(_ digests: [NodeJSON]) -> [AssistantActivity] {
        digests.compactMap { digest in
            guard let title = digest["title"].text.nonempty, let thread = digest["thread"].text.nonempty else { return nil }
            return AssistantActivity(id: "chat." + thread + ".\(Int(digest["updated"].number))", title: title, detail: digest["summary"].text,
                                     date: Date(timeIntervalSince1970: digest["updated"].number), symbol: "bubble.left",
                                     thread: thread, turn: digest["turn"].text)
        }
    }

    /// The latest recorded step of each goal on each day, so a goal with many reads stays one line.
    static func goals(_ ideas: [HomeIdea], calendar: Calendar = .current, step: (NodeJSON) -> String) -> [AssistantActivity] {
        ideas.flatMap { idea -> [AssistantActivity] in
            guard let goal = idea.goal else { return [] }
            let events = (goal.executionEvents ?? []).filter { $0["at"].number > 0 }
            return Dictionary(grouping: events) { calendar.startOfDay(for: Date(timeIntervalSince1970: $0["at"].number)) }.compactMap { day, events in
                guard let last = events.max(by: { $0["at"].number < $1["at"].number }) else { return nil }
                return AssistantActivity(id: "goal." + idea.id.uuidString + ".\(Int(day.timeIntervalSince1970))", title: goal.title, detail: step(last),
                                         date: Date(timeIntervalSince1970: last["at"].number),
                                         symbol: ["succeeded", "verified"].contains(last["state"].text) ? "checkmark.circle" : "circle.dotted",
                                         thread: goal.thread ?? "", turn: goal.sourceTurn ?? "")
            }
        }
    }
}

/// The side panel's first page on the Mac: what runs on a schedule, the open goals, and what was done each day.
struct AssistantTasks: View {
    let model: HomeModel
    /// Confirmed app actions, read with the approval history.
    let actions: [AssistantActivity]
    let openGoal: (HomeIdea) -> Void
    let source: (String, String) -> Void
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var closed: Set<String> = []
    @State private var digests: [NodeJSON] = []
    private var radio: RadioGenerationModel { model.radioGenerator }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }

    private struct Scheduled: Identifiable { let id, title, frequency, symbol: String; let next: Double; let on: Bool }
    private var scheduled: [Scheduled] {
        let routines = model.routineState["value"]["items"].items.map { item in
            Scheduled(id: "routine." + item["id"].text, title: item["name"].text,
                      frequency: RoutineScheduleSection.days(item["schedule"]["weekdays"].items.map { Int($0.number) }, language: language),
                      symbol: item["page"].text.isEmpty ? "calendar.badge.clock" : "globe", next: item["next_run_at"].number, on: item["enabled"].flag)
        }
        let episodes = radio.schedules.filter { RadioSchedule.state($0) != .finished }.map { rule in
            Scheduled(id: "radio." + rule["id"].text, title: rule["title"].text,
                      frequency: ["daily": t("Every day"), "weekdays": t("Weekdays")][rule["repeat"].text] ?? t("Once"),
                      symbol: "waveform", next: rule["next_target"].number, on: rule["enabled"].flag)
        }
        let mails = model.ai["goal_automation"]["scheduled_writes"]["items"].items.filter { $0["state"].text == "scheduled" }.map { mail in
            Scheduled(id: "mail." + mail["id"].text, title: mail["subject"].text, frequency: t("Once"), symbol: "envelope", next: mail["send_at"].number, on: true)
        }
        return (routines + episodes + mails).sorted { ($0.on ? 0 : 1, $0.next) < ($1.on ? 0 : 1, $1.next) }
    }
    private var goals: [HomeIdea] {
        model.ideas.filter { $0.goal != nil && $0.goal?.currentStatus != "completed" }
            .sorted { ($0.goal!.needsUser ? 0 : 1, $1.created) < ($1.goal!.needsUser ? 0 : 1, $0.created) }
    }
    private var activity: [AssistantActivity] {
        let runs = model.routineState["value"]["items"].items.flatMap { routine in
            routine["runs"].items.map { run in
                AssistantActivity(id: "run." + run["id"].text, title: routine["name"].text,
                                  detail: run["output"].text.nonempty ?? t(RoutineScheduleSection.status(run)),
                                  date: Date(timeIntervalSince1970: run["created"].number),
                                  symbol: run["state"].text == "succeeded" ? "checkmark.circle" : "clock.arrow.circlepath")
            }
        }
        let mails = model.ai["goal_automation"]["scheduled_writes"]["items"].items.filter { $0["state"].text != "scheduled" && $0["send_at"].number <= Date().timeIntervalSince1970 }.map { mail in
            AssistantActivity(id: "mail." + mail["id"].text, title: mail["subject"].text, detail: ScheduledMailCopy.text(mail["state"].text, language),
                              date: Date(timeIntervalSince1970: mail["send_at"].number), symbol: "envelope", thread: mail["thread"].text, turn: mail["id"].text)
        }
        let steps = AssistantActivity.goals(model.ideas) { event in
            let state = ["succeeded": "inline.ConnectionTaskCard.Completed", "verified": "inline.ConnectionTaskCard.Verified",
                         "running": "inline.ConnectionTaskCard.In progress", "failed": "Not completed"][event["state"].text] ?? "Recorded"
            return [event["title"].text.nonempty.map { HomeCopy.text($0, language: language) }, t(state)].compactMap { $0 }.joined(separator: " · ")
        }
        let connectors = model.ai["goal_automation"]["connector_writes"]["items"].items.enumerated().map { index, item in
            let service = ["notion.append": "Notion", "dropbox.create_text": "Dropbox", "github.issue": "GitHub"][item["operation"].text] ?? "Slack"
            return AssistantActivity(id: "connector.\(index)." + item["source"]["turn"].text, title: item["summary"].text.nonempty ?? service,
                                     detail: service + " · " + ConnectorWriteRecords.state(item["state"].text, language: language),
                                     date: Date(timeIntervalSince1970: item["history"].items.last?["at"].number ?? 0),
                                     symbol: item["state"].text == "verified" ? "checkmark.circle" : item["state"].text == "prepared" ? "hand.raised" : "paperplane",
                                     thread: item["source"]["thread"].text, turn: item["source"]["turn"].text)
        }
        return runs + mails + steps + connectors + actions + AssistantActivity.chats(digests)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            let scheduled = scheduled, goals = goals, days = AssistantActivity.days(activity)
            section("schedules", t("Schedules"), count: scheduled.count) {
                if scheduled.isEmpty {
                    if let problem = radio.scheduleError ?? model.routineError.map(t) { GuDuuNotice(problem) }
                    link(t("Open schedule center")) { open("Schedules") }
                } else {
                    ForEach(scheduled.prefix(3)) { item in
                        row(item.symbol, item.title, item.on && item.next > 0 ? when(item.next) : t(item.on ? "Enabled" : "ScheduleCenter.Paused"), item.frequency) { open("Schedules") }
                    }
                    link(t("View all")) { open("Schedules") }
                }
            }
            section("goals", t("GoalViews.Goals"), count: goals.count) {
                if goals.isEmpty { Text(t("No incomplete goals.")).font(.system(size: 16)).foregroundStyle(TerminalTheme.secondary) }
                ForEach(goals.prefix(5)) { idea in if let goal = idea.goal { goalRow(idea, goal) } }
                link(t("View all")) { open("Goals") }
            }
            ForEach(days, id: \.day) { day in
                section("day.\(Int(day.day.timeIntervalSince1970))", dayName(day.day), count: nil) {
                    ForEach(day.items) { item in
                        row(item.symbol, item.title, nil, item.detail, time: item.date.formatted(.dateTime.hour().minute().locale(Locale(identifier: language))),
                            action: item.thread.isEmpty ? nil : { source(item.thread, item.turn) })
                    }
                }
            }
        }.task(id: model.chatRunning) {
            guard !model.chatRunning else { return }
            // A server without conversation summaries refuses this read; the list then keeps the other records.
            if let result = try? await model.api.ai(["action": .string("chat_digests"), "revision": .string(""),
                                                     "utc_offset": .number(Double(TimeZone.current.secondsFromGMT() / 60))]),
               (try? model.check()) != nil { digests = result["digests"].items }
        }.task {
            while !Task.isCancelled {
                async let routines: Void = model.refreshRoutines()
                async let episodes: Void = radio.refreshSchedules()
                _ = await (routines, episodes)
                try? await Task.sleep(for: .seconds(60))
            }
        }
    }

    private func open(_ tab: String) { Task { await model.loadResource(tab, force: false) } }
    private func section<Content: View>(_ id: String, _ title: String, count: Int?, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Button { withAnimation(.easeOut(duration: 0.16)) { if closed.remove(id) == nil { closed.insert(id) } } } label: {
                HStack(spacing: 8) {
                    Text(title).font(.system(size: 19, weight: .semibold))
                    if let count, count > 0 { Text(String(count)).font(.system(size: 17)).foregroundStyle(TerminalTheme.secondary) }
                    Spacer()
                    Image(systemName: "chevron.down").font(.system(size: 14)).rotationEffect(.degrees(closed.contains(id) ? -90 : 0)).accessibilityHidden(true)
                }.frame(minHeight: 40).contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityAddTraits(.isHeader).accessibilityIdentifier("assistant." + id)
            if !closed.contains(id) { content() }
        }
    }
    @ViewBuilder private func row(_ symbol: String, _ title: String, _ line: String?, _ detail: String, time: String? = nil, attention: Bool = false,
                                  action: (() -> Void)?) -> some View {
        let content = HStack(alignment: .top, spacing: 12) {
            Image(systemName: symbol).font(.system(size: 19)).foregroundStyle(attention ? TerminalTheme.highlight : TerminalTheme.ink)
                .frame(width: 46, height: 46).background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: 13)).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 17, weight: .medium)).lineLimit(2)
                if let line { Text(line).font(.system(size: 15)).foregroundStyle(attention ? TerminalTheme.highlight : TerminalTheme.ink) }
                if !detail.isEmpty { Text(detail).font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary).lineLimit(3) }
                if let time { Text(time).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary) }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
        }.padding(.vertical, 8).contentShape(Rectangle())
        if let action { Button(action: action) { content }.buttonStyle(.plain) } else { content.accessibilityElement(children: .combine) }
    }
    private func goalRow(_ idea: HomeIdea, _ goal: HomeIdeaGoal) -> some View {
        let done = goal.steps.filter(\.completed).count
        let state = goal.needsUser || goal.awaitsConfirmation ? t("inline.GoalWorkbench.Needs your action") : HomeCopy.text(goal.statusLabel, language: language)
        let next = goal.currentStatus == "active" ? goal.nextStep?.title ?? "" : goal.blocker.map { HomeCopy.text($0, language: language) } ?? ""
        return row(goal.currentStatus == "paused" ? "pause" : "checklist", HomeCopy.text(goal.title, language: language),
                   state + (goal.steps.isEmpty ? "" : " · \(done)/\(goal.steps.count)"), next, attention: goal.needsUser || goal.awaitsConfirmation) { openGoal(idea) }
    }
    private func link(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(.system(size: 16, weight: .medium)).frame(maxWidth: .infinity, minHeight: 40).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
    private func when(_ seconds: Double) -> String {
        let date = Date(timeIntervalSince1970: seconds)
        guard Calendar.current.isDateInToday(date) || Calendar.current.isDateInTomorrow(date) else {
            return RoutineScheduleSection.date(seconds, timezone: TimeZone.current.identifier, language: language)
        }
        return relative(date, time: .short)
    }
    private func dayName(_ day: Date) -> String {
        Calendar.current.isDateInToday(day) || Calendar.current.isDateInYesterday(day) ? relative(day, time: .none)
            : day.formatted(.dateTime.month().day().weekday().locale(Locale(identifier: language)))
    }
    private func relative(_ date: Date, time: DateFormatter.Style) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: language)
        formatter.doesRelativeDateFormatting = true
        formatter.dateStyle = .medium; formatter.timeStyle = time
        return formatter.string(from: date)
    }
}
