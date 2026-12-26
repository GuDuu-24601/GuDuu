// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

/// Fixed local copy only. Server keys never select arbitrary text or grant retries.
enum NodeErrorCopy {
    static let keys: [String: String] = [
        "INVALID_REQUEST": "request.invalid",
        "INVALID_CLIENT_SURFACE": "client.update_required",
        "INVALID_SETTINGS": "settings.invalid",
        "LOGIN_REQUIRED": "session.refresh",
        "FORBIDDEN": "access.denied",
        "CHANGED": "state.changed",
        "NOT_READY": "operation.pending",
        "PRIVATE_PAIR_REQUIRED": "conversation.private_only",
        "NOT_FOUND": "resource.missing",
        "MEMORY_CONFLICT": "memory.conflict",
        "MEMORY_DUPLICATE": "memory.duplicate",
        "MEMORY_EXPIRED": "memory.expired",
        "SERVICE_UNAVAILABLE": "service.unavailable",
        "PLATFORM_UNAVAILABLE": "service.unavailable",
        "MODEL_FREE_EXHAUSTED": "credits.insufficient",
        "MODEL_BUDGET_EXCEEDED": "credits.insufficient",
        "MODEL_FREE_UPGRADE_REQUIRED": "plan.required",
        "MODEL_SUBSCRIPTION_REQUIRED": "plan.required"
    ]
    static let messages: [String: [String]] = AuthCopy.variantTable("NodeErrorCopy.messages", languages: ["zh-Hant", "en", "ja", "ko"])
    static func text(_ key: String, language: String) -> String {
        let index = language.hasPrefix("zh") ? 0 : language.hasPrefix("ja") ? 2 : language.hasPrefix("ko") ? 3 : 1
        return (messages[key] ?? messages["service.unavailable"]!)[index]
    }
    static func message(_ failure: NodeFailure, language: String) -> String {
        // Accept a negotiated key only if it matches the authoritative error code.
        if let expected = keys[failure.code] {
            let key = failure.messageKey == expected ? failure.messageKey! : expected
            return text(key, language: language)
        }
        if failure.code.hasPrefix("ATTACHMENT_") { return AttachmentCopy.text(failure.code, language: language) }
        // A refusal without its own copy names its code, never a guessed cause such as another device.
        if failure.status == 409, failure.code.range(of: "^[A-Z][A-Z0-9_]{1,63}$", options: .regularExpression) != nil {
            return text("request.refused", language: language) + " (" + failure.code + ")"
        }
        let key: String
        switch failure.status {
        case 401: key = "session.refresh"
        case 403: key = "access.denied"
        case 409: key = "state.changed"
        case 429: key = "request.rate_limited"
        default: key = "service.unavailable"
        }
        return text(key, language: language)
    }
}

/// A Main AI message refused for credits or plan. The draft stays; nothing is resent.
struct CreditsPrompt: Identifiable, Equatable {
    enum Reason: Equatable {
        case credits, plan
        init?(code: String) {
            switch code {
            case "MODEL_FREE_EXHAUSTED", "MODEL_BUDGET_EXCEEDED": self = .credits
            case "MODEL_FREE_UPGRADE_REQUIRED", "MODEL_SUBSCRIPTION_REQUIRED": self = .plan
            default: return nil
            }
        }
    }
    let reason: Reason
    let id = UUID()
}
