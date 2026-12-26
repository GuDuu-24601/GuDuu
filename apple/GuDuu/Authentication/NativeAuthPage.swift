// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import SwiftSoup

/// A strict, non-executable projection of first-party authentication forms.
struct NativeAuthPage {
    struct Field: Identifiable {
        let name: String
        let label: String
        let kind: String
        let value: String
        let required: Bool
        let readOnly: Bool
        var id: String { name }
    }
    struct Action: Identifiable {
        let id: String
        let title: String
        let url: URL
        let method: String
        let hidden: [String: String]
        let fields: [Field]
        let resend: Bool
    }
    let title: String
    let message: String
    let error: String?
    let actions: [Action]
    let legalLinks: [URL]

    enum Step: Equatable {
        case signIn, emailCode, mfa, consent, registration, continuation, passkey
    }
    var step: Step {
        if actions.contains(where: { $0.url.path == "/passkeys/register/finish" }) { return .passkey }
        let fields = actions.flatMap(\.fields)
        if fields.contains(where: { $0.kind == "mfa" }) { return .mfa }
        if fields.contains(where: { $0.kind == "code" }) { return .emailCode }
        if fields.contains(where: { $0.kind == "identifier" }) { return .signIn }
        if actions.contains(where: { $0.url.path.hasPrefix("/auth/consent/") || $0.url.path == "/social/link-existing" }) { return .consent }
        if actions.contains(where: { $0.hidden["action"] == "register" || $0.id == "register" || Self.isDisplayNameStep($0.url) }) { return .registration }
        // An upstream selection/link or recovery page is not a registration form.
        return .continuation
    }

    /// MAS asks a new account for a display name before finishing registration.
    static func isDisplayNameStep(_ url: URL) -> Bool {
        let parts = url.path.split(separator: "/")
        return parts.count == 5 && parts[0] == "auth" && parts[1] == "register" && parts[2] == "steps" && parts[4] == "display-name"
    }

    static func passkeyAction(_ html: String, at url: URL, configuration: AuthConfiguration, registering: Bool) throws -> Action? {
        guard configuration.trusted(url) else { throw AuthFailure.invalidResponse }
        let kind = registering ? "register" : "login"
        let document = try SwiftSoup.parse(html)
        guard let form = try document.select("form[data-passkey='\(kind)']").first() else { return nil }
        guard try form.attr("method").lowercased() == "post",
              let target = URL(string: try form.attr("action"), relativeTo:url)?.absoluteURL,
              target == configuration.origin.appendingPathComponent("passkeys/\(kind)/finish"),
              let button = try form.select("button").first(), !button.hasAttr("disabled") else { throw AuthFailure.invalidResponse }
        var hidden: [String:String] = [:]
        for input in try form.select("input[type=hidden]").array() {
            let key = try input.attr("name")
            guard ["csrf", "flow"].contains(key), hidden[key] == nil else { throw AuthFailure.invalidResponse }
            hidden[key] = try input.attr("value")
        }
        guard let csrf = hidden["csrf"], !csrf.isEmpty else { throw AuthFailure.invalidResponse }
        return Action(id:"passkey-\(kind)",title:try button.text(),url:target,method:"POST",hidden:hidden,fields:[],resend:false)
    }

    static func parse(_ html: String, at url: URL, configuration: AuthConfiguration) throws -> Self {
        guard configuration.trusted(url) else { throw AuthFailure.invalidResponse }
        let document = try SwiftSoup.parse(html)
        // Strip only the known webpage shell and non-visible decoration. Keep
        // authoritative consent scopes, account, terms and form fields intact.
        try document.select("script, style, noscript, .binary-field, .binary-motion-toggle, .binary-motion-label, .guduu-mas-header, .guduu-mas-intro, .guduu-language-footer, [aria-hidden=true]").remove()
        var title = try document.select(".page-heading h1, .page-heading h2").first()?.text()
            ?? document.select("h2").first()?.text() ?? document.select("h1").first()?.text() ?? "GuDuu"
        var message = try document.select(".auth-description, .auth-note, main p").array().prefix(8).map { try $0.text() }.joined(separator: "\n\n")
        if url.path.hasPrefix("/auth/") {
            // Preserve provider account, permissions and legal text for explicit consent.
            // Extract a separate presentation copy so action parsing still sees
            // every original button, hidden field and consent checkbox.
            let source = try document.select("main").first() ?? document.body()
            if let source {
                let presentation = try SwiftSoup.parse(source.outerHtml())
                try presentation.select("h1, h2, button, input[type=submit]").remove()
                // The display name step's only text outside the form is its description; the field label
                // is shown with the field itself.
                if isDisplayNameStep(url) { try presentation.select("form").remove() }
                message = try presentation.text()
                if message.hasPrefix(title) {
                    message = String(message.dropFirst(title.count)).trimmingCharacters(in: .whitespacesAndNewlines)
                }
            }
        }
        if url.path == "/account/passkeys" {
            title = PasskeyCopy.text("manage", language: AuthCopy.language)
            let count = try document.select("form[action='/account/passkeys/remove']").size()
            message = PasskeyCopy.text("count", language: AuthCopy.language).replacingOccurrences(of: "{count}", with: String(count)) + "\n\n" + PasskeyCopy.text("help", language: AuthCopy.language)
        }
        let error = try document.select(".auth-error, [role=alert]").first()?.text()
        var actions: [Action] = []
        for (index, form) in try document.select("form").array().enumerated() {
            let raw = try form.attr("action")
            guard let target = URL(string: raw.isEmpty ? url.absoluteString : raw, relativeTo: url)?.absoluteURL,
                  configuration.trusted(target) else { throw AuthFailure.invalidResponse }
            // Do not expose unrelated settings, language, logout or federation controls.
            if target.path.contains("language") || target.path.contains("logout") || target.path.contains("federation") || (target.path.contains("social/") && target.path != "/social/link-existing") { continue }
            guard ["/identity/login", "/login", "/login/verify", "/login/resend", "/login/mfa", "/social/link-existing", "/passkeys/register/finish"].contains(target.path) || target.path.hasPrefix("/auth/consent/") || target.path.hasPrefix("/auth/upstream/") || isDisplayNameStep(target) else { continue }
            let method = try form.attr("method").uppercased()
            guard method == "POST" else { continue }
            var hidden: [String: String] = [:]
            var fields: [Field] = []
            var supported = true
            for input in try form.select("input").array() {
                let name = try input.attr("name")
                if name.isEmpty { continue }
                if input.hasAttr("disabled") { continue }
                let type = try input.attr("type").lowercased()
                if type == "hidden" {
                    guard hidden[name] == nil else { throw AuthFailure.invalidResponse }
                    hidden[name] = try input.attr("value")
                } else if ["text", "email", "tel", "number", "", "checkbox"].contains(type) {
                    let inputID = try input.attr("id")
                    // MAS sets its own id on some inputs, so the label's "for" may not match: then use the
                    // label in the same field box.
                    let label = try form.select("label").array().first(where: { try $0.attr("for") == inputID })?.text()
                        ?? [input.parent(), input.parent()?.parent()].compactMap { $0 }.lazy
                            .compactMap { try? $0.select("label").first()?.text() }.first
                        ?? name
                    let kind = type == "checkbox" ? "checkbox" : name == "code" ? (target.path == "/login/mfa" ? "mfa" : "code") : (name == "email" && !target.path.hasPrefix("/auth/")) ? "identifier" : "text"
                    fields.append(Field(name: name, label: label, kind: kind, value: try input.attr("value"), required: input.hasAttr("required"), readOnly: input.hasAttr("readonly")))
                } else if type != "submit" { supported = false }
            }
            if !supported || !(hidden.keys.contains("csrf") || hidden.keys.contains("csrf_token")) { continue }
            guard Set(fields.map(\.name)).count == fields.count else { throw AuthFailure.invalidResponse }
            let buttons = try form.select("button").array().filter { try $0.attr("type") != "button" }
            for (buttonIndex, button) in buttons.enumerated() {
                if button.hasAttr("disabled") { continue }
                var values = hidden
                let name = try button.attr("name")
                if !name.isEmpty { values[name] = try button.attr("value") }
                actions.append(Action(id: "\(index)-\(buttonIndex)", title: try button.text(), url: target,
                    method: method, hidden: values, fields: fields, resend: target.path.hasSuffix("/resend")))
            }
        }
        // MAS can present an upstream selection link before reaching Identity.
        if actions.isEmpty {
            for (index, link) in try document.select("a[href]").array().enumerated() {
                guard let target = URL(string: try link.attr("href"), relativeTo: url)?.absoluteURL,
                      configuration.trusted(target), target.path.hasPrefix("/auth/upstream/") else { continue }
                actions.append(Action(id: "link-\(index)", title: try link.text(), url: target, method: "GET", hidden: [:], fields: [], resend: false))
            }
        }
        // A trusted Identity error page may have only a back-to-login link.
        // Keep its explanation; never turn an account conflict into a callback
        // validation failure or manufacture an action that replays the request.
        // MAS renders a locked or deactivated account as an "invalid" page
        // heading whose only control signs out. Report it as an account
        // problem rather than a callback validation failure.
        if actions.isEmpty, error == nil, url.path.hasPrefix("/auth/"),
           try !document.select(".page-heading .icon.invalid").isEmpty(),
           try !document.select("form[action$='/auth/logout']").isEmpty() {
            throw AuthFailure.accountUnavailable
        }
        guard !actions.isEmpty || error?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false else { throw AuthFailure.invalidResponse }
        let links = try document.select("form label a[href]").array().compactMap { link -> URL? in
            guard let target = URL(string: try link.attr("href"), relativeTo: url)?.absoluteURL,
                  target.scheme == "https", target.user == nil, target.password == nil else { return nil }
            return target
        }
        return Self(title: title, message: message, error: error, actions: actions, legalLinks: links)
    }
}
