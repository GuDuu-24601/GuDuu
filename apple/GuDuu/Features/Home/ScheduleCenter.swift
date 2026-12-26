// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Wording and rules for radio schedules, kept apart from the views so tests can check them.
enum RadioSchedule {
    /// The only sources the cloud scheduler accepts. Anything else makes it refuse the whole schedule.
    static let sourceIDs: Set<String> = ["bbc-world", "bbc-tech", "hacker-news", "mastodon"]
    @MainActor static let sources = HomeModel.feedSourceOptions.filter { sourceIDs.contains($0.0) }
    static let limit = 20
    enum State { case on, paused, finished }
    /// A one-time schedule turns itself off once it has started, and the cloud refuses to enable a past one.
    static func state(_ rule: NodeJSON, now: Date = Date()) -> State {
        if rule["enabled"].flag { return .on }
        return rule["repeat"].text == "once" && rule["next_target"].number <= now.timeIntervalSince1970 ? .finished : .paused
    }
    static func keywords(_ text: String) -> [String] {
        var seen = Set<String>()
        return text.components(separatedBy: CharacterSet(charactersIn: ",，、;；\n"))
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty && seen.insert($0).inserted }
    }
    /// The same clock time, read in another time zone.
    static func moving(_ date: Date, from old: String, to new: String) -> Date {
        var parts = GuDuuDateMath.calendar(zone(old)).dateComponents([.year, .month, .day, .hour, .minute], from: date)
        parts.timeZone = nil
        return GuDuuDateMath.calendar(zone(new)).date(from: parts) ?? date
    }
    /// The next moment with the same clock time, for a time that has already passed.
    static func upcoming(_ date: Date, timezone: String, now: Date = Date()) -> Date {
        guard date <= now.addingTimeInterval(60) else { return date }
        let calendar = GuDuuDateMath.calendar(zone(timezone))
        let clock = calendar.dateComponents([.hour, .minute], from: date)
        return calendar.nextDate(after: now.addingTimeInterval(60), matching: clock, matchingPolicy: .nextTime) ?? now.addingTimeInterval(3600)
    }
    static func zone(_ identifier: String) -> TimeZone { TimeZone(identifier: identifier) ?? .current }
    /// "Taipei time" rather than "Asia/Taipei".
    static func zoneName(_ identifier: String, language: String) -> String {
        guard identifier != "UTC", let zone = TimeZone(identifier: identifier) else { return identifier }
        let locale = Locale(identifier: language.hasPrefix("zh") ? "zh-Hant" : language)
        return zone.localizedName(for: .generic, locale: locale) ?? identifier
    }
    /// Several cities can share a name such as "Pacific Time", so the picker adds the city.
    static func zoneOption(_ identifier: String, language: String) -> String {
        let name = zoneName(identifier, language: language)
        guard name != identifier, let city = identifier.split(separator: "/").last else { return identifier }
        // City first: a narrow row cuts the end, and the city tells zones apart.
        return city.replacingOccurrences(of: "_", with: " ") + " · " + name
    }
    static func language(_ code: String, interface: String) -> String {
        ["zh_Hans": AuthCopy.interface("ScheduleCenter.Mandarin Chinese", language: interface), "zh_Hant": "繁體中文", "en": "English", "ja": "日本語", "ko": "한국어"][code] ?? code
    }
    static func episodeLanguage(_ interface: String) -> String {
        ["en": "en", "ja": "ja", "ko": "ko", "zh-Hans": "zh_Hans"][interface] ?? "zh_Hant"
    }
    /// What still has to be filled in before saving, as a copy key.
    static func missing(title: String, words: [String], sources: Set<String>, once: Bool, target: Date, authorized: Bool, now: Date = Date()) -> String? {
        let name = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty || name.unicodeScalars.count > 160 { return "Enter a name of up to 160 characters." }
        if words.isEmpty || words.count > 8 || words.contains(where: { $0.unicodeScalars.count > 60 }) { return "Enter 1 to 8 keywords, each up to 60 characters." }
        if sources.isEmpty { return "Choose at least one source." }
        if once, target <= now.addingTimeInterval(60) { return "Choose a time in the future." }
        if !authorized { return "Turn on the agreement above to save." }
        return nil
    }
}

struct ScheduleCenter: View {
    let model: HomeModel
    private struct Draft: Identifiable { let id = UUID(); let rule: NodeJSON? }
    @State private var draft: Draft?
    @State private var showConnection = false
    @State private var showReminders = false
    @State private var episode: String?
    @State private var chatUnavailable = false
    @State private var limitReached = false
    @State private var refreshing = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var radio: RadioGenerationModel { model.radioGenerator }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    /// Nothing has been read yet, so neither "not connected" nor an empty list is known.
    private var waiting: Bool { !radio.schedulesRead && notice == nil }
    private var notice: String? { radio.scheduleError ?? (radio.statusFailed ? t("Could not load schedules. Refresh and try again.") : nil) }

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 28) {
                    header
                    if let notice { noticeRow(notice) }
                    radioSection
                    RoutineScheduleSection(model: model, language: language) { ask($0) }
                    mailSection
                    moreSection
                }.frame(maxWidth: 900, alignment: .leading).padding(.horizontal, geometry.size.width < 500 ? 18 : 28)
                    .padding(.top, 20).padding(.bottom, 24).frame(maxWidth: .infinity)
            }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .task { while !Task.isCancelled { await refresh(); try? await Task.sleep(for: .seconds(10)) } }
            .sheet(item: $draft) { RadioScheduleEditor(model: model, existing: $0.rule) }
            .sheet(isPresented: Binding(get: { episode != nil }, set: { if !$0 { episode = nil } })) {
                NavigationStack { if let episode { RadioHistoryEpisode(model: model, id: episode) { self.episode = nil } } }
            }
            .sheet(isPresented: $showReminders) {
                NavigationStack {
                    ScrollView { GoalDeliveryControls(model: model, language: language).padding(24) }.background(TerminalTheme.background)
                        .guduuSheetBar(t("Goal reminders")) { EmptyView() } trailing: {
                            Button(t("GoalViews.Done")) { showReminders = false }.buttonStyle(GuDuuBarButtonStyle(role: .plain))
                        }
                }
            }
            .fullScreenCover(isPresented: $showConnection, onDismiss: { Task { await refresh() } }) { RadioSettingsView(model: model) }
            .guduuDialog(t("Main AI is busy"), isPresented: $chatUnavailable) {
                Button(t("OK")) { chatUnavailable = false }
            } message: { Text(t("It is still answering or sending. Try again when it finishes.")) }
            .guduuDialog(t("You have 20 radio schedules"), isPresented: $limitReached) {
                Button(t("OK")) { limitReached = false }
            } message: { Text(t("That is the most one account can keep. Edit an existing schedule instead.")) }
    }
    private func refresh() async {
        guard !refreshing else { return }
        refreshing = true; defer { refreshing = false }
        async let routines: Void = model.refreshRoutines()
        async let library: Void = model.refreshRadioGeneration()
        _ = await (routines, library)
        await radio.refreshSchedules(statusRead: true)
    }
    private func ask(_ prompt: String) {
        Task { if await !model.prepareConversationIntent(prompt) { chatUnavailable = true } }
    }
    private func create() {
        if radio.schedules.count >= RadioSchedule.limit { limitReached = true } else { draft = Draft(rule: nil) }
    }

    private var header: some View {
        HStack {
            PersonalSectionHeader(path: "schedules", title: t("Schedules"), subtitle: t("Choose when things start, or when they should be ready.") + "\n\n" + t("Runs in the cloud even when the app is closed. Completed episodes appear in Library. Ready-by times are targets, not guarantees."))
            Spacer(minLength: 8)
            GuDuuMenu {
                Button { create() } label: { Label(t("Radio schedule"), systemImage: "waveform") }
                    .disabled(!radio.connected).accessibilityIdentifier("schedule.new")
                if model.routinesSupported {
                    Button { ask(t("I want to set up a routine. Ask me what it should do, on which days and at what time, then show me the card to confirm.")) } label: {
                        Label(t("Routine, with Main AI"), systemImage: "clock.arrow.circlepath")
                    }.accessibilityIdentifier("schedule.new.routine")
                }
            } label: { Image(systemName: "plus").frame(width: 44, height: 44).contentShape(Rectangle()) }
                .buttonStyle(.plain).accessibilityLabel(t("New schedule")).accessibilityIdentifier("schedule.add")
            GuDuuMenu {
                Button { Task { await refresh() } } label: { Label(t("Refresh"), systemImage: "arrow.clockwise") }
                Button { showConnection = true } label: { Label(t("Radio settings"), systemImage: "slider.horizontal.3") }
            } label: { Image(systemName: "ellipsis").frame(width: 44, height: 44).contentShape(Rectangle()) }
                .buttonStyle(.plain).accessibilityLabel(t("Schedule options")).accessibilityIdentifier("schedule.options")
        }
    }
    private func noticeRow(_ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(text).foregroundStyle(TerminalTheme.error).accessibilityIdentifier("schedule.error")
            Spacer(minLength: 0)
            Button(t("Refresh")) { radio.clearScheduleNotice(); Task { await refresh() } }
                .buttonStyle(.plain).foregroundStyle(TerminalTheme.accent)
        }.font(.system(size: 13))
    }

    @ViewBuilder private var radioSection: some View {
        // After a failed first read the notice above says everything there is to say.
        if waiting || radio.schedulesRead || radio.statusKnown { radioContent }
    }
    private var radioContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionTitle(t("GuDuu Radio"))
            if waiting {
                TerminalLoading(t("Loading…"))
            } else {
                if radio.statusKnown, !radio.connected { connectCard }
                if radio.schedules.isEmpty, radio.connected, radio.schedulesRead { emptyCard }
                ForEach(radio.schedules, id: \.dictionaryID) { scheduleCard($0) }
                if !radio.scheduleRuns.isEmpty { history }
            }
        }
    }
    private func sectionTitle(_ text: String) -> some View {
        Text(text).font(.system(size: 17, weight: .semibold)).accessibilityAddTraits(.isHeader)
    }
    private var connectCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(t("NotebookLM is not connected"), systemImage: "link").font(.system(size: 15, weight: .semibold))
            Text(t(radio.schedules.isEmpty ? "Radio schedules need NotebookLM. Connect it once and new episodes are prepared on time." : "Radio schedules are paused. After reconnecting, turn each one on again."))
                .font(.system(size: 14)).foregroundStyle(.secondary)
            Button(t("Connection details")) { showConnection = true }.buttonStyle(TerminalActionStyle(primary: true)).accessibilityIdentifier("schedule.connect")
        }.modifier(ScheduleCard())
    }
    private var emptyCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(t("Wake up to your radio"), systemImage: "sun.max").font(.system(size: 15, weight: .semibold))
            Text(t("For example: finance and AI news, ready by 09:00 every day.")).font(.system(size: 14)).foregroundStyle(.secondary)
            Button(t("New radio schedule")) { create() }.buttonStyle(TerminalActionStyle(primary: true)).accessibilityIdentifier("schedule.empty.new")
        }.modifier(ScheduleCard())
    }
    private func scheduleCard(_ rule: NodeJSON) -> some View {
        let state = RadioSchedule.state(rule)
        let zone = rule["timezone"].text
        let clock = String(format: "%02d:%02d", Int(rule["hour"].number), Int(rule["minute"].number))
        let frequency = ["daily": t("Every day"), "weekdays": t("Weekdays")][rule["repeat"].text] ?? t("Once")
        let timing = rule["repeat"].text == "once" ? RoutineScheduleSection.date(rule["target"].number, timezone: zone, language: language) : clock
        let away = RadioSchedule.zone(zone).secondsFromGMT() != TimeZone.current.secondsFromGMT()
        let next = RoutineScheduleSection.date(rule["next_target"].number, timezone: TimeZone.current.identifier, language: language)
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Label(rule["title"].text, systemImage: "waveform").font(.system(size: 16, weight: .medium)).lineLimit(2)
                Spacer(minLength: 8)
                ScheduleBadge(text: t(state == .on ? "Enabled" : state == .finished ? "Schedule finished" : "ScheduleCenter.Paused"), on: state == .on)
            }
            Text([frequency, timing].joined(separator: " · ") + (away ? " · " + RadioSchedule.zoneName(zone, language: language) : "")).font(.system(size: 15))
            Text(rule["keywords"].items.map(\.text).joined(separator: " · ") + " · " + RadioSchedule.language(rule["language"].text, interface: language))
                .font(.system(size: 13)).foregroundStyle(.secondary)
            if state == .on, rule["next_target"].number > 0, away || rule["repeat"].text != "once" {
                Text(t(away ? "Next, in your time" : "ScheduleCenter.Next") + " · " + next).font(.system(size: 13)).foregroundStyle(.secondary)
            }
            HStack(spacing: 10) {
                Button(t("ScheduleCenter.Edit")) { draft = Draft(rule: rule) }.disabled(radio.busy || !radio.connected)
                if state != .finished {
                    Button(t(state == .on ? "ScheduleCenter.Pause" : "ScheduleCenter.Enable")) {
                        Task { _ = await radio.saveSchedule(.object(["id": rule["id"], "enabled": .bool(state != .on)]), toggle: true) }
                    }.disabled(radio.busy || !radio.connected).accessibilityIdentifier("schedule.toggle." + rule["id"].text)
                }
            }.buttonStyle(TerminalActionStyle()).padding(.top, 2)
        }.modifier(ScheduleCard())
    }

    private var history: some View {
        GuDuuDisclosure(t("Run history"), count: radio.scheduleRuns.count) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(radio.scheduleRuns, id: \.dictionaryID) { run in
                    let ready = readyEpisode(run)
                    Button { episode = ready } label: {
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(run["title"].text).font(.system(size: 14, weight: .medium))
                                Text(RoutineScheduleSection.date(run["target"].number, timezone: TimeZone.current.identifier, language: language) + " · " + runStatus(run))
                                    .font(.system(size: 12)).foregroundStyle(.secondary)
                            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                            if ready != nil { Image(systemName: "play.circle").font(.system(size: 20)).foregroundStyle(TerminalTheme.accent) }
                        }.padding(.vertical, 10).frame(minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(.plain).allowsHitTesting(ready != nil).accessibilityIdentifier("schedule.run." + run["id"].text)
                }
            }
        }.font(.system(size: 14))
    }
    private func readyEpisode(_ run: NodeJSON) -> String? {
        let id = run["job_id"].text
        return !id.isEmpty && model.radioLibrary.contains { $0["id"].text == id } ? id : nil
    }
    private func runStatus(_ run: NodeJSON) -> String {
        if let job = radio.jobs.first(where: { $0["id"] == run["job_id"] }) {
            if job["status"].text == "completed" {
                guard readyEpisode(run) != nil else { return t("Generated; awaiting library sync") }
                return t(job["completed"].number > run["target"].number ? "Completed after target" : "Generated · Listen in Library")
            }
            if job["status"].text == "cancelled" { return t("Cancelled: NotebookLM was disconnected") }
            if ["failed", "needs_review"].contains(job["status"].text) { return t("Needs review; not replayed") }
            return t(Date().timeIntervalSince1970 > run["target"].number ? "Generating · Delayed" : "Generating radio")
        }
        if readyEpisode(run) != nil { return t("Generated · Listen in Library") }
        switch run["status"].text {
        case "no_sources": return t("No matching fresh sources; not generated")
        case "missed": return t("Missed target; skipped")
        case "collecting": return t("Collecting matching sources")
        default: return t("Result needs review")
        }
    }

    @ViewBuilder private var mailSection: some View {
        let mails = model.ai["goal_automation"]["scheduled_writes"]["items"].items
        if !mails.isEmpty {
            VStack(alignment: .leading, spacing: 12) {
                sectionTitle(ScheduledMailCopy.text("title", language))
                ForEach(Array(mails.enumerated()), id: \.offset) { _, mail in
                    Button { Task { await model.openAI(mail["thread"].text); if model.selectedTab != "Main chat" { chatUnavailable = true } } } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "envelope").foregroundStyle(TerminalTheme.accent)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(mail["subject"].text).font(.system(size: 15, weight: .medium)).lineLimit(2)
                                Text(RoutineScheduleSection.date(mail["send_at"].number, timezone: TimeZone.current.identifier, language: language) + " · " + ScheduledMailCopy.text(mail["state"].text, language))
                                    .font(.system(size: 13)).foregroundStyle(.secondary)
                            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                            Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(.secondary)
                        }.modifier(ScheduleCard()).contentShape(Rectangle())
                    }.buttonStyle(.plain).accessibilityIdentifier("schedule.mail")
                }
            }
        }
    }
    private var moreSection: some View {
        VStack(alignment: .leading, spacing: 4) {
            sectionTitle(t("More scheduled tasks")).padding(.bottom, 6)
            if model.ai["goal_delivery"] != .null {
                Button { showReminders = true } label: {
                    HStack { Label(t("Goal reminders"), systemImage: "bell"); Spacer(); Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(.secondary) }
                        .frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityIdentifier("schedule.reminders")
            }
            ForEach([(t("Organize library"), "books.vertical"), (t("Send messages"), "paperplane")], id: \.0) { name, symbol in
                Button {} label: {
                    HStack { Label(name, systemImage: symbol); Spacer(); Text(t("Coming soon")).font(.system(size: 12)) }.frame(minHeight: 44)
                }.buttonStyle(.plain).disabled(true).foregroundStyle(TerminalTheme.ink.opacity(0.35))
            }
        }.font(.system(size: 15))
    }
}

struct ScheduleCard: ViewModifier {
    func body(content: Content) -> some View {
        content.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
    }
}

struct ScheduleBadge: View {
    let text: String
    let on: Bool
    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(on ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.3)).frame(width: 6, height: 6)
            Text(text)
        }.font(.system(size: 12)).foregroundStyle(.secondary).fixedSize().accessibilityElement(children: .combine)
    }
}

struct RadioScheduleEditor: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    let existing: NodeJSON?
    @Environment(\.dismiss) private var dismiss
    @State private var identifier: String
    @State private var title: String
    @State private var keywords: String
    @State private var sourceIDs: Set<String>
    @State private var outputLanguage: String
    @State private var recurrence: String
    @State private var target: Date
    @State private var timezone: String
    @State private var lead: Int
    @State private var enabled: Bool
    @State private var authorized = false
    @State private var attempted = false
    @State private var loaded = false
    init(model: HomeModel, existing: NodeJSON?) {
        self.model = model; self.existing = existing
        let interface = AuthCopy.language
        let rule = existing ?? .null
        let zone = existing == nil ? TimeZone.current.identifier : rule["timezone"].text
        let nine = Calendar.current.nextDate(after: Date(), matching: DateComponents(hour: 9, minute: 0), matchingPolicy: .nextTime) ?? Date().addingTimeInterval(3600)
        _identifier = State(initialValue: existing == nil ? UUID().uuidString.lowercased() : rule["id"].text)
        _title = State(initialValue: existing == nil ? AuthCopy.interface("Morning radio", language: interface) : rule["title"].text)
        _keywords = State(initialValue: existing == nil ? AuthCopy.interface("Finance, AI", language: interface) : rule["keywords"].items.map(\.text).joined(separator: ", "))
        // Schedules saved before sources could be chosen use all of them.
        let saved = Set(rule["source_ids"].items.map(\.text)).intersection(RadioSchedule.sourceIDs)
        _sourceIDs = State(initialValue: saved.isEmpty ? RadioSchedule.sourceIDs : saved)
        _outputLanguage = State(initialValue: existing == nil ? RadioSchedule.episodeLanguage(interface) : rule["language"].text)
        _recurrence = State(initialValue: existing == nil ? "daily" : rule["repeat"].text)
        _target = State(initialValue: existing == nil ? nine : RadioSchedule.upcoming(Date(timeIntervalSince1970: rule["next_target"].number), timezone: zone))
        _timezone = State(initialValue: zone)
        _lead = State(initialValue: existing == nil ? 30 : Int(rule["lead_minutes"].number))
        // Editing a finished one-time schedule means running it again.
        _enabled = State(initialValue: existing == nil || rule["enabled"].flag || RadioSchedule.state(rule) == .finished)
    }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var radio: RadioGenerationModel { model.radioGenerator }
    private var words: [String] { RadioSchedule.keywords(keywords) }
    private var missing: String? {
        RadioSchedule.missing(title: title, words: words, sources: sourceIDs, once: recurrence == "once", target: target, authorized: authorized)
    }
    private var zones: [String] {
        Array(Set([timezone, TimeZone.current.identifier, "America/Los_Angeles", "Asia/Shanghai", "Asia/Taipei", "Asia/Tokyo", "Asia/Seoul", "Europe/London", "UTC"])).sorted()
    }
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    field("Schedule name") { TextField(t("Schedule name"), text: $title).accessibilityIdentifier("schedule.title") }
                    field("Keywords, separated by commas") { TextField(t("Keywords, separated by commas"), text: $keywords, axis: .vertical).accessibilityIdentifier("schedule.keywords") }
                    GuDuuDisclosure(t("Sources"), count: sourceIDs.count) {
                        ForEach(RadioSchedule.sources, id: \.0) { source in
                            GuDuuToggle(t(source.1), isOn: Binding(get: { sourceIDs.contains(source.0) }, set: { if $0 { sourceIDs.insert(source.0) } else { sourceIDs.remove(source.0) } })).frame(minHeight: 40)
                        }
                    }
                    Text(t("Collects the last 24 hours from Feed's public news and social sources, filters by keyword, removes duplicates and picks up to 5 source excerpts. Nothing is generated when no source matches."))
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                } header: { Text(t("Content")) }
                Section {
                    GuDuuPicker(t("Repeat"), selection: $recurrence, options: [("daily", t("Every day")), ("weekdays", t("Weekdays")), ("once", t("Once"))], showsTitle: true)
                    GuDuuDatePicker(t("Ready by"), selection: $target, parts: recurrence == "once" ? .dateAndTime : .time, timeZone: RadioSchedule.zone(timezone))
                    GuDuuPicker(t("Time zone"), selection: $timezone, options: zones.map { ($0, RadioSchedule.zoneOption($0, language: language)) }, showsTitle: true)
                    GuDuuPicker(t("Start early"), selection: $lead, options: [5, 15, 30, 60].map { ($0, AuthCopy.format("%1$@ min", language: language, String($0))) }, showsTitle: true)
                    GuDuuPicker(t("Episode language"), selection: $outputLanguage, options: ["zh_Hant", "zh_Hans", "en", "ja", "ko"].map { ($0, RadioSchedule.language($0, interface: language)) }, showsTitle: true)
                    GuDuuToggle(t("Enable schedule"), isOn: $enabled)
                } header: { Text(t("Time")) }
                Section {
                    Text(t("When enabled, the cloud collects public sources by the rules above and sends them to your NotebookLM, using its generation quota. Each episode keeps its actual sources; private chats are not read. Your device can be off, and completion may be late. Schedules pause if NotebookLM is disconnected, and you need to enable them again after reconnecting.")).font(.footnote)
                    GuDuuToggle(t("I agree to automatic generation under these rules"), isOn: $authorized).accessibilityIdentifier("schedule.consent")
                } header: { Text(t("Confirm automatic generation")) }
                Section {
                    Button { save() } label: {
                        Text(t("Save schedule")).font(.system(size: 15, weight: .medium)).frame(maxWidth: .infinity)
                    }.buttonStyle(TerminalActionStyle(primary: true)).disabled(missing != nil || radio.busy).accessibilityIdentifier("schedule.save")
                        .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                } header: {
                    // Above the button, so the reason is read before the button that waits for it.
                    if attempted, let error = radio.scheduleError { Text(error).font(.system(size: 13)).foregroundStyle(TerminalTheme.error).textCase(nil).accessibilityIdentifier("schedule.editor.error") }
                    else if let missing { Text(t(missing)).font(.system(size: 13)).textCase(nil).accessibilityIdentifier("schedule.missing") }
                }
            }.scrollContentBackground(.hidden).background(TerminalTheme.background).scrollDismissesKeyboard(.interactively)
                .guduuSheetBar(t(existing == nil ? "New radio schedule" : "Edit radio schedule")) {
                    Button(t("Cancel")) { if attempted { radio.clearRejectedSave() }; dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(radio.busy)
                }
                .task { await applyFeedPreferences() }
                // The chosen clock time stays the same when only the time zone changes.
                .onChange(of: timezone) { old, new in target = RadioSchedule.moving(target, from: old, to: new) }
                .onChange(of: recurrence) { _, new in if new == "once" { target = RadioSchedule.upcoming(target, timezone: timezone) } }
        }.tint(TerminalTheme.accent).interactiveDismissDisabled(radio.busy)
    }
    private func field(_ name: String, @ViewBuilder content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(t(name)).font(.system(size: 12)).foregroundStyle(.secondary).accessibilityHidden(true)
            content()
        }
    }
    /// A new schedule starts from the Feed choices, unless something was already typed while they loaded.
    private func applyFeedPreferences() async {
        guard existing == nil, !loaded else { return }
        loaded = true
        let before = (keywords, sourceIDs)
        await model.refreshFeedPreferences()
        guard model.feedPreferencesLoaded else { return }
        if keywords == before.0, !model.feedKeywords.isEmpty { keywords = model.feedKeywords.joined(separator: ", ") }
        let sources = model.feedSourceIDs.intersection(RadioSchedule.sourceIDs)
        if sourceIDs == before.1, !sources.isEmpty { sourceIDs = sources }
    }
    private func save() {
        attempted = true
        Task { if await radio.saveSchedule(bodyValue) { dismiss() } }
    }
    private var bodyValue: NodeJSON {
        let parts = GuDuuDateMath.calendar(RadioSchedule.zone(timezone)).dateComponents([.hour, .minute], from: target)
        return .object(["id": .string(identifier), "type": .string("radio"), "title": .string(title.trimmingCharacters(in: .whitespacesAndNewlines)),
                        "keywords": .array(words.map { .string($0) }), "source_ids": .array(sourceIDs.sorted().map { .string($0) }),
                        "language": .string(outputLanguage), "repeat": .string(recurrence), "timezone": .string(timezone),
                        "hour": .number(Double(parts.hour ?? 9)), "minute": .number(Double(parts.minute ?? 0)), "target": .number(target.timeIntervalSince1970.rounded()),
                        "lead_minutes": .number(Double(lead)), "enabled": .bool(enabled), "authorized": .bool(authorized)])
    }
}

struct RadioLibrarySection: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    var query = ""
    @State private var selected: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(AuthCopy.interface("Radio · Past episodes", language: language)).font(.headline)
            if model.radioLibrary.isEmpty { Text(AuthCopy.interface("Generated episodes are saved here and sync with your account.", language: language)).foregroundStyle(.secondary) }
            ForEach(model.radioLibrary.filter { query.isEmpty || $0["title"].text.localizedCaseInsensitiveContains(query) },id: \.dictionaryID) { episode in
                Button { selected=episode["id"].text } label: {
                    HStack(spacing: 16) {
                        Image(systemName:"waveform").font(.title2).foregroundStyle(TerminalTheme.accent)
                        VStack(alignment:.leading,spacing:8) {
                            Text(episode["title"].text).font(.headline)
                            Text(Date(timeIntervalSince1970:episode["created"].number),style:.date).font(.caption).foregroundStyle(.secondary)
                            Text(AuthCopy.format("%1$@ min · %2$@ sources", language: language, String(Int(episode["duration"].number)/60), String(Int(episode["source_count"].number)))).font(.caption).foregroundStyle(.secondary)
                        };Spacer();Image(systemName:"play.circle")
                    }.padding(18).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:16))
                }.buttonStyle(.plain)
            }
        }.sheet(isPresented:Binding(get:{selected != nil},set:{if !$0 {selected=nil}})) {
            NavigationStack { if let selected { RadioHistoryEpisode(model:model,id:selected) { self.selected=nil } } }
        }
    }
}
