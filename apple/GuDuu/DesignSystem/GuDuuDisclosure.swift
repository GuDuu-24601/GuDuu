// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

// GuDuu's own expand/collapse row and search field (owner-approved design, 2026-12-15):
// the arrow sits on the left and turns to the accent colour when open; an optional
// count sits on the right. The search field matches the sidebar's conversation search.

/// A GuDuu expand/collapse group in place of `DisclosureGroup`.
struct GuDuuDisclosure<Label: View, Content: View>: View {
    private let label: Label
    private let content: () -> Content
    private let count: Int?
    private let external: Binding<Bool>?
    @State private var internalExpanded = false
    @Environment(\.isEnabled) private var enabled
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    init(isExpanded: Binding<Bool>? = nil, count: Int? = nil,
         @ViewBuilder content: @escaping () -> Content, @ViewBuilder label: () -> Label) {
        self.label = label()
        self.content = content
        self.count = count
        self.external = isExpanded
    }

    private var expanded: Bool { external?.wrappedValue ?? internalExpanded }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: toggle) {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(expanded ? TerminalTheme.accent : TerminalTheme.secondary)
                        .rotationEffect(.degrees(expanded ? 90 : 0))
                        .frame(width: 14)
                    label.foregroundStyle(TerminalTheme.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let count {
                        Text(GuDuuDisclosureCopy.count(count))
                            .font(.system(size: 11)).monospacedDigit()
                            .foregroundStyle(TerminalTheme.secondary)
                    }
                }
                .padding(.vertical, 6)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .opacity(enabled ? 1 : 0.4)
            .accessibilityValue(GuDuuDisclosureCopy.state(expanded))
            .accessibilityAddTraits(expanded ? [.isSelected] : [])
            if expanded {
                content()
                    .padding(.leading, 20)
                    .padding(.top, 4)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .transition(.opacity)
            }
        }
    }

    private func toggle() {
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.18)) {
            if let external { external.wrappedValue.toggle() } else { internalExpanded.toggle() }
        }
    }
}

extension GuDuuDisclosure where Label == Text {
    init(_ key: LocalizedStringKey, isExpanded: Binding<Bool>? = nil, count: Int? = nil,
         @ViewBuilder content: @escaping () -> Content) {
        self.init(isExpanded: isExpanded, count: count, content: content) { Text(key) }
    }

    init<S: StringProtocol>(_ title: S, isExpanded: Binding<Bool>? = nil, count: Int? = nil,
                            @ViewBuilder content: @escaping () -> Content) {
        self.init(isExpanded: isExpanded, count: count, content: content) { Text(title) }
    }
}

enum GuDuuDisclosureCopy {
    private static var language: String { AuthCopy.language }

    static func state(_ expanded: Bool) -> String {
        switch language {
        case "en": return expanded ? "Expanded" : "Collapsed"
        case "ja": return expanded ? "展開済み" : "折りたたみ済み"
        case "ko": return expanded ? "펼침" : "접힘"
        default: return expanded ? "已展開" : "已收合"
        }
    }

    static func count(_ count: Int) -> String {
        switch language {
        case "en": return "\(count) items"
        case "ja": return "\(count) 件"
        case "ko": return "\(count)개"
        default: return "\(count) 項"
        }
    }
}

/// GuDuu search field in place of `.searchable`, matching the sidebar's conversation search.
struct GuDuuSearchField: View {
    let placeholder: String
    @Binding var text: String
    var clearLabel = AuthCopy.interface("GuDuuDisclosure.Clear search", language: AuthCopy.language)

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(TerminalTheme.ink.opacity(0.52))
            TextField(placeholder, text: $text)
                .font(.system(size: TerminalTypography.readingSize(14)))
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .submitLabel(.search)
            if !text.isEmpty {
                Button { text = "" } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(TerminalTheme.ink.opacity(0.52))
                }
                .buttonStyle(.plain).accessibilityLabel(clearLabel)
            }
        }
        .padding(12)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.border, lineWidth: 1))
    }
}
