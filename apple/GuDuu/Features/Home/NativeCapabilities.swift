// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit
import UIKit

/// Only two allowlisted preferences may be changed, after an explicit confirmation.
enum NativeAppCapabilities {
    static let preferenceIntent = "ios.set_preference"
    static let languages = ["zh-Hant", "en", "ja", "ko"]
    enum Failure: Error { case invalid, confirmationRequired, stale, verificationFailed }

    static func value(_ key: String, defaults: UserDefaults) -> String {
        if key == "appearance" { return (defaults.object(forKey: "guduu.auth.dark") as? Bool ?? true) ? "dark" : "light" }
        return defaults.string(forKey: "guduu.auth.language") ?? "zh-Hant"
    }

    static func snapshot(defaults: UserDefaults = .standard) -> NodeJSON {
        let entries: [(String, String, String)] = [
            ("main_chat", "available", "existing_dialogue"),
            ("chat_history", "available", "manual_only"),
            ("attachments", "available", "manual_only"),
            ("voice_transcription", "available", "manual_only"),
            ("voice_messages", "unavailable", "unavailable"),
            ("channels", "available", "existing_channel_flow"),
            ("direct_messages", "available", "manual_only"),
            ("friends", "available", "manual_only"),
            ("ai_preferences", "available", "manual_only"),
            ("skills", "available", "existing_skill_flow"),
            ("appearance", "available", "confirm_on_device"),
            ("language", "available", "confirm_on_device"),
            ("account", "available", "manual_only"),
            ("plan_usage", "read_only", "manual_only"),
            ("devices", "requires_connection", "manual_only"),
            ("connectors", "requires_connection", "manual_only"),
            ("permissions", "unavailable", "unavailable"),
            ("channel_supervision", "unavailable", "unavailable"),
            ("notifications", "unavailable", "unavailable"),
            ("voice_avatar_settings", "unavailable", "unavailable"),
            ("alarms", "unavailable", "unavailable"),
            ("wallet", "unavailable", "unavailable"),
            ("credential_vault", "unavailable", "unavailable"),
            ("activity", "unavailable", "unavailable"),
            ("ideas", "unavailable", "unavailable"),
            ("goals", "unavailable", "unavailable"),
            ("resources", "unavailable", "unavailable")
        ]
        return .object([
            "version": .number(1), "platform": .string("ios"),
            "settings": .object([
                "appearance": .string(value("appearance", defaults: defaults)),
                "language": .string(value("language", defaults: defaults))
            ]),
            "features": .array(entries.map { .object(["id": .string($0.0), "availability": .string($0.1), "ai_access": .string($0.2)]) })
        ])
    }

    static func validate(_ params: [String: NodeJSON]) throws -> (String, String, String) {
        guard Set(params.keys) == ["setting", "value", "expected"],
              case .string(let key) = params["setting"], case .string(let target) = params["value"],
              case .string(let expected) = params["expected"] else { throw Failure.invalid }
        let allowed = key == "appearance" ? ["light", "dark"] : key == "language" ? languages : []
        guard allowed.contains(target), allowed.contains(expected) else { throw Failure.invalid }
        return (key, target, expected)
    }

    static func apply(_ params: [String: NodeJSON], confirmed: Bool, defaults: UserDefaults = .standard) throws -> NodeJSON {
        guard confirmed else { throw Failure.confirmationRequired }
        let (key, target, expected) = try validate(params)
        let current = value(key, defaults: defaults)
        guard current == expected || current == target else { throw Failure.stale }
        if key == "appearance" { defaults.set(target == "dark", forKey: "guduu.auth.dark") }
        else { defaults.set(target, forKey: "guduu.auth.language") }
        guard value(key, defaults: defaults) == target else { throw Failure.verificationFailed }
        return .object(["status": .string("verified"), "setting": .string(key), "value": .string(target),
                        "summary": .string(key + ": " + target + " ✓")])
    }
}


/// One native inventory for settings navigation, model context and local dispatch.
/// Catalog visibility, UI access and execution readiness are separate facts.
@MainActor enum NativeCapabilityRegistry {
    struct Feature {
        let id: String
        let page: String?
        let tab: String?
        let state: String
        init(_ id: String, page: String? = nil, tab: String? = nil, state: String = "available") {
            self.id = id; self.page = page; self.tab = tab; self.state = state
        }
    }
    // The v2/v3 wire catalog is fixed by the server contract. Local navigation
    // entries must not be added to every chat request without protocol support.
    static let mainAISurfaceFeatures: [Feature] = [
        .init("settings", page: "Settings"), .init("account", page: "Account"),
        .init("plan_usage", page: "Plan", state: "read_only"), .init("ai_preferences", page: "GuDuu AI"),
        .init("appearance", page: "Appearance"), .init("language", page: "Language"),
        .init("sidebar", page: "Sidebar"), .init("notifications", page: "Notifications", state: "requires_system_permission"),
        .init("devices", page: "Devices", state: "requires_connection"),
        .init("connectors", page: "Connectors", state: "requires_connection"), .init("ai_channels", page: "AI Channels", state: "planned"),
        .init("mcp", page: "MCP", state: "planned"), .init("skills", page: "Skills", state: "planned"),
        .init("device_data", page: "Device Data", state: "planned"),
        .init("permissions", page: "Permissions", state: "requires_service"),
        .init("channel_supervision", page: "Channels", state: "requires_service"),
        .init("voice_avatar_settings", page: "Voice", state: "unavailable"), .init("alarms", page: "Alarms", state: "unavailable"),
        .init("wallet", page: "Wallet", state: "unavailable"), .init("credential_vault", page: "Vault", state: "unavailable"),
        .init("main_chat", tab: "Main chat"), .init("activity", tab: "Feed", state: "requires_service"),
        .init("ideas", tab: "Ideas"), .init("goals", tab: "Goals", state: "requires_service"),
        .init("resources", tab: "Library", state: "requires_service"), .init("cli", tab: "CLI", state: "requires_connection"),
        .init("chat_history"), .init("attachments", state: "requires_user_selection"),
        .init("voice_transcription", state: "requires_system_permission"), .init("voice_messages", state: "requires_system_permission"),
        .init("channels"), .init("direct_messages"), .init("friends"), .init("workspaces"),
        .init("ai_memory", page: "GuDuu AI"), .init("ai_rules", page: "GuDuu AI"),
        .init("ai_personal", tab: "Main chat"), .init("ai_work", tab: "Main chat"),
        .init("ai_style", page: "GuDuu AI"), .init("ai_models", page: "GuDuu AI"),
        .init("sign_out", page: "Account", state: "requires_user_confirmation")
    ]
    static let features = mainAISurfaceFeatures
    static func feature(_ id: String) -> Feature? { features.first { $0.id == id } }
    static func settingsFeature(_ page: String) -> Feature? { features.first { $0.page == page } }
    static let localSettings = ["appearance", "language", "channel_limit", "direct_limit", "sidebar_collapsed"]
    /// Reported only when the node advertises runtime.skins_version >= 1: older nodes
    /// accept exactly `localSettings` and would reject the whole report otherwise.
    static let skinSetting = "skin"
    static let aiActions = ["name", "settings", "model_preferences", "model_consent", "personalization_save", "rules_save", "memory_save", "memory_toggle", "memory_preferences", "memory_accept", "memory_reject", "memory_delete"]
    static func validAIFields(_ fields: [String: NodeJSON]) -> Bool {
        let schemas: [String: Set<String>] = [
            "name": ["action", "name"], "settings": ["action", "enabled"],
            "rules_save": ["action", "text", "enabled"], "memory_preferences": ["action", "enabled"],
            "memory_toggle": ["action", "id", "enabled"], "memory_delete": ["action", "id"], "memory_reject": ["action", "id"],
            "model_preferences": ["action", "selection", "platform_model", "auto_premium_pools"],
            "model_consent": ["action", "accepted", "policy_version"],
            "personalization_save": ["action", "section", "value"],
            "memory_save": ["action", "id", "content", "enabled", "pinned", "expires_at", "replaces", "keep_both"],
            "memory_accept": ["action", "id", "content", "enabled", "pinned", "expires_at", "replaces", "keep_both"]
        ]
        guard let keys = schemas[fields["action"]?.text ?? ""] else { return false }
        return Set(fields.keys) == keys
    }
    static func preferenceValue(_ key: String, defaults: UserDefaults) -> String {
        switch key {
        case "appearance", "language": return NativeAppCapabilities.value(key, defaults: defaults)
        case "channel_limit": return String(defaults.object(forKey: "guduu.sidebar.channelLimit") as? Int ?? 5)
        case "direct_limit": return String(defaults.object(forKey: "guduu.sidebar.directLimit") as? Int ?? 5)
        case "sidebar_collapsed": return (defaults.bool(forKey: "guduu.home.sidebarCollapsed") ? "true" : "false")
        case skinSetting: return (Skin(rawValue: defaults.string(forKey: SkinStore.key) ?? "") ?? .standard).rawValue
        default: return ""
        }
    }
    static func validatePreference(_ p: [String: NodeJSON]) throws -> (String, String, String) {
        guard Set(p.keys) == ["setting", "value", "expected"], case .string(let key) = p["setting"],
              case .string(let value) = p["value"], case .string(let expected) = p["expected"],
              localSettings.contains(key) || key == skinSetting
        else { throw NativeAppCapabilities.Failure.invalid }
        let allowed: [String]
        switch key {
        case "appearance": allowed = ["light", "dark"]
        case "language": allowed = NativeAppCapabilities.languages
        case "sidebar_collapsed": allowed = ["true", "false"]
        case skinSetting: allowed = Skin.allCases.map(\.rawValue)
        default: allowed = (1...20).map(String.init)
        }
        guard allowed.contains(value), allowed.contains(expected) else { throw NativeAppCapabilities.Failure.invalid }
        return (key, value, expected)
    }
    static func applyPreference(_ p: [String: NodeJSON], confirmed: Bool, defaults: UserDefaults = .standard) throws -> NodeJSON {
        guard confirmed else { throw NativeAppCapabilities.Failure.confirmationRequired }
        let (key, value, expected) = try validatePreference(p)
        guard preferenceValue(key, defaults: defaults) == expected || preferenceValue(key, defaults: defaults) == value else { throw NativeAppCapabilities.Failure.stale }
        switch key {
        case "appearance", "language": return try NativeAppCapabilities.apply(p, confirmed: true, defaults: defaults)
        case "channel_limit": defaults.set(Int(value)!, forKey: "guduu.sidebar.channelLimit")
        case "direct_limit": defaults.set(Int(value)!, forKey: "guduu.sidebar.directLimit")
        case "sidebar_collapsed": defaults.set(value == "true", forKey: "guduu.home.sidebarCollapsed")
        case skinSetting:
            // The live store repaints every screen; other defaults (tests) are written directly.
            if defaults === UserDefaults.standard, let skin = Skin(rawValue: value) { SkinStore.shared.skin = skin }
            else { defaults.set(value, forKey: SkinStore.key) }
        default: throw NativeAppCapabilities.Failure.invalid
        }
        guard preferenceValue(key, defaults: defaults) == value else { throw NativeAppCapabilities.Failure.verificationFailed }
        return .object(["status": .string("verified"), "summary": .string(key + ": " + value), "setting": .string(key), "value": .string(value)])
    }
    static func snapshot(context: String, version: Int = 2, permissions: [String: String] = [:], serviceStates: [String: String] = [:], skins: Bool = false, defaults: UserDefaults = .standard) -> NodeJSON {
        #if targetEnvironment(macCatalyst)
        let platform = "mac_catalyst"
        #else
        let platform = UIDevice.current.userInterfaceIdiom == .pad ? "ipados" : "ios"
        #endif
        var report: [String: NodeJSON] = [
            "last_receipt": .null,
            "version": .number(version == 3 ? 3 : 2), "platform": .string(platform), "context": .string(context),
            "settings": .object(Dictionary(uniqueKeysWithValues: (localSettings + (skins ? [skinSetting] : [])).map { ($0, .string(preferenceValue($0, defaults: defaults))) })),
            "features": .array(mainAISurfaceFeatures.map { f in .object([
                "id": .string(f.id), "availability": .string(f.state),
                "ai_access": .string(f.state == "unavailable" ? "unavailable" : "open_on_device"),
                "service_state": .string(serviceStates[f.id] ?? (f.state == "planned" ? "not_implemented" : "unknown"))
            ]) }),
            "actions": .array((["app.open", "app.set_preference", "app.ai_update", "app.account_name", "app.idea_add"] + (version == 3 ? ["app.goal_update"] : [])).map(NodeJSON.string))
        ]
        if version == 3 {
            report["permissions"] = .object(Dictionary(uniqueKeysWithValues: ["microphone", "speech", "notifications"].map {
                ($0, .string(permissions[$0] ?? "unknown"))
            }))
        }
        return .object(report)
    }
}

struct NativeAppPresentation: Identifiable, Equatable {
    let id: UUID
    let target: String
    let context: String
}

/// Exact feature commands; IDs and a fresh server token are never inferred by the client.
struct NativeFeatureCommand {
    let token: String
    let command: NodeJSON
    let operation: String
    var feature: String {
        if operation.hasPrefix("folder_") || operation.hasPrefix("bookmark_") { return "library" }
        if operation.hasPrefix("skill_") { return "skills" }
        if ["history_recall_settings", "goal_reasoning_settings"].contains(operation) { return "reasoning" }
        if operation.hasPrefix("routine_") { return "routines" }
        return operation.hasPrefix("interest_") ? "interests" : "reminders"
    }
    init(_ params: [String: NodeJSON]) throws {
        let schemas: [String: Set<String>] = [
            "folder_create": ["name"], "folder_rename": ["id", "name"], "folder_delete": ["id"],
            "bookmark_set": ["turn", "folder"], "bookmark_remove": ["turn"],
            "interest_tag_enabled": ["section", "id", "enabled"], "interest_tag_feed": ["section", "id", "enabled"],
            "interest_preferences": ["enabled"], "interest_accept": ["id", "name"], "interest_reject": ["id"],
            "goal_schedule": ["settings"], "goal_delivery": ["enabled"],
            "history_recall_settings": ["enabled"], "goal_reasoning_settings": ["enabled"],
            "skill_install": ["id"], "skill_auto": ["enabled"], "skill_toggle": ["id", "enabled"], "skill_remove": ["id"],
            "skill_save": ["id", "name", "description", "content", "enabled"],
            "routine_save": ["routine"], "routine_pause": ["id"], "routine_delete": ["id"], "routine_run_now": ["id"]
        ]
        guard Set(params.keys) == ["token", "command"], case .string(let token) = params["token"],
              token.count == 64, token.allSatisfy({ $0.isHexDigit }), case .object(let fields) = params["command"],
              case .string(let operation) = fields["operation"], let keys = schemas[operation],
              Set(fields.keys) == keys.union(["operation"]) else { throw NativeAppCapabilities.Failure.invalid }
        for key in ["name", "id", "turn", "folder"] where keys.contains(key) {
            guard case .string(let value) = fields[key], value.count <= 100 else { throw NativeAppCapabilities.Failure.invalid }
        }
        if keys.contains("section"), !["personal", "work"].contains(fields["section"]?.text ?? "") { throw NativeAppCapabilities.Failure.invalid }
        if keys.contains("enabled"), case .bool = fields["enabled"] {} else if keys.contains("enabled") { throw NativeAppCapabilities.Failure.invalid }
        for (key, limit) in [("description", 200), ("content", 8000)] where keys.contains(key) {
            guard case .string(let value) = fields[key], !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, value.count <= limit else { throw NativeAppCapabilities.Failure.invalid }
        }
        if operation.hasPrefix("routine_") {
            if operation == "routine_save" { _ = try RoutineGrant(fields["routine", default: .null]) }
            else if UUID(uuidString: fields["id"]?.text ?? "")?.uuidString.lowercased() != fields["id"]?.text { throw NativeAppCapabilities.Failure.invalid }
        }
        if operation == "goal_schedule" {
            let settings = fields["settings", default: .null].dictionary
            guard Set(settings.keys).subtracting(["review_periods"]) == ["enabled", "timezone", "hour", "quiet_start", "quiet_end"],
                  case .bool = settings["enabled"], case .string(let zone) = settings["timezone"], TimeZone(identifier: zone) != nil else { throw NativeAppCapabilities.Failure.invalid }
            if let periods = settings["review_periods"] {
                guard case .array(let rows) = periods, (1...24).contains(rows.count) else { throw NativeAppCapabilities.Failure.invalid }
                var previous = -1
                for (index, row) in rows.enumerated() {
                    guard Set(row.dictionary.keys) == ["start", "minutes"],
                          case .number(let start) = row["start"], case .number(let minutes) = row["minutes"],
                          start.isFinite, minutes.isFinite, start.rounded() == start, minutes.rounded() == minutes,
                          (0...23).contains(start), (15...720).contains(minutes), Int(start) > previous,
                          index != 0 || start == 0 else { throw NativeAppCapabilities.Failure.invalid }
                    previous = Int(start)
                }
            }
            for key in ["hour", "quiet_start", "quiet_end"] {
                guard case .number(let value) = settings[key], value.isFinite, value.rounded() == value, (0...23).contains(value) else { throw NativeAppCapabilities.Failure.invalid }
            }
        }
        self.token = token; self.command = .object(fields); self.operation = operation
    }
    func summary(state: NodeJSON, language: String) -> String {
        func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
            if language.hasPrefix("zh") { return zh }; if language == "ja" { return ja }; if language == "ko" { return ko }; return en
        }
        let value = state["value"]
        let folder = value["folders"].items.first { $0["id"] == command["id"] }?["name"].text ?? ""
        let interest = (value["suggestions"].items + value["learned"].items).first { $0["id"] == command["id"] }?["name"].text ?? ""
        let enabled = command["enabled"].flag ? AuthCopy.interface("NativeCapabilities.Enable", language: language) : AuthCopy.interface("Disable", language: language)
        switch operation {
        case "history_recall_settings": return enabled + " · " + AuthCopy.interface("History recall; deleted and forgotten sources stay excluded.", language: language)
        case "goal_reasoning_settings": return enabled + " · " + AuthCopy.interface("Background replanning: at most one metered proposal per UTC day. Execution needs separate approval.", language: language)
        case "skill_auto": return enabled + " · " + AuthCopy.interface("Automatic skill discovery; no connector or system permissions are granted.", language: language)
        case "skill_toggle", "skill_remove":
            let name = value["items"].items.first { $0["id"] == command["id"] }?["name"].text ?? command["id"].text
            return (operation == "skill_remove" ? AuthCopy.interface("Remove skill", language: language) : enabled) + " · " + name
        case "skill_install":
            let item = value["installable"].items.first { $0["id"] == command["id"] } ?? .null
            return AuthCopy.interface("Install instruction text; no code execution or permission grants.", language: language) + "\n" + item["name"].text + "\n" + item["repository"].text + "\n" + item["commit"].text + "\n" + item["license"].text + " · " + AuthCopy.interface("Free", language: language)
        case "skill_save": return command["name"].text + "\n" + command["description"].text + "\n\n" + command["content"].text
        case "folder_create": return AuthCopy.interface("Create collection", language: language) + "\n" + command["name"].text
        case "folder_rename": return folder + " → " + command["name"].text
        case "folder_delete": return AuthCopy.interface("Delete collection", language: language) + "\n" + folder + "\n" + AuthCopy.interface("Keep all files; move bookmarks to Unfiled.", language: language)
        case "bookmark_set":
            let target = value["folders"].items.first { $0["id"] == command["folder"] }?["name"].text ?? AuthCopy.interface("Unfiled", language: language)
            return AuthCopy.interface("Bookmark file in", language: language) + " " + target + "\n" + command["turn"].text
        case "bookmark_remove": return AuthCopy.interface("Remove bookmark; keep original file", language: language) + "\n" + command["turn"].text
        case "interest_tag_enabled", "interest_tag_feed":
            let tag = value["profile"][command["section"].text].items.first { $0["id"] == command["id"] }
            let setting = operation == "interest_tag_feed"
                ? AuthCopy.interface("Feed recommendations", language: language)
                : AuthCopy.interface("Interest tag", language: language)
            return [tag?["name"].text ?? command["id"].text, setting, enabled].joined(separator: " · ")
        case "interest_preferences": return enabled + " · " + AuthCopy.interface("Interest discovery; disabling clears pending suggestions.", language: language)
        case "interest_accept": return interest + " → " + command["name"].text
        case "interest_reject": return AuthCopy.interface("Remove this interest suggestion and its linked tag", language: language) + "\n" + interest
        case "routine_save":
            let routine = command["routine"]; let schedule = routine["schedule"]
            let days = schedule["weekdays"].items.map { RoutineGrant.weekday(Int($0.number), language: language) }.joined(separator: " ")
            let page = routine["page"].text
            let time = String(format: "%02d:%02d", Int(schedule["hour"].number), Int(schedule["minute"].number))
            return routine["name"].text + "\n" + days + " · " + time + " · " + schedule["timezone"].text + "\n\n" + routine["instruction"].text + (page.isEmpty ? "" : "\n\n" + page) + "\n\n" + AuthCopy.interface(page.isEmpty ? "Each run makes one metered model call without tools, browsing or account access, and sends the reply to your private reminders. Changing this routine needs your confirmation again." : "Checked at most once a day at this time, without signing in. An unchanged page makes no model call. The first check or a change makes one metered call, and you are reminded privately only when it matches. Changing this routine needs your confirmation again.", language: language)
        case "routine_pause", "routine_delete", "routine_run_now":
            let item = value["items"].items.first { $0["id"] == command["id"] }
            let name = item?["name"].text ?? command["id"].text
            let runNow = item?["page"].text.isEmpty == false ? "Check this page once now (at most one metered model call)." : "Run routine once now (one metered model call)."
            let label = ["routine_pause": "Pause routine; resuming needs your confirmation again.", "routine_delete": "Delete routine; past run results stay in history.", "routine_run_now": runNow][operation]!
            return AuthCopy.interface(label, language: language) + "\n" + name
        case "goal_delivery": return enabled + " · " + AuthCopy.interface("Private goal reminders", language: language) + "\n" + value["delivery"]["room"].text + "\n" + AuthCopy.interface("System notification permission is unchanged.", language: language)
        default:
            let settings = command["settings"]
            let on = settings["enabled"].flag ? AuthCopy.interface("NativeCapabilities.Enable.179be98c", language: language) : AuthCopy.interface("NativeCapabilities.Disable", language: language)
            let cadence = settings["review_periods"].items.map { row in
                String(format: "%02d:00 → %d min", Int(row["start"].number), Int(row["minutes"].number))
            }.joined(separator: "\n")
            return on + " · " + AuthCopy.interface("Daily goal review", language: language) + "\n" + String(Int(settings["hour"].number)) + ":00 · " + settings["timezone"].text + "\n" + AuthCopy.interface("Quiet hours", language: language) + ": " + String(Int(settings["quiet_start"].number)) + ":00–" + String(Int(settings["quiet_end"].number)) + ":00" + (cadence.isEmpty ? "" : "\n" + cadence)
        }
    }
}

/// The exact routine content an owner approves. The digest and signed message
/// match the server byte for byte; both use only ASCII parts.
struct RoutineGrant: Equatable {
    let id: String, name: String, instruction: String, timezone: String
    let hour: Int, minute: Int, weekdays: [Int]
    /// One public web page to check. Absent for an ordinary routine.
    let page: String?
    init(_ value: NodeJSON) throws {
        let schedule = value["schedule"]
        func integer(_ v: NodeJSON, _ range: ClosedRange<Int>) throws -> Int {
            guard case .number(let n) = v, n.isFinite, n.rounded() == n, range.contains(Int(n)) else { throw NativeAppCapabilities.Failure.invalid }
            return Int(n)
        }
        func text(_ v: NodeJSON, _ limit: Int) throws -> String {
            guard case .string(let s) = v, !s.isEmpty, s.unicodeScalars.count <= limit, !s.contains("\0"),
                  s == s.trimmingCharacters(in: .whitespacesAndNewlines) else { throw NativeAppCapabilities.Failure.invalid }
            return s
        }
        let watches = value.dictionary.keys.contains("page")
        guard Set(value.dictionary.keys) == Set(["id", "name", "instruction", "schedule"] + (watches ? ["page"] : [])),
              Set(schedule.dictionary.keys) == ["timezone", "hour", "minute", "weekdays"],
              case .string(let id) = value["id"], UUID(uuidString: id)?.uuidString.lowercased() == id,
              case .string(let zone) = schedule["timezone"], TimeZone(identifier: zone) != nil,
              case .array(let days) = schedule["weekdays"], (1...7).contains(days.count) else { throw NativeAppCapabilities.Failure.invalid }
        let weekdays = try days.map { try integer($0, 1...7) }
        guard weekdays == Array(Set(weekdays)).sorted() else { throw NativeAppCapabilities.Failure.invalid }
        self.id = id; self.name = try text(value["name"], 80); self.instruction = try text(value["instruction"], 2000)
        self.timezone = zone; self.hour = try integer(schedule["hour"], 0...23); self.minute = try integer(schedule["minute"], 0...59)
        self.weekdays = weekdays
        self.page = watches ? try RoutineGrant.address(value["page"]) : nil
    }
    /// The same address rules as the server, so the card never signs one it would refuse.
    static func address(_ value: NodeJSON) throws -> String {
        guard case .string(let s) = value, s.unicodeScalars.count <= 1500, s.hasPrefix("https://"),
              s.unicodeScalars.allSatisfy({ (33...126).contains($0.value) }), !s.contains("\\"),
              let parts = URLComponents(string: s), let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.fragment == nil, parts.port == nil || parts.port == 443 else { throw NativeAppCapabilities.Failure.invalid }
        return s
    }
    static func hex<D: Sequence>(_ bytes: D) -> String where D.Element == UInt8 { bytes.map { String(format: "%02x", $0) }.joined() }
    static func sha(_ text: String) -> String { hex(SHA256.hash(data: Data(text.utf8))) }
    var digest: String {
        RoutineGrant.sha(([page == nil ? "guduu-routine-v1" : "guduu-routine-v2", RoutineGrant.sha(name), RoutineGrant.sha(instruction), RoutineGrant.sha(timezone),
                          String(format: "%02d", hour), String(format: "%02d", minute), weekdays.map(String.init).joined(separator: ",")] + (page.map { [RoutineGrant.sha($0)] } ?? [])).joined(separator: "\n"))
    }
    func message(binding: String, device: String, generation: String) throws -> Data {
        try JSONEncoder().encode(["guduu-privacy-pair-v1", "routine-grant", binding, device, generation, id, digest])
    }
    static func weekday(_ day: Int, language: String) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = Locale(identifier: language.hasPrefix("zh") ? "zh-Hant" : language)
        let symbols = calendar.shortWeekdaySymbols
        return (1...7).contains(day) ? symbols[day % 7] : ""
    }
}

/// Local file authority comes from a document-picker URL, never a model path.
/// The journal is written before mutation; reopening an interrupted operation only reads back.
struct LocalFileCommand: Codable, Equatable {
    let operation: String
    let path: String
    let text: String
    init(operation: String, path: String, text: String) throws {
        guard ["read", "create", "replace", "remove"].contains(operation),
              !path.isEmpty, path.utf8.count <= 240, ![".", ".."].contains(path),
              !path.contains("/"), !path.contains("\\"), !path.contains(":"),
              !path.unicodeScalars.contains(where: { $0.value < 32 }),
              text.utf8.count <= 64000, !text.contains("\0"),
              operation == "create" || operation == "replace" || text.isEmpty
        else { throw NativeAppCapabilities.Failure.invalid }
        self.operation = operation; self.path = path; self.text = text
    }
}

@MainActor
final class LocalFileExecution {
    struct Record: Codable {
        let command: LocalFileCommand
        let folder: String
        let before: String
        var state: String
        var result: String
    }
    private let journal: URL
    private let key: SymmetricKey
    init(journal: URL, key: Data) { self.journal = journal; self.key = SymmetricKey(data: key) }
    private func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
    private func inspect(_ url: URL) throws -> (String, Data?) {
        let values: URLResourceValues
        do { values = try url.resourceValues(forKeys: [.isSymbolicLinkKey, .isRegularFileKey, .fileSizeKey, .fileResourceIdentifierKey]) }
        catch let error as NSError where error.domain == NSCocoaErrorDomain && [NSFileReadNoSuchFileError, NSFileNoSuchFileError].contains(error.code) { return ("absent", nil) }
        guard values.isSymbolicLink == false, values.isRegularFile == true, (values.fileSize ?? 64001) <= 64000 else { throw NativeAppCapabilities.Failure.invalid }
        let data = try Data(contentsOf: url, options: .uncached)
        guard data.count <= 64000, String(data: data, encoding: .utf8) != nil else { throw NativeAppCapabilities.Failure.invalid }
        return (digest(data), data)
    }
    private func save(_ record: Record) throws {
        try FileManager.default.createDirectory(at: journal.deletingLastPathComponent(), withIntermediateDirectories: true)
        let sealed = try AES.GCM.seal(JSONEncoder().encode(record), using: key, authenticating: Data(journal.lastPathComponent.utf8))
        guard let bytes = sealed.combined else { throw NativeAppCapabilities.Failure.verificationFailed }
        try bytes.write(to: journal, options: [.atomic, .completeFileProtectionUnlessOpen])
    }
    func status() throws -> Record? {
        guard FileManager.default.fileExists(atPath: journal.path) else { return nil }
        let box = try AES.GCM.SealedBox(combined: Data(contentsOf: journal))
        return try JSONDecoder().decode(Record.self, from: AES.GCM.open(box, using: key, authenticating: Data(journal.lastPathComponent.utf8)))
    }
    func prepare(_ command: LocalFileCommand, folder: URL) throws -> Record {
        guard folder.isFileURL, try folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]).isDirectory == true,
              try folder.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == false else { throw NativeAppCapabilities.Failure.invalid }
        if let old = try status() {
            guard old.command == command, old.folder == folder.standardizedFileURL.path else { throw NativeAppCapabilities.Failure.stale }
            return old
        }
        let url = folder.appendingPathComponent(command.path)
        let (before, _) = try inspect(url)
        guard command.operation == "create" ? before == "absent" : before != "absent" else { throw NativeAppCapabilities.Failure.stale }
        let record = Record(command: command, folder: folder.standardizedFileURL.path, before: before, state: "prepared", result: "")
        try save(record); return record
    }
    func perform(_ command: LocalFileCommand, folder: URL, confirmed: Bool) throws -> Record {
        guard confirmed else { throw NativeAppCapabilities.Failure.confirmationRequired }
        var record = try prepare(command, folder: folder)
        if record.state == "verified" { return record }
        if record.state == "dispatching" || record.state == "uncertain" { return try recover(command, folder: folder) }
        guard record.state == "prepared" else { throw NativeAppCapabilities.Failure.stale }
        let url = folder.appendingPathComponent(command.path)
        var coordinationError: NSError?
        var operationError: Error?
        let coordinator = NSFileCoordinator()
        coordinator.coordinate(writingItemAt: url, options: [], error: &coordinationError) { coordinated in
            do {
                let (current, data) = try self.inspect(coordinated)
                guard current == record.before else { throw NativeAppCapabilities.Failure.stale }
                record.state = "dispatching"; try self.save(record)
                switch command.operation {
                case "read": record.result = String(data: data ?? Data(), encoding: .utf8) ?? ""
                case "create": try Data(command.text.utf8).write(to: coordinated, options: .withoutOverwriting)
                case "replace": try Data(command.text.utf8).write(to: coordinated, options: .atomic)
                case "remove": try FileManager.default.removeItem(at: coordinated)
                default: throw NativeAppCapabilities.Failure.invalid
                }
                let (after, _) = try self.inspect(coordinated)
                let expected = command.operation == "remove" ? "absent" : command.operation == "read" ? record.before : self.digest(Data(command.text.utf8))
                guard after == expected else { throw NativeAppCapabilities.Failure.verificationFailed }
                record.state = "verified"; try self.save(record)
            } catch { operationError = error }
        }
        if let error = coordinationError ?? operationError as NSError? { throw error }
        return record
    }
    func recover(_ command: LocalFileCommand, folder: URL) throws -> Record {
        guard var record = try status(), record.command == command, record.folder == folder.standardizedFileURL.path,
              ["dispatching", "uncertain", "verified"].contains(record.state) else { throw NativeAppCapabilities.Failure.stale }
        let (current, data) = try inspect(folder.appendingPathComponent(command.path))
        let expected = command.operation == "remove" ? "absent" : command.operation == "read" ? record.before : digest(Data(command.text.utf8))
        record.state = current == expected ? "verified" : "uncertain"
        if command.operation == "read", current == expected { record.result = String(data: data ?? Data(), encoding: .utf8) ?? "" }
        try save(record); return record
    }
}

@MainActor
enum NativeMacOperations {
    #if DEBUG
    /// Test seam only: a fake adapter for model tests where the Mac plug-in is absent.
    static var testAdapter: GuDuuMacOperationsProtocol?
    static var adapter: GuDuuMacOperationsProtocol? { testAdapter ?? bundled }
    #else
    static var adapter: GuDuuMacOperationsProtocol? { bundled }
    #endif
    private static let bundled: GuDuuMacOperationsProtocol? = {
        #if targetEnvironment(macCatalyst)
        guard let url = Bundle.main.builtInPlugInsURL?.appendingPathComponent("GuDuuMacOperations.bundle"),
              let bundle = Bundle(url: url), bundle.load(),
              let type = bundle.principalClass as? NSObject.Type,
              let instance = type.init() as? GuDuuMacOperationsProtocol else { return nil }
        return instance
        #else
        return nil
        #endif
    }()
    static func status() -> NodeJSON {
        guard let text = adapter?.status(), let data = text.data(using: .utf8),
              let value = try? JSONDecoder().decode(NodeJSON.self, from: data) else { return .object(["status": .string("unsupported_platform")]) }
        return value
    }
    static func execute(_ request: [String: String]) async throws -> NodeJSON {
        guard let adapter, let data = try? JSONSerialization.data(withJSONObject: request),
              let text = String(data: data, encoding: .utf8) else { throw NativeAppCapabilities.Failure.invalid }
        let reply = await withCheckedContinuation { continuation in
            adapter.perform(text) { continuation.resume(returning: $0) }
        }
        guard reply.utf8.count <= 6 * 1024 * 1024, let bytes = reply.data(using: .utf8) else { throw NativeAppCapabilities.Failure.verificationFailed }
        return try JSONDecoder().decode(NodeJSON.self, from: bytes)
    }
}
