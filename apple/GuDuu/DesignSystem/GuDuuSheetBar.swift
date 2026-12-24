// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

// GuDuu's own title bar for sheets and pushed pages, in place of the system navigation
// bar (owner-approved design, 2026-12-15): cancel or close on the left as plain gray
// text, the title centred, and the main action on the right as a filled accent button.
// No large title and no blurred bar background.

enum GuDuuBarRole: Sendable {
    /// Cancel, close or back: plain secondary text on the left.
    case cancel
    /// A secondary action such as refresh or Done on a read-only page: accent text.
    case plain
    /// The main action that saves or sends: a filled accent button.
    case primary
}

struct GuDuuBarButtonStyle: ButtonStyle {
    var role: GuDuuBarRole
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: role == .primary ? .semibold : .regular))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, role == .primary ? 12 : 4)
            .padding(.vertical, 5)
            .background {
                if role == .primary {
                    RoundedRectangle(cornerRadius: Dawn.active ? 30 : 7).fill(TerminalTheme.accent)
                }
            }
            .frame(minHeight: 32)
            .contentShape(Rectangle())
            .opacity(enabled ? (configuration.isPressed ? 0.7 : 1) : 0.4)
    }

    private var foreground: Color {
        switch role {
        case .cancel: return TerminalTheme.secondary
        case .plain: return TerminalTheme.accent
        case .primary: return Dawn.active ? TerminalTheme.buttonInk : .white
        }
    }
}

extension View {
    /// Replaces the system navigation bar of a sheet or pushed page with the GuDuu bar.
    func guduuSheetBar<Leading: View, Trailing: View>(
        _ title: String,
        shown: Bool = true,
        @ViewBuilder leading: () -> Leading = { EmptyView() },
        @ViewBuilder trailing: () -> Trailing = { EmptyView() }
    ) -> some View {
        modifier(GuDuuSheetBar(title: title, shown: shown, leading: leading(), trailing: trailing()))
    }
}

private struct GuDuuSheetBar<Leading: View, Trailing: View>: ViewModifier {
    let title: String
    let shown: Bool
    let leading: Leading
    let trailing: Trailing

    @ViewBuilder
    func body(content: Content) -> some View {
        if !shown { content } else { bar(content) }
    }

    private func bar(_ content: Content) -> some View {
        content
            .toolbar(.hidden, for: .navigationBar)
            .safeAreaInset(edge: .top, spacing: 0) {
                ZStack {
                    Text(title)
                        .font(Dawn.active ? Dawn.reader : .system(size: 15, weight: .semibold))
                        .foregroundStyle(TerminalTheme.ink)
                        .lineLimit(1)
                        .padding(.horizontal, 96)
                        .accessibilityAddTraits(.isHeader)
                    HStack(spacing: 8) {
                        leading
                        Spacer(minLength: 0)
                        trailing
                    }
                }
                .padding(.horizontal, 16)
                .frame(minHeight: 52)
                .background(TerminalTheme.background)
                .overlay(alignment: .bottom) {
                    Rectangle().fill(TerminalTheme.border).frame(height: 1)
                }
            }
    }
}

/// The back button for a page pushed inside a sheet.
struct GuDuuBarBackButton: View {
    let title: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        Button { dismiss() } label: {
            HStack(spacing: 3) {
                Image(systemName: "chevron.left").font(.system(size: 12, weight: .semibold))
                Text(title)
            }
        }
        .buttonStyle(GuDuuBarButtonStyle(role: .cancel))
    }
}
