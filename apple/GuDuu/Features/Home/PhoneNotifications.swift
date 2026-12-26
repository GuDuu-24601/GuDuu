// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import UserNotifications
import CryptoKit
import AVFAudio
@preconcurrency import Speech

// Transfer only the value across the SDK callback; older SDK settings are not Sendable.
@MainActor
private func notificationAuthorizationStatus() async -> UNAuthorizationStatus {
    let raw: Int = await withCheckedContinuation { continuation in
        UNUserNotificationCenter.current().getNotificationSettings { @Sendable settings in
            continuation.resume(returning: settings.authorizationStatus.rawValue)
        }
    }
    return UNAuthorizationStatus(rawValue: raw) ?? .notDetermined
}

/// A generic alert contains no message text; room navigation is revalidated after sync.
@MainActor @Observable
final class PhoneNotifications {
    static let shared = PhoneNotifications()
    private(set) var status = "Not enabled"
    private(set) var working = false
    private var token: String?
    private weak var home: HomeModel?
    private var binding: String?
    private var loggingOut = false
    private var generation = UUID()
    private var pendingRoom: (owner: String, room: String)?
    private let defaults = UserDefaults.standard
    private var registrationTimeout: Task<Void,Never>?
    #if targetEnvironment(macCatalyst)
    static let appID = "maccatalyst.co.guduu.mobile"
    #elseif DEBUG
    static let appID = "co.guduu.mobile.sandbox"
    #else
    static let appID = "co.guduu.mobile"
    #endif
    static func ownerTag(_ user: String, origin: URL) -> String {
        SHA256.hash(data: Data((origin.absoluteString + "|" + user).utf8)).map { String(format:"%02x",$0) }.joined()
    }
    static func registration(token: String, owner: String, origin: URL, language: String) throws -> NodeJSON {
        guard token.count >= 32, token.count <= 512, token.allSatisfy({ $0.isHexDigit }) else { throw AuthFailure.invalidResponse }
        return .object([
            "app_id": .string(appID), "pushkey": .string(token), "kind": .string("http"),
            "app_display_name": .string("GuDuu"), "device_display_name": .string("GuDuu iOS"),
            "lang": .string(language), "append": .bool(false),
            "data": .object([
                "url": .string(origin.appendingPathComponent("_matrix/push/v1/notify").absoluteString),
                "format": .string("event_id_only"),
                "default_payload": .object([
                    "guduu_owner": .string(ownerTag(owner,origin:origin)),
                    "aps": .object(["alert": .object(["title":.string("GuDuu"),"body":.string("You have a new message")]), "sound":.string("default")])
                ])
            ])
        ])
    }
    func attach(_ model: HomeModel) async {
        if home !== model { home = model; generation = UUID(); binding = nil }
        let authorization = await notificationAuthorizationStatus()
        if authorization == .authorized || authorization == .provisional {
            startDeviceRegistration()
            await register()
        } else { status = authorization == .denied ? "Disabled in iOS Settings" : "Not enabled" }
        routePending()
    }
    func detach(_ model: HomeModel) {
        guard home === model else { return }
        home = nil; generation = UUID(); binding = nil
    }
    func enable() async {
        guard !working else { return }
        do {
            let allowed = try await UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.badge,.sound])
            guard allowed else { status = "Disabled in iOS Settings"; return }
            status = "Registering device…"
            startDeviceRegistration()
            await register()
        } catch { status = "Notification permission unavailable" }
    }
    private func startDeviceRegistration() {
        #if targetEnvironment(macCatalyst)
        status = "Not enabled"
        #else
        UIApplication.shared.registerForRemoteNotifications()
        registrationTimeout?.cancel()
        registrationTimeout = Task { [weak self] in
            do { try await Task.sleep(for:.seconds(15)) } catch { return }
            guard let self, self.token == nil else { return }
            self.status = "Device registration failed. Try again."
        }
        #endif
    }
    func received(_ data: Data) {
        registrationTimeout?.cancel()
        token = data.map { String(format:"%02x",$0) }.joined()
        Task { await register() }
    }
    func failed() { registrationTimeout?.cancel(); status = "Device registration failed. Try again." }
    private func register() async {
        #if targetEnvironment(macCatalyst)
        // Mac APNs needs its own provisioned topic and gateway acceptance.
        status = "Not enabled"
        return
        #elseif DEBUG
        status = "Use TestFlight to test push delivery"
        return
        #else
        guard !working, !loggingOut, let home, let token else { return }
        let owner = Self.ownerTag(home.userID,origin:home.api.configuration.origin)
        let marker = owner + "|" + token + "|" + (defaults.string(forKey:"guduu.auth.language") ?? "en")
        guard binding != marker else { status = "Device registered"; return }
        working = true; let epoch = generation
        defer {
            working = false
            if generation != epoch || self.token != token { Task { await self.register() } }
        }
        do {
            if let previous = defaults.string(forKey:"guduu.push.token." + Self.appID + "." + owner), previous != token {
                _ = try await home.api.request("/_matrix/client/v3/pushers/set",method:"POST",body:.object(["app_id":.string(Self.appID),"pushkey":.string(previous),"kind":.null]))
                guard generation == epoch else { return }
            }
            let body = try Self.registration(token:token,owner:home.userID,origin:home.api.configuration.origin,language:defaults.string(forKey:"guduu.auth.language") ?? "en")
            // Retain an uncertain registration so logout can remove it even if the response is lost.
            defaults.set(token,forKey:"guduu.push.token." + Self.appID + "." + owner)
            _ = try await home.api.request("/_matrix/client/v3/pushers/set",method:"POST",body:body)
            guard generation == epoch else { return }
            defaults.set(token,forKey:"guduu.push.token." + Self.appID + "." + owner)
            binding = marker; status = "Device registered"
        } catch { if generation == epoch { status = "Push registration failed. Try again." } }
        #endif
    }
    /// Remove the server subscription before revoking its authenticated session.
    /// Best effort: an outage, an expired session or a stuck registration must never keep
    /// the account on the device. Returns whether the server unsubscribe was confirmed.
    @discardableResult
    /// With an unreachable server only this device is cleared, so signing out never waits for it.
    func beforeLogout(serverReachable: Bool = true) async -> Bool {
        loggingOut = true
        defer { loggingOut = false }
        for _ in 0..<100 where working && serverReachable { try? await Task.sleep(for:.milliseconds(100)) }
        guard let home else { return true }
        var confirmed = true
        let owner = Self.ownerTag(home.userID,origin:home.api.configuration.origin)
        if !serverReachable { confirmed = false }
        else if let saved = defaults.string(forKey:"guduu.push.token." + Self.appID + "." + owner) {
            do {
                _ = try await home.api.request("/_matrix/client/v3/pushers/set",method:"POST",body:.object([
                    "app_id":.string(Self.appID),"pushkey":.string(saved),"kind":.null
                ]))
                defaults.removeObject(forKey:"guduu.push.token." + Self.appID + "." + owner)
            } catch {
                // Session revocation removes its pushers server-side; keep the key so a later
                // registration for this owner can still replace it.
                confirmed = false
            }
        }
        generation = UUID(); binding = nil; pendingRoom = nil
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
        UIApplication.shared.unregisterForRemoteNotifications()
        self.home = nil
        return confirmed
    }
    func receiveTap(owner: String, room: String) {
        guard room.hasPrefix("!"), room.count <= 1024, !owner.isEmpty else { return }
        pendingRoom = (owner,room); routePending()
    }
    func routePending() {
        guard let home, let target = pendingRoom else { return }
        guard target.owner == Self.ownerTag(home.userID,origin:home.api.configuration.origin) else { pendingRoom = nil; return }
        guard let room = home.rooms[target.room], room.visible, !room.invited else { return }
        pendingRoom = nil; home.openRoom(target.room)
    }
    func shouldPresent(owner: String, room: String) -> Bool {
        guard let home, owner == Self.ownerTag(home.userID,origin:home.api.configuration.origin) else { return false }
        return home.selectedRoom != room
    }
}

struct PhoneNotificationSettings: View {
    @State private var showPermissions = false
    @State private var push = PhoneNotifications.shared
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key: String) -> String {
        let index = ["zh-Hant","en","ja","ko"].firstIndex(of:language) ?? 1
        let rows: [String:[String]] = AuthCopy.variantTable("PhoneNotifications.rows", languages: ["zh-Hant", "en", "ja", "ko"])
        return rows[key]?[index] ?? key
    }
    var body: some View {
        VStack(alignment:.leading,spacing:18) {
            Text(t("title")).font(.headline)
            Text(t("detail"))
                .font(.subheadline).foregroundStyle(.secondary)
            Text(t(push.status)).font(.system(size:13,design:.monospaced))
            Button { Task { await push.enable() } } label: {
                Text(t("enable")).padding(14).frame(maxWidth:.infinity)
                    .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button,in:RoundedRectangle(cornerRadius:10))
            }.disabled(push.working)
            Button(PermissionCopy.text("manage", language)) { showPermissions = true }
            Button(t("settings")) {
                if let url = URL(string:UIApplication.openNotificationSettingsURLString) { UIApplication.shared.open(url) }
            }
        }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:14))
            .sheet(isPresented: $showPermissions) { PhonePermissionIntroduction() }
    }
}


private enum PermissionCopy {
    static func text(_ key: String, _ language: String) -> String {
        let index = ["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1
        let copy: [String: [String]] = AuthCopy.variantTable("PermissionCopy.copy", languages: ["zh-Hant", "en", "ja", "ko"])
        return copy[key]?[index] ?? key
    }
}

struct PhonePermissionIntroduction: View {
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var microphone = AVAudioApplication.shared.recordPermission
    @State private var speech = SFSpeechRecognizer.authorizationStatus()
    @State private var notifications = UNAuthorizationStatus.notDetermined
    @State private var working = false
    @State private var permissionTask: Task<Void, Never>?
    private func t(_ key: String) -> String { PermissionCopy.text(key, language) }
    private var anyAllowed: Bool { microphone == .granted || speech == .authorized || notifications == .authorized || notifications == .provisional }
    private func refresh() async {
        microphone = AVAudioApplication.shared.recordPermission
        speech = SFSpeechRecognizer.authorizationStatus()
        notifications = await notificationAuthorizationStatus()
    }
    private var hasPending: Bool {
        microphone == .undetermined || speech == .notDetermined || notifications == .notDetermined
    }
    @MainActor private func allowAll() async {
        await refresh()
        if !Task.isCancelled && microphone == .undetermined {
            _ = await AVAudioApplication.requestRecordPermission()
        }
        if !Task.isCancelled && SFSpeechRecognizer.authorizationStatus() == .notDetermined {
            _ = await VoiceInputModel.speechAuthorization()
        }
        if !Task.isCancelled {
            let current = await notificationAuthorizationStatus()
            if !Task.isCancelled && current == .notDetermined {
                await PhoneNotifications.shared.enable()
            }
        }
        await refresh()
        working = false
    }
    private func settings() {
        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text(t("title")).font(.title2.weight(.semibold))
                Text(t("detail")).font(.subheadline).foregroundStyle(.secondary)
                VStack(spacing: 12) {
                    permission("mic", title: "microphone", detail: "micDetail", allowed: microphone == .granted, denied: microphone == .denied) {
                        if microphone == .denied { settings(); return }
                        _ = await AVAudioApplication.requestRecordPermission()
                    }
                    permission("waveform", title: "speech", detail: "speechDetail", allowed: speech == .authorized, denied: speech == .denied, restricted: speech == .restricted) {
                        if speech == .denied { settings(); return }
                        _ = await VoiceInputModel.speechAuthorization()
                    }
                    permission("bell", title: "notifications", detail: "noticeDetail", allowed: notifications == .authorized || notifications == .provisional || notifications == .ephemeral, denied: notifications == .denied) {
                        if notifications == .denied { settings(); return }
                        await PhoneNotifications.shared.enable()
                    }
                }
                Text(t("footer")).font(.footnote).foregroundStyle(.secondary)
                if hasPending {
                    Button {
                        working = true
                        permissionTask = Task { await allowAll() }
                    } label: {
                        HStack(spacing: 10) {
                            if working { TerminalLoading() }
                            Text(t("allowAll")).fontWeight(.semibold)
                        }.frame(maxWidth: .infinity).padding(16)
                            .foregroundStyle(TerminalTheme.buttonInk)
                            .background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 12))
                    }.disabled(working).accessibilityIdentifier("permissions.allowAll")
                }
                Button { dismiss() } label: {
                    Text(t(anyAllowed ? "continue" : "later")).font(.system(size: 15, weight: .semibold))
                        .frame(maxWidth: .infinity).padding(16)
                        .foregroundStyle(TerminalTheme.ink)
                        .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                }.disabled(working).accessibilityIdentifier("permissions.continue")
            }.padding(24)
        }
        .background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
        .modifier(AuthAppearance())
        .modifier(TerminalSheetNavigation(title: t("manage")))
        .presentationDetents([.large]).presentationDragIndicator(.visible)
        .interactiveDismissDisabled(working)
        .task { await refresh() }
        .onDisappear { permissionTask?.cancel() }
        .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await refresh() } } }
    }
    private func permission(_ icon: String, title: String, detail: String, allowed: Bool, denied: Bool, restricted: Bool = false, action: @escaping @MainActor () async -> Void) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Image(systemName: icon).font(.system(size: 20)).frame(width: 28)
                Text(t(title)).font(.headline)
                Spacer()
                Button {
                    working = true
                    Task { await action(); await refresh(); working = false }
                } label: {
                    HStack(spacing: 4) {
                        if allowed { Image(systemName: "checkmark") }
                        Text(t(allowed ? "allowed" : restricted ? "restricted" : denied ? "settings" : "allow"))
                    }.font(.system(size: 12, weight: .semibold))
                        .padding(.horizontal, 12).padding(.vertical, 10)
                        .foregroundStyle(allowed ? TerminalTheme.accent : TerminalTheme.buttonInk)
                        .background(allowed || restricted ? TerminalTheme.accent.opacity(0.08) : TerminalTheme.button, in: Capsule())
                }.disabled(working || allowed || restricted).accessibilityIdentifier("permissions." + title)
            }
            Text(t(detail)).font(.subheadline).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
    }
}


/// Reads OS status without requesting permission or starting a recording.
@MainActor enum NativeVoicePermissions {
    static func needsRecovery(target: String) -> Bool {
        needsRecovery(target: target, microphoneGranted: AVAudioApplication.shared.recordPermission == .granted,
                      speechGranted: SFSpeechRecognizer.authorizationStatus() == .authorized)
    }
    static func needsRecovery(target: String, microphoneGranted: Bool, speechGranted: Bool) -> Bool {
        switch target {
        case "voice_messages": return !microphoneGranted
        case "voice_transcription": return !microphoneGranted || !speechGranted
        default: return false
        }
    }
}


/// OS grants are independent of server connector grants and push delivery readiness.
@MainActor enum NativeSystemPermissions {
    static func snapshot() async -> [String: String] {
        let mic: String
        switch AVAudioApplication.shared.recordPermission {
        case .granted: mic = "authorized"
        case .denied: mic = "denied"
        case .undetermined: mic = "not_determined"
        @unknown default: mic = "unknown"
        }
        let speech: String
        switch SFSpeechRecognizer.authorizationStatus() {
        case .authorized: speech = "authorized"
        case .denied: speech = "denied"
        case .restricted: speech = "restricted"
        case .notDetermined: speech = "not_determined"
        @unknown default: speech = "unknown"
        }
        let notice: String
        switch await notificationAuthorizationStatus() {
        case .authorized: notice = "authorized"
        case .denied: notice = "denied"
        case .notDetermined: notice = "not_determined"
        case .provisional: notice = "provisional"
        case .ephemeral: notice = "ephemeral"
        @unknown default: notice = "unknown"
        }
        return ["microphone": mic, "speech": speech, "notifications": notice]
    }
}
