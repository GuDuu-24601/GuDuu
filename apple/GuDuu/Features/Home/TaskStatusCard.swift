// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Observation


/// Provider-reported task receipts only. Missing/invalid usage never disables Stop.
struct TaskUsageSnapshot {
    let input: Double
    let output: Double
    let total: Double
    let legacy: Double
    let unknown: Int
    let historicalGap: Bool
    let complete: Bool
    static func parse(_ value: NodeJSON) -> Self? {
        guard value["version"] == .number(1), value["scope"].text == "plan_and_execution",
              value["coverage"].text == "recorded_task_receipts_only",
              case .bool(let gap) = value["historical_gap"], case .bool(let complete) = value["complete"] else { return nil }
        let fields = ["known_input_tokens","known_output_tokens","known_total_tokens","known_cached_input_tokens","legacy_total_tokens","reported_receipts","unknown_receipts"]
        guard fields.allSatisfy({ if case .number(let n) = value[$0] { return n.isFinite && n >= 0 && n <= 1_000_000_000_000 && n.rounded() == n }; return false }),
              value["known_input_tokens"].number + value["known_output_tokens"].number + value["legacy_total_tokens"].number == value["known_total_tokens"].number,
              value["known_cached_input_tokens"].number <= value["known_input_tokens"].number,
              !complete || (!gap && value["unknown_receipts"].number == 0) else { return nil }
        return Self(input:value["known_input_tokens"].number, output:value["known_output_tokens"].number,
                    total:value["known_total_tokens"].number, legacy:value["legacy_total_tokens"].number,
                    unknown:Int(value["unknown_receipts"].number), historicalGap:gap, complete:complete)
    }
}

/// Projection of the existing channel-ai contract. No new task/executor storage.
struct TaskStatusSnapshot {
    let raw: NodeJSON
    let execution: NodeJSON
    let sourceTurn: String?
    let checkedAt: Date
    static let states: Set<String> = ["preparing", "ready", "running", "delivered", "accepted", "uncertain", "expired", "stopping", "stopped", "stop_unknown", "paused", "budget", "waiting"]
    static let codes = states.union(["continuing", "waiting_auth", "service_unavailable", "budget_confirmation"])
    static func id(_ value: String) -> Bool { value.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil }
    static func parse(_ raw: NodeJSON, source: String?, now: Date = Date()) throws -> Self {
        guard case .bool = raw["can_manage"], case .bool = raw["personal"],
              id(raw["revision"].text), case .array = raw["turns"], raw["turns"].items.count <= 100 else { throw AuthFailure.invalidResponse }
        let turn = source.flatMap { source in raw["turns"].items.first { $0["id"].text == source } }
        if source != nil && turn == nil { throw AuthFailure.invalidResponse }
        let execution = raw["execution"]
        if execution != .null {
            guard id(execution["turn_id"].text), states.contains(execution["state"].text),
                  case .bool = execution["can_continue"] else { throw AuthFailure.invalidResponse }
            if let source {
                let expected = turn?["semantic_target"].text.nonempty ?? source
                guard execution["turn_id"].text == expected else { throw AuthFailure.invalidResponse }
            }
            let observation = execution["observation"]
            if observation != .null {
                guard observation["version"] == .number(1), observation["task"] == execution["turn_id"],
                      observation["revision"] == execution["task_revision"],
                      codes.contains(observation["code"].text), observation["sequence"].number >= 0,
                      case .array = observation["events"], observation["events"].items.count <= 128 else { throw AuthFailure.invalidResponse }
            }
            if execution["agent"] != .null {
                guard case .number(let count) = execution["agent"]["completed_steps"], count.isFinite,
                      count >= 0, count <= 1_000_000, count.rounded() == count,
                      execution["agent"]["reason"].text.count <= 10000 else { throw AuthFailure.invalidResponse }
            }
            guard execution["run"]["steps"].items.count <= 100, execution["artifacts"].items.count <= 100 else { throw AuthFailure.invalidResponse }
        }
        return Self(raw: raw, execution: execution, sourceTurn: source, checkedAt: now)
    }
    var needsCredentialRefresh: Bool {
        manageable && (["ready", "running"].contains(execution["state"].text) ||
            execution["state"].text == "paused" && execution["waiting"]["kind"].text == "authentication")
    }
    var taskID: String { execution["turn_id"].text }
    var hasTask: Bool { execution != .null || planningTurn["result"]["plan"] != .null || planningTurn["budget_quote"] != .null }
    var revision: String { execution["task_revision"].text }
    var planningTurn: NodeJSON {
        if let sourceTurn { return raw["turns"].items.first { $0["id"].text == sourceTurn } ?? .null }
        return raw["turns"].items.last ?? .null
    }
    var planning: Bool { execution == .null && planningTurn["budget_quote"] != .null }
    var quote: NodeJSON { (planning ? planningTurn : execution)["budget_quote"]["quote"] }
    var budgetRevision: String { planning ? planningTurn["budget_revision"].text : revision }
    var budgetTurn: String { planning ? planningTurn["id"].text : taskID }
    var manageable: Bool { raw["personal"].flag && raw["can_manage"].flag }
    var canStop: Bool { manageable && !taskID.isEmpty && ["ready", "running", "paused", "waiting", "budget", "uncertain"].contains(execution["state"].text) }
    var canContinue: Bool { manageable && execution["can_continue"].flag && !["uncertain", "stop_unknown"].contains(code) }
    var code: String {
        if quote != .null { return "budget_confirmation" }
        if execution == .null {
            switch planningTurn["status"].text {
            case "uncertain": return "uncertain"
            case "running": return "preparing"
            case "discarded": return "expired"
            default: return "planning"
            }
        }
        if execution["waiting"]["kind"].text == "receipt" && execution["observation"]["code"].text != "stop_unknown" { return "uncertain" }
        return execution["observation"]["code"].text.nonempty ?? (execution["agent"] != .null && execution["state"].text == "ready" ? "continuing" : execution["state"].text)
    }
    var goal: String {
        let turn = raw["turns"].items.first { $0["id"].text == taskID } ?? planningTurn
        return turn["result"]["plan"]["goal"].text.nonempty ?? AuthCopy.text("任務進度", language: AuthCopy.language)
    }
    var reason: String {
        let message = execution["agent"]["reason"].text
        if message == AuthCopy.text("下一次檢查的最大預留會超過啟動預算的15%上限，已有成果保留；不會自動追加預算。", language: AuthCopy.language) {
            return AuthCopy.text("複核已達到本輪安全上限，任務已暫停以避免反復消耗。已有成果保留，請檢查成果或補充具體要求。", language: AuthCopy.language)
        }
        return message
    }
    var usage: TaskUsageSnapshot? { TaskUsageSnapshot.parse((execution == .null ? planningTurn : execution)["usage"]) }
    var steps: [NodeJSON] { execution["run"]["steps"].items }
    var validQuote: Bool {
        guard Self.id(quote["id"].text), Self.id(quote["revision"].text), Self.id(budgetRevision), Self.id(budgetTurn),
              case .bool = quote["additional"] else { return false }
        return ["minimum","maximum","available","periodLimit","spent","approved","expiresAt"].allSatisfy {
            if case .number(let value) = quote[$0] { return value.isFinite && value >= 0 }; return false
        } && quote["minimum"].number <= quote["maximum"].number
    }
}

@MainActor @Observable
final class TaskStatusController {
    let api: HomeAPI
    let room: String
    let source: String?
    var snapshot: TaskStatusSnapshot?
    var notice: String?
    var reading = false
    private(set) var backgroundRead = false
    var showsReadProgress: Bool { reading && (!backgroundRead || snapshot == nil) }
    var refreshDelay: Duration {
        guard fresh, let snapshot else { return .seconds(30) }
        return ["planning", "preparing", "continuing", "running", "stopping"].contains(snapshot.code) ? .seconds(10) : .seconds(60)
    }
    var mutating = false
    var fresh = false
    var mutationUnknown = false
    var supportCode: String?
    var operationNotice: String?
    var operationSupport: String?
    private var generation = 0
    private let didRead: (@MainActor (NodeJSON?) -> Void)?
    init(api: HomeAPI, room: String, source: String?, cached: NodeJSON? = nil, didRead: (@MainActor (NodeJSON?) -> Void)? = nil) {
        self.api = api; self.room = room; self.source = source; self.didRead = didRead
        if let cached { snapshot = try? TaskStatusSnapshot.parse(cached, source: source) }
    }
    var actionable: Bool { fresh && !reading && !mutating && !mutationUnknown && snapshot?.manageable == true }
    func invalidate() {
        generation += 1; fresh = false; reading = false
        if mutating { mutationUnknown = true; mutating = false; notice = AuthCopy.text("操作被中斷，結果待核對；不會自動重發。", language: AuthCopy.language) }
    }
    private func request(_ body: [String: NodeJSON]? = nil, latest: Bool = false) async throws -> TaskStatusSnapshot {
        guard room.hasPrefix("!"), room.count <= 255, source == nil || TaskStatusSnapshot.id(source!) else { throw AuthFailure.invalidResponse }
        let path = "/organizations/api/v1/workspace/channel-ai"
        var query = [URLQueryItem(name: "room_id", value: room), URLQueryItem(name: "channel", value: room)]
        if let source, !latest { query.append(URLQueryItem(name: "source_turn", value: source)) }
        var payload = body ?? [:]
        if body != nil { payload["room_id"] = .string(room); payload["channel"] = .string(room); payload["consent"] = .bool(true) }
        let raw = try await api.request(path, query: body == nil ? query : [], method: body == nil ? "GET" : "POST", body: body == nil ? nil : .object(payload))
        return try TaskStatusSnapshot.parse(raw, source: body == nil && !latest ? source : nil)
    }
    func refresh(background: Bool = false) async {
        guard !reading, !mutating else { return }
        generation += 1; let epoch = generation; backgroundRead = background; reading = true
        defer { if generation == epoch { reading = false } }
        do {
            let result = try await request()
            guard generation == epoch, !Task.isCancelled else { return }
            snapshot = result; fresh = true; didRead?(result.raw)
            if mutationUnknown && ["stopped","stop_unknown","delivered","accepted"].contains(result.code) { mutationUnknown = false; operationNotice = nil; operationSupport = nil }
            // A status read is not proof that an uncertain mutation did not run.
            if !mutationUnknown { notice = nil; supportCode = nil }
        } catch {
            guard generation == epoch, !Task.isCancelled else { return }
            fresh = false
            if let failure = error as? NodeFailure, [401,403,404].contains(failure.status) { snapshot = nil; didRead?(nil) }
            supportCode = (error as? NodeFailure).map { "HTTP \($0.status) · \($0.code)" }
            notice = Self.message(error)
        }
    }
    /// Explicit recovery of the same canonical event; the server deduplicates by event ID.
    func recover(event: String) async {
        guard !reading, !mutating, !mutationUnknown, source != nil, event.hasPrefix("$"), event.count <= 255 else { return }
        await refresh()
        if fresh { return }
        guard supportCode == "HTTP 409 · TASK_CHANGED" else { return }
        mutating = true; generation += 1; let epoch = generation
        defer { if generation == epoch { mutating = false } }
        do {
            _ = try await request(["action":.string("natural"),"event":.string(event)])
            let updated = try await request()
            guard generation == epoch, !Task.isCancelled else { return }
            snapshot = updated; fresh = true; notice = nil; supportCode = nil; operationNotice = nil; operationSupport = nil
        } catch {
            guard generation == epoch else { return }
            mutationUnknown = !((error as? NodeFailure)?.definitive ?? false)
            supportCode = (error as? NodeFailure).map { "HTTP \($0.status) · \($0.code)" }
            operationSupport = Self.diagnostic(error)
            operationNotice = (error as? NodeFailure)?.code == "TASK_CHANGED" ? AuthCopy.text("原請求已過期或狀態發生變化。請在主 AI 對話中明確繼續原任務；不會自動重發。", language: AuthCopy.language) : AuthCopy.text("恢復操作未確認，不會自動重發。", language: AuthCopy.language)
        }
    }
    static func diagnostic(_ error: Error) -> String {
        if let failure = error as? NodeFailure { return "HTTP \(failure.status) · \(failure.code)" }
        let value = error as NSError
        return "\(value.domain) · \(value.code)"
    }
    static func message(_ error: Error) -> String {
        if let failure = error as? NodeFailure {
            switch failure.status {
            case 401: return AuthCopy.text("登錄需要續期，請重新連接後核對任務。", language: AuthCopy.language)
            case 403,404: return AuthCopy.text("當前無法訪問此任務，請核對帳號和頻道權限。", language: AuthCopy.language)
            case 409: return AuthCopy.text("任務已發生變化，請重新核對狀態後操作。", language: AuthCopy.language)
            case 429: return AuthCopy.text("請求過於頻繁，請稍後核對狀態。", language: AuthCopy.language)
            default: return AuthCopy.text("任務服務暫不可用，不能據此判定任務已停止或完成。", language: AuthCopy.language)
            }
        }
        return AuthCopy.text("暫時無法核對任務狀態。以下僅為最後確認的記錄，不會重發任務。", language: AuthCopy.language)
    }
    /// Existing stop and budget APIs only. Never dispatch from polling or startup.
    func perform(_ action: String) async {
        guard actionable, let old = snapshot else { return }
        let allowed = action == "stop" ? old.canStop :
            ["agent_budget_confirm","agent_budget_refresh","task_budget_confirm","task_budget_refresh","task_budget_cancel"].contains(action) && old.validQuote
        guard allowed else { return }
        mutating = true; fresh = false; generation += 1; let epoch = generation
        var posted = false
        defer { if generation == epoch { mutating = false } }
        do {
            // A historical card must never control the channel's newer task.
            let latest = try await request(latest: true)
            guard epoch == generation, !Task.isCancelled, latest.manageable,
                  latest.taskID == old.taskID, (action == "stop" || latest.revision == old.revision),
                  !old.planning || latest.budgetTurn == old.budgetTurn else { throw NodeFailure(status:409,code:"TASK_CHANGED") }
            if action == "stop" { guard latest.canStop else { throw NodeFailure(status:409,code:"TASK_CHANGED") } }
            var body: [String:NodeJSON] = ["action":.string(action),"turn_id":.string(action == "stop" ? old.taskID : old.budgetTurn)]
            if action != "stop" {
                guard latest.validQuote, latest.budgetRevision == old.budgetRevision, latest.quote == old.quote,
                      action.hasPrefix(old.planning ? "task_" : "agent_") else { throw NodeFailure(status:409,code:"TASK_CHANGED") }
                body["task_revision"] = .string(old.budgetRevision)
                if action.hasSuffix("confirm") {
                    guard old.quote["expiresAt"].number > Date().timeIntervalSince1970 * 1000,
                          old.quote["maximum"].number <= old.quote["available"].number else { throw NodeFailure(status:409,code:"QUOTE_EXPIRED") }
                    body["quote_id"] = old.quote["id"]; body["quote_revision"] = old.quote["revision"]
                }
            }
            posted = true
            _ = try await request(body)
            // Always return to the original source after the mutation response.
            let updated = try await request()
            guard epoch == generation, !Task.isCancelled else { return }
            snapshot = updated; fresh = true; notice = nil; operationNotice = nil; operationSupport = nil
        } catch {
            guard epoch == generation else { return }
            mutationUnknown = posted && !((error as? NodeFailure)?.definitive ?? false)
            operationSupport = Self.diagnostic(error)
            if mutationUnknown { operationNotice = AuthCopy.text("操作結果待核對，未自動重發。請查看最新狀態；不要重複提交同一操作。", language: AuthCopy.language) }
            else { notice = Self.message(error) }
            if let failure = error as? NodeFailure, [401,403,404].contains(failure.status) { snapshot = nil }
        }
    }
}

/// A width/font-dependent envelope, never sized from asynchronously loaded data.
struct TaskCardFooterBounds: PreferenceKey {
    static let defaultValue: CGRect = .zero
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let next = nextValue()
        if !next.isEmpty { value = next }
    }
}

struct TaskCardSummaryLayout: Layout {
    var scale: CGFloat
    static func height(width: CGFloat, scale: CGFloat) -> CGFloat {
        // Header, title, status, preview, usage, divider, two complete button rows.
        ((width < 440 ? 333 : 277) + (scale > 1.5 ? 44 : 0)) * scale
    }
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 600
        return CGSize(width: width, height: Self.height(width: width, scale: scale))
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for view in subviews { view.place(at: bounds.origin, anchor: .topLeading, proposal: ProposedViewSize(bounds.size)) }
    }
}

struct LiveTaskStatusCard: View {
    let model: HomeModel
    let title: String
    let canCompose: Bool
    let event: String?
    @State private var controller: TaskStatusController
    @ScaledMetric(relativeTo: .body) private var summaryScale: CGFloat = 1
    @State private var showDetails = false
    @State private var expanded = false
    @State private var confirmStop = false
    @State private var reasonExpanded = false
    @State private var supplement = false
    @State private var instruction = ""
    @Environment(\.scenePhase) private var scenePhase
    init(model: HomeModel, room: String, source: String? = nil, title: String = AuthCopy.text("任務進度", language: AuthCopy.language), canCompose: Bool = false, event: String? = nil) {
        self.model = model; self.title = title; self.canCompose = canCompose; self.event = event
        _controller = State(initialValue: TaskStatusController(api: model.api, room: room, source: source,
            cached: model.cachedTask(room: room, source: source),
            didRead: { [weak model] value in model?.cacheTask(value, room: room, source: source) }))
    }
    private var snapshot: TaskStatusSnapshot? { controller.snapshot }
    private var labels: [String:String] { ["planning":AuthCopy.text("請求已送達 · 尚未確認執行", language: AuthCopy.language), "preparing":AuthCopy.text("正在準備執行", language: AuthCopy.language), "ready":AuthCopy.text("等待繼續執行", language: AuthCopy.language), "continuing":AuthCopy.text("正在服務端推進", language: AuthCopy.language), "running":AuthCopy.text("正在執行", language: AuthCopy.language), "paused":AuthCopy.text("已暫停 · 等待繼續", language: AuthCopy.language), "budget":AuthCopy.text("已到運行上限 · 進度已保存", language: AuthCopy.language), "budget_confirmation":AuthCopy.text("已暫停 · 服務用量限制待處理", language: AuthCopy.language), "waiting":AuthCopy.text("已暫停 · 需要補充信息", language: AuthCopy.language), "waiting_auth":AuthCopy.text("等待登錄續期", language: AuthCopy.language), "service_unavailable":AuthCopy.text("任務服務暫不可用", language: AuthCopy.language), "stopping":AuthCopy.text("正在停止 · 等待操作回執", language: AuthCopy.language), "stopped":AuthCopy.text("本次執行已停止", language: AuthCopy.language), "stop_unknown":AuthCopy.text("停止結果待核對", language: AuthCopy.language), "uncertain":AuthCopy.text("執行結果待核對", language: AuthCopy.language), "expired":AuthCopy.text("本次執行授權已過期", language: AuthCopy.language), "delivered":AuthCopy.text("成果已交付 · 等待你檢查", language: AuthCopy.language), "accepted":AuthCopy.text("你已驗收通過", language: AuthCopy.language)] }
    var body: some View {
        Group {
            if controller.source != nil || snapshot?.hasTask == true { taskCard }
            else { Color.clear.frame(height: 0).accessibilityHidden(true) }
        }
        .task(id:scenePhase) {
            guard scenePhase == .active else { controller.invalidate(); return }
            repeat {
                await controller.refresh(background: true)
                if controller.source == nil, !Task.isCancelled {
                    model.channelAITurns[controller.room] = controller.snapshot?.raw["turns"].items ?? []
                }
                do { try await Task.sleep(for:controller.refreshDelay) } catch { break }
            } while !Task.isCancelled
        }
        .onDisappear { controller.invalidate() }
        .sheet(isPresented:$supplement) { supplementSheet }
        .sheet(isPresented: $showDetails) {
            NavigationStack {
                ScrollView { cardContent.padding(20) }
                    .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
                    .guduuSheetBar(title) {
                        Button(AuthCopy.text("Close", language: AuthCopy.language)) { showDetails = false }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
                    }
            }.tint(TerminalTheme.accent).modifier(AuthAppearance())
        }
    }
    private var taskCard: some View {
        TaskCardSummaryLayout(scale: summaryScale) {
            GeometryReader { geometry in summaryContent(narrow: geometry.size.width < 440) }
        }
        .chatCard(legacyRadius: 13)
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
        .coordinateSpace(name: "task.summary")
        .accessibilityIdentifier("task.live.card")
    }
    private func openDetails() {
        expanded = true; reasonExpanded = true; showDetails = true
    }
    private var summaryStatus: String {
        if controller.mutating { return AuthCopy.text("正在提交操作 · 等待確認", language: AuthCopy.language) }
        if let snapshot { return labels[snapshot.code] ?? AuthCopy.text("狀態待核對", language: AuthCopy.language) }
        return AuthCopy.text(controller.notice == nil ? "正在核對任務狀態" : "任務狀態暫不可讀取", language: AuthCopy.language)
    }
    private func summaryContent(narrow: Bool) -> some View {
        let scale = summaryScale
        return VStack(alignment: .leading, spacing: 8 * scale) {
            HStack {
                Label(AuthCopy.text("任務進度", language: AuthCopy.language), systemImage: "checklist")
                Spacer()
                if controller.fresh, let checked = snapshot?.checkedAt { Text(checked, style: .time) }
                else if snapshot != nil { Image(systemName: "clock").accessibilityLabel(AuthCopy.text("狀態待核對 · 以下為最後確認記錄", language: AuthCopy.language)) }
            }.font(.system(size: 13 * scale)).foregroundStyle(TerminalTheme.secondary)
                .frame(height: 16 * scale, alignment: .top)
            Text(title == AuthCopy.text("任務進度", language: AuthCopy.language) ? snapshot?.goal ?? title : title)
                .font(.system(size: 16 * scale, weight: .semibold)).lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading).frame(height: 40 * scale, alignment: .top)
            Text(summaryStatus).font(.system(size: 14 * scale, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                .lineLimit(narrow ? 2 : 1).frame(height: (narrow ? 40 : 20) * scale, alignment: .top)
            Group {
                if let preview = controller.operationNotice ?? controller.notice ?? snapshot?.reason, !preview.isEmpty {
                    Text(preview).font(.system(size: 14 * scale)).lineSpacing(2 * scale)
                        .lineLimit(narrow ? 3 : 2)
                        .foregroundStyle(controller.notice != nil || controller.operationNotice != nil ? TerminalTheme.error : TerminalTheme.ink)
                } else if snapshot == nil {
                    VStack(alignment: .leading, spacing: 6 * scale) {
                        ForEach(0..<(narrow ? 3 : 2), id: \.self) { _ in
                            RoundedRectangle(cornerRadius: 3).fill(TerminalTheme.ink.opacity(0.06)).frame(height: 12 * scale)
                        }
                    }.accessibilityHidden(true)
                } else { Color.clear }
            }.frame(maxWidth: .infinity, alignment: .topLeading).frame(height: (narrow ? 60 : 40) * scale, alignment: .top)
            Text(snapshot?.usage.map { AuthCopy.format("Recorded %@ tokens", language: AuthCopy.language, $0.total.formatted()) } ?? AuthCopy.text("Token 用量暫未覈實", language: AuthCopy.language))
                .font(.system(size: 13 * scale)).foregroundStyle(TerminalTheme.secondary)
                .lineLimit(narrow ? 2 : 1).frame(height: (narrow ? 32 : 16) * scale, alignment: .top)
            Color.clear.frame(height: scale)
            HStack(spacing: 9 * scale) {
                Button { openDetails() } label: {
                    Text(AuthCopy.text("查看進度", language: AuthCopy.language))
                }.buttonStyle(TaskSummaryActionStyle(scale: scale)).accessibilityIdentifier("task.summary.details")
                Button(controller.showsReadProgress ? AuthCopy.text("讀取中…", language: AuthCopy.language) : AuthCopy.text("核對狀態", language: AuthCopy.language)) {
                    Task { await controller.refresh() }
                }.buttonStyle(TaskSummaryActionStyle(scale: scale)).disabled(controller.reading || controller.mutating)
            }.frame(height: 44 * scale)
            Group {
                if let value = snapshot { actionButtons(value).disabled(!controller.actionable) }
                else { Color.clear }
            }.frame(maxWidth: .infinity, alignment: .leading).frame(height: (scale > 1.5 ? 88 : 44) * scale)
                .background(GeometryReader { geometry in
                    Color.clear.preference(key: TaskCardFooterBounds.self, value: geometry.frame(in: .named("task.summary")))
                })
                .accessibilityIdentifier("task.summary.actions")
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var cardContent: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack {
                Label(AuthCopy.text("任務進度", language: AuthCopy.language), systemImage: "checklist").font(ChatCardFont.meta(13))
                Spacer()
                if controller.fresh, let checked = snapshot?.checkedAt { Text(checked, style:.time).font(ChatCardFont.meta(11, mono: true)) }
            }.foregroundStyle(.secondary)
            Text(title == AuthCopy.text("任務進度", language: AuthCopy.language) ? snapshot?.goal ?? title : title).font(ChatCardFont.title(16)).lineLimit(3)
            Label(controller.mutating ? AuthCopy.text("正在提交操作 · 等待確認", language: AuthCopy.language) : controller.fresh ? labels[snapshot?.code ?? ""] ?? AuthCopy.text("狀態待核對", language: AuthCopy.language) : snapshot == nil ? (controller.notice == nil ? AuthCopy.text("正在核對任務狀態", language: AuthCopy.language) : AuthCopy.text("任務狀態暫不可讀取", language: AuthCopy.language)) : AuthCopy.text("狀態待核對 · 以下為最後確認記錄", language: AuthCopy.language), systemImage: controller.fresh && snapshot?.code == "accepted" ? "checkmark.circle" : "circle.dotted")
                .font(ChatCardFont.body(14, weight: .medium)).foregroundStyle(TerminalTheme.accent).fixedSize(horizontal:false,vertical:true)
            if let reason = snapshot?.reason, !reason.isEmpty {
                Text(reason).font(ChatCardFont.body(14)).lineSpacing(4)
                    .lineLimit(!reasonExpanded && (reason.count > 140 || reason.filter({ $0 == "\n" }).count > 2) ? 3 : nil).textSelection(.enabled)
                if reason.count > 140 || reason.filter({ $0 == "\n" }).count > 2 {
                    Button(reasonExpanded ? AuthCopy.text("收起說明", language: AuthCopy.language) : AuthCopy.text("展開說明", language: AuthCopy.language)) { reasonExpanded.toggle() }
                        .font(ChatCardFont.meta(13)).foregroundStyle(TerminalTheme.accent).buttonStyle(.plain)
                }
            }
            if let notice = controller.notice { Text(notice).font(.footnote).foregroundStyle(TerminalTheme.error).fixedSize(horizontal:false,vertical:true) }
            if let operation = controller.operationNotice { Text(operation).font(ChatCardFont.body(14)).foregroundStyle(TerminalTheme.error) }
            if let support = controller.operationSupport ?? controller.supportCode {
                GuDuuDisclosure(AuthCopy.text("問題詳情", language: AuthCopy.language)) { Text(support).font(ChatCardFont.meta(11, mono: true)).textSelection(.enabled) }.font(ChatCardFont.meta(13))
            }
            if let event, controller.supportCode == "HTTP 409 · TASK_CHANGED", !controller.fresh {
                Button(AuthCopy.text("核對並恢復原請求", language: AuthCopy.language)) { Task { await controller.recover(event:event) } }.buttonStyle(TaskPrimaryActionStyle()).disabled(controller.reading || controller.mutating || controller.mutationUnknown)
            }
            if snapshot == nil && controller.notice == nil {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(0..<3) { _ in RoundedRectangle(cornerRadius: 3).fill(TerminalTheme.ink.opacity(0.06)).frame(height: 14) }
                }.accessibilityHidden(true)
            }
            if let value = snapshot, value.execution["agent"] != .null {
                Text(AuthCopy.format("Recorded %@ operations · Task not necessarily complete", language: AuthCopy.language, String(Int(value.execution["agent"]["completed_steps"].number)))).font(ChatCardFont.meta(11, mono: true)).foregroundStyle(.secondary)
            }
            if let value = snapshot {
                if let usage = value.usage {
                    GuDuuDisclosure {
                        VStack(alignment:.leading,spacing:6) {
                            Text(AuthCopy.format("Input %@ · Output %@", language: AuthCopy.language, usage.input.formatted(), usage.output.formatted()))
                            if usage.legacy > 0 { Text(AuthCopy.format("Historical total %@ · Input/output breakdown unavailable", language: AuthCopy.language, usage.legacy.formatted())) }
                            if usage.unknown > 0 { Text(AuthCopy.format("%@ usage receipts pending verification; not counted as zero.", language: AuthCopy.language, String(usage.unknown))) }
                            if usage.historicalGap { Text(AuthCopy.text("歷史記錄不完整，當前數值不是完整任務總量。", language: AuthCopy.language)) }
                            Text(AuthCopy.text("包含已記錄的任務規劃與執行；主 AI 對話單獨計量。", language: AuthCopy.language))
                        }.font(ChatCardFont.meta(12)).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                    } label: {
                        Text(AuthCopy.format("Recorded %@ tokens", language: AuthCopy.language, usage.total.formatted()) + (usage.complete ? "" : AuthCopy.text(" · 待核對", language: AuthCopy.language)))
                            .font(ChatCardFont.meta(13, mono: true))
                    }
                } else { Text(AuthCopy.text("Token 用量暫未覈實", language: AuthCopy.language)).font(ChatCardFont.meta(12)).foregroundStyle(.secondary) }
            }
            if let value = snapshot {
                let findings = value.execution["quality"]["checks"].items.filter { !$0["reason"].text.isEmpty }
                if !findings.isEmpty {
                    GuDuuDisclosure(AuthCopy.text("審核記錄", language: AuthCopy.language)) {
                        ForEach(Array(findings.enumerated()), id: \.offset) { _, finding in
                            GuDuuDisclosure {
                                Text(verbatim: finding["reason"].text)
                                    .font(.footnote).textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true)
                            } label: {
                                Text(verbatim: finding["requirement"].text)
                                    .font(.subheadline).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                }
            }
            Divider()
            HStack {
                Button { expanded.toggle() } label: { Label(expanded ? AuthCopy.text("收起進度", language: AuthCopy.language) : AuthCopy.text("查看進度", language: AuthCopy.language),systemImage:expanded ? "chevron.up":"chevron.down").frame(minHeight:44) }.disabled(snapshot == nil)
                Spacer()
                Button(controller.showsReadProgress ? AuthCopy.text("讀取中…", language: AuthCopy.language) : AuthCopy.text("核對狀態", language: AuthCopy.language)) { Task { await controller.refresh() } }.frame(minHeight:44).disabled(controller.reading || controller.mutating)
            }.font(ChatCardFont.body(14, weight: .medium))
            if let value = snapshot {
                actionButtons(value).disabled(!controller.actionable)
            }
            if expanded, let value = snapshot {
                VStack(alignment:.leading,spacing:12) {
                    if value.execution == .null {
                        Text(AuthCopy.text("尚無已確認的執行步驟。", language: AuthCopy.language)).font(.footnote)
                        ForEach(Array(value.planningTurn["process"].items.enumerated()),id:\.offset) { _, item in
                            if !item["outcome"].text.isEmpty { Text(item["outcome"].text).font(ChatCardFont.body(14)).lineSpacing(4) }
                        }
                        if !value.planningTurn["result"]["reply"].text.isEmpty { Text(value.planningTurn["result"]["reply"].text).font(ChatCardFont.body(15)).lineSpacing(4).textSelection(.enabled) }
                    }
                    ForEach(Array(value.steps.enumerated()),id:\.offset) { _,step in
                        VStack(alignment:.leading,spacing:4) {
                            Text(step["title"].text).font(ChatCardFont.body(14))
                            Text(stepLabel(step["status"].text)).font(.footnote).foregroundStyle(.secondary)
                            if !step["error_code"].text.isEmpty { Text(step["error_code"].text).font(.caption.monospaced()).foregroundStyle(TerminalTheme.error) }
                        }
                    }
                    ForEach(Array(value.execution["agent"]["remaining"].items.enumerated()),id:\.offset) { _, item in Text(AuthCopy.text("待處理：", language: AuthCopy.language) + item.text).font(.footnote) }
                    ForEach(Array(value.execution["artifacts"].items.enumerated()),id:\.offset) { _,item in
                        GuDuuDisclosure(item["title"].text) { Text(item["content"].text).font(ChatCardFont.body(14)).textSelection(.enabled) }
                    }
                    if value.steps.isEmpty && value.execution != .null { Text(AuthCopy.text("暫時沒有可讀取的步驟記錄。", language: AuthCopy.language)).font(.footnote).foregroundStyle(.secondary) }
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    @ViewBuilder private func actionButtons(_ value: TaskStatusSnapshot) -> some View {
        let layout = summaryScale > 1.5 ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0)) : AnyLayout(HStackLayout(spacing: 16))
        layout {
            if value.quote == .null && canCompose && (value.canContinue || value.code == "waiting" || value.code == "expired") {
                Button(value.canContinue ? AuthCopy.text("繼續任務", language: AuthCopy.language) : AuthCopy.text("補充要求", language: AuthCopy.language)) {
                    instruction = value.canContinue ? AuthCopy.format("Continue the saved task “%@” within its original scope, keeping existing results and avoiding completed operations.", language: AuthCopy.language, title == AuthCopy.text("任務進度", language: AuthCopy.language) ? value.goal : title) : ""
                    supplement = true
                }.frame(minHeight: 44 * summaryScale)
            }
            if value.canStop { Button(AuthCopy.text("停止任務", language: AuthCopy.language),role:.destructive) { confirmStop = true }.frame(minHeight: 44 * summaryScale).accessibilityIdentifier("task.live.stop") }
        }.font(.system(size:14 * summaryScale,weight:.medium)).frame(minHeight:44 * summaryScale)
        .guduuDialog(AuthCopy.text("停止這個任務？停止後它不會再繼續執行。", language: AuthCopy.language), isPresented: $confirmStop, titleVisibility: .visible) {
            // Stopping is a side effect: require an explicit second tap.
            Button(AuthCopy.text("停止任務", language: AuthCopy.language), role: .destructive) { Task { await controller.perform("stop") } }
                .accessibilityIdentifier("task.live.stop.confirm")
        } message: {
            Text(value.goal.isEmpty ? title : value.goal)
        }
    }
    private var supplementSheet: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading, spacing:20) {
                Text(AuthCopy.text("要求會放入當前主 AI 對話的輸入框，確認發送後沿用既有任務判斷流程。不會自動新建或執行任務。", language: AuthCopy.language))
                TextEditor(text:$instruction).scrollContentBackground(.hidden).padding(12).frame(minHeight:160).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:13))
                Button(AuthCopy.text("放入輸入框", language: AuthCopy.language)) {
                    // Never replace an unsent draft.
                    if model.draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty { model.writeDraft(instruction); supplement = false }
                }.buttonStyle(TaskPrimaryActionStyle()).disabled(instruction.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || !model.draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
                if !model.draft.isEmpty { Text(AuthCopy.text("輸入框已有草稿，請先處理草稿，避免被覆蓋。", language: AuthCopy.language)).foregroundStyle(.secondary) }
                }.padding(24)
            }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent).font(ChatCardFont.body(15)).guduuSheetBar(AuthCopy.text("補充任務要求", language: AuthCopy.language)) { Button(AuthCopy.text("關閉", language: AuthCopy.language)) { supplement = false }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)) }
        }
    }
    private func stepLabel(_ state:String) -> String {
        ["waiting":AuthCopy.text("尚未執行", language: AuthCopy.language),"pending":AuthCopy.text("等待處理", language: AuthCopy.language),"queued":AuthCopy.text("排隊中", language: AuthCopy.language),"running":AuthCopy.text("處理中", language: AuthCopy.language),"succeeded":AuthCopy.text("此步驟已完成", language: AuthCopy.language),"completed":AuthCopy.text("此步驟已完成", language: AuthCopy.language),"failed":AuthCopy.text("此步驟失敗", language: AuthCopy.language),"uncertain":AuthCopy.text("結果待核對", language: AuthCopy.language),"stopped":AuthCopy.text("已停止", language: AuthCopy.language),"cancelled":AuthCopy.text("已取消", language: AuthCopy.language),"ready":AuthCopy.text("等待執行", language: AuthCopy.language)][state] ?? AuthCopy.text("步驟狀態待核對", language: AuthCopy.language)
    }
}

/// The existing handoff must be reachable before a newly proposed task can have status.
struct NativeTaskStartCard: View {
    let model: HomeModel
    let turn: NodeJSON
    @State private var sent = false
    var body: some View {
        VStack(alignment:.leading,spacing:14) {
            ChatCardHeader(title: AuthCopy.text("任務計劃", language: AuthCopy.language), symbol: "checklist", copy: turn["task_route"]["text"].text)
            Text(turn["task_route"]["name"].text.nonempty ?? AuthCopy.text("任務計劃", language: AuthCopy.language)).font(ChatCardFont.title(16))
            Text(model.busy && sent ? AuthCopy.text("正在提交 · 請稍候", language: AuthCopy.language) : model.taskStartNotices[turn.turnID]?.contains("TASK_MAIN_AI_NOT_JOINED") == true ? AuthCopy.text("等待主 AI 連接", language: AuthCopy.language) : sent || model.taskStartNotices[turn.turnID] != nil ? AuthCopy.text("提交結果待核對", language: AuthCopy.language) : AuthCopy.text("尚未開始 · 等待你確認", language: AuthCopy.language)).font(ChatCardFont.body(14)).foregroundStyle(TerminalTheme.accent)
            GuDuuDisclosure(AuthCopy.text("查看任務說明", language: AuthCopy.language)) { Text(turn["task_route"]["text"].text).font(ChatCardFont.body(14)).conversationText() }
            if let notice = model.taskStartNotices[turn.turnID] {
                if notice.contains("TASK_MAIN_AI_NOT_JOINED") {
                    Text(AuthCopy.text("主 AI 尚未連接到此任務，任務沒有開始。連接恢復後可繼續原請求。", language: AuthCopy.language)).font(ChatCardFont.body(14)).lineSpacing(4).foregroundStyle(.secondary)
                    GuDuuDisclosure(AuthCopy.text("問題詳情", language: AuthCopy.language)) { Text(notice).font(ChatCardFont.meta(11, mono: true)).conversationText() }.font(ChatCardFont.meta(13))
                } else { Text(notice).font(ChatCardFont.meta(13)).foregroundStyle(TerminalTheme.error).conversationText() }
            }
            if sent || model.taskStartNotices[turn.turnID] != nil {
                Button(AuthCopy.text("核對並恢復原請求", language: AuthCopy.language)) { Task { await model.startTask(turnID:turn.turnID) } }.buttonStyle(TaskPrimaryActionStyle()).disabled(model.chatRunning)
                Button(AuthCopy.text("只刷新狀態", language: AuthCopy.language)) { Task { await model.refreshAI() } }.buttonStyle(TerminalActionStyle(card: true)).disabled(model.busy)
                Text(AuthCopy.text("恢復沿用原請求標識；刷新只讀取狀態。", language: AuthCopy.language)).font(.footnote).foregroundStyle(.secondary)
            } else {
                Button(AuthCopy.text("開始任務", language: AuthCopy.language)) { sent = true; Task { await model.startTask(turnID:turn.turnID) } }
                    .buttonStyle(TaskPrimaryActionStyle()).disabled(model.chatRunning).accessibilityIdentifier("task.live.start")
            }
        }.chatCard(legacyRadius: 13)
            .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
    }
}

/// The two equal, outlined buttons of the fixed-height task summary.
private struct TaskSummaryActionStyle: ButtonStyle {
    let scale: CGFloat
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 15 * scale, weight: .medium)).lineLimit(1).minimumScaleFactor(0.75)
            .padding(.horizontal, 10).frame(maxWidth: .infinity, minHeight: 44 * scale)
            .foregroundStyle(TerminalTheme.ink)
            .overlay(Capsule().strokeBorder(TerminalTheme.border, lineWidth: 1))
            .contentShape(Capsule())
            .opacity(enabled ? (configuration.isPressed ? 0.6 : 1) : 0.4)
    }
}

private struct TaskPrimaryActionStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(ChatCardFont.body(14, weight: .medium))
            .frame(maxWidth:.infinity,minHeight:46)
            .foregroundStyle(TerminalTheme.buttonInk)
            .background(TerminalTheme.button.opacity(enabled ? (configuration.isPressed ? 0.72 : 1) : 0.35),in:RoundedRectangle(cornerRadius:Duet.active ? 23 : 13))
            .opacity(enabled ? 1 : 0.65)
    }
}
