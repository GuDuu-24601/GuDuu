// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI

enum BrandTheme {
    // Matches the existing GuDuu Identity auth.css tokens.
    static let accent = Color(red: 50 / 255, green: 164 / 255, blue: 236 / 255)
    static let background = Color(red: 247 / 255, green: 248 / 255, blue: 250 / 255)
    static let heading = Color(red: 48 / 255, green: 52 / 255, blue: 59 / 255)
    static let body = Color(red: 63 / 255, green: 67 / 255, blue: 80 / 255)
    static let secondary = Color(red: 115 / 255, green: 121 / 255, blue: 134 / 255)
}

/// A skin is a complete colour set, each with a light and a dark variant. Light or dark
/// is chosen separately in Appearance. Saved on this device only.
/// J (white/gray + blue, owner decision 2026-12-14) is the default until the owner
/// picks the final default after trying the others.
enum Skin: String, CaseIterable, Identifiable, Sendable {
    case clearBlue = "j"
    case ink = "l"
    case classicGreen = "classic"
    static let standard = Skin.clearBlue
    var id: String { rawValue }
    var palette: SkinPalette {
        switch self {
        case .clearBlue: SkinPalette.clearBlue
        case .ink: SkinPalette.ink
        case .classicGreen: SkinPalette.classicGreen
        }
    }
    func name(_ language: String) -> String {
        let names: [String] = switch self {
        case .clearBlue: ["晴藍", "Clear Blue", "晴れ青", "맑은 파랑"]
        case .ink: ["墨白", "Ink", "墨", "먹색"]
        case .classicGreen: ["經典綠", "Classic Green", "クラシックグリーン", "클래식 그린"]
        }
        return names[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
}

/// Hex values are (dark, light).
struct SkinPalette: Sendable {
    typealias Pair = (UInt32, UInt32)
    let background, sidebar, rail, panel, composer, border, ink, secondary, accent, selection, success, warning, error, button, buttonInk: Pair
    /// 16 ANSI colours for the terminal in each appearance.
    let ansiDark: [UInt32], ansiLight: [UInt32]

    /// Palette J: enterprise white/gray surfaces with a blue accent.
    static let clearBlue = SkinPalette(
        background: (0x191B1F, 0xFFFFFF), sidebar: (0x121317, 0xF4F4F6), rail: (0x0E0F12, 0xEBECF0),
        panel: (0x22252B, 0xF4F5F7), composer: (0x202228, 0xFBFBFB), border: (0x2E3138, 0xE3E4E6),
        ink: (0xE3E4E8, 0x3F4350), secondary: (0xA0A3AB, 0x6B707C), accent: (0x4FA8EF, 0x1A73C2),
        selection: (0x1C3550, 0xE1F0FD), success: (0x3DB887, 0x2B8A5E), warning: (0xF5AB07, 0x9A6400),
        error: (0xE0686B, 0xC93B3E), button: (0x4FA8EF, 0x1A73C2), buttonInk: (0x061A2C, 0xFFFFFF),
        ansiDark: [0x2E3138, 0xE0686B, 0x3DB887, 0xF5AB07, 0x4FA8EF, 0xB39DFF, 0x56C8C0, 0xA0A3AB,
                   0x6B707C, 0xF08A8C, 0x6FD3A8, 0xFFC94D, 0x86C3F5, 0xCDBDFF, 0x8ADDD6, 0xE3E4E8],
        ansiLight: [0x3F4350, 0xC93B3E, 0x2B8A5E, 0x9A6400, 0x1A73C2, 0x6D28D9, 0x0E7490, 0x6B707C,
                    0x6B707C, 0xB02A2D, 0x1F7350, 0x7F5200, 0x135A99, 0x5B21B6, 0x0B5F75, 0x3F4350])

    /// Palette L: black, white and gray; green only for sending and completion.
    static let ink = SkinPalette(
        background: (0x0A0A0A, 0xFCFCFC), sidebar: (0x121212, 0xF5F5F5), rail: (0x070707, 0xEFEFEF),
        panel: (0x1A1A1A, 0xF2F2F2), composer: (0x141414, 0xFFFFFF), border: (0x2A2A2A, 0xEAEAEA),
        ink: (0xEDEDED, 0x0F0F0F), secondary: (0x9E9E9E, 0x666666), accent: (0x3DD68C, 0x0F7F4D),
        selection: (0x262626, 0xE4E4E4), success: (0x3DD68C, 0x0F7F4D), warning: (0xE8B04A, 0xA15C00),
        error: (0xF2726E, 0xCF2E2E), button: (0x3DD68C, 0x0F7F4D), buttonInk: (0x04140C, 0xFFFFFF),
        ansiDark: [0x1F1F1F, 0xF2726E, 0x3DD68C, 0xE8B04A, 0x6EA8FE, 0xC4A7FF, 0x5FD4D0, 0x9E9E9E,
                   0x4A4A4A, 0xF59A97, 0x7BE8B2, 0xF2C878, 0x9CC3FF, 0xD9C7FF, 0x8ADDD6, 0xEDEDED],
        ansiLight: [0x0F0F0F, 0xCF2E2E, 0x0F7F4D, 0xA15C00, 0x2563EB, 0x6D28D9, 0x0E7490, 0x666666,
                    0x666666, 0xB02525, 0x0A5E39, 0x7F4800, 0x1D4ED8, 0x5B21B6, 0x0B5F75, 0x0F0F0F])

    /// The green palette used before J, kept as a skin.
    static let classicGreen = SkinPalette(
        background: (0x0B0E0D, 0xF7F9F2), sidebar: (0x0F1311, 0xEEF1E8), rail: (0x080A09, 0xE6EAE0),
        panel: (0x131714, 0xFFFFFF), composer: (0x131714, 0xFFFFFF), border: (0x1F2621, 0xDDE1DB),
        ink: (0xE0E8E0, 0x1F3024), secondary: (0x93A196, 0x5B655F), accent: (0xA6F087, 0x366E30),
        selection: (0x1E3020, 0xE3EDDC), success: (0x7BD88F, 0x2E7D32), warning: (0xF5AB07, 0x9A6400),
        error: (0xFF947A, 0xAD291A), button: (0xA6F087, 0xA6F087), buttonInk: (0x0B0E0D, 0x0B0E0D),
        ansiDark: [0x1F2621, 0xFF947A, 0xA6F087, 0xF5C76B, 0x7FB8F5, 0xC4A7FF, 0x6FD8CF, 0x93A196,
                   0x4A564D, 0xFFB4A0, 0xC4F7AE, 0xFFDD99, 0xA6D0FA, 0xD9C7FF, 0x9BE6DF, 0xE0E8E0],
        ansiLight: [0x1F3024, 0xAD291A, 0x366E30, 0x9A6400, 0x1F5FA8, 0x6D28D9, 0x0E7490, 0x5B655F,
                    0x5B655F, 0x8E2014, 0x2A5A25, 0x7F5200, 0x174A85, 0x5B21B6, 0x0B5F75, 0x1F3024])
}

/// The selected skin. Views read colours through `TerminalTheme`, so reading a colour
/// in a view body subscribes that view to skin changes: switching repaints at once
/// without rebuilding screens or losing the signed-in state.
@Observable
final class SkinStore: @unchecked Sendable {
    static let shared = SkinStore()
    static let key = "guduu.skin"
    private let defaults: UserDefaults
    private var selection: Skin?
    private static let layoutKey = "guduu.paper.layout"
    private var paperLayout: String
    var usesDuet: Bool { usesPaper && paperLayout == "duet" }
    func selectDuet() {
        defaults.removeObject(forKey: Self.key)
        defaults.set("duet", forKey: Self.layoutKey)
        paperLayout = "duet"
        selection = nil
    }
    // A missing override uses the mobile paper layout. Explicit choices always win,
    // including a user choosing Clear Blue again through the existing native action.
    var usesPaper: Bool { selection == nil }
    var skin: Skin {
        get { selection ?? .standard }
        set {
            defaults.set(newValue.rawValue, forKey: Self.key)
            selection = newValue
        }
    }
    func restorePaper() {
        defaults.set("dawn", forKey: Self.layoutKey)
        paperLayout = "dawn"
        defaults.removeObject(forKey: Self.key)
        selection = nil
    }
    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        paperLayout = defaults.string(forKey: Self.layoutKey) ?? "duet"
        selection = defaults.string(forKey: Self.key).flatMap(Skin.init(rawValue:))
    }
}

enum TerminalTheme {
    private static func adaptive(_ pair: SkinPalette.Pair) -> Color {
        Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? rgb(pair.0) : rgb(pair.1) })
    }
    static func rgb(_ hex: UInt32) -> UIColor {
        UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255, blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
    static var palette: SkinPalette { Duet.active ? Duet.palette : Dawn.active ? Dawn.palette : SkinStore.shared.skin.palette }
    static var background: Color { adaptive(palette.background) }
    /// Conversation list and other secondary columns.
    static var sidebar: Color { adaptive(palette.sidebar) }
    /// The narrow navigation rail beside the sidebar.
    static var rail: Color { adaptive(palette.rail) }
    static var panel: Color { adaptive(palette.panel) }
    /// Input fields and cards that sit on the page.
    static var composer: Color { adaptive(palette.composer) }
    static var border: Color { adaptive(palette.border) }
    static var ink: Color { adaptive(palette.ink) }
    static var secondary: Color { adaptive(palette.secondary) }
    static var accent: Color { adaptive(palette.accent) }
    /// Unread, current and AI marks. Orange is too light for small text, so labels stay in ink.
    static var highlight: Color { Dawn.active ? GuDuuBrand.orange : accent }
    static var selection: Color { adaptive(palette.selection) }
    static var success: Color { adaptive(palette.success) }
    static var warning: Color { adaptive(palette.warning) }
    static var error: Color { adaptive(palette.error) }
    static var button: Color { adaptive(palette.button) }
    static var buttonInk: Color { adaptive(palette.buttonInk) }
}

/// Unframed line icons match the sidebar; the invisible touch target stays 44pt.
/// Primary actions (send/record/confirm) retain their own semantic emphasis.
struct TerminalControlIcon: View {
    let symbol: String
    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: symbol == "xmark" ? 14 : symbol == "plus" ? 16 : 18, weight: .regular))
            .foregroundStyle(TerminalTheme.ink.opacity(0.85))
            .frame(width: 44, height: 44)
            .contentShape(Rectangle())
    }
}

struct TerminalControlStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .opacity(configuration.isPressed ? (Dawn.active ? 0.6 : 0.5) : 1)
            .opacity(enabled ? 1 : 0.35)
    }
}

/// Text actions use the same rhythm as icon controls, with semantic primary/destructive colors.
struct TerminalActionStyle: ButtonStyle {
    var primary = false
    /// Inside a conversation card: Duet buttons share the card's width, the quiet one is outlined.
    var card = false
    private var fills: Bool { card && Duet.active }
    /// A main button that cannot be used yet is gray with readable text, not a faded blue.
    private var resting: Bool { fills && primary && !enabled }
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        let destructive = configuration.role == .destructive
        if Dawn.active {
            configuration.label.font(fills ? .body.weight(.medium) : Duet.desk ? Duet.row.weight(.medium) : primary ? Dawn.pill : Dawn.label)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 14).padding(.vertical, fills ? 4 : 0)
                .frame(maxWidth: fills ? .infinity : nil, minHeight: 44)
                .foregroundStyle(destructive ? TerminalTheme.error : resting ? TerminalTheme.secondary : primary ? TerminalTheme.buttonInk : TerminalTheme.ink)
                .background(resting ? TerminalTheme.selection : primary && !destructive ? TerminalTheme.button : fills ? .clear : Dawn.color(Dawn.chip),
                            in: RoundedRectangle(cornerRadius: 22))
                .overlay {
                    if fills && (!primary || destructive) {
                        RoundedRectangle(cornerRadius: 22).strokeBorder(TerminalTheme.border, lineWidth: 1)
                    }
                }
                .contentShape(RoundedRectangle(cornerRadius: 22))
                .opacity(enabled || resting ? (configuration.isPressed ? 0.6 : 1) : 0.35)
        } else {
            configuration.label
                .font(.system(size: 14, weight: .medium))
                .padding(.horizontal, 14).frame(minHeight: 44)
                .foregroundStyle(destructive ? TerminalTheme.error : primary ? TerminalTheme.buttonInk : TerminalTheme.ink)
                .background(primary && !destructive ? TerminalTheme.button : TerminalTheme.ink.opacity(0.05),
                            in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(TerminalTheme.ink.opacity(primary ? 0 : 0.09), lineWidth: 1))
                .overlay(RoundedRectangle(cornerRadius: 12)
                    .fill(TerminalTheme.ink.opacity(configuration.isPressed ? 0.08 : 0)))
                .opacity(enabled ? 1 : 0.35)
        }
    }
}

/// Catalyst's iPad-compatible layout renders points smaller on a Mac display.
/// Compensate reading sizes without scaling the window, icons or touch targets.
enum TerminalTypography {
    static func readingSize(_ size: CGFloat) -> CGFloat {
        #if targetEnvironment(macCatalyst)
        return (size * 1.28).rounded(.toNearestOrAwayFromZero)
        #else
        return size
        #endif
    }
}

/// Shared editing surface for conversations, discovery and the idea inbox.
/// Text levels inside conversation cards. Duet: title headline, body subheadline, secondary footnote,
/// all Dynamic Type. Other skins keep the earlier fixed sizes passed as `legacy`.
enum ChatCardFont {
    static func title(_ legacy: CGFloat = 16) -> Font { Duet.active ? .headline : .system(size: legacy, weight: .semibold) }
    static func body(_ legacy: CGFloat = 14, weight: Font.Weight = .regular) -> Font {
        Duet.active ? .subheadline.weight(weight) : .system(size: legacy, weight: weight)
    }
    static func meta(_ legacy: CGFloat = 12, mono: Bool = false) -> Font {
        Duet.active ? .footnote : .system(size: legacy, design: mono ? .monospaced : .default)
    }
    static var caption: Font { Duet.active ? .footnote : .caption }
    /// What the card is about, such as a letter's text: the same size as the conversation.
    static var content: Font { Duet.active ? .body : .system(size: TerminalTypography.readingSize(15)) }
}

/// The top line of a conversation card: what kind of card this is, with copy in the corner.
struct ChatCardHeader: View {
    let title: String
    let symbol: String
    var copy: String?
    var body: some View {
        HStack(spacing: 9) {
            Image(systemName: symbol).font(.system(size: 16)).foregroundStyle(TerminalTheme.ink).frame(width: 22, alignment: .leading).accessibilityHidden(true)
            Text(title).font(.subheadline).foregroundStyle(TerminalTheme.secondary).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 0)
            if let copy, !copy.isEmpty {
                CopyButton(value: copy).padding(.vertical, -12).padding(.trailing, -13)
            }
        }.frame(minHeight: 22)
    }
}

/// The gray well inside a card that holds the content being reviewed.
struct ChatCardInset<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 11) { content }
            .font(ChatCardFont.content)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 15).padding(.vertical, 14)
            .background(Duet.active ? TerminalTheme.selection.opacity(0.72) : TerminalTheme.ink.opacity(0.045),
                        in: RoundedRectangle(cornerRadius: 14))
    }
}

/// Text to review inside a card. Only long text gets its own scrolling area, so short text leaves no gap.
struct ChatCardText: View {
    let text: String
    static func scrolls(_ text: String) -> Bool {
        // Wide characters fill about 20 to a line on a phone, Latin letters about 36.
        text.split(separator: "\n", omittingEmptySubsequences: false)
            .reduce(0) { $0 + 1 + $1.unicodeScalars.reduce(0) { $0 + ($1.value > 0x2E7F ? 9 : 5) } / 181 } > 10
    }
    var body: some View {
        let content = Text(text).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
            .conversationText().frame(maxWidth: .infinity, alignment: .leading)
        if Self.scrolls(text) { ScrollView { content }.frame(height: 220) } else { content }
    }
}

/// Card buttons share one row in equal widths; labels that do not fit stack instead.
struct ChatCardActions<Content: View>: View {
    @ViewBuilder var content: () -> Content
    var body: some View {
        if Duet.active {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 9, content: content)
                VStack(spacing: 9, content: content)
            }.padding(.top, 2)
        } else {
            HStack { Spacer(); content() }
        }
    }
}

/// The one copy control in conversations: a quiet icon that confirms with a check mark.
struct CopyButton: View {
    let value: String
    var label: String?
    var size: CGFloat = 15
    @State private var copied = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var body: some View {
        Button { UIPasteboard.general.string = value; copied = true } label: {
            Image(systemName: copied ? "checkmark" : "square.on.square").font(.system(size: size))
                .contentTransition(.symbolEffect(.replace))
                .foregroundStyle(copied ? TerminalTheme.success : TerminalTheme.secondary)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }.buttonStyle(TerminalControlStyle())
            .sensoryFeedback(.success, trigger: copied) { _, now in now }
            .accessibilityLabel(copied ? ConversationCopy.text("Copied", language: language)
                                       : label ?? SocialCopy.text("Copy message", language: language))
            .accessibilityIdentifier("chat.copy")
            .task(id: copied) { if copied { try? await Task.sleep(for: .seconds(1.6)); copied = false } }
    }
}

extension View {
    /// Conversation text is not selectable by touch: holding it opens the petal menu, and every
    /// message has a copy button. A Mac pointer still selects text by dragging.
    @ViewBuilder func conversationText() -> some View {
        #if targetEnvironment(macCatalyst)
        textSelection(.enabled)
        #else
        self
        #endif
    }
}

struct PersonalComposerField: View {
    let placeholder: String
    @Binding var text: String
    var focused: FocusState<Bool>.Binding
    var body: some View {
        TextField(placeholder, text: $text, axis: .vertical)
            .lineLimit(1...6).font(Duet.active ? .system(size: TerminalTypography.readingSize(17)) : .system(size: TerminalTypography.readingSize(16)))
            .textInputAutocapitalization(.sentences)
            .focused(focused).padding(.vertical, 12)
    }
}

struct PersonalComposerRow<Content: View>: View {
    @ViewBuilder var content: () -> Content
    var body: some View {
        HStack(alignment: .bottom, spacing: 0, content: content)
            .padding(4).frame(maxWidth: .infinity)
    }
}

struct PersonalComposerSurface: ViewModifier {
    var focused: Bool
    func body(content: Content) -> some View {
        if Duet.active {
            content.frame(minHeight: 52)
                .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 27))
                .overlay(RoundedRectangle(cornerRadius: 27).strokeBorder(TerminalTheme.border, lineWidth: 1))
                .shadow(color: Color.black.opacity(0.035), radius: 6, y: 3)
        } else if Dawn.active {
            content.frame(minHeight: Dawn.dock)
                .background(Dawn.color(Dawn.cream).opacity(0.92), in: RoundedRectangle(cornerRadius: Dawn.dock / 2))
                .overlay(RoundedRectangle(cornerRadius: Dawn.dock / 2).strokeBorder(Dawn.color(Dawn.cream), lineWidth: 1))
                .shadow(color: Dawn.color(Dawn.shade).opacity(0.10), radius: 18, y: 6)
        } else {
            // Palette J: a near-white field with a hairline border that turns blue on focus.
            content.background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 14))
                .overlay(RoundedRectangle(cornerRadius: 14)
                    .strokeBorder(focused ? TerminalTheme.accent.opacity(0.55) : TerminalTheme.border, lineWidth: 1))
        }
    }
}

struct PersonalComposerAction: View {
    var symbol = "arrow.up"
    var enabled: Bool
    var body: some View {
        Image(systemName: symbol).font(.system(size: symbol == "stop.fill" ? 13 : 17, weight: .semibold))
            .foregroundStyle(enabled ? TerminalTheme.buttonInk : TerminalTheme.ink.opacity(0.3))
            .frame(width: 36, height: 36)
            .background(enabled ? TerminalTheme.button : TerminalTheme.ink.opacity(0.05), in: RoundedRectangle(cornerRadius: Dawn.active ? 22 : 10))
            .frame(width: 44, height: 44)
    }
}


/// Common section identity for Feed, Ideas and Goals.
/// Keeps the first row of a page clear of the top bar's fade.
let pageTopMargin: CGFloat = 36
/// A page's own controls, shown in the app's top bar beside Settings instead of in a title row.
private struct PageBar {
    var options: AnyView?
    /// Controls of the item shown beside a list on the Mac. Present only while both columns are visible.
    var detail: AnyView?
    /// Where the detail column starts.
    var split: CGFloat = Duet.listWidth
}
private struct PageBarKey: PreferenceKey {
    static var defaultValue: PageBar { PageBar() }
    static func reduce(value: inout PageBar, nextValue: () -> PageBar) {
        let next = nextValue()
        value = PageBar(options: value.options ?? next.options, detail: value.detail ?? next.detail, split: value.detail == nil ? next.split : value.split)
    }
}
extension View {
    func pageOptions<Options: View>(@ViewBuilder _ options: () -> Options) -> some View {
        let view = AnyView(options())
        return transformPreference(PageBarKey.self) { $0.options = view }
    }
    func pageDetail<Controls: View>(at split: CGFloat = Duet.listWidth, @ViewBuilder _ controls: () -> Controls) -> some View {
        let view = AnyView(controls())
        return transformPreference(PageBarKey.self) { $0.detail = view; $0.split = split }
    }
    /// Places the current page's controls in the top bar. In the Duet skin they share one capsule
    /// with `always`, the control every page has; `fallback` fills in where a page has none of its own.
    /// `plain` drops the capsule and uses the Mac's lower bar.
    func showsPageOptions<Fallback: View, Always: View>(plain: Bool = false, @ViewBuilder fallback: @escaping () -> Fallback,
                                                        @ViewBuilder always: @escaping () -> Always) -> some View {
        overlayPreferenceValue(PageBarKey.self, alignment: .topTrailing) { page in
            let options = page.options, detail = page.detail
            if plain {
                    let bar = HStack(spacing: 2) {
                        always()
                        if let options { options } else { fallback() }
                    }.frame(height: Duet.barHeight).padding(.trailing, detail == nil ? 16 : 8)
                    if let detail {
                        HStack(alignment: .top, spacing: 0) {
                            bar.frame(width: page.split, alignment: .trailing)
                            Rectangle().fill(TerminalTheme.border).frame(width: 1).allowsHitTesting(false)
                            Spacer(minLength: 0)
                            detail.frame(height: Duet.barHeight).padding(.trailing, 16)
                        }
                    } else { bar }
            } else if Duet.active {
                HStack(spacing: 0) {
                    if let options { options } else { fallback() }
                    always()
                }.topBarCapsule().frame(height: 82).padding(.trailing, 16)
            } else if let options {
                options.frame(height: 78).padding(.trailing, 14)
            }
        }
    }
    /// Joins neighbouring `topBarControl`s in one capsule in Duet; other skins keep separate circles.
    @ViewBuilder func topBarCapsule() -> some View {
        if Duet.active {
            background(TerminalTheme.background, in: Capsule())
                .overlay(Capsule().strokeBorder(TerminalTheme.border, lineWidth: 0.8).allowsHitTesting(false))
                .shadow(color: Color.black.opacity(0.055), radius: 5, y: 3)
        } else { self }
    }
    /// One control in the top bar: inside the shared capsule in Duet, a circle of its own elsewhere.
    @ViewBuilder func topBarControl() -> some View {
        if Duet.active { frame(width: 46, height: 46).contentShape(Rectangle()) } else { dawnCircle() }
    }
}
/// The page's "more" button. Its last item explains the page, in place of a help mark beside a title.
struct PageOptionsMenu<Items: View>: View {
    let title: String
    let label: String
    let help: String
    @ViewBuilder let items: () -> Items
    @State private var showsHelp = false
    private var language: String { AuthCopy.language }
    var body: some View {
        GuDuuMenu {
            items()
            Button { showsHelp = true } label: { Label(AuthCopy.interface("About this feature", language: language), systemImage: "questionmark.circle") }
        } label: { TerminalControlIcon(symbol: "ellipsis") }
            .buttonStyle(TerminalControlStyle()).topBarControl().accessibilityLabel(label)
            .guduuDialog(title, isPresented: $showsHelp) {
                Button(AuthCopy.interface("OK", language: language)) { showsHelp = false }
            } message: { Text(help) }
    }
}

/// Shared help affordance: tap/keyboard opens a popover; pointer hover uses native help.
/// Keep errors, current availability, prices and consent outside this component.
struct FeatureHelp: View {
    let text: String
    var title: String = AuthCopy.interface("About this feature", language: AuthCopy.language)
    @State private var presented = false
    var body: some View {
        Button { presented.toggle() } label: {
            Image(systemName: "info.circle")
                .font(.system(size: 15, weight: .regular))
                .foregroundStyle(TerminalTheme.ink.opacity(0.55))
                .frame(width: 32, height: 32).contentShape(Rectangle())
        }
        .buttonStyle(.plain).guduuHelp(text)
        .accessibilityLabel(title).accessibilityHint(text)
        .guduuPopover(isPresented: $presented) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(title).font(.headline)
                    Spacer()
                    Button { presented = false } label: { Image(systemName: "xmark").frame(width: 32, height: 32) }
                        .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("Close help", language: AuthCopy.language))
                }
                ScrollView {
                    Text(text).font(.system(size: 15)).lineSpacing(5)
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }.fixedSize(horizontal: false, vertical: true)
            }
            .padding(18).frame(width: 340)
            .foregroundStyle(TerminalTheme.ink)
        }
    }
}

struct FeatureHelpRow: View {
    let title: String
    let text: String
    var body: some View {
        HStack(spacing: 4) {
            Text(title).font(.subheadline).foregroundStyle(.secondary)
            FeatureHelp(text: text, title: title)
        }
    }
}

extension View {
    @ViewBuilder func conversationActionSurface() -> some View {
        if Duet.active { chatCard() } else {
            self
                .padding(Dawn.active ? 14 : 12)
                .dawnCard(legacyRadius: 10)
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.accent.opacity(Dawn.active ? 0 : 0.28), lineWidth: 1))
        }
    }

    /// The one card surface in a conversation. Duet: the reply column's full width, 16-point padding,
    /// panel fill, the Duet radius and hairline. Other skins keep the card's earlier look.
    @ViewBuilder func chatCard(legacyRadius: CGFloat = 12, legacyPadding: CGFloat = 16, legacyStroke: Bool = true,
                               legacyMaxWidth: CGFloat = .infinity) -> some View {
        if Duet.active {
            self.frame(maxWidth: .infinity, alignment: .leading).padding(16)
                .dawnCard()
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            self.padding(legacyPadding).frame(maxWidth: legacyMaxWidth, alignment: .leading)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: legacyRadius))
                .overlay(RoundedRectangle(cornerRadius: legacyRadius).strokeBorder(TerminalTheme.ink.opacity(legacyStroke ? 0.12 : 0)))
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// Shared indeterminate loading signal. Never represents completion percentage.
/// The caller owns request state; this view never starts or retries work.
/// A problem, said calmly: a small amber mark, text in the page's own ink and the step that helps.
/// Boxed for a whole page or the app; plain inside a card or beside the field it is about.
struct GuDuuNotice<Actions: View>: View {
    let text: String
    var title: String?
    var boxed = false
    var symbol = "exclamationmark.circle"
    var onClose: (() -> Void)?
    @ViewBuilder var actions: Actions
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: boxed ? 10 : 6) {
            Image(systemName: symbol).font(.system(size: boxed ? 15 : 12, weight: .medium))
                .foregroundStyle(TerminalTheme.warning).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 8) {
                VStack(alignment: .leading, spacing: 4) {
                    if let title { Text(title).font(.system(size: 15, weight: .semibold)).foregroundStyle(TerminalTheme.ink) }
                    Text(text).font(.system(size: boxed ? 14 : 13))
                        .foregroundStyle(boxed && title == nil ? TerminalTheme.ink : TerminalTheme.ink.opacity(0.7))
                        .fixedSize(horizontal: false, vertical: true)
                }
                if Actions.self != EmptyView.self {
                    HStack(spacing: 20) { actions }.buttonStyle(.plain)
                        .font(.system(size: 14, weight: .semibold)).foregroundStyle(TerminalTheme.accent)
                }
            }.frame(maxWidth: boxed ? .infinity : nil, alignment: .leading)
            if let onClose {
                Button(action: onClose) { Image(systemName: "xmark").font(.system(size: 12, weight: .medium)).frame(width: 32, height: 32).contentShape(Rectangle()) }
                    .buttonStyle(.plain).foregroundStyle(TerminalTheme.secondary)
                    .accessibilityLabel(AuthCopy.interface("Close", language: AuthCopy.language))
            }
        }
        .multilineTextAlignment(.leading)
        .padding(.horizontal, boxed ? 14 : 0).padding(.vertical, boxed ? 12 : 0)
        .background { if boxed { RoundedRectangle(cornerRadius: 14).fill(TerminalTheme.panel)
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(TerminalTheme.border, lineWidth: 0.8)) } }
        .accessibilityElement(children: .contain)
    }
}
extension GuDuuNotice where Actions == EmptyView {
    init(_ text: String, boxed: Bool = false) { self.init(text: text, boxed: boxed) { EmptyView() } }
}

struct TerminalLoading: View {
    private let label: String?
    private let showsLabel: Bool
    private let color: Color
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    init(_ label: String? = nil, showsLabel: Bool = true, color: Color = TerminalTheme.accent) {
        self.label = label
        self.showsLabel = showsLabel
        self.color = color
    }
    private var accessibleLabel: String {
        label ?? (AuthCopy.text("dictionary.BrandTheme.1", language: AuthCopy.languages.contains(language) ? language : "en"))
    }
    var body: some View {
        HStack(spacing: 10) {
            TimelineView(.animation(minimumInterval: 0.18, paused: reduceMotion || scenePhase != .active)) { context in
                let step = Int(context.date.timeIntervalSinceReferenceDate / 0.18) % 8
                HStack(spacing: 3) {
                    ForEach(0..<4) { index in
                        RoundedRectangle(cornerRadius: 1)
                            .fill(color.opacity(reduceMotion || index == (step < 4 ? step : 7 - step) ? 1 : 0.18))
                            .frame(width: 5, height: 12)
                    }
                }.frame(width: 29, height: 16)
            }
            if showsLabel, let label, !label.isEmpty {
                Text(label).font(.system(size: 13)).foregroundStyle(TerminalTheme.ink.opacity(0.6))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }.frame(minHeight: 20)
            .accessibilityElement(children: .ignore).accessibilityLabel(accessibleLabel)
    }
}

private struct TerminalRefreshModifier: ViewModifier {
    let action: @MainActor @Sendable () async -> Void
    @State private var refreshing = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    func body(content: Content) -> some View {
        content.scrollBounceBehavior(.always).refreshable {
            guard !refreshing else { return }
            refreshing = true
            defer { refreshing = false }
            await action()
        }.overlay(alignment: .top) {
            if refreshing {
                TerminalLoading(AuthCopy.text("dictionary.BrandTheme.2", language: AuthCopy.languages.contains(language) ? language : "en"))
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .background(TerminalTheme.background, in: Capsule())
                    .padding(.top, 8).allowsHitTesting(false)
            }
        }
    }
}
extension View {
    func terminalRefreshable(action: @escaping @MainActor @Sendable () async -> Void) -> some View {
        modifier(TerminalRefreshModifier(action: action))
    }
}

#if DEBUG
/// Offline visual fixture: no account reads, writes, or model calls.
struct TerminalLoadingPreview: View {
    @State private var refreshing = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 32) {
                Text("載入與刷新").font(.title2.weight(.semibold))
                TerminalLoading("正在讀取目標…")
                TerminalLoading("正在同步點子…")
                TerminalLoading("正在分析並整理待辦事項…")
                Button {} label: {
                    HStack { TerminalLoading(color: TerminalTheme.buttonInk); Text("儲存中…") }
                }.buttonStyle(TerminalActionStyle(primary: true))
                TerminalActivity(command: "send_message", label: "傳送中…")
                if refreshing { TerminalLoading("正在重新整理…") }
                Button("示範刷新") { refreshing.toggle() }.buttonStyle(TerminalActionStyle())
                Text("下拉也可檢查刷新；此頁不會連接服務。").font(.footnote)
            }.padding(32).frame(maxWidth: 640, alignment: .leading).frame(maxWidth: .infinity)
        }.terminalRefreshable { try? await Task.sleep(for: .seconds(3)) }
            .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
    }
}
#endif
