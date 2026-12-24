// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation

@objc(GuDuuMacOperationsProtocol)
protocol GuDuuMacOperationsProtocol {
    func status() -> String
    func perform(_ request: String, completion: @escaping @Sendable (String) -> Void)
    func cancel(_ operation: String)
}
