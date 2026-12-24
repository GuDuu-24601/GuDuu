// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit

// GuDuu hover tips in place of `.help`: the same short text on a dark label with a small arrow
// pointing at the control, instead of the system tooltip. Like `.help`, the text is also
// the control's accessibility hint. Tips appear only for a pointer (Mac, iPad with a trackpad
// or mouse); a tap or leaving the control hides them.

extension View {
    /// GuDuu hover tip in place of `.help`. `edge` says where the tip goes: `.trailing` beside
    /// the control (navigation rail icons), `.bottom` under it, flipping above at the window's
    /// bottom edge.
    func guduuHelp(_ text: String, edge: GuDuuTooltipEdge = .bottom) -> some View {
        modifier(GuDuuHelpModifier(text: text, edge: edge))
    }
}

enum GuDuuTooltipEdge: Sendable { case bottom, trailing }

enum GuDuuTooltipLayout {
    static let delay: Duration = .milliseconds(600)
    static let maxWidth: CGFloat = 360
    static let gap: CGFloat = 8
    static let arrow: CGFloat = 8

    struct Placement: Equatable {
        var origin: CGPoint
        /// Where the arrow's centre sits, on the card edge facing the control.
        var arrow: CGPoint
    }

    /// Places a tip of `size` beside `anchor` inside `bounds`: to the right of it for
    /// `.trailing` (under it when the right side has no room), otherwise centred under it, or
    /// above it when there is no room below. The tip always stays inside; the arrow keeps
    /// pointing at the control.
    static func place(anchor: CGRect, size: CGSize, bounds: CGRect, edge: GuDuuTooltipEdge) -> Placement {
        let margin = GuDuuPopupLayout.margin
        let minX = bounds.minX + margin, maxX = max(minX, bounds.maxX - margin - size.width)
        let minY = bounds.minY + margin, maxY = max(minY, bounds.maxY - margin - size.height)
        let inset = arrow
        if edge == .trailing, anchor.maxX + gap + size.width <= bounds.maxX - margin {
            let y = min(max(anchor.midY - size.height / 2, minY), maxY)
            let arrowY = min(max(anchor.midY, y + inset), y + size.height - inset)
            return Placement(origin: CGPoint(x: anchor.maxX + gap, y: y), arrow: CGPoint(x: anchor.maxX + gap, y: arrowY))
        }
        let x = min(max(anchor.midX - size.width / 2, minX), maxX)
        let arrowX = min(max(anchor.midX, x + inset + 2), x + size.width - inset - 2)
        let below = anchor.maxY + gap
        if below + size.height > bounds.maxY - margin, anchor.minY - gap - size.height >= minY {
            let y = anchor.minY - gap - size.height
            return Placement(origin: CGPoint(x: x, y: y), arrow: CGPoint(x: arrowX, y: y + size.height))
        }
        let y = min(below, maxY)
        return Placement(origin: CGPoint(x: x, y: y), arrow: CGPoint(x: arrowX, y: y))
    }
}

private struct GuDuuHelpModifier: ViewModifier {
    let text: String
    let edge: GuDuuTooltipEdge
    @State private var hovering = false
    @State private var shown = false

    func body(content: Content) -> some View {
        content
            .onHover { inside in
                hovering = inside
                if !inside { shown = false }
            }
            .task(id: hovering) {
                guard hovering else { return }
                try? await Task.sleep(for: GuDuuTooltipLayout.delay)
                if !Task.isCancelled, hovering { shown = true }
            }
            .simultaneousGesture(TapGesture().onEnded { shown = false; hovering = false })
            .background(GuDuuTooltipHost(text: text, edge: edge, shown: shown && !text.isEmpty))
            .accessibilityHint(text)
    }
}

/// Dark label: deep gray with white text in light mode, a raised gray in dark mode.
enum GuDuuTooltipColors {
    static let fill = Color(UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 0x3A / 255, green: 0x3D / 255, blue: 0x45 / 255, alpha: 1)
        : UIColor(red: 0x3F / 255, green: 0x43 / 255, blue: 0x50 / 255, alpha: 1) })
    static let text = Color(UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 0xE3 / 255, green: 0xE4 / 255, blue: 0xE8 / 255, alpha: 1) : .white })
}

struct GuDuuTooltipCard: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(GuDuuTooltipColors.text)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .frame(maxWidth: GuDuuTooltipLayout.maxWidth, alignment: .leading)
            .fixedSize()
            .background(GuDuuTooltipColors.fill, in: RoundedRectangle(cornerRadius: 7))
            .shadow(color: .black.opacity(0.18), radius: 6, y: 2)
    }
}

/// Places the arrow (first subview) and the card (second, drawn over the arrow's inner half).
private struct GuDuuTooltipPlacement: Layout {
    var anchor: CGRect
    var edge: GuDuuTooltipEdge
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        proposal.replacingUnspecifiedDimensions()
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard subviews.count == 2 else { return }
        let size = subviews[1].sizeThatFits(.unspecified)
        let placement = GuDuuTooltipLayout.place(anchor: anchor, size: size, bounds: bounds, edge: edge)
        let side = GuDuuTooltipLayout.arrow
        subviews[0].place(at: placement.arrow, anchor: .center, proposal: ProposedViewSize(width: side, height: side))
        subviews[1].place(at: placement.origin, anchor: .topLeading, proposal: ProposedViewSize(size))
    }
}

private struct GuDuuTooltipScene: View {
    let text: String
    let anchor: CGRect
    let edge: GuDuuTooltipEdge
    @State private var visible = false
    var body: some View {
        GuDuuTooltipPlacement(anchor: anchor, edge: edge) {
            Rectangle().fill(GuDuuTooltipColors.fill).rotationEffect(.degrees(45))
            GuDuuTooltipCard(text: text)
        }
        .opacity(visible ? 1 : 0)
        .ignoresSafeArea()
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .onAppear { withAnimation(.easeOut(duration: 0.12)) { visible = true } }
    }
}

/// Invisible view behind the control that shows the tip in a pass-through window above the
/// scene, so it is never clipped by scroll views or sidebars and never takes a click.
private struct GuDuuTooltipHost: UIViewRepresentable {
    let text: String
    let edge: GuDuuTooltipEdge
    let shown: Bool

    func makeUIView(context: Context) -> GuDuuTooltipAnchorView { GuDuuTooltipAnchorView() }

    func updateUIView(_ view: GuDuuTooltipAnchorView, context: Context) {
        if shown { view.show(text, edge: edge) } else { view.hide() }
    }

    static func dismantleUIView(_ view: GuDuuTooltipAnchorView, coordinator: ()) { view.hide() }
}

final class GuDuuTooltipAnchorView: UIView {
    private var tip: UIWindow?
    private var host: UIHostingController<AnyView>?

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .clear
        isAccessibilityElement = false
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? { nil }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil { hide() }
    }

    func show(_ text: String, edge: GuDuuTooltipEdge) {
        guard let source = window, let scene = source.windowScene else { return }
        if tip == nil {
            let host = UIHostingController(rootView: AnyView(EmptyView()))
            host.view.backgroundColor = .clear
            let tip = UIWindow(windowScene: scene)
            tip.frame = source.frame
            tip.windowLevel = .alert + 1
            tip.backgroundColor = .clear
            tip.isUserInteractionEnabled = false
            tip.rootViewController = host
            self.tip = tip
            self.host = host
        }
        guard let tip, let host else { return }
        tip.overrideUserInterfaceStyle = source.traitCollection.userInterfaceStyle
        host.rootView = AnyView(GuDuuTooltipScene(text: text, anchor: convert(bounds, to: tip), edge: edge))
        // Shown without becoming key, so typing and focus stay where they were.
        tip.isHidden = false
    }

    func hide() {
        tip?.isHidden = true
        host?.rootView = AnyView(EmptyView())
        tip = nil
        host = nil
    }
}
