// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

enum DouyinCopy {
    static func text(_ key: String) -> String {
        let language = AuthCopy.language
        let bundle = Bundle(path: Bundle.main.path(forResource: language, ofType: "lproj") ?? "") ?? .main
        return bundle.localizedString(forKey: "douyin." + key, value: key, table: nil)
    }
}

struct DouyinConnectorView: View {
    let model: HomeModel
    var action: HarnessActionProposal? = nil
    var turn: String = ""
    @State private var videoID = ""
    @State private var disconnecting = false
    @State private var shared = false
    @State private var result: NodeJSON = .null
    @State private var resultThread = ""
    @State private var notice = ""
    private var available: Bool { NativeMacOperations.adapter != nil }
    private var pending: Bool { model.douyinConnection["status"].text == "pending" }
    private var authorized: Bool { model.douyinConnection["status"].text == "authorized" }
    private func perform(_ operation: String) {
        Task {
            notice = ""; shared = false
            let thread = model.ai["thread"].text
            do {
                let value = try await model.performDouyin(operation, videoID: action?.params["video_id"]?.text ?? videoID, action: action, turn: turn)
                if value["status"].text == "verified" { result = value; resultThread = thread }
                else { result = .null }
            } catch { notice = DouyinCopy.text("stale") }
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(DouyinCopy.text("title"), systemImage: "play.rectangle")
            Text(DouyinCopy.text(available ? "local" : "unavailable")).font(.caption)
            if available {
                Text(DouyinCopy.text(model.douyinConnection["status"].text.isEmpty ? "unknown" : model.douyinConnection["status"].text))
                if !model.douyinConnection["account"].text.isEmpty {
                    Text(DouyinCopy.text("account") + " · " + model.douyinConnection["account"].text).font(.caption).textSelection(.enabled)
                }
                if model.douyinBusy {
                    ProgressView().progressViewStyle(GuDuuProgressStyle())
                    Button(DouyinCopy.text("cancel")) { model.cancelDouyin() }
                } else {
                    if !authorized && !pending {
                        Text(DouyinCopy.text("consent")).font(.caption)
                        Button(DouyinCopy.text("connect")) { perform("connect") }.buttonStyle(TerminalActionStyle(primary: true))
                    }
                    if pending {
                        if let data = Data(base64Encoded: model.douyinConnection["qr"].text), let image = UIImage(data: data) {
                            Image(uiImage: image).interpolation(.none).resizable().scaledToFit().frame(maxWidth: 260, maxHeight: 260)
                                .accessibilityLabel(DouyinCopy.text("scan"))
                        }
                        Text(DouyinCopy.text("scan")).font(.caption)
                        Button(DouyinCopy.text("complete")) { perform("complete") }
                    }
                    if authorized || model.douyinConnection["status"].text == "reauth" {
                        if let action, ["videos", "favorites", "text"].contains(action.params["operation"]?.text ?? "") {
                            Text(action.title)
                            Button(DouyinCopy.text("execute")) { perform(action.params["operation"]!.text) }
                        } else if action == nil {
                            HStack {
                                Button(DouyinCopy.text("videos")) { perform("videos") }
                                Button(DouyinCopy.text("favorites")) { perform("favorites") }
                            }
                            TextField(DouyinCopy.text("video_id"), text: $videoID)
                            Button(DouyinCopy.text("text")) { perform("text") }.disabled(videoID.isEmpty)
                        }
                    }
                    HStack {
                        Button(DouyinCopy.text("refresh")) { perform("status") }
                        Button(DouyinCopy.text("disconnect"), role: .destructive) { disconnecting = true }
                    }
                }
                Link(DouyinCopy.text("terms"), destination: URL(string: "https://lf3-cdn-tos.draftstatic.com/obj/ies-hotsoon-draft/microapp/86028a46-aa98-44d8-96eb-7b6add11cbe9.html")!)
                    .font(.caption)
                if result["status"].text == "verified" {
                    Text(DouyinCopy.text("result")).font(.headline)
                    ScrollView { Text(model.douyinPreview(result)).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }.frame(maxHeight: 260)
                    Text(DouyinCopy.text("share_notice")).font(.caption)
                    Button(DouyinCopy.text(shared ? "staged" : "share")) {
                        shared = model.stageDouyinResult(result, thread: resultThread, sourceTurn: turn)
                        if !shared { notice = DouyinCopy.text("stale") }
                    }.disabled(shared || model.douyinBusy)
                }
                if !notice.isEmpty { Text(notice).font(.caption) }
            }
        }.buttonStyle(TerminalActionStyle()).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
            .accessibilityIdentifier("connectors.douyin")
            .guduuDialog(DouyinCopy.text("disconnect_confirm"), isPresented: $disconnecting) {
                Button(DouyinCopy.text("disconnect"), role: .destructive) { result = .null; perform("disconnect") }
            }
            .task { if available && action == nil { perform("status") } }
    }
}
