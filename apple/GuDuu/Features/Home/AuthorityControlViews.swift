// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct NativeAuthorityHubView: View {
    let model: HomeModel
    let language: String
    let onOpenDevices: () -> Void

    /// The node has no authority service: everything stays grey (refresh rechecks).
    private var serviceUnavailable: Bool { model.unavailableMainAIServices.contains("authority") }
    private var subtle: Color { TerminalTheme.ink.opacity(0.54) }
    private var border: Color { TerminalTheme.ink.opacity(0.13) }
    /// A grant (or brokered run) waiting for explicit confirmation; denial needs none.
    @State private var pendingDecision: (escalation: NodeJSON, decision: String)?
    @State private var revokingGrant: NodeJSON?

    private func decisionTitle(_ decision: String) -> String {
        switch decision {
        case "approve_channel": return AuthCopy.interface("Grant this capability to the whole channel?", language: language)
        case "dispatch_terminal": return AuthCopy.interface("Send this request to the Mac CLI?", language: language)
        case "broker_execute": return AuthCopy.interface("Let Main AI run this approved capability now?", language: language)
        default: return AuthCopy.interface("Approve this capability once?", language: language)
        }
    }
    private func decisionDetail(_ esc: NodeJSON) -> String {
        let place = esc["channel"].text.nonempty ?? esc["room_id"].text
        return [esc["capability"].text, esc["tier"].text, place, esc["reason"].text].filter { !$0.isEmpty }.joined(separator: "\n")
    }
    /// Brokered capabilities that need input this view cannot collect yet. Their run button stays
    /// grey with the reason instead of sending a request the node would refuse.
    static func brokerBlockedReason(_ capability: String) -> String? {
        switch capability {
        case "channel.cross_read": return "Cross-channel reads need a target channel, which can't be chosen here yet."
        default: return nil
        }
    }
    private func perform(_ esc: NodeJSON, decision: String) {
        let room = esc["room_id"].text, channel = esc["channel"].text.nonempty, id = esc["id"].text
        Task {
            if decision == "broker_execute" {
                await model.brokerExecuteEscalation(roomID: room, channel: channel, escalationID: id, capability: esc["capability"].text)
            } else {
                await model.resolveEscalation(roomID: room, channel: channel, escalationID: id, decision: decision)
                if decision == "dispatch_terminal" { onOpenDevices() }
            }
        }
    }

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(AuthCopy.interface("Main AI System Authority", language: language))
                        .font(.system(size: 16, weight: .semibold))
                    Text(AuthCopy.interface("Review cross-channel privilege escalations and Mac CLI development briefs.", language: language))
                    .font(.system(size: 12.5)).foregroundStyle(subtle)
                }
                Spacer(minLength: 8)
                Button {
                    Task { await model.loadAuthoritySystem(); await model.loadUISurface() }
                } label: {
                    TerminalControlIcon(symbol: "arrow.clockwise")
                        .background(TerminalTheme.panel, in: Circle())
                }
                .disabled(model.controlBusy)
            }

            if let error = model.controlError {
                Text(HomeCopy.text(error, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error)
            }
            if serviceUnavailable {
                Label(AuthCopy.interface("This feature isn't available on your node yet.", language: language), systemImage: "circle.slash")
                    .font(.footnote).foregroundStyle(subtle)
            }
            if let notice = model.controlNotice {
                Text(HomeCopy.text(notice, language: language)).font(.footnote).foregroundStyle(TerminalTheme.accent)
            }

            // Escalations list
            let escalations = model.authoritySystem["escalations"].items
            Text("// escalations (\(escalations.count))").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
            if escalations.isEmpty {
                Text(AuthCopy.interface("No channel escalation requests yet.", language: language))
                    .font(.system(size: 13)).foregroundStyle(subtle)
            } else {
                ForEach(Array(escalations.enumerated()), id: \.offset) { _, esc in
                    escalationCard(esc)
                }
            }

            // Active grants
            let grants = model.authoritySystem["granted"].items
            if !grants.isEmpty {
                Text("// active_grants (\(grants.count))").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                ForEach(Array(grants.enumerated()), id: \.offset) { _, grant in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(grant["capability"].text).font(.system(size: 13, weight: .semibold, design: .monospaced))
                            Text(grant["channel"].text.nonempty ?? grant["room_id"].text).font(.system(size: 11.5)).foregroundStyle(subtle)
                        }
                        Spacer()
                        Button { revokingGrant = grant } label: {
                            Text(AuthCopy.interface("Revoke", language: language))
                                .font(.system(size: 12, weight: .medium))
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(TerminalTheme.error.opacity(0.12), in: Capsule())
                                .foregroundStyle(TerminalTheme.error)
                        }
                        .disabled(model.controlBusy || serviceUnavailable)
                    }
                    .padding(12)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
                }
            }

            // iOS Main AI UI Self-Awareness Map (folded by default to keep screen calm)
            if case .object = model.uiSurface {
                GuDuuDisclosure(AuthCopy.interface("Main AI Interface Map", language: language)) {
                    surfaceMapCard.padding(.top, 8)
                }
                .font(.system(size: 13, weight: .semibold))
                .padding(12)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
            }
        }
        .task {
            await model.loadAuthoritySystem()
            await model.loadUISurface()
        }
        .guduuDialog(pendingDecision.map { decisionTitle($0.decision) } ?? "",
                            isPresented: Binding(get: { pendingDecision != nil }, set: { if !$0 { pendingDecision = nil } }),
                            titleVisibility: .visible) {
            if let pending = pendingDecision {
                Button(AuthCopy.interface("Confirm", language: language)) {
                    pendingDecision = nil
                    perform(pending.escalation, decision: pending.decision)
                }
            }
        } message: { Text(pendingDecision.map { decisionDetail($0.escalation) } ?? "") }
        .actionConfirmation(.revokeCapabilityGrant, language: language, item: $revokingGrant, busy: model.controlBusy) { grant in
            Task {
                await model.revokeCapabilityGrant(
                    roomID: grant["room_id"].text,
                    channel: grant["channel"].text.nonempty,
                    capability: grant["capability"].text
                )
            }
        }
    }

    @ViewBuilder
    private func escalationCard(_ esc: NodeJSON) -> some View {
        let state = esc["state"].text
        let tier = esc["tier"].text
        let isPending = state == "pending_main_ai" || state == "pending_human"
        let isL3 = tier == "L3" || esc["isolated_worktree"].flag
        let canBroker = !isL3 && (state == "approved_once" || state == "approved_channel" || (state == "pending_main_ai" && tier == "L1"))

        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(esc["capability"].text)
                    .font(.system(size: 13.5, weight: .semibold, design: .monospaced))
                Spacer()
                if esc["multi_member"].flag {
                    Text(AuthCopy.interface("Org", language: language))
                        .font(.system(size: 10, weight: .semibold))
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(TerminalTheme.accent.opacity(0.14), in: Capsule())
                }
                Text("\(tier) · \(state)")
                    .font(.system(size: 10.5, weight: .medium, design: .monospaced))
                    .padding(.horizontal, 7).padding(.vertical, 2)
                    .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
            }
            Text(esc["reason"].text).font(.system(size: 13))
            if let summary = esc["result_summary"].text.nonempty {
                Text(summary).font(.system(size: 12)).foregroundStyle(TerminalTheme.accent)
            }
            HStack(spacing: 8) {
                if isPending {
                    // Granting or running a capability always takes a second, explicit confirmation.
                    actionPill(AuthCopy.interface("Approve once", language: language), primary: true) { pendingDecision = (esc, "approve_once") }
                    if !isL3 {
                        actionPill(AuthCopy.interface("Grant channel", language: language)) { pendingDecision = (esc, "approve_channel") }
                    }
                    actionPill(AuthCopy.interface("Mac CLI", language: language)) { pendingDecision = (esc, "dispatch_terminal") }
                    actionPill(AuthCopy.interface("Deny", language: language)) { perform(esc, decision: "deny") }
                } else if esc["capability"].text == "channel.manage" {
                    // Rename/topic changes use their own two-step form below.
                } else if canBroker, Self.brokerBlockedReason(esc["capability"].text) == nil {
                    actionPill(AuthCopy.interface("Run via Main AI", language: language), primary: true) { pendingDecision = (esc, "broker_execute") }
                } else if canBroker {
                    actionPill(AuthCopy.interface("Run via Main AI", language: language)) {}.disabled(true)
                }
            }
            if canBroker, let reason = Self.brokerBlockedReason(esc["capability"].text) {
                Text(AuthCopy.interface(reason, language: language)).font(.system(size: 11.5)).foregroundStyle(subtle)
            }
            if esc["capability"].text == "channel.manage", !isPending,
               ["approved_once", "approved_channel", "uncertain", "executing"].contains(state) || model.brokerResultUnknown.contains(esc["id"].text) {
                ChannelManageBrokerForm(model: model, escalation: esc, language: language, disabled: serviceUnavailable)
                    .id(esc["id"].text)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
    }

    private var surfaceMapCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("// ios_surface_manifest").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
            Text(AuthCopy.interface("Mobile Main AI Interface Map", language: language))
                .font(.system(size: 14, weight: .semibold))
            let connected = Int(model.uiSurface["connectors"]["connected_count"].number)
            let total = Int(model.uiSurface["connectors"]["total"].number)
            let watched = Int(model.uiSurface["supervisor"]["watched_channels"].number)
            Text(AuthCopy.format("format.AuthorityControlViews.1", language: language, String(describing: model.uiSurface["navigation"].items.count), String(describing: connected), String(describing: total), String(describing: watched)))
            .font(.system(size: 12)).foregroundStyle(subtle)
            ForEach(Array(model.uiSurface["settings"].items.enumerated()), id: \.offset) { _, sec in
                Text("• \(sec["section"].text): \(sec["items"].items.map(\.text).joined(separator: " · "))")
                    .font(.system(size: 11.5)).foregroundStyle(subtle)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
    }

    private func actionPill(_ title: String, primary: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11.5, weight: .semibold))
                .padding(.horizontal, 10).padding(.vertical, 5)
                .background(primary ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.08), in: Capsule())
                .foregroundStyle(primary ? TerminalTheme.buttonInk : TerminalTheme.ink)
        }
        .disabled(model.controlBusy || serviceUnavailable)
    }
}

/// Brokered channel rename or topic change: the user enters the value, reviews the node's
/// current → proposed change, then confirms with the node's content-bound token.
struct ChannelManageBrokerForm: View {
    let model: HomeModel
    let escalation: NodeJSON
    let language: String
    let disabled: Bool
    @State private var operation = "set_name"
    @State private var value = ""
    @State private var proposal: NodeJSON = .null
    @State private var notice: String?
    private var id: String { escalation["id"].text }
    private var room: String { escalation["room_id"].text }
    private var channel: String? { escalation["channel"].text.nonempty }
    private var unknown: Bool { ["uncertain", "executing"].contains(escalation["state"].text) || model.brokerResultUnknown.contains(id) }
    private var trimmed: String { value.trimmingCharacters(in: .whitespacesAndNewlines) }
    private func fieldName(_ operation: String) -> String {
        operation == "set_topic" ? AuthCopy.interface("Topic", language: language) : AuthCopy.interface("Name", language: language)
    }
    private func pill(_ title: String, primary: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(.system(size: 11.5, weight: .semibold))
                .padding(.horizontal, 10).padding(.vertical, 5)
                .background(primary ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.08), in: Capsule())
                .foregroundStyle(primary ? TerminalTheme.buttonInk : TerminalTheme.ink)
        }.buttonStyle(.plain).disabled(model.controlBusy || disabled)
    }
    private func review(_ operation: String, _ value: String) async {
        proposal = await model.proposeChannelChange(roomID: room, channel: channel, escalationID: id, operation: operation, value: value) ?? .null
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if unknown {
                Label(AuthCopy.interface("Result unknown. The channel change will not be resent; check its result.", language: language), systemImage: "questionmark.circle")
                    .font(.system(size: 12)).foregroundStyle(TerminalTheme.ink.opacity(0.75))
                pill(AuthCopy.interface("Check result", language: language)) {
                    Task { await model.checkChannelChange(roomID: room, channel: channel, escalationID: id, state: escalation["state"].text) }
                }
            } else if proposal["status"].text == "awaiting_confirmation" {
                let change = proposal["change"]
                Text(fieldName(change["operation"].text)).font(.system(size: 11.5, weight: .semibold))
                Text((change["current"].text.nonempty ?? AuthCopy.interface("Not set", language: language)) + " → " + change["proposed"].text)
                    .font(.system(size: 12.5, design: .monospaced)).textSelection(.enabled)
                Text(change["channel"].text.nonempty ?? change["room_id"].text).font(.system(size: 11)).foregroundStyle(TerminalTheme.ink.opacity(0.54))
                HStack(spacing: 8) {
                    pill(AuthCopy.interface("Confirm change", language: language), primary: true) {
                        let sent = proposal
                        Task {
                            let result = await model.confirmChannelChange(roomID: room, channel: channel, escalationID: id, operation: sent["change"]["operation"].text,
                                                                          value: sent["change"]["proposed"].text, confirmation: sent["confirmation"].text)
                            proposal = .null
                            switch result {
                            case .expired:
                                // Re-fetch the proposal for review; the change is never resent by itself.
                                await review(sent["change"]["operation"].text, sent["change"]["proposed"].text)
                                notice = AuthCopy.interface("The confirmation expired or the details changed. Review the refreshed details and confirm again.", language: language)
                            case .executed, .notApplied: value = ""; notice = nil
                            case .unknown, .failed: notice = nil
                            }
                        }
                    }
                    pill(AuthCopy.interface("Cancel", language: language)) { proposal = .null; notice = nil }
                }
            } else {
                GuDuuSegmented(AuthCopy.interface("Change", language: language), selection: $operation, options: [("set_name", AuthCopy.interface("Name", language: language)), ("set_topic", AuthCopy.interface("Topic", language: language))])
                TextField(operation == "set_topic" ? AuthCopy.interface("New channel topic", language: language) : AuthCopy.interface("New channel name", language: language), text: $value)
                    .textFieldStyle(.roundedBorder).font(.system(size: 13))
                pill(AuthCopy.interface("Review change", language: language), primary: true) {
                    notice = nil
                    Task { await review(operation, trimmed) }
                }.disabled(trimmed.isEmpty || trimmed.count > 300)
            }
            if let notice { Text(notice).font(.system(size: 11.5)).foregroundStyle(TerminalTheme.error) }
        }
    }
}

// MARK: - Native Channels: Watched Channels, Proactive Briefings & Autonomy Policy

struct NativeChannelsSupervisorView: View {
    let model: HomeModel
    let language: String
    let onDismissToChat: () -> Void

    private var serviceUnavailable: Bool { model.unavailableMainAIServices.contains("supervisor") }
    private var subtle: Color { TerminalTheme.ink.opacity(0.54) }
    private var border: Color { TerminalTheme.ink.opacity(0.13) }
    /// Autonomy policy key waiting for confirmation before it is turned on.
    @State private var pendingPolicy: String?

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(AuthCopy.interface("Watched Channels & Briefings", language: language))
                        .font(.system(size: 16, weight: .semibold))
                    Text(AuthCopy.interface("Enable Main AI watch on channels (Email, BUG, Tasks) for proactive briefings.", language: language))
                    .font(.system(size: 12.5)).foregroundStyle(subtle)
                }
                Spacer()
                Button {
                    Task { await model.scanSupervisorNow() }
                } label: {
                    Text(AuthCopy.interface("Scan", language: language))
                        .font(.system(size: 12, weight: .semibold))
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(TerminalTheme.button, in: Capsule())
                        .foregroundStyle(TerminalTheme.buttonInk)
                }
                .disabled(model.controlBusy || serviceUnavailable)
            }

            if let error = model.controlError {
                Text(HomeCopy.text(error, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error)
            }
            if serviceUnavailable {
                Label(AuthCopy.interface("This feature isn't available on your node yet.", language: language), systemImage: "circle.slash")
                    .font(.footnote).foregroundStyle(subtle)
            }

            // Open attention items
            let openItems = model.supervisorSystem["attention"].items.filter { $0["state"].text == "open" }
            Text("// attention (\(openItems.count))").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
            if openItems.isEmpty {
                Text(AuthCopy.interface("All watched channels are clear.", language: language))
                    .font(.system(size: 13)).foregroundStyle(subtle)
            } else {
                ForEach(Array(openItems.enumerated()), id: \.offset) { _, item in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(item["title"].text).font(.system(size: 13.5, weight: .semibold))
                            Spacer()
                            Text(item["priority"].text).font(.system(size: 10.5, design: .monospaced))
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(TerminalTheme.accent.opacity(0.14), in: Capsule())
                        }
                        Text(item["summary"].text).font(.system(size: 12.5)).foregroundStyle(subtle)
                        HStack(spacing: 8) {
                            Button {
                                model.discussBriefingInMainAI("Handle \(item["source_label"].text): \(item["title"].text) — \(item["summary"].text)")
                                onDismissToChat()
                            } label: {
                                Text(AuthCopy.interface("Discuss", language: language))
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .padding(.horizontal, 10).padding(.vertical, 5)
                                    .background(TerminalTheme.button, in: Capsule())
                                    .foregroundStyle(TerminalTheme.buttonInk)
                            }
                            Button {
                                Task { await model.actOnAttentionItem(roomID: item["room_id"].text, channel: item["channel"].text.nonempty, itemID: item["id"].text, itemAction: "handle") }
                            } label: {
                                Text(AuthCopy.interface("Done", language: language))
                                    .font(.system(size: 11.5))
                                    .padding(.horizontal, 10).padding(.vertical, 5)
                                    .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
                            }
                            Button {
                                Task { await model.actOnAttentionItem(roomID: item["room_id"].text, channel: item["channel"].text.nonempty, itemID: item["id"].text, itemAction: "snooze") }
                            } label: {
                                Text(AuthCopy.interface("Snooze", language: language))
                                    .font(.system(size: 11.5))
                                    .padding(.horizontal, 10).padding(.vertical, 5)
                                    .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
                            }
                        }
                        .disabled(model.controlBusy || serviceUnavailable)
                    }
                    .padding(12)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
                }
            }

            // Channel watch toggles for user's rooms
            let watchByRoom = HomeModel.watchesByChannel(model.supervisorSystem["watches"].items)
            Text("// channels (\(model.sortedRooms.count))").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
            ForEach(model.sortedRooms) { room in
                let existing = watchByRoom[room.id]
                let enabled = existing?["enabled"].flag ?? false
                let source = existing?["source_type"].text.nonempty ?? "channel_state"
                let title = room.title(me: model.userID)
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title).font(.system(size: 14, weight: .medium))
                        Text(enabled ? "\(source) · \(Int(existing?["interval_seconds"].number ?? 900) / 60)m" : AuthCopy.interface("Not watched", language: language))
                            .font(.system(size: 11.5)).foregroundStyle(subtle)
                    }
                    Spacer()
                    Button {
                        Task {
                            await model.upsertChannelWatch(
                                roomID: room.id,
                                sourceType: source,
                                enabled: !enabled,
                                intervalSeconds: Int(existing?["interval_seconds"].number ?? 900),
                                label: title
                            )
                        }
                    } label: {
                        Text(enabled ? AuthCopy.interface("AuthorityControlViews.Pause", language: language) : AuthCopy.interface("Watch", language: language))
                            .font(.system(size: 12, weight: .semibold))
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .background(enabled ? TerminalTheme.ink.opacity(0.08) : TerminalTheme.accent, in: Capsule())
                            .foregroundStyle(enabled ? TerminalTheme.ink : TerminalTheme.buttonInk)
                    }
                    .disabled(model.controlBusy || serviceUnavailable)
                }
                .padding(12)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
            }

            // Autonomy Policy toggles
            let policy = model.supervisorSystem["policy"]
            if case .object = policy {
                Text("// autonomy_policy").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                VStack(alignment: .leading, spacing: 10) {
                    GuDuuToggle(AuthCopy.interface("Proactive briefings", language: language), isOn: Binding(
                        get: { policy["proactive_briefings"].flag },
                        set: { value in Task { await model.updateAutonomyPolicy(["proactive_briefings": value]) } }
                    ))
                    // Widening autonomy needs confirmation; narrowing it applies at once.
                    GuDuuToggle(AuthCopy.interface("L1 read-only brokering", language: language), isOn: Binding(
                        get: { policy["auto_broker_l1"].flag },
                        set: { value in
                            if value { pendingPolicy = "auto_broker_l1" } else { Task { await model.updateAutonomyPolicy(["auto_broker_l1": false]) } }
                        }
                    ))
                    GuDuuToggle(AuthCopy.interface("L2 channel grants", language: language), isOn: Binding(
                        get: { policy["allow_channel_grants_l2"].flag },
                        set: { value in
                            if value { pendingPolicy = "allow_channel_grants_l2" } else { Task { await model.updateAutonomyPolicy(["allow_channel_grants_l2": false]) } }
                        }
                    ))
                    Text(AuthCopy.interface("L3 lock: system self-evolution always requires human approval and an isolated git worktree.", language: language))
                    .font(.system(size: 11.5)).foregroundStyle(subtle)
                }
                .disabled(model.controlBusy || serviceUnavailable)
                .padding(12)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))
            }
        }
        .task {
            await model.loadSupervisorSystem()
        }
        .guduuDialog(pendingPolicy == "auto_broker_l1"
                                ? AuthCopy.interface("Let Main AI run L1 read-only capabilities without asking each time?", language: language)
                                : AuthCopy.interface("Let L2 approvals grant a capability to the whole channel?", language: language),
                            isPresented: Binding(get: { pendingPolicy != nil }, set: { if !$0 { pendingPolicy = nil } }),
                            titleVisibility: .visible) {
            if let key = pendingPolicy {
                Button(AuthCopy.interface("Enable", language: language)) {
                    pendingPolicy = nil
                    Task { await model.updateAutonomyPolicy([key: true]) }
                }
            }
        } message: { Text(AuthCopy.interface("You can turn this off at any time. L3 changes always need your approval.", language: language)) }
    }
}

// MARK: - Live Connectors Catalog (8 Categories / 33 Services + Real Connect/Test/Disconnect)


struct NativeChannelAuthoritySheet: View {
    let model: HomeModel
    let roomID: String
    let roomTitle: String
    let language: String
    @Environment(\.dismiss) private var dismiss
    @State private var capability = "connector.github"
    @State private var requestKind = "permission"
    @State private var scope = "channel"
    @State private var reason = ""
    @State private var sourceType = "channel_state"
    @State private var intervalSeconds = 900

    private var serviceUnavailable: Bool { !model.unavailableMainAIServices.isDisjoint(with: ["authority", "supervisor"]) }
    private var subtle: Color { TerminalTheme.ink.opacity(0.54) }
    private var border: Color { TerminalTheme.ink.opacity(0.13) }

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    private var currentWatch: NodeJSON? {
        model.supervisorSystem["watches"].items.first {
            $0["channel"].text == roomID || $0["room_id"].text == roomID
        }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(roomTitle).font(.title2.weight(.semibold))
                        Text(AuthCopy.interface("Choose what this channel checks and how often. Main AI heartbeat separately checks unfinished goals.", language: language))
                            .font(.subheadline).foregroundStyle(subtle)
                    }
                    HeartbeatOverview(value: model.ai["goal_heartbeat"], language: language)
                    if let error = model.controlError { Text(HomeCopy.text(error, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
                    if let notice = model.controlNotice { Text(HomeCopy.text(notice, language: language)).font(.footnote).foregroundStyle(TerminalTheme.accent) }

                    // Periodic Watch section
                    let watchOn = currentWatch?["enabled"].flag ?? false
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text(AuthCopy.interface("Channel checks", language: language))
                                .font(.system(size: 14, weight: .semibold))
                            Spacer()
                            Text(watchOn ? AuthCopy.interface("Watching", language: language) : AuthCopy.interface("Off", language: language))
                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                .padding(.horizontal, 8).padding(.vertical, 3)
                                .background(watchOn ? TerminalTheme.accent.opacity(0.18) : TerminalTheme.ink.opacity(0.08), in: Capsule())
                        }
                        Text(AuthCopy.interface("What to check", language: language)).font(.subheadline.weight(.medium))
                        GuDuuSegmented(AuthCopy.interface("Source", language: language), selection: $sourceType, options: [
                            ("channel_state", AuthCopy.interface("Channel tasks", language: language)), ("connector.email", AuthCopy.interface("Email monitor", language: language)), ("connector.github", AuthCopy.interface("GitHub monitor", language: language))])
                        Text(AuthCopy.interface("Check frequency", language: language)).font(.subheadline.weight(.medium))
                        GuDuuSegmented(AuthCopy.interface("Interval", language: language), selection: $intervalSeconds, options: [
                            (300, AuthCopy.interface("5 min", language: language)), (900, AuthCopy.interface("15 min", language: language)), (3600, AuthCopy.interface("1 hour", language: language))])
                        Button {
                            Task {
                                await model.upsertChannelWatch(
                                    roomID: roomID,
                                    sourceType: sourceType,
                                    enabled: !watchOn,
                                    intervalSeconds: intervalSeconds,
                                    label: roomTitle
                                )
                            }
                        } label: {
                            Text(watchOn ? AuthCopy.interface("Pause watch", language: language) : AuthCopy.interface("Enable Main AI watch", language: language))
                                .frame(maxWidth: .infinity)

                        }
                        .buttonStyle(TerminalActionStyle(primary: !watchOn))
                        .disabled(model.controlBusy || serviceUnavailable)
                    }
                    .padding(14)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(border, lineWidth: 0.75))

                    // Escalate capability request
                    VStack(alignment: .leading, spacing: 10) {
                        GuDuuDisclosure(AuthCopy.interface("More capabilities and permissions", language: language)) {
                        GuDuuPicker(AuthCopy.interface("Capability", language: language), selection: $capability,
                                    options: [("connector.github", AuthCopy.interface("GitHub connection", language: language)), ("connector.email", AuthCopy.interface("Email connection", language: language)), ("channel.cross_read", AuthCopy.interface("Cross-channel reading", language: language)), ("terminal.project_dev", AuthCopy.interface("Project development", language: language)), ("system.capability_gap", AuthCopy.interface("New capability", language: language))], showsTitle: true)
                        .onChange(of: capability) { _, next in
                            if next == "system.capability_gap" {
                                requestKind = "develop"; scope = "system"
                            } else if next == "terminal.project_dev" {
                                requestKind = "develop"; scope = "once"
                            } else {
                                requestKind = "permission"; scope = "channel"
                            }
                        }
                        TextField(
                            AuthCopy.interface("Describe the missing permission or feature…", language: language),
                            text: $reason,
                            axis: .vertical
                        )
                        .lineLimit(2...4)
                        .padding(10)
                        .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 8))
                        Button {
                            let clean = reason.trimmingCharacters(in: .whitespacesAndNewlines)
                            guard !clean.isEmpty else { return }
                            Task {
                                await model.requestChannelEscalation(
                                    roomID: roomID,
                                    capability: capability,
                                    requestKind: requestKind,
                                    scope: scope,
                                    reason: clean
                                )
                                reason = ""
                            }
                        } label: {
                            Text(AuthCopy.interface("Send escalation request", language: language))
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(TerminalActionStyle(primary: true))
                        .disabled(model.controlBusy || reason.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }.tint(TerminalTheme.ink)
                    }
                    .padding(14)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(border, lineWidth: 0.75))
                }
                .padding(24)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .background(TerminalTheme.background)
            .foregroundStyle(TerminalTheme.ink)
            .guduuSheetBar(AuthCopy.interface("Checks and permissions", language: language)) {
                Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            }
        }
        .task {
            await model.loadSupervisorSystem()
            await model.loadAuthoritySystem()
            if let w = currentWatch {
                sourceType = w["source_type"].text.nonempty ?? "channel_state"
                intervalSeconds = Int(w["interval_seconds"].number)
            }
        }
    }
}

// MARK: - Inline 1-Click Harness Action Card (Main AI Chat Bubble)
