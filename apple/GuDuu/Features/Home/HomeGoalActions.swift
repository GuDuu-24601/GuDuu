// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

@MainActor
extension HomeModel {
    func saveGoalSchedule(revision: String, settings: [String: NodeJSON]) async throws {
        try check()
        guard !controlBusy, ai["goal_schedule"]["revision"].text == revision,
              Set(settings.keys).subtracting(["review_periods", "saved_message_notices"]) == Set(["timezone", "hour", "enabled", "quiet_start", "quiet_end"]) else { throw AuthFailure.invalidResponse }
        controlBusy = true
        defer { controlBusy = false }
        do {
            _ = try await api.ai(["action": .string("goal_schedule"), "revision": .string(revision), "settings": .object(settings)])
            try check()
        } catch { await reconcileAI(); throw error }
        await reconcileAI()
    }

    func goalAction(_ idea: HomeIdea, fields: [String: NodeJSON]) async throws {
        try check()
        guard !controlBusy, !ideasBusy, let revision = idea.revision,
              let current = ideas.first(where: { $0.id == idea.id }), current.revision == revision,
              current.goal != nil else { throw AuthFailure.invalidResponse }
        let allowed = ["personal_ideas", "goal_automation", "goal_automation_review", "goal_execution_review", "goal_automation_retry"]
        guard allowed.contains(fields["action"]?.text ?? "") else { throw AuthFailure.invalidResponse }
        var body = fields
        body["revision"] = .string(revision)
        if body["action"]?.text == "personal_ideas" { body["id"] = .string(idea.id.uuidString.lowercased()) }
        if body["action"]?.text == "goal_automation" { body["goal"] = .string(idea.id.uuidString.lowercased()) }
        controlBusy = true
        defer { controlBusy = false }
        do {
            _ = try await api.ai(body)
            try check()
        } catch {
            // Read back an uncertain write; never repeat a grant, review or operation.
            await reconcileIdeas(); await reconcileAI()
            throw error
        }
        await reconcileIdeas(); await reconcileAI()
    }

    func setGoalState(_ idea: HomeIdea, status: String) async throws {
        guard ["active", "paused", "completed"].contains(status),
              status != "completed" || (idea.goal?.steps.isEmpty == false && idea.goal!.steps.allSatisfy(\.completed)) else { throw AuthFailure.invalidResponse }
        try await goalAction(idea, fields: ["action": .string("personal_ideas"), "mode": .string("goal_state"), "status": .string(status)])
        try check()
        guard ideasError == nil, ideas.first(where: { $0.id == idea.id })?.goal?.currentStatus == status
        else { throw AuthFailure.invalidResponse }
    }

    func stopGoalPlan(_ idea: HomeIdea, grantID: String) async throws {
        guard !grantID.isEmpty else {
            try await approveGoalPlan(idea, enabled: false)
            return
        }
        try check()
        guard !controlBusy, let revision = idea.revision else { throw AuthFailure.invalidResponse }
        controlBusy = true
        defer { controlBusy = false }
        let fields: [String: NodeJSON] = [
            "action": .string("goal_automation"), "goal": .string(idea.id.uuidString.lowercased()),
            "expected_grant": .string(grantID), "revision": .string(revision), "enabled": .bool(false),
            "max_actions": .number(1), "finish": .string("review")
        ]
        func stopped(_ state: NodeJSON) -> Bool {
            state["goal_automation"]["grants"].items.contains {
                $0["goal"].text == idea.id.uuidString.lowercased() &&
                $0["grant_id"].text == grantID && $0["enabled"] == .bool(false)
            }
        }
        do {
            let receipt = try await api.ai(fields)
            try check()
            guard stopped(receipt) else { throw AuthFailure.invalidResponse }
        } catch {
            await reconcileAI()
            try check()
            guard stopped(ai) else { throw error }
            return
        }
        await reconcileAI()
    }

    func approveGoalPlan(_ idea: HomeIdea, enabled: Bool, limit: Int = 20, finishWhenVerified: Bool = false, synthesize: Bool = false, parallelAnalysis: Bool = false, analysisCalls: Int = 3, analysisWidth: Int = 2, restartReads: Bool = false) async throws {
        guard (1...20).contains(limit), let goal = idea.goal, !enabled || (goal.currentStatus == "active" && (restartReads || goal.steps.contains { !$0.completed && $0.operation != nil })) else { throw AuthFailure.invalidResponse }
        guard !synthesize || (goal.supportsInvestigation && !finishWhenVerified) else { throw AuthFailure.invalidResponse }
        var fields: [String: NodeJSON] = ["action": .string("goal_automation"), "enabled": .bool(enabled), "max_actions": .number(Double(limit)), "finish": .string(finishWhenVerified ? "all_verified" : "review")]
        if synthesize { fields["synthesize"] = .bool(true) }
        if parallelAnalysis {
            guard synthesize, ai["goal_automation"]["investigation_version"].number >= 2 else { throw AuthFailure.invalidResponse }
            let callLimit = Int(ai["goal_automation"]["analysis_call_limit"].number)
            if callLimit >= 2 {
                guard analysisCalls >= 2, analysisCalls <= callLimit, (1..<analysisCalls).contains(analysisWidth) else { throw AuthFailure.invalidResponse }
                fields["max_analysis_calls"] = .number(Double(analysisCalls))
                fields["max_parallel_analysts"] = .number(Double(analysisWidth))
            } else if analysisCalls != 3 || analysisWidth != 2 {
                throw AuthFailure.invalidResponse
            }
            fields["parallel_analysis"] = .bool(true)
        }
        if restartReads { guard synthesize && goal.supportsInvestigation else { throw AuthFailure.invalidResponse }; fields["restart_reads"] = .bool(true) }
        try await goalAction(idea, fields: fields)
    }

    func readGoalResult(_ run: String) async throws -> NodeJSON {
        try check()
        guard ai["goal_automation"]["events"].items.contains(where: { $0["id"].text == run && $0["has_result"].flag }) else { throw AuthFailure.invalidResponse }
        let value = try await api.ai(["action": .string("goal_automation_result"), "run": .string(run)])
        try check()
        guard value["goal_result"]["run"].text == run else { throw AuthFailure.invalidResponse }
        return value["goal_result"]
    }

    /// Only an active goal's incomplete, user-owned step whose prerequisites are done may be
    /// confirmed by hand; AI-owned steps complete only from verified results.
    nonisolated static func canConfirmManually(_ step: HomeGoalMilestone, in goal: HomeIdeaGoal?) -> Bool {
        guard let goal, goal.currentStatus == "active", step.canConfirmManually, !step.completed,
              goal.steps.contains(step) else { return false }
        return Set(step.dependencies ?? []).isSubset(of: Set(goal.steps.filter(\.completed).map(\.id)))
    }

    /// A step reported by the user can be corrected, unless a finished step was built on it.
    nonisolated static func canReopenManually(_ step: HomeGoalMilestone, in goal: HomeIdeaGoal?) -> Bool {
        guard let goal, step.completed, step.canConfirmManually, goal.steps.contains(step) else { return false }
        return !goal.steps.contains { $0.completed && ($0.dependencies ?? []).contains(step.id) }
    }
    /// Reopens a step after an explicit confirmation. A completed goal returns to in progress on the node.
    func reopenManualGoalStep(_ idea: HomeIdea, step: HomeGoalMilestone) async throws {
        guard Self.canReopenManually(step, in: idea.goal) else { throw AuthFailure.invalidResponse }
        try await goalAction(idea, fields: ["action": .string("personal_ideas"), "mode": .string("milestone"), "milestone_id": .string(step.id.uuidString.lowercased()), "title": .string(step.title), "completed": .bool(false)])
        try check()
        guard ideasError == nil, let saved = ideas.first(where: { $0.id == idea.id })?.goal?.steps.first(where: { $0.id == step.id }),
              !saved.completed else { throw AuthFailure.invalidResponse }
    }
    func confirmManualGoalStep(_ idea: HomeIdea, step: HomeGoalMilestone) async throws {
        guard Self.canConfirmManually(step, in: idea.goal) else { throw AuthFailure.invalidResponse }
        try await goalAction(idea, fields: ["action": .string("personal_ideas"), "mode": .string("milestone"), "milestone_id": .string(step.id.uuidString.lowercased()), "title": .string(step.title), "completed": .bool(true)])
        try check()
        guard ideasError == nil, let saved = ideas.first(where: { $0.id == idea.id })?.goal?.steps.first(where: { $0.id == step.id }),
              saved.completed, saved.title == step.title, saved.canConfirmManually
        else { throw AuthFailure.invalidResponse }
    }
}

extension NodeJSON {
    var goalDisplayJSON: String {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return (try? String(data: encoder.encode(self), encoding: .utf8)) ?? ""
    }
}

@MainActor
extension HomeModel {
    func heartbeatHistory(_ goal: UUID, before: Double? = nil) async throws -> NodeJSON {
        try check()
        let result = try await api.ai(["action": .string("goal_heartbeat_history"), "revision": .string(ai["revision"].text), "goal": .string(goal.uuidString.lowercased()), "before": before.map(NodeJSON.number) ?? .null])
        try check()
        return result["goal_heartbeat_history"]
    }
}

@MainActor
extension HomeModel {
    func goalReportEvent(_ id: String) -> NodeJSON? {
        ai["goal_automation"]["reports"].items.first { $0["id"].text == id }
    }
    func readInvestigation(_ event: NodeJSON) async throws -> NodeJSON {
        try check()
        guard goalReportEvent(event["id"].text) == event, event["state"].text == "ready" else { throw AuthFailure.invalidResponse }
        let accountRevision = ai["revision"]
        let response = try await api.ai(["action": .string("goal_report_read"), "report": event["id"], "revision": event["revision"]])
        try check()
        guard ai["revision"] == accountRevision, goalReportEvent(event["id"].text) == event,
              response["goal_report"]["id"] == event["id"] else { throw AuthFailure.invalidResponse }
        return response["goal_report"]
    }
    func changeInvestigation(_ event: NodeJSON, proposal: Int? = nil) async throws {
        try check()
        guard !controlBusy, goalReportEvent(event["id"].text) == event else { throw AuthFailure.invalidResponse }
        if let proposal { guard (0..<5).contains(proposal), event["state"].text == "ready" else { throw AuthFailure.invalidResponse } }
        else { guard ["queued", "uncertain", "needs_input"].contains(event["state"].text) else { throw AuthFailure.invalidResponse } }
        var fields: [String: NodeJSON] = ["action": .string(proposal == nil ? "goal_report_resume" : "goal_report_accept"), "report": event["id"], "revision": event["revision"], "consent": .bool(true)]
        if let proposal { fields["index"] = .number(Double(proposal)) }
        controlBusy = true
        defer { controlBusy = false }
        do { _ = try await api.ai(fields); try check() }
        catch { await reconcileAI(); await reconcileIdeas(); throw error }
        await reconcileAI(); await reconcileIdeas()
    }
}
