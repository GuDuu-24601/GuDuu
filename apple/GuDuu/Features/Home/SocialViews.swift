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

struct HomeSocialHub: View {
    let model: HomeModel
    var initial: String? = nil
    let onOpen: () -> Void
    @State private var page: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func w(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : AuthCopy.text(en, language: language) }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text(AuthCopy.interface("Connect with people. Start collaborating.", language: language))
                    .font(.subheadline).foregroundStyle(.secondary)
                VStack(spacing: 0) {
                    row("person.badge.plus", AuthCopy.interface("inline.SocialViews.Add friend", language: language), AuthCopy.interface("Find a GuDuu number and send a request", language: language), "search")
                    Divider().padding(.leading, 58)
                    row("number", AuthCopy.interface("Join channel", language: language), AuthCopy.interface("Review invitations or enter an invitation code", language: language), "join")
                    Divider().padding(.leading, 58)
                    row("plus.square", AuthCopy.interface("Create channel", language: language), AuthCopy.interface("Create a private space, then invite friends", language: language), "channel")
                    if model.federation?.on == true {
                        Divider().padding(.leading, 58)
                        row("globe", AuthCopy.interface("Chat with another server", language: language), AuthCopy.interface("Start a conversation with someone on another GuDuu or Matrix server", language: language), "external")
                    }
                }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 18))
                Button { Task { await model.openAI(new: true); onOpen() } } label: { Label(AuthCopy.interface("New conversation with AI", language: language), systemImage: "square.and.pencil") }.buttonStyle(TerminalActionStyle())
                row("person.2", AuthCopy.interface("Friends and requests", language: language), AuthCopy.interface("Accept requests and start a direct conversation", language: language), "friends")
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 18))
            }.padding(24)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(TerminalSheetNavigation(title: AuthCopy.interface("inline.SocialViews.Add", language: language)))
            .sheet(isPresented: Binding(get: { page != nil }, set: { if !$0 { page = nil } })) {
                if page == "join" { HomeJoinChannel(model: model, onOpen: onOpen) }
                else if page == "external" { HomeExternalStart(model: model, onOpen: onOpen) }
                else { HomeSocialView(model: model, mode: page ?? "search", onOpen: onOpen) }
            }
            .onAppear { if let initial { page = initial } }
    }
    private func row(_ icon: String, _ title: String, _ subtitle: String, _ target: String) -> some View {
        Button { page = target } label: {
            HStack(spacing: 14) {
                Image(systemName: icon).font(.system(size: 20)).foregroundStyle(TerminalTheme.accent).frame(width: 28)
                VStack(alignment: .leading, spacing: 6) {
                    Text(title).font(.system(size: 16, weight: .semibold))
                    Text(subtitle).font(.footnote).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
            }.padding(18)
        }.buttonStyle(.plain)
    }
}

struct HomeJoinChannel: View {
    let model: HomeModel
    let onOpen: () -> Void
    @State private var input = ""
    @State private var preview: NodeJSON?
    @State private var previewCode = ""
    @State private var busy = false
    @State private var error: String?
    @State private var scanner = false
    @State private var decliningInvitation: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func w(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : AuthCopy.text(en, language: language) }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text(AuthCopy.interface("Review the channel before joining.", language: language))
                    .font(.subheadline).foregroundStyle(.secondary)
                HStack {
                    TextField(AuthCopy.interface("Invitation code or link", language: language), text: $input, axis: .vertical)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().lineLimit(1...3).disabled(busy)
                        #if !targetEnvironment(macCatalyst)
                    Button { scanner = true } label: { Image(systemName: "qrcode.viewfinder").frame(width: 44, height: 44) }.accessibilityLabel(AuthCopy.interface("Scan invitation", language: language))
                        #endif
                }.padding(12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                Button { Task { await load(false) } } label: {
                    Text(AuthCopy.interface("View invitation", language: language)).frame(maxWidth: .infinity, minHeight: 48)
                }.buttonStyle(TerminalActionStyle(primary: true)).disabled(busy || input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                if busy { TerminalLoading() }
                if let error { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
                if let preview {
                    VStack(alignment: .leading, spacing: 16) {
                        Label(preview["name"].text, systemImage: "number").font(.headline)
                        Text(preview["mode"].text == "approval" ? AuthCopy.interface("Administrator approval required", language: language) : AuthCopy.interface("Join after confirmation", language: language)).font(.subheadline)
                        Text(Date(timeIntervalSince1970: preview["expires_at"].number), format: .dateTime.year().month().day().hour().minute()).font(.caption).foregroundStyle(.secondary)
                        let status = preview["request"]["status"].text
                        if let joined = model.rooms[preview["channel"].text], !joined.invited {
                            Button(AuthCopy.interface("Open channel", language: language)) { model.openRoom(joined.id); onOpen() }.buttonStyle(TerminalActionStyle(primary: true))
                        } else if status == "invited" {
                            Text(AuthCopy.interface("Invitation ready. Accept it below.", language: language)).foregroundStyle(TerminalTheme.accent)
                        } else if !status.isEmpty {
                            Text(status == "pending" ? AuthCopy.interface("Request sent. Awaiting approval.", language: language) : status == "rejected" ? AuthCopy.interface("Request declined.", language: language) : AuthCopy.interface("Result unconfirmed. Refresh the invitation.", language: language))
                        } else if preview["available"].flag {
                            Button(preview["mode"].text == "approval" ? AuthCopy.interface("Request to join", language: language) : AuthCopy.interface("Confirm joining", language: language)) { Task { await load(true) } }.buttonStyle(TerminalActionStyle(primary: true)).disabled(busy)
                        } else { Text(AuthCopy.interface("Invitation unavailable or full.", language: language)).foregroundStyle(.secondary) }
                    }.padding(18).frame(maxWidth: .infinity, alignment: .leading).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                }
                HStack {
                    Text(AuthCopy.interface("Channel invitations", language: language)).font(.headline)
                    Spacer()
                    Button { Task { await model.sync(force: true) } } label: { Image(systemName: "arrow.clockwise").frame(width: 44, height: 44) }.accessibilityLabel(AuthCopy.interface("Refresh", language: language))
                }
                ForEach(model.roomInvitations.filter { !$0.direct }) { room in
                    VStack(alignment: .leading, spacing: 12) {
                        Label(model.conversationTitle(room), systemImage: room.external ? "globe" : "number").font(.headline)
                        if room.external { ExternalConversationNotice(language: language) }
                        let inviter = room.state["m.room.member|" + model.userID]?["sender"].text ?? ""
                        if !inviter.isEmpty { Text(AuthCopy.interface("Invited by: ", language: language) + (room.content("m.room.member", key: inviter)["displayname"].text.nonempty ?? inviter)).font(.footnote).foregroundStyle(.secondary) }
                        if room.encrypted { Text(HomeCopy.text("Encrypted conversations are not supported on this device yet.", language: language)).font(.footnote) }
                        HStack {
                            Button(AuthCopy.interface("Decline", language: language), role: .destructive) { decliningInvitation = room.id }.buttonStyle(TerminalActionStyle())
                            Spacer()
                            Button(AuthCopy.interface("Accept and join", language: language)) { Task { await model.respondToInvitation(room.id, accept: true); if model.selectedRoom == room.id { onOpen() } } }.buttonStyle(TerminalActionStyle(primary: true)).disabled(room.encrypted)
                        }.disabled(model.roomActionBusy)
                    }.padding(18).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
                }
                if model.roomInvitations.filter({ !$0.direct }).isEmpty {
                    Text(AuthCopy.interface("No invitations yet. Invitations from friends appear here.", language: language)).font(.footnote).foregroundStyle(.secondary)
                }
                if let failure = model.roomActionError { Text(HomeCopy.text(failure, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
            }.padding(24)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(TerminalSheetNavigation(title: AuthCopy.interface("Join channel", language: language)))
            .actionConfirmation(.declineChannelInvitation, language: language, item: $decliningInvitation, busy: model.roomActionBusy) { id in
                Task { await model.respondToInvitation(id, accept: false) }
            }
            .onChange(of: input) { _, _ in preview = nil; previewCode = ""; error = nil }
            .sheet(isPresented: $scanner) { SocialCodeScanner { code in input = code; scanner = false } }
            .task { await model.sync(force: true) }
    }
    private func load(_ submit: Bool) async {
        guard !busy else { return }
        guard let code = SocialInvitationInput.channelCode(input, origin: model.api.configuration.origin), !submit || code == previewCode && preview?["available"].flag == true && preview?["request"] == .null else {
            error = AuthCopy.interface("Enter a valid code or a channel invitation from this node.", language: language); return
        }
        busy = true; error = nil
        defer { busy = false }
        do {
            let result = try await model.channelInvitation(code, submit: submit)
            guard !Task.isCancelled else { return }
            preview = result; previewCode = code
            if result["request"]["status"].text == "invited" { await model.sync(force: true) }
        } catch {
            preview = nil; previewCode = ""
            self.error = submit ? AuthCopy.interface("Result unconfirmed. Refresh the invitation; it will not be resubmitted automatically.", language: language) : AuthCopy.interface("Could not read invitation. Check its validity and your workspace membership.", language: language)
        }
    }
}

#if targetEnvironment(macCatalyst)
struct SocialCodeScanner: View {
    /// What to do instead when the camera cannot be used.
    var unavailable: String? = nil
    let found: (String) -> Void
    var body: some View {
        ContentUnavailableView(AuthCopy.text("掃描二維碼", language: AuthCopy.language), systemImage: "qrcode.viewfinder", description: Text(unavailable ?? AuthCopy.text("目前無法使用相機。請返回輸入 GuDuu 號或貼上邀請連結。", language: AuthCopy.language)))
            .modifier(TerminalSheetNavigation(title: AuthCopy.text("掃描二維碼", language: AuthCopy.language)))
    }
}
#else
struct SocialCodeScanner: View {
    /// What to do instead when the camera cannot be used.
    var unavailable: String? = nil
    let found: (String) -> Void
    @State private var permitted = false
    @State private var checked = false
    var body: some View {
        Group {
            if permitted && DataScannerViewController.isSupported && DataScannerViewController.isAvailable {
                SocialScannerCamera(found: found).ignoresSafeArea(edges: .bottom)
            } else {
                ContentUnavailableView(AuthCopy.text("掃描二維碼", language: AuthCopy.language), systemImage: "qrcode.viewfinder", description: Text(checked ? unavailable ?? AuthCopy.text("目前無法使用相機。請返回輸入 GuDuu 號或貼上邀請連結。", language: AuthCopy.language) : AuthCopy.text("正在檢查相機權限…", language: AuthCopy.language)))
            }
        }.modifier(TerminalSheetNavigation(title: AuthCopy.text("掃描二維碼", language: AuthCopy.language)))
            .task {
                guard DataScannerViewController.isSupported else { checked = true; return }
                permitted = await AVCaptureDevice.requestAccess(for: .video); checked = true
            }
    }
}

struct SocialScannerCamera: UIViewControllerRepresentable {
    let found: (String) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(found: found) }
    func makeUIViewController(context: Context) -> DataScannerViewController {
        let controller = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])], qualityLevel: .balanced, recognizesMultipleItems: false, isHighFrameRateTrackingEnabled: false, isHighlightingEnabled: true)
        controller.delegate = context.coordinator
        try? controller.startScanning()
        return controller
    }
    func updateUIViewController(_ uiViewController: DataScannerViewController, context: Context) {}
    static func dismantleUIViewController(_ uiViewController: DataScannerViewController, coordinator: Coordinator) { uiViewController.stopScanning() }
    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let found: (String) -> Void
        var delivered = false
        init(found: @escaping (String) -> Void) { self.found = found }
        func dataScanner(_ dataScanner: DataScannerViewController, didAdd addedItems: [RecognizedItem], allItems: [RecognizedItem]) {
            guard !delivered else { return }
            for item in addedItems {
                if case .barcode(let code) = item, let value = code.payloadStringValue {
                    delivered = true; dataScanner.stopScanning(); found(value); return
                }
            }
        }
    }
}

#endif

struct SocialMyCode: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let number: String
    var body: some View {
        VStack(spacing: 24) {
            Text(AuthCopy.text("我的 GuDuu 號", language: AuthCopy.language)).font(.title2.bold())
            if let filter = CIFilter(name: "CIQRCodeGenerator", parameters: ["inputMessage": Data(number.utf8), "inputCorrectionLevel": "M"]),
               let output = filter.outputImage,
               let cg = CIContext().createCGImage(output.transformed(by: CGAffineTransform(scaleX: 10, y: 10)), from: output.extent.applying(CGAffineTransform(scaleX: 10, y: 10))) {
                Image(uiImage: UIImage(cgImage: cg)).interpolation(.none).resizable().scaledToFit().frame(width: 220, height: 220).padding(20).background(.white, in: RoundedRectangle(cornerRadius: 16))
            }
            Text(number).font(.title3.monospaced()).textSelection(.enabled)
            Text(AuthCopy.text("請朋友在「添加好友」掃描此碼，再確認送出申請。", language: AuthCopy.language)).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            ShareLink(item: number) { Label(AuthCopy.text("分享 GuDuu 號", language: AuthCopy.language), systemImage: "square.and.arrow.up") }.buttonStyle(TerminalActionStyle())
        }.padding(28).frame(maxWidth: .infinity, maxHeight: .infinity).background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .modifier(TerminalSheetNavigation(title: AuthCopy.interface("My QR code", language: language)))
    }
}

#if DEBUG
// In-memory simulator fixture. Every HomeAPI request is intercepted; no real invitations.
private final class SocialPreviewRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var requests: [URLRequest] = []
    private var creations: [[String:Any]] = []
    private var loseNext = false
    func loseNextMessage() { lock.lock(); defer {lock.unlock()}; loseNext = true }
    func consumeLostMessage() -> Bool { lock.lock(); defer {lock.unlock()}; let value = loseNext; loseNext = false; return value }
    func create(_ value:[String:Any]) -> Int { lock.lock(); defer {lock.unlock()}; creations.append(value); return creations.count - 1 }
    func created() -> [[String:Any]] { lock.lock(); defer {lock.unlock()}; return creations }
    func append(_ request:URLRequest) { lock.lock(); defer { lock.unlock() }; requests.append(request) }
    func clear() { lock.lock(); defer { lock.unlock() }; requests = []; creations = [] }
    func snapshot() -> [URLRequest] { lock.lock(); defer { lock.unlock() }; return requests }
}
private let socialPreviewRecorder = SocialPreviewRecorder()
final class SocialPreviewProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request:URLRequest) -> Bool { true }
    override class func canonicalRequest(for request:URLRequest) -> URLRequest { request }
    override func startLoading() {
        socialPreviewRecorder.append(request)
        let path = request.url!.path
        var status = 200
        var body = "{}"
        if path.hasSuffix("/createRoom") {
            var bytes = request.httpBody ?? Data()
            if bytes.isEmpty, let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }
                var buffer = [UInt8](repeating:0,count:4096)
                while stream.hasBytesAvailable { let count = stream.read(&buffer,maxLength:buffer.count); if count <= 0 { break }; bytes.append(contentsOf:buffer.prefix(count)) }
            }
            let value = (try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any] ?? [:]
            let index = socialPreviewRecorder.create(value)
            if value["name"] as? String == "Unknown" { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
            body = "{\"room_id\":\"!created\(index):test\"}"
        }
        else if path == "/_matrix/client/v3/rooms/!room:test/state" { body = "[]" }
        else if path == "/_matrix/client/v3/rooms/!personal:test/state" {
            body = #"[{"type":"m.room.create","state_key":"","sender":"@me:test","content":{"co.guduu.kind":"personal","m.federate":false}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.join_rules","state_key":"","content":{"join_rule":"invite"}},{"type":"m.room.power_levels","state_key":"","content":{"users":{"@me:test":100},"state_default":50}}]"#
        }
        else if path == "/_matrix/client/v3/rooms/!friend:test/state" {
            body = #"[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"friend.v1","m.federate":false,"co.guduu.friend.participants":["@me:test","@peer:test"]}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.member","state_key":"@peer:test","content":{"membership":"join"}}]"#
        }
        else if path.hasSuffix("/people/search") { body = #"{"people":[{"id":"@peer:test","name":"Peer","number":"12345"},{"id":"@ai:test","name":"AI","number":"54321"}]}"# }
        else if path.hasSuffix("/people/numbers") { body = #"{"people":[{"id":"@peer:test","number":"12345"}]}"# }
        else if path.hasSuffix("/state/m.room.member/@peer:test") { body = #"{"membership":"join"}"# }
        else if request.value(forHTTPHeaderField:"Authorization") != "Bearer fixture-access" { status = 401 }
        else if path == "/expired" { status = 401; body = #"{"errcode":"M_UNKNOWN_TOKEN"}"# }
        else if path == "/failure" { status = 403; body = #"{"errcode":"M_FORBIDDEN"}"# }
        else if path.hasSuffix("/profile/@me:test") { body = #"{"displayname":"Alice"}"# }
        else if path.hasSuffix("/people/profile") { body = #"{"number":"123456789012"}"# }
        else if path.hasSuffix("/sync") {
            body = #"{"next_batch":"cursor-1","rooms":{"join":{"!room:test":{"state":{"events":[{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"personal"}},{"type":"m.room.member","state_key":"@me:test","content":{"membership":"join"}},{"type":"m.room.name","state_key":"","content":{"name":"Notes"}}]},"timeline":{"events":[],"prev_batch":"older-1"}}}}}"#
        } else if path.hasSuffix("/state/m.room.member/@me:test") { body = #"{"membership":"join"}"# }
        else if path.contains("/state/m.room.encryption") { status = 404; body = #"{"errcode":"M_NOT_FOUND"}"# }
        else if path.contains("/state/m.room.power_levels") { body = #"{"users":{"@me:test":100},"events_default":0}"# }
        else if path == "/_matrix/media/v3/upload" { body = #"{"content_uri":"mxc://test/voice"}"# }
        else if path.contains("/send/m.room.message/") {
            if socialPreviewRecorder.consumeLostMessage() { client?.urlProtocol(self,didFailWithError:URLError(.networkConnectionLost)); return }
            body = #"{"event_id":"$sent"}"#
        }
        else if path == "/_synapse/client/guduu-direct-privacy" {
            let room = URLComponents(url:request.url!,resolvingAgainstBaseURL:false)?.queryItems?.first(where:{$0.name == "room"})?.value
            body = room == "!allowed:test" ? #"{"version":1,"enforced":true,"allowed":true}"# : #"{"version":1,"enforced":true,"allowed":false}"#
        }
        else if path.hasSuffix("/personal-ai/api/v1/chat") {
            if request.httpMethod == "POST", request.value(forHTTPHeaderField:"Origin") != "https://app.guduu.co" { status = 403 }
            body = #"{"revision":"revision","thread":"thread","threads":[],"turns":[],"can_send":true,"platform_models":[]}"#
        }
        if path.hasSuffix("/sync"), status == 200 {
            var payload = try! JSONSerialization.jsonObject(with:Data(body.utf8)) as! [String:Any]
            var rooms = payload["rooms"] as! [String:Any]
            let joined = socialPreviewRecorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!invited:test/join" }
            let declined = socialPreviewRecorder.snapshot().contains { $0.url?.path == "/_matrix/client/v3/rooms/!invited:test/leave" }
            let events: [[String:Any]] = [
                ["type":"m.room.create","state_key":"","content":["co.guduu.kind":"channel"]],
                ["type":"m.room.name","state_key":"","content":["name":"Invited channel"]],
                ["type":"m.room.member","state_key":"@me:test","content":["membership":joined ? "join" : "invite"]]
            ]
            if joined {
                var joinedRooms = rooms["join"] as! [String:Any]
                joinedRooms["!invited:test"] = ["state":["events":events]]
                rooms["join"] = joinedRooms
            } else if !declined { rooms["invite"] = ["!invited:test":["invite_state":["events":events]]] }
            var joinedRooms = rooms["join"] as! [String:Any]
            for (index,created) in socialPreviewRecorder.created().enumerated() where created["name"] as? String != "Unknown" {
                var events:[[String:Any]] = [
                    ["type":"m.room.create","state_key":"","content":created["creation_content"] ?? [:]],
                    ["type":"m.room.member","state_key":"@me:test","content":["membership":"join"]]
                ]
                if let name = created["name"] { events.append(["type":"m.room.name","state_key":"","content":["name":name]]) }
                for peer in created["invite"] as? [String] ?? [] { events.append(["type":"m.room.member","state_key":peer,"content":["membership":"invite"]]) }
                joinedRooms["!created\(index):test"] = ["state":["events":events]]
            }
            rooms["join"] = joinedRooms
            payload["rooms"] = rooms
            body = String(data:try! JSONSerialization.data(withJSONObject:payload),encoding:.utf8)!
        }
        client?.urlProtocol(self,didReceive:HTTPURLResponse(url:request.url!,statusCode:status,httpVersion:nil,headerFields:["Content-Type":"application/json"])!,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:Data(body.utf8)); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}


struct HomeSocialPreview: View {
    @State private var model: HomeModel
    @State private var finished = false
    init() {
        let api = HomeAPI(protocolClasses: [SocialPreviewProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "SOCIAL-PREVIEW", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: "SOCIAL-PREVIEW", api: api, store: CredentialStore(service: "co.guduu.social-preview." + UUID().uuidString))
        model.number = "123456789012"
        _model = State(initialValue: model)
    }
    var body: some View {
        HomeSocialHub(model: model, onOpen: { finished = true })
            .safeAreaInset(edge: .bottom) { Text(AuthCopy.text("隔離預覽 · 不會送出真實邀請", language: AuthCopy.language)).font(.caption).foregroundStyle(.secondary).padding(8) }
            .guduuDialog(AuthCopy.text("流程完成", language: AuthCopy.language), isPresented: $finished) { Button(AuthCopy.text("繼續預覽", language: AuthCopy.language), role: .cancel) {} } message: { Text(AuthCopy.text("已開啟：", language: AuthCopy.language) + (model.currentRoom?.title(me: model.userID) ?? AuthCopy.text("對話", language: AuthCopy.language))) }
    }
}

/// A private chat with a long history, offline, to check its layout and keyboard by hand.
/// Every request goes to the fixture protocol; nothing is sent anywhere.
struct PrivateChatLayoutPreview: View {
    @State private var model: HomeModel
    init() {
        SkinStore.shared.selectDuet()
        let api = HomeAPI(protocolClasses: [SocialPreviewProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "CHAT-PREVIEW", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: "CHAT-PREVIEW", api: api, store: CredentialStore(service: "co.guduu.chat-preview." + UUID().uuidString))
        var room = HomeRoom(id: "!direct:test")
        func member(_ id: String, _ name: String) -> String { #"{"type":"m.room.member","state_key":"\#(id)","content":{"membership":"join","displayname":"\#(name)"}}"# }
        let state = #"{"type":"m.room.create","state_key":"","content":{"co.guduu.kind":"direct.v1","co.guduu.direct.participants":["@me:test","@friend:test"]}}"#
            + "," + member("@me:test", "Me") + "," + member("@friend:test", "28925") + "," + member("@friendai:test", "GuDuu（28925的 AI 分身）")
        let now = Date().timeIntervalSince1970 * 1000
        let events = (0..<400).map { i -> String in
            let sender = i % 3 == 0 ? "@friend:test" : i % 7 == 0 ? "@friendai:test" : "@me:test"
            let body = i % 7 == 0 && sender == "@friendai:test" ? "**要點** 第 \(i) 條回覆，帶一個 [鏈接](https://example.com)。" : "第 \(i) 條消息"
            return #"{"type":"m.room.message","event_id":"$p\#(i)","sender":"\#(sender)","origin_server_ts":\#(Int(now) - (400 - i) * 60000),"content":{"msgtype":"\#(sender == "@friendai:test" ? "m.notice" : "m.text")","body":"\#(body)"}}"#
        }
        if let update = try? JSONDecoder().decode(NodeJSON.self, from: Data(("{\"state\":{\"events\":[" + state + "]},\"timeline\":{\"events\":[" + events.joined(separator: ",") + "]}}").utf8)) {
            room.merge(update)
        }
        model.rooms[room.id] = room; model.selectedRoom = room.id; model.directPermissions[room.id] = true
        _model = State(initialValue: model)
    }
    var body: some View { HomePreviewView(model: model) }
}
#endif

/// Uses the signed Matrix media route, never a third-party URL or shared account cache.
struct HomePeerAvatar: View {
    let model: HomeModel
    let room: HomeRoom
    var size: CGFloat = 32
    private var uri: String {
        guard let peer = room.directPeer(me: model.userID) else { return "" }
        return room.content("m.room.member", key: peer)["avatar_url"].text
    }
    var body: some View {
        ZStack {
            Circle().fill(TerminalTheme.accent.opacity(0.10))
            if let image = model.cachedAvatar(room: room.id, uri: uri) { Image(uiImage: image).resizable().scaledToFill() }
            else { Text(String(room.title(me: model.userID).trimmingCharacters(in: .whitespacesAndNewlines).prefix(1)).uppercased())
                    .font(.system(size: size * 0.43, weight: .medium)).foregroundStyle(TerminalTheme.accent) }
        }.frame(width: size, height: size).clipShape(Circle()).accessibilityHidden(true)
            .task(id: model.commandPreferenceKey + "|" + room.id + "|" + uri) {
                _ = await model.loadAvatar(room: room.id, uri: uri)
            }
    }
}

struct WorkspaceAvatar: View {
    let model: HomeModel
    let room: HomeRoom
    private var uri: String { room.content("m.room.avatar")["url"].text }
    var body: some View {
        // Keep a real view mounted before the asynchronous image exists.
        // An empty Group has no child to run the loading task on.
        ZStack {
            Color.clear
            if let image = model.cachedAvatar(room: room.id, uri: uri) { Image(uiImage:image).resizable().scaledToFill() }
        }
            .frame(width:40,height:40).clipped().accessibilityHidden(true)
            .task(id:model.commandPreferenceKey + "|" + room.id + "|" + uri) {
                _ = await model.loadAvatar(room: room.id, uri: uri)
            }
    }
}
