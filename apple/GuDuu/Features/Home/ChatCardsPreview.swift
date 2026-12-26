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
        return #"{"thread":"\#(thread)","main_thread":"\#(thread)","revision":"r1","can_send":true,"threads":[],"turns":["# + turns.joined(separator: ",") + "]}"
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
        _model = State(initialValue: model)
    }

    var body: some View { HomePreviewView(model: model) }
}
#endif
