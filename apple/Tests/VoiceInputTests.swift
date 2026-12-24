// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import SwiftUI
@preconcurrency import Speech
@testable import GuDuu

@MainActor
final class VoiceInputTests: XCTestCase {
    func testTranscriptAppendsWithoutReplacingExistingDraft() {
        XCTAssertEqual(VoiceInputModel.append("  hello  ", to: "existing"), "existing\nhello")
        XCTAssertEqual(VoiceInputModel.append("hello", to: "existing\n"), "existing\nhello")
        XCTAssertEqual(VoiceInputModel.append(" \n ", to: "existing"), "existing")
        XCTAssertEqual(VoiceInputModel.append("第一行\n第二行", to: ""), "第一行\n第二行")
    }
    func testRecognitionLocaleMatchesSupportedUILanguages() {
        XCTAssertEqual(VoiceInputModel.locale("zh-Hant"), "zh-TW")
        XCTAssertEqual(VoiceInputModel.locale("en"), "en-US")
        XCTAssertEqual(VoiceInputModel.locale("ja"), "ja-JP")
        XCTAssertEqual(VoiceInputModel.locale("ko"), "ko-KR")
    }
    private func show(_ panel: VoiceComposerPanel) -> UIWindow {
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 600))
        window.rootViewController = UIHostingController(rootView: panel)
        window.makeKeyAndVisible(); window.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        return window
    }
    func testTextOnlyConversationSelectsTextAfterRecording() {
        let voice = VoiceInputModel()
        voice.phase = .review; voice.mode = .both
        let window = show(VoiceComposerPanel(voice: voice, language: "zh-Hant", destination: "ai:thread", audioAvailable: false, audioSupported: false))
        XCTAssertEqual(voice.mode, .text, "Main AI takes text only, so a recording is sent as its transcript")
        voice.phase = .ready; voice.mode = .audio
        RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        XCTAssertEqual(voice.mode, .both, "Audio-only recording would send nothing to Main AI")
        window.isHidden = true
    }
    func testRoomKeepsVoiceChoiceWhileAnotherMessageSends() {
        let voice = VoiceInputModel()
        voice.phase = .review; voice.mode = .both
        let window = show(VoiceComposerPanel(voice: voice, language: "zh-Hant", destination: "!room", audioAvailable: false, audioSupported: true))
        XCTAssertEqual(voice.mode, .both)
        window.isHidden = true
    }
    func testCancelKeepsRecognizedTextAndAllowsRestart() {
        let voice = VoiceInputModel()
        voice.transcript = "keep this"
        voice.cancel()
        XCTAssertFalse(voice.active)
        XCTAssertEqual(voice.transcript, "keep this")
        voice.stop()
        XCTAssertFalse(voice.active)
    }
    func testReleaseTargetHasCancelAndEditZones() {
        XCTAssertEqual(VoiceInputModel.releaseAction(x: -90, y: -80), .cancel)
        XCTAssertEqual(VoiceInputModel.releaseAction(x: 90, y: -80), .edit)
        XCTAssertEqual(VoiceInputModel.releaseAction(x: -90, y: -20), .send)
    }
    func testReleaseWhilePermissionPendingCancelsWithoutSending() {
        let voice = VoiceInputModel()
        var sends = 0
        voice.onQuickSend = { _, _ in sends += 1 }
        voice.phase = .permission; voice.quick = true
        voice.release()
        XCTAssertEqual(voice.phase, .ready)
        XCTAssertFalse(voice.quick)
        XCTAssertEqual(sends, 0)
    }
    func testCancelGestureDiscardsAudioAndNeverSends() {
        let voice = VoiceInputModel()
        var sends = 0
        voice.onQuickSend = { _, _ in sends += 1 }
        voice.phase = .recording; voice.quick = true; voice.releaseAction = .cancel
        voice.release()
        XCTAssertFalse(voice.active)
        XCTAssertFalse(voice.panel)
        XCTAssertNil(voice.audioURL)
        XCTAssertEqual(sends, 0)
    }
    func testPanelReleaseReviewsRatherThanSending() {
        let voice = VoiceInputModel()
        var sends = 0
        voice.onQuickSend = { _, _ in sends += 1 }
        voice.phase = .recording; voice.mode = .audio; voice.quick = false
        voice.release()
        XCTAssertEqual(voice.phase, .review)
        XCTAssertTrue(voice.panel)
        XCTAssertEqual(sends, 0)
    }
    func testInterruptionNeverAutomaticallySends() {
        let voice = VoiceInputModel()
        var sends = 0
        voice.onQuickSend = { _, _ in sends += 1 }
        voice.phase = .recording; voice.mode = .audio; voice.quick = true
        voice.transcript = "retained"
        voice.interrupt()
        XCTAssertEqual(voice.phase, .ready)
        XCTAssertFalse(voice.panel)
        XCTAssertEqual(voice.transcript, "retained")
        XCTAssertEqual(sends, 0)
    }
    func testSpeechAuthorizationReplyFromBackgroundQueue() async {
        let result = await VoiceInputModel.speechAuthorization { callback in
            DispatchQueue.global().async { callback(.authorized) }
        }
        XCTAssertEqual(result, .authorized)
    }
    func testReleaseAfterEarlyRecognitionFailureNeverSends() {
        let voice = VoiceInputModel()
        var sends = 0
        voice.onQuickSend = { _, _ in sends += 1 }
        voice.phase = .review; voice.quick = true; voice.issue = "unavailable"
        voice.release()
        XCTAssertFalse(voice.quick)
        XCTAssertFalse(voice.panel)
        XCTAssertEqual(voice.quickNotice, "unavailable")
        XCTAssertEqual(sends, 0)
    }
    func testHoldEditReturnsTextWithoutOpeningMicrophonePanel() {
        let voice = VoiceInputModel()
        var restored = ""
        voice.onQuickEdit = { text, _ in restored = text }
        voice.phase = .review; voice.quick = true; voice.releaseAction = .edit
        voice.transcript = "edit this"
        voice.release()
        XCTAssertEqual(restored, "edit this")
        XCTAssertFalse(voice.panel)
        XCTAssertFalse(voice.quick)
    }
    func testSuccessfulHoldOnlySendsTextOnceWithoutOpeningPanel() {
        let voice = VoiceInputModel()
        var values: [String] = []
        voice.onQuickSend = { text, _ in values.append(text) }
        voice.phase = .review; voice.quick = true; voice.transcript = "hello"
        voice.release(); voice.release()
        XCTAssertEqual(values, ["hello"])
        XCTAssertFalse(voice.panel)
    }
    func testHoldDoesNotChangeSeparateMicrophoneMode() {
        let microphone = VoiceInputModel()
        microphone.mode = .both
        let hold = VoiceInputModel()
        hold.quick = true; hold.phase = .review; hold.issue = "unavailable"
        hold.release()
        XCTAssertEqual(microphone.mode, .both)
        XCTAssertFalse(microphone.panel)
        XCTAssertFalse(hold.panel)
    }
}

@MainActor
final class VoiceDeliveryContractTests: XCTestCase {
    func testLegacyOutboxStillDecodes() throws {
        let saved = Data(#"{"id":"tx","destination":"!r:test","text":"hello"}"#.utf8)
        XCTAssertNil(try JSONDecoder().decode(HomePending.self,from:saved).audio)
    }
    func testVoiceOutboxRetainsBytesURIAndTransactionAcrossRestart() throws {
        let audio = VoiceMessageDraft(data:Data([1,2,3]),duration:1.25,uri:"mxc://test/media")
        let pending = HomePending(id:"same-transaction",destination:"!r:test",text:"hi",audio:audio)
        let restored = try JSONDecoder().decode(HomePending.self,from:JSONEncoder().encode(pending))
        XCTAssertEqual(restored.id,pending.id)
        XCTAssertEqual(restored.audio?.data,audio.data)
        XCTAssertEqual(restored.audio?.uri,audio.uri)
        let body = NodeJSON.object(try XCTUnwrap(restored.audio).content(text:restored.text))
        XCTAssertEqual(body["msgtype"].text,"m.audio")
        XCTAssertEqual(body["info"]["duration"].number,1250)
        XCTAssertEqual(body["co.guduu.transcript"].text,"hi")
        XCTAssertEqual(NodeJSON.object(audio.content(text:""))["co.guduu.transcript"],.null)
    }
    func testInvalidVoiceNeverValidated() {
        for duration in [Double.nan,Double.infinity,0,-1,62] {
            XCTAssertThrowsError(try VoiceMessageDraft(data:Data([1]),duration:duration).validate())
        }
        XCTAssertThrowsError(try VoiceMessageDraft(data:Data(),duration:1).validate())
        XCTAssertThrowsError(try VoiceMessageDraft(data:Data(repeating:0,count:4*1024*1024+1),duration:1).validate())
    }
    func testMediaURLsCannotInjectForeignRequests() throws {
        XCTAssertEqual(try HomeAPI.audioDownloadPath("mxc://test/media"),"/_matrix/client/v1/media/download/test/media")
        for uri in ["https://evil.test/file","mxc://user:pass@test/file","mxc://test/a/b","mxc://test/file?token=x","mxc://test/file#x"] {
            XCTAssertThrowsError(try HomeAPI.audioDownloadPath(uri))
        }
    }
    func testNotificationPayloadProtectsContentAndScopesOwner() throws {
        let origin = URL(string:"https://app.guduu.co")!
        let p = try PhoneNotifications.registration(token:String(repeating:"a",count:64),owner:"@me:test",origin:origin,language:"en")
        XCTAssertEqual(p["data"]["format"].text,"event_id_only")
        XCTAssertEqual(p["data"]["url"].text,"https://app.guduu.co/_matrix/push/v1/notify")
        XCTAssertEqual(p["append"],.bool(false))
        XCTAssertNotEqual(PhoneNotifications.ownerTag("@me:test",origin:origin),PhoneNotifications.ownerTag("@other:test",origin:origin))
        XCTAssertNotEqual(PhoneNotifications.ownerTag("@me:test",origin:origin),PhoneNotifications.ownerTag("@me:test",origin:URL(string:"https://app.staging.example.com")!))
        XCTAssertThrowsError(try PhoneNotifications.registration(token:"not-a-token",owner:"@me:test",origin:origin,language:"en"))
    }
}

@MainActor
final class SharedAudioSessionTests: XCTestCase {
    func testSessionStaysOwnedUntilLastHolderReleases() throws {
        let first = UUID(), second = UUID()
        let baseline = SharedAudioSession.holderCount
        try SharedAudioSession.acquire(first, category: .playback, mode: .default)
        try SharedAudioSession.acquire(second, category: .playback, mode: .default)
        XCTAssertEqual(SharedAudioSession.holderCount, baseline + 2)
        SharedAudioSession.release(first)
        XCTAssertEqual(SharedAudioSession.holderCount, baseline + 1, "One card disappearing must not end another card's playback")
        SharedAudioSession.release(first)
        XCTAssertEqual(SharedAudioSession.holderCount, baseline + 1, "Releasing a lease twice is harmless")
        SharedAudioSession.release(second)
        XCTAssertEqual(SharedAudioSession.holderCount, baseline)
    }
}
