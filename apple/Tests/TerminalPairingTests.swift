// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

@MainActor final class TerminalPairingTests: XCTestCase {
    private func code(host: String = "mac", key: Data = Data(repeating: 7, count: 32), expires: Double, version: Double = 1) throws -> String {
        let value: NodeJSON = .object(["v": .number(version), "host": .string(host), "key": .string(key.base64EncodedString()), "expires": .number(expires)])
        return TerminalPairCode.prefix + (try JSONEncoder().encode(value)).base64EncodedString()
    }

    func testPairingCodeTellsInvalidFromExpired() throws {
        let valid = try TerminalPairCode(code(expires: 200), now: 100)
        XCTAssertEqual(valid.host, "mac"); XCTAssertEqual(valid.secret.count, 32); XCTAssertEqual(valid.expires, 200)
        XCTAssertThrowsError(try TerminalPairCode(code(expires: 100), now: 100)) { XCTAssertEqual($0 as? TerminalPairFailure, .expiredCode) }
        let invalid = ["", "https://guduu.co", TerminalPairCode.prefix + "???", try code(host: "", expires: 200), try code(key: Data([1]), expires: 200), try code(expires: 200, version: 2)]
        for text in invalid {
            XCTAssertThrowsError(try TerminalPairCode(text, now: 100)) { XCTAssertEqual($0 as? TerminalPairFailure, .invalidCode) }
        }
    }

    func testRefusedCodeIsExplainedAndLeavesNothingToReconnect() async throws {
        let workspace = LocalTerminalWorkspace(account: UUID().uuidString)
        defer { workspace.stop() }
        await workspace.pair("not a code")
        XCTAssertEqual(workspace.notice, "code_invalid")
        await workspace.pair(try code(expires: Date().timeIntervalSince1970 - 1))
        XCTAssertEqual(workspace.notice, "code_expired")
        XCTAssertFalse(workspace.running); XCTAssertFalse(workspace.pairing); XCTAssertFalse(workspace.canReconnect)
    }

    func testMessageIsKeptUnlessItWasQueued() {
        let workspace = LocalTerminalWorkspace(account: UUID().uuidString)
        XCTAssertFalse(workspace.submit("hello")); XCTAssertEqual(workspace.notice, "input_failed")
        workspace.running = true; workspace.notice = ""
        XCTAssertFalse(workspace.submit("")); XCTAssertEqual(workspace.notice, "")
        XCTAssertFalse(workspace.submit(String(repeating: "a", count: 17_000))); XCTAssertEqual(workspace.notice, "input_too_long")
        workspace.notice = ""
        // Text and Return are queued together or not at all.
        for _ in 0..<16 { XCTAssertTrue(workspace.submit("hello")) }
        XCTAssertFalse(workspace.submit("hello")); XCTAssertEqual(workspace.notice, "input_failed")
        workspace.reconnecting = true
        XCTAssertFalse(workspace.input(Data([13])))
    }

    func testPhoneSkipsAnswersTheMacAlreadyGave() {
        for reply in ["\u{1b}[?1;2c", "\u{1b}[>0;276;0c", "\u{1b}[12;40R", "\u{1b}[0n", "\u{1b}[?0u", "\u{1b}[?2026;2$y", "\u{1b}]11;rgb:0000/0000/0000\u{1b}\\", "\u{1b}P1$r0m\u{1b}\\"] {
            XCTAssertTrue(TerminalEmulatorView.isAutomaticReply(Data(reply.utf8)), reply)
        }
        for typed in ["a", "c", "\r", "\t", "\u{1b}", "\u{3}", "\u{1b}[A", "\u{1b}[B", "\u{1b}[Z", "\u{1b}[3~", "\u{1b}OA", "\u{1b}[200~hi\u{1b}[201~"] {
            XCTAssertFalse(TerminalEmulatorView.isAutomaticReply(Data(typed.utf8)), typed)
        }
    }

    func testPhoneTerminalFitsEveryMacColumnAndRow() {
        for (columns, rows) in [(100, 28), (163, 47)] {
            let view = TerminalEmulatorView.makeTerminal(font: TerminalEmulatorView.phoneFont)
            view.frame = CGRect(origin: .zero, size: TerminalEmulatorView.size(columns: columns, rows: rows))
            view.layoutIfNeeded()
            XCTAssertEqual(view.getTerminal().cols, columns)
            XCTAssertEqual(view.getTerminal().rows, rows)
        }
    }

    /// A frame on a wide terminal must close at its own column, on the same grid as the text.
    func testFrameLinesStayOnTheTextGrid() throws {
        let columns = 179, rows = 6
        for font in [TerminalEmulatorView.font, TerminalEmulatorView.phoneFont] {
            let view = TerminalEmulatorView.makeTerminal(font: font)
            let cell = ("W" as NSString).size(withAttributes: [.font: view.font]).width
            view.nativeBackgroundColor = .white; view.nativeForegroundColor = .black
            view.frame = CGRect(x: 0, y: 0, width: ceil((CGFloat(columns) + 0.5) * cell), height: 160)
            view.layoutIfNeeded()
            XCTAssertEqual(view.getTerminal().cols, columns)
            let line = "│" + String(repeating: " ", count: columns - 2) + "│"
            view.feed(text: "\u{1b}[?25l" + Array(repeating: line, count: rows).joined(separator: "\r\n"))
            let format = UIGraphicsImageRendererFormat(); format.scale = 2; format.opaque = true
            let image = UIGraphicsImageRenderer(size: view.bounds.size, format: format).image { view.layer.render(in: $0.cgContext) }
            let picture = try XCTUnwrap(image.cgImage), width = picture.width, height = picture.height
            var pixels = [UInt8](repeating: 255, count: width * height)
            let context = try XCTUnwrap(CGContext(data: &pixels, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width,
                                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue))
            context.draw(picture, in: CGRect(x: 0, y: 0, width: width, height: height))
            let inked = (width / 2..<width).filter { x in (0..<height).contains { pixels[$0 * width + x] < 160 } }
            let middle = CGFloat(try XCTUnwrap(inked.first) + (try XCTUnwrap(inked.last)) + 1) / 2 / 2
            XCTAssertEqual(middle, (CGFloat(columns) - 0.5) * cell, accuracy: 1.5, "font \(font)")
        }
    }

    func testEveryNoticeHasTextInAllLanguages() throws {
        let keys = ["code_invalid", "code_expired", "mac_missing", "pair_failed", "network_failed", "input_failed", "input_uncertain", "input_too_long",
                    "connection_lost", "reconnecting", "exited", "output_gap", "inference_failed", "review_on_mac", "node_unavailable", "start_failed",
                    "sandboxed_host", "pair_step1", "pair_step2", "pair_step3"]
        for language in ["en", "zh-Hant", "ja", "ko"] {
            let bundle = try XCTUnwrap(Bundle(path: try XCTUnwrap(Bundle.main.path(forResource: language, ofType: "lproj"))))
            for key in keys { XCTAssertNotEqual(bundle.localizedString(forKey: "terminal.local." + key, value: "?", table: nil), "?", language + " " + key) }
        }
    }
}
