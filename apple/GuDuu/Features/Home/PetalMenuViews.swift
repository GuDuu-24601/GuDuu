// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit
import AVFoundation

// Geometry and motion ported from Filee (MIT), cf96cd5caa34e5122be8621639dd4ff529344f81.
// Copyright (c) 2026 Myeonggu Kim (KnifeLemon) and Filee contributors.
// Full license: Resources/Filee-LICENSE.txt.
struct SevenPetalMenu: View {
    let language: String
    let titles: [String]
    let center: CGPoint
    let closing: Bool
    @Binding var hovered: Int?
    let close: () -> Void
    let select: (String) -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var scheme
    @State private var started = Date()
    @State private var closeStarted: Date?
    @State private var settled = false
    private var surface: Color { scheme == .dark ? Color(red: 38/255, green: 38/255, blue: 36/255) : .white }
    private var ink: Color { scheme == .dark ? Color(red: 241/255, green: 239/255, blue: 232/255) : Color(red: 31/255, green: 30/255, blue: 29/255) }
    private func copy(_ values: [String]) -> String {
        values[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.clear.contentShape(Rectangle()).onTapGesture { close() }
            TimelineView(.animation(minimumInterval: 1/60, paused: reduceMotion || settled)) { timeline in
                wheel(at: timeline.date)
            }.frame(width: 300, height: 300).position(center)
        }
        .allowsHitTesting(!closing)
        .sensoryFeedback(.selection, trigger: hovered)
        .task { try? await Task.sleep(for: .milliseconds(400)); if closeStarted == nil { settled = true } }
        .onChange(of: closing) { _, value in if value { closeStarted = Date(); settled = false } }
    }
    private func openValue(_ index: Int, at date: Date) -> Double {
        if reduceMotion { return closing ? 0 : 1 }
        func opened(_ at: Date) -> Double {
            let t = min(1, max(0, (at.timeIntervalSince(started)-Double(index)*0.012)/0.30))
            return 1 + 1.8 * pow(t-1, 3) + 0.8 * pow(t-1, 2)
        }
        if let closeStarted {
            let t = min(1, max(0, date.timeIntervalSince(closeStarted)/0.14))
            return opened(closeStarted) * (1-pow(t,3))
        }
        return opened(date)
    }
    private func wheel(at date: Date) -> some View {
        ZStack {
            Circle().fill(RadialGradient(stops: [
                .init(color: .clear, location: 0),
                .init(color: .clear, location: 132.0/164),
                .init(color: .black.opacity(46.0/255), location: 148.0/164),
                .init(color: .clear, location: 1)
            ], center: .center, startRadius: 0, endRadius: 164))
                .frame(width: 328, height: 328).offset(y: 4)
                .opacity(min(1,max(0,(0..<7).map { openValue($0, at: date) }.reduce(0,+)/7)))
                .allowsHitTesting(false)
            ForEach(0..<7) { index in
                FileePetal(index: index, icon: QuickMenuLayout.icon(titles[index]),
                           title: titles[index].isEmpty ? "" : QuickMenuLayout.title(titles[index], language: language),
                           open: openValue(index, at: date), selected: hovered == index,
                           surface: surface, ink: ink, reduceMotion: reduceMotion)
                    .onTapGesture { if !titles[index].isEmpty { hovered = index; commit() } }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(titles[index].isEmpty ? "" : QuickMenuLayout.title(titles[index], language: language))
                    .accessibilityAddTraits(.isButton).accessibilityHidden(titles[index].isEmpty)
                    .disabled(titles[index].isEmpty)
            }
            Button { close() } label: {
                VStack(spacing: 5) {
                    Text(hovered.map { QuickMenuLayout.title(titles[$0], language: language) } ?? "GuDuu")
                        .font(.system(size: 16, weight: .semibold))
                    Text(hovered == nil ? AuthCopy.interface("array.PetalMenuViews.Slide to select", language: language) : AuthCopy.interface("array.PetalMenuViews.Release → open", language: language))
                        .font(.system(size: 11))
                    Text("× " + AuthCopy.interface("array.PetalMenuViews.Cancel", language: language))
                        .font(.system(size: 10)).opacity(0.6)
                }.lineLimit(1).minimumScaleFactor(0.8)
                    .foregroundStyle(ink).frame(width: 114, height: 114)
                    .background(surface, in: Circle())
                    .overlay(Circle().stroke(ink.opacity(0.09), lineWidth: 1))
            }.buttonStyle(.plain).accessibilityLabel(AuthCopy.text("Close menu", language: language))
                .opacity(closing ? max(0, openValue(0, at: date)) : 1)
        }.frame(width: 300, height: 300)
            .simultaneousGesture(DragGesture(minimumDistance: 8)
                .onChanged { hovered = QuickMenuSelection.index(point: $0.location, center: CGPoint(x: 150, y: 150), titles: titles) }
                .onEnded { hovered = QuickMenuSelection.index(point: $0.location, center: CGPoint(x: 150, y: 150), titles: titles); commit() })
    }
    private func commit() {
        let target = hovered.map { titles[$0] }
        close()
        if let target, !target.isEmpty { select(target) }
    }
}

struct FileePetal: View {
    let index: Int
    let icon: String
    let title: String
    let open: Double
    let selected: Bool
    let surface: Color
    let ink: Color
    let reduceMotion: Bool
    @State private var hover: Double = 0
    private var angle: Double { Double(index)*2 * .pi/7 - .pi/2 }
    var body: some View {
        ZStack {
            PetalShape(index: index).fill(surface.opacity(0.96))
            if title.isEmpty {
                PetalShape(index: index).fill(Color.gray.opacity(0.24))
            }
            PetalShape(index: index).stroke(ink.opacity(0.09), lineWidth: 1)
            PetalShape(index: index).fill(TerminalTheme.button.opacity(min(1,max(0,hover))))
            if !title.isEmpty {
                VStack(spacing: 5) {
                    Image(systemName: icon).font(.system(size: 22))
                    Text(title).font(.system(size: 12, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.75)
                }.foregroundStyle(selected ? TerminalTheme.buttonInk : ink)
                    .frame(width: 70).offset(x: cos(angle)*106.5, y: sin(angle)*106.5)
            }
        }.frame(width: 300, height: 300).contentShape(PetalShape(index: index))
            .rotationEffect(.radians((1-min(open,1)) * -0.12))
            .scaleEffect((0.78+0.22*open)*(1+hover*0.025))
            .offset(x: cos(angle)*hover*7, y: sin(angle)*hover*7)
            .opacity(min(1,max(0,open)))
            .onChange(of: selected) { _, value in
                withAnimation(reduceMotion ? nil : .interpolatingSpring(mass: 1, stiffness: 320, damping: value ? 20 : 36, initialVelocity: 0)) { hover = value ? 1 : 0 }
            }
    }
}

/// Device-only navigation preferences, containing no account or conversation identifiers.
enum QuickMenuLayout {
    static let storageKey = "guduu.quickMenu.layout.v1"
    static let settingActions = ["Appearance", "Language", "Notifications", "Devices", "Connectors", "Petal shortcuts"]
    static let actions = ["Main chat", "Feed", "Ideas", "Goals", "CLI", "Library", "History", "Settings", "Channels", "Direct chats", "Schedules"] + settingActions
    struct RoomTarget: Codable, Equatable {
        let scope: String
        let id: String
        let name: String
        let direct: Bool
    }
    static func roomAction(scope: String, id: String, name: String, direct: Bool) -> String {
        let target = RoomTarget(scope: scope, id: id, name: name, direct: direct)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return "room:" + ((try? encoder.encode(target).base64EncodedString()) ?? "")
    }
    static func roomTarget(_ action: String) -> RoomTarget? {
        guard action.hasPrefix("room:"), let data = Data(base64Encoded: String(action.dropFirst(5))),
              let value = try? JSONDecoder().decode(RoomTarget.self, from: data),
              !value.scope.isEmpty, value.id.hasPrefix("!"), !value.name.isEmpty else { return nil }
        return value
    }
    static func scoped(_ raw: String, scope: String?, fallback: String) -> String {
        guard let scope, let data = raw.data(using: .utf8),
              let layouts = try? JSONDecoder().decode([String: String].self, from: data),
              let value = layouts[scope] else { return fallback }
        return value
    }
    static func saving(_ layout: String, in raw: String, scope: String) -> String {
        var values = (try? JSONDecoder().decode([String: String].self, from: Data(raw.utf8))) ?? [:]
        values[scope] = layout
        return String(data: (try? JSONEncoder().encode(values)) ?? Data(), encoding: .utf8) ?? raw
    }

    static func title(_ action: String, language: String) -> String {
        if let target = roomTarget(action) { return target.name }
        let labels: [String: [String]] = AuthCopy.variantTable("PetalMenu.labels", languages: ["zh-Hant", "en", "ja", "ko"])
        if let values = labels[action] { return values[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] }
        return action == "History" ? HistoryCopy.text(action, language: language) : HomeCopy.text(action, language: language)
    }

    static func icon(_ action: String) -> String {
        let icons = ["bubble.left", "rectangle.on.rectangle", "lightbulb", "checkmark.square", "apple.terminal", "square.grid.2x2", "clock.arrow.circlepath", "gearshape"]
        if let target = roomTarget(action) { return target.direct ? "bubble.left.and.bubble.right" : "number" }
        if settingActions.contains(action) { return "gearshape" }
        if action == "Schedules" { return "clock" }
        if action == "Channels" { return "number" }
        if action == "Direct chats" { return "bubble.left.and.bubble.right" }
        return actions.prefix(icons.count).firstIndex(of: action).map { icons[$0] } ?? "plus"
    }

    static func decode(_ raw: String) -> [String] {
        guard let data = raw.data(using: .utf8),
              let values = try? JSONDecoder().decode([String].self, from: data), values.count == 7 else {
            return QuickMenuSelection.titles
        }
        return values.map { actions.contains($0) || roomTarget($0) != nil ? $0 : "" }
    }

    static func replacing(_ raw: String, slot: Int, action: String) -> String? {
        guard (0..<7).contains(slot), action.isEmpty || actions.contains(action) || roomTarget(action) != nil else { return nil }
        var values = decode(raw)
        values[slot] = action
        guard let data = try? JSONEncoder().encode(values) else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func dropSlot(at point: CGPoint, wheelFrame: CGRect) -> Int? {
        guard wheelFrame.width > 0, wheelFrame.height > 0, wheelFrame.contains(point) else { return nil }
        let scale = wheelFrame.width / 300
        let local = CGPoint(x: (point.x - wheelFrame.minX) / scale, y: (point.y - wheelFrame.minY) / scale)
        guard hypot(local.x - 150, local.y - 150) <= 150 else { return nil }
        return QuickMenuSelection.index(point: local, center: CGPoint(x: 150, y: 150), includeEmpty: true)
    }

}

struct PetalDraggingPreference: PreferenceKey {
    static let defaultValue = false
    static func reduce(value: inout Bool, nextValue: () -> Bool) { value = value || nextValue() }
}

struct PetalDrag {
    let action: String
    let location: CGPoint
}

struct PetalEditorMetrics {
    let width: CGFloat
    var horizontal: Bool { width >= 700 }
    var wheelSize: CGFloat {
        horizontal ? min(480, (width - 32) * 0.55) : min(width >= 480 ? 400 : 320, max(0, width - 24))
    }
    var columns: Int { horizontal ? (width >= 1050 ? 3 : 2) : (width >= 480 ? 4 : 3) }
    var spacious: Bool { width >= 480 }
}

struct PetalShortcutSettings: View {
    let language: String
    var model: HomeModel? = nil
    @AppStorage(QuickMenuLayout.storageKey) private var legacyLayout = ""
    @AppStorage("guduu.quickMenu.accounts.v2") private var accountLayouts = ""
    @State private var category = "common"
    @State private var query = ""
    private var rawLayout: String {
        get { QuickMenuLayout.scoped(accountLayouts, scope: model?.commandPreferenceKey, fallback: legacyLayout) }
        nonmutating set {
            if let scope = model?.commandPreferenceKey { accountLayouts = QuickMenuLayout.saving(newValue, in: accountLayouts, scope: scope) }
            else { legacyLayout = newValue }
        }
    }
    private var availableActions: [String] {
        let values: [String]
        if category == "channels" || category == "direct" {
            let direct = category == "direct"
            values = [direct ? "Direct chats" : "Channels"] + (model.map { model in
                model.conversationRooms.filter { $0.direct == direct && !$0.invited && $0.content("m.room.member", key: model.userID)["membership"].text == "join" }
                    .map { QuickMenuLayout.roomAction(scope: model.commandPreferenceKey, id: $0.id, name: model.conversationTitle($0), direct: direct) }
            } ?? [])
        } else if category == "settings" { values = ["Settings"] + QuickMenuLayout.settingActions }
        else { values = ["Main chat", "Feed", "Ideas", "Goals", "CLI", "Library", "History", "Schedules"] }
        return values.filter { query.isEmpty || title($0).localizedCaseInsensitiveContains(query) }
    }
    @State private var selected: Int? = nil
    @State private var availableWidth: CGFloat = 300
    @State private var wheelFrame = CGRect.zero
    @GestureState private var dragging: PetalDrag?
    @State private var notice = ""
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var titles: [String] { QuickMenuLayout.decode(rawLayout) }
    private var dragTarget: Int? { dragging.flatMap { QuickMenuLayout.dropSlot(at: $0.location, wheelFrame: wheelFrame) } }
    private var surface: Color { scheme == .dark ? Color(red: 38/255, green: 38/255, blue: 36/255) : .white }
    private var ink: Color { scheme == .dark ? Color(red: 241/255, green: 239/255, blue: 232/255) : Color(red: 31/255, green: 30/255, blue: 29/255) }
    private func copy(_ values: [String]) -> String {
        values[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    private func title(_ action: String) -> String { QuickMenuLayout.title(action, language: language) }
    private func assign(_ action: String, to slot: Int) {
        guard let value = QuickMenuLayout.replacing(rawLayout, slot: slot, action: action) else { return }
        rawLayout = value
        selected = slot
        notice = AuthCopy.interface("array.PetalMenuViews.Saved on this device", language: language)
    }

    var body: some View {
        let metrics = PetalEditorMetrics(width: availableWidth)
        VStack(alignment: .leading, spacing: metrics.spacious ? 28 : 20) {
            Text(AuthCopy.interface("array.PetalMenuViews.Drag a shortcut onto a petal. Release to save.", language: language))
                .font(metrics.spacious ? .body : .subheadline).foregroundStyle(TerminalTheme.ink.opacity(0.65))
            if metrics.horizontal {
                HStack(alignment: .top, spacing: 32) {
                    wheel(side: metrics.wheelSize).padding(.vertical, 12)
                    palette(metrics: metrics).frame(maxWidth: .infinity)
                }
            } else {
                wheel(side: metrics.wheelSize).padding(.vertical, 8).frame(maxWidth: .infinity)
                palette(metrics: metrics)
            }
            if let selected {
                Button { assign("", to: selected) } label: {
                    Label(AuthCopy.interface("array.PetalMenuViews.Clear selected petal", language: language), systemImage: "minus.circle")
                }.buttonStyle(TerminalControlStyle())
            }
            Text(notice.isEmpty ? AuthCopy.interface("array.PetalMenuViews.You can also select a petal, then tap a shortcut. Saved only on this device.", language: language) : notice)
                .font(.footnote).foregroundStyle(TerminalTheme.ink.opacity(0.55))
                .accessibilityIdentifier("settings.petal.status")
        }.frame(maxWidth: .infinity, alignment: .leading)
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { availableWidth = $0 }
            .coordinateSpace(name: "petal-editor")
            .preference(key: PetalDraggingPreference.self, value: dragging != nil)
            .overlay(alignment: .topLeading) {
                if let dragging {
                    Label(title(dragging.action), systemImage: QuickMenuLayout.icon(dragging.action))
                        .font(.subheadline).padding(12)
                        .background(surface, in: RoundedRectangle(cornerRadius: 14))
                        .overlay(RoundedRectangle(cornerRadius: 14).stroke(ink.opacity(0.15)))
                        .foregroundStyle(ink).fixedSize()
                        .position(x: dragging.location.x, y: dragging.location.y - 36)
                        .allowsHitTesting(false).accessibilityHidden(true)
                }
            }
            .sensoryFeedback(.selection, trigger: dragTarget)
            .sensoryFeedback(.selection, trigger: rawLayout)
    }
    private func wheel(side: CGFloat) -> some View {
        ZStack {
            ForEach(0..<7) { index in
                FileePetal(index: index, icon: QuickMenuLayout.icon(titles[index]),
                           title: titles[index].isEmpty ? AuthCopy.interface("array.PetalMenuViews.Empty", language: language) : title(titles[index]),
                           open: 1, selected: (dragging == nil ? selected : dragTarget) == index,
                           surface: surface, ink: ink, reduceMotion: reduceMotion)
                    .onTapGesture { selected = index }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("\(index + 1): " + (titles[index].isEmpty ? AuthCopy.interface("array.PetalMenuViews.Empty", language: language) : title(titles[index])))
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { selected = index }
                    .accessibilityIdentifier("settings.petal.slot.\(index)")
            }
            VStack(spacing: 5) {
                Text("GuDuu").font(.system(size: 16, weight: .semibold))
                Text(dragging != nil ? AuthCopy.interface("array.PetalMenuViews.Drop on a petal", language: language) : AuthCopy.interface("array.PetalMenuViews.Petal shortcuts", language: language))
                    .font(.system(size: 11))
            }.foregroundStyle(ink).frame(width: 114, height: 114)
                .background(surface, in: Circle())
                .overlay(Circle().stroke(ink.opacity(0.09), lineWidth: 1))
                .allowsHitTesting(false)
        }.frame(width: 300, height: 300).scaleEffect(side / 300)
            .frame(width: side, height: side)
            .contentShape(Rectangle())
            .onGeometryChange(for: CGRect.self) { proxy in
                proxy.frame(in: .named("petal-editor"))
            } action: { wheelFrame = $0 }

    }

    private func palette(metrics: PetalEditorMetrics) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(AuthCopy.interface("array.PetalMenuViews.Shortcuts", language: language))
                .font(metrics.spacious ? .title3.weight(.semibold) : .headline)
            GuDuuSegmented(AuthCopy.interface("array.PetalMenuViews.Category", language: language), selection: $category, options: [
                ("common", AuthCopy.interface("array.PetalMenuViews.Common", language: language)), ("channels", AuthCopy.interface("array.PetalMenuViews.Channels", language: language)),
                ("direct", AuthCopy.interface("array.PetalMenuViews.Chats", language: language)), ("settings", AuthCopy.interface("array.PetalMenuViews.Settings", language: language))])
            TextField(AuthCopy.interface("array.PetalMenuViews.Search shortcuts", language: language), text: $query)
                .textFieldStyle(.roundedBorder)
            if availableActions.isEmpty {
                Text(AuthCopy.interface("array.PetalMenuViews.No matching shortcuts", language: language)).font(.footnote).foregroundStyle(.secondary)
            }
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: metrics.columns), spacing: 12) {
                ForEach(availableActions, id: \.self) { action in
                    Button {
                        if let selected { assign(action, to: selected) }
                        else { notice = AuthCopy.interface("array.PetalMenuViews.Select a petal first, or drag the shortcut.", language: language) }
                    } label: {
                        VStack(spacing: 8) {
                            Image(systemName: QuickMenuLayout.icon(action)).font(.system(size: metrics.spacious ? 26 : 22))
                            Text(title(action)).font(metrics.spacious ? .subheadline : .caption).lineLimit(2)
                        }.frame(maxWidth: .infinity, minHeight: metrics.spacious ? 90 : 70)
                            .background(surface, in: RoundedRectangle(cornerRadius: 14))
                    }.buttonStyle(.plain)
                        .simultaneousGesture(DragGesture(minimumDistance: 8, coordinateSpace: .named("petal-editor"))
                            .updating($dragging) { value, state, _ in
                                state = PetalDrag(action: action, location: value.location)
                            }
                            .onEnded { value in
                                #if DEBUG
                                NSLog("Petal drop %@ at %@ wheel %@", action, String(describing: value.location), String(describing: wheelFrame))
                                #endif
                                if let slot = QuickMenuLayout.dropSlot(at: value.location, wheelFrame: wheelFrame) {
                                    assign(action, to: slot)
                                }
                            })
                        .accessibilityIdentifier("settings.petal.action.\(action)")
                }
            }

        }
    }

}

enum QuickMenuSelection {
    static let titles = ["Main chat", "Feed", "Ideas", "Goals", "CLI", "Library", ""]
    static func index(point: CGPoint, center: CGPoint, titles: [String] = titles, includeEmpty: Bool = false) -> Int? {
        let x = point.x-center.x, y = point.y-center.y
        guard hypot(x,y) >= 63, hypot(x,y) <= 157 else { return nil }
        let step = 2 * Double.pi/7
        let angle = (atan2(y,x) + .pi/2 + step/2 + 2 * .pi).truncatingRemainder(dividingBy: 2 * .pi)
        let index = Int(angle/step)%7
        guard titles.count == 7 else { return nil }
        return !includeEmpty && titles[index].isEmpty ? nil : index
    }
}

struct QuickMenuExclusions: PreferenceKey {
    static var defaultValue: [CGRect] { [] }
    static func reduce(value: inout [CGRect], nextValue: () -> [CGRect]) { value += nextValue() }
}
extension View {
    func blocksQuickMenu() -> some View {
        background(GeometryReader { proxy in
            Color.clear.preference(key: QuickMenuExclusions.self, value: [proxy.frame(in: .named("home-surface"))])
        })
    }
}

/// Observe blank-space holds without putting a hit-testing layer over the scroll view.
/// Existing controls, text selection, media, sheets and normal scrolling retain priority.
struct BlankAreaLongPress: UIViewRepresentable {
    let exclusions: [CGRect]
    let enabled: Bool
    let canBegin: () -> Bool
    let action: (CGPoint, UIGestureRecognizer.State) -> Void
    func makeUIView(context: Context) -> ObserverView { ObserverView() }
    func updateUIView(_ view: ObserverView, context: Context) {
        view.exclusions = exclusions; view.available = enabled
        view.canBegin = canBegin; view.action = action
    }
    static func dismantleUIView(_ view: ObserverView, coordinator: ()) { view.detach() }
    final class ObserverView: UIView, UIGestureRecognizerDelegate {
        var exclusions: [CGRect] = []
        var available = true
        var canBegin: () -> Bool = { false }
        var action: (CGPoint, UIGestureRecognizer.State) -> Void = { _,_ in }
        private weak var observedWindow: UIWindow?
        private lazy var hold: UILongPressGestureRecognizer = {
            let recognizer = UILongPressGestureRecognizer(target: self, action: #selector(changed(_:)))
            recognizer.minimumPressDuration = 0.4
            recognizer.allowableMovement = 12
            recognizer.cancelsTouchesInView = true
            recognizer.delegate = self
            return recognizer
        }()
        override func didMoveToWindow() {
            super.didMoveToWindow(); detach()
            observedWindow = window; window?.addGestureRecognizer(hold)
        }
        func detach() { observedWindow?.removeGestureRecognizer(hold); observedWindow = nil }
        @objc private func changed(_ gesture: UILongPressGestureRecognizer) {
            action(gesture.location(in: self), gesture.state)
        }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            let point = touch.location(in: self)
            guard available, canBegin(), bounds.contains(point),
                  window?.rootViewController?.presentedViewController == nil,
                  !exclusions.contains(where: { $0.contains(point) }) else { return false }
            var target = touch.view
            while let current = target {
                if current is UITextField || current is UITextView { return false }
                target = current.superview
            }
            return true
        }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            // A completed blank-space hold must defeat the underlying tap recognizer.
            // A normal scroll wins before the 400ms hold threshold.
            false
        }
    }
}

/// Filee DonutGeometry.Wedge/Corner translated to Swift: constant-width gap and tangent circular corners.
struct PetalShape: Shape {
    let index: Int
    private func point(_ c: CGPoint, _ radius: Double, _ angle: Double) -> CGPoint {
        CGPoint(x: c.x+radius*sin(angle), y: c.y-radius*cos(angle))
    }
    func path(in rect: CGRect) -> Path {
        let c = CGPoint(x: rect.midX, y: rect.midY)
        let r2 = min(rect.width,rect.height)/2, r1 = r2*0.42
        let mid = Double(index)*2 * .pi/7, span = 2 * Double.pi/7
        let oh = span/2-1.5/r2, ih = span/2-1.5/r1, radius: Double = 8
        let outer = point(c,r2,mid-oh), inner = point(c,r1,mid-ih)
        func corner(_ circle: Double, _ isOuter: Bool) -> (center: CGPoint, arc: CGPoint, line: CGPoint) {
            let length = hypot(inner.x-outer.x,inner.y-outer.y)
            let ux = (inner.x-outer.x)/length, uy = (inner.y-outer.y)/length
            var nx = -uy, ny = ux
            if nx*cos(mid-oh)+ny*sin(mid-oh) < 0 { nx = -nx; ny = -ny }
            let d = isOuter ? circle-radius : circle+radius
            let wx = outer.x+nx*radius-c.x, wy = outer.y+ny*radius-c.y
            let b = wx*ux+wy*uy, disc = max(0,b*b-(wx*wx+wy*wy-d*d))
            let t = -b-sqrt(disc)
            let cc = CGPoint(x: outer.x+nx*radius+ux*t, y: outer.y+ny*radius+uy*t)
            let lengthToCenter = hypot(cc.x-c.x,cc.y-c.y)
            return (cc, CGPoint(x: c.x+(cc.x-c.x)/lengthToCenter*circle,y:c.y+(cc.y-c.y)/lengthToCenter*circle),
                    CGPoint(x: outer.x+ux*t,y:outer.y+uy*t))
        }
        func mirror(_ p: CGPoint) -> CGPoint { point(c,hypot(p.x-c.x,p.y-c.y),2*mid-atan2(p.x-c.x,c.y-p.y)) }
        let o = corner(r2,true), i = corner(r1,false)
        var p = Path(); p.move(to:o.arc)
        func arc(_ center: CGPoint, _ start: CGPoint, _ end: CGPoint, _ radius: Double, _ clockwise: Bool) {
            p.addArc(center:center,radius:radius,startAngle:.radians(atan2(start.y-center.y,start.x-center.x)),
                     endAngle:.radians(atan2(end.y-center.y,end.x-center.x)),clockwise:clockwise)
        }
        arc(c,o.arc,mirror(o.arc),r2,false)
        arc(mirror(o.center),mirror(o.arc),mirror(o.line),radius,false)
        p.addLine(to:mirror(i.line))
        arc(mirror(i.center),mirror(i.line),mirror(i.arc),radius,false)
        arc(c,mirror(i.arc),i.arc,r1,true)
        arc(i.center,i.arc,i.line,radius,false)
        p.addLine(to:o.line)
        arc(o.center,o.line,o.arc,radius,false)
        p.closeSubpath(); return p
    }
}
