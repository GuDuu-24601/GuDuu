// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Mac, beside a chat with the AI: who the AI is and whether it is connected, then its tasks, approvals and memory.
/// iPhone and iPad show the same pages as a sheet.
struct DeskAssistantPanel: View {
    static let width: CGFloat = 420
    let model: HomeModel
    let face: GuDuuCompanion
    let openCompanion: () -> Void
    let close: () -> Void
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 19)).frame(width: 44, height: 44).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityLabel(HomeCopy.text("Close", language: language)).accessibilityIdentifier("desk.assistant.close")
            }.padding(.horizontal, 14).frame(height: Duet.barHeight).background { DeskDragArea() }
            face
            Text(model.aiName).font(.system(size: 26, weight: .semibold)).lineLimit(1).padding(.horizontal, 24).padding(.top, 6)
                .accessibilityAddTraits(.isHeader)
            ServiceConnectionBar(compact: true, textSize: 17)
            AIChatTools(model: model, initialPage: "menu", embedded: true, openCompanion: openCompanion).padding(.top, 14)
        }
        .frame(width: Self.width).frame(maxHeight: .infinity).background(TerminalTheme.background)
        .overlay(alignment: .leading) { Rectangle().fill(TerminalTheme.border).frame(width: 1) }
        .accessibilityElement(children: .contain).accessibilityIdentifier("desk.assistant")
    }
}

/// The panel's pages as icons; each one's name is its label and its tooltip.
struct DeskIconTabs: View {
    @Binding var selection: Int
    let options: [(value: Int, label: String, symbol: String, ready: Bool)]
    var body: some View {
        HStack(spacing: 2) {
            ForEach(options, id: \.value) { option in
                let selected = option.value == selection
                Button { withAnimation(.easeOut(duration: 0.16)) { selection = option.value } } label: {
                    Image(systemName: option.symbol).font(.system(size: 19))
                        .foregroundStyle(selected ? TerminalTheme.ink : TerminalTheme.secondary)
                        .frame(maxWidth: .infinity).frame(height: 38)
                        .background {
                            if selected { Capsule().fill(TerminalTheme.panel).shadow(color: .black.opacity(0.12), radius: 3, y: 1) }
                        }
                        .contentShape(Capsule())
                }.buttonStyle(.plain).disabled(!option.ready).opacity(option.ready ? 1 : 0.35)
                    .accessibilityLabel(option.label).guduuHelp(option.label)
                    .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }.padding(3).background(TerminalTheme.selection, in: Capsule())
    }
}

/// A card in the sheet; a plain row with a line under it in the Mac's side panel.
struct ToolCard: ViewModifier {
    let flat: Bool
    func body(content: Content) -> some View {
        if flat {
            content.padding(.vertical, 14).contentShape(Rectangle())
                .overlay(alignment: .bottom) { Rectangle().fill(TerminalTheme.border).frame(height: 1) }
        } else {
            content.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(TerminalTheme.ink.opacity(0.12)) }
        }
    }
}
