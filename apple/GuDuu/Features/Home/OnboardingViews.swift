// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// First-run introduction for a newly registered account: six pages, one shown at a time.
/// Pages are added one by one; pages not built yet are not shown.
struct OnboardingFlow: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    static let pageCount = 6
    /// The signed-in account, so connection steps can authorize for real. Nil in previews.
    var model: HomeModel? = nil
    var finish: () -> Void = {}
    @State private var page = 0
    @State private var done = false
    /// Pages built so far. The rest join here as they are designed.
    private let built = 6

    var body: some View {
        if done {
            OnboardingDoneView(finish: finish)
                .background(TerminalTheme.background.ignoresSafeArea())
                .transition(.opacity)
        } else {
            GeometryReader { geometry in
                pages.padding(.top, OnboardingMetrics.topMargin(safeArea: geometry.safeAreaInsets.top))
                    .padding(.bottom, OnboardingMetrics.bottomMargin(width: geometry.size.width, safeArea: geometry.safeAreaInsets.bottom))
                    .background { backdrop }
            }
        }
    }

    private var pages: some View {
        VStack(spacing: 0) {
            ZStack {
                OnboardingPageIndicator(count: Self.pageCount, current: page)
                if page > 0 {
                    Button { withAnimation(.easeInOut(duration: 0.3)) { page -= 1 } } label: {
                        Image(systemName: "chevron.left").font(.system(size: 14, weight: .regular))
                            .frame(width: 36, height: 36)
                            .background(TerminalTheme.panel, in: Circle())
                            .overlay(Circle().stroke(TerminalTheme.border, lineWidth: 0.75))
                            .shadow(color: .black.opacity(0.05), radius: 3, y: 1)
                            .frame(width: 44, height: 44).contentShape(Circle())
                    }.buttonStyle(.plain).frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 11)
                        .accessibilityLabel(AuthCopy.text("Back", language: language))
                        .transition(.opacity)
                }
            }.frame(height: 28)
            Group {
                switch page {
                case 1: OnboardingConnectionsPage(language: language, model: model)
                case 2: OnboardingConnectorsPage(language: language, model: model, advance: advance)
                case 3: OnboardingFeedPage(language: language, advance: advance)
                case 4: OnboardingGoalsPage(language: language)
                case 5: OnboardingPetalPage(language: language, model: model)
                default: OnboardingAllDayPage(language: language)
                }
            }.id(page).transition(.opacity).frame(maxWidth: .infinity, maxHeight: .infinity)
            if page < 2 || page > 3 {
            Button {
                advance()
            } label: {
                Text(AuthCopy.text(page == Self.pageCount - 1 ? "Get started" : "Next", language: language))
                    .modifier(OnboardingPrimaryLabel())
            }.buttonStyle(.plain).padding(.horizontal, 29)
                .accessibilityIdentifier("onboarding.next")
            }
        }
        .foregroundStyle(TerminalTheme.ink)
        .environment(\.locale, Locale(identifier: language))
    }

    private var backdrop: some View {
        ZStack(alignment: .bottom) {
            TerminalTheme.background
            // Page 2 sets its footer on a faint band that runs behind the button to the bottom edge.
            LinearGradient(colors: [TerminalTheme.ink.opacity(0), TerminalTheme.ink.opacity(0.03)], startPoint: .top, endPoint: .init(x: 0.5, y: 0.3))
                .frame(height: 190).opacity(page == 1 ? 1 : 0)
        }.ignoresSafeArea().allowsHitTesting(false)
    }

    private func advance() {
        if page + 1 < built { withAnimation(.easeInOut(duration: 0.3)) { page += 1 } }
        else { withAnimation(.easeInOut(duration: 0.35)) { done = true } }
    }
}

/// Short bars across the top; the current page is the dark one.
struct OnboardingPageIndicator: View {
    let count: Int
    let current: Int
    var body: some View {
        HStack(spacing: 4) {
            ForEach(0..<count, id: \.self) { index in
                Capsule().fill(index == current ? TerminalTheme.highlight : TerminalTheme.ink.opacity(0.13))
                    .frame(width: 20, height: 3)
            }
        }.accessibilityElement(children: .ignore)
            .accessibilityLabel("\(current + 1) / \(count)")
    }
}

/// Page 1: work keeps moving around the clock. The hand sweeps a 24-hour dial; each time it
/// reaches a connected app, that app's finished task appears below, one after another.
struct OnboardingAllDayPage: View {
    let language: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// Degrees the hand has swept clockwise from midnight at the top.
    @State private var sweep: Double = 0
    @State private var shown = 0

    struct Stop: Identifiable {
        let id: Int
        let angle: Double
        let symbol: String
        /// Official Google Workspace product artwork, when the app is one of them.
        var artwork: String? = nil
        let tint: Color
        let text: String
        let pending: Bool
    }

    /// In the order the hand reaches them. Each new task joins the top of the list.
    private var stops: [Stop] {
        [Stop(id: 0, angle: 33, symbol: "doc.text.fill", artwork: "DriveMark", tint: Color(red: 0.13, green: 0.55, blue: 0.37),
              text: "Finished your report", pending: false),
         Stop(id: 1, angle: 123, symbol: "calendar", artwork: "CalendarMark", tint: Color(red: 0.10, green: 0.45, blue: 0.76),
              text: "Prepared your 2 PM meeting", pending: false),
         Stop(id: 2, angle: 228, symbol: "globe", tint: TerminalTheme.ink,
              text: "Submitted your expense report", pending: false),
         Stop(id: 3, angle: 295, symbol: "envelope.fill", artwork: "GmailMark", tint: Color(red: 0.86, green: 0.27, blue: 0.22),
              text: "Drafted a reply", pending: true)]
    }

    var body: some View {
        GeometryReader { geometry in
            let k = OnboardingMetrics.scale(geometry.size)
            VStack(spacing: 0) {
                OnboardingHeading(title: AuthCopy.text("Keep work moving all day", language: language),
                                  subtitle: AuthCopy.text("GuDuu finds what needs doing, starts on it while you're away, and asks you when it needs your approval.", language: language),
                                  k: k)
                OnboardingClock(sweep: sweep, stops: stops, reached: shown, k: k)
                    .frame(width: 212 * k, height: 212 * k).padding(.top, 63 * k)
                VStack(spacing: 7.7 * k) {
                    ForEach(stops.prefix(shown).reversed()) { stop in
                        card(stop, k: k).transition(.move(edge: .top).combined(with: .opacity))
                    }
                }.padding(.top, 30 * k).frame(height: 30 * k + 4 * 36 * k + 3 * 7.7 * k, alignment: .top)
                Spacer(minLength: 0)
            }.frame(maxWidth: .infinity)
        }
        .task { await play() }
    }

    private func card(_ stop: Stop, k: CGFloat) -> some View {
        HStack(spacing: 0) {
            OnboardingAppIcon(stop: stop, size: 17 * k)
            Text(AuthCopy.text(stop.text, language: language)).font(.system(size: 15 * k)).padding(.leading, 5 * k)
            if stop.pending {
                Circle().fill(Color(red: 0.80, green: 0.40, blue: 0.27)).frame(width: 5 * k, height: 5 * k).padding(.leading, 10 * k)
                Text(AuthCopy.text("Needs your approval", language: language)).font(.system(size: 14 * k))
                    .foregroundStyle(TerminalTheme.secondary).padding(.leading, 6 * k)
            } else {
                Image(systemName: "checkmark").font(.system(size: 13 * k, weight: .regular))
                    .foregroundStyle(Color(red: 0.16, green: 0.45, blue: 0.24)).padding(.leading, 10 * k)
            }
        }.padding(.leading, 9 * k).padding(.trailing, 14 * k).frame(height: 36 * k)
            .background(TerminalTheme.panel, in: Capsule())
            .overlay(Capsule().stroke(TerminalTheme.ink.opacity(0.09), lineWidth: 0.75))
    }

    /// The hand sweeps clockwise from midnight; each app it reaches adds its task on top.
    private func play() async {
        if reduceMotion { sweep = 460; shown = stops.count; return }
        sweep = 0; shown = 0
        try? await Task.sleep(for: .milliseconds(400))
        var last = 0.0
        for stop in stops {
            let seconds = (stop.angle - last) / 90
            withAnimation(.linear(duration: seconds)) { sweep = stop.angle }
            do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
            withAnimation(.spring(response: 0.45, dampingFraction: 0.8)) { shown = stop.id + 1 }
            last = stop.angle
        }
        withAnimation(.easeOut(duration: 2.0)) { sweep = 460 }
    }
}

/// Shared sizes, measured from the reference phone layout (402 pt wide) and scaled up on iPad.
enum OnboardingMetrics {
    /// Wide pages grow only as far as their height allows, so a short window is never overfilled.
    static func scale(_ size: CGSize) -> CGFloat {
        size.width >= 600 ? min(1.3, max(0.75, size.height / 600)) : min(1, max(0.85, size.width / 402))
    }
    /// Space above the Back button. A full screen already has a safe area; a settings sheet has none.
    static func topMargin(safeArea: CGFloat) -> CGFloat { max(0, 16 - safeArea) }
    /// Space under the last button. Phones with a home indicator already have it; a Mac window has none.
    static func bottomMargin(width: CGFloat, safeArea: CGFloat) -> CGFloat {
        max(0, (width >= 600 ? 44 : 20) - safeArea)
    }
}

/// Title (one or two fixed-height lines) and a grey subtitle, placed like the reference.
struct OnboardingHeading: View {
    let title: String
    let subtitle: String
    let k: CGFloat
    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 0) {
                ForEach(Array(title.split(separator: "\n").enumerated()), id: \.offset) { _, line in
                    Text(line).font(.system(size: 29 * k, weight: .bold, design: .serif))
                        .lineLimit(1).minimumScaleFactor(0.7).frame(height: 34 * k)
                }
            }
            Text(subtitle).font(.system(size: 16 * k)).foregroundStyle(TerminalTheme.secondary)
                .lineSpacing(0).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                .padding(.top, 5.5 * k)
        }
        .frame(maxWidth: 640).padding(.horizontal, 16).padding(.top, 24 * k)
    }
}

struct OnboardingPrimaryLabel: ViewModifier {
    func body(content: Content) -> some View {
        content.font(.system(size: 17, weight: .medium))
            .frame(maxWidth: 520, minHeight: 44)
            .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
    }
}

/// A 24-hour dial: midnight (moon) at the top, noon (sun) at the bottom. Apps sit on the rim.
struct OnboardingClock: View {
    /// Brand blue, so the moving hand stands out on the monochrome page.
    static let hand = Dawn.color(Dawn.brandBlue)
    var sweep: Double
    let stops: [OnboardingAllDayPage.Stop]
    let reached: Int
    var k: CGFloat = 1

    var body: some View {
        let radius = 106 * k
        ZStack {
            Circle().fill(TerminalTheme.panel.opacity(0.6))
                .overlay(Circle().stroke(TerminalTheme.ink.opacity(0.07), lineWidth: 0.75))
            // A short fading tail behind the hand.
            let tail = min(90, max(0, sweep))
            OnboardingSector(start: 0, end: tail)
                .fill(AngularGradient(colors: [Self.hand.opacity(0.0), Self.hand.opacity(0.16)], center: .center,
                                      startAngle: .degrees(-90), endAngle: .degrees(tail - 90)))
                .frame(width: 188 * k, height: 188 * k)
                .rotationEffect(.degrees(sweep - tail))
            ForEach(0..<24, id: \.self) { hour in
                let major = hour % 6 == 0
                Capsule().fill(TerminalTheme.ink.opacity(major ? 0.8 : 0.18))
                    .frame(width: major ? 1.6 * k : 1.2 * k, height: major ? 10 * k : 4.5 * k)
                    .offset(y: -(major ? 92 : 96.5) * k)
                    .rotationEffect(.degrees(Double(hour) * 15))
            }
            Image(systemName: "moon").font(.system(size: 15 * k)).foregroundStyle(TerminalTheme.secondary)
                .offset(y: -72 * k)
            Image(systemName: "sun.max").font(.system(size: 14 * k)).foregroundStyle(TerminalTheme.secondary)
                .offset(y: 72 * k)
            Capsule().fill(Self.hand).frame(width: 2 * k, height: 86 * k)
                .offset(y: -43 * k)
                .rotationEffect(.degrees(sweep))
            Circle().fill(Self.hand).frame(width: 8 * k, height: 8 * k)
            ForEach(stops) { stop in
                let angle = (stop.angle - 90) * .pi / 180
                OnboardingAppIcon(stop: stop, size: 17 * k)
                    .frame(width: 33 * k, height: 33 * k)
                    .background(TerminalTheme.panel, in: Circle())
                    .overlay(Circle().stroke(TerminalTheme.ink.opacity(0.08), lineWidth: 0.75))
                    .shadow(color: .black.opacity(0.05), radius: 3, y: 1)
                    .scaleEffect(reached > stop.id ? 1.06 : 1)
                    .offset(x: cos(angle) * radius, y: sin(angle) * radius)
            }
        }
        .frame(width: radius * 2, height: radius * 2)
        .accessibilityHidden(true)
    }
}

/// The part of the dial the hand has already swept, from midnight clockwise.
struct OnboardingSector: Shape {
    var start: Double
    var end: Double
    var animatableData: AnimatablePair<Double, Double> {
        get { AnimatablePair(start, end) } set { start = newValue.first; end = newValue.second }
    }
    func path(in rect: CGRect) -> Path {
        var path = Path()
        let center = CGPoint(x: rect.midX, y: rect.midY)
        path.move(to: center)
        path.addArc(center: center, radius: min(rect.width, rect.height) / 2,
                    startAngle: .degrees(start - 90), endAngle: .degrees(end - 90), clockwise: false)
        path.closeSubpath()
        return path
    }
}

/// A connected app's mark: Google's own artwork where we have it, otherwise a system symbol.
struct OnboardingAppIcon: View {
    let stop: OnboardingAllDayPage.Stop
    let size: CGFloat
    var body: some View {
        if let artwork = stop.artwork {
            Image(artwork).resizable().scaledToFit().frame(width: size, height: size)
        } else {
            Image(systemName: stop.symbol).font(.system(size: size * 0.8, weight: .medium)).foregroundStyle(stop.tint)
        }
    }
}

/// Page 2: four recommended connections. Tiles arrive one by one, each with its own small
/// animated icon. Tapping one starts its authorization; a connected tile gets a check.
/// Connecting is optional: "Next" always moves on.
struct OnboardingConnectionsPage: View {
    let language: String
    var model: HomeModel?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var shown = 0
    @State private var opened: OnboardingConnection?

    var body: some View {
        GeometryReader { geometry in
            let k = OnboardingMetrics.scale(geometry.size)
            VStack(spacing: 0) {
                OnboardingHeading(title: AuthCopy.text("Bring all your tools together in one place", language: language),
                                  subtitle: AuthCopy.text("Connect MCP, CLI and more, so GuDuu can coordinate across your chats, goals and tasks.", language: language),
                                  k: k)
                Spacer(minLength: 16)
                grid(k: k).frame(width: min(geometry.size.width - 65, 337 * k), height: 270 * k)
                Spacer(minLength: 16)
                Text(AuthCopy.text("You can manage connections anytime in Settings.", language: language))
                    .font(.system(size: 14.5 * k)).foregroundStyle(TerminalTheme.secondary)
                    .multilineTextAlignment(.center).padding(.horizontal, 24).padding(.bottom, 18)
            }.frame(maxWidth: .infinity)
        }
        .task { await play() }
        .task { await model?.refreshGitHubConnector() }
        .sheet(item: $opened) { link in
            OnboardingConnectSheet(link: link, language: language, model: model)
                .presentationDetents([.medium, .large]).presentationDragIndicator(.visible)
        }
    }

    private func grid(k: CGFloat) -> some View {
        let all = OnboardingConnection.allCases
        return ZStack {
            RoundedRectangle(cornerRadius: 18 * k, style: .continuous).fill(TerminalTheme.panel)
            RoundedRectangle(cornerRadius: 18 * k, style: .continuous).stroke(TerminalTheme.border, lineWidth: 0.75)
            // Dividers: one full-height line down the middle, one across, both inset from the edge.
            Rectangle().fill(TerminalTheme.border).frame(width: 0.75).padding(.vertical, 15 * k)
            Rectangle().fill(TerminalTheme.border).frame(height: 0.75).padding(.horizontal, 14 * k)
            VStack(spacing: 0) {
                HStack(spacing: 0) { tile(all[0], k: k); tile(all[1], k: k) }
                HStack(spacing: 0) { tile(all[2], k: k); tile(all[3], k: k) }
            }
        }
    }

    private func tile(_ link: OnboardingConnection, k: CGFloat) -> some View {
        let visible = shown > link.rawValue
        let state = link.state(model)
        return Button { opened = link } label: {
            ZStack(alignment: .topLeading) {
                RoundedRectangle(cornerRadius: 17 * k, style: .continuous)
                    .fill(shown == link.rawValue + 1 || (shown > OnboardingConnection.allCases.count && link == .github)
                          ? OnboardingClock.hand.opacity(0.07) : .clear)
                    .padding(7 * k)
                VStack(alignment: .leading, spacing: 0) {
                    OnboardingConnectionIcon(link: link, playing: visible && !reduceMotion, size: 45 * k)
                    Text(AuthCopy.text(link.title, language: language)).font(.system(size: 16 * k, weight: .medium))
                        .foregroundStyle(TerminalTheme.ink).lineLimit(1).minimumScaleFactor(0.8)
                        .frame(height: 21 * k).padding(.top, 2.5 * k)
                    HStack(spacing: 6 * k) {
                        if state == .connected {
                            Image(systemName: "checkmark").font(.system(size: 14 * k, weight: .regular))
                                .foregroundStyle(Color(red: 0.16, green: 0.45, blue: 0.24)).transition(.scale.combined(with: .opacity))
                        }
                        Text(AuthCopy.text(state.label, language: language)).font(.system(size: 15 * k))
                            .foregroundStyle(TerminalTheme.secondary)
                    }.frame(height: 19 * k)
                }.padding(.leading, 15 * k).padding(.top, 16 * k)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(state == .comingSoon || !visible)
        .opacity(visible ? 1 : 0).offset(y: visible ? 0 : 10)
        .animation(.spring(response: 0.4, dampingFraction: 0.75), value: state)
        .accessibilityIdentifier("onboarding.connect.\(link.key)")
    }

    private func play() async {
        let count = OnboardingConnection.allCases.count
        if reduceMotion { shown = count + 1; return }
        shown = 0
        try? await Task.sleep(for: .milliseconds(400))
        for step in 1...(count + 1) {
            withAnimation(.spring(response: 0.45, dampingFraction: 0.8)) { shown = step }
            try? await Task.sleep(for: .milliseconds(700))
        }
    }
}

enum OnboardingConnection: Int, CaseIterable, Identifiable {
    case mcp, cli, skills, github
    var id: Int { rawValue }
    var key: String { ["mcp", "cli", "skills", "github"][rawValue] }
    var title: String { ["MCP servers", "Coding CLI", "Skills", "GitHub"][rawValue] }
    var tint: Color {
        [Color(red: 0.85, green: 0.45, blue: 0.30), Color(white: 0.12),
         Color(red: 0.10, green: 0.45, blue: 0.76), Color(red: 0.42, green: 0.36, blue: 0.80)][rawValue]
    }
    var detail: String {
        ["Give Main AI tools from remote or local MCP servers.",
         "Pair a coding CLI on your Mac so Main AI can hand off coding work.",
         "Add skills that teach Main AI how to run your workflows.",
         "Let Main AI read the repositories you choose, and propose changes for your approval."][rawValue]
    }

    /// On a Mac the terminal runs here; elsewhere it pairs with GuDuu on the owner's Mac.
    static var cliHint: String {
        #if targetEnvironment(macCatalyst)
        "Opens the Gemini CLI in a folder you choose. Every request it sends is shown to you first."
        #else
        "Open GuDuu on your Mac, then open CLI here to pair with it on the same network."
        #endif
    }

    enum State: Equatable {
        case available, connected, comingSoon
        var label: String {
            switch self {
            case .available: "Tap to connect"
            case .connected: "Connected"
            case .comingSoon: "Coming soon"
            }
        }
    }

    /// GitHub, the CLI, and MCP servers once released, connect today; skills stay grey until built.
    @MainActor func state(_ model: HomeModel?) -> State {
        switch self {
        case .github:
            return model?.githubConnector["status"].text == "connected" ? .connected : .available
        case .mcp:
            guard let model, model.mcpReleased else { return .comingSoon }
            return model.mcpServers.contains { $0["state"].text == "connected" } ? .connected : .available
        case .cli:
            return model == nil ? .comingSoon : .available
        default:
            return .comingSoon
        }
    }
}

/// Small looping animation for each connection's icon.
struct OnboardingConnectionIcon: View {
    let link: OnboardingConnection
    var playing: Bool
    var size: CGFloat = 52

    var body: some View {
        TimelineView(.animation(paused: !playing)) { context in
            let t = playing ? context.date.timeIntervalSinceReferenceDate : 0
            ZStack {
                RoundedRectangle(cornerRadius: 12, style: .continuous).fill(link.tint)
                switch link {
                case .mcp: mcp(t)
                case .cli: cli(t)
                case .skills: skills(t)
                case .github: github(t)
                }
            }.frame(width: 52, height: 52).scaleEffect(size / 52).frame(width: size, height: size)
        }.accessibilityHidden(true)
    }

    /// Three servers; a dot travels the links between them.
    private func mcp(_ t: Double) -> some View {
        let points = [CGPoint(x: 15, y: 17), CGPoint(x: 37, y: 17), CGPoint(x: 26, y: 36)]
        let phase = (t / 1.8).truncatingRemainder(dividingBy: 1) * 3
        let leg = Int(phase) % 3, f = phase - Double(leg)
        let a = points[leg], b = points[(leg + 1) % 3]
        let dot = CGPoint(x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f)
        return ZStack {
            Path { p in p.move(to: points[0]); p.addLine(to: points[1]); p.addLine(to: points[2]); p.closeSubpath() }
                .stroke(.white.opacity(0.55), style: StrokeStyle(lineWidth: 1.5, dash: [2, 2.5]))
            ForEach(0..<3, id: \.self) { i in
                Circle().stroke(.white, lineWidth: 2).frame(width: 9, height: 9).position(points[i])
                    .scaleEffect(i == (leg + 1) % 3 && f > 0.85 ? 1.25 : 1)
            }
            Circle().fill(.white).frame(width: 5, height: 5).position(dot)
        }.frame(width: 52, height: 52)
    }

    /// A prompt that types a short command, then a blinking cursor.
    private func cli(_ t: Double) -> some View {
        let command = "run"
        let cycle = t.truncatingRemainder(dividingBy: 3.2)
        let typed = min(command.count, max(0, Int((cycle - 0.4) / 0.25)))
        let cursorOn = Int(t * 2.4) % 2 == 0
        return HStack(spacing: 1) {
            Text(">").foregroundStyle(Color(red: 0.45, green: 0.85, blue: 0.55))
            Text(String(command.prefix(typed))).foregroundStyle(.white)
            Rectangle().fill(.white).frame(width: 6, height: 2).offset(y: 5).opacity(cursorOn ? 1 : 0)
        }
        .font(.system(size: 14, weight: .bold, design: .monospaced))
        .lineLimit(1).fixedSize()
        .frame(width: 40, alignment: .leading)
    }

    /// Sparkles that twinkle in turn.
    private func skills(_ t: Double) -> some View {
        let spots: [(CGFloat, CGFloat, CGFloat)] = [(26, 28, 20), (16, 16, 10), (38, 18, 8)]
        return ZStack {
            ForEach(0..<3, id: \.self) { i in
                let wave = (sin(t * 3 - Double(i) * 2.1) + 1) / 2
                Image(systemName: "sparkle").font(.system(size: spots[i].2, weight: .bold)).foregroundStyle(.white)
                    .scaleEffect(0.7 + 0.45 * wave).opacity(0.55 + 0.45 * wave)
                    .rotationEffect(.degrees(wave * 25))
                    .position(x: spots[i].0, y: spots[i].1)
            }
        }.frame(width: 52, height: 52)
    }

    /// Code brackets that open and close around a tilting slash.
    private func github(_ t: Double) -> some View {
        let wave = (sin(t * 2.6) + 1) / 2
        return HStack(spacing: 2 + 4 * wave) {
            Image(systemName: "chevron.left")
            Text("/").rotationEffect(.degrees(-10 + 20 * wave))
            Image(systemName: "chevron.right")
        }.font(.system(size: 17, weight: .bold)).foregroundStyle(.white)
    }
}

/// What a connection does, and its authorization step. Closing it keeps the tour moving.
struct OnboardingConnectSheet: View {
    let link: OnboardingConnection
    let language: String
    var model: HomeModel?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                OnboardingConnectionIcon(link: link, playing: true)
                Text(AuthCopy.text(link.title, language: language)).font(.system(size: 24, weight: .semibold, design: .serif))
                Spacer()
            }
            Text(AuthCopy.text(link.detail, language: language)).font(.system(size: 16)).foregroundStyle(TerminalTheme.secondary)
            if link == .mcp, let model, model.mcpReleased {
                ScrollView { MCPServersView(model: model, language: language) }
            } else if link == .cli, let model {
                Text(AuthCopy.text(OnboardingConnection.cliHint, language: language))
                    .font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
                Button {
                    model.terminalOpenRequest += 1
                    dismiss()
                } label: {
                    Text(AuthCopy.text("Open CLI", language: language)).font(.system(size: 17, weight: .semibold))
                        .frame(maxWidth: .infinity, minHeight: 52)
                        .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
                }.buttonStyle(.plain).accessibilityIdentifier("onboarding.cli.open")
            } else if link == .github, let model {
                GitHubConnectorView(model: model)
                if link.state(model) == .connected {
                    Label(AuthCopy.text("Connected", language: language), systemImage: "checkmark.circle.fill")
                        .foregroundStyle(Color(red: 0.18, green: 0.52, blue: 0.30)).font(.system(size: 16, weight: .semibold))
                }
            } else {
                Text(AuthCopy.text(link == .github ? "Sign in to connect." : "Coming soon", language: language))
                    .font(.system(size: 15, weight: .semibold)).foregroundStyle(TerminalTheme.secondary)
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .background(TerminalTheme.border.opacity(0.5), in: Capsule())
            }
            Spacer(minLength: 0)
            Button { dismiss() } label: {
                Text(AuthCopy.text("Close", language: language)).font(.system(size: 17, weight: .semibold))
                    .frame(maxWidth: .infinity, minHeight: 52)
                    .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
            }.buttonStyle(.plain)
        }
        .padding(24)
        .foregroundStyle(TerminalTheme.ink)
        .background(TerminalTheme.background.ignoresSafeArea())
        .environment(\.locale, Locale(identifier: language))
    }
}

/// Page 3: connect everyday apps. Each row starts that app's real authorization; a connected
/// row gets a check. The main button connects the first app still missing, "Not now" skips.
struct OnboardingConnectorsPage: View {
    let language: String
    var model: HomeModel?
    var advance: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var busy: App?
    @State private var shown = 0
    @State private var catalog = false
    @State private var failed = false

    enum App: String, CaseIterable, Identifiable {
        case gmail, notion, slack, calendar, drive
        var id: String { rawValue }
        var title: String {
            switch self {
            case .gmail: "Gmail"
            case .notion: "Notion"
            case .slack: "Slack"
            case .calendar: "Calendar"
            case .drive: "Google Drive suite"
            }
        }
        var subtitle: String? { self == .drive ? "Drive, Docs, Sheets and Slides" : nil }
        var artwork: String? {
            switch self {
            case .gmail: "GmailMark"
            case .calendar: "CalendarMark"
            case .drive: "DriveMark"
            case .slack: "SlackMark"
            case .notion: "NotionMark"
            }
        }
        var symbol: String { self == .notion ? "n.square.fill" : "number.square.fill" }
        var googleAction: String? {
            switch self {
            case .gmail: "google_gmail_start"
            case .calendar: "google_calendar_start"
            case .drive: "google_drive_start"
            default: nil
            }
        }

        @MainActor func connected(_ model: HomeModel?) -> Bool {
            guard let model else { return false }
            switch self {
            case .gmail: return model.googleConnection["gmail_readable"].flag || model.ai["gmail"]["readable"].flag
            case .calendar: return model.googleConnection["calendar_readable"].flag
            case .drive: return model.googleConnection["drive_readable"].flag
            case .slack: return model.slackConnection["readable"].flag
            case .notion: return model.notionConnection["readable"].flag
            }
        }

        /// Whether this node can authorize the app at all; otherwise the row stays grey.
        @MainActor func offered(_ model: HomeModel?) -> Bool {
            guard let model else {
                #if DEBUG
                // The design preview has no account; show rows as they look before connecting.
                return ProcessInfo.processInfo.arguments.contains("--preview-onboarding")
                #else
                return false
                #endif
            }
            switch self {
            case .slack: return model.slackConnection["configured"].flag
            case .notion: return model.notionConnection["configured"].flag
            default:
                guard let action = googleAction else { return false }
                if case .array(let actions) = model.googleConnection["start_actions"] { return actions.map(\.text).contains(action) }
                return model.googleConnection["configured"].flag
            }
        }
    }

    /// Apps already linked before this page, shown as chips at the top.
    private var linked: [(String, String?)] {
        guard let model else { return [] }
        var names: [(String, String?)] = []
        if model.githubConnector["status"].text == "connected" { names.append(("GitHub", nil)) }
        if model.dropboxConnection["readable"].flag { names.append(("Dropbox", nil)) }
        if model.googleConnection["youtube_readable"].flag { names.append(("YouTube", nil)) }
        return names
    }

    private var nextApp: App? { App.allCases.first { $0.offered(model) && !$0.connected(model) } }

    var body: some View {
        GeometryReader { geometry in
            let pad = geometry.size.width >= 600
            VStack(spacing: 0) {
                ScrollView {
                    VStack(spacing: 0) {
                        OnboardingHeading(title: AuthCopy.text("Your connectors come with you", language: language),
                                  subtitle: AuthCopy.text("GuDuu knows what you are working on from the start. The more you connect, the more GuDuu can do.", language: language),
                                  k: OnboardingMetrics.scale(geometry.size))
                        if !linked.isEmpty {
                            Text(AuthCopy.text("Already connected in GuDuu", language: language))
                                .font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary).padding(.top, 24)
                            HStack(spacing: 8) {
                                ForEach(linked, id: \.0) { name, _ in
                                    HStack(spacing: 6) {
                                        Text(name).font(.system(size: 15))
                                        Image(systemName: "checkmark").font(.system(size: 12, weight: .bold))
                                            .foregroundStyle(Color(red: 0.18, green: 0.52, blue: 0.30))
                                    }.padding(.horizontal, 14).frame(height: 36)
                                        .background(TerminalTheme.panel, in: Capsule())
                                        .overlay(Capsule().stroke(TerminalTheme.border, lineWidth: 1))
                                }
                            }.padding(.top, 10)
                        }
                        Text(AuthCopy.text("Connect more apps", language: language))
                            .font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary).padding(.top, pad ? 24 : 18).padding(.bottom, 10)
                        VStack(spacing: pad ? 10 : 8) {
                            ForEach(Array(App.allCases.enumerated()), id: \.element) { index, app in
                                row(app, pad: pad).opacity(shown > index ? 1 : 0).offset(y: shown > index ? 0 : 12)
                            }
                        }.frame(maxWidth: 520).padding(.horizontal, 20)
                        if failed {
                            Text(AuthCopy.text("Authorization was not completed. Try again.", language: language))
                                .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).padding(.top, 10)
                        }
                        Button { catalog = true } label: {
                            Text(AuthCopy.text("See the full list", language: language)).font(.system(size: 15)).underline()
                                .foregroundStyle(TerminalTheme.secondary)
                        }.buttonStyle(.plain).padding(.top, 14)
                    }.frame(maxWidth: .infinity)
                }.scrollIndicators(.hidden)
                VStack(spacing: 10) {
                    Text(AuthCopy.text("GuDuu reads from connected apps for you. Changes still ask for your approval.", language: language))
                        .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).multilineTextAlignment(.center)
                        .padding(.horizontal, 12)
                    Button {
                        if let app = nextApp { connect(app) } else { advance() }
                    } label: {
                        HStack(spacing: 10) {
                            if let app = nextApp { OnboardingAppMark(app: app, size: 22) }
                            Text(nextApp.map { String(format: AuthCopy.text("Connect %@", language: language), AuthCopy.text($0.title, language: language)) }
                                 ?? AuthCopy.text("Next", language: language))
                        }.font(.system(size: 17, weight: .medium))
                            .frame(maxWidth: 520, minHeight: 44)
                            .foregroundStyle(TerminalTheme.buttonInk)
                            .background(busy == nil ? TerminalTheme.button : TerminalTheme.button.opacity(0.45), in: Capsule())
                    }.buttonStyle(.plain).disabled(busy != nil)
                        .accessibilityIdentifier("onboarding.connectors.primary")
                    OnboardingSecondaryButton(title: AuthCopy.text("Not now", language: language), action: advance)
                        .disabled(busy != nil).opacity(busy == nil ? 1 : 0.5)
                        .accessibilityIdentifier("onboarding.connectors.skip")
                }.padding(.horizontal, 29).padding(.top, 8)
            }
        }
        .task { await play() }
        .task {
            guard let model else { return }
            async let google: Void = model.refreshGoogleConnection()
            async let slack: Void = model.refreshSlackConnection()
            async let notion: Void = model.refreshNotionConnection()
            async let dropbox: Void = model.refreshDropboxConnection()
            _ = await (google, slack, notion, dropbox)
        }
        .sheet(isPresented: $catalog) { HomeSettingsView(model: model, initialPage: "Connectors") }
    }

    private func row(_ app: App, pad: Bool) -> some View {
        let connected = app.connected(model)
        let offered = app.offered(model)
        return Button { connect(app) } label: {
            HStack(spacing: 16) {
                OnboardingAppMark(app: app, size: pad ? 26 : 22)
                    .frame(width: pad ? 46 : 40, height: pad ? 46 : 40)
                    .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(TerminalTheme.border, lineWidth: 1))
                VStack(alignment: .leading, spacing: 2) {
                    Text(AuthCopy.text(app.title, language: language)).font(.system(size: 17, weight: .medium))
                    if let subtitle = app.subtitle {
                        Text(AuthCopy.text(subtitle, language: language)).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary)
                    }
                }
                Spacer()
                Group {
                    if busy == app { ProgressView() }
                    else if connected {
                        Image(systemName: "checkmark").font(.system(size: 17, weight: .bold))
                            .foregroundStyle(Color(red: 0.18, green: 0.52, blue: 0.30)).transition(.scale.combined(with: .opacity))
                    } else { Image(systemName: "plus").font(.system(size: 20, weight: .light)) }
                }.frame(width: 28)
            }
            .padding(.horizontal, 12).frame(minHeight: pad ? 68 : 58)
            .background(TerminalTheme.panel, in: Capsule())
            .overlay(Capsule().stroke(TerminalTheme.border, lineWidth: 1))
            .opacity(offered || connected ? 1 : 0.5)
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .disabled(connected || !offered || busy != nil)
        .animation(.spring(response: 0.4, dampingFraction: 0.75), value: connected)
        .accessibilityIdentifier("onboarding.connectors.\(app.rawValue)")
    }

    private func connect(_ app: App) {
        guard let model, busy == nil, app.offered(model), !app.connected(model) else { return }
        busy = app; failed = false
        Task {
            defer { busy = nil }
            switch app {
            case .slack:
                await model.connectSlack()
                failed = model.slackError != nil
            case .notion:
                await model.connectNotion()
                failed = model.notionError != nil
            default:
                guard let action = app.googleAction else { return }
                do { try await model.authorizeGoogleService(action: action) }
                catch AuthFailure.cancelled {}
                catch { failed = true }
                await model.refreshGoogleConnection()
            }
        }
    }

    private func play() async {
        let count = App.allCases.count
        if reduceMotion { shown = count; return }
        shown = 0
        try? await Task.sleep(for: .milliseconds(300))
        for step in 1...count {
            withAnimation(.spring(response: 0.45, dampingFraction: 0.8)) { shown = step }
            try? await Task.sleep(for: .milliseconds(160))
        }
    }
}

/// An app's mark: Google's own artwork where we have it, otherwise a system symbol.
struct OnboardingAppMark: View {
    let app: OnboardingConnectorsPage.App
    let size: CGFloat
    var body: some View {
        if let artwork = app.artwork {
            Image(artwork).resizable().scaledToFit().frame(width: size, height: size)
        } else {
            Image(systemName: app.symbol).font(.system(size: size * 0.9))
                .foregroundStyle(app == .slack ? Color(red: 0.29, green: 0.08, blue: 0.29) : TerminalTheme.ink)
        }
    }
}

struct OnboardingSecondaryButton: View {
    let title: String
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Text(title).font(.system(size: 17, weight: .regular))
                .frame(maxWidth: 520, minHeight: 44).foregroundStyle(TerminalTheme.ink)
                .overlay(Capsule().stroke(TerminalTheme.border, lineWidth: 1))
                .contentShape(Capsule())
        }.buttonStyle(.plain)
    }
}

/// Page 4: the feed keeps you ahead. Notifications drop into a phone one after another, newest
/// on top, each showing something GuDuu noticed. "Turn on notifications" asks iOS for permission.
struct OnboardingFeedPage: View {
    let language: String
    var advance: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var shown = 0
    @State private var asking = false

    private let alerts = [
        "The school form is due today. I filled in everything I could.",
        "Your 3 PM meeting moved to 4 PM. I updated your calendar.",
        "3 new posts on topics you follow. I picked the one worth reading.",
        "You promised a client a reply by Friday. Want me to draft it?",
    ]

    var body: some View {
        GeometryReader { geometry in
            let pad = geometry.size.width >= 600
            let phoneWidth = min(pad ? 400 : 320, geometry.size.width - 80)
            VStack(spacing: 0) {
                OnboardingHeading(title: AuthCopy.text("Stay a step ahead", language: language),
                                  subtitle: AuthCopy.text("Get a heads-up when plans change, a deadline is near, or GuDuu spots something you might miss.", language: language),
                                  k: OnboardingMetrics.scale(geometry.size))
                Spacer(minLength: 20)
                phone(width: phoneWidth)
                Spacer(minLength: 20)
                VStack(spacing: 10) {
                    Button {
                        asking = true
                        Task {
                            await PhoneNotifications.shared.enable()
                            asking = false
                            advance()
                        }
                    } label: {
                        Text(AuthCopy.text("Turn on notifications", language: language)).font(.system(size: 17, weight: .medium))
                            .frame(maxWidth: 520, minHeight: 44)
                            .foregroundStyle(TerminalTheme.buttonInk)
                            .background(asking ? TerminalTheme.button.opacity(0.45) : TerminalTheme.button, in: Capsule())
                    }.buttonStyle(.plain).disabled(asking)
                        .accessibilityIdentifier("onboarding.feed.notifications")
                    OnboardingSecondaryButton(title: AuthCopy.text("Not now", language: language), action: advance)
                        .disabled(asking)
                        .accessibilityIdentifier("onboarding.feed.skip")
                }.padding(.horizontal, 29)
            }.frame(maxWidth: .infinity)
        }
        .task { await play() }
    }

    /// The top of a phone: placeholder rows, with the arriving notifications stacked above them.
    private func phone(width: CGFloat) -> some View {
        ZStack(alignment: .top) {
            UnevenRoundedRectangle(topLeadingRadius: 0, bottomLeadingRadius: 44, bottomTrailingRadius: 44, topTrailingRadius: 0, style: .continuous)
                .fill(TerminalTheme.ink.opacity(0.06))
                .overlay(UnevenRoundedRectangle(topLeadingRadius: 0, bottomLeadingRadius: 44, bottomTrailingRadius: 44, topTrailingRadius: 0, style: .continuous)
                    .stroke(TerminalTheme.border, lineWidth: 1.5))
                .mask(LinearGradient(colors: [.clear, .black, .black], startPoint: .top, endPoint: .init(x: 0.5, y: 0.12)))
            VStack(spacing: 10) {
                ForEach(0..<4, id: \.self) { _ in placeholder }
            }.padding(.horizontal, 22).padding(.top, 70).opacity(shown == 0 ? 1 : 0.6)
            VStack(spacing: 8) {
                ForEach(Array(alerts.prefix(shown).enumerated().reversed()), id: \.offset) { index, text in
                    banner(text, newest: index == shown - 1)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }.frame(width: width + 36).padding(.top, 8)
        }
        .frame(width: width, height: width * 1.0)
    }

    private var placeholder: some View {
        HStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 10).fill(TerminalTheme.ink.opacity(0.07)).frame(width: 40, height: 40)
            VStack(alignment: .leading, spacing: 8) {
                Capsule().fill(TerminalTheme.ink.opacity(0.08)).frame(width: 90, height: 8)
                Capsule().fill(TerminalTheme.ink.opacity(0.08)).frame(width: 180, height: 8)
            }
            Spacer(minLength: 0)
        }.padding(12)
            .background(TerminalTheme.panel.opacity(0.7), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func banner(_ key: String, newest: Bool) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image("AppCoin").resizable().scaledToFit().frame(width: 40, height: 40)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.black.opacity(0.1), lineWidth: 0.5))
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("GuDuu").font(.system(size: 15, weight: .semibold))
                    Spacer()
                    if newest { Text(AuthCopy.text("Now", language: language)).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary) }
                }
                Text(AuthCopy.text(key, language: language)).font(.system(size: 15))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .shadow(color: .black.opacity(0.10), radius: 14, y: 4)
    }

    private func play() async {
        if reduceMotion { shown = alerts.count; return }
        shown = 0
        try? await Task.sleep(for: .milliseconds(500))
        for step in 1...alerts.count {
            withAnimation(.spring(response: 0.5, dampingFraction: 0.78)) { shown = step }
            try? await Task.sleep(for: .milliseconds(1400))
        }
    }
}

/// The closing moment: a check is drawn in a blue circle, then the app opens.
struct OnboardingDoneView: View {
    var finish: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var grow = false
    @State private var stroke: CGFloat = 0

    var body: some View {
        ZStack {
            Circle().fill(OnboardingClock.hand).frame(width: 84, height: 84)
                .scaleEffect(grow ? 1 : 0.4).opacity(grow ? 1 : 0)
            OnboardingCheck().trim(from: 0, to: stroke)
                .stroke(.white, style: StrokeStyle(lineWidth: 8, lineCap: .round, lineJoin: .round))
                .frame(width: 46, height: 36)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement().accessibilityLabel(AuthCopy.text("Connected", language: AuthCopy.language))
        .task {
            if reduceMotion { grow = true; stroke = 1 } else {
                withAnimation(.spring(response: 0.45, dampingFraction: 0.6)) { grow = true }
                try? await Task.sleep(for: .milliseconds(200))
                withAnimation(.easeOut(duration: 0.35)) { stroke = 1 }
            }
            try? await Task.sleep(for: .milliseconds(1300))
            finish()
        }
    }
}

struct OnboardingCheck: Shape {
    func path(in rect: CGRect) -> Path {
        Path { p in
            p.move(to: CGPoint(x: rect.minX, y: rect.midY + rect.height * 0.05))
            p.addLine(to: CGPoint(x: rect.minX + rect.width * 0.36, y: rect.maxY))
            p.addLine(to: CGPoint(x: rect.maxX, y: rect.minY))
        }
    }
}

/// Page 5: ideas become goals. Ideas float in; one is picked and becomes a goal whose ordered
/// steps get checked off one by one, ending with the daily review note.
struct OnboardingGoalsPage: View {
    let language: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// 1–3 ideas shown, 4 idea picked and goal shown, 5–7 steps done, 8 daily review note.
    @State private var phase = 0

    private let ideas = ["Learn pour-over coffee", "Tidy the quarterly report", "Plan the Japan trip"]
    private let steps = ["Book flights", "Book hotels", "Plan the daily route", "Exchange yen"]

    var body: some View {
        GeometryReader { geometry in
            let pad = geometry.size.width >= 600
            VStack(spacing: 0) {
                OnboardingHeading(title: AuthCopy.text("Turn ideas into goals", language: language),
                                  subtitle: AuthCopy.text("Jot down ideas as you chat. For the ones you want to do, Main AI makes ordered steps and helps you finish them.", language: language),
                                  k: OnboardingMetrics.scale(geometry.size))
                Spacer(minLength: 16)
                VStack(spacing: 18) {
                    ideaCloud
                    Image(systemName: "arrow.down").font(.system(size: 18, weight: .semibold))
                        .foregroundStyle(TerminalTheme.secondary).opacity(phase >= 4 ? 1 : 0)
                    goalCard.opacity(phase >= 4 ? 1 : 0).offset(y: phase >= 4 ? 0 : 16)
                }.frame(maxWidth: 440).padding(.horizontal, 29)
                Spacer(minLength: 16)
            }.frame(maxWidth: .infinity)
        }
        .task { await play() }
    }

    private var ideaCloud: some View {
        VStack(spacing: 10) {
            Label(AuthCopy.text("Ideas", language: language), systemImage: "lightbulb")
                .font(.system(size: 14, weight: .medium)).foregroundStyle(TerminalTheme.secondary)
            HStack(spacing: 8) { chip(0); chip(1) }
            chip(2)
        }
    }

    private func chip(_ index: Int) -> some View {
        let picked = index == 2 && phase >= 4
        return Text(AuthCopy.text(ideas[index], language: language)).font(.system(size: 15, weight: picked ? .semibold : .regular))
            .lineLimit(1).minimumScaleFactor(0.8)
            .padding(.horizontal, 14).frame(height: 38)
            .foregroundStyle(picked ? Color.white : TerminalTheme.ink)
            .background(picked ? OnboardingClock.hand : TerminalTheme.panel, in: Capsule())
            .overlay(Capsule().stroke(picked ? .clear : TerminalTheme.border, lineWidth: 1))
            .scaleEffect(picked ? 1.05 : 1)
            .opacity(phase > index ? (phase >= 4 && !picked ? 0.45 : 1) : 0)
            .offset(y: phase > index ? 0 : -10)
    }

    private var goalCard: some View {
        let done = max(0, min(steps.count - 1, phase - 4))
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(AuthCopy.text("Goal", language: language), systemImage: "target")
                    .font(.system(size: 13, weight: .semibold)).foregroundStyle(OnboardingClock.hand)
                Spacer()
                Text("\(done)/\(steps.count)").font(.system(size: 13, weight: .medium).monospacedDigit())
                    .foregroundStyle(TerminalTheme.secondary).contentTransition(.numericText())
            }
            Text(AuthCopy.text("Plan the Japan trip", language: language)).font(.system(size: 19, weight: .semibold))
            GeometryReader { bar in
                ZStack(alignment: .leading) {
                    Capsule().fill(TerminalTheme.border)
                    Capsule().fill(OnboardingClock.hand).frame(width: bar.size.width * CGFloat(done) / CGFloat(steps.count))
                }
            }.frame(height: 6)
            VStack(alignment: .leading, spacing: 9) {
                ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
                    HStack(spacing: 10) {
                        ZStack {
                            Circle().stroke(TerminalTheme.border, lineWidth: 1.5).frame(width: 20, height: 20)
                            if index < done {
                                Circle().fill(Color(red: 0.18, green: 0.52, blue: 0.30)).frame(width: 20, height: 20)
                                Image(systemName: "checkmark").font(.system(size: 10, weight: .bold)).foregroundStyle(.white)
                            }
                        }.transition(.scale)
                        Text("\(index + 1). " + AuthCopy.text(step, language: language)).font(.system(size: 15))
                            .foregroundStyle(index < done ? TerminalTheme.secondary : TerminalTheme.ink)
                            .strikethrough(index < done, color: TerminalTheme.secondary)
                    }
                }
            }
            Label(AuthCopy.text("Daily review: one step left. I'll remind you tomorrow to exchange yen.", language: language), systemImage: "sun.max")
                .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                .opacity(phase >= 8 ? 1 : 0).offset(y: phase >= 8 ? 0 : 6)
        }
        .padding(18)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).stroke(TerminalTheme.border, lineWidth: 1))
    }

    private func play() async {
        // Three steps get done, so the daily review has one left to remind about.
        if reduceMotion { phase = 8; return }
        phase = 0
        try? await Task.sleep(for: .milliseconds(300))
        for step in 1...8 {
            withAnimation(.spring(response: 0.45, dampingFraction: 0.8)) { phase = step }
            try? await Task.sleep(for: .milliseconds(step < 4 ? 350 : 750))
        }
    }
}

/// Page 6: petal shortcuts, in two steps. First practise: long-press an empty spot to bring up
/// the real seven-petal menu, slide onto a petal and let go. Then see that petals can be
/// customised by dragging a shortcut onto one; "Customise petals" opens the real editor.
struct OnboardingPetalPage: View {
    let language: String
    var model: HomeModel?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage(QuickMenuLayout.storageKey) private var legacyLayout = ""
    @AppStorage("guduu.quickMenu.accounts.v2") private var accountLayouts = ""
    @State private var step = 0
    @State private var open = false
    @State private var closing = false
    @State private var hovered: Int?
    @State private var picked: String?
    @State private var pulse = false
    @State private var editing = false
    /// Customise demo: 0 shortcut waiting, 1 dragged onto the petal, 2 dropped and saved.
    @State private var demo = 0
    private let size: CGFloat = 300
    private var center: CGPoint { CGPoint(x: size / 2, y: size / 2) }
    /// The account's own petals, exactly what the long-press opens in the app.
    private var titles: [String] {
        QuickMenuLayout.decode(QuickMenuLayout.scoped(accountLayouts, scope: model?.commandPreferenceKey, fallback: legacyLayout))
    }
    private var demoSlot: Int { titles.firstIndex(of: "") ?? 6 }
    private let demoAction = "Schedules"

    var body: some View {
        GeometryReader { geometry in
            let k = OnboardingMetrics.scale(geometry.size)
            VStack(spacing: 0) {
                OnboardingHeading(title: AuthCopy.text("Petal shortcuts", language: language),
                                  subtitle: AuthCopy.text("Long-press any empty space to bring up your petals, then slide to where you want to go. You choose what each petal opens.", language: language),
                                  k: k)
                steps.padding(.top, 20 * k)
                Spacer(minLength: 8)
                Group {
                    if step == 0 { practice } else { customise }
                }.frame(width: size, height: size).scaleEffect(k).frame(width: size * k, height: size * k)
                Text(caption).font(.system(size: 15 * k)).foregroundStyle(TerminalTheme.secondary)
                    .multilineTextAlignment(.center).frame(minHeight: 44 * k).padding(.horizontal, 24)
                    .padding(.top, step == 1 ? 22 * k : 0)
                if step == 1 {
                    Button { editing = true } label: {
                        Label(AuthCopy.text("Customise petals", language: language), systemImage: "slider.horizontal.3")
                            .font(.system(size: 15 * k, weight: .medium)).padding(.horizontal, 16).frame(height: 36 * k)
                            .overlay(Capsule().stroke(TerminalTheme.border, lineWidth: 1))
                    }.buttonStyle(.plain).accessibilityIdentifier("onboarding.petal.customise")
                }
                Spacer(minLength: 8)
            }.frame(maxWidth: .infinity)
        }
        .sheet(isPresented: $editing) { HomeSettingsView(model: model, initialPage: "Petal shortcuts") }
        .onAppear { if !reduceMotion { withAnimation(.easeOut(duration: 1.4).repeatForever(autoreverses: false)) { pulse = true } } }
        .task(id: step) { if step == 1 { await playDemo() } }
    }

    /// "1 Long-press  2 Customise": tap either to see it.
    private var steps: some View {
        HStack(spacing: 8) {
            stepChip(0, "Long-press to open")
            stepChip(1, "Customise")
        }
    }

    private func stepChip(_ index: Int, _ key: String) -> some View {
        Button { withAnimation(.easeInOut(duration: 0.25)) { step = index } } label: {
            HStack(spacing: 6) {
                Text("\(index + 1)").font(.system(size: 12, weight: .bold))
                    .frame(width: 18, height: 18)
                    .background(step == index ? TerminalTheme.buttonInk : TerminalTheme.ink.opacity(0.1), in: Circle())
                    .foregroundStyle(step == index ? TerminalTheme.button : TerminalTheme.secondary)
                Text(AuthCopy.text(key, language: language)).font(.system(size: 14, weight: .medium))
            }.padding(.leading, 6).padding(.trailing, 12).frame(height: 30)
                .foregroundStyle(step == index ? TerminalTheme.buttonInk : TerminalTheme.ink)
                .background(step == index ? TerminalTheme.button : TerminalTheme.panel, in: Capsule())
                .overlay(Capsule().stroke(TerminalTheme.border, lineWidth: step == index ? 0 : 1))
        }.buttonStyle(.plain)
    }

    private var caption: String {
        if step == 1 { return AuthCopy.text("Drag a feature, channel, chat or setting onto a petal to put it there.", language: language) }
        if let picked {
            return String(format: AuthCopy.text("Opened %@. Nicely done!", language: language), QuickMenuLayout.title(picked, language: language))
        }
        return AuthCopy.text("Long-press here to try", language: language)
    }

    private var practice: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 28, style: .continuous).fill(TerminalTheme.ink.opacity(0.035))
                .overlay(RoundedRectangle(cornerRadius: 28, style: .continuous)
                    .stroke(TerminalTheme.border, style: StrokeStyle(lineWidth: 1, dash: [5, 5])))
            if open {
                SevenPetalMenu(language: language, titles: titles, center: center, closing: closing,
                               hovered: $hovered, close: close, select: { action in done(action) })
                    .frame(width: size, height: size)
            } else {
                ZStack {
                    Circle().stroke(OnboardingClock.hand.opacity(0.35), lineWidth: 2).frame(width: 70, height: 70)
                        .scaleEffect(pulse ? 1.35 : 0.9).opacity(pulse ? 0 : 1)
                    Circle().fill(OnboardingClock.hand.opacity(0.15)).frame(width: 56, height: 56)
                    Image(systemName: picked == nil ? "hand.point.up.left.fill" : "checkmark")
                        .font(.system(size: 24, weight: .semibold)).foregroundStyle(OnboardingClock.hand)
                }
            }
        }
        .contentShape(Rectangle())
        .gesture(LongPressGesture(minimumDuration: 0.35).sequenced(before: DragGesture(minimumDistance: 0))
            .onChanged { value in
                if case .second(true, let drag) = value {
                    if !open { openMenu() }
                    if let drag { hovered = QuickMenuSelection.index(point: drag.location, center: center, titles: titles) }
                }
            }
            .onEnded { value in
                if case .second(true, let drag) = value, let drag,
                   let index = QuickMenuSelection.index(point: drag.location, center: center, titles: titles) {
                    close(); done(titles[index])
                }
            })
        .accessibilityElement(children: .contain)
        .accessibilityAction(named: Text(AuthCopy.text("Long-press to open", language: language))) { openMenu() }
    }

    /// The editor demo, as in the real petal editor: a finger presses "Schedules" in the shortcut
    /// row, lifts it, carries it onto the empty petal (which lights up), and lets go. The petal
    /// becomes that shortcut and the centre confirms it, then the demo repeats.
    /// Phases: 0 resting, 1 pressed and lifted, 2 over the empty petal, 3 dropped.
    private var customise: some View {
        let slot = demoSlot
        let angle = Double(slot) * 2 * .pi / 7 - .pi / 2
        // The wheel is drawn at 80% and lifted, leaving room below for the shortcut row.
        let target = CGPoint(x: 150 + cos(angle) * 85, y: 128 + sin(angle) * 85)
        let home = CGPoint(x: 150, y: 282)
        let carried = demo == 1 || demo == 2
        let spot = demo == 2 ? target : home
        var shownTitles = titles
        if demo == 3 { shownTitles[slot] = demoAction }
        return ZStack {
            ZStack {
                ForEach(0..<7) { index in
                    FileePetal(index: index, icon: QuickMenuLayout.icon(shownTitles[index]),
                               title: shownTitles[index].isEmpty ? AuthCopy.interface("array.PetalMenuViews.Empty", language: language)
                                                                 : QuickMenuLayout.title(shownTitles[index], language: language),
                               open: 1, selected: demo == 2 && index == slot,
                               surface: TerminalTheme.panel, ink: TerminalTheme.ink, reduceMotion: reduceMotion)
                        .scaleEffect(demo == 3 && index == slot ? 1.06 : 1)
                }
                VStack(spacing: 4) {
                    if demo == 3 {
                        Image(systemName: "checkmark.circle.fill").font(.system(size: 22))
                            .foregroundStyle(OnboardingClock.hand).transition(.scale.combined(with: .opacity))
                        Text(AuthCopy.text("Added as a shortcut", language: language))
                            .font(.system(size: 12, weight: .medium)).multilineTextAlignment(.center)
                    } else {
                        Text("GuDuu").font(.system(size: 16, weight: .semibold))
                    }
                }.frame(width: 114, height: 114)
                    .background(TerminalTheme.panel, in: Circle()).overlay(Circle().stroke(TerminalTheme.border, lineWidth: 1))
            }.frame(width: size, height: size).scaleEffect(0.8).offset(y: -22)
            // The shortcut row, as in the editor. The middle slot is where "Schedules" lives.
            HStack(spacing: 10) {
                shortcutChip("History").opacity(0.55)
                shortcutChip(demoAction).opacity(demo == 0 ? 1 : 0)
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(TerminalTheme.border, style: StrokeStyle(lineWidth: 1, dash: [4, 4])).opacity(demo == 0 ? 0 : 1))
                shortcutChip("Appearance").opacity(0.55)
            }.position(home)
            // The shortcut being carried, with the finger holding it.
            shortcutChip(demoAction)
                .scaleEffect(carried ? 1.1 : 1)
                .shadow(color: .black.opacity(carried ? 0.22 : 0), radius: 10, y: 5)
                .overlay(alignment: .bottomTrailing) {
                    Image(systemName: "hand.point.up.left.fill").font(.system(size: 26))
                        .foregroundStyle(TerminalTheme.ink.opacity(0.85))
                        .offset(x: 14, y: 22).scaleEffect(carried ? 0.9 : 1)
                }
                .position(spot)
                .opacity(demo == 0 || demo == 3 ? 0 : 1)
        }.frame(width: size, height: size).accessibilityHidden(true)
    }

    private func shortcutChip(_ action: String) -> some View {
        Label(QuickMenuLayout.title(action, language: language), systemImage: QuickMenuLayout.icon(action))
            .font(.system(size: 13, weight: .medium)).lineLimit(1).padding(.horizontal, 10).frame(height: 34)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(TerminalTheme.border, lineWidth: 1))
            .fixedSize()
    }

    private func playDemo() async {
        if reduceMotion { demo = 3; return }
        while !Task.isCancelled {
            withAnimation(.easeOut(duration: 0.25)) { demo = 0 }
            try? await Task.sleep(for: .milliseconds(900))
            withAnimation(.spring(response: 0.25, dampingFraction: 0.7)) { demo = 1 }
            try? await Task.sleep(for: .milliseconds(450))
            withAnimation(.easeInOut(duration: 1.0)) { demo = 2 }
            try? await Task.sleep(for: .milliseconds(1400))
            withAnimation(.spring(response: 0.35, dampingFraction: 0.65)) { demo = 3 }
            do { try await Task.sleep(for: .milliseconds(2200)) } catch { return }
        }
    }

    private func done(_ action: String) {
        guard !action.isEmpty else { return }
        withAnimation(.spring(response: 0.4, dampingFraction: 0.7)) { picked = action }
        Task {
            try? await Task.sleep(for: .milliseconds(1400))
            withAnimation(.easeInOut(duration: 0.3)) { step = 1 }
        }
    }

    private func openMenu() {
        hovered = nil; closing = false
        withAnimation(nil) { open = true }
    }

    private func close() {
        closing = true
        Task {
            try? await Task.sleep(for: .milliseconds(160))
            open = false; closing = false; hovered = nil
        }
    }
}
