// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

struct HomeIdea: Codable, Identifiable {
    let id: UUID
    var text: String
    let created: Date
    var stage: String? = nil
    var revision: String? = nil
    var goal: HomeIdeaGoal? = nil
    var state: String { stage ?? "inbox" }
    var displayText: String {
        var lines = text.components(separatedBy: "\n")
        guard !lines.isEmpty else { return text }
        lines[0] = lines[0].replacingOccurrences(of: "^(標題|\u{6807}\u{9898}|點子名稱|\u{70b9}子名\u{79f0}|Title)\\s*[:：]\\s*", with: "", options: [.regularExpression, .caseInsensitive])
        if let index = lines.indices.dropFirst().first(where: { !lines[$0].trimmingCharacters(in: .whitespaces).isEmpty }) {
            lines[index] = lines[index].replacingOccurrences(of: "^(內容|\u{5185}容|Content)\\s*[:：]\\s*", with: "", options: [.regularExpression, .caseInsensitive])
        }
        return lines.joined(separator: "\n")
    }

    /// Legacy records store title and body together. Split only at content boundaries,
    /// never at a character count; SwiftUI handles visual truncation independently.
    var listPresentation: (title: String, summary: String) {
        let lines = displayText.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard let first = lines.first else { return ("", "") }
        if lines.count > 1 {
            return (first, lines.dropFirst().joined(separator: " "))
        }
        // Single-line generated records commonly use "Title: Summary". Requiring
        // whitespace after ASCII colon preserves URLs, times and identifiers.
        if let separator = first.range(of: "：|:[ \t]+", options: .regularExpression) {
            let title = String(first[..<separator.lowerBound]).trimmingCharacters(in: .whitespaces)
            let summary = String(first[separator.upperBound...]).trimmingCharacters(in: .whitespaces)
            if !title.isEmpty && !summary.isEmpty { return (title, summary) }
        }
        return (first, "")
    }

    /// One list at a time; a search looks through every list so a match is never hidden by the filter.
    static func matching(_ ideas: [HomeIdea], stage: String, query: String) -> [HomeIdea] {
        let query = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return ideas.filter { query.isEmpty ? $0.state == stage : $0.text.localizedCaseInsensitiveContains(query) || $0.goal?.title.localizedCaseInsensitiveContains(query) == true }
    }

    static func decode(_ value: NodeJSON) -> HomeIdea? {
        guard let id = UUID(uuidString: value["id"].text), !value["text"].text.isEmpty,
              !value["revision"].text.isEmpty, ["inbox","aside","converted"].contains(value["stage"].text) else { return nil }
        var item = HomeIdea(id:id,text:value["text"].text,created:Date(timeIntervalSince1970:value["created"].number),stage:value["stage"].text,revision:value["revision"].text)
        if let goalID = UUID(uuidString:value["goal"]["id"].text) {
            let rows = value["goal"]["milestones"].items
            let milestones = rows.compactMap { row -> HomeGoalMilestone? in
                guard let id = UUID(uuidString:row["id"].text), !row["title"].text.isEmpty, case .bool(let completed) = row["completed"] else { return nil }
                return HomeGoalMilestone(id:id,title:row["title"].text,completed:completed,criteria:row["criteria"].text.nonempty,owner:row["owner"].text.nonempty,evidence:row["completion_evidence"]["text"].text.nonempty, operation:row["operation"] == .null ? nil : row["operation"], dependencies:row["depends_on"] == .null ? nil : row["depends_on"].items.compactMap { UUID(uuidString:$0.text) })
            }
            guard milestones.count == rows.count else { return nil }
            item.goal = HomeIdeaGoal(id:goalID,title:value["goal"]["title"].text,milestones:milestones,status:value["goal"]["status"].text,completionCriteria:value["goal"]["completion_criteria"].text,blocker:value["goal"]["blocker"].text,followupEnabled:value["goal"]["followup_enabled"].flag,thread:value["goal"]["thread"].text.nonempty,planningState:value["goal"]["planning"]["state"].text.nonempty,planningReason:value["goal"]["planning"]["reason"].text.nonempty,executionEvents:value["goal"]["execution_events"] == .null ? nil : value["goal"]["execution_events"].items,sourceTurn:value["goal"]["source_turn"].text.nonempty) }
        return item
    }
}
struct HomeIdeaGoal: Codable, Identifiable {
    let id: UUID; let title: String
    var milestones: [HomeGoalMilestone]? = nil
    var status: String? = nil
    var completionCriteria: String? = nil
    var blocker: String? = nil
    var followupEnabled: Bool? = nil
    var thread: String? = nil
    var planningState: String? = nil
    var planningReason: String? = nil
    var executionEvents: [NodeJSON]? = nil
    var sourceTurn: String? = nil
    var supportsInvestigation: Bool {
        let reads: Set<String> = ["gmail.read", "google.youtube", "notion.search", "notion.page", "dropbox.list", "slack.list", "slack.history", "github.repositories", "github.browse", "github.search", "mcp.query"]
        let operations = steps.compactMap { $0.operation?["name"].text }
        return !steps.isEmpty && operations.count == steps.count && operations.allSatisfy(reads.contains)
            && Set(operations.map { String($0.split(separator: ".")[0]) }).count >= 2
    }
    var steps: [HomeGoalMilestone] { milestones ?? [] }
    /// The first open step whose prerequisites are done.
    var nextStep: HomeGoalMilestone? {
        let done = Set(steps.filter(\.completed).map(\.id))
        return steps.first { !$0.completed && Set($0.dependencies ?? []).isSubset(of: done) }
    }
    /// Every step is done but the outcome itself has not been confirmed.
    var awaitsConfirmation: Bool { currentStatus == "active" && !steps.isEmpty && steps.allSatisfy(\.completed) }
    /// The next step is one only the user can report as done.
    var needsUser: Bool { currentStatus == "active" && nextStep?.canConfirmManually == true }
    var currentStatus: String {
        if status == "completed" && steps.contains(where: { !$0.completed }) { return "blocked" }
        return status?.isEmpty == false ? status! : "planned"
    }
    var statusLabel: String {
        switch currentStatus {
        case "active": return "In progress"
        case "blocked": return "Blocked"
        case "paused": return "Paused"
        case "completed": return "Completed"
        default: return "Planned"
        }
    }
}
struct HomeGoalMilestone: Codable, Identifiable, Equatable {
    let id: UUID; let title: String; let completed: Bool
    var criteria: String? = nil
    var owner: String? = nil
    var evidence: String? = nil
    var operation: NodeJSON? = nil
    var canConfirmManually: Bool { operation == nil && (owner == "user" || owner == nil) }
    var dependencies: [UUID]? = nil
}


/// Entry prompts clarify intent in chat; selecting a category does not create a goal.
enum GoalConversationStarter: String, CaseIterable, Identifiable {
    case health, relationships, finance, career, interests, productivity, other
    var id: String { rawValue }
    var symbol: String {
        switch self {
        case .health: "heart"
        case .relationships: "person.2"
        case .finance: "dollarsign"
        case .career: "briefcase"
        case .interests: "paintpalette"
        case .productivity: "laptopcomputer"
        case .other: "checkmark.square"
        }
    }
    func title(_ language: String) -> String {
        return AuthCopy.text("catalog.GoalConversationStarter::" + rawValue, language: AuthCopy.languages.contains(language) ? language : "en")
    }
    func prompt(_ language: String) -> String {
        let topic = title(language)
        return AuthCopy.format("ui.HomeGoalData.1", language: AuthCopy.languages.contains(language) ? language : "en", String(describing: topic), String(describing: topic.lowercased()))
    }
}

/// Only settings with implemented, confirmed native operations belong here.
enum SettingsConversationStarter: String, CaseIterable {
    case appearance = "Appearance", language = "Language", sidebar = "Sidebar"
    func prompt(_ language: String) -> String {
        let topic = AuthCopy.text("catalog.SettingsConversationStarter::" + rawValue.lowercased(), language: AuthCopy.languages.contains(language) ? language : "en")
        return AuthCopy.format("ui.HomeGoalData.2", language: AuthCopy.languages.contains(language) ? language : "en", String(describing: topic))
    }
}
