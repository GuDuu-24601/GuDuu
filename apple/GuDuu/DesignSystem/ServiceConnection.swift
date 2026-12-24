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
                GuDuuMark(signal: phase == .connected ? nil : color)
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


/// What the avatar can react to. Reactions come from a change seen while this
/// conversation is open, never from history loading.
struct CompanionActivity: Equatable {
    var scope = ""
    var pending: Set<String> = []
    var succeeded: Set<String> = []
    var failed: Set<String> = []
    /// Replies that ask the owner to confirm an action.
    var asking: Set<String> = []
    var openGoals: Set<UUID> = []
    var finishedGoals: Set<UUID> = []
    var ideas: Set<UUID> = []

    func reaction(after old: Self) -> GuDuuExpression? {
        if !old.openGoals.isDisjoint(with: finishedGoals) { return .celebrating }
        if scope == old.scope {
            if !old.pending.isDisjoint(with: failed) { return .sorry }
            if !old.pending.isDisjoint(with: asking) { return .asking }
            if !old.pending.isDisjoint(with: succeeded) { return .happy }
        }
        // A list that was empty is still loading; one new entry is a new idea.
        if !old.ideas.isEmpty, old.ideas.isSubset(of: ideas), ideas.count == old.ideas.count + 1 { return .idea }
        return nil
    }
}

/// The AI's avatar: the GuDuu face on white, whose expression follows what the AI is doing.
struct GuDuuCompanion: View {
    var heartbeatState: String = ""
    var thinking = false
    var working = false
    var activity = CompanionActivity()
    var stageWidth: CGFloat = 220
    var size: CGFloat = 72
    var onOpen: (() -> Void)? = nil
    @Environment(\.serviceConnection) private var connection
    @Environment(\.retryServiceConnection) private var retry
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var showStatus = false
    @State private var cycleStarted = Date()
    @State private var reaction: GuDuuExpression?
    private var phase: ServiceConnection.Phase { connection?.phase ?? .unchecked }
    private var status: String {
        if phase == .offline { return "offline / reconnect" }
        if phase == .checking { return "connecting" }
        if phase != .connected { return "not checked" }
        if working { return "working" }
        return thinking ? "thinking" : "connected"
    }
    static func expression(phase: ServiceConnection.Phase, working: Bool, thinking: Bool, reaction: GuDuuExpression?) -> GuDuuExpression {
        guard phase == .connected else { return .sleeping }
        if let reaction { return reaction }
        return working ? .working : thinking ? .thinking : .listening
    }
    private var ringColor: Color {
        phase == .connected ? TerminalTheme.accent : phase == .offline ? TerminalTheme.error : TerminalTheme.ink.opacity(0.35)
    }
    private var heartbeatAnimating: Bool {
        ["scheduled", "checking"].contains(heartbeatState) && !reduceMotion && scenePhase == .active && phase == .connected
    }
    var body: some View {
        Button { if let onOpen { onOpen() } else { showStatus = true } } label: {
            ZStack {
                GuDuuFaceView(expression: Self.expression(phase: phase, working: working, thinking: thinking, reaction: reaction),
                              muted: phase == .offline)
                if heartbeatState.isEmpty {
                    Circle().strokeBorder(ringColor, style: StrokeStyle(lineWidth: 2, dash: phase == .checking || phase == .unchecked ? [3, 3] : []))
                        .frame(width: 72, height: 72)
                } else {
                    TimelineView(.animation(minimumInterval: 1.0 / 30, paused: !heartbeatAnimating)) { context in
                        heartbeatRing(time: context.date.timeIntervalSince(cycleStarted))
                    }
                }
            }.frame(width: stageWidth, height: 86)
                .scaleEffect(size / 72)
                .frame(width: stageWidth * size / 72, height: size + 14)
                .contentShape(CompanionTouchArea(diameter: size + 8))
        }.buttonStyle(.plain)
        .simultaneousGesture(LongPressGesture(minimumDuration: 0.5).onEnded { _ in showStatus = true })
        .onChange(of: scenePhase) { _, _ in cycleStarted = Date() }
        .onChange(of: activity) { old, new in if let next = new.reaction(after: old) { reaction = next } }
        .task(id: reaction) {
            guard let reaction else { return }
            try? await Task.sleep(for: .seconds(reaction.reactionSeconds))
            if !Task.isCancelled { self.reaction = nil }
        }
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

    /// Visual cadence only: the server still checks tasks every 30 minutes.
    private func heartbeatRing(time: Double) -> some View {
        let animating = heartbeatAnimating
        let cycle = time.truncatingRemainder(dividingBy: 4.5) / 4.5
        let pulse = animating ? exp(-pow((cycle - 0.38) / 0.13, 2)) + 0.65 * exp(-pow((cycle - 0.65) / 0.09, 2)) : 0
        let subdued = ["unavailable", "disabled"].contains(heartbeatState)
        return Circle()
            .strokeBorder(ringColor.opacity(subdued ? 0.25 : animating ? 0.22 + 0.53 * pulse : 0.55),
                          style: StrokeStyle(lineWidth: 2.8, dash: phase == .checking || phase == .unchecked ? [3, 3] : []))
            .frame(width: 82, height: 82)
            .scaleEffect(animating ? 0.97 + 0.055 * pulse : 1)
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
