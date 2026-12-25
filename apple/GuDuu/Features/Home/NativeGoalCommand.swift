// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

/// A bounded proposal, never an authorization. Existing goal handlers enforce ownership.
struct NativeGoalCommand {
    let id: UUID
    let revision: String
    let status: String?
    let stepID: UUID?

    init(params: [String: NodeJSON]) throws {
        guard case .string(let idText) = params["id"], let id = UUID(uuidString: idText),
              case .string(let revision) = params["revision"], UUID(uuidString: revision) != nil,
              case .string(let mode) = params["mode"] else { throw NativeAppCapabilities.Failure.invalid }
        self.id = id; self.revision = revision
        switch mode {
        case "state":
            guard Set(params.keys) == ["id", "revision", "mode", "status"],
                  case .string(let state) = params["status"], ["active", "paused"].contains(state)
            else { throw NativeAppCapabilities.Failure.invalid }
            status = state; stepID = nil
        case "manual_step":
            guard Set(params.keys) == ["id", "revision", "mode", "milestone_id"],
                  case .string(let step) = params["milestone_id"], let stepID = UUID(uuidString: step)
            else { throw NativeAppCapabilities.Failure.invalid }
            self.stepID = stepID; status = nil
        default: throw NativeAppCapabilities.Failure.invalid
        }
    }

    func matches(_ idea: HomeIdea) -> Bool {
        guard idea.id == id, let goal = idea.goal else { return false }
        if let status { return goal.currentStatus == status }
        return goal.steps.contains { $0.id == stepID && $0.completed && $0.canConfirmManually }
    }
}

/// Explicit, version-bound private idea mutation. No goal mutation is allowed.
struct NativeIdeaCommand {
    let id: UUID
    let revision: String
    let text: String?
    let delete: Bool
    init(intent: String, params: [String: NodeJSON]) throws {
        guard ["app.idea_edit", "app.idea_delete"].contains(intent),
              case .string(let idText) = params["id"], let id = UUID(uuidString: idText),
              case .string(let revision) = params["revision"], UUID(uuidString: revision) != nil
        else { throw NativeAppCapabilities.Failure.invalid }
        self.id = id; self.revision = revision; delete = intent == "app.idea_delete"
        guard Set(params.keys) == (delete ? Set(["id", "revision"]) : Set(["id", "revision", "text"]))
        else { throw NativeAppCapabilities.Failure.invalid }
        if delete { text = nil } else {
            guard case .string(let value) = params["text"], !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  value.count <= 4000, !value.contains("\0") else { throw NativeAppCapabilities.Failure.invalid }
            text = value.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }
}

/// Main AI's proposal to leave a joined channel, or delete a personal channel this account
/// created. `name` is the channel name Main AI saw; a renamed channel needs a new proposal.
struct NativeChannelCommand {
    /// In the order the server expects them, at the end of the reported actions.
    static let intents = ["app.channel_leave", "app.channel_delete"]
    let room: String
    let name: String
    let delete: Bool
    init(intent: String, params: [String: NodeJSON]) throws {
        guard Self.intents.contains(intent), Set(params.keys) == ["room", "name"],
              case .string(let room) = params["room"], HomeModel.isNativeChannelID(room),
              case .string(let name) = params["name"], !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              name.unicodeScalars.count <= 80
        else { throw NativeAppCapabilities.Failure.invalid }
        self.room = room; self.name = name; delete = intent == "app.channel_delete"
    }
}

/// Main AI's proposal to start an external conversation with a full ID on another server, or
/// to block the other person of a reported external conversation and leave it.
struct NativeExternalCommand {
    /// In the order the server expects them, after the channel actions.
    static let intents = ["app.external_start", "app.external_block"]
    let user: String?
    let room: String
    let name: String
    let peer: String
    init(intent: String, params: [String: NodeJSON]) throws {
        switch intent {
        case "app.external_start":
            guard Set(params.keys) == ["user"], case .string(let user) = params["user"], user.count <= 255
            else { throw NativeAppCapabilities.Failure.invalid }
            self.user = user; room = ""; name = ""; peer = user
        case "app.external_block":
            guard Set(params.keys) == ["room", "name", "peer"],
                  case .string(let room) = params["room"], HomeModel.isNativeChannelID(room),
                  case .string(let name) = params["name"], !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  name.unicodeScalars.count <= 80, case .string(let peer) = params["peer"], peer.hasPrefix("@"), peer.count <= 255
            else { throw NativeAppCapabilities.Failure.invalid }
            user = nil; self.room = room; self.name = name; self.peer = peer
        default: throw NativeAppCapabilities.Failure.invalid
        }
    }
}
