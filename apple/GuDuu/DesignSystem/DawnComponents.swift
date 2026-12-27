// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

struct DawnHaze: View {
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        GeometryReader { g in
            let w = g.size.width, h = g.size.height
            let d = min(540, w * 0.91)
            ZStack {
                Circle().fill(Dawn.color(Dawn.mist).opacity(0.90)).frame(width: d).position(x: w * 0.12, y: h * 0.77)
                Circle().fill(Dawn.color(Dawn.mint).opacity(0.85)).frame(width: d).position(x: w * 0.91, y: h * 0.57)
                Circle().fill(Dawn.color(Dawn.peach).opacity(0.75)).frame(width: d).position(x: w * 0.21, y: h * 0.30)
            }.blur(radius: 70).opacity(scheme == .dark ? 0.6 : 1)
                .mask(LinearGradient(stops: [.init(color: .clear, location: 0), .init(color: .black, location: 0.18),
                    .init(color: .black, location: 0.72), .init(color: .clear, location: 1)], startPoint: .top, endPoint: .bottom))
        }.accessibilityHidden(true).allowsHitTesting(false)
    }
}

struct DawnCover: View {
    let width: CGFloat
    var title = "GuDuu"
    var body: some View {
        let edge = width * 0.04
        let shape = UnevenRoundedRectangle(topLeadingRadius: 2, bottomLeadingRadius: 2,
                                           bottomTrailingRadius: edge, topTrailingRadius: edge)
        ZStack {
            LinearGradient(colors: [Dawn.solid(0xF9DCCE), Dawn.solid(0xEFA67D), Dawn.solid(0xCADFEA)],
                           startPoint: .top, endPoint: .bottom)
            Canvas { ctx, size in
                let horizon = size.height * 0.46
                let sun = CGRect(x: width * 0.23, y: horizon - width * 0.27, width: width * 0.54, height: width * 0.54)
                var sky = ctx
                sky.clip(to: Path(CGRect(x: 0, y: 0, width: width, height: horizon)))
                sky.fill(Path(ellipseIn: sun), with: .linearGradient(
                    Gradient(colors: [Dawn.solid(0xF18E53), Dawn.solid(0xE57643)]),
                    startPoint: CGPoint(x: 0, y: sun.minY), endPoint: CGPoint(x: 0, y: horizon)))
                for i in 0..<13 {
                    let length = width * (0.91 - CGFloat(i % 4) * 0.075)
                    let rect = CGRect(x: (width - length) / 2, y: horizon + CGFloat(i) * width * 0.05,
                                      width: length, height: width * 0.005)
                    ctx.fill(Path(rect), with: .color(Dawn.solid(0xFFFDFA).opacity(i == 0 ? 0.8 : 0.34)))
                }
            }
            Text(verbatim: title).font(.system(size: width * 0.14, weight: .medium, design: .serif))
                .lineLimit(2).minimumScaleFactor(0.64).multilineTextAlignment(.center)
                .foregroundStyle(Dawn.solid(0x482F26)).padding(.horizontal, width * 0.08).offset(y: width * 0.14)
            LinearGradient(colors: [Dawn.solid(0x5A4632).opacity(0.22), .clear], startPoint: .leading, endPoint: .trailing)
                .frame(width: width * 0.05).frame(maxWidth: .infinity, alignment: .leading)
        }.frame(width: width, height: width * 1.4).clipShape(shape)
            .shadow(color: Dawn.solid(0x5A4632).opacity(0.18), radius: 6, y: 3)
            .shadow(color: Dawn.solid(0xEFA67D).opacity(0.55), radius: width * 0.22, y: 10)
            .accessibilityHidden(true)
    }
}

struct DawnRuler: View {
    let fraction: Double
    var body: some View {
        Canvas { ctx, size in
            let count = max(1, Int(size.width / 3.6))
            let marker = max(0, min(1, fraction)) * size.width
            for i in 0...count {
                let x = CGFloat(i) * (size.width - 1) / CGFloat(count)
                let major = i.isMultiple(of: 8)
                let height: CGFloat = major ? 20 : 13
                let color = Dawn.color(x <= marker ? Dawn.read : Dawn.tick)
                ctx.fill(Path(CGRect(x: x, y: size.height - height, width: 1, height: height)),
                         with: .color(color.opacity(major ? 1 : x <= marker ? 0.75 : 0.7)))
            }
            ctx.fill(Path(CGRect(x: marker - 0.75, y: 8, width: 1.5, height: 24)), with: .color(Dawn.ember))
            var caret = Path()
            caret.addLines([CGPoint(x: marker - 7, y: 0), CGPoint(x: marker + 7, y: 0), CGPoint(x: marker, y: 9)])
            caret.closeSubpath()
            ctx.fill(caret, with: .color(Dawn.ember))
        }.frame(height: Dawn.ruler)
    }
}

extension View {
    @ViewBuilder func dawnCard(legacyRadius: CGFloat = 12, legacyOpacity: Double = 1) -> some View {
        if Duet.active {
            background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Duet.radius))
                .overlay(RoundedRectangle(cornerRadius: Duet.radius).strokeBorder(TerminalTheme.border, lineWidth: 0.6))
        } else if Dawn.active {
            background(Dawn.color(Dawn.cream), in: RoundedRectangle(cornerRadius: Dawn.radius, style: .continuous))
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.06), radius: 18, y: 6)
        } else {
            background(TerminalTheme.panel.opacity(legacyOpacity), in: RoundedRectangle(cornerRadius: legacyRadius))
        }
    }

    @ViewBuilder func dawnCircle() -> some View {
        if Duet.active {
            frame(width: 46, height: 46).background(TerminalTheme.background, in: Circle())
                .overlay(Circle().strokeBorder(TerminalTheme.border, lineWidth: 0.8))
                .shadow(color: Color.black.opacity(0.055), radius: 5, y: 3)
        } else if Dawn.active {
            frame(width: Dawn.control, height: Dawn.control)
                .background(Dawn.color(Dawn.cream), in: Circle())
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.08), radius: 12, y: 4)
        } else { self }
    }
}

/// A small sunrise and a ruled horizon, used for chapter headings only.
struct DawnHorizon: View {
    var body: some View {
        HStack(alignment: .bottom, spacing: 5) {
            Circle().fill(Dawn.ember).frame(width: 24, height: 24)
                .frame(height: 12, alignment: .top).clipped()
            Rectangle().fill(Dawn.color(Dawn.tick)).frame(height: 1)
        }.accessibilityHidden(true)
    }
}

struct DawnChapterHeading: View {
    let subtitle: String
    let title: String
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(subtitle).font(Dawn.label).foregroundStyle(TerminalTheme.secondary).lineLimit(1)
            Text(title).font(Dawn.date).tracking(-0.4).lineLimit(1).truncationMode(.tail)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension View {
    @ViewBuilder func dawnTile(selected: Bool = false) -> some View {
        if Duet.active {
            self.background(selected ? TerminalTheme.selection : TerminalTheme.panel,
                            in: RoundedRectangle(cornerRadius: Duet.radius))
        } else if Dawn.active {
            self.background(selected ? Dawn.color(Dawn.tint) : Dawn.color(Dawn.cream),
                            in: RoundedRectangle(cornerRadius: Dawn.tileRadius))
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.06), radius: 12, y: 4)
        } else { self }
    }
}

// MARK: Mac window

struct DeskRowStyle: ButtonStyle {
    let selected: Bool
    @State private var hovered = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(selected ? Dawn.color(Duet.selected) : TerminalTheme.ink.opacity(configuration.isPressed ? 0.09 : hovered ? 0.05 : 0),
                        in: RoundedRectangle(cornerRadius: 10))
            .onHover { hovered = $0 }
    }
}

struct DeskIconStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    @State private var hovered = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.foregroundStyle(TerminalTheme.ink.opacity(enabled ? 0.8 : 0.28))
            .background(TerminalTheme.ink.opacity(enabled && (hovered || configuration.isPressed) ? 0.07 : 0), in: RoundedRectangle(cornerRadius: 8))
            .onHover { hovered = $0 }
    }
}

/// A list row beside its details: rounded, grey when chosen.
struct DeskListRow: ViewModifier {
    let split: Bool
    let selected: Bool
    func body(content: Content) -> some View {
        if split {
            content.padding(.horizontal, 10).padding(.vertical, 11)
                .background(selected ? TerminalTheme.selection : .clear, in: RoundedRectangle(cornerRadius: 12))
                .accessibilityAddTraits(selected ? .isSelected : [])
        } else { content }
    }
}

/// Which item of the list is open, with previous and next.
struct DeskPager<Options: View>: View {
    let index: Int
    let count: Int
    let open: (Int) -> Void
    @ViewBuilder let options: () -> Options
    var body: some View {
        HStack(spacing: 2) {
            Text(verbatim: "\(index + 1) / \(count)").font(Duet.ui(13)).monospacedDigit().foregroundStyle(TerminalTheme.secondary).padding(.trailing, 8)
            step("chevron.left", "desk.Previous", index - 1)
            step("chevron.right", "desk.Next", index + 1)
            options()
        }
    }
    private func step(_ icon: String, _ label: String, _ target: Int) -> some View {
        Button { open(target) } label: { Image(systemName: icon).font(.system(size: 17)).frame(width: 36, height: 36).contentShape(Rectangle()) }
            .buttonStyle(DeskIconStyle()).disabled(target < 0 || target >= count)
            .accessibilityLabel(AuthCopy.interface(label, language: AuthCopy.language))
    }
}

/// The detail column's main actions, in the same width as its text.
struct DeskDetailBar<Content: View>: View {
    @ViewBuilder let content: () -> Content
    var body: some View {
        content().frame(maxWidth: 460).frame(maxWidth: 820, alignment: .leading).padding(.horizontal, 44).padding(.vertical, 18).frame(maxWidth: .infinity)
            .background(TerminalTheme.background)
    }
}

/// Phones keep the steps in a card; the Mac's detail column shows them on the page.
struct DeskOpenCard: ViewModifier {
    func body(content: Content) -> some View {
        if Duet.desk { content } else { content.padding(16).dawnCard(legacyRadius: 14) }
    }
}

/// Set only while the Mac window's top bar names the room and holds its controls.
struct DeskRoomInfo {
    /// Whether the column with the room's people and files is open.
    let shown: Bool
    /// Opens or closes that column; nil where it does not fit and a sheet is used.
    let toggle: (() -> Void)?
}
private struct DeskRoomInfoKey: EnvironmentKey { static var defaultValue: DeskRoomInfo? { nil } }
extension EnvironmentValues {
    var deskRoomInfo: DeskRoomInfo? { get { self[DeskRoomInfoKey.self] } set { self[DeskRoomInfoKey.self] = newValue } }
}

/// Pages visited in this window, for the back and forward buttons. Nothing is stored.
struct DeskTrail: Equatable {
    private(set) var back: [String] = []
    private(set) var forward: [String] = []
    private var target: String?

    mutating func moved(from old: String, to new: String) {
        if target == new { target = nil; return }
        // An empty place is a chat that is still loading, not a page to return to.
        guard !old.isEmpty, !new.isEmpty, old != new else { return }
        target = nil
        back.append(old); forward = []
        if back.count > 50 { back.removeFirst() }
    }

    mutating func step(back goingBack: Bool, from current: String) -> String? {
        guard let place = goingBack ? back.popLast() : forward.popLast() else { return nil }
        if !current.isEmpty { if goingBack { forward.append(current) } else { back.append(current) } }
        target = place
        return place
    }
}

extension View {
    /// The system blurs whatever scrolls under the title bar, which would cover the page's own top row.
    @ViewBuilder func deskPlainScrollEdge() -> some View {
        #if targetEnvironment(macCatalyst)
        if #available(iOS 26, *) { scrollEdgeEffectHidden(Duet.desk, for: .top) } else { self }
        #else
        self
        #endif
    }
    /// Lets the Mac page use the title bar's space. Does nothing on iPhone and iPad.
    @ViewBuilder func deskWindow() -> some View {
        #if targetEnvironment(macCatalyst)
        background(DeskWindowChrome(active: Duet.desk).frame(width: 0, height: 0))
        #else
        self
        #endif
    }
}

/// The empty part of the Mac's top bar: drag to move the window, double-click to zoom it.
struct DeskDragArea: View {
    var body: some View {
        #if targetEnvironment(macCatalyst)
        if Duet.desk { Grip() }
        #endif
    }
    #if targetEnvironment(macCatalyst)
    private struct Grip: UIViewRepresentable {
        func makeUIView(context: Context) -> GripView { GripView() }
        func updateUIView(_ view: GripView, context: Context) {}
    }
    private final class GripView: UIView {
        override init(frame: CGRect) {
            super.init(frame: frame)
            let pan = UIPanGestureRecognizer(target: self, action: #selector(drag))
            let double = UITapGestureRecognizer(target: self, action: #selector(zoom))
            double.numberOfTapsRequired = 2
            addGestureRecognizer(pan); addGestureRecognizer(double)
        }
        required init?(coder: NSCoder) { nil }
        @objc private func drag(_ pan: UIPanGestureRecognizer) {
            if pan.state == .began { NativeMacOperations.adapter?.dragWindow?("start") }
            else if pan.state == .changed { NativeMacOperations.adapter?.dragWindow?("move") }
        }
        @objc private func zoom() { NativeMacOperations.adapter?.dragWindow?("zoom") }
    }
    #endif
}

#if targetEnvironment(macCatalyst)
private struct DeskWindowChrome: UIViewRepresentable {
    let active: Bool
    func makeUIView(context: Context) -> ChromeView { ChromeView() }
    func updateUIView(_ view: ChromeView, context: Context) { view.active = active; view.apply() }
    final class ChromeView: UIView {
        var active = false
        #if DEBUG
        private var sized = false
        #endif
        override func didMoveToWindow() { super.didMoveToWindow(); apply() }
        func apply() {
            guard let bar = window?.windowScene?.titlebar else { return }
            if active { window?.windowScene?.sizeRestrictions?.minimumSize = CGSize(width: 860, height: 560) }
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("--desk"), let scene = window?.windowScene, !sized {
                sized = true
                // The window restores its old frame first.
                DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                    let small = ProcessInfo.processInfo.arguments.contains("--desk-small")
                    scene.requestGeometryUpdate(.Mac(systemFrame: CGRect(x: 80, y: 80, width: small ? 911 : 1340, height: small ? 625 : 882)))
                }
            }
            #endif
            bar.titleVisibility = active ? .hidden : .visible
            bar.separatorStyle = active ? .none : .automatic
            // No toolbar: even an empty one takes every mouse click in the bar, so the page's own buttons there stay dead.
            bar.toolbar = nil
            // The page's bar is 68 points, drawn at 0.77 on the Mac's screen; 26 is its middle.
            if active { NativeMacOperations.adapter?.placeWindowButtons?(center: 26, except: "GuDuu Code") }
        }
    }
}
#endif
