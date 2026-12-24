// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// A remote MCP server preset the owner can add with one tap.
struct MCPPreset: Identifiable {
    let id: String
    let name: String
    let endpoint: String
    let detail: String
    var symbol = "books.vertical"
    static let all = [MCPPreset(id: "context7", name: "Context7", endpoint: "https://mcp.context7.com/mcp",
                                detail: "Up-to-date library documentation"),
                      MCPPreset(id: "linear", name: "Linear", endpoint: "https://mcp.linear.app/mcp",
                                detail: "Issues and projects · sign in with your account", symbol: "checklist"),
                      MCPPreset(id: "notion", name: "Notion", endpoint: "https://mcp.notion.com/mcp",
                                detail: "Pages and databases · sign in with your account", symbol: "doc.text")]
}

extension HomeModel {
    /// Server-side MCP state for this account: saved servers, status and listed tools. Keys never arrive here.
    var mcpServers: [NodeJSON] { ai["mcp"]["servers"].items }
    var mcpServerLimit: Int { Int(ai["mcp"]["server_limit"].number ?? 10) }
    /// The release includes owner-added MCP servers only when the catalog lists them.
    var mcpReleased: Bool { ai["capability_catalog"]["items"].items.contains { $0["id"].text == "mcp.servers" } }

    /// Add, test or remove one server. Returns a fixed local message on failure, nil on success.
    func mcpAction(_ action: String, _ fields: [String: NodeJSON]) async -> String? {
        await mcpActionResult(action, fields).message
    }

    /// The same, with the server's refusal code so a caller can continue (for example with sign-in).
    func mcpActionResult(_ action: String, _ fields: [String: NodeJSON]) async -> (code: String?, message: String?) {
        guard alive, ["mcp_add", "mcp_test", "mcp_remove"].contains(action) else { return (nil, nil) }
        do {
            let current = try await api.ai(); try check()
            guard !current["revision"].text.isEmpty else { throw AuthFailure.invalidResponse }
            var body = fields
            body["action"] = .string(action); body["revision"] = current["revision"]
            _ = try await api.ai(body); try check()
            await refreshAI()
            return (nil, nil)
        } catch let failure as NodeFailure {
            await refreshAI()
            return (failure.code, MCPServersView.message(failure.code, status: failure.status))
        } catch {
            await refreshAI()
            return ("", AuthCopy.text("Could not confirm the result. Refresh and check the server list.", language: AuthCopy.language))
        }
    }

    /// Sign in to a server that uses OAuth: the server prepares the sign-in link, the system browser
    /// opens it, and only the callback's state and code go back to finish. Nothing is resent.
    func mcpSignIn(label: String, endpoint: String) async -> String? {
        guard alive else { return nil }
        do {
            let current = try await api.ai(); try check()
            let start = try await api.ai(["action": .string("mcp_oauth_start"), "revision": current["revision"],
                                          "label": .string(label), "endpoint": .string(endpoint), "consent": .bool(true)])
            try check()
            guard let url = URL(string: start["mcp_authorization_url"].text), url.scheme == "https", url.host != nil,
                  let state = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "state" })?.value,
                  !state.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await mcpBrowser.authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false)
            try check()
            let code = try Self.mcpConnectorCode(callback, state: state)
            let fresh = try await api.ai(); try check()
            _ = try await api.ai(["action": .string("mcp_oauth_finish"), "revision": fresh["revision"],
                                  "state": .string(state), "code": .string(code)])
            try check()
            await refreshAI()
            return nil
        } catch AuthFailure.cancelled {
            await refreshAI()
            return AuthCopy.text("Sign-in was cancelled.", language: AuthCopy.language)
        } catch let failure as NodeFailure {
            await refreshAI()
            return MCPServersView.message(failure.code, status: failure.status)
        } catch {
            await refreshAI()
            return AuthCopy.text("Could not confirm the result. Refresh and check the server list.", language: AuthCopy.language)
        }
    }

    static func mcpConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "mcp-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count,
              items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
}

/// Settings > MCP: remote MCP servers the owner adds by HTTPS address.
struct MCPServersView: View {
    let model: HomeModel
    let language: String
    @State private var adding = false
    @State private var label = ""
    @State private var endpoint = ""
    @State private var key = ""
    @State private var busy: String?
    @State private var notice: String?
    @State private var removing: NodeJSON?
    @State private var expanded: Set<String> = []

    private func t(_ key: String) -> String { AuthCopy.text(key, language: language) }

    static func message(_ code: String, status: Int) -> String {
        let keys = [
            "MCP_ENDPOINT_INVALID": "Enter a full https:// address without a port, query or login details.",
            "MCP_ENDPOINT_PRIVATE": "This address points to a private or local network. Only public servers can be added.",
            "MCP_KEY_INVALID": "The key must be 8–512 characters without spaces.",
            "MCP_LABEL_INVALID": "The name can be up to 60 characters.",
            "MCP_SERVER_EXISTS": "This server is already added.",
            "MCP_SERVER_LIMIT": "You can add up to 10 servers. Remove one first.",
            "MCP_SERVER_NOT_FOUND": "This server was already removed.",
            "MCP_AUTH_REQUIRED": "The server refused the key. Check it and add the server again.",
            "MCP_PROTOCOL_ERROR": "The address answered, but not as an MCP server.",
            "MCP_TIMEOUT": "The server took too long to answer.",
            "MCP_RESULT_LIMIT": "The server's tool list is too large.",
            "MCP_UNAVAILABLE": "Could not reach the server. Check the address and try again.",
            "MCP_PRIVACY_REVIEW_UNAVAILABLE": "Your privacy gateway does not allow MCP connections yet.",
            "MCP_OAUTH_UNSUPPORTED": "This server needs a sign-in GuDuu cannot use yet. Add it with a key instead.",
            "MCP_OAUTH_PKCE_UNSUPPORTED": "This server's sign-in is not secure enough (no PKCE). It was not added.",
            "MCP_OAUTH_REGISTRATION_UNSUPPORTED": "This server does not let apps register for sign-in. Add it with a key instead.",
            "MCP_OAUTH_REGISTRATION_FAILED": "The server refused GuDuu's sign-in registration. Try again later.",
            "MCP_OAUTH_CLIENT_UNSUPPORTED": "This server only allows apps with a fixed secret. Add it with a key instead.",
            "MCP_OAUTH_RESOURCE_MISMATCH": "The server's sign-in points to another address. It was not added.",
            "MCP_OAUTH_TOKEN_REFUSED": "The sign-in did not complete. Try signing in again.",
            "MCP_OAUTH_UNAVAILABLE": "Could not reach the server's sign-in. Try again later.",
            "MCP_OAUTH_ATTEMPT_EXPIRED": "This sign-in expired. Start it again.",
            "CONSENT_REQUIRED": "Confirm before connecting.",
            "LAUNCH_FEATURE_UNAVAILABLE": "MCP servers are not available yet.",
            "CHANGED": "Something changed. Try again."
        ]
        if let key = keys[code] { return AuthCopy.text(key, language: AuthCopy.language) }
        return NodeErrorCopy.message(NodeFailure(status: status, code: code), language: AuthCopy.language)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(t("Remote MCP servers")).font(.system(size: 13, weight: .semibold))
                Spacer()
                Text("\(model.mcpServers.count) / \(model.mcpServerLimit)").font(.system(size: 11)).foregroundStyle(.secondary)
            }
            Text(t("Main AI can call these servers' tools. Tools marked read-only run directly; any tool that can change things asks you on your device first."))
                .font(.system(size: 12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !model.mcpReleased {
                Text(t("MCP servers are not available yet.")).font(.system(size: 12)).foregroundStyle(.secondary)
            }
            ForEach(model.mcpServers, id: \.["id"].text) { server in serverRow(server) }
            if model.mcpReleased && model.mcpServers.count < model.mcpServerLimit {
                if adding { form } else {
                    presets
                    Button { adding = true; notice = nil } label: {
                        Label(t("Add a server by address"), systemImage: "plus")
                    }.accessibilityIdentifier("mcp.add")
                }
            }
            if let notice { Text(notice).font(.footnote).foregroundStyle(.secondary).accessibilityIdentifier("mcp.notice") }
        }
        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(0.13), lineWidth: 0.75))
        .guduuDialog(t("Remove this server?"), isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
                     titleVisibility: .visible) {
            Button(t("Remove"), role: .destructive) {
                if let id = removing?["id"].text { run("mcp_remove", ["server": .string(id)], tag: id) }
            }
        } message: { Text(t("Main AI will stop seeing it, and its saved key is deleted.")) }
    }

    private var presets: some View {
        let saved = Set(model.mcpServers.map { $0["endpoint"].text })
        let open = MCPPreset.all.filter { !saved.contains($0.endpoint) }
        return Group {
            if !open.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(t("Quick add")).font(.system(size: 11)).foregroundStyle(.secondary)
                    ForEach(open) { preset in
                        HStack(spacing: 10) {
                            Image(systemName: preset.symbol).frame(width: 22)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(preset.name).font(.system(size: 13))
                                Text(t(preset.detail)).font(.system(size: 11)).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button(t("Add")) {
                                label = preset.name; endpoint = preset.endpoint; key = ""; adding = true; notice = nil
                            }.buttonStyle(ConnectorActionStyle(connected: false)).disabled(busy != nil)
                                .accessibilityIdentifier("mcp.preset." + preset.id)
                        }
                    }
                }
            }
        }
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 8) {
            TextField(t("Name (optional)"), text: $label).textInputAutocapitalization(.never)
            TextField("https://", text: $endpoint).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                .accessibilityIdentifier("mcp.endpoint")
            SecureField(t("Key (optional)"), text: $key).textInputAutocapitalization(.never).autocorrectionDisabled()
            Text(t("GuDuu will connect to this address and list its tools. Only the connection request and the tool-list request are sent — never your chats or files. The key is stored encrypted on your server."))
                .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Text(t("No key? If the server asks you to sign in, GuDuu opens its sign-in page. Your password goes only to that server; GuDuu keeps the sign-in encrypted on your server."))
                .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(t("Cancel")) { adding = false; label = ""; endpoint = ""; key = "" }.disabled(busy != nil)
                Spacer()
                if busy == "add" { ProgressView().controlSize(.small) }
                Button {
                    run("mcp_add", ["label": .string(label.trimmingCharacters(in: .whitespaces)),
                                    "endpoint": .string(endpoint.trimmingCharacters(in: .whitespaces)),
                                    "key": .string(key), "consent": .bool(true)], tag: "add")
                } label: {
                    Text(t("Connect and list tools")).font(.system(size: 12, weight: .medium)).lineLimit(1).fixedSize()
                        .padding(.horizontal, 16).frame(height: 34)
                        .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
                }.buttonStyle(.plain)
                    .disabled(busy != nil || endpoint.trimmingCharacters(in: .whitespaces).isEmpty)
                    .opacity(busy != nil || endpoint.trimmingCharacters(in: .whitespaces).isEmpty ? 0.4 : 1)
                    .accessibilityIdentifier("mcp.connect")
            }
        }.font(.system(size: 13)).textFieldStyle(.roundedBorder)
    }

    private func serverRow(_ server: NodeJSON) -> some View {
        let id = server["id"].text
        let connected = server["state"].text == "connected"
        let tools = server["tools"].items
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Image(systemName: "point.3.connected.trianglepath.dotted").frame(width: 22)
                VStack(alignment: .leading, spacing: 2) {
                    Text(server["label"].text).font(.system(size: 13))
                    Text(server["endpoint"].text).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 6)
                if busy == id { ProgressView().controlSize(.small) }
                if server["auth"].text == "oauth" {
                    Text(t("Signed in")).font(.system(size: 10)).padding(.horizontal, 6).padding(.vertical, 2)
                        .foregroundStyle(.secondary).background(TerminalTheme.ink.opacity(0.06), in: Capsule())
                }
                Text(connected ? t("Connected") : t("Not reachable"))
                    .font(.system(size: 11)).foregroundStyle(connected ? TerminalTheme.accent : .secondary)
            }
            if !connected, let code = server["error"].text.nonempty {
                Text(Self.message(code, status: 0)).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            HStack(spacing: 14) {
                Button {
                    if expanded.contains(id) { expanded.remove(id) } else { expanded.insert(id) }
                } label: {
                    Label(String(format: t("%lld tools"), tools.count), systemImage: expanded.contains(id) ? "chevron.down" : "chevron.right")
                }.disabled(tools.isEmpty)
                Spacer()
                Button(t("Test")) { run("mcp_test", ["server": .string(id)], tag: id) }.disabled(busy != nil || !model.mcpReleased)
                Button(t("Remove"), role: .destructive) { removing = server }.disabled(busy != nil || !model.mcpReleased)
            }.font(.system(size: 12))
            if expanded.contains(id) {
                ForEach(tools, id: \.["name"].text) { tool in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(tool["title"].text.nonempty ?? tool["name"].text).font(.system(size: 12))
                            if let detail = tool["description"].text.nonempty {
                                Text(detail).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(2)
                            }
                        }
                        Spacer(minLength: 6)
                        Text(tool["read_only"].flag ? t("Read-only") : t("Can change things"))
                            .font(.system(size: 10)).padding(.horizontal, 6).padding(.vertical, 2)
                            .foregroundStyle(tool["read_only"].flag ? TerminalTheme.accent : Color.orange)
                            .background((tool["read_only"].flag ? TerminalTheme.accent : Color.orange).opacity(0.12), in: Capsule())
                    }.padding(.leading, 32)
                }
            }
        }.padding(.vertical, 6)
    }

    private func run(_ action: String, _ fields: [String: NodeJSON], tag: String) {
        guard busy == nil else { return }
        busy = tag; notice = nil
        Task {
            var (code, failure) = await model.mcpActionResult(action, fields)
            var signedIn = false
            // A server that refuses a keyless add with 401 usually signs in with OAuth: open its sign-in page.
            if action == "mcp_add", code == "MCP_AUTH_REQUIRED", fields["key"]?.text.isEmpty != false {
                notice = t("This server asks you to sign in. Opening its sign-in page…")
                failure = await model.mcpSignIn(label: fields["label"]?.text ?? "", endpoint: fields["endpoint"]?.text ?? "")
                code = nil; signedIn = failure == nil
            }
            busy = nil; removing = nil
            if let failure { notice = failure; return }
            if action == "mcp_add" { adding = false; label = ""; endpoint = ""; key = "" }
            if action == "mcp_add" {
                notice = signedIn ? t("Signed in and connected. Main AI can now see this server's tools.")
                                  : t("Connected. Main AI can now see this server's tools.")
            }
        }
    }
}

#if DEBUG
/// Settings > MCP with fixture servers, offline. Every request goes to the fixture protocol.
struct MCPServersPreview: View {
    @State private var model: HomeModel
    init() {
        let api = HomeAPI(protocolClasses: [SocialPreviewProtocol.self], credentials: {
            AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@me:test", deviceID: "MCP-PREVIEW", accessToken: "fixture-access", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        }, stillCurrent: { $0 == "@me:test" })
        let model = HomeModel(userID: "@me:test", deviceID: "MCP-PREVIEW", api: api, store: CredentialStore(service: "co.guduu.mcp-preview." + UUID().uuidString))
        func tool(_ name: String, _ detail: String, _ readOnly: Bool) -> NodeJSON {
            .object(["name": .string(name), "title": .string(""), "description": .string(detail), "read_only": .bool(readOnly)])
        }
        model.ai = .object([
            "capability_catalog": .object(["items": .array([.object(["id": .string("mcp.servers")])])]),
            "mcp": .object(["server_limit": .number(10), "servers": .array([
                .object(["id": .string("a1"), "label": .string("Linear"), "endpoint": .string("https://mcp.linear.app/mcp"),
                         "has_key": .bool(true), "auth": .string("oauth"), "state": .string("connected"), "error": .string(""),
                         "tools": .array([tool("list_issues", "List issues in a team", true), tool("create_issue", "Create a new issue", false),
                                          tool("search_documents", "Search workspace documents", true)])]),
                .object(["id": .string("b2"), "label": .string("Example"), "endpoint": .string("https://mcp.example.org/mcp"),
                         "has_key": .bool(false), "state": .string("failed"), "error": .string("MCP_AUTH_REQUIRED"), "tools": .array([])])
            ])])
        ])
        _model = State(initialValue: model)
    }
    var body: some View {
        ScrollView { MCPServersView(model: model, language: AuthCopy.language).padding(20).frame(maxWidth: 640) }
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
    }
}
#endif
