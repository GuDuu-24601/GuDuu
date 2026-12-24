// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UIKit
import AVFoundation

struct SettingsPagePresentation: ViewModifier {
    var viewport: CGSize
    @ViewBuilder func body(content: Content) -> some View {
        #if targetEnvironment(macCatalyst)
        let followsWindow = true
        #else
        let followsWindow = viewport.width >= 760
        #endif
        if followsWindow {
            let page = content.frame(width: max(1, min(1440, viewport.width - 64)),
                                     height: max(1, min(1000, viewport.height - 64)))
            if #available(iOS 18.0, *) { page.presentationSizing(.fitted) }
            else { page }
        } else {
            if #available(iOS 18.0, *) { content.presentationSizing(.page) }
            else { content }
        }
    }
}
