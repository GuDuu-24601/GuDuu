// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
#if DEBUG
import SwiftUI

/// Every card the main conversation can show, offline, in the real conversation layout.
/// Launch with --preview-chat-cards. Requests answer from this fixture; nothing leaves the device.
final class ChatCardsPreviewProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let body = request.url?.path == "/personal-ai/api/v1/chat" ? ChatCardsPreview.fixture : "{}"
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                                              headerFields: ["Content-Type": "application/json"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

struct ChatCardsPreview: View {
    @State private var model: HomeModel

    nonisolated static func action(_ intent: String, _ title: String, _ params: String) -> String {
        "Here is the proposal.\n\n```guduu-action\n{\"intent\":\"\(intent)\",\"title\":\"\(title)\",\"params\":\(params)}\n```"
    }

    nonisolated static var fixture: String {
        let digest = String(repeating: "a", count: 64)
        let now = Int(Date().timeIntervalSince1970), thread = String(repeating: "b", count: 32)
        func turn(_ id: String, _ text: String, _ extra: String) -> String {
            #"{"id":"\#(id)","text":"\#(text)","status":"succeeded","created":\#(now),\#(extra)}"#
        }
        func reply(_ value: String) -> String {
            let data = try! JSONEncoder().encode(value)
            return "\"reply\":" + String(decoding: data, as: UTF8.self)
        }
        let turns = [
            turn("t01", "Plain reply for reference", reply("A normal reply, so every card can be compared with the reply bubble.")),
            turn("t02", "Connect my mail", reply("Gmail is not connected yet.") + #","connection_cards":[{"service":"gmail","provider":"google","name":"Gmail","action":"google_gmail_start","available":true,"status":"permission_required","kind":"connector"}]"#),
            turn("t03", "Summarize my unread mail", reply("I read your inbox.") + #","connection_task":{"goal":"Summarize unread mail","source_turn":"t03","thread":"\#(thread)","service":"gmail","state":"completed","status":"completed","summary":"3 unread messages: invoice, meeting, newsletter.","delivered_in_reply":true,"readable":true,"configured":true,"revision":"r1","result":{"items":[{"subject":"Invoice December"},{"subject":"Meeting moved to 3 pm"}]}}"#),
            turn("t04", "Draft a reply to Ann", reply("Here is a draft.") + #","email_draft":{"state":"draft","revision":"d1","to":"ann@example.invalid","cc":["team@example.invalid"],"bcc":[],"subject":"Re: Meeting","body":"Hi Ann,\n\n3 pm works for me.\n\nThanks","attachments":[]}"#),
            #"{"id":"t05","text":"Search the web for the release notes","status":"privacy_paused","created":\#(now),"privacy_review":{"schema":"sovereign-egress-v1","cloud_sent":false,"review_required":true,"id":"rev1","digest":"\#(digest)","target":"https://search.example.invalid/search","payload":{"query":"release notes"}}}"#,
            turn("t06", "Pause my running goal", reply(action("app.goal_update", "Pause goal", #"{"goal":"g1","state":"paused"}"#))),
            turn(String(repeating: "7", count: 32), "Post the summary to Slack", reply(action("app.connector_write", "Slack message", #"{"context":"c1","operation":"slack.message","payload":{"channel":"C012345678","text":"Weekly summary: the sidebar and chat redesign are ready for review."}}"#))),
            turn("t08", "Open the report file", reply(action("app.local_file", "Open report", #"{"context":"c1","path":"report.txt","operation":"create","text":"Quarterly report"}"#))),
            turn("t09", "Run the build on my Mac", reply(action("app.mac_command", "Run build", #"{"command":"make build"}"#))),
            turn("t10", "Here is the contract", reply("I received the file.") + #","attachments":[{"id":"f1","name":"contract.pdf","kind":"pdf","size":482133}]"#),
        ]
        // --reply-progress adds a file being written, with its real server phase.
        let live = ProcessInfo.processInfo.arguments.contains("--reply-progress")
            ? [#"{"id":"t11","text":"Write the quarterly report","status":"pending","created":\#(now),"generation_progress":{"phase":"generating","completed":1,"total":4}}"#] : []
        return #"{"thread":"\#(thread)","main_thread":"\#(thread)","revision":"r1","can_send":true,"threads":[],"turns":["# + (turns + live).joined(separator: ",") + "]}"
    }

    init() {
        SkinStore.shared.selectDuet()
        let api = HomeAPI(protocolClasses: [ChatCardsPreviewProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "CARDS-PREVIEW",
                        accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: "CARDS-PREVIEW", api: api,
                              store: CredentialStore(service: "co.guduu.cards-preview." + UUID().uuidString))
        model.ai = (try? JSONDecoder().decode(NodeJSON.self, from: Data(Self.fixture.utf8))) ?? .null
        model.number = "100 200 300"
        // --new-messages opens with the last reply unread, as after another device or a scheduled task.
        if ProcessInfo.processInfo.arguments.contains("--new-messages"), case .object(var seen) = model.ai {
            let all = model.ai
            seen["turns"] = .array(Array(all["turns"].items.prefix(9)))
            model.ai = .object(seen); model.markAIHistoryVisible(); model.ai = all
        }
        // --tab Feed opens another page with sample updates.
        if let index = ProcessInfo.processInfo.arguments.firstIndex(of: "--tab"), let tab = ProcessInfo.processInfo.arguments.dropFirst(index + 1).first {
            model.selectedTab = tab
            model.feedSnapshot = (try? JSONDecoder().decode(NodeJSON.self, from: Data(#"""
            {"sources":[{"name":"Sample News","status":"ready"}],"items":[
             {"id":"s1","kind":"news","source":"Sample News","title":"A small town reopens its library after a year of repairs","summary":"Volunteers returned more than nine thousand books to the shelves.","url":"https://example.com/1","published":\#(Date().timeIntervalSince1970 - 3600)},
             {"id":"s2","kind":"news","source":"Sample News","title":"New walking path links two city parks","summary":"The route opens on Saturday.","url":"https://example.com/2","published":\#(Date().timeIntervalSince1970 - 7200)}]}
            """#.utf8))) ?? .null
        }
        _model = State(initialValue: model)
        for (step, ago) in [(ReplyStep.sending, 47.0), (.thinking, 45), (.planning, 31), (.making(done: 1, total: 4), 18)] {
            ReplyProgressLog.shared.note(step, for: "t11", at: Date().addingTimeInterval(-ago))
        }
    }

    var body: some View { HomePreviewView(model: model) }
}

/// The hold-to-talk screen without a microphone: --preview-chat-cards --voice-hold send|cancel|edit
struct VoiceHoldPreview: View {
    @StateObject private var voice = VoiceInputModel()
    let action: String
    var body: some View {
        VoiceHoldOverlay(voice: voice, language: AuthCopy.language).onAppear {
            voice.phase = .recording; voice.samples = [0.4]
            voice.releaseAction = action == "cancel" ? .cancel : action == "edit" ? .edit : .send
        }
    }
}

/// The goal reminder sheet with sample data: --preview-goal-reminders [--on] [--none] [--late]
struct GoalReminderPreview: View {
    @State private var model: HomeModel
    init() {
        SkinStore.shared.selectDuet()
        let arguments = ProcessInfo.processInfo.arguments
        let api = HomeAPI(protocolClasses: [ChatCardsPreviewProtocol.self], credentials: { throw AuthFailure.invalidResponse }, stillCurrent: { _ in true })
        let model = HomeModel(userID: "@me:test", deviceID: "REMINDERS-PREVIEW", api: api,
                              store: CredentialStore(service: "co.guduu.reminders-preview." + UUID().uuidString))
        let on = arguments.contains("--on")
        model.ai = (try? JSONDecoder().decode(NodeJSON.self, from: Data(#"""
        {"goal_delivery":{"revision":"r1","enabled":\#(on),"room":"\#(on ? "!daily:test" : "")","language":"en"},
         "goal_schedule":{"quiet_start":22,"quiet_end":8},"goal_worker":{"state":"\#(arguments.contains("--late") ? "stopped" : "running")"}}
        """#.utf8))) ?? .null
        if !arguments.contains("--none") {
            for (id, name) in [("!daily:test", "每日計畫"), ("!work:test", "工作筆記")] {
                var room = HomeRoom(id: id)
                func put(_ type: String, _ key: String, _ content: NodeJSON) {
                    room.state[type + "|" + key] = .object(["type": .string(type), "state_key": .string(key), "content": content])
                }
                put("m.room.create", "", .object(["co.guduu.kind": .string("personal")]))
                put("m.room.name", "", .object(["name": .string(name)]))
                for user in ["@me:test", "@ai:test"] { put("m.room.member", user, .object(["membership": .string("join")])) }
                model.rooms[id] = room
                model.channelDirectories[id] = [.object(["owner": .string("@me:test"), "user_id": .string("@ai:test")])]
            }
        }
        _model = State(initialValue: model)
    }
    var body: some View {
        NavigationStack {
            ScrollView { GoalDeliveryControls(model: model, language: AuthCopy.language).padding(24) }.background(TerminalTheme.background)
                .guduuSheetBar(AuthCopy.interface("Goal reminders", language: AuthCopy.language)) { EmptyView() } trailing: { EmptyView() }
        }.modifier(AuthAppearance())
    }
}
#endif
