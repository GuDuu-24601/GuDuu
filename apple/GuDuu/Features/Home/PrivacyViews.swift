// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import UIKit
import CryptoKit
import QuickLook
import QuickLookThumbnailing
import UniformTypeIdentifiers
import PhotosUI
import CoreTransferable
import VisionKit
import AVFoundation
import AVKit
import CoreImage

struct OutboundPrivacyCard: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let model: HomeModel
    let turn: NodeJSON
    let review: OutboundPrivacyReview
    @State private var expanded = true
    @State private var checked = false
    @State private var playedMedia: Set<String> = []
    @State private var working = false
    @State private var notice = ""
    private var paired: Bool { model.privacyDeviceReady }
    /// The owner worked on the cloud browser page; approving gives it back, nothing is sent.
    private var ownerStep: Bool { review.receipt["payload"]["operation"].text == "owner_browser_step" }
    private func l(_ key: String) -> String { AuthCopy.interface(key, language: AuthCopy.language) }
    private var requiredPlayback: Set<String> {
        Set(review.receipt["media_previews"].items.filter { !$0["mime"].text.isEmpty }
            .map { review.receipt["digest"].text + ":" + $0["id"].text })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ChatCardHeader(title: AuthCopy.interface("Confirmation", language: language), symbol: "hand.raised")
            Text(ownerStep ? l("Give the page back to GuDuu") : AuthCopy.interface("Review before sending", language: language)).font(ChatCardFont.title(17))
            if model.ai["privacy_pairing"]["required"].flag && !paired {
                PrivacyDevicePairCard(model: model)
            }
            Text(ownerStep ? l("GuDuu is waiting while you use the page. After you confirm, it can see and operate the page, including anything you signed in to. The sign-in is deleted when the browser closes.") : AuthCopy.interface("The original task is paused. This request has not been sent, and it uses no model credits while waiting. Calls already completed are still metered as usual.", language: language))
                .font(.footnote).foregroundStyle(.secondary)
            Text(review.receipt["target"].text).font(ChatCardFont.caption).foregroundStyle(TerminalTheme.secondary)
            Button { expanded.toggle() } label: {
                HStack {
                    Label(AuthCopy.interface("View the full payload", language: language), systemImage: "doc.text")
                    Spacer()
                    Image(systemName: expanded ? "chevron.up" : "chevron.down")
                }.frame(minHeight: 44)
            }
            .buttonStyle(TerminalActionStyle(card: true))
            .accessibilityValue(expanded ? AuthCopy.interface("Expanded", language: language) : AuthCopy.interface("Collapsed", language: language))
            if expanded {
                ForEach(review.receipt["media_previews"].items,id: \.privacyMediaID) { media in
                    if let bytes = PrivacyPreview.bytes(media,digestKey:"sha256") {
                        PrivateAVPlayer(data:bytes,format:media["mime"].text == "audio/wav" ? "wav" : "mp4") { playedMedia.insert(review.receipt["digest"].text+":"+media["id"].text) }.id(media["sha256"].text)
                        Text(AuthCopy.interface("Play the full media and check the redaction.", language: language)).font(.footnote)
                    }
                    if let data = Data(base64Encoded:media["image"].text), let image = UIImage(data:data), PrivacyPreview.digest(data) == media["sha256"].text {
                        Image(uiImage:image).resizable().scaledToFit().frame(maxHeight:240)
                        Text(media["sha256"].text).font(.caption2.monospaced()).conversationText()
                    }
                }
                PrivacyPayloadView(payload: review.payload)
                .padding(10).frame(height: ChatCardText.scrolls(review.payload) ? 200 : nil)
                .background(Duet.active ? TerminalTheme.selection.opacity(0.72) : TerminalTheme.background, in: RoundedRectangle(cornerRadius: 14))
                if !ownerStep {
                    Text(AuthCopy.interface("This includes every message and parameter being sent. Check the history, memory and text extracted from attachments; placeholders are sent with the request.", language: language))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                GuDuuToggle(ownerStep ? l("I am done and let GuDuu see and operate this page") : AuthCopy.interface("I have checked the full payload and agree to send it", language: language), isOn: $checked).frame(minHeight: 48)
            }
            if review.expired { Text(AuthCopy.interface("This review has expired. Regenerate it and check again.", language: language)).font(.footnote) }
            if !notice.isEmpty { Text(notice).font(.footnote).foregroundStyle(.secondary) }
            Button { perform("privacy_confirm") } label: {
                Label(ownerStep ? l("Give back and continue") : AuthCopy.interface("Confirm and resume the task", language: language), systemImage: "play.fill")
            }
            .buttonStyle(TerminalActionStyle(primary: true, card: true))
            .accessibilityIdentifier("privacy.review.confirm")
            .disabled(!requiredPlayback.isSubset(of: playedMedia) || !checked || !expanded || review.expired || working || model.busy || (model.ai["privacy_pairing"]["required"].flag && !paired))
            ChatCardActions { secondaryActions }
        }
        .foregroundStyle(TerminalTheme.ink)
        .chatCard(legacyRadius: 16, legacyMaxWidth: 640)
        .onChange(of: review.receipt) { _, _ in checked = false; playedMedia = []; expanded = true; notice = "" }
    }

    @ViewBuilder private var secondaryActions: some View {
        Button { perform("privacy_refresh") } label: {
            Label(AuthCopy.interface("Regenerate", language: language), systemImage: "arrow.clockwise")
        }
        .buttonStyle(TerminalActionStyle(card: true)).disabled(working || model.busy)
        Button(role: .destructive) { perform("privacy_cancel") } label: {
            Label(AuthCopy.interface("Cancel task", language: language), systemImage: "xmark")
        }
        .buttonStyle(TerminalActionStyle(card: true)).disabled(working || model.busy)
    }
    private func perform(_ action: String) {
        working = true; checked = false
        Task { @MainActor in
            let ok = await model.resolvePrivacy(action, turn: turn, review: review)
            if !ok { notice = AuthCopy.interface("The result could not be confirmed and the status was refreshed. Nothing is resent automatically; check before trying again.", language: language) }
            working = false
        }
    }
}

/// Keep long JSON strings within the viewport without truncating the reviewed bytes.
struct PrivacyPayloadView: UIViewRepresentable {
    let payload: String

    func makeUIView(context: Context) -> UITextView {
        let view = UITextView()
        view.isEditable = false
        view.isSelectable = true
        view.isScrollEnabled = true
        view.backgroundColor = .clear
        view.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        view.textColor = UIColor(TerminalTheme.ink)
        view.textContainer.widthTracksTextView = true
        view.textContainer.lineBreakMode = .byCharWrapping
        view.accessibilityIdentifier = "privacy.review.payload"
        view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return view
    }

    /// Without a fixed height a short payload is as tall as its text.
    func sizeThatFits(_ proposal: ProposedViewSize, uiView: UITextView, context: Context) -> CGSize? {
        guard let width = proposal.width, width.isFinite, width > 0 else { return nil }
        let fit = uiView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height
        return CGSize(width: width, height: proposal.height ?? fit)
    }

    func updateUIView(_ view: UITextView, context: Context) {
        view.textColor = UIColor(TerminalTheme.ink)
        if view.text != payload {
            view.text = payload
            view.setContentOffset(.zero, animated: false)
        }
    }
}


struct PrivacyDevicePairCard: View {
    let model: HomeModel
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var challenge: NodeJSON { model.currentPairChallenge }
    @State private var notice = ""
    @State private var confirmRevocation = false

    private var paired: Bool { model.privacyDeviceReady }
    private var reviewing: Bool { challenge != .null && !paired }
    private var registrationTitle: String {
        model.privacyDevice["state"].text == "pending" || model.privacyDevice["state"].text == "expired"
            ? AuthCopy.interface("Get a new fingerprint", language: language)
            : AuthCopy.interface("Register this device", language: language)
    }
    private var pairingExplanation: String {
        let bundle = Bundle(path: Bundle.main.path(forResource: language, ofType: "lproj") ?? "") ?? Bundle.main
        return bundle.localizedString(forKey: "privacy.pairing.persistence", value: "Pair this device once; pairing does not expire daily. Sending authorizes ordinary chat. Requests needing additional authorization still require review.", table: nil)
    }
    private var fingerprint: String {
        reviewing ? challenge["fingerprint"].text : model.privacyDevice["fingerprint"].text
    }

    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        return language == "ja" ? ja : language == "ko" ? ko : en
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ChatCardHeader(title: AuthCopy.interface("Device pairing", language: language), symbol: "key.horizontal", copy: fingerprint)
            VStack(alignment: .leading, spacing: 4) {
                Text(AuthCopy.interface("Node", language: language))
                    .font(ChatCardFont.caption).foregroundStyle(.secondary)
                Text(model.api.configuration.origin.absoluteString)
                    .font(.subheadline).conversationText()
            }
            if !fingerprint.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(AuthCopy.interface("Device key fingerprint", language: language))
                        .font(ChatCardFont.caption).foregroundStyle(.secondary)
                    Text(fingerprint)
                        .font(.system(.footnote, design: .monospaced))
                        .fixedSize(horizontal: false, vertical: true)
                        .conversationText()
                }
                .padding(14).frame(maxWidth: .infinity, alignment: .leading)
                .background(Duet.active ? TerminalTheme.selection.opacity(0.72) : TerminalTheme.background, in: RoundedRectangle(cornerRadius: 14))
            }
            if paired {
                Label(AuthCopy.interface("This device is paired", language: language), systemImage: "checkmark.circle.fill")
                    .font(.subheadline.weight(.semibold)).foregroundStyle(TerminalTheme.accent)
                Text(pairingExplanation)
                    .font(.footnote).foregroundStyle(.secondary)
            } else {
                Text(pairingExplanation).font(.footnote).foregroundStyle(.secondary)
                Text(reviewing
                     ? AuthCopy.interface("Check the node and fingerprint before confirming.", language: language)
                     : AuthCopy.interface("Register this device to review its key fingerprint.", language: language))
                    .font(.footnote).foregroundStyle(.secondary)
                Button {
                    act(reviewing ? "privacy_pair_activate" : "privacy_pair_begin")
                } label: {
                    Label(reviewing
                          ? AuthCopy.interface("Confirm pairing", language: language)
                          : registrationTitle,
                          systemImage: reviewing ? "checkmark.shield" : "key.horizontal")
                }
                .buttonStyle(TerminalActionStyle(primary: true, card: true))
                .accessibilityIdentifier(reviewing ? "privacy.pair.confirm" : "privacy.pair.register")
                .disabled(model.busy)
            }
            if model.privacyDevice != .null {
                Divider()
                Button(role: .destructive) { confirmRevocation = true } label: {
                    Label(AuthCopy.interface("Revoke this device", language: language), systemImage: "minus.circle")
                }
                .buttonStyle(TerminalActionStyle(card: true))
                .accessibilityIdentifier("privacy.pair.revoke")
                .disabled(model.busy)
                .guduuDialog(AuthCopy.interface("Revoke this device’s pairing?", language: language), isPresented: $confirmRevocation) {
                    Button(AuthCopy.interface("Revoke pairing", language: language), role: .destructive) { act("privacy_pair_revoke") }
                    Button(AuthCopy.interface("Cancel", language: language), role: .cancel) {}
                }
            }
            if !notice.isEmpty { Text(notice).font(.footnote).foregroundStyle(TerminalTheme.error) }
        }
        .chatCard(legacyRadius: 16, legacyMaxWidth: 560)
    }
    private func act(_ action:String) {
        Task { @MainActor in
            do { _ = try await model.pairPrivacyDevice(action,challenge:challenge); notice = "" }
            catch { notice = AuthCopy.interface("Refresh to check the pairing status.", language: language) }
        }
    }
}


extension NodeJSON { var privacyMediaID: String { self["id"].text } }

enum PrivateAVSource {
    static func asset(_ url: URL) throws -> AVURLAsset {
        guard url.isFileURL else { throw AuthFailure.invalidResponse }
        return AVURLAsset(url:url,options:[AVURLAssetReferenceRestrictionsKey:AVAssetReferenceRestrictions.forbidAll.rawValue])
    }
}

struct ReviewedVideoSurface: UIViewControllerRepresentable {
    let player: AVPlayer

    func makeUIViewController(context: Context) -> AVPlayerViewController {
        let view = AVPlayerViewController()
        view.showsPlaybackControls = false
        view.allowsPictureInPicturePlayback = false
        view.player = player
        return view
    }

    func updateUIViewController(_ view: AVPlayerViewController, context: Context) {
        if view.player !== player { view.player = player }
    }
}

struct PrivateAVPlayer: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    let data: Data
    let format: String
    var original = false
    var ended: () -> Void = {}
    @State private var player: AVPlayer?
    @State private var directory: URL?
    @State private var failed = false
    var body: some View {
        VStack {
            if let player {
                if original {
                    VideoPlayer(player:player).frame(height:format == "wav" ? 100 : 220)
                } else if format != "wav" {
                    ReviewedVideoSurface(player:player).frame(height:220)
                }
                Button(original ? AuthCopy.interface("Play the original file", language: language) : AuthCopy.interface("Play the redacted preview", language: language), systemImage:"play.fill") {
                    player.seek(to:.zero)
                    player.play()
                }
                .buttonStyle(.bordered)
            }
            if failed { Text(AuthCopy.interface("Playback failed, so this cannot be confirmed. Regenerate the preview.", language: language)).foregroundStyle(.red) }
        }.task(id:PrivacyPreview.digest(data)) {
            cleanup();failed = false
            do {
                let dir = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-av-"+UUID().uuidString)
                try FileManager.default.createDirectory(at:dir,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700]);directory = dir
                let url = dir.appendingPathComponent("preview."+(format == "wav" ? "wav" : "mp4"))
                try data.write(to:url,options:[.atomic,.completeFileProtection])
                let localPlayer = AVPlayer(playerItem:AVPlayerItem(asset:try PrivateAVSource.asset(url)))
                localPlayer.allowsExternalPlayback = false
                player = localPlayer
            } catch { failed = true;cleanup() }
        }.onReceive(NotificationCenter.default.publisher(for:.AVPlayerItemDidPlayToEndTime).receive(on:RunLoop.main)) { note in
            if let item = note.object as? AVPlayerItem, item === player?.currentItem { ended() }
        }.onReceive(NotificationCenter.default.publisher(for:.AVPlayerItemFailedToPlayToEndTime).receive(on:RunLoop.main)) { note in
            if let item = note.object as? AVPlayerItem, item === player?.currentItem { failed = true }
        }.onDisappear { cleanup() }
    }
    private func cleanup() {
        player?.pause();player?.replaceCurrentItem(with:nil);player = nil
        if let directory { try? FileManager.default.removeItem(at:directory) };directory = nil
    }
}

struct PrivateChatSources: View {
    let model: HomeModel
    let sources: [NodeJSON]
    let language: String

    private func localized(_ values: [String]) -> String {
        values[language == "en" ? 1 : language == "ja" ? 2 : language == "ko" ? 3 : 0]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(AuthCopy.interface("array.PrivacyViews.Memory sources provided", language: language)).font(ChatCardFont.caption)
            ForEach(Array(sources.enumerated()), id: \.offset) { _, source in
                let origin = source["origin"]
                let prefix = "〔" + String(Int(source["number"].number)) + "〕"
                if origin["kind"].text == "conversation" {
                    let thread = origin["thread"].text
                    let title = model.ai["threads"].items.first { $0["id"].text == thread }?["title"].text
                    Button {
                        Task {
                            if model.ai["thread"].text != thread { await model.openAI(thread) }
                            if model.ai["thread"].text == thread { model.revealedTurn = origin["turn"].text }
                        }
                    } label: {
                        Label(prefix + (title?.nonempty ?? AuthCopy.interface("array.PrivacyViews.Source chat", language: language)), systemImage: "arrow.turn.up.right")
                    }.buttonStyle(.bordered)
                } else {
                    Text(prefix + (origin["kind"].text == "manual" ? AuthCopy.interface("array.PrivacyViews.Saved manually", language: language) : AuthCopy.interface("array.PrivacyViews.Imported memory", language: language)))
                }
            }
        }.font(.footnote).foregroundStyle(TerminalTheme.accent)
    }
}
