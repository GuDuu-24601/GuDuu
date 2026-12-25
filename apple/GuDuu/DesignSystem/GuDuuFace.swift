// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Fixed brand colors: they do not follow the skin, only light and dark.
enum GuDuuBrand {
    static let blue = Color(red: 0, green: 94 / 255, blue: 200 / 255)
    static let blueOnDark = Color(red: 90 / 255, green: 165 / 255, blue: 1)
    static let orange = Color(red: 1, green: 138 / 255, blue: 31 / 255)
    static let spark = Color(red: 60 / 255, green: 196 / 255, blue: 234 / 255)
    static let asleep = Color(red: 154 / 255, green: 163 / 255, blue: 176 / 255)
}

/// The logo mark: closed eyes that read as the "uu" of GuDuu. Same geometry as scripts/export_brand.swift.
struct GuDuuMark: View {
    /// Replaces the left brow's color to report a connection that is not healthy.
    var signal: Color? = nil
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        Canvas { context, size in
            let unit = min(size.width, size.height) / 104
            context.translateBy(x: size.width / 2, y: size.height / 2 + 7 * unit)
            context.scaleBy(x: unit, y: unit)
            let blue = colorScheme == .dark ? GuDuuBrand.blueOnDark : GuDuuBrand.blue
            let style = StrokeStyle(lineWidth: 13, lineCap: .round, lineJoin: .round)
            var eyes = Path()
            for x in [-27.0, 27.0] {
                eyes.move(to: CGPoint(x: x - 17, y: -9)); eyes.addLine(to: CGPoint(x: x - 17, y: 4))
                eyes.addArc(center: CGPoint(x: x, y: 4), radius: 17, startAngle: .degrees(180), endAngle: .zero, clockwise: true)
                eyes.addLine(to: CGPoint(x: x + 17, y: -9))
            }
            context.stroke(eyes, with: .color(blue), style: style)
            var left = Path()
            left.move(to: CGPoint(x: -36, y: -32)); left.addLine(to: CGPoint(x: -18, y: -32))
            context.stroke(left, with: .color(signal ?? blue), style: style)
            var right = Path()
            right.move(to: CGPoint(x: 15, y: -33)); right.addQuadCurve(to: CGPoint(x: 40, y: -35), control: CGPoint(x: 28, y: -26))
            context.stroke(right, with: .color(GuDuuBrand.orange), style: style)
        }.aspectRatio(1, contentMode: .fit).accessibilityElement().accessibilityLabel("GuDuu")
    }
}

/// The full name as drawn letters. Same geometry as docs/brand/guduu-wordmark.svg.
struct GuDuuWordmark: View {
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        Canvas { context, size in
            let unit = min(size.width / 284, size.height / 76)
            context.scaleBy(x: unit, y: unit)
            context.translateBy(x: 8, y: 44)
            let style = StrokeStyle(lineWidth: 12, lineCap: .round, lineJoin: .round)
            var letters = Path()
            letters.addArc(center: CGPoint(x: 25, y: -5.5), radius: 25.5, startAngle: .degrees(-45), endAngle: .zero, clockwise: true)
            letters.addLine(to: CGPoint(x: 31, y: -5.5))
            for x in [70.5, 180, 234] {
                letters.move(to: CGPoint(x: x, y: -9)); letters.addLine(to: CGPoint(x: x, y: 3))
                letters.addArc(center: CGPoint(x: x + 17, y: 3), radius: 17, startAngle: .degrees(180), endAngle: .zero, clockwise: true)
                letters.addLine(to: CGPoint(x: x + 34, y: -9))
            }
            letters.move(to: CGPoint(x: 134.5, y: -31)); letters.addLine(to: CGPoint(x: 124.5, y: -31))
            letters.addLine(to: CGPoint(x: 124.5, y: 20)); letters.addLine(to: CGPoint(x: 134.5, y: 20))
            letters.addArc(center: CGPoint(x: 134.5, y: -5.5), radius: 25.5, startAngle: .degrees(90), endAngle: .degrees(-90), clockwise: true)
            letters.closeSubpath()
            letters.move(to: CGPoint(x: 188, y: -31)); letters.addLine(to: CGPoint(x: 206, y: -31))
            context.stroke(letters, with: .color(colorScheme == .dark ? GuDuuBrand.blueOnDark : GuDuuBrand.blue), style: style)
            var brow = Path()
            brow.move(to: CGPoint(x: 239, y: -32)); brow.addQuadCurve(to: CGPoint(x: 264, y: -34), control: CGPoint(x: 252, y: -25))
            context.stroke(brow, with: .color(GuDuuBrand.orange), style: style)
        }.aspectRatio(284 / 76, contentMode: .fit).accessibilityElement().accessibilityLabel("GuDuu")
    }
}

enum GuDuuExpression: String, CaseIterable {
    case listening, thinking, working, idea, happy, celebrating, asking, sorry, sleeping
    /// The launch screen and the sign-in page: starts with the logo's closed eyes, opens them, then keeps blinking.
    case waking

    /// How long a reaction stays before the face returns to the live state.
    var reactionSeconds: Double {
        switch self {
        case .celebrating: return 4.5
        case .asking, .sorry: return 4
        case .idea: return 3
        default: return 2.6
        }
    }
    /// Rays and confetti need headroom, so these faces are drawn smaller.
    fileprivate var hasHeadroom: Bool { self == .idea || self == .celebrating }
}

/// Every expression is the same set of numbers, so any face can morph into any other.
/// Units: eyes sit at x -24 and 24, y 0, radius 15.5.
struct GuDuuFacePose: Equatable {
    /// One eye as two arcs. (1, 1) is an open circle, (1, -1) a smiling arch, (-1, 1) a closed lid.
    struct Eye: Equatable { var top = 1.0, bottom = 1.0 }
    var leftEye = Eye(), rightEye = Eye()
    /// Quadratic curve: start x, y, control x, y, end x, y.
    var leftBrow = [0.0, 0, 0, 0, 0, 0], rightBrow = [0.0, 0, 0, 0, 0, 0]
    var x = 0.0, y = 0.0, tilt = 0.0, stretch = 1.0
    /// Fills the frame, since there is no disc around the face.
    var zoom = 1.15, drop = 17.0
    var rays = 0.0, confetti = 0.0, snore = 0.0

    static func mirrored(_ b: [Double]) -> [Double] { [-b[4], b[5], -b[2], b[3], -b[0], b[1]] }

    static func resting(_ expression: GuDuuExpression, detailed: Bool) -> Self {
        var p = Self()
        func brows(_ left: [Double], _ right: [Double]? = nil) { p.leftBrow = left; p.rightBrow = right ?? mirrored(left) }
        func eyes(_ top: Double, _ bottom: Double) { p.leftEye = Eye(top: top, bottom: bottom); p.rightEye = p.leftEye }
        switch expression {
        case .listening, .waking: brows([-32, -33, -22, -36, -13, -34], [13, -37, 24, -41, 34, -37])
        case .thinking: brows([-34, -40, -22, -46, -10, -41], [10, -33, 22, -29, 34, -32])
        case .working: brows([-40, -29, -34, -39, -19, -41], [18, -41, 26, -31, 39, -29])
        case .asking: brows([-32, -37, -20, -51, -8, -35], [10, -28, 21.5, -31, 33, -34])
        case .sorry: brows([-36, -31, -22, -32, -14, -42])
        case .happy: eyes(1, -1); brows([-46, -26, -38, -36, -25, -38])
        case .idea: eyes(1, -1); brows([-48, -23, -42, -35, -30, -39]); p.rays = detailed ? 1 : 0
        case .celebrating: eyes(1, -1); brows([-49, -25, -43, -37, -31, -41]); p.confetti = detailed ? 1 : 0
        case .sleeping: eyes(-1, 1); brows([-26, -25, -18, -25, -10, -25], [8, -31, 20, -26, 32, -32]); p.snore = detailed ? 1 : 0
        }
        if detailed && expression.hasHeadroom {
            p.zoom = expression == .idea ? 0.78 : 0.66
            p.drop = expression == .idea ? 34 : 48
        }
        return p
    }

    /// The living version: blinks, glances and bounces on top of the resting pose.
    static func moving(_ expression: GuDuuExpression, time t: Double, detailed: Bool) -> Self {
        var p = resting(expression, detailed: detailed)
        func lift(_ left: Double, _ right: Double) {
            for i in [1, 3, 5] { p.leftBrow[i] -= left; p.rightBrow[i] -= right }
        }
        /// 0 at rest, rising to 1 and back within each beat.
        func beat(every period: Double, at start: Double, lasting length: Double) -> Double {
            let phase = (t.truncatingRemainder(dividingBy: period) - start) / length
            return phase > 0 && phase < 1 ? sin(phase * .pi) : 0
        }
        func blink(_ amount: Double) {
            p.leftEye.top += (-1 - p.leftEye.top) * amount
            p.rightEye.top += (-1 - p.rightEye.top) * amount
        }
        switch expression {
        case .listening:
            blink(max(beat(every: 5.2, at: 4.7, lasting: 0.26), beat(every: 15.6, at: 5.05, lasting: 0.24)))
            let glance = beat(every: 11, at: 7, lasting: 1.8) - beat(every: 17, at: 12, lasting: 1.6)
            p.x = 5 * glance; lift(2 * abs(glance), 4 * abs(glance))
            p.y = sin(t * .pi / 2) * 0.8
        case .thinking:
            let sway = sin(t * .pi / 1.6)
            p.x = 4 * sway; p.y = -1.5 * abs(sway); p.tilt = 3 * sway
            lift(3 * sway, -4 * sway)
            blink(beat(every: 3.8, at: 3.2, lasting: 0.26))
        case .working:
            // Reads along a line, then snaps back to the next one.
            let line = t.truncatingRemainder(dividingBy: 1.8) / 1.8
            p.x = line < 0.82 ? -6 + 12 * line / 0.82 : 6 - 12 * (line - 0.82) / 0.18
            p.y = 2 + sin(t * .pi * 2 / 0.9) * 0.8
            lift(1.5 * sin(t * 5), 1.5 * sin(t * 5 + 1.6))
            blink(beat(every: 4.5, at: 4.1, lasting: 0.22))
        case .happy:
            let bounce = abs(sin(t * .pi * 1.6)) * exp(-t * 0.9)
            p.y = -10 * bounce; p.stretch = 1 + 0.08 * bounce; lift(5 * bounce, 5 * bounce)
        case .celebrating:
            let hop = abs(sin(t * .pi * 1.5))
            p.y = -8 * hop; p.stretch = 1 + 0.06 * hop; p.tilt = 5 * sin(t * .pi * 1.5); lift(4 * hop, 4 * hop)
        case .idea:
            let pop = abs(sin(t * .pi * 1.4)) * exp(-t * 0.8)
            p.y = -8 * pop; lift(4 * pop, 4 * pop); p.rays *= 0.75 + 0.25 * sin(t * 7)
        case .asking:
            p.tilt = -5 + 2 * sin(t * .pi / 1.4); lift(0, 4 * max(0, sin(t * .pi / 0.8)))
            blink(beat(every: 2.8, at: 2.2, lasting: 0.24))
        case .sorry:
            p.y = 3 + sin(t * .pi / 1.5); p.x = 3 * sin(t * 9) * exp(-t * 2)
            blink(beat(every: 2.6, at: 1.8, lasting: 0.26))
        case .waking:
            // Launches are short, so the first blink comes early.
            let lids = max(0, 1 - t / 0.35)
            blink(max(lids * lids, beat(every: 1.7, at: 1.0, lasting: 0.28)))
            // On the sign-in page the face stays longer, so it also looks around now and then.
            let glance = beat(every: 11, at: 4, lasting: 1.6) - beat(every: 11, at: 8.5, lasting: 1.6)
            p.x = 5 * glance; lift(2 * abs(glance) - 3 * lids, 4 * abs(glance) - 3 * lids)
            // The orange brow says hello: big quick hops at first, settling into a small slow one.
            let hop = helloHop(t)
            for (i, share) in [(1, 0.85), (3, 1.3), (5, 1.1)] { p.rightBrow[i] -= hop * share }
            lift(0.2 * hop, 0)
            p.y = -0.12 * hop; p.stretch = 1 + 0.002 * hop
        case .sleeping:
            let breath = sin(t * .pi / 2)
            p.stretch = 1 + 0.05 * breath; p.y = -1.2 * breath; lift(1.2 * breath, 1.2 * breath)
        }
        return p
    }

    /// How far the orange brow is raised `t` seconds after the face appears. It dips a little below its resting place.
    static func helloHop(_ t: Double) -> Double {
        let size = 3 + 19 * exp(-t / 2.4)
        let turns = 0.45 * t + 1.7 * (1 - exp(-t / 2.4))
        let wave = (1 - cos(turns * 2 * .pi)) / 2
        return size * (wave - 0.2 * (1 - wave) * min(1, t / 0.4))
    }

    func mixed(with other: Self, _ f: Double) -> Self {
        func m(_ a: Double, _ b: Double) -> Double { a + (b - a) * f }
        func e(_ a: Eye, _ b: Eye) -> Eye { Eye(top: m(a.top, b.top), bottom: m(a.bottom, b.bottom)) }
        var p = Self()
        p.leftEye = e(leftEye, other.leftEye); p.rightEye = e(rightEye, other.rightEye)
        p.leftBrow = zip(leftBrow, other.leftBrow).map(m); p.rightBrow = zip(rightBrow, other.rightBrow).map(m)
        p.x = m(x, other.x); p.y = m(y, other.y); p.tilt = m(tilt, other.tilt); p.stretch = m(stretch, other.stretch)
        p.zoom = m(zoom, other.zoom); p.drop = m(drop, other.drop)
        p.rays = m(rays, other.rays); p.confetti = m(confetti, other.confetti); p.snore = m(snore, other.snore)
        return p
    }
}

/// GuDuu's face with no background of its own (owner decision 2026-12-24). Changing `expression` morphs from whatever is on screen.
struct GuDuuFaceView: View {
    var expression: GuDuuExpression = .listening
    var diameter: CGFloat = 72
    /// Gray while there is no connection, so a sleeping avatar is not mistaken for the logo.
    var muted = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.colorScheme) private var colorScheme
    @State private var started = Date()
    @State private var from: GuDuuFacePose?

    private static let morph = 0.32
    private var still: Bool { reduceMotion || scenePhase == .background }
    /// Rays, confetti and "z" turn into specks on small avatars.
    private var detailed: Bool { diameter >= 44 }

    private func pose(_ expression: GuDuuExpression, at date: Date) -> GuDuuFacePose {
        let time = max(0, date.timeIntervalSince(started))
        let target = GuDuuFacePose.moving(expression, time: time, detailed: detailed)
        guard let from, time < Self.morph else { return target }
        let f = time / Self.morph
        return from.mixed(with: target, f * f * (3 - 2 * f))
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30, paused: still)) { timeline in
            let shown = still ? GuDuuFacePose.resting(expression, detailed: detailed) : pose(expression, at: timeline.date)
            let clock = still ? 0.6 : max(0, timeline.date.timeIntervalSince(started))
            Canvas { context, size in Self.draw(shown, clock: clock, muted: muted, dark: colorScheme == .dark, in: &context, size: size) }
        }
        .frame(width: diameter, height: diameter)
        .onChange(of: expression) { old, _ in
            let now = Date()
            from = still ? nil : pose(old, at: now)
            started = now
        }
        .accessibilityHidden(true)
    }

    private static func draw(_ p: GuDuuFacePose, clock: Double, muted: Bool, dark: Bool, in context: inout GraphicsContext, size: CGSize) {
        let unit = min(size.width, size.height) / 125 * p.zoom
        let blue = muted ? GuDuuBrand.asleep : dark ? GuDuuBrand.blueOnDark : GuDuuBrand.blue
        let orange = muted ? GuDuuBrand.asleep : GuDuuBrand.orange
        let style = StrokeStyle(lineWidth: 9, lineCap: .round, lineJoin: .round)
        context.translateBy(x: size.width / 2, y: size.height / 2)
        context.scaleBy(x: unit, y: unit)
        context.translateBy(x: 0, y: p.drop)

        func line(_ x1: Double, _ y1: Double, _ x2: Double, _ y2: Double) -> Path {
            Path { $0.move(to: CGPoint(x: x1, y: y1)); $0.addLine(to: CGPoint(x: x2, y: y2)) }
        }
        if p.rays > 0.01 {
            var rays = context; rays.opacity = min(1, p.rays * 1.2)
            for (x1, y1, x2, y2) in [(-32.0, -65.0, -38.0, -77.0), (0, -70, 0, -87), (31, -65, 37, -77)] {
                rays.stroke(line(x1, y1, x1 + (x2 - x1) * p.rays, y1 + (y2 - y1) * p.rays), with: .color(blue), style: style)
            }
        }
        if p.confetti > 0.01 {
            var bits = context; bits.opacity = p.confetti
            for i in 0..<9 {
                // Each piece falls on its own loop, fading in at the top and out near the brows.
                let fall = (clock * 0.45 + Double(i) * 0.37).truncatingRemainder(dividingBy: 1)
                let x = -56 + Double(i) * 14 + 5 * sin(clock * 3 + Double(i))
                let y = -140 + 85 * fall
                var piece = bits; piece.opacity *= sin(fall * .pi)
                piece.translateBy(x: x, y: y); piece.rotate(by: .radians(clock * 3 + Double(i)))
                let color = i % 3 == 0 ? GuDuuBrand.orange : GuDuuBrand.spark
                if i % 3 == 1 { piece.fill(Path(ellipseIn: CGRect(x: -4.5, y: -4.5, width: 9, height: 9)), with: .color(color)) }
                else { piece.stroke(line(-4, 0, 4, 2), with: .color(color), style: StrokeStyle(lineWidth: 8, lineCap: .round)) }
            }
        }
        if p.snore > 0.01 {
            for i in 0..<2 {
                let rise = (clock * 0.32 + Double(i) * 0.5).truncatingRemainder(dividingBy: 1)
                var z = context; z.opacity = p.snore * sin(rise * .pi)
                z.translateBy(x: 36 + 7 * rise, y: -44 - 18 * rise)
                let s = 3.5 + 2.5 * rise
                let path = Path { $0.addLines([CGPoint(x: -s, y: -s), CGPoint(x: s, y: -s), CGPoint(x: -s, y: s), CGPoint(x: s, y: s)]) }
                z.stroke(path, with: .color(muted ? GuDuuBrand.asleep : GuDuuBrand.spark), style: StrokeStyle(lineWidth: 3.5, lineCap: .round, lineJoin: .round))
            }
        }

        context.translateBy(x: p.x, y: p.y)
        context.rotate(by: .degrees(p.tilt))
        context.scaleBy(x: 2 - p.stretch, y: p.stretch)
        for (x, eye) in [(-24.0, p.leftEye), (24.0, p.rightEye)] {
            var path = Path()
            let steps = 24
            for i in 0...steps {
                let a = Double(i) / Double(steps) * .pi
                let point = CGPoint(x: x - 15.5 * cos(a), y: -15.5 * eye.top * sin(a))
                if i == 0 { path.move(to: point) } else { path.addLine(to: point) }
            }
            for i in 1...steps {
                let a = Double(i) / Double(steps) * .pi
                path.addLine(to: CGPoint(x: x + 15.5 * cos(a), y: 15.5 * eye.bottom * sin(a)))
            }
            path.closeSubpath()
            context.stroke(path, with: .color(blue), style: style)
        }
        for (b, color) in [(p.leftBrow, blue), (p.rightBrow, orange)] {
            let path = Path {
                $0.move(to: CGPoint(x: b[0], y: b[1]))
                $0.addQuadCurve(to: CGPoint(x: b[4], y: b[5]), control: CGPoint(x: b[2], y: b[3]))
            }
            context.stroke(path, with: .color(color), style: style)
        }
    }
}

/// Design check (`--preview-faces`): the logo, every expression at three sizes, and one avatar
/// that changes expression every few seconds so the morphs can be watched.
struct GuDuuFaceGallery: View {
    @State private var index = 0
    private let all = GuDuuExpression.allCases
    var body: some View {
        ScrollView {
            VStack(spacing: 22) {
                HStack(spacing: 24) {
                    GuDuuAppCoin().frame(width: 72, height: 72)
                    GuDuuMark().frame(width: 72, height: 72)
                    GuDuuMark().frame(width: 24, height: 24)
                    GuDuuFaceView(expression: all[index], diameter: 96)
                }
                LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: 3), spacing: 18) {
                    ForEach(all, id: \.self) { face in
                        VStack(spacing: 8) {
                            GuDuuFaceView(expression: face)
                            HStack { GuDuuFaceView(expression: face, diameter: 48); GuDuuFaceView(expression: face, diameter: 28) }
                            Text(verbatim: face.rawValue).font(.caption)
                        }
                    }
                }
                GuDuuFaceView(expression: .sleeping, muted: true)
            }.padding(20)
        }
        .foregroundStyle(TerminalTheme.ink).background(TerminalTheme.background.ignoresSafeArea())
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(3))
                index = (index + 1) % all.count
            }
        }
    }
}
