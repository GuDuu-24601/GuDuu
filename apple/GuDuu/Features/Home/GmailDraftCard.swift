// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Foundation

@MainActor
extension HomeModel {
    func authorizeGmailSending(readOnly: Bool = false) async throws {
        try await authorizeGoogleService(action: readOnly ? "google_gmail_start" : "google_gmail_send_start")
    }

    func authorizeGoogleService(action: String) async throws {
        guard ["google_gmail_start", "google_gmail_send_start", "google_calendar_start", "google_calendar_write_start", "google_drive_start", "google_drive_write_start"].contains(action) else { throw AuthFailure.invalidResponse }
        try check()
        guard selectedRoom == nil, !controlBusy else { throw AuthFailure.busy }
        controlBusy = true
        defer { controlBusy = false }
        let start = try await api.ai(["action": .string(action), "revision": ai["revision"], "consent": .bool(true)])
        try check()
        if start["already_connected"].flag { await refreshAI(); return }
        guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "accounts.google.com",
              !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
        let browser = SystemAuthentication()
        let callback = try await browser.authenticate(url: url, callbackScheme: "co.guduu.mobile")
        try check()
        guard callback.scheme == "co.guduu.mobile", callback.host == "google-connector",
              let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems,
              items.filter({ $0.name == "state" }).count == 1,
              items.first(where: { $0.name == "state" })?.value == start["state"].text,
              items.filter({ $0.name == "code" }).count == 1,
              let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty,
              !items.contains(where: { $0.name == "error" }) else { throw AuthFailure.invalidCallback }
        _ = try await api.ai(["action": .string("google_finish"), "revision": ai["revision"], "state": start["state"], "code": .string(code)])
        try check()
        await refreshAI()
    }

    func recoverGmailResult(turn: NodeJSON) async throws {
        try check()
        if !ai["gmail"]["readable"].flag { try await authorizeGmailSending(readOnly: true) }
        try await gmailAction(turn: turn, send: false)
    }

    func gmailAction(turn: NodeJSON, send: Bool, expectedConnection: NodeJSON? = nil, expectedRevision: NodeJSON? = nil) async throws {
        try check()
        // Checks before the request prove nothing was sent; report them distinctly from an
        // uncertain send so the user is not told a mail may have gone out.
        guard selectedRoom == nil, !controlBusy,
              (send ? ai["gmail"]["sendable"].flag : ai["gmail"]["readable"].flag),
              !send || (GmailSendReview.hasCompleteDraft(turn) && expectedConnection != .null && expectedRevision != .null && expectedConnection == ai["gmail"]["binding"] && expectedRevision == ai["revision"] && turn["email_draft"]["state"].text == "draft"),
              turns.contains(where: { $0["id"] == turn["id"] && $0["email_draft"] == turn["email_draft"] }) else { throw GmailNotSent() }
        controlBusy = true
        defer { controlBusy = false }
        var body: [String: NodeJSON] = ["action": .string(send ? "gmail_send" : "gmail_check"), "revision": ai["revision"],
            "thread": ai["thread"], "id": turn["id"], "draft_revision": turn["email_draft"]["revision"], "connection_binding": ai["gmail"]["binding"]]
        if send {
            body["consent"] = .bool(true)
            let draft = turn["email_draft"]
            if !draft["attachments"].items.isEmpty { body["attachment_review"] = draft["attachments"] }
            if !draft["cc"].items.isEmpty || !draft["bcc"].items.isEmpty {
                body["recipient_review"] = .object(["to": draft["to"], "cc": .array(draft["cc"].items), "bcc": .array(draft["bcc"].items)])
            }
        }
        do { _ = try await api.ai(body); try check(); await refreshAI() }
        catch { await refreshAI(); throw error } // Refresh only; never retry a send.
    }
}

/// The send was refused locally before any request (state changed since review).
struct GmailNotSent: Error {}

struct GmailSendReview: Identifiable {
    let id = UUID()
    let turn: NodeJSON
    let binding: NodeJSON
    let revision: NodeJSON

    init?(turn: NodeJSON, ai: NodeJSON) {
        guard Self.hasCompleteDraft(turn) else { return nil }
        self.turn = turn
        binding = ai["gmail"]["binding"]
        revision = ai["revision"]
    }

    static func hasCompleteDraft(_ turn: NodeJSON) -> Bool {
        let draft = turn["email_draft"]
        guard turn["id"] != .null, draft["state"].text == "draft",
              ["revision", "to", "subject", "body"].allSatisfy({
                  !draft[$0].text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
              }) else { return false }
        for field in ["cc", "bcc", "attachments"] {
            // Older complete drafts omit empty lists.
            guard let value = draft.dictionary[field] else { continue }
            guard case .array(let items) = value else { return false }
            if field == "attachments" {
                for item in items {
                    guard ["name", "id", "digest"].allSatisfy({ !item[$0].text.isEmpty }),
                          case .number(let size) = item["size"], size > 0,
                          size <= 4 * 1024 * 1024, size.rounded() == size else { return false }
                }
            } else if items.contains(where: { $0.text.isEmpty }) { return false }
        }
        return true
    }

    @MainActor func canSend(using model: HomeModel) -> Bool {
        model.selectedRoom == nil && !model.controlBusy && model.ai["gmail"]["sendable"].flag &&
        binding != .null && revision != .null &&
        binding == model.ai["gmail"]["binding"] && revision == model.ai["revision"] &&
        model.turns.contains { $0["id"] == turn["id"] && $0["email_draft"] == turn["email_draft"] }
    }
}

struct GmailDraftCard: View {
    let model: HomeModel
    let turn: NodeJSON
    let language: String
    @State private var review: GmailSendReview?
    @State private var scheduleMode = false
    @State private var notice: String?
    private var draft: NodeJSON { turn["email_draft"] }
    private func t(_ key: String) -> String {
        let values: [String: [String]] = AuthCopy.variantTable("GmailDraftCard.values", languages: ["zh-Hant", "en", "ja", "ko"])
        return values[key]?[ ["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
    private func attachmentSize(_ item: NodeJSON) -> String {
        let size = item["size"].number
        guard size.isFinite, size >= 0, size <= 8 * 1024 * 1024 else { return "—" }
        return ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file)
    }
    private func field(_ key: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 11) {
            Text(t(key) + ": " + value).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
            Divider().overlay(TerminalTheme.border)
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ChatCardHeader(title: t("draft"), symbol: "envelope", copy: draft["body"].text)
            VStack(alignment: .leading, spacing: 3) {
                Text(draft["subject"].text).font(ChatCardFont.title(17)).fixedSize(horizontal: false, vertical: true)
                if !model.ai["gmail"]["email"].text.isEmpty {
                    Text(t("from") + ": " + model.ai["gmail"]["email"].text).font(ChatCardFont.body(14)).foregroundStyle(TerminalTheme.secondary)
                }
            }
            ChatCardInset {
                field("to", draft["to"].text)
                ForEach(["cc", "bcc"], id: \.self) { key in
                    if !draft[key].items.isEmpty { field(key, draft[key].items.map(\.text).joined(separator: ", ")) }
                }
                Text(draft["body"].text).lineSpacing(3).fixedSize(horizontal: false, vertical: true).conversationText()
                if !draft["attachments"].items.isEmpty {
                    Divider().overlay(TerminalTheme.border)
                    ForEach(Array(draft["attachments"].items.enumerated()), id: \.offset) { _, item in
                        Label(item["name"].text + " · " + attachmentSize(item), systemImage: "paperclip").font(.subheadline)
                    }
                }
            }
            if model.ai["gmail"]["schedule_version"].number >= 1 && draft["state"].text == "draft" && model.ai["gmail"]["sendable"].flag {
                GuDuuToggle(ScheduledMailCopy.text("schedule", language), isOn: $scheduleMode)
            }
            if model.ai["gmail"]["schedule_version"].number >= 1 && (scheduleMode || !draft["schedule"]["revision"].text.isEmpty) {
                ScheduledMailControls(model: model, turn: turn, language: language)
            } else if draft["state"].text == "draft" {
                let sendable = model.ai["gmail"]["sendable"].flag
                ChatCardActions {
                    if !sendable {
                        Button(t("connect")) { Task { do { try await model.authorizeGmailSending(); notice = nil } catch { notice = t("authError") } } }
                            .buttonStyle(TerminalActionStyle(primary: true, card: true))
                    }
                    Button(t("review")) { review = GmailSendReview(turn: turn, ai: model.ai) }
                        .buttonStyle(TerminalActionStyle(primary: sendable, card: true))
                        .disabled(!GmailSendReview.hasCompleteDraft(turn))
                }
            } else if draft["state"].text == "sent" { Text(t("sent")).font(.footnote) }
            else { Text(t("unknown")).font(.footnote) }
            if ["uncertain", "dispatching", "sent"].contains(draft["state"].text) {
                ChatCardActions {
                    Button(t(model.ai["gmail"]["readable"].flag ? "check" : "authorizeRead")) {
                        Task { do { try await model.recoverGmailResult(turn: turn); notice = nil } catch { notice = t("recoveryError") } }
                    }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                }
            }
            if let notice { Text(notice).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }
        .chatCard(legacyStroke: false)
        .disabled(model.controlBusy)
        .sheet(item: $review) { snapshot in
            let saved = snapshot.turn["email_draft"]
            VStack(alignment: .leading, spacing: 16) {
                Text(t("review")).font(.title2.bold())
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(t("to") + ": " + saved["to"].text)
                        ForEach(["cc", "bcc"], id: \.self) { field in
                            if !saved[field].items.isEmpty {
                                Text(t(field) + ": " + saved[field].items.map(\.text).joined(separator: ", "))
                            }
                        }
                        Text(t("subject") + ": " + saved["subject"].text)
                        Text(t("body")).font(.headline)
                        Text(verbatim: saved["body"].text)
                        Text(t("attachments")).font(.headline)
                        if saved["attachments"].items.isEmpty { Text(t("none")) }
                        ForEach(Array(saved["attachments"].items.enumerated()), id: \.offset) { _, file in
                            Label(file["name"].text + " · " + attachmentSize(file), systemImage: "paperclip")
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }
                HStack {
                    Button(t("cancel"), role: .cancel) { review = nil }
                        .buttonStyle(TerminalActionStyle(primary: false))
                    Spacer()
                    Button(t("send")) {
                        review = nil
                        Task {
                            do { try await model.gmailAction(turn: snapshot.turn, send: true, expectedConnection: snapshot.binding, expectedRevision: snapshot.revision); notice = nil }
                            catch is GmailNotSent { notice = AuthCopy.interface("The draft or connection changed, so nothing was sent. Review it again.", language: language) }
                            catch { notice = t("unknown") }
                        }
                    }.buttonStyle(TerminalActionStyle(primary: true))
                        .disabled(!snapshot.canSend(using: model))
                }
            }.padding(24)
        }
        .accessibilityIdentifier("gmail.draft.confirmation")
    }
}

@MainActor
extension HomeModel {
    func scheduleMail(turn: NodeJSON, date: Date?, timezone: String, expectedBinding: NodeJSON, expectedRevision: NodeJSON) async throws {
        try check()
        let draft = turn["email_draft"]
        guard selectedRoom == nil, !controlBusy, ai["gmail"]["schedule_version"].number >= 1,
              expectedRevision == ai["revision"],
              turns.contains(where: { $0["id"] == turn["id"] && $0["email_draft"] == draft }) else { throw AuthFailure.invalidResponse }
        var body: [String: NodeJSON] = ["action": .string(date == nil ? "gmail_schedule_cancel" : "gmail_schedule"), "revision": ai["revision"], "thread": ai["thread"], "id": turn["id"], "draft_revision": draft["revision"], "connection_binding": ai["gmail"]["binding"], "consent": .bool(true)]
        if let date {
            guard ai["gmail"]["sendable"].flag, expectedBinding == ai["gmail"]["binding"],
                  ["draft", "blocked", "cancelled"].contains(draft["state"].text),
                  date.timeIntervalSinceNow >= 30, date.timeIntervalSinceNow <= 30 * 86400,
                  TimeZone(identifier: timezone) != nil else { throw AuthFailure.invalidResponse }
            body["send_at"] = .number(date.timeIntervalSince1970)
            body["timezone"] = .string(timezone)
            body["recipient_review"] = .object(["to": draft["to"], "cc": .array(draft["cc"].items), "bcc": .array(draft["bcc"].items)])
            body["attachment_review"] = .array(draft["attachments"].items)
        } else {
            guard ["scheduled", "preparing", "blocked"].contains(draft["state"].text), !draft["schedule"]["revision"].text.isEmpty else { throw AuthFailure.invalidResponse }
            body["schedule_revision"] = draft["schedule"]["revision"]
        }
        controlBusy = true
        defer { controlBusy = false }
        do { _ = try await api.ai(body); try check(); await refreshAI() }
        catch { await refreshAI(); throw error } // Reconcile the original card, never replay a schedule or send.
    }
}

enum ScheduledMailCopy {
    static func text(_ key: String, _ language: String) -> String {
        let values: [String: [String]] = AuthCopy.variantTable("ScheduledMailCopy.values", languages: ["zh-Hant", "en", "ja", "ko"])
        return values[key]?[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
}

struct ScheduledMailControls: View {
    let model: HomeModel
    let turn: NodeJSON
    let language: String
    @State private var date = Date().addingTimeInterval(3600)
    @State private var confirm = false
    @State private var cancel = false
    @State private var hasError = false
    @State private var capturedTurn: NodeJSON = .null
    @State private var binding: NodeJSON = .null
    @State private var revision: NodeJSON = .null
    @State private var confirmedDate = Date()
    @State private var zone = TimeZone.current.identifier
    private var draft: NodeJSON { turn["email_draft"] }
    private func t(_ key: String) -> String { ScheduledMailCopy.text(key, language) }
    private var confirmationMessage: String {
        let recipient = capturedTurn["email_draft"]["to"].text
        let time = confirmedDate.formatted(date: .complete, time: .shortened)
        return "\(recipient)\n\(time) · \(zone)"
    }
    private func capture() { capturedTurn = turn; binding = model.ai["gmail"]["binding"]; revision = model.ai["revision"]; confirmedDate = date; zone = TimeZone.current.identifier }
    private func submit(_ scheduledDate: Date?) {
        Task {
            do {
                try await model.scheduleMail(turn: capturedTurn, date: scheduledDate, timezone: zone, expectedBinding: binding, expectedRevision: revision)
                hasError = false
            } catch { hasError = true }
        }
    }
    private var dateRange: ClosedRange<Date> { Date().addingTimeInterval(60)...Date().addingTimeInterval(30 * 86400) }
    @ViewBuilder private var schedulingControls: some View {
        if ["draft", "blocked", "cancelled"].contains(draft["state"].text) {
            if model.ai["gmail"]["sendable"].flag {
                GuDuuDatePicker(t("time"), selection: $date, in: dateRange)
                Text(TimeZone.current.identifier).font(ChatCardFont.caption).foregroundStyle(.secondary)
                Text(t("rules")).font(.footnote)
                ChatCardActions {
                    Button(t("confirm")) { capture(); confirm = true }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                }
            } else {
                ChatCardActions {
                    Button(t("connect")) {
                        Task { do { try await model.authorizeGmailSending() } catch { hasError = true } }
                    }.buttonStyle(TerminalActionStyle(primary: true, card: true))
                }
            }
        }
    }
    @ViewBuilder private var history: some View {
        if !draft["schedule"]["history"].items.isEmpty {
            GuDuuDisclosure(t("history")) {
                ForEach(Array(draft["schedule"]["history"].items.enumerated()), id: \.offset) { entry in
                    historyRow(entry.element)
                }
            }
        }
    }
    private func historyRow(_ entry: NodeJSON) -> some View {
        HStack {
            Text(t(entry["state"].text))
            Spacer()
            Text(Date(timeIntervalSince1970: entry["at"].number), style: .time)
        }.font(ChatCardFont.caption)
    }
    private var scheduleTime: String {
        let value = Date(timeIntervalSince1970: draft["schedule"]["send_at"].number)
        return value.formatted(date: .abbreviated, time: .shortened) + " · " + TimeZone.current.identifier
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if draft["state"].text != "draft" { Text(t(draft["state"].text)).font(.subheadline) }
            if draft["schedule"]["send_at"].number > 0 {
                Text(scheduleTime).font(ChatCardFont.caption)
                Text(draft["schedule"]["timezone"].text).font(ChatCardFont.caption).foregroundStyle(.secondary)
            }
            schedulingControls
            if ["scheduled", "preparing", "blocked"].contains(draft["state"].text) {
                ChatCardActions {
                    Button(t("cancel")) { capture(); cancel = true }.buttonStyle(TerminalActionStyle(card: true))
                }
            }
            history
            if hasError { Text(t("error")).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }
        .disabled(model.controlBusy)
        .guduuDialog(t("confirm"), isPresented: $confirm, titleVisibility: .visible) {
            Button(t("confirm")) { submit(confirmedDate) }
        } message: { Text(confirmationMessage) }
        .guduuDialog(t("cancel"), isPresented: $cancel, titleVisibility: .visible) {
            Button(t("cancel")) { submit(nil) }
        }
    }

}

struct ScheduledWriteRecords: View {
    let model: HomeModel
    let language: String
    let source: (String, String) -> Void
    private var items: [NodeJSON] { model.ai["goal_automation"]["scheduled_writes"]["items"].items }
    var body: some View {
        if !items.isEmpty {
            Text(ScheduledMailCopy.text("title", language)).font(.headline)
            ForEach(Array(items.enumerated()), id: \.offset) { entry in
                ScheduledWriteRecord(item: entry.element, language: language, source: source)
            }
        }
    }
}

private struct ScheduledWriteRecord: View {
    let item: NodeJSON
    let language: String
    let source: (String, String) -> Void
    private var date: Date { Date(timeIntervalSince1970: item["send_at"].number) }
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(item["subject"].text).font(.subheadline.bold())
            Text(ScheduledMailCopy.text(item["state"].text, language)).font(ChatCardFont.caption)
            Text(date, style: .date).font(ChatCardFont.caption)
            Text(date, style: .time).font(ChatCardFont.caption)
            HStack {
                Spacer()
                Button(ScheduledMailCopy.text("source", language)) {
                    source(item["thread"].text, item["id"].text)
                }.buttonStyle(TerminalActionStyle(primary: false))
            }
        }
        .chatCard(legacyStroke: false)
    }
}
