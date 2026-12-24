// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit
import AVFoundation

enum HistoryCopy {
    static func text(_ key: String, language: String) -> String {
        let entries = AuthCopy.variantTable("HistoryCopy.entries", languages: ["zh-Hant", "en", "ja", "ko"])
        return entries[key]?[(["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1)] ?? key
    }
}

struct AIConversationHistory: View {
    let model: HomeModel
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var query = ""
    @State private var opening: String?
    @State private var failure: String?
    private var rows: [NodeJSON] {
        let value = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return model.subAIThreads.filter { value.isEmpty || $0["title"].text.localizedCaseInsensitiveContains(value) }
    }
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField(HistoryCopy.text("Search", language: language), text: $query)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .accessibilityIdentifier("history.search")
                }.padding(14).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .padding(.bottom, 16)
                if let failure { Text(HomeCopy.text(failure, language: language)).font(.footnote).foregroundStyle(TerminalTheme.error) }
                if rows.isEmpty {
                    Text(HistoryCopy.text(query.isEmpty ? "Empty" : "No matches", language: language))
                        .font(.system(size: TerminalTypography.readingSize(14))).foregroundStyle(.secondary).padding(.vertical, 24)
                }
                ForEach(rows, id: \.turnID) { thread in
                    let id = thread["id"].text
                    Button {
                        guard !GuDuuContextDispatcher.swallowsTap else { return }
                        opening = id; failure = nil
                        Task { @MainActor in
                            await model.openAI(id)
                            opening = nil
                            if model.error == nil && model.ai["thread"].text == id { dismiss() }
                            else { failure = model.error ?? "Service unavailable. Try refreshing later." }
                        }
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "text.bubble").frame(width: 22)
                            Text(thread["title"].text.nonempty ?? "GuDuu")
                                .font(.system(size: TerminalTypography.readingSize(15))).lineLimit(1).truncationMode(.tail)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            if opening == id { TerminalLoading() }
                            else if model.ai["thread"].text == id { Image(systemName: "checkmark").font(.system(size: 12)) }
                            else { Image(systemName: "chevron.right").font(.system(size: 10)).foregroundStyle(.secondary) }
                        }.padding(.horizontal, 12).frame(height: 52)
                            .foregroundStyle(model.ai["thread"].text == id ? TerminalTheme.accent : TerminalTheme.ink)
                            .background(model.ai["thread"].text == id ? TerminalTheme.accent.opacity(0.08) : .clear, in: RoundedRectangle(cornerRadius: 8))
                            .contentShape(Rectangle())
                    }.buttonStyle(.plain).disabled(opening != nil || model.busy || model.sendingBatch || model.attachmentBusy)
                        .modifier(ChatDeletionMenu(model: model, thread: id))
                }
            }.padding(.horizontal, 20).padding(.top, 12).padding(.bottom, 24)
        }.scrollDismissesKeyboard(.interactively)
            .onChange(of: model.switchingThreadID) { _, value in if value != nil { dismiss() } }
            .terminalRefreshable { await model.refreshAI() }
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(AuthAppearance())
            .modifier(TerminalSheetNavigation(title: "history_"))
            .accessibilityIdentifier("history.list")
    }
}
