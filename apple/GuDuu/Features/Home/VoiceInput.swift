// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
@preconcurrency import Speech
@preconcurrency import AVFoundation

@MainActor
final class VoiceInputModel: ObservableObject {
    enum Phase { case ready, permission, recording, finishing, review }
    enum Mode: Int, CaseIterable { case both, audio, text
        var key: String { switch self { case .both: "both"; case .audio: "audio"; case .text: "text" } }
    }
    enum ReleaseAction { case send, cancel, edit }
    @Published var phase: Phase = .ready
    @Published var transcript = ""
    @Published var issue: String?
    @Published var mode: Mode = .both
    @Published var panel = false
    @Published var quick = false
    @Published var quickNotice: String?
    @Published var releaseAction: ReleaseAction = .send
    @Published var samples: [Float] = []
    @Published var duration: Double = 0
    @Published var playing = false
    private(set) var audioURL: URL?
    private(set) var destination = ""
    private var shouldAutoSend = false
    private var fingerReleased = false
    var onQuickSend: ((String, String) -> Void)?
    var onQuickEdit: ((String, String) -> Void)?
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var recognition: SFSpeechRecognitionTask?
    private var player: AVAudioPlayer?
    private var playbackTimer: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private var generation = UUID()
    private var installedTap = false
    private var sessionActive = false
    private let recordingLease = UUID()
    private let playbackLease = UUID()
    var active: Bool { phase == .permission || phase == .recording || phase == .finishing }
    var hasAudio: Bool { audioURL != nil && duration > 0 }
    static func locale(_ language: String) -> String {
        if language.hasPrefix("zh") { return "zh-TW" }
        return ["ja":"ja-JP", "ko":"ko-KR"][language] ?? "en-US"
    }
    static func append(_ text: String, to draft: String) -> String {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return draft }
        return draft.isEmpty ? clean : draft + (draft.last?.isWhitespace == true ? "" : "\n") + clean
    }
    static func releaseAction(x: CGFloat, y: CGFloat) -> ReleaseAction {
        guard y < -55 else { return .send }
        return x < 0 ? .cancel : .edit
    }
    func begin(language: String, destination: String, quick: Bool) {
        guard !active else { return }
        self.destination = destination; self.quick = quick; self.releaseAction = .send
        if quick { mode = .text; panel = false; quickNotice = nil }
        // Set the phase synchronously so a short release during authorization cannot start a late recording.
        resetCapture(); phase = .permission
        let id = generation
        Task { await capture(language: language, id: id) }
    }
    func start(language: String) async { begin(language: language, destination: destination, quick: false) }
    private func resetCapture() {
        stopPlayback(); stopAudio(); recognition?.cancel(); recognition = nil; request = nil
        deadline?.cancel(); generation = UUID(); shouldAutoSend = false; fingerReleased = false
        deleteAudio(); transcript = ""; samples = []; duration = 0; issue = nil
    }
    // Speech invokes authorization on its private queue. Never inherit MainActor here.
    nonisolated static func speechAuthorization(
        request: @Sendable (@escaping @Sendable (SFSpeechRecognizerAuthorizationStatus) -> Void) -> Void = { callback in
            SFSpeechRecognizer.requestAuthorization(callback)
        }
    ) async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { continuation in
            request { @Sendable status in continuation.resume(returning: status) }
        }
    }
    private func capture(language: String, id: UUID) async {
        let microphone = await AVAudioApplication.requestRecordPermission()
        guard generation == id else { return }
        guard microphone else { fail("permission"); return }
        var recognizer: SFSpeechRecognizer?
        if mode != .audio {
            let authorization = await Self.speechAuthorization()
            guard generation == id else { return }
            guard authorization == .authorized else { fail("permission"); return }
            recognizer = SFSpeechRecognizer(locale: Locale(identifier: Self.locale(language)))
            guard recognizer?.isAvailable == true else { fail("unavailable"); return }
        }
        do {
            try SharedAudioSession.acquire(recordingLease, category: .record, mode: .measurement); sessionActive = true
            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else { fail("microphone"); return }
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("voice-" + UUID().uuidString + ".m4a")
            let file = try AVAudioFile(forWriting: url, settings: [AVFormatIDKey: kAudioFormatMPEG4AAC,
                AVSampleRateKey: format.sampleRate, AVNumberOfChannelsKey: format.channelCount, AVEncoderBitRateKey: 64000])
            audioURL = url
            var bufferRequest: SFSpeechAudioBufferRecognitionRequest?
            if let recognizer {
                let value = SFSpeechAudioBufferRecognitionRequest()
                value.shouldReportPartialResults = true
                value.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
                bufferRequest = value; request = value
                recognition = recognizer.recognitionTask(with: value) { @Sendable [weak self] result, error in
                    let text = result?.bestTranscription.formattedString
                    let final = result?.isFinal == true
                    let failed = error != nil
                    Task { @MainActor [weak self] in
                        guard let self, self.generation == id else { return }
                        if let text { self.transcript = text }
                        if final || failed {
                            if failed && self.transcript.isEmpty { self.issue = "recognition" }
                            self.finish()
                        }
                    }
                }
            }
            let capturedRequest = bufferRequest
            input.installTap(onBus: 0, bufferSize: 4096, format: format) { @Sendable [weak self] buffer, _ in
                do { try file.write(from: buffer) }
                catch { Task { @MainActor [weak self] in
                    guard let self, self.generation == id else { return }; self.fail("microphone")
                }; return }
                capturedRequest?.append(buffer)
                let seconds = Double(buffer.frameLength) / format.sampleRate
                let values = buffer.floatChannelData?[0]
                var peak: Float = 0
                if let values { for i in 0..<Int(buffer.frameLength) { peak = max(peak, abs(values[i])) } }
                let level = min(1, peak * 5)
                Task { @MainActor [weak self] in
                    guard let self, self.generation == id, self.phase == .recording else { return }
                    self.duration += seconds; self.samples.append(level)
                    if self.samples.count > 48 { self.samples.removeFirst() }
                }
            }
            installedTap = true
            engine.prepare(); try engine.start(); phase = .recording
            deadline = Task { [weak self] in
                try? await Task.sleep(for: .seconds(60))
                guard !Task.isCancelled else { return }
                // Time limits never auto-send a still-held recording.
                self?.interrupt()
            }
        } catch { fail("microphone") }
    }
    func release() {
        fingerReleased = true
        if quick && phase == .review { completeQuick(); return }
        guard active else { return }
        if phase == .permission {
            let fromHold = quick
            cancel(); panel = !fromHold
            return
        }
        if quick && releaseAction == .cancel { cancel(); panel = false; return }
        shouldAutoSend = quick && releaseAction == .send
        // A hold always stays on the overlay until transcription finishes.
        // Only the microphone-button flow owns the recording/review panel.
        if !quick { panel = true }
        stop()
    }
    private func completeQuick() {
        let value = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
        let target = destination
        let action = releaseAction
        let failure = issue
        cancel(); panel = false
        if action == .cancel { return }
        if failure == nil && !value.isEmpty && action == .send {
            onQuickSend?(value, target)
        } else {
            if !value.isEmpty { onQuickEdit?(value, target) }
            quickNotice = failure ?? (value.isEmpty ? "empty" : nil)
        }
    }
    func stop() {
        if phase == .permission { cancel(); return }
        guard phase == .recording else { return }
        phase = .finishing; stopAudio(); request?.endAudio(); deadline?.cancel()
        if mode == .audio { finish(); return }
        deadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }; self?.finish()
        }
    }
    func interrupt() {
        shouldAutoSend = false
        if quick { fingerReleased = true; releaseAction = .edit }
        else { panel = true }
        if phase == .review && quick { completeQuick() } else { stop() }
    }
    private func stopAudio() {
        engine.stop()
        if installedTap { engine.inputNode.removeTap(onBus: 0); installedTap = false }
        if sessionActive { SharedAudioSession.release(recordingLease); sessionActive = false }
    }
    private func finish() {
        shouldAutoSend = false; generation = UUID(); deadline?.cancel(); deadline = nil
        stopAudio(); request?.endAudio(); recognition?.cancel(); recognition = nil; request = nil
        phase = .review
        if quick {
            panel = false
            if fingerReleased { completeQuick() }
        } else { panel = true }
    }
    private func fail(_ code: String) { issue = code; shouldAutoSend = false; finish() }
    func cancel() {
        shouldAutoSend = false; generation = UUID(); deadline?.cancel(); deadline = nil
        stopAudio(); recognition?.cancel(); recognition = nil; request = nil
        stopPlayback(); deleteAudio(); phase = .ready; quick = false
    }
    private func deleteAudio() { if let audioURL { try? FileManager.default.removeItem(at: audioURL) }; audioURL = nil }
    func stopPlayback() {
        playbackTimer?.cancel(); playbackTimer = nil; player?.stop(); player = nil; playing = false
        SharedAudioSession.release(playbackLease)
    }
    func togglePlayback() {
        if playing { stopPlayback(); return }
        guard let audioURL, !active else { return }
        do {
            try SharedAudioSession.acquire(playbackLease, category: .playback, mode: .default)
            player = try AVAudioPlayer(contentsOf: audioURL); playing = player?.play() == true
            playbackTimer = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .milliseconds(200))
                    guard !Task.isCancelled else { return }
                    if self?.player?.isPlaying != true { self?.stopPlayback(); return }
                }
            }
        } catch { issue = "microphone"; stopPlayback() }
    }
}

func voiceCopy(_ key: String, _ language: String) -> String {
    let strings: [String: [String]] = AuthCopy.variantTable("VoiceInput.strings", languages: ["zh-Hant", "en", "ja", "ko"])
    let index = language.hasPrefix("zh") ? 0 : language == "ja" ? 2 : language == "ko" ? 3 : 1
    return strings[key]?[index] ?? key
}

struct VoiceWaveform: View {
    let samples: [Float]
    var body: some View {
        GeometryReader { geometry in
            let values = samples.isEmpty ? [Float](repeating: 0, count: 40) : samples
            HStack(spacing: 3) {
                ForEach(Array(values.enumerated()), id: \.offset) { _, value in
                    Capsule().fill(TerminalTheme.accent.opacity(0.8))
                        .frame(width: max(2, (geometry.size.width - CGFloat(values.count - 1) * 3) / CGFloat(values.count)), height: max(3, CGFloat(value) * geometry.size.height))
                }
            }.frame(height: geometry.size.height)
        }.frame(height: 30).accessibilityHidden(true)
    }
}

struct VoiceComposerPanel: View {
    @ObservedObject var voice: VoiceInputModel
    let language: String
    let destination: String
    var audioAvailable = false
    /// Whether this conversation accepts voice messages at all (rooms that are
    /// not encrypted). Main AI accepts text only. Unlike audioAvailable it does
    /// not change while another message is being sent.
    var audioSupported = true
    private func t(_ key: String) -> String { voiceCopy(key, language) }
    private var modes: [VoiceInputModel.Mode] {
        voice.phase == .review ? [.both, .audio, .text] : [.both, .audio]
    }
    private var languageName: String {
        AuthCopy.text("dictionary.VoiceInput.1", language: AuthCopy.languages.contains(language) ? language : "en")
    }
    private func normalizeRecordingMode() {
        if voice.phase == .ready && voice.mode == .text { voice.mode = .both }
        // Where only text can be sent (Main AI, encrypted rooms), never leave a
        // mode selected that cannot send: record with transcription, send text.
        if !audioSupported && voice.mode == .audio && !voice.active { voice.mode = voice.phase == .review ? .text : .both }
        if !audioSupported && voice.phase == .review && voice.mode == .both { voice.mode = .text }
    }
    private func unavailable(_ mode: VoiceInputModel.Mode) -> Bool {
        !audioSupported && (mode == .audio || (mode == .both && voice.phase == .review))
    }
    var body: some View {
        VStack(spacing: 14) {
            if voice.phase == .review {
                if voice.mode != .text, voice.hasAudio {
                    HStack(spacing: 10) {
                        Button { voice.togglePlayback() } label: { Image(systemName: voice.playing ? "pause.fill" : "play.fill").frame(width: 40, height: 40) }
                            .accessibilityLabel(t("play"))
                        VoiceWaveform(samples: voice.samples)
                        Text(String(format: "%d:%02d", Int(voice.duration)/60, Int(voice.duration)%60)).font(.system(size: 12, design: .monospaced))
                    }.padding(.horizontal, 8).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                }
            }
            HStack(spacing: 4) {
                ForEach(modes, id: \.rawValue) { mode in
                    Button {
                        voice.mode = mode
                    } label: {
                        Text(t(voice.phase == .review ? (mode == .audio ? "audioOnly" : mode == .text ? "textOnly" : "both") : mode.key))
                            .font(.system(size: 13, weight: voice.mode == mode ? .semibold : .regular))
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .background(voice.mode == mode ? TerminalTheme.button : .clear, in: Capsule())
                            .foregroundStyle(voice.mode == mode ? TerminalTheme.buttonInk : TerminalTheme.ink)
                    }.buttonStyle(.plain).disabled(voice.active || unavailable(mode))
                        .opacity(unavailable(mode) ? 0.35 : 1)
                        .accessibilityAddTraits(voice.mode == mode ? .isSelected : [])
                }
            }
            .padding(4)
            .background(TerminalTheme.ink.opacity(0.045), in: Capsule())
            .frame(maxWidth: voice.phase == .review ? .infinity : 320)
            .contentShape(Rectangle()).highPriorityGesture(DragGesture(minimumDistance: 25).onEnded { value in
                guard !voice.active, abs(value.translation.width) > abs(value.translation.height) else { return }
                let current = modes.firstIndex(of: voice.mode) ?? 0
                let next = min(modes.count - 1, max(0, current + (value.translation.width < 0 ? 1 : -1)))
                if !unavailable(modes[next]) { voice.mode = modes[next] }
            }).accessibilityIdentifier("voice.modes")
            if voice.phase == .review {
                if !audioSupported || (voice.mode != .text && !audioAvailable) {
                    Text(t(audioSupported ? "audioBusy" : "audioPending")).font(.system(size: 12)).foregroundStyle(.secondary)
                }
                HStack {
                    Button(t("again")) { voice.cancel() }
                    Spacer()
                    Button { voice.cancel(); voice.panel = false } label: {
                        TerminalControlIcon(symbol: "xmark")
                    }.accessibilityLabel(t("close"))
                }
            } else {
                Text(t(voice.phase == .permission ? "permissionStatus" : voice.phase == .finishing ? "finishing" : voice.phase == .recording ? "recording" : "hold"))
                    .font(.system(size: 13)).foregroundStyle(.secondary)
                if voice.phase == .recording { VoiceWaveform(samples: voice.samples) }
                ZStack {
                    Circle().fill(TerminalTheme.button)
                    Image(systemName: voice.phase == .recording ? "waveform" : "mic.fill")
                        .font(.system(size: 28)).foregroundStyle(TerminalTheme.buttonInk)
                }.frame(width: 84, height: 84)
                    .background(VoiceHoldSurface(enabled: !voice.active || voice.phase == .recording, action: { _, state in
                        if state == .began { voice.begin(language: language, destination: destination, quick: false) }
                        if state == .ended { voice.release() }
                        if state == .cancelled { voice.interrupt() }
                    }))
                    .accessibilityElement().accessibilityLabel(t("hold"))
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction {
                        if voice.active { voice.stop() } else { voice.begin(language: language, destination: destination, quick: false) }
                    }
                    .accessibilityIdentifier("voice.hold")
                Text(languageName + " · 60s").font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
            }
            if let issue = voice.issue {
                GuDuuNotice(t(issue))
                if issue == "permission" {
                    Button(t("settings")) { if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) } }
                }
            }
        }.padding(.horizontal, 14).padding(.bottom, 12)
            .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .onAppear { normalizeRecordingMode() }
            .onChange(of: voice.phase) { _, _ in normalizeRecordingMode() }
            .onChange(of: audioSupported) { _, _ in normalizeRecordingMode() }
    }
}

struct VoiceHoldOverlay: View {
    @ObservedObject var voice: VoiceInputModel
    let language: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    var body: some View {
        GeometryReader { geometry in
            let size = geometry.size
            let level = CGFloat(voice.samples.last ?? 0)
            ZStack {
                Color.black.opacity(0.72)
                if !voice.transcript.isEmpty {
                    Text(voice.transcript).font(.system(size: 22, weight: .medium))
                        .foregroundStyle(.white).multilineTextAlignment(.center).lineLimit(6)
                        .frame(width: size.width - 48)
                        .position(x: size.width / 2, y: size.height * 0.35)
                }
                Circle().fill(TerminalTheme.button)
                    .frame(width: size.width * 0.11, height: size.width * 0.11)
                    .shadow(color: TerminalTheme.button.opacity(0.75), radius: 14 + level * 12)
                    // The screen behind is always dimmed, so use the brighter blue made for dark surfaces.
                    .environment(\.colorScheme, .dark)
                    .scaleEffect(reduceMotion ? 1 : 1 + level * 0.3)
                    .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: level)
                    .position(x: size.width / 2, y: size.height * 0.46)
                if voice.phase == .permission || voice.phase == .finishing || voice.issue != nil {
                    Text(voiceCopy(voice.issue ?? (voice.phase == .permission ? "permissionStatus" : "finishing"), language))
                        .font(.system(size: 13)).foregroundStyle(.white.opacity(0.8)).multilineTextAlignment(.center).frame(width: size.width - 48)
                        .position(x: size.width / 2, y: size.height * 0.56)
                }
                VoiceHoldWing().fill(voice.releaseAction == .cancel ? TerminalTheme.button : Color.white.opacity(0.13))
                VoiceHoldWing().scale(x: -1, y: 1, anchor: .center)
                    .fill(voice.releaseAction == .edit ? TerminalTheme.button : Color.white.opacity(0.13))
                Text(voiceCopy("cancel", language)).rotationEffect(.degrees(-12))
                    .foregroundStyle(voice.releaseAction == .cancel ? TerminalTheme.buttonInk : .white)
                    .position(x: size.width * 0.2, y: size.height * 0.82)
                Text(voiceCopy("edit", language)).rotationEffect(.degrees(12))
                    .foregroundStyle(voice.releaseAction == .edit ? TerminalTheme.buttonInk : .white)
                    .position(x: size.width * 0.8, y: size.height * 0.82)
                VoiceHoldDome().fill(LinearGradient(colors: [Color.white.opacity(0.5), Color.white.opacity(0.62)], startPoint: .top, endPoint: .bottom))
                VoiceHoldDome().stroke(Color.white.opacity(0.45), lineWidth: 3)
            }.font(.system(size: 20, weight: .medium))
        }.ignoresSafeArea().allowsHitTesting(false).accessibilityIdentifier("voice.hold.overlay")
    }
}

private struct VoiceHoldWing: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: 0, y: r.height * 0.805))
        p.addCurve(to: CGPoint(x: r.width * 0.35, y: r.height * 0.77), control1: CGPoint(x: r.width * 0.12, y: r.height * 0.788), control2: CGPoint(x: r.width * 0.26, y: r.height * 0.776))
        p.addCurve(to: CGPoint(x: r.width * 0.45, y: r.height * 0.824), control1: CGPoint(x: r.width * 0.46, y: r.height * 0.755), control2: CGPoint(x: r.width * 0.49, y: r.height * 0.802))
        p.addQuadCurve(to: CGPoint(x: r.width * 0.4, y: r.height * 0.84), control: CGPoint(x: r.width * 0.44, y: r.height * 0.837))
        p.addQuadCurve(to: CGPoint(x: 0, y: r.height * 0.89), control: CGPoint(x: r.width * 0.17, y: r.height * 0.855))
        p.closeSubpath(); return p
    }
}
private struct VoiceHoldDome: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: -4, y: r.height * 0.905))
        p.addQuadCurve(to: CGPoint(x: r.width + 4, y: r.height * 0.905), control: CGPoint(x: r.midX, y: r.height * 0.815))
        p.addLine(to: CGPoint(x: r.width + 4, y: r.height + 4))
        p.addLine(to: CGPoint(x: -4, y: r.height + 4)); p.closeSubpath(); return p
    }
}

/// Tracks the same finger from the input through release without presenting a new modal.
struct VoiceHoldSurface: UIViewRepresentable {
    let enabled: Bool
    let action: (CGSize, UIGestureRecognizer.State) -> Void
    func makeUIView(context: Context) -> Observer { Observer() }
    func updateUIView(_ view: Observer, context: Context) { view.available = enabled; view.action = action }
    static func dismantleUIView(_ view: Observer, coordinator: ()) { view.detach() }
    final class Observer: UIView, UIGestureRecognizerDelegate {
        var available = true
        var action: (CGSize, UIGestureRecognizer.State) -> Void = { _, _ in }
        private var start = CGPoint.zero
        private weak var observedWindow: UIWindow?
        private lazy var hold: UILongPressGestureRecognizer = {
            let value = UILongPressGestureRecognizer(target: self, action: #selector(changed(_:)))
            value.minimumPressDuration = 0.4; value.allowableMovement = 16
            value.cancelsTouchesInView = true; value.delegate = self; return value
        }()
        override func didMoveToWindow() { super.didMoveToWindow(); detach(); observedWindow = window; window?.addGestureRecognizer(hold) }
        func detach() { observedWindow?.removeGestureRecognizer(hold); observedWindow = nil }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard available, bounds.contains(touch.location(in: self)), window?.rootViewController?.presentedViewController == nil else { return false }
            start = touch.location(in: window); return true
        }
        @objc private func changed(_ gesture: UILongPressGestureRecognizer) {
            let point = gesture.location(in: window)
            action(CGSize(width: point.x-(window?.bounds.midX ?? start.x), height: point.y-start.y), gesture.state)
        }
    }
}

/// The outbox owns the bytes until delivery is acknowledged; never a temporary-file reference.
struct VoiceMessageDraft: Codable {
    let data: Data
    let duration: Double
    var uri: String?
    func validate() throws {
        guard !data.isEmpty, data.count <= 4 * 1024 * 1024,
              duration.isFinite, duration > 0, duration <= 61 else {
            throw NodeFailure(status:400,code:"VOICE_INVALID")
        }
        if let uri { _ = try HomeAPI.audioDownloadPath(uri) }
    }
    func content(text: String) -> [String:NodeJSON] {
        var value: [String:NodeJSON] = [
            "msgtype":.string("m.audio"), "body":.string("voice.m4a"),
            "url":.string(uri ?? ""),
            "info":.object(["mimetype":.string("audio/mp4"),"size":.number(Double(data.count)),
                            "duration":.number((duration * 1000).rounded())])]
        if !text.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty {
            value["co.guduu.transcript"] = .string(String(text.prefix(12000)))
        }
        return value
    }
}

struct VoiceHistoryCard: View {
    let content: NodeJSON
    let api: HomeAPI
    let own: Bool
    @State private var player: AVAudioPlayer?
    @State private var playing = false
    @State private var loading = false
    @State private var failure = false
    @State private var temporary: URL?
    @State private var audioLease = UUID()
    @State private var finished: Task<Void,Never>?
    @State private var generation = UUID()
    var body: some View {
        HStack {
            if own { Spacer(minLength:44) }
            VStack(alignment:.leading,spacing:10) {
                Button {
                    if playing { stop(); return }
                    guard !loading else { return }
                    loading = true; failure = false
                    let id = generation
                    Task { @MainActor in
                        defer { if generation == id { loading = false } }
                        do {
                            let path = try HomeAPI.audioDownloadPath(content["url"].text)
                            let bytes = try await api.media(path:path)
                            guard generation == id else { return }
                            let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".m4a")
                            try bytes.write(to:url,options:[.atomic,.completeFileProtection])
                            temporary = url
                            try SharedAudioSession.acquire(audioLease, category: .playback, mode: .default)
                            let audio = try AVAudioPlayer(contentsOf:url)
                            player = audio; playing = audio.play()
                            guard playing else { throw AuthFailure.invalidResponse }
                            finished = Task { @MainActor in
                                while !Task.isCancelled && audio.isPlaying { try? await Task.sleep(for:.milliseconds(200)) }
                                if !Task.isCancelled { stop() }
                            }
                        } catch { if generation == id { stop(); failure = true } }
                    }
                } label: {
                    HStack(spacing:12) {
                        Image(systemName:loading ? "hourglass" : playing ? "pause.fill" : "play.fill")
                        Image(systemName:"waveform").frame(maxWidth:.infinity)
                        Text(String(format:"%d:%02d",Int(min(3600000,max(0,content["info"]["duration"].number)))/60000,Int(min(3600000,max(0,content["info"]["duration"].number)))/1000 % 60))
                            .monospacedDigit()
                    }.frame(minHeight:44)
                }.buttonStyle(.plain).disabled(loading)
                    .accessibilityLabel(playing ? "Pause voice message" : "Play voice message")
                if !content["co.guduu.transcript"].text.isEmpty {
                    HStack(alignment: .bottom, spacing: 0) {
                        Text(content["co.guduu.transcript"].text).conversationText().frame(maxWidth: .infinity, alignment: .leading)
                        CopyButton(value: content["co.guduu.transcript"].text, size: 14).padding(.vertical, -12).padding(.trailing, -14)
                    }
                }
                if failure { GuDuuNotice(AuthCopy.text("無法播放，請稍後重試。", language: AuthCopy.language)) }
            }.padding(14).frame(maxWidth:280).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Duet.active ? Duet.radius : 12))
            if !own { Spacer(minLength:44) }
        }.onDisappear { generation = UUID(); loading = false; stop() }
    }
    private func stop() {
        finished?.cancel(); finished = nil; player?.stop(); player = nil; playing = false
        if let temporary { try? FileManager.default.removeItem(at:temporary) }; temporary = nil
        SharedAudioSession.release(audioLease)
    }
}

/// Reference-counted ownership of the app-wide audio session. Recording, voice cards and
/// radio playback each hold a lease; the session is deactivated (and the default category
/// restored) only when the last holder releases, so one card disappearing never cuts off
/// another card's playback or an active recording.
@MainActor
enum SharedAudioSession {
    private static var holders: Set<UUID> = []
    static var holderCount: Int { holders.count }

    static func acquire(_ lease: UUID, category: AVAudioSession.Category, mode: AVAudioSession.Mode) throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(category, mode: mode)
        try session.setActive(true)
        holders.insert(lease)
    }

    static func release(_ lease: UUID) {
        guard holders.remove(lease) != nil, holders.isEmpty else { return }
        let session = AVAudioSession.sharedInstance()
        try? session.setActive(false, options: .notifyOthersOnDeactivation)
        // Leave no .record category behind for players that do not set their own.
        try? session.setCategory(.soloAmbient, mode: .default)
    }
}
