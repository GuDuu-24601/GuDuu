// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Observation

@MainActor @Observable
final class ServiceConnection {
    enum Phase: String, CaseIterable { case checking, connected, offline, unchecked }
    var phase: Phase
    let preview: Bool
    private let api: AuthAPI
    private var checking = false
    private var revision = 0

    init(preview: Bool = false, api: AuthAPI = AuthAPI()) {
        self.preview = preview
        self.api = api
        phase = .unchecked
    }

    func failed() {
        revision += 1
        phase = .offline
    }

    func check() async {
        guard !preview, !checking else { return }
        checking = true
        let attempt = revision
        // Keep the last verified state during background probes.
        if phase == .unchecked { phase = .checking }
        defer { checking = false }
        do {
            // Validated GuDuu response, not a Wi-Fi/path-reachability guess.
            _ = try await api.metadata()
            guard !Task.isCancelled, attempt == revision else { return }
            phase = .connected
        } catch {
            guard !Task.isCancelled, attempt == revision else { return }
            phase = .offline
        }
    }

    static func isConnectionFailure(_ key: String?) -> Bool {
        ["auth.error.network", "auth.error.server", "auth.error.node", "auth.error.security"].contains(key ?? "")
    }
}

private struct ServiceConnectionKey: EnvironmentKey {
    static let defaultValue: ServiceConnection? = nil
}
private struct ConnectionRetryKey: EnvironmentKey {
    static let defaultValue: (@MainActor () async -> Void)? = nil
}
extension EnvironmentValues {
    var serviceConnection: ServiceConnection? {
        get { self[ServiceConnectionKey.self] }
        set { self[ServiceConnectionKey.self] = newValue }
    }
    var retryServiceConnection: (@MainActor () async -> Void)? {
        get { self[ConnectionRetryKey.self] }
        set { self[ConnectionRetryKey.self] = newValue }
    }
}

struct ServiceConnectionBar: View {
    var compact = false
    var iconOnly = false
    var logoSignal = false
    @Environment(\.serviceConnection) private var connection
    @Environment(\.retryServiceConnection) private var retry
    private var phase: ServiceConnection.Phase { connection?.phase ?? .unchecked }
    private var color: Color {
        phase == .connected ? TerminalTheme.accent : phase == .offline ? TerminalTheme.error : TerminalTheme.ink.opacity(0.5)
    }
    private var status: String {
        let key = phase == .connected ? "Connected" : phase == .offline ? "Reconnect" : phase == .checking ? "Connecting…" : "Not checked"
        return AuthCopy.text(key, language: AuthCopy.language)
    }
    var body: some View {
        Button {
            guard connection?.preview == false, phase == .offline || phase == .unchecked else { return }
            Task {
                if let retry { await retry() }
                else { await connection?.check() }
            }
        } label: {
            if logoSignal {
                GuDuuTerminalMark(ink: TerminalTheme.ink, accent: TerminalTheme.accent, signal: color)
                    .frame(width: 44, height: 44).frame(width: 52, height: 52)
            } else {
            HStack(spacing: 7) {
                Image(systemName: phase == .offline ? "wifi.slash" : phase == .connected ? "circle.fill" : "circle.dotted")
                    .font(.system(size: phase == .connected ? 6 : 11))
                if !iconOnly {
                Text(status)
                if phase == .offline { Image(systemName: "arrow.clockwise").font(.system(size: 10)) }
                }
                if !compact && !iconOnly {
                    Spacer()
                    if connection?.preview == true || connection == nil { Text(AuthCopy.text("Preview", language: AuthCopy.language)).foregroundStyle(.secondary) }
                }
            }.font(.system(size: 12)).foregroundStyle(color)
                .frame(maxWidth: compact ? nil : .infinity, minHeight: 44, alignment: iconOnly ? .center : .leading).contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .allowsHitTesting(connection?.preview == false && (phase == .offline || phase == .unchecked))
        .accessibilityLabel(status)
        .guduuHelp(status)
        .accessibilityIdentifier("service.connection")
    }
}


/// The same service probe drives the avatar and the authentication status indicator.
/// Completion is observed from a previously pending turn, never from history loading.
struct CompanionActivity: Equatable {
    var scope = ""
    var pending: Set<String> = []
    var succeeded: Set<String> = []
}

private enum CompanionMotion: String, CaseIterable {
    case idle, thinking, working, completed, greeting
    var duration: Double {
        switch self {
        case .completed: return 1.5
        case .greeting: return 1.25
        default: return 0
        }
    }
}

/// Pixel portrait with blinking only; body actions remain paused.
struct GuDuuCompanion: View {
    var heartbeatState: String = ""
    var thinking = false
    var working = false
    var activity = CompanionActivity()
    var isInteracting = false
    var stageWidth: CGFloat = 220
    var size: CGFloat = 72
    var onOpen: (() -> Void)? = nil
    @Environment(\.serviceConnection) private var connection
    @Environment(\.retryServiceConnection) private var retry
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var showStatus = false
    @State private var cycleStarted = Date()
    private var phase: ServiceConnection.Phase { connection?.phase ?? .unchecked }
    private var status: String {
        if phase == .offline { return "offline / reconnect" }
        if phase == .checking { return "connecting" }
        if phase != .connected { return "not checked" }
        if working { return "working" }
        return thinking ? "thinking" : "connected"
    }
    private var ringColor: Color {
        phase == .connected ? TerminalTheme.accent : phase == .offline ? TerminalTheme.error : TerminalTheme.ink.opacity(0.35)
    }
    // All body/action animation is paused by owner request. Only eyelids animate.
    var body: some View {
        Button { if let onOpen { onOpen() } else { showStatus = true } } label: {
            TimelineView(.animation(minimumInterval: 1.0 / 30, paused: reduceMotion || scenePhase != .active || phase == .offline)) { context in
                let time = context.date.timeIntervalSince(cycleStarted)
                let blinkTime = time.truncatingRemainder(dividingBy: 5.2)
                let eyelid = !reduceMotion && scenePhase == .active && phase != .offline ? max(0, min(1, min((blinkTime - 4.90) / 0.09, (5.17 - blinkTime) / 0.13))) : 0
                ZStack {
                    Circle().fill(TerminalTheme.background).frame(width: 72, height: 72)
                    CompanionPixelHead(closure: eyelid)
                        .frame(width: 72, height: 72).clipShape(Circle())
                    if heartbeatState.isEmpty {
                        Circle().strokeBorder(ringColor, style: StrokeStyle(lineWidth: 2, dash: phase == .checking || phase == .unchecked ? [3, 3] : []))
                            .frame(width: 72, height: 72)
                    } else {
                        // Visual cadence only: the server still checks tasks every 30 minutes.
                        let animating = ["scheduled", "checking"].contains(heartbeatState)
                            && !reduceMotion && scenePhase == .active && phase == .connected
                        let cycle = time.truncatingRemainder(dividingBy: 4.5) / 4.5
                        let pulse = animating ? exp(-pow((cycle - 0.38) / 0.13, 2))
                            + 0.65 * exp(-pow((cycle - 0.65) / 0.09, 2)) : 0
                        let subdued = ["unavailable", "disabled"].contains(heartbeatState)
                        Circle()
                            .strokeBorder(ringColor.opacity(subdued ? 0.25 : animating ? 0.22 + 0.53 * pulse : 0.55),
                                          style: StrokeStyle(lineWidth: 2.8, dash: phase == .checking || phase == .unchecked ? [3, 3] : []))
                            .frame(width: 82, height: 82)
                            .scaleEffect(animating ? 0.97 + 0.055 * pulse : 1)
                    }
                }.frame(width: stageWidth, height: 86)
            }.scaleEffect(size / 72)
                .frame(width: stageWidth * size / 72, height: size + 14)
                .contentShape(CompanionTouchArea(diameter: size + 8))
        }.buttonStyle(.plain)
        .simultaneousGesture(LongPressGesture(minimumDuration: 0.5).onEnded { _ in showStatus = true })
        .onChange(of: scenePhase) { _, _ in cycleStarted = Date() }
        .accessibilityLabel("GuDuu, " + status)
        .accessibilityHint(onOpen == nil ? AuthCopy.interface("Connection status", language: AuthCopy.language) : AuthCopy.interface("Open companion space; hold for connection status", language: AuthCopy.language))
        .accessibilityIdentifier("home.companion")
        .accessibilityAction(named: Text(AuthCopy.interface("Connection status", language: AuthCopy.language))) { showStatus = true }
        .guduuDialog("GuDuu · " + status, isPresented: $showStatus, titleVisibility: .visible) {
            if phase == .offline || phase == .unchecked {
                Button(AuthCopy.interface("Reconnect", language: AuthCopy.language)) { Task { if let retry { await retry() } else { await connection?.check() } } }
            }
            Button("OK", role: .cancel) {}
        }
    }
}

/// The full-width visual stage must not swallow taps on the header's side controls.
private struct CompanionTouchArea: Shape {
    var diameter: CGFloat
    func path(in rect: CGRect) -> Path {
        Path(ellipseIn: CGRect(x: rect.midX - diameter / 2, y: rect.midY - diameter / 2,
                              width: diameter, height: diameter))
    }
}

/// Eye masks follow the original sprite's stepped eye contours, preserving cheeks and brows.
private struct CompanionPixelHead: View {
    let closure: Double
    var body: some View {
        ZStack {
            Image("CompanionPixel").resizable().interpolation(.none)
                .frame(width: 144, height: 144).offset(y: 36)
            Canvas { context, _ in
                let scale = 144.0 / 1254.0
                for mirrored in [false, true] {
                    var eye = Path()
                    let points: [CGPoint] = [.init(x: 475, y: 341), .init(x: 559, y: 341), .init(x: 559, y: 355), .init(x: 577, y: 355), .init(x: 577, y: 372), .init(x: 589, y: 372), .init(x: 589, y: 390), .init(x: 578, y: 390), .init(x: 578, y: 438), .init(x: 565, y: 438), .init(x: 565, y: 454), .init(x: 505, y: 454), .init(x: 505, y: 440), .init(x: 491, y: 440), .init(x: 491, y: 416), .init(x: 475, y: 416)]
                    func point(_ p: CGPoint) -> CGPoint {
                        CGPoint(x: (mirrored ? 1254 - p.x : p.x) * scale - 36, y: p.y * scale)
                    }
                    eye.addLines(points.map(point)); eye.closeSubpath()
                    var layer = context
                    layer.clip(to: eye)
                    let top = 341 * scale
                    let bottom = top + 113 * scale * closure
                    layer.fill(Path(CGRect(x: 0, y: top, width: 72, height: bottom - top)), with: .color(Color(red: 1, green: 0.79, blue: 0.62)))
                    if closure > 0 {
                        let x = mirrored ? 42.0 : 20.0
                        layer.fill(Path(CGRect(x: x, y: bottom - 1.5, width: 10, height: 1.5)), with: .color(Color(red: 0.20, green: 0.13, blue: 0.11)))
                    }
                }
            }.frame(width: 72, height: 72)
        }.frame(width: 72, height: 72).clipped()
    }
}

private struct CompanionSleepScene: View {
    let elapsed: Double
    let width: CGFloat
    private var bedX: CGFloat { 8 }
    var body: some View {
        ZStack {
            if elapsed < 2 {
                Image("CompanionSleep").resizable().interpolation(.none)
                    .frame(width: 192, height: 64)
                    .frame(width: 64, height: 64, alignment: .leading).clipped()
            } else {
                // One persistent bed: its frame and pillow never change between phases.
                bed(foreground: false).offset(x: bedX, y: 8)
                let walk = min(1, max(0, (elapsed - 2) / 3.2))
                let climb = min(1, max(0, (elapsed - 5.2) / 1.4))
                let lie = min(1, max(0, (elapsed - 6.6) / 1.5))
                let origin = -min(width * 0.30, 110)
                CompanionArticulatedBody(time: elapsed - 2, climbing: climb, lying: lie)
                    .rotationEffect(.degrees(-90 * lie), anchor: UnitPoint(x: 0.5, y: 0.625))
                    .offset(x: origin + walk * (bedX - 27 - origin) + climb * 29,
                            y: -climb * 10 + lie * 8)
                if elapsed > 9.4 {
                    Text("z").font(.system(size: 9, design: .monospaced))
                        .foregroundStyle(TerminalTheme.ink.opacity(0.5))
                        .offset(x: bedX - 30, y: -20 - sin(elapsed * 2) * 2)
                }
                bed(foreground: true).offset(x: bedX, y: 8)
            }
        }.frame(width: width, height: 72).clipped().allowsHitTesting(false)
    }
    private func bed(foreground: Bool) -> some View {
        Canvas { context, _ in
            func block(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ c: Color) {
                context.fill(Path(CGRect(x: x, y: y, width: w, height: h)), with: .color(c))
            }
            let wood = Color(red: 0.40, green: 0.24, blue: 0.15)
            if foreground {
                let cover = min(1, max(0, (elapsed - 8.1) / 1.3))
                let left = 56 - cover * 29
                let rise = elapsed > 9.4 ? sin(elapsed * 1.7) * 0.5 : 0
                // Folded at the foot until the full body lies down, then drawn over it.
                var quilt = Path()
                quilt.addLines([CGPoint(x: left, y: 36), CGPoint(x: left, y: 23 - rise),
                    CGPoint(x: left + 3, y: 23 - rise), CGPoint(x: left + 3, y: 20 - rise),
                    CGPoint(x: left + 8, y: 20 - rise), CGPoint(x: left + 8, y: 19 - rise),
                    CGPoint(x: 56, y: 21), CGPoint(x: 61, y: 24), CGPoint(x: 66, y: 24),
                    CGPoint(x: 66, y: 38), CGPoint(x: 40, y: 38), CGPoint(x: 40, y: 36)])
                quilt.closeSubpath()
                context.fill(quilt, with: .color(Color(red: 0.61, green: 0.79, blue: 0.67)), style: FillStyle(antialiased: false))
                block(left + 3, 23 - rise, 3, 11, Color(red: 0.76, green: 0.88, blue: 0.78))
                block(52, 29, 2, 7, Color(red: 0.46, green: 0.65, blue: 0.53))
                block(54, 34, 8, 2, Color(red: 0.46, green: 0.65, blue: 0.53))
                block(10, 38, 58, 4, wood)
                block(66, 28, 4, 20, wood)
            } else {
                block(8, 15, 4, 33, wood)
                block(12, 28, 54, 10, Color(white: 0.92))
                block(14, 23, 16, 6, .white)
                block(12, 42, 4, 6, wood)
            }
        }.frame(width: 78, height: 50)
    }
}

/// A small native 2D rig: hip/shoulder roots, upper/lower limbs, and a head attachment.
/// Only the head uses a texture. Gait and climbing are joint transforms, not sheet playback.
private struct CompanionArticulatedBody: View {
    let time: Double
    let climbing: Double
    let lying: Double
    var body: some View {
        Canvas { context, _ in
            let stride = climbing == 0 ? sin(time * 9) : 0
            let tuck = sin(climbing * .pi) * (1 - lying)
            let dark = Color(red: 0.19, green: 0.19, blue: 0.22)
            let light = Color(red: 0.29, green: 0.29, blue: 0.32)
            let skin = Color(red: 1, green: 0.79, blue: 0.62)
            func end(_ root: CGPoint, _ length: Double, _ degrees: Double) -> CGPoint {
                let angle = degrees * .pi / 180
                return CGPoint(x: (root.x + sin(angle) * length).rounded(), y: (root.y + cos(angle) * length).rounded())
            }
            func bone(_ from: CGPoint, _ to: CGPoint, _ width: Double, _ color: Color) {
                let length = max(1, hypot(to.x - from.x, to.y - from.y))
                let dx = (to.y - from.y) / length * width / 2
                let dy = (from.x - to.x) / length * width / 2
                var p = Path()
                p.addLines([CGPoint(x: from.x-dx,y: from.y-dy),CGPoint(x: from.x+dx,y: from.y+dy),CGPoint(x: to.x+dx,y: to.y+dy),CGPoint(x: to.x-dx,y: to.y-dy)])
                p.closeSubpath(); context.fill(p, with: .color(color), style: FillStyle(antialiased: false))
            }
            func leg(_ side: Double, _ color: Color) {
                let hip = CGPoint(x: 32 + side * 2, y: 40)
                let angle = stride * 27 * side + tuck * (side > 0 ? 75 : -30)
                let knee = end(hip, 10, angle)
                let ankle = end(knee, 10, angle - max(0, -stride * side) * 35 - tuck * 55)
                bone(hip, knee, 6, color); bone(knee, ankle, 5, color)
                bone(CGPoint(x: ankle.x-2,y: ankle.y), CGPoint(x: ankle.x+6,y: ankle.y), 4, .black)
            }
            func arm(_ side: Double, _ color: Color) {
                let shoulder = CGPoint(x: 32, y: 29)
                let angle = -stride * 23 * side + tuck * 55 + lying * 15
                let elbow = end(shoulder, 8, angle)
                let hand = end(elbow, 7, angle + 12 + tuck * 45)
                bone(shoulder, elbow, 4, color); bone(elbow, hand, 4, color)
            }
            leg(-1, dark); arm(-1, Color(red: 0.84, green: 0.61, blue: 0.45))
            bone(CGPoint(x: 31,y: 28), CGPoint(x: 32,y: 40), 11, Color(white: 0.57))
            bone(CGPoint(x: 34,y: 29), CGPoint(x: 35,y: 39), 3, Color(white: 0.70))
            leg(1, light)
            // Side-profile head stays attached to the neck through every body pose.
            var head = context
            head.clip(to: Path(CGRect(x: 14, y: 0, width: 34, height: 28)))
            head.draw(Image("CompanionWalk"), in: CGRect(x: 0, y: 0, width: 120, height: 120))
            if lying > 0.7 {
                let close = min(1, (lying - 0.7) / 0.3)
                context.fill(Path(CGRect(x: 36, y: 15, width: 4, height: 5 * close)), with: .color(skin), style: FillStyle(antialiased: false))
                context.fill(Path(CGRect(x: 36, y: 15 + 4 * close, width: 4, height: 1)), with: .color(dark), style: FillStyle(antialiased: false))
            }
            arm(1, skin)
        }.frame(width: 64, height: 64)
    }
}

private struct CompanionPose {
    var scaleX = 1.0
    var scaleY = 1.0
    var rotation = 0.0
    var x = 0.0
    var y = 0.0
    var shadow = 1.0

    static func make(_ motion: CompanionMotion, time: Double, animated: Bool) -> Self {
        guard animated else { return Self() }
        let t = max(0, time)
        var p = Self()
        switch motion {
        case .idle:
            // Slow breathing, with a brief glance every several seconds.
            let breath = sin(t * .pi / 2)
            let glance = max(0, sin(t * .pi / 5))
            p.scaleX = 1 - breath * 0.018
            p.scaleY = 1 + breath * 0.028
            p.rotation = 3 * pow(glance, 6)
            p.y = -breath * 0.6
        case .thinking:
            // Lean, pause as if considering, then gently turn the other way.
            let lean = sin(t * .pi / 2.8)
            p.rotation = 10 * lean
            p.x = 1.5 * lean
            p.y = -1.5 * abs(lean)
            p.scaleX = 1 - 0.025 * abs(lean)
            p.scaleY = 1 + 0.04 * abs(lean)
        case .working:
            // Two small purposeful bobs followed by a rest; no endless jumping.
            let cycle = t.truncatingRemainder(dividingBy: 2.4)
            let beat = cycle < 1.2 ? pow(sin(cycle * .pi / 0.6), 2) : 0
            p.scaleX = 1 + beat * 0.075
            p.scaleY = 1 - beat * 0.09
            p.rotation = cycle < 1.2 ? sin(cycle * .pi / 0.6) * 4 : 0
            p.y = beat * 1.5
        case .completed:
            // A single pleased lift, soft landing, and nod; then return to live state.
            let progress = min(1, t / 1.5)
            let jump = progress < 0.6 ? sin(progress / 0.6 * .pi) : 0
            let nod = progress >= 0.6 ? sin((progress - 0.6) / 0.4 * .pi) : 0
            p.y = -7 * jump
            p.scaleX = 1 - jump * 0.04 + nod * 0.08
            p.scaleY = 1 + jump * 0.07 - nod * 0.1
            p.rotation = nod * 5
            p.shadow = 1 - jump * 0.2
        case .greeting:
            // A squash and spring followed by a friendly, decaying wiggle.
            let progress = min(1, t / 1.25)
            let envelope = pow(sin(progress * .pi), 2)
            p.rotation = sin(progress * .pi * 4) * 13 * envelope
            p.scaleX = 1 + sin(progress * .pi * 3) * 0.1 * envelope
            p.scaleY = 1 - sin(progress * .pi * 3) * 0.12 * envelope
            p.y = -4 * envelope
            p.shadow = 1 - envelope * 0.12
        }
        return p
    }
}
