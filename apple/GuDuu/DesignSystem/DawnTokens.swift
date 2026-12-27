// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

/// Dawn Chapter, in points. Keep the native settings protocol and ANSI terminal colours intact.
enum Dawn {
    static var active: Bool {
        SkinStore.shared.usesPaper
    }

    typealias Pair = SkinPalette.Pair
    static let canvas: Pair = (0x15130F, 0xFAF8F5)
    static let cream: Pair = (0x201D18, 0xFFFDFA)
    static let chip: Pair = (0x2B2721, 0xF1EEE9)
    static let hairline: Pair = (0x332E27, 0xEBE6DF)
    static let ink: Pair = (0xF3EEE6, 0x1C1A17)
    static let body: Pair = (0xD9D2C7, 0x3A3631)
    static let secondary: Pair = (0x9C948A, 0x857E75)
    static let tertiary: Pair = (0x6F685F, 0xADA69C)
    static let onInk: Pair = (0x15130F, 0xFAF8F5)
    static let soft: Pair = (0x3A2A1F, 0xFBE3D0)
    static let tint: Pair = (0x2C221B, 0xFDEEE2)
    static let peach: Pair = (0x5A3524, 0xF6C9A8)
    static let mist: Pair = (0x1F2A33, 0xDCE6EE)
    static let mint: Pair = (0x1D2B24, 0xD9EBE1)
    static let tick: Pair = (0x4D463D, 0xC9C2B8)
    static let read: Pair = (0xC9774A, 0xF2A77A)
    static let shade: Pair = (0x000000, 0x5A4632)
    /// The logo's brow orange marks what matters; actions and links use its blue. Pairs are (dark, light).
    static let ember = GuDuuBrand.orange
    static let brandBlue: Pair = (0x5AA5FF, 0x005EC8)
    static let onBrandBlue: Pair = (0x06162B, 0xFFFFFF)
    static func solid(_ hex: UInt32) -> Color { Color(uiColor: TerminalTheme.rgb(hex)) }
    static func color(_ value: Pair) -> Color {
        Color(uiColor: UIColor { TerminalTheme.rgb($0.userInterfaceStyle == .dark ? value.0 : value.1) })
    }
    static let palette = SkinPalette(
        background: canvas, sidebar: canvas, rail: chip, panel: cream, composer: cream,
        border: hairline, ink: ink, secondary: secondary, accent: brandBlue, selection: tint,
        success: body, warning: body, error: (0xF2A77A, 0x93401D), button: brandBlue, buttonInk: onBrandBlue,
        ansiDark: SkinPalette.clearBlue.ansiDark, ansiLight: SkinPalette.clearBlue.ansiLight)

    static let gutter: CGFloat = 20, readingMargin: CGFloat = 22, inset: CGFloat = 18
    static let gap: CGFloat = 12, sectionGap: CGFloat = 24, ruler: CGFloat = 32, dock: CGFloat = 62
    static let radius: CGFloat = 26, heroRadius: CGFloat = 28, quoteRadius: CGFloat = 18
    static let control: CGFloat = 52, action: CGFloat = 50, chipHeight: CGFloat = 34
    static let swap = Animation.easeOut(duration: 0.2)
    static func coverWidth(_ width: CGFloat) -> CGFloat { min(184, max(150, width * 0.42)) }
    static func serif(_ size: CGFloat) -> Font {
        Duet.active ? .system(size: size, weight: .regular) : .system(size: size, weight: .regular, design: .serif)
    }
    static var date: Font { Duet.active ? .title2.weight(.medium) : serif(30) }
    static var page: Font { Duet.active ? .title2.weight(.medium) : serif(34) }
    static var book: Font { serif(32) }
    static var figure: Font { serif(36) }
    static var cardFigure: Font { Duet.active ? .title3 : serif(28) }
    static var section: Font { Duet.active ? .headline : serif(24) }
    static var reader: Font { Duet.active ? .body : serif(22) }
    static var quote: Font { serif(19).italic() }
    static let pill = Font.system(size: 16, weight: .semibold), ui = Font.system(size: 15)
    static let label = Font.system(size: 14, weight: .medium), meta = Font.system(size: 13)
    static let micro = Font.system(size: 11)
}

extension Dawn {
    // Catalyst scales iPad points to desktop pixels. Keep the phone's scale intact.
    static var desktop: Bool {
        #if targetEnvironment(macCatalyst)
        active
        #else
        false
        #endif
    }
    static let column: CGFloat = 912
    static let directoryWidth: CGFloat = 328
    static let desktopReading: CGFloat = 21
    static let desktopUI = Font.system(size: 17)
    static let tileRadius: CGFloat = 20
}

/// The conversation-first layout is a local preference, independent of the node's skin enum.
enum Duet {
    static var active: Bool { Dawn.active && SkinStore.shared.usesDuet }
    static let canvas: SkinPalette.Pair = (0x161615, 0xF9F9F7)
    static let surface: SkinPalette.Pair = (0x212120, 0xFFFFFF)
    static let bubble: SkinPalette.Pair = (0x30302F, 0xEDEDEB)
    static let text: SkinPalette.Pair = (0xF8F8F6, 0x151514)
    static let line: SkinPalette.Pair = (0x41413F, 0xDFDFDB)
    static let palette = SkinPalette(
        background: canvas, sidebar: canvas, rail: canvas, panel: surface, composer: canvas,
        border: line, ink: text, secondary: (0xB8B8B4, 0x686863), accent: Dawn.brandBlue, selection: bubble,
        success: (0x94CAA8, 0x255E40), warning: (0xE7B793, 0x8C472B), error: (0xFFAB96, 0xAC3420),
        button: Dawn.brandBlue, buttonInk: Dawn.onBrandBlue, ansiDark: SkinPalette.clearBlue.ansiDark, ansiLight: SkinPalette.clearBlue.ansiLight)
    static var body: Font { .system(size: TerminalTypography.readingSize(desk ? 17 : Dawn.desktop ? 19 : 17)) }
    static let accent = GuDuuBrand.orange
    static let radius: CGFloat = 18
    static let maxWidth: CGFloat = 840
    /// The Mac window: one labelled sidebar, a bar level with the window buttons, lists beside their details.
    /// iPhone and iPad never take this path. Catalyst draws 1 point as 0.77 pixel, so sizes look large here.
    static var desk: Bool { Dawn.desktop && active }
    static let sidebarWidth: CGFloat = 312, barHeight: CGFloat = 68, windowButtons: CGFloat = 112, listWidth: CGFloat = 460
    /// Settings pages beside the settings content, and the reading column of Feed, Library and the like.
    static let settingsWidth: CGFloat = 340
    static var pageWidth: CGFloat { 1100 }
    static var columnWidth: CGFloat { desk ? 1100 : maxWidth }
    static let sidebar: SkinPalette.Pair = (0x1D1D1C, 0xF1F1EE)
    static let selected: SkinPalette.Pair = (0x4A3018, 0xFFE6CC)
    static let row = Font.system(size: 18), barTitle = Font.system(size: 21, weight: .semibold)
    /// List and detail text: unchanged on phones, readable at desktop scale on the Mac.
    static func ui(_ size: CGFloat) -> Font { .system(size: desk ? min(18, size + 3) : size) }
    static let linkColor = Dawn.color((0x8FB4F0, 0x2A5A9E))
    /// Phones give the conversation almost the full screen width.
    @MainActor static var conversationMargin: CGFloat {
        let phone = UIDevice.current.userInterfaceIdiom == .phone
        return active && phone ? 15 : Dawn.readingMargin
    }
    static func labels(_ language: String) -> [String] {
        switch language {
        case "zh-Hant": ["聊天", "任務", "製作"]
        case "zh-Hans": ["聊天", "任務", "製作"]
        case "ja": ["チャット", "タスク", "作成"]
        case "ko": ["채팅", "작업", "만들기"]
        default: ["Chat", "Tasks", "Make"]
        }
    }
}

/// Only the loading surfaces tick. Keep the sweep outside the content at both
/// ends of the cycle so the reset is invisible, even on a wide desktop.
struct DuetSkeleton: View {
    static var enabled: Bool {
        #if targetEnvironment(macCatalyst)
        false
        #else
        Duet.active
        #endif
    }

    enum Layout { case history, reply, sessions, cards, connector }
    let layout: Layout
    let label: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    @Environment(\.colorScheme) private var scheme

    nonisolated static func needsHistory(switching: Bool, loading: Bool, hasContent: Bool, failed: Bool) -> Bool {
        switching || (loading && !hasContent && !failed)
    }

    nonisolated static func center(at seconds: TimeInterval) -> CGFloat {
        let fraction = seconds.truncatingRemainder(dividingBy: 1.75) / 1.75
        return -0.45 + min(fraction / 0.87, 1) * 1.9
    }

    var body: some View {
        placeholders
            .foregroundStyle(Dawn.color((0x494948, 0xD8D8D6)))
            .overlay {
                if !reduceMotion && phase == .active {
                    TimelineView(.animation(minimumInterval: 1.0 / 30)) { tick in
                        let x = Self.center(at: tick.date.timeIntervalSinceReferenceDate)
                        LinearGradient(colors: [.clear, .white.opacity(scheme == .dark ? 0.16 : 0.82), .clear],
                                       startPoint: UnitPoint(x: x - 0.31, y: 0.48),
                                       endPoint: UnitPoint(x: x + 0.31, y: 0.52))
                    }.mask(placeholders)
                }
            }
            .allowsHitTesting(false)
            .accessibilityElement(children: .ignore).accessibilityLabel(Text(label))
    }

    private func lines(_ lengths: [CGFloat]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(lengths.indices, id: \.self) { i in
                GeometryReader { box in
                    Capsule().frame(width: box.size.width * lengths[i])
                }.frame(height: 12)
            }
        }
    }

    private func bubble(_ widths: [CGFloat], width: CGFloat, own: Bool = false) -> some View {
        lines(widths).padding(.horizontal, 13).padding(.vertical, 17)
            .frame(maxWidth: width)
            .background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: Duet.radius))
            .padding(own ? .leading : .trailing, 42)
            .frame(maxWidth: .infinity, alignment: own ? .trailing : .leading)
    }

    private var latestPair: some View {
        VStack(spacing: 16) {
            bubble([0.94], width: 164, own: true)
            bubble([0.38, 0.95, 0.74, 0.51], width: 462)
        }
    }

    @ViewBuilder private var placeholders: some View {
        switch layout {
        case .history:
            ViewThatFits(in: .vertical) {
                VStack(spacing: 16) {
                    Capsule().frame(width: 96, height: 12)
                    bubble([0.95], width: 202, own: true)
                    bubble([0.96, 0.84, 0.56], width: 578)
                    latestPair
                }.fixedSize(horizontal: false, vertical: true)
                latestPair
            }.padding(.horizontal, Duet.conversationMargin)
        case .reply:
            bubble([0.94, 0.58], width: 254)
        case .sessions:
            VStack(spacing: 0) {
                ForEach([0.76, 0.58, 0.86], id: \.self) { length in
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 5).frame(width: 18, height: 16)
                        lines([length])
                    }.frame(height: 44)
                }
            }.padding(.horizontal, 12)
        case .cards:
            VStack(spacing: 12) {
                ForEach(0..<3) { i in
                    HStack(alignment: .top, spacing: 16) {
                        RoundedRectangle(cornerRadius: 12).frame(width: 40, height: 40)
                        lines([i == 1 ? 0.32 : 0.48, i == 2 ? 0.67 : 0.85])
                    }.padding(22).background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: 18))
                }
            }
        case .connector:
            lines([0.82, 0.47]).frame(maxWidth: 440)
        }
    }
}
