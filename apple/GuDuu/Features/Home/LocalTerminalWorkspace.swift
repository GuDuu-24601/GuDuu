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
    /// True while the Mac session is being started.
    var starting: Bool { operationBusy }
    var pairing = false
    /// The phone is retrying after a dropped connection; the Mac session goes on meanwhile.
    var reconnecting = false
    /// Size of the Mac terminal. A paired phone draws at the same size, or the output would wrap wrongly.
    private(set) var columns = 100
    private(set) var rows = 28
    var canReconnect: Bool { !isMac && !running && lan.canReconnect }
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
        let state: NodeJSON
        do { state = try await api.ai(["action": .string("gemini_cli_state"), "revision": .string("")]) }
        catch {
            guard revision == self.revision else { return }
            stop(); notice = "node_unavailable"; return
        }
        do {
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
        guard !isMac, !running, !pairing else { return }
        pairing = true; defer { pairing = false }
        notice = ""; browse()
        let expected = revision
        do {
            try await lan.pair(code.trimmingCharacters(in: .whitespacesAndNewlines))
            guard revision == expected else { return }
            cursor = 0; chunks = []; displayGeneration = UUID(); running = true; startLoop()
        } catch {
            guard revision == expected else { return }
            notice = (error as? TerminalPairFailure)?.rawValue ?? "pair_failed"
        }
    }
    /// Continues with the same pairing. Nothing typed before the drop is sent again.
    func reconnect() {
        guard canReconnect else { return }
        notice = ""; outgoing = []; running = true; startLoop()
    }
    /// Leaves the Mac session running and forgets the pairing on this phone.
    func disconnect() {
        guard !isMac else { return }
        stop(); notice = ""; browse()
    }
    func closed() { if !isMac, !running, !pairing { lan.stopBrowsing() } }
    func share() {
        guard isMac, running else { return }
        do {
            try lan.host(account: account) { [weak self] action, params in
                guard let self, self.running else { return .object(["status": .string("stopped")]) }
                var response = (try? await self.command(action, parameters: params))?.dictionary ?? ["status": .string("failed")]
                if action == "poll" {
                    response["privacy_waiting"] = .bool(self.privacyPending != .null)
                    response["columns"] = .number(Double(self.columns)); response["rows"] = .number(Double(self.rows))
                }
                return .object(response)
            }
        } catch { notice = "network_failed" }
    }
    @discardableResult func input(_ bytes: Data...) -> Bool {
        guard bytes.allSatisfy({ $0.count <= 16384 }) else { notice = "input_too_long"; return false }
        guard running, !reconnecting, bytes.allSatisfy({ !$0.isEmpty }), outgoing.count + bytes.count <= 32 else { notice = "input_failed"; return false }
        outgoing += bytes
        return true
    }
    /// Pastes the text and presses Return. Returns false when nothing was queued, so the text can be kept.
    func submit(_ text: String) -> Bool {
        !text.isEmpty && input(Data(("\u{1b}[200~" + text + "\u{1b}[201~").utf8), Data([13]))
    }
    func resize(columns: Int, rows: Int) {
        guard isMac, running, (10...400).contains(columns), (2...200).contains(rows) else { return }
        self.columns = columns; self.rows = rows
        Task { _ = try? await command("resize", parameters: ["columns": String(columns), "rows": String(rows)]) }
    }
    private func startLoop() {
        loop?.cancel()
        let expected = revision
        reconnecting = false
        loop = Task { [weak self] in
            var drops = 0
            while !Task.isCancelled {
                guard let self, self.revision == expected, self.running else { return }
                var sending = false
                do {
                    if !self.outgoing.isEmpty {
                        // Remove before dispatch. Ambiguous input is never automatically replayed.
                        let input = self.outgoing.removeFirst(); sending = true
                        let args = ["data": input.base64EncodedString()]
                        let response = self.isMac ? try await self.command("input", parameters: args) : try await self.lan.request("input", parameters: args)
                        // Uncertain input is reported, not replayed; the session itself is still alive.
                        if response["status"].text == "input_uncertain" { self.notice = "input_failed" }
                        else if response["status"].text != "accepted" { throw AuthFailure.invalidResponse }
                        else if ["input_failed", "input_too_long", "input_uncertain"].contains(self.notice) { self.notice = "" }
                        sending = false
                    }
                    let args = ["cursor": String(self.cursor)]
                    let response = self.isMac ? try await self.command("poll", parameters: args) : try await self.lan.request("poll", parameters: args)
                    guard self.revision == expected else { return }
                    if !self.isMac {
                        if response["privacy_waiting"].flag { self.notice = "review_on_mac" }
                        else if self.notice == "review_on_mac" { self.notice = "" }
                    }
                    guard ["running", "exited"].contains(response["status"].text) else { throw AuthFailure.invalidResponse }
                    drops = 0; self.reconnecting = false
                    if !self.isMac {
                        let columns = Int(response["columns"].number), rows = Int(response["rows"].number)
                        if (10...400).contains(columns), (2...200).contains(rows), columns != self.columns || rows != self.rows {
                            self.columns = columns; self.rows = rows
                        }
                    }
                    if response["gap"].flag { self.notice = "output_gap" }
                    if let data = Data(base64Encoded: response["data"].text), !data.isEmpty {
                        self.chunkID += 1; self.chunks.append((self.chunkID, data))
                        if self.chunks.count > 128 { self.chunks.removeFirst(self.chunks.count - 128) }
                    }
                    self.cursor = Int(response["cursor"].number)
                    if response["status"].text == "exited" { self.running = false; self.notice = "exited"; self.lan.stop(); self.browse(); return }
                } catch {
                    guard self.revision == expected, !Task.isCancelled else { return }
                    if self.isMac { self.stop(); self.notice = "connection_lost"; return }
                    // Reading output again is safe. Anything typed is dropped, never sent a second time.
                    if sending || !self.outgoing.isEmpty { self.outgoing = []; self.notice = "input_uncertain" }
                    drops += 1; self.reconnecting = true
                    if drops >= 5 || !self.lan.canReconnect {
                        self.reconnecting = false; self.running = false
                        self.notice = self.lan.canReconnect ? "connection_lost" : "code_expired"
                        self.browse(); return
                    }
                    try? await Task.sleep(for: .seconds(1))
                }
                try? await Task.sleep(for: .milliseconds(100))
            }
        }
    }
    func stop() {
        privacyPending = .null; privacyDecision = nil
        revision = UUID(); loop?.cancel(); loop = nil; inferenceLoop?.cancel(); inferenceLoop = nil; lan.stop(); running = false; reconnecting = false; outgoing = []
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
    /// A phone uses a smaller font: it shows the Mac's full width and scrolls sideways.
    static let font: CGFloat = 13.5, phoneFont: CGFloat = 11
    static func size(columns: Int, rows: Int) -> CGSize {
        let font = UIFont.monospacedSystemFont(ofSize: phoneFont, weight: .regular)
        let cell = ("W" as NSString).size(withAttributes: [.font: font])
        // One spare half cell keeps rounding from dropping the last column or row.
        return CGSize(width: ceil((CGFloat(columns) + 0.5) * cell.width), height: ceil((CGFloat(rows) + 0.5) * ceil(font.lineHeight)))
    }
    /// Answers the emulator sends by itself to status and device queries, never something typed.
    static func isAutomaticReply(_ data: Data) -> Bool {
        let text = String(decoding: data, as: UTF8.self)
        return text.hasPrefix("\u{1b}P") || text.hasPrefix("\u{1b}]")
            || text.range(of: "^\u{1b}\\[[?>=]?[0-9;]*\\$?[cnRuyt]$", options: .regularExpression) != nil
    }
    func makeCoordinator() -> Coordinator { Coordinator(workspace) }
    static func makeTerminal(font size: CGFloat) -> SwiftTerm.TerminalView {
        let view = SwiftTerm.TerminalView(frame: .zero)
        view.font = .monospacedSystemFont(ofSize: size, weight: .regular)
        // SwiftTerm's own box drawing rounds each cell to whole pixels, so frames end short of
        // the text they surround on wide rows. The font's line characters stay on the text grid.
        view.customBlockGlyphs = false
        return view
    }
    func makeUIView(context: Context) -> SwiftTerm.TerminalView {
        let view = Self.makeTerminal(font: workspace.isMac ? Self.font : Self.phoneFont)
        view.terminalDelegate = context.coordinator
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
        func send(source: SwiftTerm.TerminalView, data: ArraySlice<UInt8>) {
            // The Mac's own terminal already answered; a second answer would arrive as stray typing.
            if !workspace.isMac, TerminalEmulatorView.isAutomaticReply(Data(data)) { return }
            workspace.input(Data(data))
        }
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
    /// True in the separate Mac window: the header becomes the title bar beside the
    /// window's own close/minimise/zoom buttons.
    var inWindow = false
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.openURL) private var openURL
    @State private var margin: CGFloat = 18
    @State private var choosing = false
    @State private var sharing = false
    @State private var showCode = true
    @State private var copied = false
    @State private var scanning = false
    @State private var scanned = ""
    @State private var code = ""
    @State private var message = ""
    /// What to do once the user agrees to end the running session; nil only stops it.
    @State private var ending = false
    @State private var afterEnding: (() async -> Void)?
    private func t(_ key: String) -> String {
        let bundle = Bundle(path: Bundle.main.path(forResource: AuthCopy.language, ofType: "lproj") ?? "") ?? .main
        return bundle.localizedString(forKey: "terminal.local." + key, value: key, table: nil)
    }
    private var dark: Bool { colorScheme == .dark }
    /// A page in the main area, laid out like Feed: its menu is in the top bar, the same margins below.
    private var page: Bool { !inWindow && !embeddedInSettings }
    var body: some View {
        if let workspace = model?.localTerminal {
            VStack(spacing: 0) {
                if page { Color.clear.frame(height: 0).pageOptions { options(workspace) } } else { header(workspace) }
                if workspace.isMac { toolbar(workspace) }
                VStack(alignment: .leading, spacing: 12) {
                    if !pairingPage(workspace) { notice(workspace) }
                    if workspace.isMac && !workspace.lan.pairingCode.isEmpty && !workspace.lan.connected && showCode { pairing(workspace) }
                    if let review = OutboundPrivacyReview(workspace.privacyPending["privacy_review"]), let model {
                        TerminalPrivacyReview(workspace: workspace, model: model, review: review)
                            .id(review.receipt["id"].text)
                    }
                    if workspace.running || !workspace.chunks.isEmpty {
                        terminal(workspace)
                            .frame(minHeight: embeddedInSettings ? 360 : 160, maxHeight: embeddedInSettings ? nil : .infinity)
                    } else if workspace.isMac {
                        stopped(workspace)
                    } else if embeddedInSettings {
                        mobilePairing(workspace)
                    } else {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 26) {
                                notice(workspace)
                                mobilePairing(workspace)
                            }.frame(maxWidth: 900, alignment: .leading).padding(.horizontal, margin)
                                .padding(.top, pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity)
                        }.scrollDismissesKeyboard(.interactively)
                    }
                }.padding(.horizontal, pairingPage(workspace) ? 0 : page ? margin : workspace.isMac ? 18 : 16)
                    .padding(.top, pairingPage(workspace) ? 0 : page && !workspace.isMac ? pageTopMargin : 14).padding(.bottom, pairingPage(workspace) ? 0 : 8)
                    .frame(maxHeight: embeddedInSettings ? nil : .infinity, alignment: .top)
                if workspace.running || !workspace.chunks.isEmpty { footer(workspace) }
            }.foregroundStyle(TerminalTheme.ink)
                .background(TerminalTheme.background)
                .tint(TerminalTheme.accent)
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { selection in
                    if let folder = try? selection.get(), let model {
                        endThen(workspace) { await workspace.choose(folder: folder, model: model, dark: dark) }
                    }
                }
                .guduuDialog(t("share_title"), isPresented: $sharing) {
                    Button(t("share")) { sharing = false; showCode = true; workspace.share() }
                    Button(t("cancel"), role: .cancel) { sharing = false }
                } message: { Text(t("share_confirm")) }
                .guduuDialog(t("end_title"), isPresented: $ending) {
                    Button(t(afterEnding == nil ? "end_stop" : "end_restart"), role: .destructive) {
                        ending = false
                        let action = afterEnding; afterEnding = nil
                        if let action { Task { await action() } } else { workspace.stop() }
                    }
                    Button(t("cancel"), role: .cancel) { ending = false; afterEnding = nil }
                } message: { Text(t("end_help")) }
                .sheet(isPresented: $scanning, onDismiss: {
                    guard !scanned.isEmpty else { return }
                    let value = scanned; scanned = ""
                    Task { await workspace.pair(value) }
                }) {
                    SocialCodeScanner(unavailable: t("camera_off")) { value in scanned = value; scanning = false }
                }
                .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { margin = $0 < 500 ? 18 : 28 }
                .task {
                    workspace.browse()
                    if let model { await workspace.open(model: model, dark: dark) }
                }
                .onDisappear { workspace.closed() }
        } else {
            VStack(spacing: 0) {
                if inWindow { Color.clear.frame(height: 46) }
                else { Color.clear.frame(height: 0).pageOptions { options(nil) } }
                ContentUnavailableView(t("mac_title"), systemImage: "terminal", description: Text(t("login")))
            }.background(TerminalTheme.background)
        }
    }

    /// A new folder, a new model and Stop all end the running session, so they ask first.
    private func endThen(_ workspace: LocalTerminalWorkspace, _ action: (() async -> Void)?) {
        guard workspace.running else { if let action { Task { await action() } }; return }
        afterEnding = action; ending = true
    }

    @ViewBuilder private func terminal(_ workspace: LocalTerminalWorkspace) -> some View {
        if workspace.isMac {
            TerminalEmulatorView(workspace: workspace, dark: dark).id(workspace.displayGeneration)
        } else {
            let size = TerminalEmulatorView.size(columns: workspace.columns, rows: workspace.rows)
            GeometryReader { area in
                ScrollView([.horizontal, .vertical]) {
                    TerminalEmulatorView(workspace: workspace, dark: dark).id(workspace.displayGeneration)
                        .frame(width: size.width, height: size.height)
                        .frame(minWidth: area.size.width, minHeight: area.size.height, alignment: .topLeading)
                }.defaultScrollAnchor(.bottomLeading)
            }
        }
    }

    /// Nothing is connected on this iPhone or iPad yet, so the page explains how to pair.
    private func pairingPage(_ workspace: LocalTerminalWorkspace) -> Bool {
        page && !workspace.isMac && !workspace.running && workspace.chunks.isEmpty
    }
    private func options(_ workspace: LocalTerminalWorkspace?) -> some View {
        PageOptionsMenu(title: "CLI", label: AuthCopy.interface("CLI options", language: AuthCopy.language), help: t("page_help")) {
            if let workspace, !workspace.isMac, workspace.running {
                Button { workspace.disconnect() } label: { Label(t("disconnect"), systemImage: "xmark.circle") }
                    .accessibilityIdentifier("cli.disconnect")
            }
        }.accessibilityIdentifier("cli.options")
    }

    /// Room for the window's close, minimise and zoom buttons. They end 70 pt from the edge, and
    /// Mac shows this layout at 77%, so the space is wider here than it looks on screen.
    private static let windowButtonsWidth: CGFloat = 110

    /// Title bar: what is open and where, plus window-level actions.
    private func header(_ workspace: LocalTerminalWorkspace) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "apple.terminal").font(.system(size: 14)).foregroundStyle(TerminalTheme.accent).accessibilityHidden(true)
            Text(t(workspace.isMac ? "mac_title" : "mobile_title")).font(.system(size: 14, weight: .semibold)).lineLimit(1).fixedSize()
            if workspace.isMac {
                Text(workspace.directory).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                    .lineLimit(1).truncationMode(.head)
            }
            Spacer(minLength: 8)
            if !workspace.isMac && workspace.running {
                Button(t("disconnect")) { workspace.disconnect() }.font(.system(size: 14))
                    .buttonStyle(.plain).foregroundStyle(TerminalTheme.accent).frame(minHeight: 44)
                    .accessibilityIdentifier("cli.disconnect")
            }
        }.padding(.leading, inWindow ? Self.windowButtonsWidth : 16).padding(.trailing, 10).frame(height: 46)
            .background(TerminalTheme.sidebar)
            .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.rail).frame(height: 1) }
    }

    /// One line for what went wrong, with the action that helps and a way to put it away.
    @ViewBuilder private func notice(_ workspace: LocalTerminalWorkspace) -> some View {
        let key = workspace.reconnecting ? "reconnecting" : workspace.notice.isEmpty ? workspace.lan.notice : workspace.notice
        if !key.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if workspace.reconnecting { ProgressView().controlSize(.small) }
                Text(t(key)).font(.system(size: 13)).foregroundStyle(TerminalTheme.warning).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if key == "network_failed", !workspace.isMac, let url = URL(string: UIApplication.openSettingsURLString) {
                    Button(t("open_settings")) { openURL(url) }.buttonStyle(.plain).font(.system(size: 13)).foregroundStyle(TerminalTheme.accent)
                } else if !workspace.reconnecting {
                    Button { workspace.notice = ""; workspace.lan.notice = "" } label: { Image(systemName: "xmark").font(.system(size: 11)).frame(width: 28, height: 28) }
                        .buttonStyle(.plain).foregroundStyle(TerminalTheme.secondary).accessibilityLabel(t("dismiss"))
                }
            }.accessibilityIdentifier("cli.notice")
        }
    }

    /// Folder, model and session state: changed here while the terminal stays in view.
    private func toolbar(_ workspace: LocalTerminalWorkspace) -> some View {
        let unavailable = NativeMacOperations.adapter == nil || workspace.starting
        let folder = workspace.running ? workspace.folder : workspace.rememberedFolder
        return HStack(spacing: 8) {
            GuDuuMenu {
                Button { choosing = true } label: { Label(t("choose_folder"), systemImage: "folder") }
                if folder != nil {
                    Button {
                        guard let model else { return }
                        endThen(workspace) { await workspace.useDefaultFolder(model: model, dark: dark) }
                    } label: { Label(t("default_folder_use"), systemImage: "tray") }
                }
            } label: { chip(folder?.lastPathComponent ?? t("default_folder"), icon: "folder", menu: true) }
                .buttonStyle(.plain).fixedSize().disabled(unavailable).accessibilityLabel(t("folder"))
            GuDuuMenu {
                ForEach(LocalTerminalWorkspace.models, id: \.self) { name in
                    Button {
                        guard let model, name != workspace.selectedModel else { return }
                        endThen(workspace) { await workspace.select(model: name, model: model, dark: dark) }
                    } label: {
                        if name == workspace.selectedModel { Label(name, systemImage: "checkmark") } else { Text(name) }
                    }
                }
            } label: { chip(workspace.selectedModel, icon: "cpu", menu: true) }
                .buttonStyle(.plain).fixedSize().disabled(unavailable).accessibilityLabel(t("model"))
            Spacer(minLength: 8)
            if workspace.running {
                if workspace.lan.sharing {
                    if workspace.lan.connected {
                        Label(t("phone_connected"), systemImage: "iphone").font(.system(size: 12)).foregroundStyle(TerminalTheme.success)
                    } else if !showCode {
                        Button { showCode = true } label: { chip(t("show_code"), icon: "qrcode") }.buttonStyle(.plain)
                    }
                    Button { workspace.lan.stop() } label: { chip(t("unshare"), icon: "iphone.slash") }.buttonStyle(.plain)
                } else {
                    Button { sharing = true } label: { chip(t("share"), icon: "iphone") }.buttonStyle(.plain)
                }
            }
            HStack(spacing: 6) {
                if workspace.starting { ProgressView().controlSize(.small) }
                else { Circle().fill(workspace.running ? TerminalTheme.success : TerminalTheme.secondary).frame(width: 7, height: 7) }
                Text(t(workspace.starting ? "starting" : workspace.running ? "running" : "stopped")).font(.system(size: 12))
            }.foregroundStyle(workspace.running ? TerminalTheme.success : TerminalTheme.secondary)
            if workspace.running {
                Button { endThen(workspace, nil) } label: { chip(t("stop"), icon: "stop.fill") }.buttonStyle(.plain)
                    .foregroundStyle(TerminalTheme.error)
            }
        }.padding(.horizontal, 18).frame(minHeight: 44)
            .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.rail).frame(height: 1) }
    }

    private func chip(_ title: String, icon: String, menu: Bool = false) -> some View {
        HStack(spacing: 6) {
            Image(systemName: icon).font(.system(size: 11))
            Text(title).font(.system(size: 12)).lineLimit(1)
            if menu { Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold)).foregroundStyle(TerminalTheme.secondary) }
        }.padding(.horizontal, 10).frame(height: 28)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.border))
            .contentShape(Rectangle())
    }

    /// Nothing is running on this Mac: say so and offer the one next step.
    private func stopped(_ workspace: LocalTerminalWorkspace) -> some View {
        VStack(spacing: 12) {
            if workspace.starting {
                ProgressView()
                Text(t("starting")).font(.system(size: 15)).foregroundStyle(TerminalTheme.secondary)
            } else {
                Image(systemName: "apple.terminal").font(.system(size: 30, weight: .light)).foregroundStyle(TerminalTheme.secondary).accessibilityHidden(true)
                Text(t("empty_title")).font(.system(size: 17, weight: .semibold))
                Text(t("empty_help")).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary)
                Button(t("restart")) { Task { if let model { await workspace.start(folder: workspace.rememberedFolder, model: model, dark: dark) } } }
                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(NativeMacOperations.adapter == nil).padding(.top, 6)
            }
        }.multilineTextAlignment(.center).frame(maxWidth: .infinity, maxHeight: embeddedInSettings ? nil : .infinity).padding(.vertical, 24)
    }

    private func pairing(_ workspace: LocalTerminalWorkspace) -> some View {
        HStack(alignment: .top, spacing: 18) {
            if let image = qr(workspace.lan.pairingCode) {
                Image(uiImage: image).interpolation(.none).resizable().scaledToFit().frame(width: 168, height: 168)
                    .padding(8).background(.white, in: RoundedRectangle(cornerRadius: 8)).accessibilityLabel(t("pair_title"))
            }
            VStack(alignment: .leading, spacing: 10) {
                Text(t("pair_title")).font(.system(size: 16, weight: .semibold))
                Text(t("pair_scope")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    Button(t(copied ? "copied" : "copy_code")) {
                        // The code grants control of the session, so it leaves the clipboard on its own.
                        UIPasteboard.general.setItems([[UTType.utf8PlainText.identifier: workspace.lan.pairingCode]], options: [.expirationDate: Date().addingTimeInterval(120)])
                        copied = true
                        Task { try? await Task.sleep(for: .seconds(2)); copied = false }
                    }
                    Button(t("hide")) { showCode = false }
                }.buttonStyle(TerminalActionStyle())
            }.frame(maxWidth: .infinity, alignment: .leading)
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }

    private func mobilePairing(_ workspace: LocalTerminalWorkspace) -> some View {
        VStack(alignment: .leading, spacing: 24) {
            VStack(alignment: .leading, spacing: 18) {
                Text(t("pair_heading")).font(.system(size: page ? 17 : 22, weight: .semibold))
                ForEach(1...3, id: \.self) { step in
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(String(step)).font(.system(size: 14, weight: .semibold)).monospacedDigit().foregroundStyle(TerminalTheme.accent).frame(width: 16)
                        Text(t("pair_step\(step)")).font(.system(size: 16))
                    }
                }
            }.modifier(CLIPageCard(on: page))
            VStack(alignment: .leading, spacing: 12) {
                Button { scanning = true } label: {
                    HStack(spacing: 8) {
                        if workspace.pairing { ProgressView().tint(TerminalTheme.buttonInk) } else { Image(systemName: "qrcode.viewfinder") }
                        Text(t(workspace.pairing ? "connecting" : "scan"))
                    }.frame(maxWidth: .infinity)
                }.buttonStyle(TerminalActionStyle(primary: true)).disabled(workspace.pairing).accessibilityIdentifier("cli.scan")
                if workspace.lan.notice.isEmpty {
                    HStack(spacing: 8) {
                        if workspace.lan.hosts.isEmpty { ProgressView().controlSize(.small) }
                        else { Image(systemName: "checkmark.circle.fill").foregroundStyle(TerminalTheme.success) }
                        Text(t(workspace.lan.hosts.isEmpty ? "searching" : "found"))
                    }.font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                }
            }
            VStack(alignment: .leading, spacing: 10) {
                Text(t("pasted_help")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                HStack(spacing: 8) {
                    TextField(t("paste_code"), text: $code).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .font(.system(size: 14)).padding(.horizontal, 12).frame(minHeight: 44)
                        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        .onSubmit { pairPasted(workspace) }.accessibilityIdentifier("cli.code")
                    Button(t("pair")) { pairPasted(workspace) }
                        .buttonStyle(TerminalActionStyle())
                        .disabled(workspace.pairing || code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }.frame(maxWidth: page ? .infinity : 560, alignment: .leading).padding(.top, page ? 0 : 12).frame(maxWidth: .infinity)
    }
    private func pairPasted(_ workspace: LocalTerminalWorkspace) {
        guard !code.isEmpty else { return }
        Task { await workspace.pair(code); if workspace.running { code = "" } }
    }

    /// Message input, as in a terminal prompt. A phone also gets the keys its keyboard lacks.
    @ViewBuilder private func footer(_ workspace: LocalTerminalWorkspace) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if !workspace.isMac && !workspace.running {
                HStack(spacing: 10) {
                    if workspace.canReconnect {
                        Button { workspace.reconnect() } label: { Text(t("reconnect")).frame(maxWidth: .infinity) }.buttonStyle(TerminalActionStyle(primary: true))
                    }
                    Button { workspace.disconnect() } label: { Text(t("pair_again")).frame(maxWidth: .infinity) }.buttonStyle(TerminalActionStyle())
                }
            } else {
                if !workspace.isMac { keys(workspace) }
                HStack(spacing: 8) {
                    TextField(t("message"), text: $message, axis: workspace.isMac ? .horizontal : .vertical)
                        .lineLimit(1...4)
                        .font(.system(size: workspace.isMac ? 13.5 : 16, design: workspace.isMac ? .monospaced : .default))
                        .textFieldStyle(.plain)
                        .padding(.horizontal, 12).padding(.vertical, 8).frame(minHeight: 44)
                        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.border))
                        .onSubmit { send(workspace) }.accessibilityIdentifier("cli.message")
                    if workspace.isMac {
                        Button("Ctrl-C") { workspace.input(Data([3])) }
                            .buttonStyle(TerminalActionStyle()).disabled(!workspace.running)
                    }
                    Button(t("send")) { send(workspace) }
                        .buttonStyle(TerminalActionStyle(primary: true)).disabled(message.isEmpty || !workspace.running || workspace.reconnecting)
                }
            }
        }.padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 12)
            .background(TerminalTheme.sidebar)
            .overlay(alignment: .top) { Rectangle().fill(TerminalTheme.border).frame(height: 1) }
    }

    /// Permission prompts are answered with arrows and Return, which a phone keyboard cannot type here.
    private func keys(_ workspace: LocalTerminalWorkspace) -> some View {
        HStack(spacing: 6) {
            key("Esc", workspace, [27])
            key("Tab", workspace, [9])
            key("Ctrl-C", workspace, [3])
            key(nil, icon: "arrow.up", label: t("key_up"), workspace, [27, 91, 65])
            key(nil, icon: "arrow.down", label: t("key_down"), workspace, [27, 91, 66])
            key(nil, icon: "return", label: t("key_return"), workspace, [13])
        }.disabled(workspace.reconnecting).accessibilityElement(children: .contain).accessibilityLabel(t("keys"))
    }
    private func key(_ title: String?, icon: String = "", label: String = "", _ workspace: LocalTerminalWorkspace, _ bytes: [UInt8]) -> some View {
        Button { workspace.input(Data(bytes)) } label: {
            Group { if let title { Text(title) } else { Image(systemName: icon) } }
                .font(.system(size: 13, weight: .medium)).lineLimit(1).minimumScaleFactor(0.8)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(TerminalTheme.ink.opacity(0.06), in: RoundedRectangle(cornerRadius: 8)).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityLabel(title ?? label)
    }

    /// Keeps the text when nothing was queued, so a long message is not lost.
    private func send(_ workspace: LocalTerminalWorkspace) {
        if workspace.submit(message) { message = "" }
    }
    private func qr(_ text: String) -> UIImage? {
        let filter = CIFilter.qrCodeGenerator(); filter.message = Data(text.utf8)
        guard let output = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 6, y: 6)),
              let image = CIContext().createCGImage(output, from: output.extent) else { return nil }
        return UIImage(cgImage: image)
    }
}

private struct CLIPageCard: ViewModifier {
    let on: Bool
    func body(content: Content) -> some View {
        if on { content.padding(18).frame(maxWidth: .infinity, alignment: .leading).dawnCard() } else { content }
    }
}

/// Mac: the terminal is a separate window that can be moved, resized and kept beside the app.
/// It reads the signed-in account from the main window and never signs in itself.
/// iPhone and iPad show the terminal as a page instead. Leaving it keeps a running session alive.
struct TerminalWindowPresentation: ViewModifier {
    @Binding var isPresented: Bool
    let model: HomeModel?
    @Environment(\.openWindow) private var openWindow
    func body(content: Content) -> some View {
        if TerminalWindowHub.usesSeparateWindow {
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
        } else { content }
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
                Button(t("review_cancel")) { workspace.privacyDecision = false }.buttonStyle(TerminalActionStyle())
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
    /// Mac uses a real, movable window; iPhone and iPad show a page.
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
        DesktopCLIWorkspaceView(model: hub.model, inWindow: true)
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
