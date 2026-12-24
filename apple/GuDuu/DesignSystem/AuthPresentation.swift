// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

enum AuthCopy {
    static let languages = ["zh-Hant", "en", "ja", "ko"]
    /// Until the person picks a language with the globe button, follow the device's
    /// preferred languages: the first supported one wins, otherwise English.
    static var deviceLanguage: String {
        for code in Locale.preferredLanguages {
            let id = code.lowercased()
            if id.hasPrefix("zh") { return "zh-Hant" }
            if id.hasPrefix("ja") { return "ja" }
            if id.hasPrefix("ko") { return "ko" }
            if id.hasPrefix("en") { return "en" }
        }
        return "en"
    }
    /// Registered (not stored) so the app keeps following the device until a choice is saved.
    static func registerDeviceLanguage() {
        UserDefaults.standard.register(defaults: ["guduu.auth.language": deviceLanguage])
    }
    static var language: String {
        let stored = UserDefaults.standard.string(forKey: "guduu.auth.language") ?? deviceLanguage
        return languages.contains(stored) ? stored : deviceLanguage
    }
    static func text(_ key: String, language: String) -> String {
        let locale = languages.contains(language) ? language : "zh-Hant"
        guard let path = Bundle.main.path(forResource: locale, ofType: "lproj"),
              let bundle = Bundle(path: path) else { return key }
        return bundle.localizedString(forKey: key, value: key, table: "AuthCopy")
    }
    static func interface(_ key: String, language: String) -> String {
        let locale = language.hasPrefix("zh") ? "zh-Hant" : (["ja", "ko"].contains(language) ? language : "en")
        return text(key, language: locale)
    }
    // Immutable per-locale tables keep legacy domain fallback rules while the
    // actual translations live exclusively in the packaged String Catalog.
    private static let scopedTables: [String: [String: [String: String]]] = {
        var result: [String: [String: [String: String]]] = [:]
        for language in languages {
            guard let url = Bundle.main.url(forResource: "AuthCopy", withExtension: "strings", subdirectory: nil, localization: language),
                  let data = try? Data(contentsOf: url),
                  let object = try? PropertyListSerialization.propertyList(from: data, format: nil),
                  let values = object as? [String: String] else { continue }
            for (key, value) in values where key.hasPrefix("catalog.") {
                let scopedKey = String(key.dropFirst("catalog.".count))
                guard let separator = scopedKey.range(of: "::") else { continue }
                let scope = String(scopedKey[..<separator.lowerBound])
                let name = String(scopedKey[separator.upperBound...])
                result[scope, default: [:]][language, default: [:]][name] = value
            }
        }
        return result
    }()

    static func scalarTable(_ scope: String, language: String) -> [String: String] {
        scopedTables[scope]?[language] ?? [:]
    }

    static func variantTable(_ scope: String, languages order: [String]) -> [String: [String]] {
        guard let table = scopedTables[scope], let keys = table["en"]?.keys else { return [:] }
        return Dictionary(uniqueKeysWithValues: keys.map { key in
            (key, order.map { table[$0]?[key] ?? key })
        })
    }

    static func format(_ key: String, language: String, _ arguments: String...) -> String {
        String(format: text(key, language: language), arguments: arguments)
    }
    static func localized(_ key: String, language: String) -> String {
        let english = Bundle(path: Bundle.main.path(forResource: "en", ofType: "lproj") ?? "")?.localizedString(forKey: key, value: nil, table: nil) ?? key
        return text(english, language: language)
    }

}

struct AuthAppearance: ViewModifier {
    @AppStorage("guduu.auth.dark") private var dark = true
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    func body(content: Content) -> some View {
        content.preferredColorScheme(dark ? .dark : .light)
            .environment(\.locale, Locale(identifier: language))
    }
}

struct AuthText: View {
    let key: String
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    init(_ key: String) { self.key = key }
    var body: some View {
        ZStack(alignment: .topLeading) {
            ForEach(AuthCopy.languages, id: \.self) { code in
                Text(verbatim: AuthCopy.text(key, language: code))
                    .fixedSize(horizontal: false, vertical: true).hidden().accessibilityHidden(true)
            }
            Text(verbatim: AuthCopy.text(key, language: language)).fixedSize(horizontal: false, vertical: true)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct AuthLanguageMenu: View {
    @Binding var language: String
    @Binding var open: Bool
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("$ set language").font(.system(size: 11, design: .monospaced))
                .foregroundStyle(.secondary).padding(14)
            Rectangle().fill(TerminalTheme.accent.opacity(0.2)).frame(height: 1)
            ForEach(Array(zip(AuthCopy.languages, ["繁體中文", "English", "日本語", "한국어"])), id: \.0) { code, title in
                Button { language = code; open = false } label: {
                    HStack {
                        Image(systemName: "checkmark").opacity(language == code ? 1 : 0).frame(width: 16)
                        Text(title)
                        Spacer()
                        Text(code == "zh-Hant" ? "ZH" : code.uppercased()).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                    }.font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(language == code ? TerminalTheme.accent : TerminalTheme.ink)
                        .padding(.horizontal, 14).frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityAddTraits(language == code ? .isSelected : [])
            }
        }.frame(width: 204)
            .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.accent.opacity(0.45)))
            .shadow(color: .black.opacity(0.2), radius: 12, y: 6)
            .accessibilityAction(.escape) { open = false }
    }
}

/// Shared annotation treatment; form labels and actions remain outside the rail.
struct AuthComment<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        content
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.leading, 13)
            .overlay(alignment: .leading) {
                Rectangle().fill(TerminalTheme.accent.opacity(0.4)).frame(width: 2)
                    .accessibilityHidden(true)
            }
    }
}

/// Explicit confirmations for actions that change access, consent, data or credentials.
/// Each one states what will happen and whether it can be undone; callers keep their own
/// in-flight guards so a confirmed request is never sent twice.
enum ActionConfirmation: String, CaseIterable {
    case deleteSnapshot, withdrawAIDataConsent, declineChannelInvitation, declineFriendRequest, revokeCapabilityGrant, saveConnectorCredentials

    var titleKey: String {
        switch self {
        case .deleteSnapshot: "Delete this execution snapshot?"
        case .withdrawAIDataConsent: "Withdraw your agreement to GuDuu AI data use?"
        case .declineChannelInvitation: "Decline this invitation?"
        case .declineFriendRequest: "Decline this friend request?"
        case .revokeCapabilityGrant: "Revoke this capability?"
        case .saveConnectorCredentials: "Save these credentials?"
        }
    }
    var messageKey: String {
        switch self {
        case .deleteSnapshot: "The encrypted snapshot of this request, including its original context and tool results, will be deleted. This cannot be undone."
        case .withdrawAIDataConsent: "Main AI and its background tasks stop, and requests still waiting are cancelled. Your history stays. You can agree again later in AI settings."
        case .declineChannelInvitation: "The invitation will be removed and you will not join. This cannot be undone; to join later, someone must invite you again."
        case .declineFriendRequest: "The request will be removed and you will not become friends. This cannot be undone; they would need to send a new request."
        case .revokeCapabilityGrant: "Main AI immediately loses this permission in this channel. This cannot be undone here; using it again requires a new request and approval."
        case .saveConnectorCredentials: "The credentials are sent to your node and stored for Main AI to use with this service, replacing any saved before. You can disconnect later to remove them."
        }
    }
    var confirmKey: String {
        switch self {
        case .deleteSnapshot: "Delete snapshot"
        case .withdrawAIDataConsent: "Withdraw consent"
        case .declineChannelInvitation, .declineFriendRequest: "Decline"
        case .revokeCapabilityGrant: "Revoke"
        case .saveConnectorCredentials: "Save credentials"
        }
    }
    /// Saving credentials is explicit but not destructive; everything else removes access or data.
    var destructive: Bool { self != .saveConnectorCredentials }
}

/// The app's confirmationDialog style for an `ActionConfirmation`, bound to the pending item.
/// The confirm button is disabled while `busy`, and the item is cleared before `perform` runs.
struct ActionConfirmationDialog<Item>: ViewModifier {
    let kind: ActionConfirmation
    let language: String
    @Binding var item: Item?
    var busy = false
    let perform: (Item) -> Void
    func body(content: Content) -> some View {
        content.guduuDialog(AuthCopy.interface(kind.titleKey, language: language),
                                   isPresented: Binding(get: { item != nil }, set: { if !$0 { item = nil } }),
                                   titleVisibility: .visible) {
            if let value = item {
                Button(AuthCopy.interface(kind.confirmKey, language: language), role: kind.destructive ? .destructive : nil) {
                    item = nil
                    perform(value)
                }.disabled(busy)
            }
            Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { item = nil }
        } message: { Text(AuthCopy.interface(kind.messageKey, language: language)) }
    }
}

extension View {
    func actionConfirmation<Item>(_ kind: ActionConfirmation, language: String, item: Binding<Item?>, busy: Bool = false,
                                  perform: @escaping (Item) -> Void) -> some View {
        modifier(ActionConfirmationDialog(kind: kind, language: language, item: item, busy: busy, perform: perform))
    }
}
