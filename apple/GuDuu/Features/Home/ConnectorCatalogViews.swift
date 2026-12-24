// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import CryptoKit

struct LiveConnectorCatalogView: View {
    let model: HomeModel?
    let language: String
    @State private var query = ""
    @State private var expanded: String?
    @State private var editingID: String?
    @State private var fieldValues: [String: String] = [:]
    @State private var disconnecting: (id: String, name: String)?
    /// Credentials awaiting explicit confirmation; cleared when the dialog closes.
    @State private var pendingSave: (id: String, config: [String: String], secret: [String: String])?

    private var subtle: Color { TerminalTheme.ink.opacity(0.54) }
    private var border: Color { TerminalTheme.ink.opacity(0.13) }

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }

    private func categoryTitle(_ id: String, fallback: String) -> String {
        switch id {
        case "files": return AuthCopy.interface("Files & cloud storage", language: language)
        case "knowledge": return AuthCopy.interface("Documents & knowledge", language: language)
        case "development": return AuthCopy.interface("Development & code", language: language)
        case "projects": return AuthCopy.interface("Projects & tasks", language: language)
        case "messages": return AuthCopy.interface("Messages & teams", language: language)
        case "mail": return AuthCopy.interface("Email", language: language)
        case "calendar": return AuthCopy.interface("Calendar & meetings", language: language)
        case "custom": return AuthCopy.interface("Custom & open protocols", language: language)
        default: return fallback
        }
    }

    private func statusText(_ status: String) -> String {
        switch status {
        case "connected": return AuthCopy.interface("Connected", language: language)
        case "available": return AuthCopy.interface("Ready", language: language)
        default: return AuthCopy.interface("Planned", language: language)
        }
    }

    var body: some View {
        let categories = model?.connectorsCatalog["categories"].items ?? []
        let total = Int(model?.connectorsCatalog["total_count"].number ?? 0)
        let connected = Int(model?.connectorsCatalog["connected_count"].number ?? 0)
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)

        VStack(alignment: .leading, spacing: 14) {
            if model?.connectorsCatalog["personal_catalog"].flag == true {
                EmptyView()
            } else if let model, !categories.isEmpty {
                HStack {
                    Text(AuthCopy.format("format.ConnectorCatalogViews.1", language: language, String(describing: connected), String(describing: total)))
                        .font(.system(size: 12.5, weight: .semibold, design: .monospaced))
                        .foregroundStyle(TerminalTheme.accent)
                    Spacer()
                    Button { Task { await model.loadConnectorsCatalog() } } label: {
                        TerminalControlIcon(symbol: "arrow.clockwise")
                    }
                }
                if let error = model.controlError { Text(HomeCopy.text(error, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
                if let notice = model.controlNotice { Text(HomeCopy.text(notice, language: language)).font(.footnote).foregroundStyle(TerminalTheme.accent) }

                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").font(.system(size: 13)).foregroundStyle(subtle)
                    TextField(AuthCopy.interface("Search services or categories", language: language), text: $query)
                        .font(.system(size: 14)).autocorrectionDisabled()
                }
                .padding(.horizontal, 12).padding(.vertical, 10)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(border, lineWidth: 0.75))

                let allEntries: [(catTitle: String, svc: NodeJSON)] = categories.flatMap { cat in
                    let catTitle = categoryTitle(cat["id"].text, fallback: cat["title"].text)
                    return cat["services"].items.compactMap { svc in
                        if q.isEmpty || catTitle.localizedCaseInsensitiveContains(q) || svc["name"].text.localizedCaseInsensitiveContains(q) {
                            return (catTitle, svc)
                        }
                        return nil
                    }
                }
                let liveEntries = allEntries.filter { $0.svc["supported"].flag }
                let plannedEntries = allEntries.filter { !$0.svc["supported"].flag }

                if !liveEntries.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(Array(liveEntries.enumerated()), id: \.offset) { _, entry in
                            serviceRow(model: model, svc: entry.svc)
                        }
                    }
                    .padding(14)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(border, lineWidth: 0.75))
                }

                if !plannedEntries.isEmpty {
                    GuDuuDisclosure(
                        AuthCopy.format("format.ConnectorCatalogViews.2", language: language, String(describing: plannedEntries.count)),
                        isExpanded: Binding(
                            get: { !q.isEmpty || expanded == "__planned__" },
                            set: { expanded = $0 ? "__planned__" : nil }
                        )
                    ) {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(Array(plannedEntries.enumerated()), id: \.offset) { _, entry in
                                HStack {
                                    Text(entry.svc["name"].text).font(.system(size: 13.5, weight: .medium))
                                    Spacer()
                                    Text(entry.catTitle).font(.system(size: 11)).foregroundStyle(subtle)
                                }
                                .padding(.vertical, 2)
                            }
                        }
                        .padding(.top, 8)
                    }
                    .font(.system(size: 13, weight: .semibold))
                    .padding(14)
                    .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(border, lineWidth: 0.75))
                }
            } else {
                Text(AuthCopy.interface("No available connector catalog. Grey services are not connected and cannot authorize or supply Feed content.", language: language))
                .font(.system(size: 13)).foregroundStyle(subtle)
            }
        }
        .task {
            if let model { await model.loadConnectorsCatalog() }
        }
        .actionConfirmation(.saveConnectorCredentials, language: language, item: $pendingSave, busy: model?.controlBusy ?? true) { save in
            guard let model else { return }
            Task {
                // Keep the editor and typed secrets when saving fails, so the user can correct them.
                guard await model.connectService(connectorID: save.id, config: save.config, secret: save.secret, verifyLive: false) else { return }
                editingID = nil
                fieldValues = [:]
            }
        }
    }

    @ViewBuilder
    private func serviceRow(model: HomeModel, svc: NodeJSON) -> some View {
        let sid = svc["id"].text
        let status = svc["status"].text
        let supported = svc["supported"].flag
        let editing = editingID == sid

        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(svc["name"].text).font(.system(size: 13.5, weight: .medium))
                    if let summary = svc["last_summary"].text.nonempty {
                        Text(summary).font(.system(size: 11.5)).foregroundStyle(subtle)
                    }
                }
                Spacer()
                Text(statusText(status))
                    .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                    .padding(.horizontal, 7).padding(.vertical, 2)
                    .background(status == "connected" ? TerminalTheme.accent.opacity(0.18) : TerminalTheme.ink.opacity(0.08), in: Capsule())
                    .foregroundStyle(status == "connected" ? TerminalTheme.accent : subtle)
                if supported && !editing {
                    Button {
                        var seed: [String: String] = [:]
                        for f in svc["fields"].items where !f["secret"].flag {
                            let k = f["key"].text
                            let existing = svc["public_config"][k].text
                            if !existing.isEmpty { seed[k] = existing }
                        }
                        fieldValues = seed
                        editingID = sid
                    } label: {
                        Text(status == "connected" ? AuthCopy.interface("ConnectorCatalogViews.Edit", language: language) : AuthCopy.interface("Connect", language: language))
                            .font(.system(size: 11.5, weight: .semibold))
                            .padding(.horizontal, 9).padding(.vertical, 4)
                            .background(TerminalTheme.button, in: Capsule())
                            .foregroundStyle(TerminalTheme.buttonInk)
                    }
                }
            }

            if status == "connected" && !editing {
                HStack(spacing: 8) {
                    Button { Task { await model.testConnector(connectorID: sid) } } label: {
                        Text(AuthCopy.interface("Test", language: language))
                            .font(.system(size: 11.5))
                            .padding(.horizontal, 9).padding(.vertical, 4)
                            .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
                    }
                    Button { disconnecting = (sid, svc["name"].text) } label: {
                        Text(AuthCopy.interface("ConnectorCatalogViews.Disconnect", language: language))
                            .font(.system(size: 11.5))
                            .padding(.horizontal, 9).padding(.vertical, 4)
                            .background(TerminalTheme.error.opacity(0.12), in: Capsule())
                            .foregroundStyle(TerminalTheme.error)
                    }
                }
                .disabled(model.controlBusy)
                .guduuDialog(AuthCopy.format("Disconnect %@? Main AI will no longer be able to use it.", language: language, disconnecting?.name ?? ""),
                                    isPresented: Binding(get: { disconnecting?.id == sid }, set: { if !$0 { disconnecting = nil } }),
                                    titleVisibility: .visible) {
                    Button(AuthCopy.interface("ConnectorCatalogViews.Disconnect", language: language), role: .destructive) {
                        disconnecting = nil
                        Task { await model.disconnectConnector(connectorID: sid) }
                    }
                }
            }

            if editing {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(svc["fields"].items.enumerated()), id: \.offset) { _, field in
                        let key = field["key"].text
                        let label = field["label"].text
                        let binding = Binding<String>(
                            get: { fieldValues[key] ?? "" },
                            set: { fieldValues[key] = $0 }
                        )
                        if field["secret"].flag {
                            SecureField(label, text: binding)
                                .font(.system(size: 13))
                                .padding(8)
                                .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 8))
                        } else {
                            TextField(label, text: binding)
                                .font(.system(size: 13))
                                .autocorrectionDisabled()
                                .textInputAutocapitalization(.never)
                                .padding(8)
                                .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                    HStack(spacing: 8) {
                        Button {
                            var cfg: [String: String] = [:]
                            var sec: [String: String] = [:]
                            for f in svc["fields"].items {
                                let k = f["key"].text
                                let v = (fieldValues[k] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                                if f["secret"].flag { if !v.isEmpty { sec[k] = v } }
                                else if !v.isEmpty { cfg[k] = v }
                            }
                            pendingSave = (sid, cfg, sec)
                        } label: {
                            Text(AuthCopy.interface("ConnectorCatalogViews.Save", language: language))
                                .font(.system(size: 12, weight: .semibold))
                                .padding(.horizontal, 12).padding(.vertical, 6)
                                .background(TerminalTheme.button, in: Capsule())
                                .foregroundStyle(TerminalTheme.buttonInk)
                        }
                        Button {
                            editingID = nil; fieldValues = [:]
                        } label: {
                            Text(AuthCopy.interface("Cancel", language: language))
                                .font(.system(size: 12))
                                .padding(.horizontal, 10).padding(.vertical, 6)
                                .background(TerminalTheme.ink.opacity(0.08), in: Capsule())
                        }
                    }
                    .disabled(model.controlBusy)
                }
                .padding(10)
                .background(TerminalTheme.ink.opacity(0.04), in: RoundedRectangle(cornerRadius: 8))
            }
        }
        .padding(.vertical, 4)
    }
}

// MARK: - In-Channel Authority & Watch Sheet (Any iOS Channel)
