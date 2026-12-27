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
    var retryDelay: Duration = .seconds(2)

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
        // Validated GuDuu response, not a Wi-Fi/path-reachability guess. One slow or dropped answer is
        // common on a far-away server, so only a second failure in a row counts as offline.
        for remaining in (0..<2).reversed() {
            do {
                _ = try await api.metadata()
                guard !Task.isCancelled, attempt == revision else { return }
                phase = .connected
                return
            } catch {
                guard !Task.isCancelled, attempt == revision else { return }
                if remaining == 0 { phase = .offline } else { try? await Task.sleep(for: retryDelay) }
            }
        }
    }

    nonisolated static func isConnectionFailure(_ key: String?) -> Bool {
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
    var textSize: CGFloat = 12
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
                    .font(.system(size: phase == .connected ? textSize / 2 : textSize - 1))
                if !iconOnly {
                Text(status)
                if phase == .offline { Image(systemName: "arrow.clockwise").font(.system(size: 10)) }
                }
                if !compact && !iconOnly {
                    Spacer()
                    if connection?.preview == true || connection == nil { Text(AuthCopy.text("Preview", language: AuthCopy.language)).foregroundStyle(.secondary) }
                }
            }.font(.system(size: textSize)).foregroundStyle(color)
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


/// The signed-in app cannot reach its server. It keeps retrying; an own server can also be left.
struct ConnectionNotice: View {
    let server: String?
    let busy: Bool
    let onClose: () -> Void
    var onSwitch: (() -> Void)?
    let retry: () -> Void
    var body: some View {
        let language = AuthCopy.language
        GuDuuNotice(text: AuthCopy.interface("Trying again automatically. Some things may not load until then.", language: language),
                    title: AuthCopy.format("Can’t reach %@", language: language, server ?? "GuDuu"),
                    boxed: true, symbol: "wifi.exclamationmark", onClose: onClose) {
            Button(AuthCopy.interface("Try again", language: language), action: retry)
                .disabled(busy).accessibilityIdentifier("session.refresh.retry")
            if let onSwitch {
                Button(AuthCopy.interface("Sign out and switch server", language: language), action: onSwitch)
                    .accessibilityIdentifier("session.switchServer")
            }
        }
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

/// The AI's avatar: the GuDuu face, whose expression follows what the AI is doing.
struct GuDuuCompanion: View {
    var thinking = false
    var working = false
    var activity = CompanionActivity()
    var stageWidth: CGFloat = 220
    var size: CGFloat = 72
    var onOpen: (() -> Void)? = nil
    @Environment(\.serviceConnection) private var connection
    @Environment(\.retryServiceConnection) private var retry
    @State private var showStatus = false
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
        phase == .offline ? TerminalTheme.error : TerminalTheme.ink.opacity(0.35)
    }
    var body: some View {
        Button { if let onOpen { onOpen() } else { showStatus = true } } label: {
            ZStack {
                GuDuuFaceView(expression: Self.expression(phase: phase, working: working, thinking: thinking, reaction: reaction),
                              muted: phase == .offline)
                // A ring only when something needs attention; connected shows the face alone.
                if phase != .connected {
                    Circle().strokeBorder(ringColor, style: StrokeStyle(lineWidth: 2, dash: phase == .offline ? [] : [3, 3]))
                        .frame(width: 72, height: 72)
                }
            }.frame(width: stageWidth, height: 86)
                .scaleEffect(size / 72)
                .frame(width: stageWidth * size / 72, height: size + 14)
                .contentShape(CompanionTouchArea(diameter: size + 8))
        }.buttonStyle(.plain)
        .simultaneousGesture(LongPressGesture(minimumDuration: 0.5).onEnded { _ in showStatus = true })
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
}

/// The full-width visual stage must not swallow taps on the header's side controls.
private struct CompanionTouchArea: Shape {
    var diameter: CGFloat
    func path(in rect: CGRect) -> Path {
        Path(ellipseIn: CGRect(x: rect.midX - diameter / 2, y: rect.midY - diameter / 2,
                              width: diameter, height: diameter))
    }
}
