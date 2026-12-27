// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
#if DEBUG
import SwiftUI

/// The install guide's screens with sample data; nothing leaves the device.
/// Signing in: --preview-own-server [--code]. After it: --preview-chat-cards --desk --own-server.
enum OwnServerSample {
    nonisolated static let active = ["--own-server", "--preview-own-server"].contains { ProcessInfo.processInfo.arguments.contains($0) }
    nonisolated static let server = OwnServer(origin: URL(string: "https://chat.example.com")!, issuer: URL(string: "https://chat.example.com/auth/")!,
                                              name: "chat.example.com", pin: nil)
    private final class Settings: @unchecked Sendable {
        let lock = NSLock()
        var claimed = false
        var provider = NodeJSON.object(["configured": .bool(false)])
        var mode = "off"
    }
    nonisolated private static let settings = Settings()

    /// A new server: one chat, no goals, no friends yet.
    nonisolated private static var chat: String {
        let now = Int(Date().timeIntervalSince1970), main = String(repeating: "b", count: 32)
        let (title, question, reply) = switch AuthCopy.language {
        case "zh-Hant": ("主聊天", "你好，你可以幫我做什麼？", "你好！我可以陪你整理想法、把目標拆成步驟，也能幫你草擬郵件。\\n\\n想先從哪件事開始？")
        case "ja": ("メインチャット", "こんにちは。何を手伝ってもらえますか？", "こんにちは！アイデアの整理、目標を手順に分けること、メールの下書きをお手伝いできます。\\n\\nまず何から始めましょうか？")
        case "ko": ("메인 채팅", "안녕하세요. 무엇을 도와줄 수 있나요?", "안녕하세요! 생각을 정리하고, 목표를 단계로 나누고, 이메일 초안을 쓰는 일을 도울 수 있어요.\\n\\n무엇부터 시작할까요?")
        default: ("Main chat", "Hello! What can you help me with?", "Hello! I can help you sort out ideas, break a goal into steps and draft emails.\\n\\nWhat would you like to start with?")
        }
        return #"{"thread":"\#(main)","main_thread":"\#(main)","revision":"r1","can_send":true,"task_overview":{"items":[]},"threads":[{"id":"\#(main)","title":"\#(title)","updated":\#(now)}],"#
            + #""turns":[{"id":"t1","text":"\#(question)","status":"succeeded","created":\#(now - 60),"reply":"\#(reply)"}]}"#
    }

    nonisolated static func answer(_ request: URLRequest) -> String {
        guard request.url?.path == ServerSetupModel.path else {
            if request.url?.path.hasSuffix("/v1/health") == true { return #"{"connected":true}"# }
            return request.url?.path == "/personal-ai/api/v1/chat" ? chat : "{}"
        }
        var sent = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {
            stream.open(); defer { stream.close() }
            var buffer = [UInt8](repeating: 0, count: 4096)
            while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 { sent.append(contentsOf: buffer.prefix(count)) }
        }
        let asked = (try? JSONDecoder().decode(NodeJSON.self, from: sent)) ?? .null
        settings.lock.lock(); defer { settings.lock.unlock() }
        switch asked["action"].text {
        case "claim": settings.claimed = true
        case "provider": settings.provider = .object(["configured": .bool(true), "endpoint": asked["endpoint"], "model": asked["model"], "key": .bool(true)])
        case "federation": settings.mode = asked["mode"].text
        default: break
        }
        guard settings.claimed else { return #"{"administrator":false,"claimed":false}"# }
        func preset(_ id: String, _ name: String, _ endpoint: String) -> NodeJSON {
            .object(["id": .string(id), "name": .string(name), "endpoint": .string(endpoint)])
        }
        let state = NodeJSON.object(["administrator": .bool(true), "claimed": .bool(true), "provider": settings.provider,
            "presets": .array([preset("openai", "OpenAI", "https://api.openai.com/v1"), preset("ollama", "Ollama", "http://host.docker.internal:11434/v1")]),
            "federation": .object(["available": .bool(true), "mode": .string(settings.mode), "servers": .array([]), "blocked": .array([])])])
        return String(decoding: (try? JSONEncoder().encode(state)) ?? Data(), as: UTF8.self)
    }

    @MainActor static func fill(_ model: HomeModel) {
        ServerChoice.shared.sample(server)
        model.ai = (try? JSONDecoder().decode(NodeJSON.self, from: Data(chat.utf8))) ?? .null
        model.profileName = "Anna"
        model.ideasReady = true; model.ideasReadAt = Date().addingTimeInterval(86400)
    }
}

struct OwnServerSignInPreview: View {
    @State private var connection: ServiceConnection = {
        let connection = ServiceConnection(preview: true)
        connection.phase = .connected
        return connection
    }()
    init() { ServerChoice.shared.sample(nil) }
    var body: some View {
        Group {
            if ProcessInfo.processInfo.arguments.contains("--code") {
                TerminalAuthStepView(page: TerminalAuthGallery.codePage, resendAfter: Date().addingTimeInterval(60))
            } else {
                TerminalLoginView(onContinue: { _ in }, providers: ServerChoice.shared.server == nil ? [.google, .apple] : [])
            }
        }.environment(\.serviceConnection, connection)
    }
}
#endif
