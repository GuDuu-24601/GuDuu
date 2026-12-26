// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Observation
import SwiftUI

/// The iPhone sidebar while a finger is closing it. Only the small modifiers below read this,
/// so following the finger never rebuilds the whole home page.
@MainActor @Observable final class HomeDrawer {
    /// How far the page has been pulled back over the sidebar; zero or negative.
    fileprivate(set) var translation: CGFloat = 0
    fileprivate(set) var dragging = false
    @ObservationIgnored private var lastSwipe = Date.distantPast

    /// True during a swipe and just after it, so the row under the finger does not also open.
    var swallowsTap: Bool { dragging || Date().timeIntervalSince(lastSwipe) < 0.35 }

    fileprivate func begin() { dragging = true }
    fileprivate func finish() { dragging = false; lastSwipe = Date() }

    enum Axis { case undecided, closing, ignored }
    /// Only a mostly sideways swipe to the left closes; a vertical one keeps scrolling the list.
    nonisolated static func axis(_ translation: CGSize) -> Axis {
        guard max(abs(translation.width), abs(translation.height)) >= 10 else { return .undecided }
        return translation.width < 0 && abs(translation.width) > abs(translation.height) * 1.3 ? .closing : .ignored
    }
    /// Uses where the page would come to rest: a quick flick closes from anywhere, and moving
    /// back to the right before letting go keeps the sidebar open.
    nonisolated static func closes(width: CGFloat, translation: CGFloat, velocity: CGFloat) -> Bool {
        width + translation + velocity * 0.15 < width * 0.7
    }
}

/// Follows the finger while the sidebar closes, then finishes at the speed of the swipe.
struct HomeDrawerClosing: ViewModifier {
    let drawer: HomeDrawer
    let enabled: Bool
    let width: CGFloat
    let close: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @GestureState private var touching = false
    @State private var axis = HomeDrawer.Axis.undecided
    @State private var origin: CGFloat = 0

    func body(content: Content) -> some View {
        content
            .simultaneousGesture(DragGesture(minimumDistance: 8, coordinateSpace: .global)
                .updating($touching) { _, state, _ in state = true }
                .onChanged { value in
                    guard enabled else { return }
                    if axis == .undecided {
                        // While the page is already sliding shut, another swipe changes nothing.
                        axis = drawer.translation == 0 ? HomeDrawer.axis(value.translation) : .ignored
                        if axis == .closing { origin = value.translation.width; drawer.begin() }
                    }
                    guard axis == .closing else { return }
                    drawer.translation = min(0, max(-width, value.translation.width - origin))
                }
                .onEnded { value in settle(velocity: value.velocity.width) })
            // A swipe the system cancels never ends, so settle from where it stopped.
            .onChange(of: touching) { _, now in
                if !now { DispatchQueue.main.async { settle(velocity: 0) } }
            }
    }

    private func settle(velocity: CGFloat) {
        axis = .undecided
        guard drawer.dragging else { return }
        drawer.finish()
        let closes = HomeDrawer.closes(width: width, translation: drawer.translation, velocity: velocity)
        let remaining = closes ? -(width + drawer.translation) : -drawer.translation
        let speed = abs(remaining) < 1 ? 0 : min(20, max(0, velocity / remaining))
        let spring = Animation.interpolatingSpring(mass: 1, stiffness: 380, damping: 39, initialVelocity: speed)
        guard closes else {
            withAnimation(reduceMotion ? nil : spring) { drawer.translation = 0 }
            return
        }
        // Slide first. Closing rebuilds the home page, which would hold up the slide at its start.
        withAnimation(reduceMotion ? nil : spring, completionCriteria: .logicallyComplete) {
            drawer.translation = -width
        } completion: {
            close()
            drawer.translation = 0
        }
    }
}

/// The page over the sidebar: its position, dimming and edge line all come from one value.
struct HomeDrawerPage: ViewModifier {
    let drawer: HomeDrawer
    let compact: Bool
    let open: Bool
    let width: CGFloat
    let close: () -> Void
    func body(content: Content) -> some View {
        content.modifier(HomeDrawerShift(x: compact && open ? width + drawer.translation : 0,
                                         width: width, compact: compact, open: open, close: close))
    }
}

private struct HomeDrawerShift: ViewModifier, Animatable {
    var x: CGFloat
    let width: CGFloat
    let compact: Bool
    let open: Bool
    let close: () -> Void
    nonisolated var animatableData: CGFloat {
        get { x }
        set { x = newValue }
    }
    func body(content: Content) -> some View {
        let shift = max(0, x)
        content
            // These stay in the tree. Removing them on close would leave them fading in place
            // while the page slides away beneath them.
            .overlay {
                if compact {
                    TerminalTheme.background.opacity(0.65 * min(1, shift / max(1, width))).ignoresSafeArea()
                        .contentShape(Rectangle()).onTapGesture(perform: close)
                        .allowsHitTesting(open).accessibilityHidden(true)
                }
            }
            .overlay(alignment: .leading) {
                if compact {
                    Rectangle().fill(TerminalTheme.ink.opacity(0.13)).frame(width: 1).ignoresSafeArea()
                        .opacity(min(1, shift / 12)).allowsHitTesting(false).accessibilityHidden(true)
                }
            }
            .offset(x: shift)
    }
}

/// The list must not scroll up or down while the page follows a sideways swipe.
struct HomeDrawerScrollLock: ViewModifier {
    let drawer: HomeDrawer
    func body(content: Content) -> some View { content.scrollDisabled(drawer.dragging) }
}

/// Keeps the sidebar solid beneath the page until the page has covered it.
struct HomeDrawerHold: ViewModifier {
    let opacity: Double
    func body(content: Content) -> some View { content.opacity(opacity) }
    static var transition: AnyTransition {
        .asymmetric(insertion: .opacity,
                    removal: .modifier(active: HomeDrawerHold(opacity: 0.99), identity: HomeDrawerHold(opacity: 1)))
    }
}
