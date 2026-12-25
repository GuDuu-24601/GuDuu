// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit

/// How loudly something unread asks for attention (owner-approved design B, 2026-12-15).
enum GuDuuUnreadBadge: Equatable, Sendable {
    case none
    /// Unread activity nobody is waiting on, such as GuDuu's own notices: a highlight dot.
    case quiet
    /// Something to answer without a count, such as an invitation: a red dot.
    case alert
    /// People waiting on you, such as direct messages and mentions: a red count.
    case count(Int)

    /// The count as shown, capped at 99+.
    var countText: String? {
        guard case .count(let count) = self, count > 0 else { return nil }
        return count > 99 ? "99+" : String(count)
    }

    var isUnread: Bool { self != .none }
}

enum GuDuuBadgeColors {
    /// Red that stays readable in both appearances.
    static let alert = Color(UIColor { traits in
        traits.userInterfaceStyle == .dark
            ? UIColor(red: 1.0, green: 0.42, blue: 0.42, alpha: 1)
            : UIColor(red: 0.85, green: 0.23, blue: 0.23, alpha: 1)
    })
}

/// The unread mark used on the navigation rail and in conversation lists.
struct GuDuuUnreadBadgeView: View {
    let badge: GuDuuUnreadBadge
    /// A ring in the surface colour behind the badge, used where it overlaps an icon.
    var ring: Color? = nil

    var body: some View {
        Group {
            switch badge {
            case .none:
                EmptyView()
            case .quiet:
                dot(TerminalTheme.highlight, size: 8)
            case .alert:
                dot(GuDuuBadgeColors.alert, size: 9)
            case .count:
                Text(badge.countText ?? "")
                    .font(.system(size: 10, weight: .semibold, design: .rounded))
                    .monospacedDigit().foregroundStyle(.white)
                    .padding(.horizontal, 4)
                    .frame(minWidth: 16, minHeight: 16)
                    .background(GuDuuBadgeColors.alert, in: Capsule())
                    .overlay { if let ring { Capsule().stroke(ring, lineWidth: 1.5) } }
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private func dot(_ color: Color, size: CGFloat) -> some View {
        Circle().fill(color).frame(width: size, height: size)
            .overlay { if let ring { Circle().stroke(ring, lineWidth: 1.5) } }
    }
}
