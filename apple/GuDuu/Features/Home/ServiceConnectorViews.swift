// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct SharedConnectorAccess {
    let service: NodeJSON
    var connected: Bool { service["status"].text == "connected" }
    var feedReadable: Bool {
        connected && service["supported"].flag && service["feed_reader_ready"].flag &&
        service["capabilities"].items.contains(.string("feed.read"))
    }
    var summary: String {
        if feedReadable { return AuthCopy.interface("Connected · Available to Feed", language: AuthCopy.language) }
        if connected { return AuthCopy.interface("Connected · Feed reading is not available yet", language: AuthCopy.language) }
        if service["status"].text == "reauth" { return AuthCopy.interface("Authorization expired · Authorize again in Connectors", language: AuthCopy.language) }
        return AuthCopy.interface("Not connected", language: AuthCopy.language)
    }
}

struct ConnectorActionStyle: ButtonStyle {
    let connected: Bool
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 11, weight: .medium))
            .frame(width: 72, height: 32)
            .foregroundStyle(connected ? TerminalTheme.ink : TerminalTheme.buttonInk)
            .background(connected ? TerminalTheme.ink.opacity(0.09) : TerminalTheme.button, in: Capsule())
            .opacity(isEnabled ? (configuration.isPressed ? 0.7 : 1) : 0.4)
    }
}

struct SlackConnectorView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var embedded = false
    let model: HomeModel
    @State private var disconnecting = false
    @State private var connecting = false
    @State private var browsing = false
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: "person.crop.circle").font(.system(size: 17)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text("Slack").font(.system(size: 13))
                        FeatureHelp(text: AuthCopy.interface("Reads the public channels you have joined and their recent messages. Direct messages, private channels and sending messages are not available yet. Credentials are stored encrypted on GuDuu servers and you can disconnect at any time.", language: language), title: AuthCopy.interface("Slack connection", language: language))
                    }
                }
                HStack {
                    if model.slackConnection["readable"].flag {
                        Button { browsing = true } label: {
                            Text(model.slackConnection["workspace"].text).font(.system(size: 11)).lineLimit(1).truncationMode(.middle)
                        }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("View Slack channels", language: language))
                    }
                }.frame(maxWidth: .infinity, alignment: .center)
                if model.slackConnection["readable"].flag {
                    Button(AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language), role: .destructive) { disconnecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: true)).disabled(model.slackBusy)
                        .accessibilityLabel(AuthCopy.interface("Disconnect Slack", language: language))
                } else {
                    Button(model.slackBusy ? AuthCopy.interface("ServiceConnectorViews.Connecting…", language: language) : AuthCopy.interface("Connect", language: language)) { connecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: false))
                        .disabled(model.slackBusy || !model.slackConnection["configured"].flag)
                        .accessibilityLabel(AuthCopy.interface("Connect Slack", language: language)).accessibilityIdentifier("connectors.slack.connect")
                }
            }
            if let error = model.slackError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .sheet(isPresented: $browsing) { SlackChannels(model: model) }
            .guduuDialog(AuthCopy.interface("Connect Slack", language: language), isPresented: $connecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("Agree and open Slack", language: language)) { Task { await model.connectSlack() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("You will authorize your own account on Slack. GuDuu asks for read-only access to the public channel list and messages. Credentials are stored encrypted on the server, and all features share this connection.", language: language)) }
            .guduuDialog(AuthCopy.interface("Disconnect Slack?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.disconnectSlack() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("Main AI and Feed will both stop using this Slack connection.", language: language)) }
    }
}

struct SlackChannels: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @State private var items: [NodeJSON] = []
    @State private var channel = ""
    @State private var title = "Slack"
    @State private var cursor = ""
    @State private var busy = false
    @State private var failed = false
    @State private var partial = false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if busy { TerminalLoading(AuthCopy.interface("Loading…", language: language)) }
                    if failed { Text(AuthCopy.interface("Could not load. Try again in about a minute. Only public channels you have joined are supported.", language: language)).foregroundStyle(TerminalTheme.error) }
                    if !busy && !failed && items.isEmpty { Text(AuthCopy.interface("Nothing to show yet.", language: language)) }
                    ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                        if channel.isEmpty {
                            Button { Task { await load(item["id"].text) } } label: {
                                HStack { Image(systemName: "number"); Text(item["title"].text); Spacer(); Image(systemName: "chevron.right") }
                            }.buttonStyle(.plain).disabled(busy)
                        } else {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(item["user"].text).font(.caption).foregroundStyle(.secondary)
                                Text(item["text"].text).textSelection(.enabled)
                            }
                            Divider()
                        }
                    }
                    if !cursor.isEmpty { Button(AuthCopy.interface("Load more", language: language)) { Task { await load("", more: true) } }.disabled(busy) }
                    if partial && !channel.isEmpty { Text(AuthCopy.interface("Only the latest 15 messages are shown. Older messages and threads are not available yet.", language: language)).font(.caption).foregroundStyle(.secondary) }
                }.padding(24)
            }.background(TerminalTheme.background)
                .guduuSheetBar(title) { Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)) } trailing: {
                    Button(channel.isEmpty ? AuthCopy.interface("Refresh", language: language) : AuthCopy.interface("Channel list", language: language)) { Task { await load("") } }.buttonStyle(GuDuuBarButtonStyle(role: .plain)).disabled(busy)
                }.task { await load("") }
                .onChange(of: model.slackConnection["readable"].flag) { _, readable in if !readable { items = []; dismiss() } }
        }
    }
    private func load(_ target: String, more: Bool = false) async {
        guard !busy else { return }; busy = true; failed = false
        defer { busy = false }
        do {
            let result = try await model.readSlack(target, cursor: more ? cursor : "")
            items = more ? items + result["items"].items : result["items"].items
            channel = target; cursor = result["cursor"].text; partial = result["partial"].flag
            title = target.isEmpty ? "Slack" : "#" + result["title"].text
        } catch { failed = true }
    }
}

struct DropboxConnectorView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var embedded = false
    let model: HomeModel
    @State private var disconnecting = false
    @State private var connecting = false
    @State private var browsing = false
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: "person.crop.circle").font(.system(size: 17)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text("Dropbox").font(.system(size: 13))
                        FeatureHelp(text: AuthCopy.interface("Reads the file list in your own Dropbox. It does not currently edit, delete or preview file contents. Credentials are stored encrypted on GuDuu servers and you can disconnect at any time.", language: language), title: AuthCopy.interface("Dropbox connection", language: language))
                    }
                }
                HStack {
                    if model.dropboxConnection["readable"].flag {
                        Button { browsing = true } label: {
                            Text(model.dropboxConnection["workspace"].text).font(.system(size: 11)).lineLimit(1).truncationMode(.middle)
                        }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("View Dropbox files", language: language))
                    }
                }.frame(maxWidth: .infinity, alignment: .center)
                if model.dropboxConnection["readable"].flag {
                    Button(AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language), role: .destructive) { disconnecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: true)).disabled(model.dropboxBusy)
                        .accessibilityLabel(AuthCopy.interface("Disconnect Dropbox", language: language))
                } else {
                    Button(model.dropboxBusy ? AuthCopy.interface("ServiceConnectorViews.Connecting…", language: language) : AuthCopy.interface("Connect", language: language)) { connecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: false))
                        .disabled(model.dropboxBusy || !model.dropboxConnection["configured"].flag)
                        .accessibilityLabel(AuthCopy.interface("Connect Dropbox", language: language)).accessibilityIdentifier("connectors.dropbox.connect")
                }
            }
            if let error = model.dropboxError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .sheet(isPresented: $browsing) { DropboxFiles(model: model) }
            .guduuDialog(AuthCopy.interface("Connect Dropbox", language: language), isPresented: $connecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("Agree and open Dropbox", language: language)) { Task { await model.connectDropbox() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("You will authorize your own account on Dropbox. GuDuu asks for basic account details and read-only file access. Credentials are stored encrypted on the server, and all features share this connection.", language: language)) }
            .guduuDialog(AuthCopy.interface("Disconnect Dropbox?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.disconnectDropbox() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("Main AI and Feed will both stop using this Dropbox connection.", language: language)) }
    }
}

struct DropboxFiles: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @State private var items: [NodeJSON] = []
    @State private var path = ""
    @State private var cursor = ""
    @State private var busy = false
    @State private var failed = false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if busy { TerminalLoading(AuthCopy.interface("Loading…", language: language)) }
                    if failed { Text(AuthCopy.interface("Could not load the file list. Try again later.", language: language)).foregroundStyle(TerminalTheme.error) }
                    if !busy && !failed && items.isEmpty { Text(AuthCopy.interface("This folder has no files.", language: language)) }
                    ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                        Button { Task { await load(item["path"].text) } } label: {
                            HStack { Image(systemName: item["folder"].flag ? "folder" : "doc"); Text(item["title"].text); Spacer(); if item["folder"].flag { Image(systemName: "chevron.right") } else { Text(AuthCopy.interface("Preview not available yet", language: language)).font(.caption).foregroundStyle(.secondary) } }
                        }.buttonStyle(.plain).disabled(busy || !item["folder"].flag)
                    }
                    if !cursor.isEmpty { Button(AuthCopy.interface("Load more", language: language)) { Task { await load(path, more: true) } }.disabled(busy) }
                }.padding(24)
            }.background(TerminalTheme.background)
                .guduuSheetBar(path.isEmpty ? "Dropbox" : String(path.split(separator: "/").last ?? "Dropbox")) { Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)) } trailing: {
                    Button(AuthCopy.interface("Root folder", language: language)) { Task { await load("") } }.buttonStyle(GuDuuBarButtonStyle(role: .plain)).disabled(busy)
                }.task { await load("") }
                .onChange(of: model.dropboxConnection["readable"].flag) { _, readable in if !readable { items = []; dismiss() } }
        }
    }
    private func load(_ target: String, more: Bool = false) async {
        guard !busy else { return }; busy = true; failed = false
        defer { busy = false }
        do {
            let result = try await model.readDropboxFolder(target, cursor: more ? cursor : "")
            items = more ? items + result["items"].items : result["items"].items
            path = target; cursor = result["cursor"].text
        } catch { failed = true }
    }
}

struct NotionConnectorView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var embedded = false
    let model: HomeModel
    @State private var disconnecting = false
    @State private var connecting = false
    @State private var switchingAccount = false
    @State private var browsing = false
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: "person.crop.circle").font(.system(size: 17)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text("Notion").font(.system(size: 13))
                        FeatureHelp(text: AuthCopy.interface("Reads the pages you authorize in Notion for Main AI to use. It does not add or change content. Credentials are stored encrypted on GuDuu servers and you can disconnect at any time.", language: language), title: AuthCopy.interface("Notion connection", language: language))
                    }
                }
                HStack {
                    if model.notionConnection["readable"].flag {
                        Button { browsing = true } label: {
                            Text(model.notionConnection["workspace"].text).font(.system(size: 11)).lineLimit(1).truncationMode(.middle)
                        }.buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("View authorized Notion pages", language: language))
                    }
                }.frame(maxWidth: .infinity, alignment: .center)
                if model.notionConnection["readable"].flag {
                    Button(AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language), role: .destructive) { disconnecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: true)).disabled(model.notionBusy)
                        .accessibilityLabel(AuthCopy.interface("Disconnect Notion", language: language))
                } else {
                    Button(model.notionBusy ? AuthCopy.interface("ServiceConnectorViews.Connecting…", language: language) : AuthCopy.interface("Connect", language: language)) { connecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: false))
                        .disabled(model.notionBusy || !model.notionConnection["configured"].flag)
                        .accessibilityLabel(AuthCopy.interface("Connect Notion", language: language)).accessibilityIdentifier("connectors.notion.connect")
                }
            }
            Button { switchingAccount = true } label: {
                Label(AuthCopy.interface("Switch Notion account", language: language), systemImage: "person.2")
            }
            .buttonStyle(.bordered)
            .disabled(model.notionBusy || !model.notionConnection["configured"].flag)
            .accessibilityIdentifier("connectors.notion.switchAccount")
            .guduuDialog(AuthCopy.interface("Switch Notion account?", language: language), isPresented: $switchingAccount, titleVisibility: .visible) {
                Button(AuthCopy.interface("Continue to choose an account", language: language)) { Task { await model.connectNotion(switchAccount: true) } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) {}
            } message: {
                Text(AuthCopy.interface("A separate sign-in window opens so you can choose an account and the pages to authorize. If you are connected now, that connection is removed first; if you cancel partway, you need to connect again.", language: language))
            }
            if let error = model.notionError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .sheet(isPresented: $browsing) { NotionAuthorizedPages(model: model) }
            .guduuDialog(AuthCopy.interface("Connect Notion", language: language), isPresented: $connecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("Agree and open Notion", language: language)) { Task { await model.connectNotion() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("You will choose what to authorize on Notion. GuDuu reads only the authorized pages. Credentials are stored encrypted on the server, and all features share this connection.", language: language)) }
            .guduuDialog(AuthCopy.interface("Disconnect Notion?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.disconnectNotion() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("Main AI and Feed will both stop using this Notion connection.", language: language)) }
    }
}

struct NotionAuthorizedPages: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @State private var result: NodeJSON = .null
    @State private var selectedTitle: String?
    @State private var busy = false
    @State private var failed = false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if busy { TerminalLoading(AuthCopy.interface("Loading…", language: language)) }
                    if failed { Text(AuthCopy.interface("Could not load. Check the connection and page authorization, then try again.", language: language)).foregroundStyle(TerminalTheme.error) }
                    if !busy && !failed && result["items"].items.isEmpty { Text(AuthCopy.interface("There is nothing to read.", language: language)) }
                    ForEach(Array(result["items"].items.enumerated()), id: \.offset) { _, item in
                        if selectedTitle == nil {
                            Button { Task { await load(item["id"].text, title: item["title"].text) } } label: {
                                HStack { Image(systemName: "doc.text"); Text(item["title"].text.isEmpty ? AuthCopy.interface("Untitled page", language: language) : item["title"].text); Spacer(); Image(systemName: "chevron.right") }
                            }.buttonStyle(.plain).disabled(busy)
                        } else if !item["text"].text.isEmpty {
                            Text(item["text"].text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    if result["partial"].flag { Text(AuthCopy.interface("Showing partial content. Nested content and further results are not expanded.", language: language)).font(.footnote).foregroundStyle(.secondary) }
                }.padding(24)
            }.background(TerminalTheme.background)
                .guduuSheetBar(selectedTitle ?? AuthCopy.interface("Authorized Notion pages", language: language)) { Button(AuthCopy.interface("Close", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel)) } trailing: {
                    Button(AuthCopy.interface("Page list", language: language)) { Task { await load() } }.buttonStyle(GuDuuBarButtonStyle(role: .plain)).disabled(busy)
                }
                .task { await load() }
                .onChange(of: model.notionConnection["readable"].flag) { _, readable in if !readable { result = .null; dismiss() } }
        }
    }
    private func load(_ id: String? = nil, title: String? = nil) async {
        guard !busy else { return }; busy = true; failed = false; result = .null; selectedTitle = title
        defer { busy = false }
        do { result = try await model.readNotionPage(id) } catch { failed = true }
    }
}

/// Which Google permission this node may request, and whether one is in use.
struct GoogleConnectorAccess: Equatable {
    /// Nil when this release offers no Google permission from the settings row.
    let startAction: String?
    let linked: Bool
    let email: String
    var gmailOnly: Bool { startAction == "google_gmail_start" }

    init(_ connection: NodeJSON) {
        let connected = connection["status"].text == "connected"
        guard case .array(let offered) = connection["start_actions"] else {
            // Nodes without the list only offered YouTube here.
            startAction = connection["configured"].flag ? "google_start" : nil
            linked = connection["youtube_readable"].flag
            email = linked ? connection["email"].text : ""
            return
        }
        let names = offered.map(\.text)
        startAction = ["google_start", "google_gmail_start"].first(where: names.contains)
        // An older permission this release does not use can still be disconnected.
        linked = startAction == "google_start" ? connection["youtube_readable"].flag : connected
        email = linked ? connection["email"].text : ""
    }

    /// The service the row connects is readable, so no further authorization is needed.
    func ready(_ connection: NodeJSON) -> Bool {
        linked && (!gmailOnly || connection["gmail_readable"].flag)
    }
}

struct GoogleConnectorView: View {
    var embedded = false
    let model: HomeModel
    @State private var disconnecting = false
    @State private var connecting = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var access: GoogleConnectorAccess { GoogleConnectorAccess(model.googleConnection) }
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    private var youTubeHelp: String { AuthCopy.interface("Connect your Google account once and Main AI and Feed share it. This asks only for read-only YouTube access, to read your subscribed channels and recent videos. It does not read Gmail, Drive or Calendar, or change your subscriptions. Authorization data is stored encrypted on GuDuu servers. GuDuu stops reading when you disconnect; you can also revoke access in your Google Account security settings.", language: language) }
    var body: some View {
        let access = access
        let gmail = access.gmailOnly
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: gmail ? "envelope" : "person.crop.circle").font(.system(size: 17)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(gmail ? "Gmail" : "Google").font(.system(size: 13))
                        FeatureHelp(text: gmail ? t("connector.gmail.help") : youTubeHelp, title: gmail ? "Gmail" : AuthCopy.interface("Google connection", language: language))
                    }
                }
                HStack {
                    if !access.email.isEmpty {
                        Text(access.email).font(.system(size: 11)).foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.middle)
                    }
                }.frame(maxWidth: .infinity, alignment: .center)
                if access.linked {
                    Button(gmail ? t("Disconnect") : AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language), role: .destructive) { disconnecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: true)).disabled(model.googleBusy)
                        .accessibilityLabel(gmail ? t("Disconnect") + " Gmail" : AuthCopy.interface("Disconnect Google", language: language))
                        .accessibilityIdentifier("connectors.google.disconnect")
                }
                if !access.ready(model.googleConnection) {
                    Button(gmail ? t(model.googleBusy ? "Connecting…" : "Connect") : (model.googleBusy ? AuthCopy.interface("ServiceConnectorViews.Connecting…", language: language) : AuthCopy.interface("Connect", language: language))) { connecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: false))
                        .disabled(model.googleBusy || access.startAction == nil)
                        .accessibilityLabel(gmail ? t("connector.gmail.title") : AuthCopy.interface("Connect Google", language: language)).accessibilityIdentifier("connectors.google.connect")
                }
            }
            if let error = model.googleError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .guduuDialog(gmail ? t("connector.gmail.title") : AuthCopy.interface("Connect Google", language: language), isPresented: $connecting, titleVisibility: .visible) {
                if let action = access.startAction {
                    Button(gmail ? t("connector.google.continue") : AuthCopy.interface("Agree and open Google", language: language)) { Task { await model.connectGoogle(action: action) } }
                }
                Button(gmail ? t("Cancel") : AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: {
                Text(gmail ? t("connector.gmail.help") : AuthCopy.interface("After you grant read-only YouTube access, Main AI and Feed share your subscriptions and recent videos. Credentials are stored encrypted on GuDuu servers for later reads, and you can disconnect at any time. Gmail, Drive and Calendar are not part of this authorization.", language: language))
            }
            .guduuDialog(gmail ? t("connector.gmail.disconnectTitle") : AuthCopy.interface("Disconnect Google?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(gmail ? t("Disconnect") : AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.disconnectGoogle() } }
                Button(gmail ? t("Cancel") : AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(gmail ? t("connector.gmail.disconnectMessage") : AuthCopy.interface("Main AI and Feed will both stop using this Google connection.", language: language)) }
    }
}

struct XConnectorView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var embedded = false
    let model: HomeModel
    @State private var connecting = false
    @State private var disconnecting = false
    @State private var readingRequested = false
    private var package: NodeJSON { model.xConnection["package"] }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: "person.2").font(.system(size: 17)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(AuthCopy.interface("X · Accounts you follow", language: language)).font(.system(size: 13))
                        FeatureHelp(text: AuthCopy.interface("You can connect your own X account for free without buying anything first. An active GuDuu membership and the X add-on are needed only to read your personal timeline. You can read up to 600 posts per monthly billing period and 30 per UTC day; Feed and Main AI share this allowance and connection. Reading cached posts does not use the allowance again. Only read access is requested and credentials are stored encrypted. You can disconnect at any time or revoke access in X settings. Public X posts do not need this add-on.", language: language), title: AuthCopy.interface("X connection", language: language))
                    }
                }
                HStack {
                    if model.xConnection["timeline_readable"].flag {
                        Text("@" + model.xConnection["username"].text).font(.system(size: 11)).foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.middle)
                    }
                }.frame(maxWidth: .infinity, alignment: .center)
                if model.xConnection["timeline_readable"].flag {
                    Button(AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language), role: .destructive) { disconnecting = true }
                        .buttonStyle(ConnectorActionStyle(connected: true)).disabled(model.xBusy).accessibilityLabel(AuthCopy.interface("Disconnect X", language: language))
                } else {
                    Button(model.xBusy ? AuthCopy.interface("Cancel", language: language) : AuthCopy.interface("Connect", language: language)) {
                        if model.xBusy { model.cancelXConnection() } else { connecting = true }
                    }
                        .buttonStyle(ConnectorActionStyle(connected: false))
                        .disabled(!model.xBusy && !model.xConnection["configured"].flag)
                        .accessibilityLabel(AuthCopy.interface("Connect X", language: language)).accessibilityIdentifier("connectors.x.connect")
                }
            }
            if package["status"].text == "active" {
                Text(AuthCopy.format("This period %1$@ / 600 posts · Today %2$@ / 30 posts", language: language, String(Int(package["month_used"].number)), String(Int(package["day_used"].number)))).font(.footnote)
                if package["held"].number > 0 { Text(AuthCopy.interface("Some reads are still being verified. New reads are paused to avoid duplicate charges.", language: language)).font(.footnote).foregroundStyle(.secondary) }
            }
            if model.xConnection["timeline_readable"].flag {
                Button(AuthCopy.interface("Read my X feed", language: language)) {
                    readingRequested = true
                    if package["member_active"].flag && package["status"].text == "active" { Task { await model.enableXFeedReading() } }
                }.buttonStyle(.borderedProminent).tint(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk).disabled(model.xBusy)
                if readingRequested && !package["member_active"].flag { Text(AuthCopy.interface("Reading your personal feed needs an active GuDuu membership plus the separate X add-on. Your account authorization is kept.", language: language)).font(.footnote) }
            }
            if readingRequested && model.xConnection["timeline_readable"].flag && model.appleSubscriptions.xAvailable, let offer = model.appleSubscriptions.xOffer {
                Text(AuthCopy.interface("600 posts per billing period · Up to 30 a day · Active membership required", language: language)).font(.footnote)
                Button(AuthCopy.format("Subscribe to the X add-on · %1$@ / month", language: language, offer.product.displayPrice)) {
                    Task { await model.appleSubscriptions.purchase(offer); await model.refreshXConnection(); await model.enableXFeedReading() }
                }.disabled(model.appleSubscriptions.busy)
                Text(AuthCopy.interface("ServiceConnectorViews.Renews monthly. Cancel in Apple subscription settings.", language: language)).font(.caption).foregroundStyle(.secondary)
            }
            if readingRequested || package["status"].text == "active" { Button(AuthCopy.interface("Restore purchases", language: language)) { Task { await model.appleSubscriptions.restore(); await model.refreshXConnection() } }
                .disabled(model.appleSubscriptions.busy || !model.appleSubscriptions.available) }
            if let error = model.xError { Text(error).font(.footnote).foregroundStyle(TerminalTheme.error) }
            if model.appleSubscriptions.notice == "sync_pending" { Text(AuthCopy.interface("Your purchase is being verified. Do not purchase again.", language: language)).font(.footnote) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .guduuDialog(AuthCopy.interface("Connect X", language: language), isPresented: $connecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("Agree and open X", language: language)) { Task { await model.connectX() } }
                Button(AuthCopy.interface("Cancel", language: language), role: .cancel) { }
            } message: { Text(AuthCopy.interface("Connect your own X account for Main AI and Feed to share. Credentials are stored encrypted; GuDuu does not post or read direct messages. This step only authorizes the account and does not buy a subscription. Membership and the X add-on are checked when you read your personal feed.", language: language)) }
            .guduuDialog(AuthCopy.interface("Disconnect X?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.disconnectX() } }
            } message: { Text(AuthCopy.interface("Feed and Main AI will both stop reading. Disconnecting does not cancel your Apple subscription; manage renewal in Apple subscription settings.", language: language)) }
    }
}

struct GitHubConnectorView: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var embedded = false
    let model: HomeModel
    @Environment(\.openURL) private var openURL
    @State private var connecting = false
    @State private var disconnecting = false
    private var connected: Bool { model.githubConnector["status"].text == "connected" }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Image(systemName: "chevron.left.forwardslash.chevron.right").font(.system(size: 17)).frame(width: 22)
                Text("GitHub").font(.system(size: 13))
                FeatureHelp(text: AuthCopy.interface("Connect your own GitHub so Main AI can use the repositories you authorize. Get a code, confirm it on GitHub, then come back and check the result. The app asks for read and write access to code and PRs and read-only access to CI; review this and choose repositories on GitHub. Credentials are stored encrypted on the server, and write actions still need separate confirmation.", language: language), title: AuthCopy.interface("GitHub connection", language: language))
                Text(connected ? model.githubConnector["login"].text : "").font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).frame(maxWidth: .infinity)
                Button(connected ? AuthCopy.interface("ServiceConnectorViews.Disconnect", language: language) : AuthCopy.interface("Connect", language: language)) {
                    if connected { disconnecting = true } else { connecting = true }
                }.buttonStyle(ConnectorActionStyle(connected: connected))
                    .disabled(model.githubConnectorBusy || !model.githubConnector["configured"].flag)
                    .accessibilityIdentifier("connectors.github.connect")
            }
            if let code = model.githubConnector["pending"]["code"].text.nonempty {
                HStack {
                    Text(code).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                    Spacer()
                    Button(AuthCopy.interface("Authorize on GitHub", language: language)) { openURL(URL(string: "https://github.com/login/device")!) }
                    Button(AuthCopy.interface("ServiceConnectorViews.Check result", language: language)) { Task { await model.githubConnectorAction("github_check") } }.disabled(model.githubConnectorBusy)
                }
            }
            if let notice = model.githubConnectorError { Text(notice).font(.footnote).foregroundStyle(.secondary) }
        }.padding(.horizontal, embedded ? 0 : 14).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 52)
            .background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(embedded ? 0 : 0.13), lineWidth: 0.75))
            .guduuDialog(AuthCopy.interface("Connect GitHub", language: language), isPresented: $connecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("Get a code", language: language)) { Task { await model.githubConnectorAction("github_start") } }
            } message: { Text(AuthCopy.interface("You choose the account and repositories on GitHub. The app asks for read and write access to code and PRs and read-only access to CI; review this before you authorize. Main AI shares this connection, credentials are stored encrypted, and writes still need separate confirmation.", language: language)) }
            .guduuDialog(AuthCopy.interface("Disconnect GitHub?", language: language), isPresented: $disconnecting, titleVisibility: .visible) {
                Button(AuthCopy.interface("ServiceConnectorViews.Disconnect.2", language: language), role: .destructive) { Task { await model.githubConnectorAction("github_disconnect") } }
            }
    }
}
