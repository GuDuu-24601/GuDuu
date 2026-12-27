// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import UIKit
import CryptoKit
import QuickLook
import QuickLookThumbnailing
import UniformTypeIdentifiers
import PhotosUI
import CoreTransferable
import VisionKit
import AVFoundation
import AVKit
import CoreImage

struct ConversationSourceLayout: Equatable {
    let turn: String?
    let viewportHeight: CGFloat
}

/// Layout updates follow message and viewport changes. Explicit source jumps
/// retain their request until row geometry acknowledges the visible target.
struct ConversationLayoutUpdate: Equatable {
    let destination: String
    let messages: [NodeJSON]
    let viewportHeight: CGFloat
    let initialReady: Bool
    let prepending: Bool
}

/// What the assistant is doing now, from what this device and the server actually report.
enum ReplyStep: Equatable {
    case sending, thinking, files(Int), planning, making(done: Int, total: Int), assembling, browsing, writing, stopping

    init(turn: NodeJSON) {
        let progress = turn["generation_progress"], attached = turn["attachments"].items.count
        switch progress["phase"].text {
        case "planning": self = .planning
        case "generating": self = .making(done: Int(progress["completed"].number), total: Int(progress["total"].number))
        case "assembling": self = .assembling
        default:
            self = turn["cloud_browser"]["live"].flag ? .browsing : attached > 0 ? .files(attached) : .thinking
        }
    }
    /// Counts change within one step; only a different kind of work starts a new one.
    var kind: String {
        switch self {
        case .sending: "sending"
        case .thinking: "thinking"
        case .files: "files"
        case .planning: "planning"
        case .making: "making"
        case .assembling: "assembling"
        case .browsing: "browsing"
        case .writing: "writing"
        case .stopping: "stopping"
        }
    }
    func label(_ language: String) -> String {
        switch self {
        case .sending: AuthCopy.interface("Sending your message", language: language)
        case .thinking: AuthCopy.interface("Thinking", language: language)
        case .files(let count): AuthCopy.format("Reading attachments (%@)", language: language, String(count))
        case .planning: AuthCopy.interface("Planning the file", language: language)
        case .making(let done, let total):
            total > 0 ? AuthCopy.format("Writing the file, part %@ of %@", language: language, String(min(done + 1, total)), String(total))
                : AuthCopy.interface("Writing the file", language: language)
        case .assembling: AuthCopy.interface("Putting the file together", language: language)
        case .browsing: AuthCopy.interface("Using the cloud browser", language: language)
        case .writing: AuthCopy.interface("Writing the reply", language: language)
        case .stopping: AuthCopy.interface("Stopping", language: language)
        }
    }
}

/// Steps seen on this device, kept outside the rows so scrolling or a saved turn keeps the time.
@MainActor @Observable final class ReplyProgressLog {
    struct Entry: Equatable { var step: ReplyStep; let started: Date }
    static let shared = ReplyProgressLog()
    private(set) var entries: [String: [Entry]] = [:]
    /// Counts openings, so the conversation can bring the opened steps above the composer.
    var openings = 0

    func note(_ step: ReplyStep, for id: String, at now: Date = Date()) {
        var list = entries[id] ?? []
        if let last = list.last, last.step.kind == step.kind {
            guard last.step != step else { return }
            list[list.count - 1].step = step
        } else { list.append(Entry(step: step, started: now)) }
        if entries[id] == nil, entries.count >= 20 { entries.removeAll() }
        entries[id] = list
    }
    /// Known only when this device sent the message; otherwise no time is shown.
    func start(_ id: String) -> Date? {
        entries[id]?.first.flatMap { $0.step == .sending ? $0.started : nil }
    }
    nonisolated static func duration(_ seconds: TimeInterval, language: String) -> String {
        let total = max(0, Int(seconds))
        return total < 60 ? AuthCopy.format("%@ s", language: language, String(total))
            : AuthCopy.format("%@ min %@ s", language: language, String(total / 60), String(total % 60))
    }
}

/// One line under the message: the current step and the time so far. It opens to the steps before it.
struct ReplyProgressRow: View {
    let id: String
    let step: ReplyStep
    let language: String
    @State private var open = false
    private var log: ReplyProgressLog { .shared }
    var body: some View {
        let entries = log.entries[id] ?? []
        VStack(alignment: .leading, spacing: 10) {
            Button { withAnimation(.easeOut(duration: 0.2)) { open.toggle() }; if open { log.openings += 1 } } label: {
                HStack(spacing: 10) {
                    TerminalLoading(showsLabel: false)
                    Text(step.label(language)).font(.system(size: 14)).lineLimit(1)
                    if let start = log.start(id) {
                        TimelineView(.periodic(from: start, by: 1)) { tick in
                            Text(ReplyProgressLog.duration(tick.date.timeIntervalSince(start), language: language))
                                .font(.system(size: 13)).monospacedDigit().lineLimit(1).fixedSize()
                        }.accessibilityHidden(true)
                    }
                    if entries.count > 1 {
                        Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold))
                            .rotationEffect(.degrees(open ? 90 : 0)).accessibilityHidden(true)
                    }
                }.foregroundStyle(TerminalTheme.secondary).frame(minHeight: 32).contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(entries.count < 2)
                .accessibilityLabel(step.label(language)).accessibilityIdentifier("reply.progress")
            if open {
                ForEach(Array(entries.dropLast().enumerated()), id: \.offset) { index, entry in
                    HStack(spacing: 10) {
                        Image(systemName: "checkmark").font(.system(size: 11, weight: .semibold)).frame(width: 29)
                            .foregroundStyle(TerminalTheme.success).accessibilityHidden(true)
                        Text(entry.step.label(language)).font(.system(size: 13)).lineLimit(1)
                        Text(ReplyProgressLog.duration(entries[index + 1].started.timeIntervalSince(entry.started), language: language))
                            .font(.system(size: 12)).monospacedDigit()
                    }.foregroundStyle(TerminalTheme.secondary).accessibilityElement(children: .combine)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
            .onAppear { log.note(step, for: id) }
            .onChange(of: step) { _, step in log.note(step, for: id) }
    }
}

/// Finished messages from others in one conversation, oldest first.
struct ConversationArrivals: Equatable {
    let destination: String
    let ids: [String]
    /// The first message added after what was already last. Older history joining above is not new,
    /// and neither is the first load, which has nothing to compare with.
    func firstNew(since old: Self) -> String? {
        guard destination == old.destination, let last = old.ids.last, let index = ids.lastIndex(of: last) else { return nil }
        return ids.dropFirst(index + 1).first
    }
}

/// Where the messages someone has not seen begin.
struct NewMessagesMark: Equatable {
    let id: String
    /// A reply that arrived while away starts below its own question, not above it.
    var beforeReply = false
}

struct NewMessagesDivider: View {
    let language: String
    var body: some View {
        HStack(spacing: 12) {
            NewMessagesWave().stroke(TerminalTheme.highlight.opacity(0.7), lineWidth: 1).frame(height: 5)
            Text(AuthCopy.interface("New messages", language: language)).font(.system(size: 13, weight: .medium))
                .foregroundStyle(TerminalTheme.highlight).fixedSize()
            NewMessagesWave().stroke(TerminalTheme.highlight.opacity(0.7), lineWidth: 1).frame(height: 5)
        }.padding(.vertical, 4)
            .accessibilityElement(children: .combine).accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier("conversation.newMessages")
    }
}

private struct NewMessagesWave: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            let length: CGFloat = 9
            path.move(to: CGPoint(x: rect.minX, y: rect.midY))
            var x = rect.minX
            while x + length <= rect.maxX {
                path.addCurve(to: CGPoint(x: x + length, y: rect.midY),
                              control1: CGPoint(x: x + length / 2, y: rect.minY - rect.height / 2),
                              control2: CGPoint(x: x + length / 2, y: rect.maxY + rect.height / 2))
                x += length
            }
        }
    }
}

struct LiveConversationPane: View {
    let model: HomeModel
    var inputExpanded = false
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.serviceConnection) private var connection
    @Environment(\.deskRoomInfo) private var deskInfo
    @State private var viewportHeight: CGFloat = 0
    @State private var positionedDestination: String?
    @State private var sourceLayoutDestination: String?
    @State private var nearHistoryStart = false
    @State private var prependingHistory = false
    @State private var showDetails = false
    @State private var showTurnFiles = false
    @State private var followLatest = true
    @State private var userScrolling = false
    /// Whether the end is on screen, however it got there.
    @State private var atLatest = true
    @State private var newMark: NewMessagesMark?
    /// Just opened or returned: what arrives until then was missed, even though the end is on screen.
    @State private var catchingUpUntil = Date.distantPast
    @State private var messageSearch = ""
    @State private var searching = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    func t(_ key:String) -> String { HomeCopy.text(key,language:language) }
    var body: some View {
        // Capture one source request for this render and its deferred content.
        let sourceTurn = loadedSourceTurn
        let progress = ConversationProgress(turns: model.turns, thread: model.ai["thread"].text)
        let openingSource = sourceLayoutDestination == model.destination || sourceTurn != nil
        // Resolve edits and expiry once for this render, never for each scroll offset.
        let roomMessages = model.currentRoom?.messages()
        let initialReady = !model.loading || !model.turns.isEmpty || roomMessages?.isEmpty == false
        let readTarget = ConversationReadPosition(
            destination: model.destination, room: model.selectedRoom,
            latestID: model.selectedRoom == nil ? model.turns.last?.turnID : roomMessages?.last?.eventID)
        let tracking = positionedDestination == model.destination && scenePhase == .active
            && !showDetails && !showTurnFiles && (model.selectedRoom != nil || !model.restoringCachedAI)
        let arrivals = ConversationArrivals(destination: model.destination, ids: model.selectedRoom == nil
            ? model.turns.filter { $0["reply"].text.nonempty != nil }.map(\.turnID)
            : (roomMessages ?? []).filter { $0["sender"].text != model.userID }.map(\.eventID))
        let rowSpacing: CGFloat = Duet.active ? 16 : model.currentRoom == nil ? 28 : 18
        return ScrollViewReader { proxy in
            VStack(spacing: 0) {
            if deskInfo != nil, model.currentRoom != nil { Color.clear.frame(height: 0).pageOptions { deskRoomControls } }
            ScrollView {
                VStack(alignment: .leading, spacing: rowSpacing) {
                    // Keeps the first message clear of the Mac top bar's fade.
                    if deskInfo != nil, model.currentRoom != nil { Color.clear.frame(height: 8) }
                    // A failed send is explained once, at the composer.
                    if let error = model.selectedRoom == nil ? model.aiError : model.roomError {
                        // The app-wide notice already says the server cannot be reached.
                        if connection?.phase != .offline {
                            GuDuuNotice(text: t(error), boxed: true) { Button(t("Refresh")) { Task { await model.refresh() } } }
                        }
                    }
                    if let room = model.currentRoom {
                        if room.encrypted { Text(t("Encrypted conversations are not supported on this device yet.")).font(.footnote) }
                        else {
                            if room.external { ExternalConversationNotice(language: language) }
                            if !room.previous.isEmpty { Button(t("Load earlier messages")) { loadEarlierKeepingPosition(proxy) }.disabled(model.busy) }
                            ConversationRows(rows: (roomMessages ?? []).filter { messageSearch.isEmpty || $0["content"]["body"].text.localizedCaseInsensitiveContains(messageSearch) },
                                             id: \.eventID, newest: 20, spacing: rowSpacing, measureAllRows: openingSource) { event in
                                VStack(alignment: .leading, spacing: 28) {
                                if newMark?.id == event.eventID { NewMessagesDivider(language: language) }
                                RoomConversationMessage(event: event, room: room, model: model, language: language)
                                if let reply = model.channelAIReply(room: room.id, event: event["event_id"].text) {
                                    ConversationMessage(value: reply, own: false, label: model.aiDisplayName, language: language, richText: true, reaction: "")
                                        .accessibilityIdentifier("channel.ai.reply")
                                }
                                }.id(event.eventID)
                            }
                            if room.direct {
                                AvatarAnswering(room: room, me: model.userID, asked: model.askedAvatars[room.id] ?? [], language: language).id("answering:" + room.id)
                            }
                            if room.kind == "personal", !room.invited, !room.encrypted {
                                LiveTaskStatusCard(model:model, room:room.id).id("task:" + room.id)
                            }
                            if !room.canSend(me:model.userID) || (room.direct && model.directPermissions[room.id] != true) { Text(t("Read-only conversation")).font(.footnote).foregroundStyle(.secondary) }
                            if roomMessages?.isEmpty == true && model.pending[room.id] == nil { Text(t("No messages yet.")).foregroundStyle(.secondary) }
                        }
                    } else {
                        if model.selectedRoom == nil && !model.ai["memory_overview"]["review"].items.isEmpty {
                            PrivateMemoryReviewButton(model: model, language: language)
                        }
                        NativeProactiveBriefingBanner(model: model, language: language)
                        GoalReplanCards(model: model, language: language)
                        GoalOperationCards(model: model, language: language)
                        GoalExecutionCards(model: model, language: language)
                        GoalHeartbeatCards(model: model, language: language)
                        GoalFollowupCards(model: model, language: language)
                        ConversationRows(rows: model.turns, id: \.turnID, newest: 8, spacing: rowSpacing, measureAllRows: openingSource) { turn in
                            let task = progress.task(for: turn)
                            // One stable lazy-list child per turn; expanding task details must
                            // not change the lazy stack child count during keyboard layout.
                            VStack(alignment: .leading, spacing: Duet.active ? 14 : 28) {
                            if newMark == NewMessagesMark(id: turn.turnID) { NewMessagesDivider(language: language) }
                            message(turn["text"].text,own:true,label:t("You"), reaction: turn["message_reaction"]["source"].text == "model" && ["pending", "succeeded"].contains(turn["status"].text) ? turn["message_reaction"]["emoji"].text : "")
                            if turn["cloud_browser"]["live"].flag {
                                CloudBrowserLiveCard(model: model, turn: turn, language: language)
                            }
                            if turn["status"].text == "privacy_paused", let review = OutboundPrivacyReview(turn["privacy_review"]) {
                                OutboundPrivacyCard(model: model, turn: turn, review: review)
                            }
                            if let seconds = turn["saved_wait_draft"]["seconds"].text.nonempty {
                                Button {
                                    Task { await model.confirmSavedWait(turn) }
                                } label: {
                                    Label(AuthCopy.format("Save plan · wait %@ seconds", language: language, seconds), systemImage: "checkmark")
                                        .font(.headline).frame(maxWidth: .infinity, minHeight: 48)
                                }
                                .buttonStyle(TerminalActionStyle(primary: true))
                                .disabled(model.busy || model.chatRunning)
                                .accessibilityIdentifier("goal.savedWait.confirm")
                            }
                            // The draft follows its reply; without reply text it still shows here.
                            if turn["status"].text == "succeeded", turn["email_draft"] != .null, turn["reply"].text.isEmpty {
                                GmailDraftCard(model: model, turn: turn, language: language)
                            }
                            let turnFiles = ChatFile.collect([turn])
                            if !turnFiles.filter({ $0.upload }).isEmpty {
                                VStack(alignment: .trailing, spacing: 10) {
                                    ForEach(turnFiles.filter { $0.upload }) { file in
                                        ConversationFileCard(model: model, file: file).blocksQuickMenu()
                                    }
                                }.padding(.leading, 44).frame(maxWidth: .infinity, alignment: .trailing)
                            }
                            if let reply = turn["reply"].text.nonempty {
                                if newMark == NewMessagesMark(id: turn.turnID, beforeReply: true) { NewMessagesDivider(language: language) }
                                let parsed = HarnessActionProposal.extract(from: turn["native_action_reply"].text.nonempty ?? reply)
                                if !parsed.cleanText.isEmpty {
                                    message(parsed.cleanText, own: false, label: model.aiName)
                                }
                                if turn["status"].text == "succeeded", turn["email_draft"] != .null { GmailDraftCard(model: model, turn: turn, language: language) }
                                if !turn["private_memory_sources"].items.isEmpty {
                                    PrivateChatSources(model: model, sources: turn["private_memory_sources"].items, language: language)
                                }
                                if let action = parsed.action, turn["connection_task"]["goal"].text.isEmpty || action.intent != "app.open" || action.params["target"]?.text != "connectors" {
                                    if action.intent == "app.douyin" {
                                        DouyinConnectorView(model: model, action: action, turn: turn["id"].text)
                                    } else if ["app.mac_command", "app.mac_screen"].contains(action.intent) {
                                        MacOperationCard(model: model, action: action, turn: turn["id"].text, language: language)
                                    } else if action.intent == "app.local_file" {
                                        LocalFileActionCard(model: model, action: action, turn: turn["id"].text, language: language)
                                    } else if ["app.connector_write", "app.connector_publish", "app.workspace_publish"].contains(action.intent) {
                                        ConnectorWriteCard(model: model, action: action, thread: model.ai["thread"].text, turn: turn["id"].text, language: language)
                                    } else {
                                    NativeHarnessActionCard(model: model, action: action, language: language, sharedReceipt: turn["native_action_receipt"], turn: turn["id"].text)
                                    }
                                }
                            }
                            else {
                                if turn["status"].text == "pending", let partial = turn["partial_reply"].text.nonempty {
                                    message(partial + " ▍", own: false, label: model.aiName)
                                    ReplyProgressRow(id: turn.turnID, step: model.stopping ? .stopping : .writing, language: language)
                                } else if turn["status"].text != "pending" || progress.showsGenericLoader(for: turn) {
                                    HStack {
                                        if turn["status"].text == "pending" {
                                            ReplyProgressRow(id: turn.turnID, step: model.stopping ? .stopping : ReplyStep(turn: turn), language: language)
                                        } else if turn["status"].text == "privacy_paused" {
                                            Label(t("Waiting for privacy confirmation"), systemImage: "pause.circle").font(.footnote)
                                        } else if turn["status"].text == "uncertain" {
                                            VStack(alignment: .leading, spacing: 12) {
                                                Label(HomeCopy.unconfirmedReply(language: language), systemImage: "exclamationmark.circle")
                                                    .font(.system(size: 13)).foregroundStyle(TerminalTheme.ink.opacity(0.75))
                                                if turn["context_recovery"].flag {
                                                    Button {
                                                        Task { await model.resumeContext(turn) }
                                                    } label: {
                                                        Label(AuthCopy.interface("Continue saved plan", language: language), systemImage: "play.fill")
                                                            .font(.headline)
                                                            .frame(maxWidth: .infinity, minHeight: 48)
                                                    }
                                                    .buttonStyle(TerminalActionStyle(primary: true))
                                                    .disabled(model.busy || model.chatRunning)
                                                    .accessibilityIdentifier("context.recovery.resume")
                                                }
                                            }
                                        } else if turn["status"].text == "stopped" && turn["failure_notice"].text == "model_reservation_denied" {
                                            VStack(alignment: .leading, spacing: 6) {
                                                ForEach(Array(HomeCopy.reservationDenied(turn["failure_detail"], language: language).enumerated()), id: \.offset) { index, line in
                                                    if index == 0 {
                                                        Label(line, systemImage: "exclamationmark.circle").font(.system(size: 13)).foregroundStyle(TerminalTheme.ink.opacity(0.75))
                                                    } else {
                                                        Text(line).font(.system(size: 12)).foregroundStyle(.secondary)
                                                    }
                                                }
                                            }.accessibilityIdentifier("turn.reservationDenied")
                                        } else {
                                            Text(turn["status"].text == "stopped" ? AuthCopy.interface("Stopped", language: language) : AuthCopy.interface("Not completed", language: language)).font(ChatCardFont.meta(12)).foregroundStyle(.secondary)
                                        }
                                    }
                                }
                            }
                            CrossServiceTaskCards(model: model, turn: turn.turnID)
                            if task != .null {
                                ConnectionTaskCard(model: model, task: task)
                                if !task["delivered_in_reply"].flag,
                                   let summary = task["summary"].text.nonempty {
                                    message(summary, own: false, label: model.aiName)
                                }
                            } else if turn["connection_task"]["goal"].text.isEmpty {
                                ForEach(Array(turn["connection_cards"].items.enumerated()), id: \.offset) { _, card in
                                    ConversationConnectionCard(model: model, card: card)
                                }
                            }
                            if turn["task_link"] == .null, turn["task_route"]["state"].text == "proposed",
                               ["new", "existing"].contains(turn["task_route"]["kind"].text) {
                                NativeTaskStartCard(model:model,turn:turn)
                            }
                            if !turn["task_link"]["room"].text.isEmpty {
                                let link = turn["task_link"]
                                if !link["event"].text.isEmpty, TaskStatusSnapshot.id(link["turn_id"].text) {
                                    LiveTaskStatusCard(model:model, room:link["room"].text, source:link["turn_id"].text,
                                        title:turn["task_route"]["name"].text.nonempty ?? AuthCopy.text("任務進度", language: AuthCopy.language),
                                        canCompose:model.turns.last(where: { !$0["task_link"]["event"].text.isEmpty && $0["task_link"]["room"] == link["room"] })?["id"] == turn["id"], event:link["event"].text)
                                        .id("task:" + model.ai["thread"].text + ":" + turn.turnID + ":" + link["turn_id"].text)
                                } else {
                                    Text(AuthCopy.text("任務提交結果待核對，尚不能確認已開始。刷新只核對狀態，不會重發任務。", language: AuthCopy.language))
                                        .font(.footnote).foregroundStyle(.secondary)
                                }
                            }
                            ForEach(turnFiles.filter { !$0.upload }) { file in
                                ConversationFileCard(model: model, file: file).blocksQuickMenu()
                            }
                            }.id(turn.turnID)
                                .background(GeometryReader { geometry in
                                    Color.clear.preference(key: ConversationSourcePositionKey.self,
                                        value: turn.turnID == sourceTurn ? ConversationSourcePosition(
                                            turn: turn.turnID,
                                            top: geometry.frame(in: .named("conversationScroll")).minY,
                                            bottom: geometry.frame(in: .named("conversationScroll")).maxY) : nil)
                                })
                        }
                        if !model.ai["active_runs"].items.isEmpty && progress.activeTurn == nil {
                            ReplyProgressRow(id: "run:" + model.ai["active_runs"].items[0]["id"].text, step: .thinking, language: language)
                        }
                        if model.needsPrivacyDevicePairing && !model.loading && !model.turns.contains(where: { $0["status"].text == "privacy_paused" }) {
                            PrivacyDevicePairCard(model: model)
                        }
                        if !model.ai["can_send"].flag && !model.loading && !model.chatRunning && !model.turns.contains(where: { $0["status"].text == "privacy_paused" }) {
                            let readiness = HomeSendReadiness(model.ai)
                            VStack(alignment: .leading, spacing: 6) {
                                Text(readiness.message(language: language))
                                if let reset = readiness.resetAt {
                                    Text(reset, format: .dateTime.year().month().day().hour().minute().timeZone())
                                }
                                Button(t("Refresh")) { Task { await model.refreshSendReadiness() } }
                            }.font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    if let pending = model.pending[model.destination], !model.turns.contains(where: { $0.turnID == pending.id }) {
                        // Keep one lazy child while acknowledgement removes the pending row.
                        // Multiple conditional children can trap SwiftUI in keyboard layout.
                        if model.selectedRoom != nil {
                            RoomPendingMessage(pending: pending, files: model.queuedFileNames, sending: model.busy, language: language) {
                                Task { await model.refresh() }
                            } retry: { Task { await model.retryRoom() } }
                        } else {
                        VStack(alignment: .leading, spacing: Duet.active ? 14 : 28) {
                        if !pending.text.isEmpty { message(pending.text,own:true,label:t("Awaiting confirmation")) }
                        if !model.queuedFileNames.isEmpty {
                            VStack(alignment: .trailing, spacing: 6) {
                                ForEach(Array(model.queuedFileNames.enumerated()), id: \.offset) { _, name in
                                    Label(name, systemImage: "paperclip").lineLimit(1).truncationMode(.middle)
                                }
                            }.font(.footnote).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .trailing)
                        }
                        if model.busy {
                            // The saved turn keeps this message's id, so sending and waiting count as one.
                            ReplyProgressRow(id: pending.id, step: model.stopping ? .stopping : .sending, language: language)
                        }
                        else {
                            Button(t("Refresh status")) { Task { await model.refresh() } }
                            Button(t("Retry this message")) { Task { await model.retryAI() } }
                        }
                    }
                    }
                    }
                    Color.clear.frame(height:1).id("latest")
                        .background(GeometryReader { geometry in
                            let bottom = geometry.frame(in: .named("conversationScroll")).maxY
                            Color.clear
                                .preference(key: ConversationBottomKey.self, value: bottom)
                                .preference(key: ConversationReadPositionKey.self,
                                            value: readTarget.visible(bottom: bottom, height: viewportHeight, tracking: tracking))
                        })
                }.padding(.horizontal, Dawn.active ? Duet.conversationMargin : 24).padding(.bottom,16)
            }.sheet(isPresented:$showDetails) { if let id = model.selectedRoom { HomeRoomDetails(model:model,id:id) } }
                .sheet(isPresented: $showTurnFiles) { AIChatTools(model: model, initialPage: "files") }
                .onPreferenceChange(ConversationReadPositionKey.self) { position in
                    guard let position else {
                        Task { await model.setVisibleRoomEvent(room: nil, event: nil) }
                        return
                    }
                    guard position.destination == model.destination else { return }
                    if let room = position.room {
                        Task { await model.setVisibleRoomEvent(room: room, event: position.latestID) }
                    } else if position.latestID == model.turns.last?.turnID {
                        model.markAIHistoryVisible()
                    }
                }
                .onDisappear { Task { await model.setVisibleRoomEvent(room: nil, event: nil) } }
                .modifier(ConversationInitialAnchor(openingSource: openingSource, followLatest: followLatest && !userScrolling))
                .onGeometryChange(for: CGFloat.self) { $0.size.height.rounded() } action: { viewportHeight = $0 }
                .task(id: ConversationLayoutUpdate(destination: model.destination, messages: roomMessages ?? model.turns, viewportHeight: viewportHeight, initialReady: initialReady, prepending: prependingHistory)) {
                    // Follow actual message/viewport changes, never measured content-height feedback.
                    // Cancel superseded layout updates and preserve manual history reading.
                    await Task.yield()
                    guard !Task.isCancelled, viewportHeight > 0, !prependingHistory, sourceTurn == nil else { return }
                    if positionedDestination != model.destination {
                        guard !model.loading || !model.turns.isEmpty || model.currentRoom?.latestMessageTime() != nil else { return }
                        catchingUpUntil = Date().addingTimeInterval(8)
                        if let unread = model.initialUnreadTarget {
                            newMark = NewMessagesMark(id: unread)
                            followLatest = false
                            proxy.scrollTo(unread, anchor: .top)
                        } else {
                            followLatest = true
                            proxy.scrollTo("latest", anchor: .bottom)
                            model.markAIHistoryVisible()
                        }
                        positionedDestination = model.destination
                    } else if followLatest && !userScrolling {
                        proxy.scrollTo("latest", anchor: .bottom)
                        model.markAIHistoryVisible()
                    }
                    // Older lazy rows may replace their estimated heights just after the scroll and
                    // leave the end below the viewport. Settle a fixed number of times, only while
                    // following the newest message; a person's scroll or a newer update ends it.
                    for delay in [60, 140, 300, 1000] {
                        do { try await Task.sleep(for: .milliseconds(delay)) } catch { return }
                        guard followLatest, !userScrolling, positionedDestination == model.destination else { return }
                        proxy.scrollTo("latest", anchor: .bottom)
                    }
                }
                .onChange(of: inputExpanded) { _, expanded in
                    if expanded {
                        userScrolling = false; followLatest = true
                        proxy.scrollTo("latest", anchor: .bottom)
                    }
                }
                .onChange(of: ReplyProgressLog.shared.openings) { _, _ in
                    userScrolling = false; followLatest = true
                    Task {
                        await Task.yield()
                        withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("latest", anchor: .bottom) }
                    }
                }
                .onChange(of: arrivals) { old, new in
                    // Keep the first mark while reading; watching a reply arrive needs none.
                    guard newMark == nil, positionedDestination == new.destination, sourceTurn == nil,
                          let first = new.firstNew(since: old),
                          scenePhase != .active || !atLatest || Date() < catchingUpUntil else { return }
                    newMark = NewMessagesMark(id: first, beforeReply: model.selectedRoom == nil)
                }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .background { catchingUpUntil = .distantFuture }
                    else if phase == .active, catchingUpUntil == .distantFuture { catchingUpUntil = Date().addingTimeInterval(8) }
                    if phase != .active { Task { await model.setVisibleRoomEvent(room: nil, event: nil) } }
                    if phase == .active && followLatest && !userScrolling {
                        proxy.scrollTo("latest", anchor: .bottom)
                    }
                }
                .scrollClipDisabled()
                .scrollDismissesKeyboard(.interactively)
                .modifier(ConversationScrollTracking(followLatest: $followLatest, userScrolling: $userScrolling, nearHistoryStart: $nearHistoryStart, atLatest: $atLatest))
                .onChange(of: nearHistoryStart) { _, top in
                    if top && userScrolling { loadEarlierKeepingPosition(proxy) }
                }
                .onChange(of: userScrolling) { _, scrolling in
                    if scrolling && nearHistoryStart { loadEarlierKeepingPosition(proxy) }
                }
                .overlay(alignment: .bottom) {
                    if !atLatest {
                        Button {
                            userScrolling = false; followLatest = true
                            withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("latest", anchor: .bottom) }
                        } label: {
                            Image(systemName: "arrow.down").font(.system(size: 15, weight: .medium))
                                .frame(width: 36, height: 36)
                                .background(TerminalTheme.panel, in: Circle())
                                .overlay(Circle().stroke(TerminalTheme.border, lineWidth: 0.8))
                                .shadow(color: .black.opacity(0.10), radius: 8, y: 3)
                                .frame(width: 44, height: 44).contentShape(Circle())
                        }.buttonStyle(.plain).foregroundStyle(TerminalTheme.ink).padding(.bottom, 8)
                            .accessibilityLabel(ConversationCopy.text("Latest", language: language))
                            .accessibilityIdentifier("conversation.latest").transition(.opacity)
                    }
                }.animation(.easeOut(duration: 0.15), value: atLatest)
                .onPreferenceChange(ConversationSourcePositionKey.self) { position in
                    guard let position, position.turn == sourceTurn, viewportHeight > 0 else { return }
                    sourceLayoutDestination = model.destination
                    positionedDestination = model.destination
                    followLatest = false
                    // Consume only after real layout shows the target, not when a scroll was merely requested.
                    if abs(position.top) <= 2 || (position.top >= 0 && position.bottom <= viewportHeight) {
                        model.revealedTurn = nil
                    } else {
                        proxy.scrollTo(position.turn, anchor: .top)
                    }
                }
                .task(id: ConversationSourceLayout(turn: sourceTurn, viewportHeight: viewportHeight)) {
                    guard let id = sourceTurn, viewportHeight > 0 else { return }
                    sourceLayoutDestination = model.destination
                    positionedDestination = model.destination
                    userScrolling = false; followLatest = false
                    await Task.yield()
                    guard !Task.isCancelled, model.revealedTurn == id else { return }
                    proxy.scrollTo(id, anchor: .top)
                }
                .onChange(of:model.destination) { _,_ in messageSearch = ""; searching = false; userScrolling = false; followLatest = false; positionedDestination = nil; newMark = nil }
                .onChange(of:model.pending[model.destination]?.id) { _, value in if value != nil { newMark = nil; catchingUpUntil = .distantPast; userScrolling = false; followLatest = true; proxy.scrollTo("latest",anchor:.bottom) } }
                // Like Main AI's top bar: messages scroll on under the title, which fades into them.
                .safeAreaInset(edge: .top, spacing: 0) {
                    if let room = model.currentRoom, deskInfo == nil || searching { roomHeader(room).background { FeatheredGlass(top: true, safeInset: 0) } }
                }
            }
        }
    }
    private var loadedSourceTurn: String? {
        guard model.currentRoom == nil, let id = model.revealedTurn,
              model.turns.contains(where: { $0.turnID == id }) else { return nil }
        return id
    }

    private func loadEarlierKeepingPosition(_ proxy: ScrollViewProxy) {
        guard !prependingHistory, !model.busy, let room = model.currentRoom,
              !room.previous.isEmpty, let first = room.messages().first?.eventID else { return }
        let destination = model.destination
        prependingHistory = true; followLatest = false
        Task {
            await model.loadOlder()
            await Task.yield()
            if destination == model.destination { proxy.scrollTo(first, anchor: .top) }
            prependingHistory = false
        }
    }
    /// Mac: the window's top bar names the room, so its controls join that bar.
    private var deskRoomControls: some View {
        HStack(spacing: 2) {
            Button { searching.toggle(); if !searching { messageSearch = "" } } label: { Image(systemName: "magnifyingglass").topBarControl() }
                .accessibilityLabel(t("Search")).accessibilityIdentifier("room.search")
            GuDuuMenu { roomMenu } label: { Image(systemName: "ellipsis").topBarControl() }
                .accessibilityLabel(RoomCopy.text("Conversation details", language: language))
            Button { if let toggle = deskInfo?.toggle { toggle() } else { showDetails = true } } label: { Image(systemName: "sidebar.right").topBarControl() }
                .foregroundStyle(deskInfo?.shown == true ? TerminalTheme.accent : TerminalTheme.ink)
                .accessibilityLabel(AuthCopy.interface("Members", language: language))
                .accessibilityAddTraits(deskInfo?.shown == true ? .isSelected : []).accessibilityIdentifier("room.info")
        }.buttonStyle(.plain).foregroundStyle(TerminalTheme.ink)
    }
    @ViewBuilder private var roomMenu: some View {
        Button { showDetails = true } label: { Label(RoomCopy.text("Conversation details", language: language), systemImage: "info.circle") }
        Button { Task { await model.refresh() } } label: { Label(t("Refresh"), systemImage: "arrow.clockwise") }
    }
    private func roomHeader(_ room: HomeRoom) -> some View {
        VStack(spacing: 8) {
            if deskInfo == nil { HStack(spacing: 10) {
                if room.direct { HomePeerAvatar(model: model, room: room, size: 36) } else { Image(systemName: "number")
                    .font(.system(size: 19, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                    .frame(width: 36, height: 36)
                    .background(TerminalTheme.accent.opacity(0.07), in: RoundedRectangle(cornerRadius: 11)) }
                Button { showDetails = true } label: {
                    Text(room.title(me: model.userID)).font(Dawn.desktop ? Dawn.cardFigure : .system(size: TerminalTypography.readingSize(17), weight: .semibold))
                        .lineLimit(1).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                }.buttonStyle(.plain)
                Button { searching.toggle(); if !searching { messageSearch = "" } } label: {
                    Image(systemName: "magnifyingglass").frame(width: 44, height: 44)
                }.accessibilityLabel(t("Search"))
                GuDuuMenu { roomMenu } label: { Image(systemName: "ellipsis").frame(width: 44, height: 44) }
                .accessibilityLabel(RoomCopy.text("Conversation details", language: language))
            } }
            if searching {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField(SocialCopy.text("Search loaded messages", language: language), text: $messageSearch)
                    if !messageSearch.isEmpty {
                        Button { messageSearch = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                            .accessibilityLabel(t("Clear"))
                    }
                }.padding(12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            }
        }.padding(.horizontal, 20).padding(.bottom, 12)
            // Below the Mac top bar's fade.
            .padding(.top, deskInfo == nil ? 0 : 34)
            .foregroundStyle(TerminalTheme.ink)
    }
    private func message(_ value:String,own:Bool,label:String, reaction:String = "") -> some View {
        ConversationMessage(value: value, own: own, label: label, language: language, richText: model.currentRoom == nil, reaction: reaction)
    }
}

struct RoomConversationMessage: View {
    let event: NodeJSON
    let room: HomeRoom
    let model: HomeModel
    let language: String
    private var own: Bool { event["sender"].text == model.userID }
    private var text: String { ChannelMentionFormat.displayBody(event["content"]["body"].text) }
    private var avatar: Bool { room.isAvatar(event["sender"].text, me: model.userID) }
    var body: some View {
        HStack(alignment: .bottom, spacing: 0) {
            if own { Spacer(minLength: 0) }
            VStack(alignment: own ? .trailing : .leading, spacing: 6) {
                if !own && (!room.direct || avatar) {
                    Text(room.content("m.room.member", key: event["sender"].text)["displayname"].text.nonempty ?? event["sender"].text)
                        .font(.system(size: TerminalTypography.readingSize(12), weight: .medium)).foregroundStyle(TerminalTheme.accent).lineLimit(1)
                        .padding(.horizontal, 4)
                }
                if event["content"]["msgtype"].text == "m.audio" {
                    VoiceHistoryCard(content: event["content"], api: model.api, own: false)
                } else if ["m.image", "m.video", "m.file"].contains(event["content"]["msgtype"].text) {
                    RoomAttachmentCard(content: event["content"], api: model.api, roomID: room.id)
                } else if avatar {
                    // The same page-like layout, links and emphasis as a Main AI answer.
                    ConversationMessage(value: text, own: false, label: "", language: language, richText: true)
                } else {
                    HStack(alignment: .bottom, spacing: 0) {
                        if own { copyText }
                        RoomTextBubble(text: text, own: own)
                        if !own { copyText }
                    }.guduuContextMenu(touch: false) {
                        Button(HomeCopy.text("Copy", language: language), systemImage: "square.on.square") { UIPasteboard.general.string = text }
                        Button(HomeCopy.text("Share", language: language), systemImage: "square.and.arrow.up") { GuDuuShare.present([text]) }
                    }
                }
                if event["origin_server_ts"].number > 0 {
                    Text(Date(timeIntervalSince1970: event["origin_server_ts"].number / 1000), format: .dateTime.month(.abbreviated).day().hour().minute())
                        .roomMessageCaption()
                }
            }
            if !own && !avatar { Spacer(minLength: 0) }
        }.frame(maxWidth: .infinity, alignment: own ? .trailing : .leading)
    }
    private var copyText: some View { CopyButton(value: text, size: 14).blocksQuickMenu() }
}

/// Holds the place of a mentioned avatar's answer, where the answer will appear: its name and an
/// animated "Answering…". It shows while the server says the avatar is typing or this device waits on it.
struct AvatarAnswering: View {
    let room: HomeRoom
    let me: String
    let asked: Set<String>
    let language: String
    var body: some View {
        TimelineView(.periodic(from: .now, by: 5)) { context in
            let names = room.answeringAvatars(me: me, asked: asked, now: context.date)
            if !names.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(names.joined(separator: ", "))
                        .font(.system(size: TerminalTypography.readingSize(12), weight: .medium)).foregroundStyle(TerminalTheme.accent).lineLimit(1)
                        .padding(.horizontal, 4)
                    TerminalActivity(command: "avatar_answer", label: AuthCopy.text("Answering…", language: language), showsCommand: true)
                        .font(.system(size: TerminalTypography.readingSize(15))).foregroundStyle(TerminalTheme.secondary)
                        .padding(.horizontal, 15).padding(.vertical, 12)
                        .background(Duet.active ? TerminalTheme.selection : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Duet.active ? Duet.radius : 18))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityElement(children: .combine)
                .accessibilityLabel(AuthCopy.format("%@ is answering…", language: language, names.joined(separator: ", ")))
                .accessibilityIdentifier("room.avatar.answering")
            }
        }
    }
}

struct RoomTextBubble: View {
    let text: String
    let own: Bool
    var body: some View {
        Text(text).font(Duet.active ? Duet.body : Dawn.desktop ? Dawn.serif(max(19, TerminalTypography.readingSize(16))) : .system(size: TerminalTypography.readingSize(16))).lineSpacing(Duet.active ? 3 : Dawn.desktop ? 7 : 4).conversationText()
            .foregroundStyle(TerminalTheme.ink)
            .padding(.horizontal, Duet.active ? 14 : 15).padding(.vertical, 12)
            .background(own ? (Dawn.active ? TerminalTheme.selection : TerminalTheme.accent.opacity(0.10)) : Duet.active ? TerminalTheme.selection : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 18))
    }
}
extension View {
    func roomMessageCaption() -> some View { font(.system(size: 10)).foregroundStyle(.secondary).padding(.horizontal, 4) }
}

/// A message on its way, laid out like the sent message that replaces it: the state stands where
/// the time will be, so confirming delivery does not move the conversation.
struct RoomPendingMessage: View {
    let pending: HomePending
    let files: [String]
    let sending: Bool
    let language: String
    let refresh: () -> Void
    let retry: () -> Void
    private func t(_ key: String) -> String { HomeCopy.text(key, language: language) }
    var body: some View {
        HStack(alignment: .bottom, spacing: 0) {
            Spacer(minLength: 36)
            VStack(alignment: .trailing, spacing: 6) {
                ForEach(Array(files.enumerated()), id: \.offset) { _, name in
                    Label(name, systemImage: "paperclip").font(.footnote).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                if pending.audio != nil { Image(systemName: "waveform").foregroundStyle(.secondary) }
                else if !pending.text.isEmpty { RoomTextBubble(text: ChannelMentionFormat.displayBody(pending.text), own: true) }
                Text(t(sending ? "Sending…" : "Awaiting confirmation")).roomMessageCaption()
                if !sending {
                    Button(t("Refresh status"), action: refresh)
                    Button(t("Retry this message"), action: retry)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .trailing)
    }
}

/// Initial entry uses the bottom anchor. While following the newest message the viewport also stays on
/// the bottom through size changes, frame by frame as the keyboard rises, instead of jumping afterwards;
/// while someone reads earlier messages, size changes never move it.
struct ConversationInitialAnchor: ViewModifier {
    let openingSource: Bool
    var followLatest = false
    func body(content: Content) -> some View {
        if #available(iOS 18.0, *) {
            content.defaultScrollAnchor(openingSource ? .top : .bottom, for: .initialOffset)
                .defaultScrollAnchor(followLatest && !openingSource ? .bottom : nil, for: .sizeChanges)
                .defaultScrollAnchor(.top, for: .alignment)
        } else {
            content // Initial placement is handled by the explicit scroll task.
        }
    }
}

struct ConversationScrollTracking: ViewModifier {
    @Binding var followLatest: Bool
    @Binding var userScrolling: Bool
    @Binding var nearHistoryStart: Bool
    @Binding var atLatest: Bool
    @State private var height: CGFloat = 0
    /// The container excludes the header and composer, and the offset counts from under the header.
    static func reachesEnd(offset: CGFloat, container: CGFloat, top: CGFloat, content: CGFloat) -> Bool {
        offset + top + container >= content - 80
    }
    func body(content: Content) -> some View {
        if #available(iOS 18.0, *) {
            content.coordinateSpace(name: "conversationScroll").onScrollGeometryChange(for: Bool.self) { g in
                Self.reachesEnd(offset: g.contentOffset.y, container: g.containerSize.height, top: g.contentInsets.top, content: g.contentSize.height)
            } action: { _, bottom in
                atLatest = bottom
                if userScrolling { followLatest = bottom }
            }.onScrollGeometryChange(for: Bool.self) { g in
                g.contentOffset.y + g.contentInsets.top <= 60
            } action: { _, top in nearHistoryStart = top }
            .onScrollPhaseChange { _, phase in
                let wasUserScrolling = userScrolling
                userScrolling = phase != .idle && phase != .animating
                if wasUserScrolling && phase == .idle && atLatest { followLatest = true }
            }
        } else {
            content.coordinateSpace(name: "conversationScroll")
                .background(GeometryReader { g in
                    Color.clear.onAppear { height = g.size.height }.onChange(of: g.size.height) { _, h in height = h }
                })
                .onPreferenceChange(ConversationBottomKey.self) { bottom in
                    atLatest = bottom <= height + 80
                    if userScrolling { followLatest = atLatest }
                }
                .simultaneousGesture(DragGesture(minimumDistance: 8).onChanged { _ in userScrolling = true })
        }
    }
}

/// Publish only changes to the visible read target. Pixel offsets would otherwise
/// schedule receipt work repeatedly while scrolling through the same message.
struct ConversationReadPosition: Equatable {
    let destination: String
    let room: String?
    let latestID: String?

    func visible(bottom: CGFloat, height: CGFloat, tracking: Bool) -> Self? {
        guard tracking, height.isFinite, height > 0, bottom.isFinite,
              bottom > 0, bottom <= height + 1 else { return nil }
        return self
    }
}

struct ConversationReadPositionKey: PreferenceKey {
    static var defaultValue: ConversationReadPosition? { nil }
    static func reduce(value: inout ConversationReadPosition?, nextValue: () -> ConversationReadPosition?) {
        value = nextValue()
    }
}

struct ConversationBottomKey: PreferenceKey {
    static var defaultValue: CGFloat { .infinity }
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = nextValue() }
}


struct ChatFile: Identifiable {
    let turn: String
    let index: Int?
    let pdf: Bool
    let upload: Bool
    let value: NodeJSON
    var id: String { "\(turn)|\(index ?? -1)|\(pdf)|\(upload)|\(value["id"].text)" }
    var name: String {
        let name = value["name"].text
        guard upload && !value["original_available"].flag else { return name }
        return value["kind"].text == "image" ? (name as NSString).deletingPathExtension + ".jpg" : name + ".txt"
    }
    static func collect(_ turns: [NodeJSON]) -> [ChatFile] {
        var files: [ChatFile] = []
        for turn in turns.reversed() {
            func add(_ value: NodeJSON, index: Int? = nil, pdf: Bool = false, upload: Bool = false) {
                if !value["name"].text.isEmpty { files.append(ChatFile(turn: turn.turnID, index: index, pdf: pdf, upload: upload, value: value)) }
            }
            add(turn["generated_file"]); add(turn["exported_pdf"], pdf: true)
            for (index, item) in turn["file_bundle"].items.enumerated() {
                add(item["generated_file"], index: index); add(item["exported_pdf"], index: index, pdf: true)
            }
            for item in turn["attachments"].items where item["source_turn"].text.isEmpty { add(item, upload: true) }
        }
        return files
    }
    func verifiedBytes(_ response: NodeJSON, thread: String) throws -> Data {
        let item = response[upload ? "attachment_download" : "generated_download"]
        guard item["thread"].text == thread, item["name"].text == name else { throw AuthFailure.invalidResponse }
        if upload {
            guard item["id"].text == value["id"].text, item["encoding"].text == "base64" else { throw AuthFailure.invalidResponse }
        } else {
            guard item["turn"].text == turn, item["file_index"] == (index.map { .number(Double($0)) } ?? .null), item["digest"] == value["digest"] else { throw AuthFailure.invalidResponse }
        }
        let bytes: Data
        if item["encoding"].text == "base64" {
            guard let decoded = Data(base64Encoded: item["content"].text) else { throw AuthFailure.invalidResponse }
            bytes = decoded
        } else { bytes = Data(item["content"].text.utf8) }
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        guard bytes.count <= 8_000_000, Double(bytes.count) == item["size"].number, digest == item["digest"].text,
              (upload && !value["original_available"].flag) || (digest == value["digest"].text && Double(bytes.count) == value["size"].number) else { throw AuthFailure.invalidResponse }
        return bytes
    }
}

/// Caps automatic attachment previews so a long history (laid out eagerly on regular width)
/// does not download every attachment at once. Taps bypass it.
actor AttachmentPreviewGate {
    static let shared = AttachmentPreviewGate(limit: 2)
    private let limit: Int
    private var active = 0
    private var waiters: [CheckedContinuation<Void, Never>] = []
    init(limit: Int) { self.limit = limit }
    func acquire() async {
        if active < limit { active += 1; return }
        await withCheckedContinuation { waiters.append($0) }
    }
    func release() {
        if waiters.isEmpty { active = max(0, active - 1) } else { waiters.removeFirst().resume() }
    }
    var running: Int { active }
}

/// Original downloads stay scoped to the signed-in account and current thread.
struct ConversationFileCard: View {
    let model: HomeModel
    let file: ChatFile
    @State private var thumbnail: UIImage?
    @State private var fileURL: URL?
    @State private var previewURL: URL?
    @State private var directory: URL?
    @State private var reading = false
    @State private var failed = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var ext: String { (file.name as NSString).pathExtension.lowercased() }
    private var image: Bool { ["png", "jpg", "jpeg", "heic", "webp", "gif"].contains(ext) }
    private var video: Bool { ["mp4", "mov", "m4v", "wav"].contains(ext) }
    private var media: Bool { image || video }
    var body: some View {
        Button {
            Task {
                if fileURL == nil { await load() }
                previewURL = fileURL
            }
        } label: {
            VStack(alignment: .leading, spacing: 0) {
                ZStack {
                    TerminalTheme.accent.opacity(0.06)
                    if let thumbnail {
                        Image(uiImage: thumbnail).resizable().scaledToFit().padding(media ? 0 : 12)
                    } else {
                        VStack(spacing: 10) {
                            Image(systemName: video ? "play.rectangle" : image ? "photo" : "doc.text").font(.system(size: 28, weight: .light))
                            if reading { TerminalActivity(command: "preview", label: HomeCopy.text("Loading…", language: language)) }
                            else if failed { Image(systemName: "arrow.clockwise").font(.system(size: 14)) }
                            else if !media { Text(ext.uppercased()).font(.system(size: 12, design: .monospaced)) }
                        }.foregroundStyle(TerminalTheme.accent)
                    }
                    if video && thumbnail != nil {
                        Image(systemName: "play.fill").font(.system(size: 22)).foregroundStyle(.white)
                            .frame(width: 48, height: 48).background(.black.opacity(0.45), in: Circle())
                    }
                }.frame(height: media ? 174 : 128).frame(maxWidth: .infinity).clipped()
                Group {
                    HStack(spacing: 10) {
                        Image(systemName: "doc.text").foregroundStyle(TerminalTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(file.name).font(ChatCardFont.body(13, weight: .medium)).lineLimit(2)
                            Text(ext.uppercased() + " · " + ByteCountFormatter.string(fromByteCount: Int64(max(0, min(8_000_000, file.value["size"].number))), countStyle: .file))
                                .font(ChatCardFont.meta(10, mono: true)).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.system(size: 12, weight: .medium)).foregroundStyle(TerminalTheme.secondary)
                    }.padding(12)
                }
                if file.upload && !file.value["original_available"].flag {
                    Text(ChatToolsCopy.text("Saved copy; original unavailable.", language: language)).font(.caption).foregroundStyle(.secondary).padding(12)
                }
                if failed { GuDuuNotice(AuthCopy.text("Could not load attachment. Try again.", language: language)).padding(12) }
            }.frame(maxWidth: 290).background(TerminalTheme.panel)
                .clipShape(RoundedRectangle(cornerRadius: Duet.active ? Duet.radius : 12))
                .overlay(RoundedRectangle(cornerRadius: Duet.active ? Duet.radius : 12).stroke(Duet.active ? TerminalTheme.border : TerminalTheme.ink.opacity(0.1), lineWidth: Duet.active ? 0.6 : 1))
                .contentShape(RoundedRectangle(cornerRadius: Duet.active ? Duet.radius : 12))
        }.buttonStyle(.plain).disabled(reading)
        .accessibilityLabel(file.name + ", " + AttachmentCopy.text("Preview", language: language))
        .task(id: model.destination + file.id) {
            await AttachmentPreviewGate.shared.acquire()
            if !Task.isCancelled { await load() }
            await AttachmentPreviewGate.shared.release()
        }
        .filePreview($previewURL)
        .onDisappear { if previewURL == nil { cleanup() } }
        .onChange(of: previewURL) { _, value in if value == nil { cleanup(keepThumbnail: true) } }
    }
    private func cleanup(keepThumbnail: Bool = false) {
        if let directory { try? FileManager.default.removeItem(at: directory) }
        directory = nil; fileURL = nil
        if !keepThumbnail { thumbnail = nil }
    }
    @MainActor private func load() async {
        guard !reading, fileURL == nil else { return }
        reading = true; failed = false
        defer { reading = false }
        let thread = model.ai["thread"].text
        var body: [String: NodeJSON] = ["action": .string(file.upload ? "attachment_download" : "file_download"), "revision": model.ai["revision"], "thread": .string(thread)]
        if file.upload { body["id"] = file.value["id"] }
        else {
            body["turn"] = .string(file.turn)
            if let index = file.index { body["file_index"] = .number(Double(index)) }
            if file.pdf { body["variant"] = .string("pdf") }
        }
        do {
            let response = try await model.api.previewAttachment(body)
            try Task.checkCancellation()
            guard model.destination == "ai:" + thread else { return }
            let bytes = try file.verifiedBytes(response, thread: thread)
            let name = (file.name as NSString).lastPathComponent
            guard !name.isEmpty, name != ".", name != ".." else { throw AuthFailure.invalidResponse }
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-card-" + UUID().uuidString, isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            directory = folder
            let url = folder.appendingPathComponent(name)
            try bytes.write(to: url, options: [.atomic, .completeFileProtection])
            fileURL = url
            if image {
                // Decode and downscale off the main thread.
                let decoded = await Task.detached(priority: .utility) { UIImage(data: bytes)?.preparingThumbnail(of: CGSize(width: 580, height: 348)) }.value
                try Task.checkCancellation()
                guard model.destination == "ai:" + thread else { cleanup(); return }
                thumbnail = decoded
            } else {
                let request = QLThumbnailGenerator.Request(fileAt: url, size: CGSize(width: 580, height: 348), scale: 1, representationTypes: .thumbnail)
                let thumbnailData: Data? = await withCheckedContinuation { continuation in
                    QLThumbnailGenerator.shared.generateBestRepresentation(for: request) { @Sendable representation, _ in
                        continuation.resume(returning: representation?.uiImage.pngData())
                    }
                }
                try Task.checkCancellation()
                guard model.destination == "ai:" + thread else { cleanup(); return }
                thumbnail = thumbnailData.flatMap { UIImage(data: $0) }
            }
        } catch { cleanup(); failed = !Task.isCancelled }
    }
}


struct RoomAttachmentCard: View {
    let content: NodeJSON
    let api: HomeAPI
    let roomID: String
    /// One line in a list of files; pictures keep their name instead of a tile.
    var compact = false
    @State private var thumbnail: UIImage?
    @State private var previewURL: URL?
    @State private var directory: URL?
    @State private var download: Task<Void,Never>?
    @State private var loading = false
    @State private var error: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var kind: String { content["msgtype"].text }
    private var media: Bool { kind == "m.image" || kind == "m.video" }
    private var filename: String { content["filename"].text.nonempty ?? content["body"].text }
    private var ext: String { (filename as NSString).pathExtension.lowercased() }
    private var info: NodeJSON { content["info"] }
    private var symbol: String {
        if kind == "m.image" { return "photo" }
        if kind == "m.video" { return "video" }
        if ["wav", "mp3", "m4a", "aac"].contains(ext) { return "waveform" }
        return ext == "zip" ? "doc.zipper" : "doc"
    }
    /// What may load without a tap: the sender's small preview, or an image of up to 4 MB.
    static func automaticPreview(_ content: NodeJSON) -> String? {
        let info = content["info"]
        if !info["thumbnail_url"].text.isEmpty, info["thumbnail_info"]["size"].number <= Double(ComposerFile.limit) { return info["thumbnail_url"].text }
        guard content["msgtype"].text == "m.image", info["size"].number > 0, info["size"].number <= Double(ComposerFile.limit) else { return nil }
        return content["url"].text.nonempty
    }
    var body: some View {
        VStack(alignment:.leading,spacing:8) {
            Button { download = Task { await open() } } label: { if compact { line } else if media { tile } else { row } }
                .buttonStyle(.plain).disabled(loading).accessibilityLabel(filename)
            if let error { Text(error).font(.caption).foregroundStyle(.secondary) }
        }.filePreview($previewURL)
            .task(id: content["url"].text) { await loadThumbnail() }
            .onChange(of:previewURL) { _, url in
                if url == nil, let directory { try? FileManager.default.removeItem(at:directory); self.directory = nil }
            }
            .onDisappear { download?.cancel(); if previewURL == nil, let directory { try? FileManager.default.removeItem(at:directory) } }
    }
    private var line: some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).foregroundStyle(TerminalTheme.accent)
            Text(filename).lineLimit(1).truncationMode(.middle)
            Spacer(minLength: 0)
            if loading { TerminalLoading() }
        }.frame(minHeight: 32).contentShape(Rectangle())
    }
    private var row: some View {
        HStack(spacing:12) {
            Image(systemName:symbol)
            Text(content["body"].text).lineLimit(2)
            Spacer()
            if loading { TerminalLoading() } else { Image(systemName:"arrow.down.circle") }
        }.padding(14).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Duet.active ? Duet.radius : 12))
    }
    private var tile: some View {
        let size = RoomMedia.tile(width: info["w"].number, height: info["h"].number)
        return ZStack {
            TerminalTheme.panel
            if let thumbnail { Image(uiImage: thumbnail).resizable().scaledToFill().frame(width: size.width, height: size.height) }
            else if kind == "m.image" { Image(systemName: symbol).font(.system(size: 28, weight: .light)).foregroundStyle(TerminalTheme.accent) }
            if loading { TerminalLoading().padding(12).background(.black.opacity(0.45), in: Circle()) }
            else if kind == "m.video" {
                Image(systemName: "play.fill").font(.system(size: 20)).foregroundStyle(.white)
                    .frame(width: 48, height: 48).background(.black.opacity(0.45), in: Circle())
            }
        }.frame(width: size.width, height: size.height)
            .overlay(alignment: .bottomTrailing) {
                if let badge { Text(badge).font(.system(size: 11, weight: .medium)).monospacedDigit().foregroundStyle(.white)
                    .padding(.horizontal, 6).padding(.vertical, 3).background(.black.opacity(0.5), in: Capsule()).padding(8) }
            }
            .clipShape(RoundedRectangle(cornerRadius: 12)).contentShape(RoundedRectangle(cornerRadius: 12))
    }
    private var badge: String? {
        if kind == "m.image" { return ext == "gif" ? "GIF" : nil }
        let milliseconds = info["duration"].number
        guard milliseconds.isFinite, milliseconds > 0, milliseconds <= 86_400_000 else { return nil }
        let seconds = Int((milliseconds / 1000).rounded())
        return String(format: "%d:%02d", seconds / 60, seconds % 60)
    }
    private func loadThumbnail() async {
        guard media, !compact, thumbnail == nil, let uri = Self.automaticPreview(content) else { return }
        await AttachmentPreviewGate.shared.acquire()
        if !Task.isCancelled, let bytes = try? await api.previewMedia(uri: uri, room: roomID), !Task.isCancelled {
            // Decode and downscale off the main thread. A failure leaves the tile tappable.
            let image = await Task.detached(priority: .utility) { RoomMedia.downsample(bytes, side: RoomMedia.thumbnailSide) }.value
            if !Task.isCancelled { thumbnail = image }
        }
        await AttachmentPreviewGate.shared.release()
    }
    private func open() async {
        loading = true; defer { loading = false }
        do {
            // Refuse a declared oversize file before any download.
            guard info["size"].number <= Double(HomeAPI.mediaLimit) else { throw NodeFailure(status:413,code:"ATTACHMENT_SIZE_ROOM") }
            let bytes = try await api.previewMedia(uri: content["url"].text, room: roomID)
            try Task.checkCancellation()
            let name = filename
            guard !bytes.isEmpty, (name as NSString).lastPathComponent == name, name != ".", name != "..", !name.isEmpty else { throw AuthFailure.invalidResponse }
            try ComposerFile.validate(name:name,data:bytes,room:true)
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
            let file = folder.appendingPathComponent(name)
            try bytes.write(to:file,options:.completeFileProtection)
            directory = folder; previewURL = file; error = nil
        } catch {
            if let code = (error as? NodeFailure)?.code, code.hasPrefix("ATTACHMENT_") { self.error = AttachmentCopy.text(code, language: language) }
            else { self.error = AuthCopy.text("Could not load attachment. Try again.", language: language) }
        }
    }
}

struct ConversationSourcePosition: Equatable {
    let turn: String
    let top: CGFloat
    let bottom: CGFloat
}
struct ConversationSourcePositionKey: PreferenceKey {
    static var defaultValue: ConversationSourcePosition? { nil }
    static func reduce(value: inout ConversationSourcePosition?, nextValue: () -> ConversationSourcePosition?) {
        if let next = nextValue() { value = next }
    }
}
