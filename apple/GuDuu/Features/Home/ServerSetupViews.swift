// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// The administrator's setup of a self-hosted server, inside the App (owner decision
/// 2026-12-26). GuDuu's own service needs none of this. Becoming the administrator needs
/// the setup code the installer printed on the server; the server, not the App, decides
/// who the administrator is. The stored API key is never shown again.
@MainActor @Observable
final class ServerSetupModel {
    nonisolated static let path = "/personal-ai/api/v1/server-setup"
    private let api: HomeAPI
    private(set) var state: NodeJSON = .null
    private(set) var loaded = false
    private(set) var busy = false
    var error: String?
    var notice: String?

    init(api: HomeAPI) { self.api = api }

    var administrator: Bool { state["administrator"].flag }
    var claimed: Bool { state["claimed"].flag }
    var provider: NodeJSON { state["provider"] }
    var configured: Bool { provider["configured"].flag }
    var federation: NodeJSON { state["federation"] }
    /// Opened by itself after signing in: nobody has set this server up yet, or the
    /// administrator has not chosen a model yet.
    var needsSetup: Bool { loaded && (!claimed || (administrator && !configured)) }

    func load() async {
        do { state = try await api.request(Self.path); loaded = true; error = nil }
        catch { self.error = ServerSetupCopy.failure(error) }
    }

    private func send(_ body: [String: NodeJSON], saved: String? = nil) async -> Bool {
        guard !busy else { return false }
        busy = true; error = nil; notice = nil
        defer { busy = false }
        do {
            state = try await api.request(Self.path, method: "POST", body: .object(body)); loaded = true
            notice = saved
            return true
        } catch { self.error = ServerSetupCopy.failure(error); return false }
    }

    func claim(_ code: String) async -> Bool {
        await send(["action": .string("claim"), "code": .string(code)])
    }

    func saveProvider(endpoint: String, model: String, key: String) async -> Bool {
        await send(["action": .string("provider"), "endpoint": .string(endpoint), "model": .string(model), "key": .string(key)],
                   saved: ServerSetupCopy.text("saved"))
    }

    func saveFederation(mode: String, servers: [String], blocked: [String]) async -> Bool {
        await send(["action": .string("federation"), "mode": .string(mode),
                    "servers": .array(servers.map { .string($0) }), "blocked": .array(blocked.map { .string($0) })],
                   saved: ServerSetupCopy.text("federationRequested"))
    }
}

/// The server settings page: a setup code first, then the model provider and federation.
struct ServerSetupView: View {
    let setup: ServerSetupModel
    /// Shown by itself after signing in: a closing button and a short welcome.
    var welcome = false
    var onDone: (() -> Void)?
    @State private var code = ""
    @State private var choice = "openai"
    @State private var endpoint = ""
    @State private var modelName = ""
    @State private var key = ""
    @State private var federationMode = "off"
    @State private var servers = ""
    @State private var blocked = ""
    @FocusState private var focused: String?
    private func t(_ key: String) -> String { ServerSetupCopy.text(key) }
    private var server: OwnServer? { ServerChoice.shared.server }

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            if !setup.loaded {
                if let error = setup.error {
                    GuDuuNotice(text: error, boxed: true) { Button(t("retry")) { Task { await setup.load() } } }
                } else { TerminalLoading(color: TerminalTheme.secondary).frame(maxWidth: .infinity) }
            } else if !setup.administrator {
                claimCard
            } else {
                summaryCard
                providerCard
                if setup.federation["available"].flag { federationCard }
                if welcome, setup.configured, let onDone {
                    Button(t("done")) { onDone() }.buttonStyle(TerminalActionStyle(primary: true))
                        .frame(maxWidth: .infinity, alignment: .trailing).accessibilityIdentifier("serverSetup.done")
                }
            }
        }
        .task { if !setup.loaded { await setup.load() }; adopt() }
        .onChange(of: setup.state) { _, _ in adopt() }
    }

    /// The form starts from what the server has; the key field stays empty.
    private func adopt() {
        let current = setup.provider
        guard current["configured"].flag else { return }
        let address = current["endpoint"].text
        choice = presets.first(where: { $0.endpoint == address })?.id ?? "custom"
        if choice == "custom" { endpoint = address }
        modelName = current["model"].text
        let federation = setup.federation
        if ["off", "allowlist", "open"].contains(federation["mode"].text) { federationMode = federation["mode"].text }
        servers = federation["servers"].items.map(\.text).joined(separator: "\n")
        blocked = federation["blocked"].items.map(\.text).joined(separator: "\n")
    }

    private struct Preset: Identifiable { let id: String; let name: String; let endpoint: String }
    private var presets: [Preset] {
        setup.state["presets"].items.map { Preset(id: $0["id"].text, name: $0["name"].text, endpoint: $0["endpoint"].text) }
    }

    // MARK: Setup code

    private var claimCard: some View {
        card {
            Label(server?.name ?? "", systemImage: "server.rack").font(.system(size: 13, weight: .medium))
                .foregroundStyle(TerminalTheme.accent)
            Text(t(setup.claimed ? "claimedTitle" : "claimTitle")).font(.system(size: 20, weight: .semibold))
            Text(t(setup.claimed ? "claimedHelp" : "claimHelp")).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
            field(t("code"), text: $code, placeholder: "K7QDM-9P2FX", id: "code", monospaced: true)
            Text(t("codeHelp")).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            status
            HStack(spacing: 10) {
                Spacer()
                if welcome, let onDone { Button(t("later")) { onDone() }.buttonStyle(TerminalActionStyle()) }
                Button { Task { if await setup.claim(code) { code = "" } } } label: { busyLabel(t("confirm")) }
                    .buttonStyle(TerminalActionStyle(primary: true))
                    .disabled(setup.busy || code.filter { $0.isLetter || $0.isNumber }.count != 10)
                    .accessibilityIdentifier("serverSetup.claim")
            }
        }
    }

    // MARK: Overview

    private var summaryCard: some View {
        card {
            Label(server?.name ?? "", systemImage: "server.rack").font(.system(size: 13, weight: .medium))
                .foregroundStyle(TerminalTheme.accent)
            Text(t(setup.configured ? "ready" : "notReady")).font(.system(size: 20, weight: .semibold))
            HStack(spacing: 18) {
                dot(t("signIn"), ok: true)
                dot(t(setup.configured ? "model" : "modelMissing"), ok: setup.configured)
                if setup.federation["available"].flag {
                    dot(t("federation") + " · " + t("mode." + (setup.federation["mode"].text.isEmpty ? "off" : setup.federation["mode"].text)), ok: true)
                }
            }.font(.system(size: 13))
            Text(t("administrator")).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
        }
    }

    private func dot(_ text: String, ok: Bool) -> some View {
        HStack(spacing: 6) {
            Circle().fill(ok ? TerminalTheme.success : TerminalTheme.warning).frame(width: 7, height: 7)
            Text(text)
        }
    }

    // MARK: Model provider

    private var providerCard: some View {
        card {
            Text(t("providerTitle")).font(.system(size: 17, weight: .semibold))
            Text(t("providerHelp")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) { providerOptions }
                VStack(spacing: 10) { providerOptions }
            }
            if choice == "custom" {
                field(t("endpoint"), text: $endpoint, placeholder: "https://models.example.com/v1", id: "endpoint")
            }
            field(t("modelName"), text: $modelName, placeholder: choice == "ollama" ? "qwen3" : "gpt-4o-mini", id: "model")
            if choice != "ollama" || !key.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(t("key")).font(.system(size: 13, weight: .semibold))
                    SecureField(t(setup.provider["key"].flag ? "keyKeep" : "keyEnter"), text: $key)
                        .textFieldStyle(.plain).focused($focused, equals: "key")
                        .padding(.horizontal, 14).frame(minHeight: 44)
                        .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(focused == "key" ? TerminalTheme.accent : TerminalTheme.border))
                        .accessibilityIdentifier("serverSetup.key")
                }
            }
            if choice == "ollama" {
                Text(t("localHelp")).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            status
            HStack {
                Spacer()
                Button {
                    let address = choice == "custom" ? endpoint : presets.first(where: { $0.id == choice })?.endpoint ?? ""
                    Task { if await setup.saveProvider(endpoint: address, model: modelName, key: key) { key = "" } }
                } label: { busyLabel(t("save")) }
                    .buttonStyle(TerminalActionStyle(primary: true))
                    .disabled(setup.busy || modelName.trimmingCharacters(in: .whitespaces).isEmpty
                              || (choice == "custom" && endpoint.trimmingCharacters(in: .whitespaces).isEmpty))
                    .accessibilityIdentifier("serverSetup.saveProvider")
            }
        }
    }

    @ViewBuilder private var providerOptions: some View {
        ForEach(presets + [Preset(id: "custom", name: t("custom"), endpoint: "")]) { preset in
            Button { choice = preset.id } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(preset.name).font(.system(size: 15, weight: .medium)).foregroundStyle(TerminalTheme.ink)
                    Text(t("preset." + preset.id)).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
                }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
                    .background(choice == preset.id ? TerminalTheme.accent.opacity(0.07) : TerminalTheme.background,
                                in: RoundedRectangle(cornerRadius: 14))
                    .overlay(RoundedRectangle(cornerRadius: 14).stroke(choice == preset.id ? TerminalTheme.accent : TerminalTheme.border,
                                                                       lineWidth: choice == preset.id ? 1.5 : 1))
                    .contentShape(RoundedRectangle(cornerRadius: 14))
            }.buttonStyle(.plain)
                .accessibilityAddTraits(choice == preset.id ? .isSelected : [])
                .accessibilityIdentifier("serverSetup.provider." + preset.id)
        }
    }

    // MARK: Federation

    private var federationCard: some View {
        card {
            Text(t("federationTitle")).font(.system(size: 17, weight: .semibold))
            Text(t("federationHelp")).font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Picker(t("federationTitle"), selection: $federationMode) {
                ForEach(["off", "allowlist", "open"], id: \.self) { Text(t("mode." + $0)).tag($0) }
            }.pickerStyle(.segmented).labelsHidden().accessibilityIdentifier("serverSetup.federation.mode")
            if federationMode == "allowlist" { lines(t("servers"), text: $servers, id: "servers") }
            if federationMode != "off" { lines(t("blocked"), text: $blocked, id: "blocked") }
            if setup.federation["pending"].flag {
                Text(t("federationPending")).font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
            } else if !setup.federation["error"].text.isEmpty {
                GuDuuNotice(t("federationFailed") + setup.federation["error"].text)
            }
            HStack {
                Spacer()
                Button {
                    let split = { (text: String) in text.split(whereSeparator: { $0 == "\n" || $0 == "," }).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } }
                    Task { await setup.saveFederation(mode: federationMode, servers: federationMode == "allowlist" ? split(servers) : [],
                                                      blocked: federationMode == "off" ? [] : split(blocked)) }
                } label: { busyLabel(t("apply")) }
                    .buttonStyle(TerminalActionStyle(primary: true)).disabled(setup.busy)
                    .accessibilityIdentifier("serverSetup.federation.save")
            }
        }
    }

    // MARK: Pieces

    @ViewBuilder private var status: some View {
        if let error = setup.error { GuDuuNotice(error).accessibilityIdentifier("serverSetup.error") }
        else if let notice = setup.notice {
            Label(notice, systemImage: "checkmark.circle").font(.system(size: 13)).foregroundStyle(TerminalTheme.success)
        }
    }

    private func busyLabel(_ text: String) -> some View {
        Group { if setup.busy { TerminalLoading(color: TerminalTheme.buttonInk) } else { Text(text) } }.frame(minWidth: 88)
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14) { content() }
            .padding(20).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 18))
            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(TerminalTheme.border, lineWidth: 0.8))
    }

    private func field(_ title: String, text: Binding<String>, placeholder: String, id: String, monospaced: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.system(size: 13, weight: .semibold))
            TextField(placeholder, text: text)
                .font(.system(size: 15, design: monospaced ? .monospaced : .default))
                .textFieldStyle(.plain).textInputAutocapitalization(.never).autocorrectionDisabled()
                .focused($focused, equals: id)
                .padding(.horizontal, 14).frame(minHeight: 44)
                .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(focused == id ? TerminalTheme.accent : TerminalTheme.border))
                .accessibilityIdentifier("serverSetup." + id)
        }
    }

    private func lines(_ title: String, text: Binding<String>, id: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.system(size: 13, weight: .semibold))
            TextEditor(text: text).font(.system(size: 14, design: .monospaced)).scrollContentBackground(.hidden)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .focused($focused, equals: id)
                .padding(8).frame(minHeight: 80)
                .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(focused == id ? TerminalTheme.accent : TerminalTheme.border))
                .accessibilityIdentifier("serverSetup." + id)
        }
    }
}

/// Shown by itself after signing in to a server nobody has set up yet.
struct ServerSetupSheet: View {
    let setup: ServerSetupModel
    let onDone: () -> Void
    var body: some View {
        NavigationStack {
            ScrollView {
                ServerSetupView(setup: setup, welcome: true, onDone: onDone)
                    .padding(24).frame(maxWidth: 760).frame(maxWidth: .infinity)
            }
            .background(TerminalTheme.background)
            .guduuSheetBar(ServerSetupCopy.text("title")) {
                Button(ServerSetupCopy.text("close")) { onDone() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            }
        }
        .tint(TerminalTheme.accent).modifier(AuthAppearance())
    }
}

enum ServerSetupCopy {
    /// English keys of AuthCopy.xcstrings, which carries zh-Hant, en, ja and ko.
    static let keys: [String: String] = [
        "title": "Server settings",
        "close": "Close",
        "retry": "Try again",
        "done": "Finish",
        "later": "Later",
        "confirm": "Confirm",
        "claimTitle": "Set up this server",
        "claimHelp": "When installation finished, the server showed a setup code. Enter it to become this server's administrator.",
        "claimedTitle": "This server has an administrator",
        "claimedHelp": "Only the administrator changes this server's settings. If that is you on a new account, enter a new setup code.",
        "code": "Setup code",
        "codeHelp": "Single use, valid for 30 minutes. For a new code, run this in the server's install folder: docker compose -f compose.json exec -T personal-api python -c 'import app; app.setup_code()'",
        "ready": "Everything is working",
        "notReady": "Choose a model to finish setup",
        "signIn": "Sign-in",
        "model": "Model",
        "modelMissing": "Model not set",
        "federation": "Other servers",
        "administrator": "You are this server's administrator. Other accounts on it do not see these settings.",
        "providerTitle": "Model provider",
        "providerHelp": "Main AI answers with this model for every account on this server. GuDuu credits are not used.",
        "preset.openai": "Hosted API",
        "preset.ollama": "Model on this computer",
        "preset.custom": "OpenAI-compatible address",
        "custom": "Other",
        "endpoint": "API address",
        "modelName": "Model",
        "key": "API key",
        "keyKeep": "Saved · leave empty to keep it",
        "keyEnter": "Paste the key",
        "localHelp": "A model on your own computer needs a GPU or a fast machine, and a context window of at least 16k tokens.",
        "save": "Save",
        "saved": "Settings saved",
        "federationTitle": "Chat with other servers",
        "federationHelp": "Off: only accounts on this server chat. Allow list: only the servers you name. Open: any server, except those you block.",
        "mode.off": "Off",
        "mode.allowlist": "Allow list",
        "mode.open": "Open",
        "servers": "Allowed servers, one per line",
        "blocked": "Blocked servers, one per line",
        "apply": "Apply",
        "federationRequested": "Requested. The server applies it within a minute.",
        "federationPending": "Waiting for the server to apply the change…",
        "federationFailed": "The server could not apply the last change: ",
        "error.INVALID_CODE": "This code is wrong, used or expired. Print a new one on the server.",
        "error.NOT_ADMINISTRATOR": "Only this server's administrator can change this.",
        "error.HTTPS_REQUIRED": "Use an https address, or http only on this computer or your local network.",
        "error.INVALID_ENDPOINT": "Enter an address such as https://api.example.com/v1.",
        "error.INVALID_SETTINGS": "Check the model name and key.",
        "error.INVALID_SERVERS": "Check the server names.",
        "error.FEDERATION_UNAVAILABLE": "This server can't chat with other servers. Install it with a domain for that.",
        "error.unavailable": "Couldn't reach the server's settings. Check the connection and try again.",
    ]

    static func text(_ key: String, _ language: String = AuthCopy.language) -> String {
        guard let english = keys[key] else { return key }
        return AuthCopy.interface(english, language: language)
    }

    static func failure(_ error: Error) -> String {
        if let failure = error as? NodeFailure, keys["error." + failure.code] != nil { return text("error." + failure.code) }
        return text("error.unavailable")
    }
}
