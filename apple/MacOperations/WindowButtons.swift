// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import AppKit

/// Lines the window's own three buttons up with the app's top bar. A toolbar would do that by itself,
/// but it takes every mouse click in the bar, so the app's own buttons there never got one.
@MainActor final class WindowButtons {
    static let shared = WindowButtons()
    private var center = 0.0, excluded = "", started = false

    func start(center: Double, except title: String) {
        self.center = center; excluded = title
        if !started {
            started = true
            // The system puts the buttons back whenever it lays the title bar out.
            for name in [NSWindow.didResizeNotification, NSWindow.didBecomeKeyNotification, NSWindow.didResignKeyNotification,
                         NSWindow.didBecomeMainNotification, NSWindow.didEndLiveResizeNotification, NSWindow.didExitFullScreenNotification] {
                NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { note in
                    let window = note.object as? NSWindow
                    MainActor.assumeIsolated { if let window { WindowButtons.shared.place(window) } }
                }
            }
        }
        NSApp.windows.forEach(place)
    }

    private var grip: (window: NSWindow, mouse: NSPoint, origin: NSPoint)?

    func drag(_ step: String) {
        guard let window = NSApp.currentEvent?.window, window.sheetParent == nil,
              !window.styleMask.contains(.fullScreen) else { return }
        switch step {
        case "zoom": window.performZoom(nil)
        case "start": grip = (window, NSEvent.mouseLocation, window.frame.origin)
        default:
            guard let grip, grip.window === window else { return }
            // Measured on the screen: the window itself moves, so a point inside it would make the drag shake.
            let mouse = NSEvent.mouseLocation
            window.setFrameOrigin(NSPoint(x: grip.origin.x + mouse.x - grip.mouse.x, y: grip.origin.y + mouse.y - grip.mouse.y))
        }
    }

    private func place(_ window: NSWindow) {
        // Sheets are windows too; their title bar must stay out of the way of their own close button.
        guard window.title != excluded, window.toolbar == nil, window.sheetParent == nil, !window.isSheet,
              window.styleMask.isSuperset(of: [.titled, .miniaturizable]), !window.styleMask.contains(.fullScreen),
              let close = window.standardWindowButton(.closeButton), !close.isHidden, let bar = close.superview, let container = bar.superview else { return }
        let height = center * 2
        container.frame = NSRect(x: container.frame.minX, y: window.frame.height - height, width: container.frame.width, height: height)
        bar.frame = container.bounds
        for (index, kind) in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].enumerated() {
            guard let button = window.standardWindowButton(kind) else { continue }
            button.setFrameOrigin(NSPoint(x: 19 + Double(index) * 23, y: (height - button.frame.height) / 2))
        }
    }
}
