// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit

// GuDuu's own pop-up surfaces: dialogs, right-click menus, drop-down menus and pickers.
// They draw with the active skin instead of the system alert and menu chrome. Each one is
// hosted in a transparent window above the scene, so a menu action that opens a sheet is
// never blocked by a presentation that is still being dismissed.
// System sheets that must stay native (share, files, photos, sign-in) are not replaced.

enum GuDuuPopupLayout {
    static let margin: CGFloat = 8
    static let gap: CGFloat = 4

    /// Places a pop-up of `size` beside `anchor` (a click point or a control's frame) inside
    /// `bounds`: below and leading-aligned when it fits, otherwise above, always kept inside.
    static func origin(anchor: CGRect, size: CGSize, bounds: CGRect) -> CGPoint {
        let minX = bounds.minX + margin, maxX = max(minX, bounds.maxX - margin - size.width)
        let minY = bounds.minY + margin, maxY = max(minY, bounds.maxY - margin - size.height)
        var x = anchor.minX
        if x + size.width > bounds.maxX - margin { x = anchor.maxX - size.width }
        var y = anchor.maxY + gap
        if y + size.height > bounds.maxY - margin, anchor.minY - gap - size.height >= minY {
            y = anchor.minY - gap - size.height
        }
        return CGPoint(x: min(max(x, minX), maxX), y: min(max(y, minY), maxY))
    }

    @MainActor static var rowHeight: CGFloat { UIDevice.current.userInterfaceIdiom == .phone ? 44 : 32 }
}

// MARK: - Public modifiers and views

extension View {
    /// GuDuu dialog in place of `.alert` and `.confirmationDialog`. Buttons keep their roles:
    /// destructive buttons are drawn in the error colour, cancel buttons as secondary.
    func guduuDialog<A: View, M: View>(_ title: Text, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                                      @ViewBuilder actions: () -> A, @ViewBuilder message: () -> M) -> some View {
        modifier(GuDuuDialogModifier(title: title, isPresented: isPresented, actions: actions(), message: message()))
    }
    func guduuDialog<A: View>(_ title: Text, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                             @ViewBuilder actions: () -> A) -> some View {
        guduuDialog(title, isPresented: isPresented, actions: actions, message: { EmptyView() })
    }
    func guduuDialog<A: View, M: View>(_ titleKey: LocalizedStringKey, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                                      @ViewBuilder actions: () -> A, @ViewBuilder message: () -> M) -> some View {
        guduuDialog(Text(titleKey), isPresented: isPresented, actions: actions, message: message)
    }
    func guduuDialog<A: View>(_ titleKey: LocalizedStringKey, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                             @ViewBuilder actions: () -> A) -> some View {
        guduuDialog(Text(titleKey), isPresented: isPresented, actions: actions, message: { EmptyView() })
    }
    func guduuDialog<S: StringProtocol, A: View, M: View>(_ title: S, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                                                         @ViewBuilder actions: () -> A, @ViewBuilder message: () -> M) -> some View {
        guduuDialog(Text(title), isPresented: isPresented, actions: actions, message: message)
    }
    func guduuDialog<S: StringProtocol, A: View>(_ title: S, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                                                @ViewBuilder actions: () -> A) -> some View {
        guduuDialog(Text(title), isPresented: isPresented, actions: actions, message: { EmptyView() })
    }

    func guduuDialog<S: StringProtocol, T, A: View, M: View>(_ title: S, isPresented: Binding<Bool>, titleVisibility: Visibility = .automatic,
                                                            presenting data: T?, @ViewBuilder actions: (T) -> A,
                                                            @ViewBuilder message: (T) -> M) -> some View {
        guduuDialog(Text(title), isPresented: Binding(get: { isPresented.wrappedValue && data != nil }, set: { isPresented.wrappedValue = $0 }),
                    actions: { if let data { actions(data) } }, message: { if let data { message(data) } })
    }

    /// GuDuu right-click menu (long press on touch screens) in place of `.contextMenu`.
    /// `touch: false` leaves a finger's long press to whatever is underneath, such as the petal menu.
    func guduuContextMenu<Items: View>(isEnabled: Bool = true, touch: Bool = true, @ViewBuilder _ items: () -> Items) -> some View {
        modifier(GuDuuContextMenuModifier(enabled: isEnabled, touch: touch, items: items()))
    }

    /// A GuDuu card anchored to this view, in place of `.popover`.
    func guduuPopover<Card: View>(isPresented: Binding<Bool>, @ViewBuilder content: () -> Card) -> some View {
        let card = content()
        return background(GuDuuPopupHost(isPresented: isPresented.wrappedValue, dim: false,
                                  dismiss: { isPresented.wrappedValue = false }) { anchor in
            GuDuuAnchoredLayout(anchor: anchor) { GuDuuSurface { card } }
        })
    }
}

/// GuDuu drop-down menu in place of `Menu`.
struct GuDuuMenu<Items: View, MenuLabel: View>: View {
    private let items: () -> Items
    private let label: () -> MenuLabel
    private let scrolls: Bool
    @State private var open = false

    init(scrolls: Bool = false, @ViewBuilder content: @escaping () -> Items, @ViewBuilder label: @escaping () -> MenuLabel) {
        items = content
        self.label = label
        self.scrolls = scrolls
    }

    var body: some View {
        Button { open = true } label: { label() }
            .background(GuDuuPopupHost(isPresented: open, dim: false, dismiss: { open = false }) { anchor in
                GuDuuAnchoredLayout(anchor: anchor) { GuDuuMenuCard(dismiss: { open = false }, scrolls: scrolls) { items() } }
            })
            .accessibilityAddTraits(.isButton)
    }
}

/// GuDuu selection drop-down in place of a menu-style `Picker`.
struct GuDuuPicker<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let options: [(value: Value, label: String)]
    var showsTitle = false

    init(_ title: String, selection: Binding<Value>, options: [(value: Value, label: String)], showsTitle: Bool = false) {
        self.title = title
        _selection = selection
        self.options = options
        self.showsTitle = showsTitle
    }

    var body: some View {
        HStack(spacing: 10) {
            if showsTitle { Text(title).foregroundStyle(TerminalTheme.ink); Spacer(minLength: 8) }
            GuDuuMenu(scrolls: options.count > 16) {
                ForEach(options.indices, id: \.self) { index in
                    GuDuuPickerRow { selection = options[index].value } label: {
                        HStack(spacing: 8) {
                            Text(options[index].label)
                            Spacer(minLength: 12)
                            if options[index].value == selection {
                                Image(systemName: "checkmark").font(.system(size: 11, weight: .semibold)).accessibilityHidden(true)
                            }
                        }
                        .accessibilityAddTraits(options[index].value == selection ? .isSelected : [])
                    }
                }
            } label: {
                HStack(spacing: 5) {
                    Text(options.first { $0.value == selection }?.label ?? "—").lineLimit(1)
                    Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
                }
                .foregroundStyle(TerminalTheme.accent)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(title)
            .accessibilityValue(options.first { $0.value == selection }?.label ?? "")
        }
    }
}

/// A picker option that closes its menu itself: assistive presses run a Button's action
/// without going through the menu item style, so the style alone cannot close the menu.
private struct GuDuuPickerRow<Label: View>: View {
    let action: () -> Void
    @ViewBuilder let label: Label
    @Environment(\.guduuPopupDismiss) private var dismissPopup
    var body: some View { Button { dismissPopup.close(); action() } label: { label } }
}

/// Closes the pop-up that holds the reading view; only ever called on the main actor.
struct GuDuuPopupCloser: @unchecked Sendable { var close: () -> Void = {} }
private struct GuDuuPopupDismissKey: EnvironmentKey { static let defaultValue = GuDuuPopupCloser() }
extension EnvironmentValues {
    var guduuPopupDismiss: GuDuuPopupCloser {
        get { self[GuDuuPopupDismissKey.self] }
        set { self[GuDuuPopupDismissKey.self] = newValue }
    }
}

/// One GuDuu button inside a pop-up row, reported upward so the row wrapper (which sits
/// outside the Button) can stand in for it with assistive technology.
struct GuDuuPress: Equatable, @unchecked Sendable {
    /// Refreshed on every render of the button, so the stand-in always runs the current action.
    final class Latest {
        var activate: () -> Void = {}
    }
    let latest: Latest
    let enabled: Bool
    static func == (a: Self, b: Self) -> Bool { a.latest === b.latest && a.enabled == b.enabled }
}
struct GuDuuPressKey: PreferenceKey {
    static let defaultValue: [GuDuuPress] = []
    static func reduce(value: inout [GuDuuPress], nextValue: () -> [GuDuuPress]) { value += nextValue() }
}

/// Wraps every top-level row of a pop-up. A row holding exactly one GuDuu button is presented
/// to assistive technology as a stand-in button that closes the pop-up and then runs the
/// original action, the same as a click. Before iOS 18 rows are left as they are.
struct GuDuuAssistiveRows<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        if #available(iOS 18.0, *) {
            ForEach(subviews: content) { GuDuuAssistiveRow(row: $0) }
        } else {
            content
        }
    }
}

private struct GuDuuAssistiveRow<Row: View>: View {
    let row: Row
    @State private var press: GuDuuPress?
    var body: some View {
        // A Button's own accessibility element always runs its action directly, so a row
        // holding one GuDuu button is hidden from assistive technology and an invisible
        // stand-in button underneath it (mouse and touch land on the real row above) goes
        // through the same close-then-run path as a click.
        ZStack {
            if let press {
                // The style's label only renders inside its own Button, so the stand-in shows
                // a copy of the whole row; it sits underneath and is all but transparent.
                Button { press.latest.activate() } label: {
                    row.transformPreference(GuDuuPressKey.self) { $0 = [] }
                }
                .buttonStyle(.plain)
                .disabled(!press.enabled)
                .opacity(0.011)
            }
            row.accessibilityHidden(press != nil)
        }
        .onPreferenceChange(GuDuuPressKey.self) { presses in
            MainActor.assumeIsolated { press = presses.count == 1 ? presses[0] : nil }
        }
        .transformPreference(GuDuuPressKey.self) { $0 = [] }
    }
}

/// Presents the system share sheet once a GuDuu menu has closed; sharing itself stays native.
@MainActor enum GuDuuShare {
    static func present(_ items: [Any]) {
        DispatchQueue.main.async {
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
                .first { $0.activationState == .foregroundActive }
            guard let window = scene?.windows.first(where: \.isKeyWindow) ?? scene?.windows.first,
                  var top = window.rootViewController else { return }
            while let next = top.presentedViewController { top = next }
            let sheet = UIActivityViewController(activityItems: items, applicationActivities: nil)
            sheet.popoverPresentationController?.sourceView = top.view
            sheet.popoverPresentationController?.sourceRect = CGRect(x: top.view.bounds.midX, y: top.view.bounds.midY, width: 1, height: 1)
            top.present(sheet, animated: true)
        }
    }
}

// MARK: - Cards

struct GuDuuSurface<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        content
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(TerminalTheme.border, lineWidth: 1))
            .shadow(color: .black.opacity(0.16), radius: 18, y: 8)
            .foregroundStyle(TerminalTheme.ink)
    }
}

struct GuDuuMenuCard<Items: View>: View {
    let dismiss: () -> Void
    var scrolls = false
    @ViewBuilder var items: Items

    private var list: some View {
        Group {
            if scrolls { LazyVStack(alignment: .leading, spacing: 1) { GuDuuAssistiveRows { items } } }
            else { VStack(alignment: .leading, spacing: 1) { GuDuuAssistiveRows { items } } }
        }
            .padding(5)
            .font(.system(size: 13))
            .buttonStyle(GuDuuMenuItemStyle(dismiss: dismiss))
            .labelStyle(GuDuuMenuLabelStyle())
            .environment(\.guduuPopupDismiss, GuDuuPopupCloser(close: dismiss))
    }

    var body: some View {
        GuDuuSurface {
            Group {
                if scrolls { ScrollView { list }.frame(maxHeight: 440) }
                else { ViewThatFits(in: .vertical) { list; ScrollView { list }.frame(maxHeight: 440) } }
            }
            .frame(minWidth: 190, maxWidth: 300, alignment: .leading)
            .fixedSize(horizontal: true, vertical: false)
        }
        .accessibilityAddTraits(.isModal)
    }
}

struct GuDuuMenuItemStyle: PrimitiveButtonStyle {
    let dismiss: () -> Void
    func makeBody(configuration: Configuration) -> some View {
        GuDuuPressable(configuration: configuration, dismiss: dismiss) { pressed, hovered, enabled in
            configuration.label
                .foregroundStyle(configuration.role == .destructive ? TerminalTheme.error : TerminalTheme.ink)
                .lineLimit(2)
                .frame(maxWidth: .infinity, minHeight: GuDuuPopupLayout.rowHeight, alignment: .leading)
                .padding(.horizontal, 10)
                .background((pressed || hovered) && enabled ? TerminalTheme.selection : .clear, in: RoundedRectangle(cornerRadius: 7))
        }
    }
}

/// A click or a tap closes the pop-up first and then runs the button's action. Assistive
/// presses (VoiceOver, Switch Control, Mac accessibility) call a Button's action directly and
/// never reach this view, so `GuDuuAssistiveRows` routes them back to `activate()`.
struct GuDuuPressable<Face: View>: View {
    let configuration: PrimitiveButtonStyleConfiguration
    let dismiss: () -> Void
    @ViewBuilder let face: (_ pressed: Bool, _ hovered: Bool, _ enabled: Bool) -> Face
    @Environment(\.isEnabled) private var enabled
    @State private var latest = GuDuuPress.Latest()
    @State private var hovered = false
    @State private var pressed = false

    private func activate() {
        guard enabled else { return }
        dismiss()
        configuration.trigger()
    }

    var body: some View {
        latest.activate = activate
        return face(pressed, hovered, enabled)
            .contentShape(Rectangle())
            .opacity(enabled ? 1 : 0.4)
            .onHover { hovered = $0 }
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { _ in pressed = true }
                .onEnded { value in
                    pressed = false
                    if abs(value.translation.width) < 12, abs(value.translation.height) < 12 { activate() }
                })
            .preference(key: GuDuuPressKey.self,
                        value: [GuDuuPress(latest: latest, enabled: enabled)])

    }
}

struct GuDuuMenuLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 9) {
            configuration.icon.font(.system(size: 12)).frame(width: 16)
            configuration.title
        }
    }
}

struct GuDuuDialogCard<Actions: View, Message: View>: View {
    let title: Text
    let actions: Actions
    let message: Message
    let dismiss: () -> Void

    var body: some View {
        if Dawn.active {
            // Same language as the rest of the app: a soft rounded card, a short title with a
            // secondary explanation, and capsule actions.
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 8) {
                    title.font(.system(size: 18, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                    message.font(Dawn.ui).foregroundStyle(TerminalTheme.secondary).lineSpacing(3)
                        .fixedSize(horizontal: false, vertical: true)
                }
                VStack(spacing: 10) { GuDuuAssistiveRows { actions } }
                    .buttonStyle(GuDuuDialogButtonStyle(dismiss: dismiss))
            }
            .padding(24)
            .frame(maxWidth: 340, alignment: .leading)
            .background(TerminalTheme.composer, in: RoundedRectangle(cornerRadius: Dawn.radius, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Dawn.radius, style: .continuous).stroke(TerminalTheme.border, lineWidth: 1))
            .shadow(color: .black.opacity(0.12), radius: 24, y: 10)
            .foregroundStyle(TerminalTheme.ink)
            .padding(24)
            .accessibilityAddTraits(.isModal)
        } else {
            GuDuuSurface {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 6) {
                        title.font(.system(size: 15, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                        message.font(.system(size: 13)).foregroundStyle(TerminalTheme.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    VStack(spacing: 8) { GuDuuAssistiveRows { actions } }
                        .buttonStyle(GuDuuDialogButtonStyle(dismiss: dismiss))
                }
                .padding(18)
                .frame(maxWidth: 360, alignment: .leading)
            }
            .padding(24)
            .accessibilityAddTraits(.isModal)
        }
    }
}

struct GuDuuDialogButtonStyle: PrimitiveButtonStyle {
    let dismiss: () -> Void
    func makeBody(configuration: Configuration) -> some View {
        let role = configuration.role
        if Dawn.active {
            // Like TerminalActionStyle: neutral capsules, the destructive one marked by its ink.
            return AnyView(GuDuuPressable(configuration: configuration, dismiss: dismiss) { pressed, _, _ in
                configuration.label
                    .font(role == .cancel ? Dawn.ui : Dawn.pill)
                    .foregroundStyle(role == .destructive ? TerminalTheme.error : role == .cancel ? TerminalTheme.ink : TerminalTheme.buttonInk)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .padding(.horizontal, 16)
                    .background((role == .destructive ? TerminalTheme.error.opacity(0.1) : role == .cancel ? Dawn.color(Duet.active ? Duet.bubble : Dawn.chip) : TerminalTheme.button)
                        .opacity(pressed ? 0.7 : 1), in: Capsule())
            })
        }
        let fill: Color = role == .destructive ? TerminalTheme.error : role == .cancel ? TerminalTheme.selection : TerminalTheme.button
        let ink: Color = role == .destructive ? .white : role == .cancel ? TerminalTheme.ink : TerminalTheme.buttonInk
        return AnyView(GuDuuPressable(configuration: configuration, dismiss: dismiss) { pressed, _, _ in
            configuration.label
                .font(.system(size: 14, weight: role == .cancel ? .regular : .semibold))
                .foregroundStyle(ink)
                .multilineTextAlignment(.center)
                .frame(maxWidth: .infinity, minHeight: 38)
                .padding(.horizontal, 12)
                .background(fill.opacity(pressed ? 0.82 : 1), in: RoundedRectangle(cornerRadius: 10))
        })
    }
}

// MARK: - Plumbing

private struct GuDuuDialogModifier<A: View, M: View>: ViewModifier {
    let title: Text
    @Binding var isPresented: Bool
    let actions: A
    let message: M

    func body(content: Content) -> some View {
        content.background(GuDuuPopupHost(isPresented: isPresented, dim: true, dismiss: { isPresented = false }) { _ in
            GuDuuDialogCard(title: title, actions: actions, message: message, dismiss: { isPresented = false })
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        })
    }
}

private struct GuDuuContextMenuModifier<Items: View>: ViewModifier {
    let enabled: Bool
    let touch: Bool
    let items: Items
    @State private var point: CGPoint?

    func body(content: Content) -> some View {
        content.background(GuDuuPopupHost(isPresented: point != nil, anchorPoint: point, dim: false,
                                          onSecondaryClick: enabled ? { point = $0 } : nil, opensByTouch: touch,
                                          dismiss: { point = nil }) { anchor in
            GuDuuAnchoredLayout(anchor: anchor) { GuDuuMenuCard(dismiss: { point = nil }) { items } }
        })
    }
}

/// Places its single subview beside `anchor` (overlay coordinates) and keeps it on screen.
struct GuDuuAnchoredLayout: Layout {
    var anchor: CGRect
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        proposal.replacingUnspecifiedDimensions()
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard let subview = subviews.first else { return }
        let limit = ProposedViewSize(width: max(0, bounds.width - 2 * GuDuuPopupLayout.margin),
                                     height: max(0, bounds.height - 2 * GuDuuPopupLayout.margin))
        let size = subview.sizeThatFits(limit)
        let origin = GuDuuPopupLayout.origin(anchor: anchor, size: size, bounds: bounds)
        subview.place(at: origin, anchor: .topLeading, proposal: ProposedViewSize(size))
    }
}

/// Fills the overlay window: dims (dialogs) or stays clear (menus), closes on an outside
/// click or Escape, and fades the card in.
private struct GuDuuPopupScene<Card: View>: View {
    let dim: Bool
    let dismiss: () -> Void
    let card: Card
    @State private var shown = false

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.black.opacity(dim ? (shown ? 0.28 : 0) : 0.001)
                .contentShape(Rectangle())
                .onTapGesture { dismiss() }
                .accessibilityLabel(AuthCopy.interface("Close", language: AuthCopy.language))
                .accessibilityAddTraits(.isButton)
                .accessibilityAction { dismiss() }
            card
                .opacity(shown ? 1 : 0)
                .scaleEffect(shown ? 1 : 0.98, anchor: .top)
            Button("", action: dismiss).keyboardShortcut(.cancelAction).opacity(0).frame(width: 0, height: 0).accessibilityHidden(true)
        }
        .ignoresSafeArea()
        .onAppear { withAnimation(.easeOut(duration: 0.12)) { shown = true } }
    }
}

/// Invisible anchor placed behind a view. It catches right clicks / long presses for context
/// menus and shows the pop-up in an overlay window that follows every re-render.
struct GuDuuPopupHost<Card: View>: UIViewRepresentable {
    var isPresented: Bool
    var anchorPoint: CGPoint? = nil
    var dim: Bool
    var onSecondaryClick: ((CGPoint) -> Void)? = nil
    var opensByTouch = true
    var dismiss: () -> Void
    var card: (CGRect) -> Card

    func makeUIView(context: Context) -> GuDuuAnchorView { GuDuuAnchorView() }

    func updateUIView(_ view: GuDuuAnchorView, context: Context) {
        view.onSecondaryClick = onSecondaryClick; view.opensByTouch = opensByTouch
        guard isPresented else { view.closeOverlay(); return }
        let dim = dim, dismiss = dismiss, card = card, point = anchorPoint
        view.present { anchor in
            AnyView(GuDuuPopupScene(dim: dim, dismiss: dismiss, card: card(anchor)))
        } anchorPoint: { point }
    }

    static func dismantleUIView(_ view: GuDuuAnchorView, coordinator: ()) {
        view.closeOverlay()
        view.onSecondaryClick = nil
    }
}

final class GuDuuAnchorView: UIView {
    private static let live = NSHashTable<GuDuuAnchorView>.weakObjects()
    var onSecondaryClick: ((CGPoint) -> Void)? { didSet { attachRecognizers() } }
    var opensByTouch = true
    private var overlay: GuDuuOverlayWindow?
    private var pending: (() -> Void)?

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .clear
        isAccessibilityElement = false
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    // Never takes touches itself, so the view it sits behind keeps working.
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? { nil }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        attachRecognizers()
        if window != nil, let pending { self.pending = nil; pending() }
        if window == nil { closeOverlay() }
    }

    func present(_ scene: @escaping (CGRect) -> AnyView, anchorPoint: @escaping () -> CGPoint?) {
        guard let window else {
            pending = { [weak self] in self?.present(scene, anchorPoint: anchorPoint) }
            return
        }
        if overlay == nil { overlay = GuDuuOverlayWindow(over: window) }
        guard let overlay else { return }
        let local = anchorPoint().map { CGRect(origin: $0, size: .zero) } ?? bounds
        overlay.show(scene(convert(local, to: overlay.window)), style: window.traitCollection.userInterfaceStyle)
    }

    func closeOverlay() {
        pending = nil
        overlay?.close()
        overlay = nil
    }

    private func attachRecognizers() {
        guard onSecondaryClick != nil, let window else { return }
        Self.live.add(self)
        GuDuuContextDispatcher.install(on: window)
    }

    fileprivate func open(at windowPoint: CGPoint) {
        onSecondaryClick?(convert(windowPoint, from: window))
    }

    /// Only the innermost visible anchor under the pointer, in the view that was actually
    /// hit (not one behind a sheet), opens its menu.
    static func owner(at point: CGPoint, in window: UIWindow) -> GuDuuAnchorView? {
        var top = window.rootViewController
        while let next = top?.presentedViewController, !next.isBeingDismissed { top = next }
        let found = live.allObjects.filter { anchor in
            guard anchor.window === window, anchor.onSecondaryClick != nil, anchor.visible,
                  anchor.bounds.contains(anchor.convert(point, from: window)) else { return false }
            guard let front = top?.view else { return true }
            return anchor.isDescendant(of: front)
        }.min { $0.bounds.width * $0.bounds.height < $1.bounds.width * $1.bounds.height }
        return found
    }

    private var visible: Bool {
        var view: UIView? = self
        while let current = view {
            if current.isHidden || current.alpha < 0.01 { return false }
            view = current.superview
        }
        return true
    }

}

/// One context-menu interaction per window. A right click (Mac, pointer) or long press
/// (touch) asks it for a menu; it returns none, so no system menu appears, and opens the
/// GuDuu menu of the innermost anchor under the pointer instead.
///
/// A touch long press also goes through a window long-press recognizer that cancels the
/// touch once it is recognized. Without it, lifting the finger still counted as a tap on
/// the row under it (a SwiftUI Button), which opened that row and closed the menu at once;
/// such rows check `GuDuuContextDispatcher.swallowsTap` before acting.
@MainActor final class GuDuuContextDispatcher: NSObject, UIContextMenuInteractionDelegate, UIGestureRecognizerDelegate {
    private static var installed: [ObjectIdentifier: GuDuuContextDispatcher] = [:]
    private weak var window: UIWindow?
    private weak var finger: UITouch?
    /// A finger is on the screen, so this is a long press and not a right click.
    private var touching: Bool { finger.map { $0.phase != .ended && $0.phase != .cancelled } ?? false }

    static func install(on window: UIWindow) {
        let key = ObjectIdentifier(window)
        if let existing = installed[key], existing.window === window { return }
        installed = installed.filter { $0.value.window != nil }
        let dispatcher = GuDuuContextDispatcher()
        dispatcher.window = window
        window.addInteraction(UIContextMenuInteraction(delegate: dispatcher))
        let press = UILongPressGestureRecognizer(target: dispatcher, action: #selector(longPress(_:)))
        press.minimumPressDuration = 0.45
        press.cancelsTouchesInView = true
        press.allowedTouchTypes = [NSNumber(value: UITouch.TouchType.direct.rawValue)]
        press.delegate = dispatcher
        window.addGestureRecognizer(press)
        installed[key] = dispatcher
    }

    @objc private func longPress(_ recognizer: UILongPressGestureRecognizer) {
        switch recognizer.state {
        case .began:
            guard let window else { return }
            let location = recognizer.location(in: window)
            Self.holding = true
            GuDuuAnchorView.owner(at: location, in: window)?.open(at: location)
        case .ended, .cancelled, .failed:
            // The row's own tap may arrive just after the finger lifts; keep it swallowed briefly.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { Self.holding = false }
        default: break
        }
    }

    /// Only a press on a row that has a GuDuu menu is taken; elsewhere (text selection,
    /// system controls) long presses keep their usual meaning.
    func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
        guard let window else { return false }
        return GuDuuAnchorView.owner(at: recognizer.location(in: window), in: window)?.opensByTouch == true
    }

    func gestureRecognizer(_ recognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
        finger = touch
        return true
    }

    /// The press runs alongside scrolling and the row's own gestures; a SwiftUI button still
    /// reports its tap when the finger lifts, so rows with a GuDuu menu check `swallowsTap`.
    func gestureRecognizer(_ recognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

    /// True while a long press that opened a GuDuu menu is held, and briefly after it ends.
    /// A row's tap action returns early then, so lifting the finger does not also open the row.
    private(set) static var holding = false
    static var swallowsTap: Bool { holding }

    func contextMenuInteraction(_ interaction: UIContextMenuInteraction,
                                configurationForMenuAtLocation location: CGPoint) -> UIContextMenuConfiguration? {
        guard let window, let anchor = GuDuuAnchorView.owner(at: location, in: window),
              anchor.opensByTouch || !touching else { return nil }
        DispatchQueue.main.async { anchor.open(at: location) }
        return nil
    }
}

@MainActor final class GuDuuOverlayWindow {
    let window: UIWindow
    private let host: UIHostingController<AnyView>
    private weak var source: UIWindow?

    init?(over source: UIWindow) {
        guard let scene = source.windowScene else { return nil }
        self.source = source
        host = UIHostingController(rootView: AnyView(EmptyView()))
        host.view.backgroundColor = .clear
        window = UIWindow(windowScene: scene)
        window.frame = source.frame
        window.windowLevel = .alert
        window.backgroundColor = .clear
        window.rootViewController = host
    }

    func show(_ view: AnyView, style: UIUserInterfaceStyle) {
        window.overrideUserInterfaceStyle = style
        host.rootView = AnyView(view.guduuControlStyles())
        if window.isHidden || !window.isKeyWindow { window.makeKeyAndVisible() }
    }

    func close() {
        window.isHidden = true
        host.rootView = AnyView(EmptyView())
        if let source, source.windowScene != nil { source.makeKey() }
    }
}

/// A titled group inside a GuDuu menu.
struct GuDuuMenuSection<Content: View>: View {
    let title: String
    @ViewBuilder var content: Content
    init(_ title: String, @ViewBuilder content: () -> Content) { self.title = title; self.content = content() }
    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title).font(.system(size: 11, weight: .semibold)).foregroundStyle(TerminalTheme.secondary)
                .padding(.horizontal, 10).padding(.top, 6).padding(.bottom, 2)
            GuDuuAssistiveRows { content }
        }
    }
}

/// Read-only status lines inside a GuDuu menu.
struct GuDuuMenuNote<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 3) { content }
            .font(.system(size: 12)).foregroundStyle(TerminalTheme.secondary)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .accessibilityElement(children: .combine)
    }
}
