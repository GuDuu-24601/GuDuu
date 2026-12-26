// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit

/// Main-AI conversation chrome. Data loading and selection stay with the caller.
struct PersonalConversationRow<Leading: View>: View {
    let title: String
    var selected = false
    var available = true
    var badge = GuDuuUnreadBadge.none
    var badgeLabel = ""
    @ViewBuilder var leading: () -> Leading
    let action: () -> Void

    var body: some View {
        Button { if !GuDuuContextDispatcher.swallowsTap { action() } } label: {
            HStack(spacing: 12) {
                if Dawn.desktop && !Duet.active && selected {
                    Capsule().fill(Dawn.ember).frame(width: 4, height: 22)
                }
                if selected && Duet.active { leading().foregroundStyle(TerminalTheme.highlight) } else { leading() }
                Text(title).font(Dawn.desktop ? Dawn.desktopUI : .system(size: TerminalTypography.readingSize(15))).lineLimit(Dawn.desktop ? 2 : 1).truncationMode(.tail)
                Spacer(minLength: 0)
                GuDuuUnreadBadgeView(badge: badge)
                if selected && !Dawn.active { Text(">").font(.system(size: TerminalTypography.readingSize(14), design: .monospaced)) }
            }.foregroundStyle(selected ? (Dawn.active ? Dawn.desktop || Duet.active ? TerminalTheme.ink : TerminalTheme.buttonInk : TerminalTheme.accent) : TerminalTheme.ink)
                .padding(.horizontal, 12).padding(.vertical, Dawn.desktop ? 10 : 0).frame(minHeight: Duet.active ? 44 : Dawn.desktop ? 54 : 46)
                .background(selected ? (Dawn.active && !Duet.active && !Dawn.desktop ? TerminalTheme.button : TerminalTheme.selection) : .clear, in: RoundedRectangle(cornerRadius: Dawn.desktop ? 16 : Dawn.active ? 24 : 8))
                .contentShape(Rectangle())
        }.buttonStyle(.plain).disabled(!available)
            .accessibilityValue(badgeLabel)
            .accessibilityAddTraits(selected ? [.isSelected] : [])
            .saturation(available ? 1 : 0).opacity(available ? 1 : 0.35)
    }
}

struct PersonalConversationList<Content: View>: View {
    @ViewBuilder var content: () -> Content
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 6, content: content)
                .padding(.horizontal, 16).padding(.top, 12)
        }
    }
}

struct PersonalConversationListHeader<Actions: View>: View {
    let title: String
    var icon: String? = nil
    @ViewBuilder var actions: () -> Actions
    var body: some View {
        HStack(spacing: 10) {
            if let icon {
                Image(systemName: icon).font(.system(size: 18, weight: .regular)).foregroundStyle(TerminalTheme.accent)
            }
            Text(title).font(Dawn.desktop ? Dawn.cardFigure : Dawn.active ? Dawn.section : .system(size: TerminalTypography.readingSize(19), weight: .semibold))
            Spacer()
            actions()
        }.padding(.horizontal, 20).frame(height: Dawn.desktop ? 72 : 56)
    }
}

struct ConversationHistoryStack<Content: View>: View {
    @Environment(\.horizontalSizeClass) private var sizeClass
    var measureAllRows = false
    let spacing: CGFloat
    @ViewBuilder var content: () -> Content
    var body: some View {
        if sizeClass == .regular || measureAllRows {
            VStack(alignment: .leading, spacing: spacing, content: content)
        } else {
            LazyVStack(alignment: .leading, spacing: spacing, content: content)
        }
    }
}

/// Messages of one conversation, for use inside a plain (not lazy) stack in a scroll view.
///
/// A lazy stack only estimates the height of rows it has not drawn. When history was replaced
/// while the pane was positioned at its end, those estimates could leave the viewport at the
/// bottom of the content with no row drawn there: a blank conversation until the next message.
/// The newest rows are therefore always laid out; only older rows stay lazy, which keeps long
/// conversations cheap to open and to update while a reply streams.
struct ConversationRows<Row: View>: View {
    @Environment(\.horizontalSizeClass) private var sizeClass
    let rows: [NodeJSON]
    let id: KeyPath<NodeJSON, String>
    /// Must be enough rows to fill a compact viewport.
    let newest: Int
    let spacing: CGFloat
    var measureAllRows = false
    @ViewBuilder let row: (NodeJSON) -> Row

    /// Moves in steps of `newest`, so a new message does not rebuild an older row every time.
    nonisolated static func lazyCount(total: Int, newest: Int) -> Int {
        guard newest > 0, total > newest else { return 0 }
        return (total - newest) / newest * newest
    }

    var body: some View {
        let split = sizeClass == .regular || measureAllRows ? 0 : Self.lazyCount(total: rows.count, newest: newest)
        if split > 0 {
            LazyVStack(alignment: .leading, spacing: spacing) {
                ForEach(rows[..<split], id: id, content: row)
            }
        }
        ForEach(rows[split...], id: id, content: row)
    }
}

struct ConversationMessage: View {
    let value: String
    let own: Bool
    let label: String
    let language: String
    let richText: Bool
    var reaction = ""
    /// Tables, code and long structure use the whole column; everything else hugs its text.
    private var fillsWidth: Bool { Duet.active && !own && richText && !ConversationMarkdown.hugs(value) }
    var body: some View {
        let fills = fillsWidth
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .bottom, spacing: 0) {
                if own {
                    Spacer(minLength: 0)
                    CopyButton(value: value, size: 14).blocksQuickMenu()
                }
                bubble(fills)
                if Duet.active && !own && !fills { Spacer(minLength: 42) }
            }
            if !own { replyActions }
        }
        // A finger's long press belongs to the petal menu; a right click still offers these.
        .guduuContextMenu(touch: false) {
            Button(SocialCopy.text("Copy message",language:language)) { UIPasteboard.general.string = value }
            Button(SocialCopy.text("Share message",language:language)) { GuDuuShare.present([value]) }
        }
    }

    private var replyActions: some View {
        HStack(spacing: 0) {
            CopyButton(value: value)
            ShareLink(item: value) {
                Image(systemName: "square.and.arrow.up").font(.system(size: 15)).offset(y: -1)
                    .frame(width: 44, height: 44).contentShape(Rectangle())
            }.buttonStyle(TerminalControlStyle()).foregroundStyle(TerminalTheme.secondary)
                .accessibilityLabel(SocialCopy.text("Share message", language: language))
        }.padding(.leading, Duet.active ? -1 : -14).padding(.bottom, -12).blocksQuickMenu()
    }

    private func bubble(_ fillsWidth: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if !own && !Duet.active {
                if Dawn.active {
                    HStack(spacing: 5) {
                        if richText { Image(systemName: "sparkles").foregroundStyle(Dawn.ember) }
                        Text(label)
                    }.font(Dawn.label).foregroundStyle(TerminalTheme.ink)
                } else {
                    Text("> " + label).font(.system(size: TerminalTypography.readingSize(12), weight: .medium, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                }
            }
            if !own && richText {
                ConversationMarkdown(value: value, language: language, fills: !Duet.active || fillsWidth).conversationText()
            } else {
                Text(value).font(Duet.active ? Duet.body : Dawn.desktop ? Dawn.serif(max(19, TerminalTypography.readingSize(16))) : .system(size: TerminalTypography.readingSize(16)))
                    .lineSpacing(Duet.active ? 3 : 5).conversationText()
                    .frame(maxWidth: Duet.active ? nil : .infinity, alignment: .leading)
            }
        }.frame(maxWidth: fillsWidth ? .infinity : nil, alignment: .leading)
            .padding(.horizontal, Duet.active ? 14 : Dawn.desktop ? (own ? 18 : 24) : (own ? 14 : 0))
            .padding(.vertical, Duet.active ? 12 : Dawn.desktop ? (own ? 18 : 24) : (own ? 14 : 0))
            .background {
                if Duet.active && !own {
                    RoundedRectangle(cornerRadius: Duet.radius).fill(TerminalTheme.selection)
                } else if Dawn.desktop && !own {
                    RoundedRectangle(cornerRadius: Dawn.radius).fill(TerminalTheme.panel)
                        .shadow(color: Dawn.color(Dawn.shade).opacity(0.06), radius: 18, y: 6)
                }
            }
            .background(own ? TerminalTheme.selection : .clear, in: RoundedRectangle(cornerRadius: Duet.active ? Duet.radius : Dawn.active ? Dawn.quoteRadius : 12))
            .overlay(alignment: .bottomTrailing) {
                if own && reaction == "👍" {
                    Text("👍").font(.system(size: TerminalTypography.readingSize(14))).padding(.horizontal, 8).padding(.vertical, 3)
                        .background(.regularMaterial, in: Capsule())
                        .overlay(Capsule().stroke(TerminalTheme.ink.opacity(0.1)))
                        .offset(x: 4, y: 14)
                        .accessibilityLabel("GuDuu · 👍")
                        .accessibilityIdentifier("chat.reaction")
                }
            }
            .padding(.bottom, own && reaction == "👍" ? 12 : 0)
    }
}

/// Native, bounded block rendering without remote images or executable HTML.
struct ConversationBlock: Equatable {
    var kind: String
    var text: String
    var marker: String = ""
    /// Nesting depth of a list item; 0 for every other block.
    var level = 0

    private static let rule = "^(-[ \t]*){3,}$|^(\\*[ \t]*){3,}$|^(_[ \t]*){3,}$"
    private static let tableDivider = "^\\|?[ \t]*:?-+:?[ \t]*(\\|[ \t]*:?-+:?[ \t]*)+\\|?$"

    static func parse(_ value: String) -> [ConversationBlock] {
        var result: [ConversationBlock] = []
        var paragraph: [String] = []
        var code: [String] = []
        var fence: String? = nil
        var language = ""
        var indents: [Int] = []
        var afterBlank = false
        func flush() {
            if !paragraph.isEmpty { result.append(.init(kind: "paragraph", text: paragraph.joined(separator: "\n"))); paragraph = [] }
        }
        func matches(_ line: String, _ pattern: String) -> Bool { line.range(of: pattern, options: .regularExpression) != nil }
        let lines = value.components(separatedBy: "\n")
        var index = 0
        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            index += 1
            if let active = fence {
                if trimmed.hasPrefix(active) && trimmed.dropFirst(active.count).allSatisfy({ $0 == active.first! || $0.isWhitespace }) {
                    result.append(.init(kind: "code", text: code.joined(separator: "\n"), marker: language)); code = []; fence = nil
                } else { code.append(line) }
                continue
            }
            if trimmed.isEmpty { flush(); afterBlank = true; continue }
            let separated = afterBlank
            afterBlank = false
            let indent = line.prefix(while: { $0 == " " || $0 == "\t" }).reduce(0) { $0 + ($1 == "\t" ? 4 : 1) }
            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                flush()
                let char = trimmed.first!
                let prefix = String(trimmed.prefix(while: { $0 == char }))
                fence = prefix; language = String(trimmed.dropFirst(prefix.count)).trimmingCharacters(in: .whitespaces)
            } else if let match = trimmed.range(of: "^#{1,6} ", options: .regularExpression) {
                flush(); result.append(.init(kind: "heading", text: String(trimmed[match.upperBound...])))
            } else if matches(trimmed, rule) {
                flush(); result.append(.init(kind: "rule", text: ""))
            } else if let match = trimmed.range(of: "^([-*+] |[0-9]+[.)] )", options: .regularExpression) {
                flush()
                if result.last?.kind != "list" { indents = [] }
                while let last = indents.last, last > indent { indents.removeLast() }
                if indents.isEmpty || indent > indents.last! + 1 { indents.append(indent) }
                result.append(.init(kind: "list", text: String(trimmed[match.upperBound...]),
                                    marker: String(trimmed[match]).trimmingCharacters(in: .whitespaces), level: min(indents.count - 1, 3)))
            } else if trimmed.hasPrefix(">") {
                flush()
                let text = trimmed.dropFirst().trimmingCharacters(in: .whitespaces)
                if !separated, result.last?.kind == "quote" { result[result.count - 1].text += "\n" + text }
                else { result.append(.init(kind: "quote", text: text)) }
            } else if trimmed.contains("|"), index < lines.count, matches(lines[index].trimmingCharacters(in: .whitespaces), tableDivider) {
                flush()
                var rows = [trimmed]
                index += 1
                while index < lines.count {
                    let row = lines[index].trimmingCharacters(in: .whitespaces)
                    guard row.contains("|") else { break }
                    rows.append(row); index += 1
                }
                result.append(.init(kind: "table", text: rows.joined(separator: "\n")))
            } else if paragraph.isEmpty, result.last?.kind == "list", !separated || indent >= 2 {
                // Text under a list item belongs to that item and keeps its indentation.
                result[result.count - 1].text += "\n" + trimmed
            } else { paragraph.append(line) }
        }
        if fence != nil { result.append(.init(kind: "code", text: code.joined(separator: "\n"), marker: language)) }
        flush()
        return result
    }

    /// Cells of a table block, with every row padded to the width of the header.
    var cells: [[String]] {
        let rows = text.components(separatedBy: "\n").map { row -> [String] in
            var row = row.replacingOccurrences(of: "\\|", with: "\u{0}")
            if row.hasPrefix("|") { row.removeFirst() }
            if row.hasSuffix("|") { row.removeLast() }
            return row.components(separatedBy: "|").map {
                $0.replacingOccurrences(of: "\u{0}", with: "|").trimmingCharacters(in: .whitespaces)
            }
        }
        let width = rows.first?.count ?? 0
        return rows.map { Array(($0 + Array(repeating: "", count: width)).prefix(width)) }
    }
}

/// Inline formatting of one block: emphasis, code and links that open in the browser.
enum ConversationInline {
    static func styled(_ value: String) -> AttributedString {
        var text = (try? AttributedString(markdown: markStrong(value), options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(value)
        dropGuessedLinks(&text)
        applyStrong(&text)
        linkAddresses(&text)
        for run in text.runs where run.inlinePresentationIntent?.contains(.code) == true {
            text[run.range].font = .system(size: 14, design: .monospaced)
            text[run.range].foregroundColor = TerminalTheme.accent
            text[run.range].backgroundColor = TerminalTheme.accent.opacity(0.10)
        }
        for run in text.runs {
            guard let link = run.link else { continue }
            if ["http", "https", "mailto"].contains(link.scheme?.lowercased() ?? "") {
                text[run.range].foregroundColor = Duet.linkColor
                text[run.range].underlineStyle = .single
            } else { text[run.range].link = nil }
        }
        return text
    }

    // Private-use characters that stand for a strong emphasis marker while the text is parsed.
    private static let strongOpen: Character = "\u{E0F0}", strongClose: Character = "\u{E0F1}"

    /// CommonMark does not close `**重點：**內容`, because a marker after punctuation must be followed
    /// by a space, and can then pair the wrong markers. Chinese and Japanese text has no such space,
    /// so markers are paired here in reading order. Code, escapes and `***` are left to the parser.
    private static func markStrong(_ value: String) -> String {
        guard value.contains("**") else { return value }
        var result = Array(value)
        var open: Int? = nil
        var index = 0
        func run(at start: Int) -> Int { result[start...].prefix(while: { $0 == result[start] }).count }
        while index < result.count {
            switch result[index] {
            case "\\": index += 2
            case "\n": open = nil; index += 1
            case "`":
                let length = run(at: index)
                var end = index + length
                while end < result.count, result[end] != "`" || run(at: end) != length {
                    end += result[end] == "`" ? run(at: end) : 1
                }
                index = end < result.count ? end + length : index + length
            case "*":
                let length = run(at: index)
                if length == 2 {
                    if let start = open, index > start + 2, !result[index - 1].isWhitespace {
                        // Keep the length until the end, so that positions stay valid.
                        result[start] = strongOpen; result[start + 1] = strongOpen
                        result[index] = strongClose; result[index + 1] = strongClose
                        open = nil
                    } else if index + 2 < result.count, !result[index + 2].isWhitespace { open = index }
                }
                index += length
            default: index += 1
            }
        }
        return String(result)
    }

    private static func applyStrong(_ text: inout AttributedString) {
        let open = String(repeating: strongOpen, count: 2), close = String(repeating: strongClose, count: 2)
        while let start = text.range(of: open), let end = text[start.upperBound...].range(of: close) {
            var strong = AttributedString(text[start.upperBound..<end.lowerBound])
            for run in strong.runs {
                strong[run.range].inlinePresentationIntent = (run.inlinePresentationIntent ?? []).union(.stronglyEmphasized)
            }
            text.replaceSubrange(start.lowerBound..<end.upperBound, with: strong)
        }
    }

    /// The parser links a plain address together with the Chinese text that follows it.
    private static func dropGuessedLinks(_ text: inout AttributedString) {
        for (link, range) in text.runs[\.link] {
            guard let link else { continue }
            let shown = String(text[range].characters)
            if shown.contains("://"), shown.removingPercentEncoding == link.absoluteString.removingPercentEncoding { text[range].link = nil }
        }
    }

    /// Makes a plainly written web address tappable. ASCII only, so following Chinese text stays text.
    private static func linkAddresses(_ text: inout AttributedString) {
        let plain = String(text.characters)
        guard plain.contains("://") else { return }
        var start = plain.startIndex
        while let match = plain.range(of: "https?://[A-Za-z0-9\\-._~:/?#\\[\\]@!$&'()*+,;=%]+", options: .regularExpression, range: start..<plain.endIndex) {
            start = match.upperBound
            var address = plain[match]
            while let last = address.last, ".,;:!?'*".contains(last)
                || (last == ")" && address.filter({ $0 == ")" }).count > address.filter({ $0 == "(" }).count)
                || (last == "]" && address.filter({ $0 == "]" }).count > address.filter({ $0 == "[" }).count) { address.removeLast() }
            guard let url = URL(string: String(address)), url.host?.isEmpty == false else { continue }
            let lower = text.characters.index(text.startIndex, offsetBy: plain.distance(from: plain.startIndex, to: address.startIndex))
            let range = lower..<text.characters.index(lower, offsetBy: address.count)
            if text[range].runs.allSatisfy({ $0.link == nil && $0.inlinePresentationIntent?.contains(.code) != true }) { text[range].link = url }
        }
    }
}

struct ConversationMarkdown: View {
    @ScaledMetric(relativeTo: .body) private var readingSize: CGFloat = 20
    let value: String
    let language: String
    /// False lets a short reply be only as wide as its text.
    var fills = true

    /// Long answers read like a page, so they are not parsed just to find out.
    static func hugs(_ value: String) -> Bool {
        value.utf8.count <= 1200 && ConversationBlock.parse(value).allSatisfy { $0.kind == "paragraph" || $0.kind == "list" }
    }
    private var width: CGFloat? { fills ? .infinity : nil }

    private func inline(_ value: String) -> Text { Text(ConversationInline.styled(value)) }

    private static func gap(_ previous: ConversationBlock?, _ block: ConversationBlock) -> CGFloat {
        guard let previous else { return 0 }
        guard Duet.active else { return 14 }
        if previous.kind == "list" && block.kind == "list" { return 6 }
        return block.kind == "heading" ? 14 : previous.kind == "heading" ? 6 : 10
    }

    @ViewBuilder private func listItem(_ block: ConversationBlock) -> some View {
        let bullet = ["-", "*", "+"].contains(block.marker)
        if Duet.active {
            // Wrapped lines align with the first word, not with the bullet.
            let width = TerminalTypography.readingSize(bullet ? 18 : CGFloat(12 + 10 * max(1, block.marker.count - 1)))
            let inset = CGFloat(block.level) * TerminalTypography.readingSize(18)
            // An overlay is much cheaper to lay out than a baseline-aligned stack in long replies.
            inline(block.text).frame(maxWidth: self.width, alignment: .leading)
                .padding(.leading, inset + width)
                .overlay(alignment: .topLeading) {
                    Text(bullet ? "•" : block.marker).foregroundStyle(TerminalTheme.secondary).padding(.leading, inset)
                }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Text(bullet ? "•" : block.marker).foregroundStyle(bullet ? TerminalTheme.highlight : TerminalTheme.accent)
                inline(block.text).frame(maxWidth: .infinity, alignment: .leading)
            }.padding(.leading, CGFloat(block.level) * 18)
        }
    }

    @ViewBuilder private func standalone(_ block: ConversationBlock) -> some View {
        switch block.kind {
        case "code": ConversationCode(block: block, language: language)
        case "heading": inline(block.text).font(Dawn.active ? Dawn.section : .system(size: TerminalTypography.readingSize(18), weight: .semibold))
        case "list": listItem(block)
        case "rule": Divider().overlay(TerminalTheme.border)
        case "table": ConversationTable(rows: block.cells)
        case "quote":
            if Duet.active {
                inline(block.text).font(Duet.body).foregroundStyle(TerminalTheme.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.leading, 12).padding(.vertical, 4)
                    .overlay(alignment: .leading) { Capsule().fill(TerminalTheme.secondary).frame(width: 3) }
            } else if Dawn.active {
                inline(block.text).font(Dawn.quote).lineSpacing(4)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(Dawn.inset)
                    .background(LinearGradient(colors: [Dawn.color(Dawn.soft), Dawn.color(Dawn.tint)], startPoint: .leading, endPoint: .trailing))
                    .overlay(alignment: .leading) { Rectangle().fill(Dawn.ember).frame(width: 2.5) }
                    .clipShape(RoundedRectangle(cornerRadius: Dawn.quoteRadius))
            } else {
                HStack(alignment: .top, spacing: 12) {
                    Rectangle().fill(TerminalTheme.accent.opacity(0.5)).frame(width: 2)
                    inline(block.text).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
                }.padding(12).background(TerminalTheme.accent.opacity(0.045), in: RoundedRectangle(cornerRadius: 6))
                    .fixedSize(horizontal: false, vertical: true)
            }
        default: inline(block.text).frame(maxWidth: width, alignment: .leading)
        }
    }

    var body: some View {
        let blocks = ConversationBlock.parse(value)
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { index, block in
                standalone(block).padding(.top, Self.gap(index > 0 ? blocks[index - 1] : nil, block))
            }
        }.font(Duet.active ? Duet.body : Dawn.active ? Dawn.serif(min(26, max(Dawn.desktop ? Dawn.desktopReading : 18, readingSize))) : .system(size: TerminalTypography.readingSize(16)))
            .lineSpacing(Duet.active ? 3 : Dawn.active ? 7 : 5).tint(Duet.linkColor)
    }
}

private struct ConversationTable: View {
    let rows: [[String]]
    var body: some View {
        ScrollView(.horizontal) {
            Grid(alignment: .topLeading, horizontalSpacing: 16, verticalSpacing: 8) {
                ForEach(Array(rows.enumerated()), id: \.offset) { index, row in
                    GridRow {
                        ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                            Text(ConversationInline.styled(cell)).fontWeight(index == 0 ? .semibold : nil)
                                .frame(maxWidth: 220, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    if index < rows.count - 1 { Divider().gridCellUnsizedAxes(.horizontal) }
                }
            }.font(.system(size: TerminalTypography.readingSize(15))).padding(14)
        }.scrollBounceBehavior(.basedOnSize, axes: .horizontal)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Duet.active ? 14 : 8))
            .overlay { if Duet.active { RoundedRectangle(cornerRadius: 14).strokeBorder(TerminalTheme.border, lineWidth: 0.6) } }
    }
}

private struct ConversationCode: View {
    let block: ConversationBlock
    let language: String
    private var radius: CGFloat { Duet.active ? 14 : 8 }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(block.marker.isEmpty ? "code" : block.marker).lineLimit(1)
                    .font(.system(size: TerminalTypography.readingSize(13))).foregroundStyle(TerminalTheme.secondary)
                Spacer()
                CopyButton(value: block.text, label: ConversationCopy.text("Copy code", language: language), size: 14)
                    .padding(.vertical, -3).blocksQuickMenu()
            }.padding(.leading, 14)
            Divider().overlay(TerminalTheme.border)
            ScrollView(.horizontal) {
                Text(block.text).font(.system(size: TerminalTypography.readingSize(14), design: .monospaced)).lineSpacing(4)
                    .fixedSize(horizontal: true, vertical: false).padding(14)
            }
        }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: radius))
            .overlay(RoundedRectangle(cornerRadius: radius).strokeBorder(Duet.active ? TerminalTheme.border : TerminalTheme.accent.opacity(0.15), lineWidth: Duet.active ? 0.6 : 1))
    }
}

extension NodeJSON {
    var eventID:String { self["event_id"].text }
    var turnID:String { self["id"].text }
}

/// External discovery layout. Sample cards are Debug-only and never masquerade
/// as fetched news. Production stays empty until the discovery service is connected.

enum ConversationCopy {
    static func text(_ key: String, language: String) -> String {
        let copy: [String: [String]] = AuthCopy.variantTable("ConversationCopy.copy", languages: ["zh-Hant", "en", "ja", "ko"])
        return copy[key]?[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
}

struct PersonalAIWelcome: View {
    var contextLabel: String = "~ / main"
    let language: String
    let composing: Bool
    let onNew: () -> Void
    let onPrompt: (String) -> Void
    private var muted: Color { TerminalTheme.ink.opacity(0.52) }
    private func text(_ key: String) -> String { HomeCopy.text(key, language: language) }
    var body: some View {
        GeometryReader { available in
            let columns = available.size.width >= 700 ? 3 : 1
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text(contextLabel).font(.system(size: 12, design: .monospaced)).foregroundStyle(muted)
                        Spacer()
                        Button(action: onNew) { TerminalControlIcon(symbol: "square.and.pencil") }
                            .buttonStyle(TerminalControlStyle()).accessibilityLabel(text("New conversation"))
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(">").foregroundStyle(TerminalTheme.highlight)
                        Text("hello").fontWeight(.semibold)
                        TerminalCursor(active: !composing).foregroundStyle(TerminalTheme.highlight)
                    }.font(.system(size: 46, design: .monospaced)).padding(.top, 12)
                    Text(text("Where shall we start today?")).font(.system(size: 30, weight: .semibold)).padding(.top, 22)
                    Text(text("Bring an idea. We will find the next step together."))
                        .font(.system(size: 17)).foregroundStyle(muted).lineSpacing(6).padding(.top, 14)
                    HStack {
                        Text("// start here")
                        Spacer()
                        Text("01—03")
                    }.font(.system(size: 11, design: .monospaced)).foregroundStyle(muted).padding(.top, 42).padding(.bottom, 14)
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14), count: columns), spacing: 14) {
                        tabletStarter("Explore an idea", symbol: "lightbulb", command: "/think", prompt: "Help me explore an idea.", card: columns > 1)
                        tabletStarter("Make a plan", symbol: "checklist", command: "/plan", prompt: "Help me make a plan.", card: columns > 1)
                        tabletStarter("Just talk", symbol: "bubble.left", command: "/chat", prompt: "Let’s talk.", card: columns > 1)
                    }
                }.frame(maxWidth: 760, alignment: .leading).padding(.horizontal, 32)
                    .padding(.top, max(28, min(88, (available.size.height * 0.10 / 8).rounded() * 8))).padding(.bottom, 32).frame(maxWidth: .infinity)
            }.scrollDismissesKeyboard(.interactively)
        }.accessibilityIdentifier("home.welcome.tablet")
    }
    private func tabletStarter(_ title: String, symbol: String, command: String, prompt: String, card: Bool) -> some View {
        Button { onPrompt(text(prompt)) } label: {
            Group {
                if card {
                    VStack(alignment: .leading, spacing: 18) {
                        HStack {
                            Image(systemName: symbol).font(.system(size: 22)).foregroundStyle(TerminalTheme.accent)
                            Spacer()
                            Image(systemName: "arrow.up.left").font(.system(size: 13)).foregroundStyle(muted)
                        }
                        Text(text(title)).font(.system(size: 17, weight: .medium)).fixedSize(horizontal: false, vertical: true)
                        Text(command).font(.system(size: 12, design: .monospaced)).foregroundStyle(muted)
                    }.frame(maxWidth: .infinity, minHeight: 112, alignment: .leading)
                } else {
                    HStack(spacing: 16) {
                        Image(systemName: symbol).font(.system(size: 22)).frame(width: 28).foregroundStyle(TerminalTheme.accent)
                        Text(text(title)).font(.system(size: 17, weight: .medium))
                        Spacer()
                        Image(systemName: "arrow.up.left").font(.system(size: 13)).foregroundStyle(muted)
                    }.frame(minHeight: 42)
                }
            }.padding(20).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
        }.buttonStyle(.plain)
    }

}

struct PersonalConversationSearch: View {
    let placeholder: String
    @Binding var search: String
    var clearLabel = AuthCopy.interface("PersonalConversationComponents.Clear search", language: AuthCopy.language)
    private var muted: Color { TerminalTheme.ink.opacity(0.52) }
    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(muted)
            TextField(placeholder, text: $search)
                .font(.system(size: TerminalTypography.readingSize(14))).textInputAutocapitalization(.never).autocorrectionDisabled()
                .accessibilityIdentifier("sidebar.conversation.search")
            if !search.isEmpty {
                Button { search = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(muted) }
                    .buttonStyle(.plain).accessibilityLabel(clearLabel)
            }
        }.frame(minHeight: 22).padding(Dawn.desktop ? 15 : 12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Dawn.active ? 26 : 10))
            .overlay { if Dawn.desktop { Capsule().strokeBorder(TerminalTheme.border) } }
            .padding(.horizontal, 12).padding(.top, 4)
    }
}

/// Right-click (Mac) or long-press (iPad, iPhone) menu that deletes one
/// conversation from the history list after a confirmation. When deletion is
/// not possible now, the menu still opens and says why, instead of the press
/// silently opening the conversation.
struct ChatDeletionMenu: ViewModifier {
    let model: HomeModel
    let thread: String
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var confirming = false
    private func t(_ key: String) -> String { ChatToolsCopy.text(key, language: language) }
    func body(content: Content) -> some View {
        let blocked = model.chatDeletionBlock(thread)
        content
            .guduuContextMenu(isEnabled: !thread.isEmpty) {
                if let blocked {
                    GuDuuMenuNote {
                        Label(AuthCopy.interface(blocked, language: language), systemImage: "trash.slash")
                            .fixedSize(horizontal: false, vertical: true)
                    }.frame(maxWidth: 260, alignment: .leading)
                        .accessibilityIdentifier("history.delete.blocked")
                } else {
                    Button(role: .destructive) { confirming = true } label: { Label(t("Delete chat"), systemImage: "trash") }
                        .accessibilityIdentifier("history.delete")
                }
            }
            .guduuDialog(AuthCopy.interface("Delete chat?", language: language), isPresented: $confirming, titleVisibility: .visible) {
                Button(t("Delete chat"), role: .destructive) { Task { _ = await model.deleteChat(thread) } }
                Button(t("Cancel"), role: .cancel) {}
            } message: {
                Text(AuthCopy.interface("This conversation is removed from your history. This cannot be undone in the app.", language: language))
            }
    }
}

/// Long-press menu of a channel row: pin, leave, and for the creator of a
/// personal channel, delete. Leaving and deleting each ask for confirmation.
struct ChannelActionsMenu: ViewModifier {
    let model: HomeModel
    let room: HomeRoom
    let pinned: Bool
    let togglePin: () -> Void
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var confirmingLeave = false
    @State private var confirmingDelete = false
    @State private var confirmingBlock = false
    private func t(_ key: String) -> String { AuthCopy.interface(key, language: language) }
    func body(content: Content) -> some View {
        let canLeave = room.canLeaveChannel(me: model.userID)
        let canBlock = room.external && canLeave
        let canDelete = room.canDeleteChannel(me: model.userID)
        content
            .guduuContextMenu {
                Button { togglePin() } label: {
                    Label(AuthCopy.text(pinned ? "Unpin" : "Pin", language: language), systemImage: "pin")
                }
                if canLeave {
                    Button(role: .destructive) { confirmingLeave = true } label: {
                        Label(t("Leave channel"), systemImage: "rectangle.portrait.and.arrow.right")
                    }.disabled(model.socialBusy).accessibilityIdentifier("channel.leave")
                }
                if canDelete {
                    Button(role: .destructive) { confirmingDelete = true } label: {
                        Label(t("Delete channel"), systemImage: "trash")
                    }.disabled(model.socialBusy).accessibilityIdentifier("channel.delete")
                }
                if canBlock {
                    Button(role: .destructive) { confirmingBlock = true } label: {
                        Label(t("Block and leave"), systemImage: "hand.raised")
                    }.disabled(model.socialBusy).accessibilityIdentifier("external.block")
                }
            }
            .guduuDialog(t("Block this person?"), isPresented: $confirmingBlock, titleVisibility: .visible) {
                Button(t("Block and leave"), role: .destructive) { Task { _ = await model.blockExternal(room.id) } }
                Button(t("Cancel"), role: .cancel) {}
            } message: {
                Text(room.externalPeers(me: model.userID).joined(separator: ", ") + "\n\n"
                     + t("You leave this conversation and no longer see their messages or invitations. Messages already sent stay on their server."))
            }
            .guduuDialog(t("Leave channel?"), isPresented: $confirmingLeave, titleVisibility: .visible) {
                Button(t("Leave channel"), role: .destructive) { Task { _ = await model.leaveChannel(room.id) } }
                Button(t("Cancel"), role: .cancel) {}
            } message: {
                Text(t("It disappears from your list. Other members stay, and you need a new invitation to return."))
            }
            .guduuDialog(t("Delete channel?"), isPresented: $confirmingDelete, titleVisibility: .visible) {
                Button(t("Delete channel"), role: .destructive) { Task { _ = await model.deleteChannel(room.id) } }
                Button(t("Cancel"), role: .cancel) {}
            } message: {
                Text(t("Every member is removed and the channel disappears for everyone. This cannot be undone."))
            }
    }
}
