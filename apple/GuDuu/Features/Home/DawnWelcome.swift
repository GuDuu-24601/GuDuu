// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// The clock measures the current local day, including short and long daylight-saving days.
struct DawnWelcome: View {
    let language: String
    let name: String
    let menu: (() -> Void)?
    let options: (() -> Void)?
    let onNew: () -> Void
    let onPrompt: (String) -> Void

    static func elapsed(_ date: Date, calendar: Calendar = .current) -> Double {
        guard let day = calendar.dateInterval(of: .day, for: date), day.duration > 0 else { return 0 }
        return date.timeIntervalSince(day.start) / day.duration
    }

    private func copy(_ key: String) -> String { HomeCopy.text(key, language: language) }
    var body: some View {
        GeometryReader { geometry in
            let compact = geometry.size.width < 390
            ScrollView {
                VStack(spacing: compact ? Dawn.gap : Dawn.inset) {
                    TimelineView(.everyMinute) { clock in
                        hero(clock.date, width: geometry.size.width, compact: compact)
                    }
                    Button { onPrompt(copy("Help me explore an idea.")) } label: {
                        Label(copy("Explore an idea"), systemImage: "lightbulb")
                            .font(Dawn.pill).padding(.horizontal, 24).frame(minHeight: Dawn.action)
                            .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: Capsule())
                    }.buttonStyle(.plain)
                    let columns = geometry.size.width >= 375 ? 2 : 1
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: Dawn.gap), count: columns), spacing: Dawn.gap) {
                        starter("Make a plan", "checklist", "/plan", "Help me make a plan.")
                        starter("Just talk", "bubble.left", "/chat", "Let’s talk.")
                    }
                }.padding(.horizontal, Dawn.gutter).padding(.bottom, Dawn.sectionGap)
                    .frame(maxWidth: 620).frame(maxWidth: .infinity)
                    .background(alignment: .top) { DawnHaze().frame(height: min(640, max(470, geometry.size.width * 1.45))) }
            }.scrollDismissesKeyboard(.interactively)
        }
    }

    private func hero(_ now: Date, width: CGFloat, compact: Bool) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 5) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(AuthScreenCopy.text("greeting", language)).font(Dawn.ui).foregroundStyle(TerminalTheme.secondary)
                    let locale = Locale(identifier: language)
                    ViewThatFits(in: .horizontal) {
                        Text(now, format: .dateTime.year().month(.wide).day().locale(locale))
                            .fixedSize(horizontal: true, vertical: false)
                        Text(now, format: .dateTime.year().month(.abbreviated).day().locale(locale))
                            .minimumScaleFactor(0.68)
                    }.font(Dawn.date).tracking(-0.4).lineLimit(1)
                }
                Spacer(minLength: 0)
                if let menu {
                    Button(action: menu) { Image(systemName: "line.3.horizontal").dawnCircle() }
                        .buttonStyle(.plain).accessibilityLabel(copy("Open conversations"))
                }
                Button(action: onNew) { Image(systemName: "square.and.pencil").dawnCircle() }
                    .buttonStyle(.plain).accessibilityLabel(copy("New conversation"))
                if let options {
                    Button(action: options) { Image(systemName: "ellipsis").dawnCircle() }
                        .buttonStyle(.plain).accessibilityLabel(ChatToolsCopy.text("Chat options", language: language))
                }
            }.padding(.top, compact ? 4 : 10).blocksQuickMenu()
            DawnCover(width: Dawn.coverWidth(width), title: name).padding(.vertical, compact ? 14 : 26)
            Text(copy("Where shall we start today?")).font(Dawn.book).tracking(-0.5).lineLimit(2).minimumScaleFactor(0.81)
                .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
            Text(copy("Bring an idea. We will find the next step together."))
                .font(Dawn.meta).foregroundStyle(Dawn.color(Dawn.body)).multilineTextAlignment(.center).padding(.top, 6)
            DawnRuler(fraction: Self.elapsed(now)).accessibilityHidden(true).padding(.top, compact ? 10 : Dawn.inset)
            HStack {
                Text(now, style: .time).fontWeight(.semibold)
                Spacer()
                Text(now, format: .dateTime.weekday(.wide).locale(Locale(identifier: language))).foregroundStyle(TerminalTheme.secondary)
            }.font(Dawn.meta).monospacedDigit().padding(.top, 8)
        }
    }

    private func starter(_ title: String, _ icon: String, _ command: String, _ prompt: String) -> some View {
        Button { onPrompt(copy(prompt)) } label: {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Image(systemName: icon)
                    Text(verbatim: command)
                    Spacer()
                    Image(systemName: "arrow.up.left")
                }.font(Dawn.meta).foregroundStyle(TerminalTheme.secondary)
                Text(copy(title)).font(Dawn.reader).fixedSize(horizontal: false, vertical: true)
            }.padding(Dawn.inset).frame(maxWidth: .infinity, alignment: .leading).dawnCard()
        }.buttonStyle(.plain)
    }
}

struct DuetNavigation: View {
    let language: String
    let vertical: Bool
    let selected: Int?
    let activate: (Int) -> Void
    private let symbols = ["ellipsis.bubble", "checklist", "square.and.pencil"]

    var body: some View {
        let layout = vertical ? AnyLayout(VStackLayout(spacing: 3)) : AnyLayout(HStackLayout(spacing: 2))
        layout {
            ForEach(0..<3, id: \.self) { index in
                Button { activate(index) } label: {
                    let item = vertical ? AnyLayout(HStackLayout(spacing: 12)) : AnyLayout(VStackLayout(spacing: 3))
                    item {
                        Image(systemName: symbols[index]).font(.system(size: 18)).frame(width: 24, height: 22)
                            .foregroundStyle(selected == index ? TerminalTheme.highlight : vertical ? TerminalTheme.ink : TerminalTheme.secondary)
                        Text(Duet.labels(language)[index]).font(vertical ? Dawn.desktopUI : .caption.weight(.medium))
                            .lineLimit(1).minimumScaleFactor(0.8)
                    }.padding(.horizontal, vertical ? 14 : 2)
                        .frame(maxWidth: .infinity, minHeight: vertical ? 44 : 49, alignment: vertical ? .leading : .center)
                        .foregroundStyle(selected == index || vertical ? TerminalTheme.ink : TerminalTheme.secondary)
                        .background(selected == index ? TerminalTheme.selection : .clear,
                                    in: RoundedRectangle(cornerRadius: vertical ? 12 : 26))
                        .contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityAddTraits(selected == index ? .isSelected : [])
                    .accessibilityIdentifier("duet.tab.\(index)")
            }
        }.padding(vertical ? 0 : 4)
            .background { if !vertical { Capsule().fill(TerminalTheme.background)
                .overlay(Capsule().strokeBorder(TerminalTheme.border, lineWidth: 0.8))
                .shadow(color: .black.opacity(0.04), radius: 5, y: 3) } }
    }
}

struct DuetStarters: View {
    let language: String
    let onPrompt: (String) -> Void
    private func copy(_ key: String) -> String { HomeCopy.text(key, language: language) }
    var body: some View {
        VStack(spacing: 0) {
            option("Make a plan", "checklist", "Help me make a plan.")
            Divider().padding(.leading, 54)
            option("Explore an idea", "lightbulb", "Help me explore an idea.")
            Divider().padding(.leading, 54)
            option("Just talk", "ellipsis.bubble", "Let’s talk.")
        }.dawnCard()
    }
    private func option(_ label: String, _ symbol: String, _ prompt: String) -> some View {
        Button { onPrompt(copy(prompt)) } label: {
            HStack(spacing: 12) {
                Image(systemName: symbol).frame(width: 24)
                Text(copy(label)).font(Duet.body)
                Spacer()
                Image(systemName: "arrow.up.left").font(.footnote).foregroundStyle(TerminalTheme.secondary)
            }.padding(.horizontal, 16).frame(minHeight: 54).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}
