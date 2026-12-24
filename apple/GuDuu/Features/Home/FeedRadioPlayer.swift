// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import AVFoundation
import CryptoKit

/// Audio is fetched through the signed-in account, never through a Google cookie or public URL.
struct FeedRadioPlayer: View {
    let episode: NodeJSON
    let api: HomeAPI
    var embedded = false
    @State private var showSources = false
    @State private var audio: AVAudioPlayer?
    @State private var playing = false
    @State private var loading = false
    @State private var elapsed = 0.0
    @State private var duration = 0.0
    @State private var failed = false
    @State private var generation = UUID()
    @State private var timer: Task<Void, Never>?
    @State private var audioLease = UUID()
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    private func time(_ seconds: Double) -> String {
        let value = Int(max(0, seconds.isFinite ? seconds : 0))
        return String(format: "%d:%02d", value / 60, value % 60)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                VStack(spacing: 2) {
                    Text("RADIO").font(.system(size: 8, weight: .bold))
                    Image(systemName: "waveform").font(.system(size: 22))
                }.frame(width: 48, height: 48).foregroundStyle(TerminalTheme.buttonInk)
                    .background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 5) {
                    Text("// guduu_radio · NotebookLM").font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                    Text(episode["title"].text).font(.system(size: 18, weight: .semibold)).fixedSize(horizontal: false, vertical: true)
                    Text((( ["zh_Hans":AuthCopy.interface("Chinese", language: language), "zh_Hant":"繁體中文", "en":"English", "ja":"日本語", "ko":"한국어"][episode["language"].text] ?? AuthCopy.interface("Chinese", language: language)) + AuthCopy.interface(" · Two-host radio", language: language))).font(.system(size: 12)).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                Button { toggle() } label: {
                    Group {
                        if loading { TerminalLoading() }
                        else { Image(systemName: playing ? "pause.fill" : "play.fill") }
                    }.frame(width: 44, height: 44)
                }.buttonStyle(.plain).foregroundStyle(TerminalTheme.buttonInk)
                    .background(TerminalTheme.button, in: Circle()).disabled(loading)
                    .accessibilityIdentifier("radio.play")
                    .accessibilityLabel(playing ? AuthCopy.interface("Pause radio", language: language) : AuthCopy.interface("Play radio", language: language))
            }
            GuDuuSlider(value: Binding(get: { elapsed }, set: { value in elapsed = value; audio?.currentTime = value }), in: 0...max(1, duration > 0 ? duration : episode["duration"].number),
                        label: AuthCopy.interface("Playback position", language: language))
                .disabled(audio == nil)
            HStack {
                Text(time(elapsed) + " / " + time(duration > 0 ? duration : episode["duration"].number)).monospacedDigit()
                Spacer()
                Text(playing ? AuthCopy.interface("Playing", language: language) : loading ? AuthCopy.interface("Loading audio…", language: language) : AuthCopy.interface("Listen anytime", language: language))
            }.font(.system(size: 12)).foregroundStyle(.secondary)
            if failed { Text(AuthCopy.interface("Audio could not load. Tap play to retry.", language: language)).font(.caption).foregroundStyle(TerminalTheme.error) }
            Button { showSources = true } label: { Label(AuthCopy.interface("Episode sources", language: language) + " · \(episode["sources"].items.count)", systemImage: "doc.text.magnifyingglass") }.font(.system(size: 12)).accessibilityIdentifier("radio.episodeSources")
            Text(AuthCopy.interface("AI-generated audio. Check original sources for accuracy.", language: language)).font(.system(size: 11)).foregroundStyle(.secondary)
        }.padding(embedded ? 0 : 16).background(embedded ? Color.clear : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(TerminalTheme.accent.opacity(embedded ? 0 : 0.18)))
            .sheet(isPresented: $showSources) { RadioEpisodeSources(episode: episode) }
            .onDisappear { stop() }.onChange(of: episode["id"].text) { _, _ in stop() }
    }
    private func toggle() {
        if playing { audio?.pause(); playing = false; timer?.cancel(); return }
        if let audio { start(audio); return }
        guard !loading else { return }
        loading = true; failed = false
        let request = generation
        Task { @MainActor in
            defer { if generation == request { loading = false } }
            do {
                let path: String
                if episode["transport"].text == "hosted", UUID(uuidString: episode["id"].text) != nil {
                    path = "/radio/v1/jobs/" + episode["id"].text + "/audio"
                } else { path = try HomeAPI.audioDownloadPath(episode["url"].text) }
                let bytes = try await api.media(path: path)
                guard generation == request, !Task.isCancelled else { return }
                if episode["transport"].text == "hosted" {
                    guard SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == episode["sha256"].text else { throw AuthFailure.invalidResponse }
                }
                let player = try AVAudioPlayer(data: bytes)
                guard player.duration.isFinite, player.duration > 0 else { throw AuthFailure.invalidResponse }
                audio = player; duration = player.duration
                start(player)
            } catch { if generation == request { failed = true } }
        }
    }
    private func start(_ player: AVAudioPlayer) {
        do {
            try SharedAudioSession.acquire(audioLease, category: .playback, mode: .spokenAudio)
            if player.currentTime >= player.duration - 0.1 { player.currentTime = 0 }
            playing = player.play(); failed = !playing
            timer?.cancel()
            timer = Task { @MainActor in
                while !Task.isCancelled && player.isPlaying {
                    elapsed = player.currentTime
                    try? await Task.sleep(for: .milliseconds(250))
                }
                if !Task.isCancelled { elapsed = player.currentTime; playing = false }
            }
        } catch { failed = true; playing = false }
    }
    private func stop() {
        generation = UUID(); timer?.cancel(); timer = nil
        audio?.stop(); audio = nil; playing = false; loading = false; elapsed = 0; duration = 0
        SharedAudioSession.release(audioLease)
    }
}
