// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit

/// One answer of the node about the cloud browser of a running reply.
struct CloudBrowserFrame {
    static let size = CGSize(width: 900, height: 1100)
    let number: String
    let control: String
    let image: UIImage?

    init?(_ value: NodeJSON) {
        guard value["state"].text == "live", Int(value["number"].text) != nil,
              ["assistant", "owner", "offline"].contains(value["control"].text) else { return nil }
        number = value["number"].text
        control = value["control"].text
        image = Data(base64Encoded: value["image"].text).flatMap { $0.isEmpty || $0.count > 4_000_000 ? nil : UIImage(data: $0) }
    }

    /// Position on the page for a tap on the scaled picture.
    static func point(_ tap: CGPoint, in shown: CGSize) -> (x: String, y: String)? {
        guard shown.width > 0, shown.height > 0, tap.x >= 0, tap.y >= 0, tap.x < shown.width, tap.y < shown.height else { return nil }
        return (String(Int(tap.x / shown.width * size.width)), String(Int(tap.y / shown.height * size.height)))
    }
}

extension HomeModel {
    private func cloudBrowserBody(_ action: String, turn: String) throws -> [String: NodeJSON] {
        try check()
        guard turns.contains(where: { $0["id"].text == turn && $0["cloud_browser"]["live"].flag }) else { throw AuthFailure.invalidResponse }
        return ["action": .string(action), "revision": ai["revision"], "thread": ai["thread"], "id": .string(turn)]
    }

    func cloudBrowserFrame(turn: String, after: String) async throws -> CloudBrowserFrame? {
        var body = try cloudBrowserBody("cloud_browser_view", turn: turn)
        body["after"] = .string(after)
        let result = try await api.ai(body)
        try check()
        return CloudBrowserFrame(result["cloud_browser"])
    }

    /// True only when the page took the action. What the owner enters is neither saved nor repeated.
    func cloudBrowserInput(turn: String, kind: String, x: String = "", y: String = "", text: String = "") async -> Bool {
        do {
            var body = try cloudBrowserBody("cloud_browser_input", turn: turn)
            guard turns.contains(where: { $0["id"].text == turn && !$0["cloud_browser"]["owner_step"].text.isEmpty }) else { return false }
            body["kind"] = .string(kind); body["x"] = .string(x); body["y"] = .string(y); body["text"] = .string(text)
            return try await api.ai(body)["cloud_browser"]["state"].text == "owner_control"
        } catch { return false }
    }
}

struct CloudBrowserLiveCard: View {
    let model: HomeModel
    let turn: NodeJSON
    let language: String
    @State private var frame: CloudBrowserFrame?
    @State private var picture: UIImage?
    @State private var reachable = true
    @State private var enlarged = false
    @State private var entry = ""
    @State private var hidden = true
    @State private var acting = false
    @State private var notice = ""

    private var id: String { turn["id"].text }
    private var request: String { turn["cloud_browser"]["owner_step"].text }
    private var mine: Bool { !request.isEmpty }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }

    private var status: String {
        if !reachable { return t("The live picture is unavailable right now.") }
        switch frame?.control {
        case "owner": return t("You have control of the page.")
        case "offline": return t("Text was filled in. The page stays offline until you confirm.")
        case "assistant": return mine ? t("Tap the page to take control.") : t("GuDuu is operating this page.")
        default: return t("Connecting to the live picture…")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(t("Cloud browser · live"), systemImage: "globe").font(.headline)
                Spacer()
                Button { enlarged.toggle() } label: {
                    Image(systemName: enlarged ? "minus.magnifyingglass" : "plus.magnifyingglass").frame(minWidth: 44, minHeight: 44)
                }
                .accessibilityLabel(enlarged ? t("Show the whole page") : t("Enlarge the page"))
                .disabled(picture == nil)
            }
            if mine {
                Label(request, systemImage: "hand.tap").font(.subheadline.weight(.semibold)).textSelection(.enabled)
            }
            Text(status).font(.footnote).foregroundStyle(.secondary).accessibilityIdentifier("cloudBrowser.status")
            if let picture { page(picture) }
            if mine { controls }
            if !notice.isEmpty { Text(notice).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }
        .foregroundStyle(TerminalTheme.ink)
        .chatCard(legacyRadius: 16, legacyMaxWidth: 640)
        .task(id: id) { await watch() }
        .onChange(of: mine) { _, _ in entry = ""; notice = "" }
    }

    @ViewBuilder private func page(_ image: UIImage) -> some View {
        GeometryReader { space in
            let width = space.size.width * (enlarged ? 2 : 1)
            let size = CGSize(width: width, height: width * CloudBrowserFrame.size.height / CloudBrowserFrame.size.width)
            ScrollView(enlarged ? [.horizontal, .vertical] : []) {
                Image(uiImage: image).resizable().frame(width: size.width, height: size.height)
                    .contentShape(Rectangle())
                    .gesture(SpatialTapGesture().onEnded { tap in
                        guard mine, let point = CloudBrowserFrame.point(tap.location, in: size) else { return }
                        act("tap", x: point.x, y: point.y)
                    })
                    .accessibilityLabel(t("Live picture of the page"))
                    .accessibilityIdentifier("cloudBrowser.picture")
            }
        }
        .aspectRatio(CloudBrowserFrame.size.width / CloudBrowserFrame.size.height, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(mine ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.12), lineWidth: mine ? 2 : 1) }
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Group {
                    if hidden { SecureField(t("Tap a field above, then type here"), text: $entry) } else { TextField(t("Tap a field above, then type here"), text: $entry) }
                }
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(.horizontal, 12).frame(minHeight: 44)
                .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 10))
                .accessibilityIdentifier("cloudBrowser.entry")
                Button { hidden.toggle() } label: { Image(systemName: hidden ? "eye" : "eye.slash").frame(minWidth: 44, minHeight: 44) }
                    .accessibilityLabel(hidden ? t("Show typed text") : t("Hide typed text"))
                Button(t("Enter text")) { act("text", text: entry) }
                    .buttonStyle(TerminalActionStyle()).disabled(entry.isEmpty || entry.count > 2000 || acting)
            }
            HStack(spacing: 8) {
                key("arrow.uturn.backward", t("Back"), "back")
                key("chevron.up", t("Scroll up"), "scroll", x: "450", y: "550", text: "up")
                key("chevron.down", t("Scroll down"), "scroll", x: "450", y: "550", text: "down")
                key("delete.left", t("Delete one character"), "key", text: "Backspace")
                key("return", t("Press Return"), "key", text: "Enter")
            }.disabled(acting)
            Text(t("Your entries go only to this page. GuDuu does not save them or show them to the AI. When you are done, confirm below to give the page back."))
                .font(.footnote).foregroundStyle(.secondary)
        }
    }

    private func key(_ symbol: String, _ label: String, _ kind: String, x: String = "", y: String = "", text: String = "") -> some View {
        Button { act(kind, x: x, y: y, text: text) } label: { Image(systemName: symbol).frame(maxWidth: .infinity, minHeight: 44) }
            .buttonStyle(TerminalActionStyle()).accessibilityLabel(label)
    }

    private func act(_ kind: String, x: String = "", y: String = "", text: String = "") {
        guard !acting else { return }
        acting = true; notice = ""
        Task { @MainActor in
            let done = await model.cloudBrowserInput(turn: id, kind: kind, x: x, y: y, text: text)
            if kind == "text" { entry = "" }
            if !done { notice = t("This action could not be confirmed. Check the picture before trying again.") }
            acting = false
        }
    }

    private func watch() async {
        var number = "0"
        while !Task.isCancelled {
            do {
                let next = try await model.cloudBrowserFrame(turn: id, after: number)
                reachable = next != nil
                if let next { frame = next; number = next.number; picture = next.image ?? picture }
                try await Task.sleep(for: next == nil ? .seconds(3) : .milliseconds(250))
            } catch {
                if Task.isCancelled { return }
                reachable = false
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
            }
        }
    }
}
