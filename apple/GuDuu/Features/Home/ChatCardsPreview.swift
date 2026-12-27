// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
#if DEBUG
import SwiftUI
import CryptoKit

/// Every card the main conversation can show, offline, in the real conversation layout.
/// Launch with --preview-chat-cards. Requests answer from this fixture; nothing leaves the device.
final class ChatCardsPreviewProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let desk = ProcessInfo.processInfo.arguments.contains("--desk")
        let body = OwnServerSample.active ? OwnServerSample.answer(request) : request.url?.path == "/personal-ai/api/v1/chat" ? desk ? DeskSample.answer(request) : ChatCardsPreview.fixture : "{}"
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
        if ProcessInfo.processInfo.arguments.contains("--desk") { OwnServerSample.active ? OwnServerSample.fill(model) : DeskSample.fill(model) }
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
            {"checked_at":\#(Date().timeIntervalSince1970),"sources":[{"name":"Sample News","status":"ready"}],"items":[
             {"id":"s1","kind":"news","source":"Sample News","title":"A small town reopens its library after a year of repairs","summary":"Volunteers returned more than nine thousand books to the shelves.","url":"https://example.com/1","published":\#(Date().timeIntervalSince1970 - 3600)},
             {"id":"s2","kind":"news","source":"Sample News","title":"New walking path links two city parks","summary":"The route opens on Saturday.","url":"https://example.com/2","published":\#(Date().timeIntervalSince1970 - 7200)}]}
            """#.utf8))) ?? .null
        }
        if ProcessInfo.processInfo.arguments.contains("--desk") { DeskSample.open(model) }
        _model = State(initialValue: model)
        for (step, ago) in [(ReplyStep.sending, 47.0), (.thinking, 45), (.planning, 31), (.making(done: 1, total: 4), 18)] {
            ReplyProgressLog.shared.note(step, for: "t11", at: Date().addingTimeInterval(-ago))
        }
    }

    /// The Mac sample looks connected unless --offline asks for the other state.
    @State private var connection: ServiceConnection = {
        let connection = ServiceConnection(preview: true)
        let arguments = ProcessInfo.processInfo.arguments
        if arguments.contains("--offline") { connection.phase = .offline } else if arguments.contains("--desk") { connection.phase = .connected }
        return connection
    }()
    @State private var serverSetup: ServerSetupModel?
    var body: some View {
        HomePreviewView(model: model, serverSetup: serverSetup, onServerSetupClosed: { serverSetup = nil })
            .task { if OwnServerSample.active { serverSetup = ServerSetupModel(api: model.api) } }
            .environment(\.serviceConnection, connection)
    }
}

/// Sample pages for the Mac layout: --preview-chat-cards --desk [--tab Goals|Ideas]
enum DeskSample {
    nonisolated static var chat: String {
        let now = Int(Date().timeIntervalSince1970), main = String(repeating: "b", count: 32)
        let reply = "**整理好了，三個重點**\\n\\n- **上線日期：**改到 1 月 15 日，先完成測試。\\n- **預算：**設計費用不變，行銷費用下週再定。\\n- **待確認：**誰負責回覆合作夥伴？"
        func thread(_ mark: String, _ title: String, _ ago: Int) -> String {
            #"{"id":"\#(String(repeating: mark, count: 32))","title":"\#(title)","updated":\#(now - ago)}"#
        }
        return #"{"thread":"\#(main)","main_thread":"\#(main)","revision":"r1","can_send":true,"goal_automation":{"feature_cards_version":4},"task_overview":{"items":[]},"threads":["#
            + [thread("b", "主聊天", 0), thread("c", "網站改版想法", 900), thread("d", "一月旅行", 5000)].joined(separator: ",")
            + #"],"turns":[{"id":"t1","text":"幫我把週五的會議整理成重點","status":"succeeded","created":\#(now - 600),"reply":"\#(reply)"},"#
            + #"{"id":"t2","text":"我也把會議紀錄放進資源庫了","status":"succeeded","created":\#(now - 300),"reply":"收到，我會一起參考。要不要把待確認的事加入任務？"}]}"#
    }

    nonisolated static let feed = #"""
    {"sources":[{"name":"範例新聞","status":"ready"}],"items":[
     {"id":"f1","kind":"news","source_id":"bbc-world","source":"科學","title":"天文台公開新一批深空影像","summary":"影像涵蓋三個星系，原始資料同步開放下載。","url":"https://example.com/f1","published":PUB1,"images":[{"url":"https://sample.example.com/1.jpg","alt":"星空"}]},
     {"id":"f2","kind":"news","source_id":"bbc-world","source":"城市","title":"城市自行車道明年延長 40 公里","summary":"新路線串起河岸與車站，分三期完工。","url":"https://example.com/f2","published":PUB2,"images":[{"url":"https://sample.example.com/2.jpg","alt":"河岸"}]},
     {"id":"f3","kind":"news","source_id":"bbc-world","source":"設計","title":"設計週公布得獎作品","summary":"今年以可維修的日用品為主題，沒有附圖的消息用整個寬度顯示。","url":"https://example.com/f3","published":PUB3}]}
    """#
    nonisolated static let library = #"""
    {"next_cursor":null,"items":[
     {"turn":"l1","thread":"cccccccccccccccccccccccccccccccc","title":"旅行計畫","excerpt":"三天兩夜的安排","files":["旅行計畫.md"],"uploads":[],"created":NOW},
     {"turn":"l2","thread":"cccccccccccccccccccccccccccccccc","title":"河岸日落","excerpt":"","files":["河岸日落.jpg"],"uploads":["合約草稿.pdf"],"created":NOW},
     {"turn":"l3","thread":"dddddddddddddddddddddddddddddddd","title":"整理讀書筆記","excerpt":"先寫每章一句話的重點，再挑出三個想繼續讀的問題。這段對話沒有檔案，卡片直接顯示文字。","files":[],"uploads":[],"created":NOW},
     {"turn":"l4","thread":"dddddddddddddddddddddddddddddddd","title":"預算","excerpt":"","files":["預算表.csv"],"uploads":[],"created":NOW}]}
    """#
    /// The same answer for every request, except a library file, which is made on the spot.
    nonisolated static func answer(_ request: URLRequest) -> String {
        var sent = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 { sent.append(contentsOf: buffer.prefix(count)) }
        }
        let clock = Date().timeIntervalSince1970
        if request.url?.path.hasSuffix("/v1/health") == true { return #"{"connected":true}"# }
        if request.url?.path.hasSuffix("/v1/schedules") == true {
            return #"{"runs":[],"schedules":[{"id":"r1","title":"早晨科技電台","enabled":true,"repeat":"daily","hour":8,"minute":0,"timezone":"Asia/Taipei","next_target":\#(clock + 40000)}]}"#
        }
        let asked = (try? JSONDecoder().decode(NodeJSON.self, from: sent)) ?? .null
        if asked["action"].text == "personal_library_file" {
            let title = ["l1": "旅行計畫.md", "l2": asked["kind"].text == "files" ? "河岸日落.jpg" : "合約草稿.pdf"][asked["turn"].text] ?? "預算表.csv"
            let data = title.hasSuffix("jpg") ? picture(2) : title.hasSuffix("pdf") ? document : Data((title.hasSuffix("csv") ? "項目,金額\n住宿,4200\n車票,1800\n餐飲,2500" : "# 旅行計畫\n\n- 第一天：看海\n- 第二天：老街\n- 第三天：回家").utf8)
            let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            return #"{"library_download":{"thread":"\#(asked["thread"].text)","turn":"\#(asked["turn"].text)","kind":"\#(asked["kind"].text)","index":\#(Int(asked["index"].number)),"original_name":"\#(title)","name":"\#(title)","rendition":"original","encoding":"base64","content":"\#(data.base64EncodedString())","size":\#(data.count),"digest":"\#(digest)"}}"#
        }
        let now = Date().timeIntervalSince1970
        if asked["action"].text == "feature_card_state" {
            func routine(_ id: String, _ name: String, _ days: String, _ next: Double, _ on: Bool, _ runs: String) -> String {
                #"{"id":"\#(id)","name":"\#(name)","enabled":\#(on),"page":"","next_run_at":\#(now + next),"schedule":{"weekdays":[\#(days)],"hour":9,"minute":0,"timezone":"Asia/Taipei"},"runs":[\#(runs)]}"#
            }
            return #"{"feature_state":{"feature":"routines","token":"t","value":{"items":["#
                + [routine("p1", "每日工作重點", "1,2,3,4,5", 90000, true, #"{"id":"x1","state":"succeeded","created":\#(now - 5400),"output":"整理了三件今天要先處理的事。"},{"id":"x2","state":"missed","created":\#(now - 91000)}"#),
                   routine("p2", "每週閱讀清單", "7", 200000, false, "")].joined(separator: ",") + "]}}}"
        }
        if asked["action"].text == "chat_digests" {
            let rows = [("b", "整理週五會議重點", "整理出三個重點，合作夥伴由誰回覆還沒有決定。", 1500.0), ("c", "網站改版想法", "比較了兩種首頁排版，先用單欄版本試做。", 12000), ("d", "一月旅行", "列出三個住宿地點，還沒有預訂。", 95000)]
            return #"{"digests":["# + rows.map { row in
                #"{"thread":"\#(String(repeating: row.0, count: 32))","turn":"\#(String(repeating: "1", count: 32))","title":"\#(row.1)","summary":"\#(row.2)","updated":\#(now - row.3),"source":"model"}"#
            }.joined(separator: ",") + "]}"
        }
        if asked["action"].text == "approval_history" {
            let rows = [("app.goal_update", "verified", 3600.0), ("google_read", "authorization_requested", 9000), ("app.idea_add", "verified", 90000), ("app.channel_leave", "dismissed", 97000)]
            return #"{"next":0,"records":["# + rows.enumerated().map { index, row in
                #"{"id":"a\#(index)","thread":"\#(String(repeating: "b", count: 32))","created":\#(now - row.2),"events":[{"operation":"\#(row.0)","state":"\#(row.1)"}]}"#
            }.joined(separator: ",") + "]}"
        }
        let news = feed.replacingOccurrences(of: "PUB1", with: String(now - 7200)).replacingOccurrences(of: "PUB2", with: String(now - 18000)).replacingOccurrences(of: "PUB3", with: String(now - 86400))
        return String(chat.dropLast()) + ",\"external_feed\":" + news + ",\"personal_library\":" + library.replacingOccurrences(of: "NOW", with: String(now - 3600)) + "}"
    }
    nonisolated static func picture(_ kind: Int) -> Data {
        let colors = kind == 1 ? [UIColor.systemIndigo, .systemPink] : [UIColor.systemOrange, .systemTeal]
        return UIGraphicsImageRenderer(size: CGSize(width: 640, height: 400)).jpegData(withCompressionQuality: 0.8) { context in
            let gradient = CGGradient(colorsSpace: nil, colors: colors.map(\.cgColor) as CFArray, locations: nil)!
            context.cgContext.drawLinearGradient(gradient, start: .zero, end: CGPoint(x: 640, y: 400), options: [])
        }
    }
    nonisolated static var document: Data {
        let page = CGRect(x: 0, y: 0, width: 420, height: 594)
        return UIGraphicsPDFRenderer(bounds: page).pdfData { context in
            context.beginPage()
            ("合約草稿\n\n一、雙方同意以下內容。\n二、期間為三個月。" as NSString).draw(in: page.insetBy(dx: 40, dy: 40), withAttributes: [.font: UIFont.systemFont(ofSize: 22)])
        }
    }
    /// --room lin|design opens a sample conversation.
    @MainActor static func open(_ model: HomeModel) {
        let arguments = ProcessInfo.processInfo.arguments
        for kind in 1...2 { if let image = UIImage(data: picture(kind)), let url = URL(string: "https://sample.example.com/\(kind).jpg") { FeedImagePipeline.shared.sample(image, for: url) } }
        model.feedSnapshot = .null
        if model.selectedTab == "Library" { Task { await model.loadResource("Library") } }
        if let index = arguments.firstIndex(of: "--room"), arguments.indices.contains(index + 1) { model.selectedTab = "Main chat"; model.openRoom("!" + arguments[index + 1] + ":test") }
    }

    @MainActor static func fill(_ model: HomeModel) {
        model.ai = (try? JSONDecoder().decode(NodeJSON.self, from: Data(chat.utf8))) ?? .null
        model.profileName = "安安"
        func step(_ title: String, _ done: Bool, _ owner: String = "ai", criteria: String? = nil) -> HomeGoalMilestone {
            HomeGoalMilestone(id: UUID(), title: title, completed: done, criteria: criteria, owner: owner)
        }
        func goal(_ title: String, _ text: String, _ status: String, _ steps: [HomeGoalMilestone], days: Double) -> HomeIdea {
            HomeIdea(id: UUID(), text: text, created: Date().addingTimeInterval(-days * 86400), stage: "converted", revision: "r",
                     goal: HomeIdeaGoal(id: UUID(), title: title, milestones: steps, status: status, completionCriteria: "首頁、作品和聯絡方式都能正常打開。"))
        }
        func idea(_ text: String, days: Double) -> HomeIdea {
            HomeIdea(id: UUID(), text: text, created: Date().addingTimeInterval(-days * 86400), stage: "inbox", revision: "r")
        }
        model.ideas = [
            goal("完成個人網站改版", "把首頁、作品和聯絡方式重新整理，一月中旬前上線。", "active",
                 [step("整理舊網站內容", true), step("選定版面方向", true), step("完成作品頁", true),
                  step("確認首頁文案", false, "user", criteria: "從兩個版本中選一個"), step("發布並檢查連結", false)], days: 2),
            goal("準備一月的家庭旅行", "三天兩夜，住宿要離車站近。", "active", [step("比較三家住宿", false), step("訂車票", false, "user")], days: 3),
            goal("整理去年的收據", "依月份歸檔。", "paused", [step("掃描收據", true), step("依月份分類", false)], days: 7),
            goal("學會三道家常菜", "每週練習一道。", "completed", [step("番茄炒蛋", true)], days: 20),
            idea("用旅行照片做一本小書\n從三次旅行各選十張照片，配上短短的文字，做成可以送給家人的小書。\n\n可以先想：要送給誰、按時間還是按地點排、文字由誰來寫。", days: 0.2),
            idea("週末早餐聚會\n每月一次，輪流準備。", days: 1), idea("陽台種香草\n先從薄荷和羅勒開始。", days: 4),
        ]
        model.ideasReady = true; model.ideasReadAt = Date().addingTimeInterval(86400)
        model.ideaOperations = ["edit", "delete", "delete_goal"]
        for (id, name, direct) in [("!design:test", "產品設計", false), ("!plan:test", "每週計畫", false), ("!lin:test", "林小雨", true), ("!chen:test", "陳宇", true)] {
            var room = HomeRoom(id: id)
            func put(_ type: String, _ key: String, _ content: NodeJSON) {
                room.state[type + "|" + key] = .object(["type": .string(type), "state_key": .string(key), "content": content])
            }
            put("m.room.create", "", .object(["co.guduu.kind": .string(direct ? "direct.v1" : "personal")]))
            put("m.room.name", "", .object(["name": .string(name)]))
            put("m.room.member", "@me:test", .object(["membership": .string("join"), "displayname": .string("安安")]))
            if direct { put("m.room.member", "@" + id.dropFirst(), .object(["membership": .string("join"), "displayname": .string(name)])) }
            if id == "!lin:test" || id == "!design:test" {
                let peer = "@" + id.dropFirst()
                put("m.room.member", peer, .object(["membership": .string("join"), "displayname": .string(direct ? name : "林小雨")]))
                let lines: [(String, NodeJSON)] = [
                    (peer, .object(["msgtype": .string("m.text"), "body": .string("星期六要不要一起去看展？")])),
                    ("@me:test", .object(["msgtype": .string("m.text"), "body": .string("可以啊，幾點？")])),
                    (peer, .object(["msgtype": .string("m.text"), "body": .string("下午兩點，在車站出口見。")])),
                    (peer, .object(["msgtype": .string("m.file"), "body": .string("展覽門票.pdf"), "url": .string("mxc://test/ticket"), "info": .object(["size": .number(32000)])])),
                    ("@me:test", .object(["msgtype": .string("m.text"), "body": .string("好，那就約星期六")]))]
                room.events = lines.enumerated().map { index, line in
                    .object(["type": .string("m.room.message"), "event_id": .string("$\(index)" + id), "sender": .string(line.0), "content": line.1,
                             "origin_server_ts": .number((Date().timeIntervalSince1970 - 900 + Double(index) * 60) * 1000)])
                }
            }
            if id == "!design:test" { room.unread = 1 }
            if id == "!chen:test" { room.unread = 2 }
            model.rooms[id] = room
        }
    }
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
