// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct ScheduleCenter: View {
    let model: HomeModel
    @State private var editing: NodeJSON?
    @State private var showEditor = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                HStack {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("~/ schedules").font(.caption.monospaced()).foregroundStyle(.secondary)
                        Text(AuthCopy.interface("Schedules", language: language)).font(.system(size: 28, weight: .semibold))
                        Text(AuthCopy.interface("Choose when things start, or when they should be ready.", language: language)).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button { editing = nil; showEditor = true } label: { Label(AuthCopy.interface("New schedule", language: language), systemImage: "plus").padding(12) }
                        .background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 12)).foregroundStyle(TerminalTheme.buttonInk)
                        .disabled(!model.radioGenerator.connected).accessibilityIdentifier("schedule.new")
                }
                FeatureHelp(text: AuthCopy.interface("Runs in the cloud even when the app is closed. Completed episodes appear in Library. Ready-by times are targets, not guarantees.", language: language))
                    .font(.system(size: 13)).foregroundStyle(.secondary)
                if !model.radioGenerator.connected { Text(AuthCopy.interface("Connect NotebookLM in Radio settings first", language: language)).foregroundStyle(.secondary) }
                if let error = model.radioGenerator.scheduleError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
                if model.radioGenerator.schedules.isEmpty {
                    VStack(alignment: .leading, spacing: 12) {
                        Label(AuthCopy.interface("Wake up to your radio", language: language), systemImage: "sun.max").font(.headline)
                        Text(AuthCopy.interface("For example: finance and AI news, ready by 09:00 every day.", language: language))
                    }.padding(20).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                }
                ForEach(model.radioGenerator.schedules, id: \.dictionaryID) { rule in
                    scheduleCard(rule)
                }
                if !model.radioGenerator.scheduleRuns.isEmpty {
                    Text(AuthCopy.interface("Run history", language: language)).font(.headline)
                    ForEach(model.radioGenerator.scheduleRuns, id: \.dictionaryID) { run in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(run["title"].text).font(.system(size: 15, weight: .medium))
                            Text(runStatus(run)).font(.footnote).foregroundStyle(.secondary)
                            Text(Date(timeIntervalSince1970: run["target"].number), style: .time).font(.caption)
                        }.padding(16).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    }
                }
                RoutineScheduleSection(model: model, language: language)
                VStack(alignment: .leading, spacing: 14) {
                    Text(AuthCopy.interface("More scheduled tasks", language: language)).font(.headline)
                    ForEach([AuthCopy.interface("Organize library", language: language),AuthCopy.interface("Goal reminders", language: language),AuthCopy.interface("Send messages", language: language)], id: \.self) { name in
                        Button(name + AuthCopy.interface(" · Coming soon", language: language)) {}.disabled(true)
                    }
                }.foregroundStyle(TerminalTheme.ink.opacity(0.35))
            }.padding(24).frame(maxWidth: 1000).frame(maxWidth: .infinity)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .task { while !Task.isCancelled { await model.refreshRoutines(); await model.refreshRadioGeneration(); await model.radioGenerator.refreshSchedules(); try? await Task.sleep(for: .seconds(10)) } }
            .sheet(isPresented: $showEditor) { RadioScheduleEditor(model: model, existing: editing) }
    }
    private func scheduleCard(_ rule: NodeJSON) -> some View {
        let dispatched = rule["repeat"].text == "once" && model.radioGenerator.scheduleRuns.contains {
            $0["schedule_id"] == rule["id"]
        }
        let status = rule["enabled"].flag ? AuthCopy.interface("Enabled", language: language) :
            (dispatched ? AuthCopy.interface("Dispatched", language: language) : AuthCopy.interface("ScheduleCenter.Paused", language: language))
        let frequency = rule["repeat"].text == "daily" ? AuthCopy.interface("Every day", language: language) :
            (rule["repeat"].text == "weekdays" ? AuthCopy.interface("Weekdays", language: language) : AuthCopy.interface("Once", language: language))
        let languages = ["zh_Hans":AuthCopy.interface("Mandarin Chinese", language: language), "zh_Hant":"繁體中文", "en":"English", "ja":"日本語", "ko":"한국어"]
        let outputLanguage = languages[rule["language"].text] ?? rule["language"].text
        let clock = String(format: "%02d:%02d", Int(rule["hour"].number), Int(rule["minute"].number))
        let timing = [clock, rule["timezone"].text, outputLanguage].joined(separator: " · ")
        let lead = Int(rule["lead_minutes"].number)
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(rule["title"].text, systemImage: "waveform").font(.headline)
                Spacer()
                Text(status).font(.caption).foregroundStyle(.secondary)
            }
            Text(rule["keywords"].items.map(\.text).joined(separator: " · ")).font(.system(size: 15))
            Text(frequency)
            Text(Date(timeIntervalSince1970: rule["next_target"].number), style: .date)
            Text(timing).font(.footnote)
            Text(AuthCopy.format("format.ScheduleCenter.1", language: language, String(describing: lead)))
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Button(AuthCopy.interface("ScheduleCenter.Edit", language: language)) { editing = rule; showEditor = true }
                Spacer()
                Button(rule["enabled"].flag ? AuthCopy.interface("ScheduleCenter.Pause", language: language) : AuthCopy.interface("ScheduleCenter.Enable", language: language)) {
                    Task {
                        _ = await model.radioGenerator.saveSchedule(
                            .object(["id": rule["id"], "enabled": .bool(!rule["enabled"].flag)]), toggle: true)
                    }
                }.disabled(model.radioGenerator.busy || !model.radioGenerator.connected || dispatched)
            }
        }.padding(20).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
    }

    private func runStatus(_ run: NodeJSON) -> String {
        if let job = model.radioGenerator.jobs.first(where: { $0["id"] == run["job_id"] }) {
            if job["status"].text == "completed" {
                guard model.radioLibrary.contains(where: { $0["id"] == job["id"] }) else { return AuthCopy.interface("Generated; awaiting library sync", language: language) }
                return job["completed"].number > run["target"].number ? AuthCopy.interface("Completed after target", language: language) : AuthCopy.interface("Generated · Listen in Library", language: language) }
            if ["failed","needs_review"].contains(job["status"].text) { return AuthCopy.interface("Needs review; not replayed", language: language) }
            return Date().timeIntervalSince1970 > run["target"].number ? AuthCopy.interface("Generating · Delayed", language: language) : AuthCopy.interface("Generating radio", language: language)
        }
        switch run["status"].text {
        case "no_sources": return AuthCopy.interface("No matching fresh sources; not generated", language: language)
        case "missed": return AuthCopy.interface("Missed target; skipped", language: language)
        case "collecting": return AuthCopy.interface("Collecting matching sources", language: language)
        default: return AuthCopy.interface("Result needs review", language: language)
        }
    }
}

struct RadioScheduleEditor: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    let existing: NodeJSON?
    @Environment(\.dismiss) private var dismiss
    @State private var identifier = UUID().uuidString.lowercased()
    @State private var title = AuthCopy.interface("Morning radio", language: AuthCopy.language)
    @State private var keywords = AuthCopy.interface("Finance, AI", language: AuthCopy.language)
    @State private var sourceIDs = Set(HomeModel.feedSourceOptions.filter { !$0.0.hasPrefix("youtube-") && !$0.0.hasPrefix("x-") }.map { $0.0 })
    @State private var outputLanguage = "zh_Hans"
    @State private var recurrence = "daily"
    @State private var target = Calendar.current.nextDate(after: Date(), matching: DateComponents(hour: 9), matchingPolicy: .nextTime) ?? Date().addingTimeInterval(3600)
    @State private var timezone = TimeZone.current.identifier
    @State private var lead = 30
    @State private var authorized = false
    @State private var loaded = false
    @State private var enabled = true
    private var words: [String] { keywords.replacingOccurrences(of: "，", with: ",").split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } }
    var body: some View {
        NavigationStack {
            Form {
                Section(AuthCopy.interface("Radio · Ready by a set time", language: language)) {
                    TextField(AuthCopy.interface("Schedule name", language: language), text: $title).accessibilityIdentifier("schedule.title")
                    TextField(AuthCopy.interface("Keywords, separated by commas", language: language), text: $keywords).accessibilityIdentifier("schedule.keywords")
                    FeatureHelp(text: AuthCopy.interface("Collects the last 24 hours from Feed's public news and social sources, filters by keyword, removes duplicates and picks up to 5 source excerpts. Nothing is generated when no source matches.", language: language)).font(.footnote).foregroundStyle(.secondary)
                    GuDuuDisclosure(AuthCopy.interface("Sources", language: language), count: sourceIDs.count) {
                        ForEach(HomeModel.feedSourceOptions.filter { !$0.0.hasPrefix("youtube-") && !$0.0.hasPrefix("x-") }, id: \.0) { source in
                            GuDuuToggle(AuthCopy.interface(source.1, language: language), isOn: Binding(get: { sourceIDs.contains(source.0) }, set: { if $0 { sourceIDs.insert(source.0) } else { sourceIDs.remove(source.0) } }))
                        }
                    }
                    GuDuuPicker(AuthCopy.interface("Episode language", language: language), selection: $outputLanguage, options: [("zh_Hans", AuthCopy.interface("ScheduleCenter.Mandarin Chinese", language: language)), ("zh_Hant", "繁體中文"), ("en", "English"), ("ja", "日本語"), ("ko", "한국어")], showsTitle: true)
                    GuDuuPicker(AuthCopy.interface("Repeat", language: language), selection: $recurrence, options: [("daily", AuthCopy.interface("Every day", language: language)), ("weekdays", AuthCopy.interface("ScheduleCenter.Weekdays", language: language)), ("once", AuthCopy.interface("Once", language: language))], showsTitle: true)
                    GuDuuDatePicker(AuthCopy.interface("Ready by", language: language), selection: $target, parts: recurrence == "once" ? .dateAndTime : .time, timeZone: TimeZone(identifier: timezone) ?? .current)
                    GuDuuPicker(AuthCopy.interface("Time zone", language: language), selection: $timezone, options: Array(Set([TimeZone.current.identifier,"America/Los_Angeles","Asia/Shanghai","Asia/Taipei","Asia/Tokyo","Europe/London","UTC"])).sorted().map { ($0, $0) }, showsTitle: true)
                    GuDuuPicker(AuthCopy.interface("Start early", language: language), selection: $lead, options: [5,15,30,60].map { ($0, AuthCopy.format("%1$@ min", language: language, String($0))) }, showsTitle: true)
                    GuDuuToggle(AuthCopy.interface("Enable schedule", language: language), isOn: $enabled)
                }
                Section(AuthCopy.interface("Confirm automatic generation", language: language)) {
                    Text(AuthCopy.interface("When enabled, the cloud collects public sources by the rules above and sends them to your NotebookLM, using its generation quota. Each episode keeps its actual sources; private chats are not read. Your device can be off, and completion may be late. Schedules pause if NotebookLM is disconnected, and you need to enable them again after reconnecting.", language: language)).font(.footnote)
                    GuDuuToggle(AuthCopy.interface("I agree to automatic generation under these rules", language: language), isOn: $authorized).accessibilityIdentifier("schedule.consent")
                }
                if let error = model.radioGenerator.scheduleError { Text(error).foregroundStyle(TerminalTheme.error) }
                Button { Task { if await model.radioGenerator.saveSchedule(bodyValue) { dismiss() } } } label: {
                    Text(AuthCopy.interface("Save schedule", language: language)).frame(maxWidth: .infinity).padding(10)
                }.listRowBackground(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk)
                    .disabled(sourceIDs.isEmpty || !authorized || title.isEmpty || title.count>160 || words.isEmpty || words.count>8 || words.contains(where: {$0.count>60}) || model.radioGenerator.busy)
                    .accessibilityIdentifier("schedule.save")
            }.scrollContentBackground(.hidden).background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Radio schedule", language: language)) { Button(AuthCopy.interface("Cancel", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)).disabled(model.radioGenerator.busy) }
                .task { guard !loaded else { return }; loaded = true; await model.refreshFeedPreferences(); if let r=existing {
                    identifier=r["id"].text;title=r["title"].text;keywords=r["keywords"].items.map(\.text).joined(separator:", ");outputLanguage=r["language"].text;recurrence=r["repeat"].text;timezone=r["timezone"].text;lead=Int(r["lead_minutes"].number);enabled=r["enabled"].flag
                    target=Date(timeIntervalSince1970:r["next_target"].number)
                    if case .array = r["source_ids"] { sourceIDs = Set(r["source_ids"].items.map(\.text)).intersection(HomeModel.feedSourceOptions.filter { !$0.0.hasPrefix("youtube-") && !$0.0.hasPrefix("x-") }.map { $0.0 }) }
                } else if model.feedPreferencesLoaded {
                    keywords = model.feedKeywords.joined(separator: ", "); sourceIDs = model.feedSourceIDs.intersection(HomeModel.feedSourceOptions.filter { !$0.0.hasPrefix("youtube-") && !$0.0.hasPrefix("x-") }.map { $0.0 })
                } }
        }.tint(TerminalTheme.accent).interactiveDismissDisabled(model.radioGenerator.busy)
    }
    private var bodyValue: NodeJSON {
        var calendar=Calendar.current; calendar.timeZone=TimeZone(identifier:timezone) ?? .current
        let parts=calendar.dateComponents([.hour,.minute],from:target)
        return .object(["id":.string(identifier),"type":.string("radio"),"title":.string(title),"keywords":.array(words.map { .string($0) }),"source_ids":.array(sourceIDs.sorted().map { .string($0) }),"language":.string(outputLanguage),"repeat":.string(recurrence),"timezone":.string(timezone),"hour":.number(Double(parts.hour ?? 9)),"minute":.number(Double(parts.minute ?? 0)),"target":.number(target.timeIntervalSince1970),"lead_minutes":.number(Double(lead)),"enabled":.bool(enabled),"authorized":.bool(authorized)])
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
