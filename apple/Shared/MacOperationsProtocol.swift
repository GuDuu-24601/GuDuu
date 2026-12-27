// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

@objc(GuDuuMacOperationsProtocol)
protocol GuDuuMacOperationsProtocol {
    func status() -> String
    func perform(_ request: String, completion: @escaping @Sendable (String) -> Void)
    func cancel(_ operation: String)
    /// Centres the main window's close, minimize and zoom buttons this many points below its top edge.
    @objc optional func placeWindowButtons(center: Double, except title: String)
    /// Moves the main window with the mouse: "start" when the drag begins, "move" while it goes on, "zoom" for a double click.
    @objc optional func dragWindow(_ step: String)
}
