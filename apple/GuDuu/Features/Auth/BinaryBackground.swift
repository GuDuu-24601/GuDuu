// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct BinaryBackground: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    var paused: Bool

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 15.0, paused: paused || reduceMotion || scenePhase != .active)) { timeline in
            Canvas { (context: inout GraphicsContext, size: CGSize) in
                let seconds = paused || reduceMotion ? 0 : timeline.date.timeIntervalSinceReferenceDate
                let bits = Array("0110000000011001")
                let columns = Int(size.width / 36) + 1
                let rows = Int(size.height / 18) + 3
                for column in 0..<columns {
                    let offset = (seconds * Double(5 + column % 3)).truncatingRemainder(dividingBy: 18)
                    for row in 0..<rows {
                        let character = String(bits[(row + column * 3) % bits.count])
                        let text = Text(character)
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundStyle(BrandTheme.secondary.opacity(column % 3 == 0 ? 0.12 : 0.06))
                        context.draw(text, at: CGPoint(x: CGFloat(column * 36 + 12), y: CGFloat(row * 18) - CGFloat(offset)))
                    }
                }
            }
        }
        .background(BrandTheme.background)
        .accessibilityHidden(true)
        .allowsHitTesting(false)
    }
}
