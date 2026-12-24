// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import UIKit
import SwiftUI
import UniformTypeIdentifiers
import CryptoKit
import SwiftTerm
import CoreImage.CIFilterBuiltins

@MainActor @Observable
final class LocalTerminalWorkspace {
    let account: String
    let lan = TerminalLAN()
    var running = false
    var notice = ""
    var folder: URL?
    /// Folder the running CLI actually uses (the chosen folder or the private default).
    var directory = ""
    static let models = ["gemini-3.8-flash", "gemini-3.1-flash-lite"]
    var selectedModel: String
    private var modelKey: String { "guduu.cli.model." + account }
    private var folderKey: String { "guduu.cli.folder." + account }
    var session = ""
    var chunks: [(Int, Data)] = []
    var displayGeneration = UUID()
    var cursor = 0
    var privacyPending: NodeJSON = .null
    var privacyDecision: Bool?
    private var chunkID = 0
    private var loop: Task<Void, Never>?
    private var inferenceLoop: Task<Void, Never>?
    private var stopping: Task<Void, Never>?
    private var outgoing: [Data] = []
    private var revision = UUID()
    private var accessing = false
    private var operationBusy = false
    var isMac: Bool {
        #if targetEnvironment(macCatalyst)
        return true
        #else
        return false
        #endif
    }
    init(account: String) {
        self.account = account
        let saved = UserDefaults.standard.string(forKey: "guduu.cli.model." + account)
        selectedModel = saved.flatMap { Self.models.contains($0) ? $0 : nil } ?? Self.models[0]
    }
    /// The remembered project folder, if its bookmark still resolves.
    var rememberedFolder: URL? {
        guard let data = UserDefaults.standard.data(forKey: folderKey) else { return nil }
        var stale = false
        #if targetEnvironment(macCatalyst)
        let url = try? URL(resolvingBookmarkData: data, options: [.withSecurityScope], bookmarkDataIsStale: &stale)
        #else
        let url = try? URL(resolvingBookmarkData: data, bookmarkDataIsStale: &stale)
        #endif
        return url
    }
    /// Opening the CLI page starts the terminal at once, in the remembered folder or a
    /// private default workspace. Folder and model are then changed inside the terminal.
    func open(model: HomeModel, dark: Bool) async {
        guard isMac, !running, !operationBusy, NativeMacOperations.adapter != nil, notice.isEmpty else { return }
        await start(folder: rememberedFolder, model: model, dark: dark)
    }
    func choose(folder: URL, model: HomeModel, dark: Bool) async {
        let scoped = folder.startAccessingSecurityScopedResource()
        defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
        #if targetEnvironment(macCatalyst)
        let bookmark = try? folder.bookmarkData(options: [.withSecurityScope], includingResourceValuesForKeys: nil, relativeTo: nil)
        #else
        let bookmark = try? folder.bookmarkData()
        #endif
        if let bookmark { UserDefaults.standard.set(bookmark, forKey: folderKey) }
        await start(folder: folder, model: model, dark: dark)
    }
    func useDefaultFolder(model: HomeModel, dark: Bool) async {
        UserDefaults.standard.removeObject(forKey: folderKey)
        await start(folder: nil, model: model, dark: dark)
    }
    func select(model name: String, model: HomeModel, dark: Bool) async {
        guard Self.models.contains(name), name != selectedModel || !running else { return }
        selectedModel = name; UserDefaults.standard.set(name, forKey: modelKey)
        // The node binds a CLI session to one model, so a change starts a new session.
        let current = folder
        await start(folder: current, model: model, dark: dark)
    }
    func command(_ action: String, parameters: [String: String] = [:]) async throws -> NodeJSON {
        try await NativeMacOperations.execute(parameters.merging(["id": UUID().uuidString, "operation": "terminal", "action": action, "account": account, "session": session]) { _, fixed in fixed })
    }
    func start(folder: URL?, model: HomeModel, dark: Bool) async {
        guard isMac, !operationBusy else { return }
        operationBusy = true; defer { operationBusy = false }
        stop(); await stopping?.value; notice = ""
        let revision = revision
        self.folder = folder; accessing = folder?.startAccessingSecurityScopedResource() ?? false
        session = UUID().uuidString
        let api = model.api
        do {
            let state = try await api.ai(["action": .string("gemini_cli_state"), "revision": .string("")])
            guard revision == self.revision else { return }
            let response = try await command("start", parameters: ["directory": folder?.path ?? "", "model": selectedModel, "revision": state["revision"].text, "locale": AuthCopy.language, "dark": dark ? "true" : "false"])
            guard revision == self.revision else { return }
            if response["status"].text == "sandboxed_host" { stop(); notice = "sandboxed_host"; return }
            guard response["status"].text == "running" else { throw AuthFailure.invalidResponse }
            directory = response["directory"].text
            running = true; startLoop(); startInference(model: model)
        } catch { stop(); notice = "start_failed" }
    }
    private func startInference(model: HomeModel) {
        let expected = revision
        let api = model.api
        inferenceLoop = Task { [weak self] in
            var failures = 0
            while !Task.isCancelled {
                guard let self, self.running, self.revision == expected else { return }
                var heldRequest = ""
                do {
                    let request = try await self.command("infer_poll")
                    guard self.revision == expected else { return }
                    if request["status"].text == "request" {
                        heldRequest = request["request_id"].text
                        var response: NodeJSON
                        var failed = false
                        do {
                            response = try await api.ai(request["body"].dictionary)
                            if response["status"].text == "privacy_paused" {
                                guard let review = OutboundPrivacyReview(response["privacy_review"]),
                                      response["thread"] == model.ai["thread"],
                                      response["revision"] == model.ai["revision"] else { throw AuthFailure.invalidResponse }
                                self.privacyDecision = nil; self.privacyPending = response
                                while self.privacyDecision == nil && !review.expired && self.revision == expected && !Task.isCancelled {
                                    try await Task.sleep(for: .milliseconds(150))
                                }
                                let accepted = self.privacyDecision == true
                                self.privacyPending = .null; self.privacyDecision = nil
                                guard accepted, !review.expired, self.revision == expected, !Task.isCancelled else { throw AuthFailure.invalidResponse }
                                var body = request["body"].dictionary
                                var approval: [String: NodeJSON] = ["id": review.receipt["id"], "digest": review.receipt["digest"], "device_proof": .null]
                                if review.receipt["device_required"].flag {
                                    approval["device_proof"] = try model.privacyDeviceProof(turn: response, review: review)
                                }
                                body["review"] = .object(approval)
                                response = try await api.ai(body)
                                guard response["status"].text != "privacy_paused" else { throw AuthFailure.invalidResponse }
                            }
                        }
                        catch {
                            guard self.revision == expected, !Task.isCancelled else { return }
                            self.privacyPending = .null; self.privacyDecision = nil
                            failed = true
                            response = .object(["error": .object(["message": .string("MODEL_UNCONFIRMED_NO_REPLAY")])])
                            self.notice = "inference_failed"
                        }
                        guard self.revision == expected, !Task.isCancelled else { return }
                        // A failed/unknown model POST is never reissued by this bridge.
                        let encoded = String(decoding: try JSONEncoder().encode(response), as: UTF8.self)
                        let replied = try await self.command("infer_reply", parameters: ["request_id": request["request_id"].text, "response": encoded, "failed": failed ? "true" : "false"])
                        heldRequest = ""
                        guard ["accepted", "stale"].contains(replied["status"].text) else { throw AuthFailure.invalidResponse }
                    }
                    failures = 0
                } catch {
                    guard self.revision == expected, !Task.isCancelled else { return }
                    self.notice = "inference_failed"
                    // Release a held slot with a failure (never a replayed model call) so the CLI is not left waiting.
                    if !heldRequest.isEmpty {
                        _ = try? await self.command("infer_reply", parameters: ["request_id": heldRequest, "response": #"{"error":{"message":"MODEL_UNCONFIRMED_NO_REPLAY"}}"#, "failed": "true"])
                    }
                    failures += 1
                    if failures >= 10 { self.stop(); self.notice = "inference_failed"; return }
                    try? await Task.sleep(for: .seconds(1))
                    continue
                }
                try? await Task.sleep(for: .milliseconds(150))
            }
        }
    }
    func browse() { if !isMac { lan.browse(account: account) } }
    func pair(_ code: String) async {
        guard !isMac else { return }
        notice = ""
        do {
            try await lan.pair(code.trimmingCharacters(in: .whitespacesAndNewlines))
            cursor = 0; chunks = []; displayGeneration = UUID(); running = true; startLoop()
        } catch { notice = "pair_failed" }
    }
    func share() {
        guard isMac, running else { return }
        do {
            try lan.host(account: account) { [weak self] action, params in
                guard let self, self.running else { return .object(["status": .string("stopped")]) }
                var response = (try? await self.command(action, parameters: params))?.dictionary ?? ["status": .string("failed")]
                if action == "poll" { response["privacy_waiting"] = .bool(self.privacyPending != .null) }
                return .object(response)
            }
        } catch { notice = "network_failed" }
    }
    func input(_ bytes: Data) {
        guard running, !bytes.isEmpty, bytes.count <= 16384, outgoing.count < 32 else { notice = "input_failed"; return }
        outgoing.append(bytes)
    }
    func resize(columns: Int, rows: Int) {
        guard isMac, running else { return }
        Task { _ = try? await command("resize", parameters: ["columns": String(columns), "rows": String(rows)]) }
    }
    private func startLoop() {
        loop?.cancel()
        let expected = revision
        loop = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, self.revision == expected, self.running else { return }
                do {
                    if !self.outgoing.isEmpty {
                        // Remove before dispatch. Ambiguous input is never automatically replayed.
                        let input = self.outgoing.removeFirst()
                        let args = ["data": input.base64EncodedString()]
                        let response = self.isMac ? try await self.command("input", parameters: args) : try await self.lan.request("input", parameters: args)
                        // Uncertain input is reported, not replayed; the session itself is still alive.
                        if response["status"].text == "input_uncertain" { self.notice = "input_failed" }
                        else if response["status"].text != "accepted" { throw AuthFailure.invalidResponse }
                    }
                    let args = ["cursor": String(self.cursor)]
                    let response = self.isMac ? try await self.command("poll", parameters: args) : try await self.lan.request("poll", parameters: args)
                    guard self.revision == expected else { return }
                    if !self.isMac {
                        if response["privacy_waiting"].flag { self.notice = "review_on_mac" }
                        else if self.notice == "review_on_mac" { self.notice = "" }
                    }
                    guard ["running", "exited"].contains(response["status"].text) else { throw AuthFailure.invalidResponse }
                    if response["gap"].flag { self.notice = "output_gap" }
                    if let data = Data(base64Encoded: response["data"].text), !data.isEmpty {
                        self.chunkID += 1; self.chunks.append((self.chunkID, data))
                        if self.chunks.count > 128 { self.chunks.removeFirst(self.chunks.count - 128) }
                    }
                    self.cursor = Int(response["cursor"].number)
                    if response["status"].text == "exited" { self.running = false; self.notice = "exited"; self.lan.stop(); return }
                } catch {
                    self.stop(); self.notice = "connection_lost"; return
                }
                try? await Task.sleep(for: .milliseconds(100))
            }
        }
    }
    func stop() {
        privacyPending = .null; privacyDecision = nil
        revision = UUID(); loop?.cancel(); loop = nil; inferenceLoop?.cancel(); inferenceLoop = nil; lan.stop(); running = false; outgoing = []
        let oldSession = session; session = ""
        if isMac, !oldSession.isEmpty {
            let account = account
            stopping = Task { _ = try? await NativeMacOperations.execute(["id": UUID().uuidString, "operation": "terminal", "account": account, "session": oldSession, "action": "stop"]) }
        }
        if accessing { folder?.stopAccessingSecurityScopedResource(); accessing = false }
        folder = nil; directory = ""; cursor = 0; chunks = []; displayGeneration = UUID()
    }
}

struct TerminalEmulatorView: UIViewRepresentable {
    let workspace: LocalTerminalWorkspace
    var dark = false
    func makeCoordinator() -> Coordinator { Coordinator(workspace) }
    func makeUIView(context: Context) -> SwiftTerm.TerminalView {
        let view = SwiftTerm.TerminalView(frame: .zero)
        view.terminalDelegate = context.coordinator
        view.font = .monospacedSystemFont(ofSize: 13.5, weight: .regular)
        TerminalPalette.apply(to: view, dark: dark)
        context.coordinator.dark = dark
        context.coordinator.skin = SkinStore.shared.skin
        context.coordinator.paper = Dawn.active
        return view
    }
    func updateUIView(_ view: SwiftTerm.TerminalView, context: Context) {
        let skin = SkinStore.shared.skin
        if context.coordinator.dark != dark || context.coordinator.skin != skin || context.coordinator.paper != Dawn.active {
            context.coordinator.paper = Dawn.active
            TerminalPalette.apply(to: view, dark: dark); context.coordinator.dark = dark; context.coordinator.skin = skin
        }
        for (id, data) in workspace.chunks where id > context.coordinator.cursor {
            view.feed(byteArray: Array(data)[...]); context.coordinator.cursor = id
        }
    }
    @MainActor final class Coordinator: NSObject, @preconcurrency TerminalViewDelegate {
        let workspace: LocalTerminalWorkspace
        var cursor = 0
        var dark = false
        var skin = Skin.standard
        var paper = false
        init(_ workspace: LocalTerminalWorkspace) { self.workspace = workspace }
        func send(source: SwiftTerm.TerminalView, data: ArraySlice<UInt8>) { workspace.input(Data(data)) }
        func sizeChanged(source: SwiftTerm.TerminalView, newCols: Int, newRows: Int) { workspace.resize(columns: newCols, rows: newRows) }
        func setTerminalTitle(source: SwiftTerm.TerminalView, title: String) {}
        func hostCurrentDirectoryUpdate(source: SwiftTerm.TerminalView, directory: String?) {}
        func scrolled(source: SwiftTerm.TerminalView, position: Double) {}
        func requestOpenLink(source: SwiftTerm.TerminalView, link: String, params: [String: String]) {}
        func bell(source: SwiftTerm.TerminalView) {}
        func clipboardCopy(source: SwiftTerm.TerminalView, content: Data) {}
        func iTermContent(source: SwiftTerm.TerminalView, content: ArraySlice<UInt8>) {}
        func rangeChanged(source: SwiftTerm.TerminalView, startY: Int, endY: Int) {}
    }
}

struct DesktopCLIWorkspaceView: View {
    var model: HomeModel? = nil
    var embeddedInSettings = false
    /// Set when the view is shown as the terminal pop-up; adds a close button.
    var onClose: (() -> Void)? = nil
    /// True in the separate Mac window: the header becomes the title bar beside the
    /// window's own close/minimise/zoom buttons, so it carries no close button.
    var inWindow = false
    @Environment(\.colorScheme) private var colorScheme
    @State private var choosing = false
    @State private var sharing = false
    @State private var scanning = false
    @State private var code = ""
    @State private var message = ""
    private func t(_ key: String) -> String {
        let bundle = Bundle(path: Bundle.main.path(forResource: AuthCopy.language, ofType: "lproj") ?? "") ?? .main
        return bundle.localizedString(forKey: "terminal.local." + key, value: key, table: nil)
    }
    private var dark: Bool { colorScheme == .dark }
    private let mono = Font.system(size: 13, design: .monospaced)
    var body: some View {
        if let workspace = model?.localTerminal {
            VStack(spacing: 0) {
                header(workspace)
                if workspace.isMac { toolbar(workspace) }
                VStack(alignment: .leading, spacing: 12) {
                    if !workspace.lan.pairingCode.isEmpty { pairing(workspace) }
                    if !workspace.isMac && !workspace.running { mobilePairing(workspace) }
                    if let review = OutboundPrivacyReview(workspace.privacyPending["privacy_review"]), let model {
                        TerminalPrivacyReview(workspace: workspace, model: model, review: review)
                            .id(review.receipt["id"].text)
                    }
                    if workspace.running || !workspace.chunks.isEmpty {
                        TerminalEmulatorView(workspace: workspace, dark: dark).id(workspace.displayGeneration)
                            .frame(minHeight: embeddedInSettings ? 360 : 240, maxHeight: embeddedInSettings ? nil : .infinity)
                    } else if workspace.isMac {
                        Spacer(minLength: 0)
                    }
                    if !workspace.notice.isEmpty {
                        Text(t(workspace.notice)).font(.caption).foregroundStyle(TerminalTheme.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }.padding(.leading, 22).padding(.trailing, 14).padding(.top, 14).padding(.bottom, 8)
                    .frame(maxHeight: embeddedInSettings ? nil : .infinity, alignment: .top)
                if workspace.running || !workspace.chunks.isEmpty { footer(workspace) }
            }.foregroundStyle(TerminalTheme.ink)
                .background(TerminalTheme.background)
                .tint(TerminalTheme.accent)
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { selection in
                    if let folder = try? selection.get() { Task { if let model { await workspace.choose(folder: folder, model: model, dark: dark) } } }
                }
                .guduuDialog(t("share_confirm"), isPresented: $sharing) {
                    Button(t("share")) { workspace.share() }
                }
                .sheet(isPresented: $scanning) {
                    SocialCodeScanner { value in code = value; scanning = false }
                }
                .task {
                    workspace.browse()
                    if let model { await workspace.open(model: model, dark: dark) }
                }
        } else {
            VStack(spacing: 0) {
                if inWindow { Color.clear.frame(height: 46) }
                else if let onClose { HStack { Spacer(); closeButton(onClose) }.padding(8) }
                ContentUnavailableView(t("mac_title"), systemImage: "terminal", description: Text(t("login")))
            }.background(TerminalTheme.background)
        }
    }

    /// Title bar: what is open and where, plus window-level actions.
    private func header(_ workspace: LocalTerminalWorkspace) -> some View {
        HStack(spacing: 10) {
            HStack(spacing: 8) {
                Text("G").font(.system(size: 11, weight: .semibold)).foregroundStyle(TerminalTheme.buttonInk)
                    .frame(width: 18, height: 18).background(TerminalTheme.accent, in: RoundedRectangle(cornerRadius: 5))
                    .accessibilityHidden(true)
                Text(t(workspace.isMac ? "mac_title" : "mobile_title")).font(.system(size: 13, weight: .medium))
                    .lineLimit(1).fixedSize()
                if workspace.isMac {
                    Text(workspace.directory.isEmpty ? t("default_folder") : workspace.directory)
                        .font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                        .lineLimit(1).truncationMode(.head)
                }
            }.padding(.horizontal, 12).frame(maxWidth: 420, minHeight: 32, maxHeight: 32, alignment: .leading)
                .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(TerminalTheme.border))
            Spacer(minLength: 8)
            if workspace.isMac && workspace.running {
                Button {
                    if workspace.lan.sharing { workspace.lan.stop() } else { sharing = true }
                } label: {
                    Image(systemName: workspace.lan.sharing ? "iphone.slash" : "iphone").frame(width: 32, height: 32)
                }.buttonStyle(.plain).foregroundStyle(workspace.lan.sharing ? TerminalTheme.accent : TerminalTheme.secondary)
                    .guduuHelp(t(workspace.lan.sharing ? "unshare" : "share"))
                    .accessibilityLabel(t(workspace.lan.sharing ? "unshare" : "share"))
            }
            if let onClose, !inWindow { closeButton(onClose) }
        }.padding(.leading, inWindow ? 84 : 14).padding(.trailing, 14).frame(height: 46)
            .background(TerminalTheme.sidebar)
            .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.rail).frame(height: 1) }
    }

    private func closeButton(_ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: "xmark").font(.system(size: 13, weight: .semibold)).frame(width: 32, height: 32)
        }.buttonStyle(.plain).foregroundStyle(TerminalTheme.secondary)
            .keyboardShortcut(.cancelAction)
            .guduuHelp(t("close")).accessibilityLabel(t("close"))
    }

    /// Folder, model and session state: changed here while the terminal stays in view.
    private func toolbar(_ workspace: LocalTerminalWorkspace) -> some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Text(workspace.directory.isEmpty ? t("default_folder") : URL(fileURLWithPath: workspace.directory).lastPathComponent)
                    .foregroundStyle(TerminalTheme.ink)
                Text("›").foregroundStyle(TerminalTheme.secondary.opacity(0.6))
                Text(workspace.selectedModel).foregroundStyle(TerminalTheme.secondary)
            }.font(.system(size: 13)).lineLimit(1)
            Spacer(minLength: 8)
            chip(t("choose_folder"), icon: "folder") { choosing = true }
                .disabled(NativeMacOperations.adapter == nil)
            if workspace.folder != nil {
                chip(t("default_folder_use"), icon: "tray") {
                    Task { if let model { await workspace.useDefaultFolder(model: model, dark: dark) } }
                }
            }
            GuDuuMenu {
                ForEach(LocalTerminalWorkspace.models, id: \.self) { name in
                    Button { Task { if let model { await workspace.select(model: name, model: model, dark: dark) } } } label: {
                        if name == workspace.selectedModel { Label(name, systemImage: "checkmark") } else { Text(name) }
                    }
                }
            } label: {
                HStack(spacing: 6) {
                    Circle().fill(TerminalTheme.accent).frame(width: 7, height: 7)
                    Text(workspace.selectedModel).font(.system(size: 12, design: .monospaced))
                    Image(systemName: "chevron.down").font(.system(size: 10, weight: .semibold)).foregroundStyle(TerminalTheme.secondary)
                }.font(.system(size: 12)).padding(.horizontal, 10).frame(height: 26)
                    .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.border))
            }.buttonStyle(.plain).fixedSize()
                .disabled(NativeMacOperations.adapter == nil)
                .accessibilityLabel(t("model"))
            HStack(spacing: 6) {
                Circle().fill(workspace.running ? TerminalTheme.success : TerminalTheme.secondary).frame(width: 7, height: 7)
                Text(t(workspace.running ? "running" : "stopped")).font(.system(size: 12))
            }.foregroundStyle(workspace.running ? TerminalTheme.success : TerminalTheme.secondary)
            if workspace.running {
                Button(t("stop"), role: .destructive) { workspace.stop() }
                    .buttonStyle(TerminalActionStyle())
            } else {
                Button(t("restart")) { Task { if let model { await workspace.start(folder: workspace.rememberedFolder, model: model, dark: dark) } } }
                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(NativeMacOperations.adapter == nil)
            }
        }.padding(.horizontal, 18).frame(minHeight: 40)
            .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.rail).frame(height: 1) }
    }

    private func chip(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(title, systemImage: icon).font(.system(size: 12))
                .padding(.horizontal, 10).frame(height: 26)
                .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.border))
        }.buttonStyle(.plain)
    }

    private func pairing(_ workspace: LocalTerminalWorkspace) -> some View {
        GuDuuDisclosure(t("pair_code")) {
            if let image = qr(workspace.lan.pairingCode) { Image(uiImage: image).interpolation(.none).resizable().scaledToFit().frame(width: 220, height: 220) }
            Text(workspace.lan.pairingCode).font(.caption2).textSelection(.enabled)
            Text(t("pair_scope")).font(.caption).foregroundStyle(TerminalTheme.secondary)
        }.padding(12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
    }

    private func mobilePairing(_ workspace: LocalTerminalWorkspace) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(t("mobile_help"))
            Text(t("found") + " " + String(workspace.lan.hosts.count)).font(.caption).foregroundStyle(TerminalTheme.secondary)
            TextField(t("paste_code"), text: $code).textInputAutocapitalization(.never).autocorrectionDisabled()
                .textFieldStyle(.roundedBorder)
            HStack {
                Button(t("scan")) { scanning = true }.buttonStyle(TerminalActionStyle())
                Button(t("pair")) { Task { await workspace.pair(code); if workspace.running { code = "" } } }
                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(code.isEmpty)
            }
        }
    }

    /// Status line and message input, as in a terminal prompt.
    private func footer(_ workspace: LocalTerminalWorkspace) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if workspace.isMac {
                HStack(spacing: 6) {
                    Text(workspace.directory.isEmpty ? t("default_folder") : (workspace.directory as NSString).lastPathComponent)
                        .foregroundStyle(TerminalTheme.accent).lineLimit(1)
                    Text("›").foregroundStyle(TerminalTheme.secondary)
                    Text(workspace.selectedModel).foregroundStyle(TerminalTheme.secondary)
                    Rectangle().fill(TerminalTheme.border).frame(height: 1).padding(.leading, 6)
                }.font(.system(size: 12, design: .monospaced))
            }
            HStack(spacing: 8) {
                Text("❯").font(.system(size: 15, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                    .accessibilityHidden(true)
                TextField(t("message"), text: $message)
                    .font(.system(size: 13.5, design: .monospaced))
                    .textFieldStyle(.plain)
                    .padding(.horizontal, 12).frame(height: 38)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(TerminalTheme.border))
                    .onSubmit { send(workspace) }
                Button("Ctrl-C") { workspace.input(Data([3])) }
                    .buttonStyle(TerminalActionStyle()).disabled(!workspace.running)
                Button(t("send")) { send(workspace) }
                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(message.isEmpty || !workspace.running)
            }
        }.padding(.horizontal, 18).padding(.top, 10).padding(.bottom, 14)
            .background(TerminalTheme.sidebar)
            .overlay(alignment: .top) { Rectangle().fill(TerminalTheme.border).frame(height: 1) }
    }

    private func send(_ workspace: LocalTerminalWorkspace) {
        guard !message.isEmpty else { return }
        workspace.input(Data(("\u{1b}[200~" + message + "\u{1b}[201~").utf8))
        workspace.input(Data([13])); message = ""
    }
    private func qr(_ text: String) -> UIImage? {
        let filter = CIFilter.qrCodeGenerator(); filter.message = Data(text.utf8)
        guard let output = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 6, y: 6)),
              let image = CIContext().createCGImage(output, from: output.extent) else { return nil }
        return UIImage(cgImage: image)
    }
}

/// Opens the terminal as its own pop-up: a large sheet on Mac and iPad, full screen on
/// iPhone. Closing it leaves a running session alive; only Stop ends it.
struct TerminalWindowPresentation: ViewModifier {
    @Binding var isPresented: Bool
    let model: HomeModel?
    @Environment(\.openWindow) private var openWindow
    func body(content: Content) -> some View {
        if TerminalWindowHub.usesSeparateWindow {
            // Mac: a separate window that can be moved, resized and kept beside the app.
            // It reads the signed-in account from the main window and never signs in itself.
            content
                .onAppear { TerminalWindowHub.shared.model = model }
                .onChange(of: model.map(ObjectIdentifier.init)) { _, _ in TerminalWindowHub.shared.model = model }
                .onChange(of: isPresented) { _, open in
                    guard open else { return }
                    TerminalWindowHub.shared.model = model
                    openWindow(id: TerminalWindowHub.sceneID, value: TerminalWindowHub.windowValue)
                    isPresented = false
                }
                .onDisappear { TerminalWindowHub.shared.signedOut(model) }
        } else if UIDevice.current.userInterfaceIdiom == .phone {
            content.fullScreenCover(isPresented: $isPresented) { window }
        } else {
            content.sheet(isPresented: $isPresented) { sized(window) }
        }
    }
    private var window: some View {
        DesktopCLIWorkspaceView(model: model, onClose: { isPresented = false })
    }
    @ViewBuilder private func sized(_ view: some View) -> some View {
        #if targetEnvironment(macCatalyst)
        if #available(iOS 18.0, *) {
            view.frame(minWidth: 900, idealWidth: 1100, minHeight: 620, idealHeight: 760)
                .presentationSizing(.fitted)
        } else {
            view.frame(minWidth: 900, minHeight: 620)
        }
        #else
        if #available(iOS 18.0, *) { view.presentationSizing(.page) } else { view.presentationDetents([.large]) }
        #endif
    }
}

/// ANSI colors for the embedded terminal, from the selected skin in each appearance.
enum TerminalPalette {
    static func colors(dark: Bool) -> [UInt32] { dark ? TerminalTheme.palette.ansiDark : TerminalTheme.palette.ansiLight }
    @MainActor static func apply(to view: SwiftTerm.TerminalView, dark: Bool) {
        let ansi = colors(dark: dark).map { hex in
            SwiftTerm.Color(red: UInt16((hex >> 16) & 0xFF) * 257, green: UInt16((hex >> 8) & 0xFF) * 257, blue: UInt16(hex & 0xFF) * 257)
        }
        view.installColors(ansi)
        let palette = TerminalTheme.palette
        view.nativeBackgroundColor = TerminalTheme.rgb(dark ? palette.background.0 : palette.background.1)
        view.nativeForegroundColor = TerminalTheme.rgb(dark ? palette.ink.0 : palette.ink.1)
        view.caretColor = TerminalTheme.rgb(dark ? palette.accent.0 : palette.accent.1)
    }
}

private struct TerminalPrivacyReview: View {
    let workspace: LocalTerminalWorkspace
    let model: HomeModel
    let review: OutboundPrivacyReview
    @State private var checked = false
    private func t(_ key: String) -> String {
        let bundle = Bundle(path: Bundle.main.path(forResource: AuthCopy.language, ofType: "lproj") ?? "") ?? .main
        return bundle.localizedString(forKey: "terminal.local." + key, value: key, table: nil)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(t("review_title"), systemImage: "hand.raised").font(.headline)
            Text(t("review_help")).font(.footnote)
            Text(review.receipt["target"].text).font(.caption).textSelection(.enabled)
            PrivacyPayloadView(payload: review.payload).frame(height: 220)
            if review.receipt["device_required"].flag && model.privacyDevice["state"].text != "paired" {
                PrivacyDevicePairCard(model: model)
            }
            GuDuuToggle(t("review_checked"), isOn: $checked)
            HStack {
                Button(t("review_confirm")) { workspace.privacyDecision = true }
                    .buttonStyle(TerminalActionStyle(primary: true))
                    .disabled(!checked || review.expired || (review.receipt["device_required"].flag && model.privacyDevice["state"].text != "paired"))
                Button(t("review_cancel")) { workspace.privacyDecision = false }
            }
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.warning.opacity(0.6)))
    }
}

// MARK: - Separate terminal window (Mac)

/// Shares the signed-in account with the separate terminal window on Mac.
/// The main window publishes its model here; the terminal window only reads it, so the
/// terminal never signs in on its own or holds a second account model.
@MainActor @Observable
final class TerminalWindowHub {
    static let shared = TerminalWindowHub()
    static let sceneID = "terminal"
    /// The value that identifies the single terminal window, so opening it again
    /// brings the existing window forward instead of adding another.
    static let windowValue = "main"
    weak var model: HomeModel?
    var windowOpen = false
    weak var scene: UIWindowScene?
    /// Closes the terminal window when its account leaves the main window (sign-out or
    /// account switch), so no terminal outlives the account that opened it.
    func signedOut(_ leaving: HomeModel?) {
        guard let leaving, model === leaving else { return }
        model = nil
        if let session = scene?.session { UIApplication.shared.requestSceneSessionDestruction(session, options: nil) }
    }
    /// Mac uses a real, movable window; iPhone and iPad keep the pop-up sheet.
    static var usesSeparateWindow: Bool {
        #if targetEnvironment(macCatalyst)
        return UIApplication.shared.supportsMultipleScenes
        #else
        return false
        #endif
    }
}

/// Content of the separate terminal window.
struct TerminalWindowRoot: View {
    @State private var hub = TerminalWindowHub.shared
    var body: some View {
        DesktopCLIWorkspaceView(model: hub.model, onClose: {
            if let session = hub.scene?.session { UIApplication.shared.requestSceneSessionDestruction(session, options: nil) }
        }, inWindow: true)
            .background(TerminalWindowConfigurator())
            .ignoresSafeArea(.container, edges: .top)
            .modifier(AuthAppearance()) // same light/dark choice as the main window
            .onAppear { hub.windowOpen = true }
            .onDisappear { hub.windowOpen = false }
    }
}

/// Sizes the terminal window on first open and keeps it usable when resized.
private struct TerminalWindowConfigurator: UIViewRepresentable {
    func makeUIView(context: Context) -> ConfiguratorView { ConfiguratorView() }
    func updateUIView(_ uiView: ConfiguratorView, context: Context) {}
    final class ConfiguratorView: UIView {
        private var configured = false
        override func didMoveToWindow() {
            super.didMoveToWindow()
            guard !configured, let scene = window?.windowScene else { return }
            configured = true
            TerminalWindowHub.shared.scene = scene
            scene.title = "GuDuu Code"
            #if targetEnvironment(macCatalyst)
            // The terminal header is the title bar: keep the window's own buttons and
            // drag area, hide only the system title text and toolbar strip.
            scene.titlebar?.titleVisibility = .hidden
            scene.titlebar?.toolbar = nil
            scene.sizeRestrictions?.minimumSize = CGSize(width: 860, height: 560)
            let frame = scene.effectiveGeometry.systemFrame
            if frame.width < 1100 || frame.height < 740 {
                let size = CGSize(width: max(frame.width, 1180), height: max(frame.height, 800))
                scene.requestGeometryUpdate(.Mac(systemFrame: CGRect(origin: frame.origin, size: size)))
            }
            #endif
        }
    }
}

/// Allows one main window. A second one (for example from the iPad window switcher)
/// shows a notice instead of starting a second copy of the signed-in account.
struct SingleMainWindow<Content: View>: View {
    @ViewBuilder let content: Content
    @State private var token = UUID()
    @State private var duplicate = false
    private static var owner: UUID? { get { MainWindowRegistry.owner } set { MainWindowRegistry.owner = newValue } }
    var body: some View {
        Group {
            if duplicate {
                VStack(spacing: 14) {
                    Image(systemName: "macwindow.on.rectangle").font(.system(size: 30)).foregroundStyle(TerminalTheme.secondary)
                    Text(Self.t("duplicate_window"))
                        .font(.system(size: 15)).multilineTextAlignment(.center)
                    Button(Self.t("close_window")) { closeScene() }
                        .buttonStyle(TerminalActionStyle(primary: true))
                }.padding(32).frame(maxWidth: .infinity, maxHeight: .infinity)
                    .foregroundStyle(TerminalTheme.ink).background(TerminalTheme.background)
                    .background(SceneFinder { scene = $0 })
            } else {
                content
            }
        }
        .onAppear {
            if let current = Self.owner, current != token { duplicate = true } else { Self.owner = token }
        }
        .onDisappear { if Self.owner == token { Self.owner = nil } }
    }
    @State private var scene: UIWindowScene?
    private static func t(_ key: String) -> String {
        let bundle = Bundle(path: Bundle.main.path(forResource: AuthCopy.language, ofType: "lproj") ?? "") ?? .main
        return bundle.localizedString(forKey: "terminal.local." + key, value: key, table: nil)
    }
    private func closeScene() {
        guard let session = scene?.session else { return }
        UIApplication.shared.requestSceneSessionDestruction(session, options: nil)
    }
}

@MainActor private enum MainWindowRegistry { static var owner: UUID? }

private struct SceneFinder: UIViewRepresentable {
    let found: (UIWindowScene?) -> Void
    func makeUIView(context: Context) -> FinderView { FinderView(found: found) }
    func updateUIView(_ uiView: FinderView, context: Context) {}
    final class FinderView: UIView {
        let found: (UIWindowScene?) -> Void
        init(found: @escaping (UIWindowScene?) -> Void) { self.found = found; super.init(frame: .zero) }
        required init?(coder: NSCoder) { nil }
        override func didMoveToWindow() { super.didMoveToWindow(); let scene = window?.windowScene; DispatchQueue.main.async { self.found(scene) } }
    }
}
