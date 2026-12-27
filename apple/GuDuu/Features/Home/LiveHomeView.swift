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

struct LiveHomeView: View {
    @State private var home: HomeModel
    @AppStorage("guduu.permissions.introduction.v1") private var permissionsIntroduced = false
    @State private var showPermissionIntroduction = false
    /// Accounts (by their hashed preference key) that have finished or skipped the welcome tour
    /// on this device, one per line. The tour shows once per account, the first time it signs in.
    @AppStorage("guduu.onboarding.accounts.v1") private var touredAccounts = ""
    @State private var showTour = false
    /// Signed in to the user's own server that nobody has set up yet: its settings open
    /// first, and the welcome tour follows when they close.
    @State private var serverSetup: ServerSetupModel?
    @State private var tourAfterSetup = false
    let onSignOut: () -> Void
    let signOutBusy: Bool
    @Environment(\.scenePhase) private var scenePhase
    init(authentication: AuthenticationModel, account: AuthSession, onSignOut: @escaping () -> Void, signOutBusy: Bool) {
        let owner = account.userID
        let device = account.deviceID
        let api = HomeAPI(credentials: { try await authentication.currentSession(expectedUser:owner) },
                          stillCurrent: { authentication.account?.userID == $0 && authentication.account?.deviceID == device },
                          onUnauthorized: { await authentication.restore() })
        _home = State(initialValue: HomeModel(userID:owner, deviceID:device, api:api))
        self.onSignOut = onSignOut; self.signOutBusy = signOutBusy
    }
    /// The tour shows once per account on this device; finishing or leaving it records that.
    private func finishTour(introducePermissions: Bool = true) {
        touredAccounts = (touredAccounts.split(separator: "\n").map(String.init) + [home.commandPreferenceKey]).joined(separator: "\n")
        withAnimation(.easeInOut(duration: 0.3)) { showTour = false }
        if introducePermissions && !permissionsIntroduced { showPermissionIntroduction = true }
    }
    private func finishServerSetup() {
        if tourAfterSetup { tourAfterSetup = false; withAnimation(.easeInOut(duration: 0.3)) { showTour = true } }
        else if !permissionsIntroduced && !showTour { showPermissionIntroduction = true }
    }
    var body: some View {
        HomePreviewView(onSignOut:onSignOut, signOutBusy:signOutBusy, model:home,
                        serverSetup: Duet.desk ? serverSetup : nil, onServerSetupClosed: { serverSetup = nil; finishServerSetup() })
            .task(id:scenePhase) { if scenePhase == .active { async let notifications: Void = PhoneNotifications.shared.attach(home); await home.run(); await notifications } }
            .task { home.appleSubscriptions.attach(home) }
            .task {
                guard ServerChoice.shared.server != nil else { return }
                let setup = ServerSetupModel(api: home.api)
                await setup.load()
                guard !Task.isCancelled else { return }
                guard setup.needsSetup else {
                    showPermissionIntroduction = !showTour && !permissionsIntroduced
                    return
                }
                tourAfterSetup = showTour; showTour = false
                serverSetup = setup
            }
            // The Mac shows the same settings as a page in its window.
            .sheet(isPresented: Binding(get: { serverSetup != nil && !Duet.desk }, set: { if !$0 { serverSetup = nil } }), onDismiss: { finishServerSetup() }) {
                if let serverSetup { ServerSetupSheet(setup: serverSetup) { self.serverSetup = nil } }
            }
            .onAppear {
                showTour = !touredAccounts.split(separator: "\n").contains(Substring(home.commandPreferenceKey))
                // The tour asks for notifications itself; the general permission notes follow it.
                // On the user's own server they wait until its setup check below has answered.
                if ServerChoice.shared.server == nil { showPermissionIntroduction = !showTour && !permissionsIntroduced }
            }
            .overlay {
                if showTour {
                    OnboardingFlow(model: home) { finishTour() }
                    .modifier(AuthAppearance())
                    .transition(.opacity)
                }
            }
            // The tour's CLI card opens the terminal; the tour ends so the terminal is visible.
            .onChange(of: home.terminalOpenRequest) { _, _ in if showTour { finishTour(introducePermissions: false) } }
            .sheet(isPresented: $showPermissionIntroduction, onDismiss: { permissionsIntroduced = true }) {
                PhonePermissionIntroduction()
            }
            .sheet(item: $home.aiDataNotice) { request in
                AIDataNoticeView(language: AuthCopy.language, agree: { await home.agreeToAIDataNotice(request) },
                                 agreed: { Task { await home.resumeAfterAIDataNotice(request) } })
            }
            .sheet(item: $home.creditsPrompt) { prompt in
                CreditsPromptView(model: home, prompt: prompt, language: AuthCopy.language)
            }
            .onDisappear { PhoneNotifications.shared.detach(home); home.appleSubscriptions.detach(); home.shutdown() }
    }
}

struct HomeProfileView: View {
    var showsPreferences = true
    var embedded = false
    @State private var saved = false
    @State private var passkeysAvailable = false
    @State private var managingPasskeys = false
    @State private var passkeyError: String?
    @State private var passkeyAuthentication = NativeEmailAuthentication()
    let model: HomeModel
    @State private var name = ""
    @AppStorage("guduu.auth.dark") private var dark = true
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    func t(_ key:String) -> String { HomeCopy.text(key,language:language) }
    var body: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:24) {
                AuthComment { Text(t("Update your nickname.")).font(.subheadline).foregroundStyle(.secondary) }
                Text("GUDUU ID").font(.system(size:11,design:.monospaced)).foregroundStyle(.secondary)
                Text(model.number.isEmpty ? t("Loading account number…") : model.number).font(.system(size:22,design:.monospaced)).textSelection(.enabled)
                if ServerChoice.shared.server == nil {
                    HomeSubscriptionDetails(value: model.ai["subscription"], stale: model.aiError != nil, language: language)
                }
                if let membership = model.ai["membership"].dictionary.nonemptyMembership {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(AuthCopy.text("Plan allowance · current period", language: language))
                            .font(.system(size: 13, weight: .semibold, design: .monospaced))
                        Text((AuthCopy.text("Available ", language: language)) + AuthCopy.format("%@ credits", language: language, membership["available"]!.number.formatted(.number.precision(.fractionLength(0...3)))))
                            .font(.system(size: 18, weight: .medium, design: .monospaced))
                        Text((AuthCopy.text("Used ", language: language)) + membership["used"]!.number.formatted(.number.precision(.fractionLength(0...3))) + (AuthCopy.text(" · Held ", language: language)) + membership["held"]!.number.formatted(.number.precision(.fractionLength(0...3))))
                            .font(.system(size: 12, design: .monospaced)).foregroundStyle(.secondary)
                        Text(membership["period"]?.text ?? "").font(.caption).foregroundStyle(.secondary)
                    }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                        .background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8))
                        .accessibilityIdentifier("account.plan.usage")
                }
                TextField(t("Nickname"),text:$name).textContentType(.nickname).padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8))
                    .disabled(model.busy).submitLabel(.done)
                if let error = model.error { GuDuuNotice(t(error)) }
                Button { Task { await model.saveProfile(name); if model.error == nil { if embedded { saved = true } else { dismiss() } } } } label: {
                    HStack { Text(saved ? (AuthCopy.text("dictionary.LiveHomeView.1", language: AuthCopy.languages.contains(language) ? language : "en")) : t(model.busy ? "Saving…" : "Save and continue")); Spacer(); Text("[ enter ↵ ]") }.padding(16)
                        .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button,in:RoundedRectangle(cornerRadius:8))
                }.disabled(model.busy || name.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
                VStack(alignment: .leading, spacing: 12) {
                    Button {
                        passkeyAuthentication = NativeEmailAuthentication(configuration:model.api.configuration)
                        passkeyError = nil; managingPasskeys = true
                        Task {
                            defer { managingPasskeys = false }
                            do { try await passkeyAuthentication.managePasskeys(identifier:model.number) }
                            catch AuthFailure.cancelled {}
                            catch { passkeyError = (error as? AuthFailure ?? .network).messageKey }
                        }
                    } label: {
                        Label(PasskeyCopy.text("manage", language: language), systemImage: "person.badge.key")
                    }.disabled(!passkeysAvailable || model.number.isEmpty).opacity(passkeysAvailable ? 1 : 0.4)
                        .accessibilityIdentifier("account.passkeys")
                    if let passkeyError { GuDuuNotice(AuthCopy.localized(passkeyError,language:language)) }
                    Text(PasskeyCopy.text(passkeysAvailable ? "help" : "unavailable", language: language))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if showsPreferences {
                Rectangle().fill(TerminalTheme.ink.opacity(0.13)).frame(height: 1)
                VStack(alignment: .leading, spacing: 12) {
                    Text("$ set appearance").font(.system(size: 12, design: .monospaced)).foregroundStyle(.secondary)
                    HStack(spacing: 10) {
                        appearanceOption(false, icon: "sun.max")
                        appearanceOption(true, icon: "moon")
                    }
                }
                VStack(alignment: .leading, spacing: 0) {
                    Text("$ set language").font(.system(size: 12, design: .monospaced)).foregroundStyle(.secondary).padding(.bottom, 12)
                    ForEach(Array(zip(AuthCopy.languages, ["繁體中文", "English", "日本語", "한국어"])), id: \.0) { code, title in
                        Button { language = code } label: {
                            HStack {
                                Text(title)
                                Spacer()
                                Image(systemName: "checkmark").opacity(language == code ? 1 : 0)
                            }.font(.system(size: 14, design: .monospaced))
                                .foregroundStyle(language == code ? TerminalTheme.accent : TerminalTheme.ink)
                                .frame(minHeight: 48).contentShape(Rectangle())
                        }.buttonStyle(.plain).accessibilityAddTraits(language == code ? .isSelected : [])
                    }
                }
                }
            }.frame(maxWidth: embedded ? 800 : .infinity, alignment: .leading).padding(embedded && Duet.desk ? 24 : 26)
                .frame(maxWidth: .infinity, alignment: embedded && Duet.desk ? .center : .leading)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).modifier(AuthAppearance())
            .modifier(TerminalSheetNavigation(hidden: embedded, title: "account_"))
            .onChange(of: name) { _, _ in saved = false }
            .onAppear { name = model.profileName }
            .sheet(isPresented: $managingPasskeys, onDismiss: { passkeyAuthentication.cancel() }) {
                NativeVerificationView(authentication:passkeyAuthentication)
            }
            .task { passkeysAvailable = (try? await AuthAPI(configuration: model.api.configuration).passkeysAvailable()) == true }
    }
    private func appearanceOption(_ value: Bool, icon: String) -> some View {
        Button { dark = value } label: {
            HStack(spacing: 8) {
                Image(systemName: icon)
                Text(AuthCopy.text(value ? "Dark appearance" : "Light appearance", language: language))
            }.font(.system(size: 13, design: .monospaced))
                .frame(maxWidth: .infinity, minHeight: 48)
                .foregroundStyle(dark == value ? TerminalTheme.accent : TerminalTheme.ink)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(dark == value ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.13)))
        }.buttonStyle(.plain).accessibilityAddTraits(dark == value ? .isSelected : [])
    }
}

struct HomeAuxiliaryPane: View {
    let model: HomeModel
    @State private var input = ""
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    func t(_ key:String) -> String { HomeCopy.text(key,language:language) }
    var body: some View {
        if model.selectedTab == "CLI" {
            DesktopCLIWorkspaceView(model: model)
        } else if model.selectedTab == "Schedules" {
            ScheduleCenter(model: model)
        } else if model.selectedTab == "Feed" {
            PersonalFeedPane(model: model)
        } else if model.selectedTab == "Ideas" {
            PersonalIdeasPane(model: model)
        } else if model.selectedTab == "Goals" {
            PersonalGoalsPane(model: model)
        } else if model.selectedTab == "Library" {
            PersonalLibraryPane(model: model)
        } else {
        ScrollView {
            VStack(alignment:.leading,spacing:18) {
                Text("> " + model.selectedTab.lowercased() + "_").font(.system(size:27,weight:.semibold,design:.monospaced))
                if let error = model.error { GuDuuNotice(t(error)) }
                Group {
                    if model.selectedTab == "Library" {
                        TextField(t("Search conversations and files"),text:$input).submitLabel(.search)
                            .onSubmit { Task { await model.loadResource("Library",query:input) } }.padding(14).background(TerminalTheme.panel)
                    }
                    if model.resourceLoading { TerminalLoading(t("Loading…")) }
                    else if let error = model.resourceError {
                        GuDuuNotice(t(error))
                        Button(t("Refresh")) { Task { await model.loadResource(model.selectedTab,query:input) } }
                    } else {
                        let key = model.selectedTab == "Goals" ? "task_overview" : "personal_library"
                        ForEach(Array(model.resource[key]["items"].items.enumerated()),id:\.offset) { _,item in
                            VStack(alignment:.leading,spacing:8) {
                                Text(item["title"].text.nonempty ?? item["name"].text).fontWeight(.medium)
                                Text(item["excerpt"].text.nonempty ?? item["goal"].text).font(.footnote).textSelection(.enabled)
                                if !item["status"].text.isEmpty { Text("$ " + item["status"].text).font(.system(size:11,design:.monospaced)).foregroundStyle(.secondary) }
                                if model.selectedTab == "Goals", !item["room_id"].text.isEmpty {
                                    LiveTaskStatusCard(model:model, room:item["room_id"].text)
                                        .id("task-overview:" + item["room_id"].text)
                                }
                                ForEach(item["files"].items.map(\.text),id:\.self) { Text($0).font(.footnote) }
                                if !item["thread"].text.isEmpty { Button(t("Open conversation")) { Task { await model.openAI(item["thread"].text) } } }
                                if let room = model.rooms[item["room_id"].text] { Button(t("Open conversation")) { model.openRoom(room.id) } }
                            }.padding(14).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8))
                        }
                        if model.resource[key]["items"].items.isEmpty { Text(t("Nothing here yet.")).foregroundStyle(.secondary) }
                        Button(t("Refresh")) { Task { await model.loadResource(model.selectedTab,query:input) } }
                    }
                }
            }.frame(maxWidth:.infinity,alignment:.leading).padding(24)
        }
        }
    }
}

enum HomeCopy {
    static func unconfirmedReply(language: String) -> String {
        return AuthCopy.text("inline.HomeCopy.unconfirmedReply", language: AuthCopy.languages.contains(language) ? language : "en")
    }
    /// Explains a turn the server stopped because its model reservation was refused.
    /// The detail is bounded server data: the requested hold and, in tokens, the balance.
    static func reservationDenied(_ detail: NodeJSON, language: String) -> [String] {
        let language = AuthCopy.languages.contains(language) ? language : "en"
        var lines = [AuthCopy.text("inline.HomeCopy.reservationDenied", language: language)]
        let required = detail["required_tokens"].number
        guard required > 0 else { return lines }
        let count = NumberFormatter.localizedString(from: NSNumber(value: Int(required)), number: .decimal)
        if detail["unit"].text == "tokens", case .number(let balance) = detail["remaining_units"], balance >= 0 {
            let left = NumberFormatter.localizedString(from: NSNumber(value: Int(balance)), number: .decimal)
            lines.append(AuthCopy.format("inline.HomeCopy.reservationDeniedHold", language: language, count, left))
        } else {
            lines.append(AuthCopy.format("inline.HomeCopy.reservationDeniedRequired", language: language, count))
        }
        return lines
    }
    static func text(_ key:String,language:String) -> String {
        let values: [String:String] = AuthCopy.scalarTable("HomeCopy.values", language: "zh-Hant")
        let ja: [String:String] = AuthCopy.scalarTable("HomeCopy.ja", language: "ja")
        let ko: [String:String] = AuthCopy.scalarTable("HomeCopy.ko", language: "ko")
        let table = language == "zh-Hant" ? values : language == "ja" ? ja : language == "ko" ? ko : [:]
        return table[key] ?? AuthCopy.text(key,language:language)
    }
}

struct HomeRoomDirectory: View {
    let model: HomeModel
    @State var direct: Bool
    var showsWorkspaces = false
    var embedded = false
    var onOpen: (() -> Void)? = nil
    var searchQuery: Binding<String>? = nil
    var workspaceSelection: Binding<String>? = nil
    var desk = false
    /// Shown in the main area as a page of its own, laid out like Feed and Library.
    var page = false
    @State private var localWorkspace = "personal"
    private var selectedWorkspace: String {
        get { workspaceSelection?.wrappedValue ?? localWorkspace }
        nonmutating set {
            if let workspaceSelection { workspaceSelection.wrappedValue = newValue }
            else { localWorkspace = newValue }
        }
    }
    @State private var expandedWorkspaces = false
    @State private var workspaceGridWidth: CGFloat = 300
    private var workspaceColumns: Int { max(3, Int((workspaceGridWidth - 6 + 8) / 80)) }
    private var workspacePreviewLimit: Int { workspaceColumns * 2 - 1 }
    @AppStorage("guduu.sidebar.pinnedRooms") private var pinnedRooms = ""
    @State private var socialMode: String?
    @State private var decliningInvitation: String?
    @State private var localQuery = ""
    private var query: String {
        get { searchQuery?.wrappedValue ?? localQuery }
        nonmutating set {
            if let searchQuery { searchQuery.wrappedValue = newValue } else { localQuery = newValue }
        }
    }
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key:String) -> String { RoomCopy.text(key,language:language) }
    private var workspaces: [(id: String, name: String)] {
        let rooms = Array(model.rooms.values)
        let spaces = rooms.filter { !$0.invited && $0.content("m.room.create")["type"].text == "m.space" }
        let references = (model.conversationRooms + model.roomInvitations).filter { !$0.direct }.reduce(into: Set<String>()) { $0.formUnion($1.workspaceIDs(in: rooms)) }
        let ids = references.union(spaces.map(\.id)).sorted()
        return [("personal", AuthCopy.text("Personal workspace", language: language))] + ids.map { id in
            (id, model.rooms[id]?.content("m.room.name")["name"].text.nonempty ?? AuthCopy.interface("Unnamed workspace", language: language))
        }
    }
    private var activeWorkspaceID: String { workspaces.contains { $0.id == selectedWorkspace } ? selectedWorkspace : "personal" }
    private func belongsToWorkspace(_ room: HomeRoom) -> Bool {
        guard !direct && showsWorkspaces else { return true }
        let ids = room.workspaceIDs(in: Array(model.rooms.values))
        return activeWorkspaceID == "personal" ? ids.isEmpty : ids.contains(activeWorkspaceID)
    }
    private var joined: [HomeRoom] { model.conversationRooms.filter { $0.direct == direct && belongsToWorkspace($0) && (query.isEmpty || $0.title(me:model.userID).localizedCaseInsensitiveContains(query)) } }
    /// Every invitation shows whichever workspace is open: the sidebar mark counts them all.
    private var invitations: [HomeRoom] { ((showsWorkspaces ? model.workspaceInvitations : []) + model.roomInvitations.filter { $0.direct == direct }).filter { (query.isEmpty || $0.title(me:model.userID).localizedCaseInsensitiveContains(query)) } }
    private func pinKey(_ room: HomeRoom) -> String { model.commandPreferenceKey + "|" + room.id }
    private func isPinned(_ room: HomeRoom) -> Bool { pinnedRooms.components(separatedBy: "\n").contains(pinKey(room)) }
    private func togglePin(_ room: HomeRoom) {
        var keys = pinnedRooms.components(separatedBy: "\n").filter { !$0.isEmpty }
        if isPinned(room) { keys.removeAll { $0 == pinKey(room) } } else { keys.append(pinKey(room)) }
        pinnedRooms = keys.joined(separator: "\n")
    }
    /// The collapsed grid always keeps the open workspace in view.
    private var shownWorkspaces: [(id: String, name: String)] {
        guard !expandedWorkspaces, workspaces.count > workspacePreviewLimit else { return workspaces }
        let first = Array(workspaces.prefix(workspacePreviewLimit))
        guard !first.contains(where: { $0.id == activeWorkspaceID }), let active = workspaces.first(where: { $0.id == activeWorkspaceID }) else { return first }
        return first.dropLast() + [active]
    }
    private var canCreateChannel: Bool { activeWorkspaceID == "personal" || model.rooms[activeWorkspaceID]?.canCreateWorkspaceChannel(me:model.userID) == true }
    @ViewBuilder private var channelActions: some View {
        Button { socialMode = "channel" } label: { Label(SocialCopy.text("Create channel",language:language),systemImage:"plus") }.disabled(!canCreateChannel)
        Button { socialMode = "join" } label: { Label(AuthCopy.text("Join channel", language: language),systemImage:"arrow.down.right") }
    }
    private func accept(_ room: HomeRoom) async {
        if room.isWorkspace {
            if await model.acceptWorkspace(room.id) { selectedWorkspace = room.id }
        } else {
            await model.respondToInvitation(room.id, accept: true)
            if model.selectedRoom == room.id { finishSelection() }
        }
    }
    private func finishSelection() { if embedded { onOpen?() } else { dismiss() } }
    var body: some View {
        if desk { workspaceDesk } else if page { directoryActions(directoryPage).pageOptions { pageMenu } } else { directoryActions(directory) }
    }

    private var workspaceDesk: some View {
        let rooms = joined
        let name = workspaces.first { $0.id == activeWorkspaceID }?.name ?? t("Channels")
        return ScrollView {
            VStack(alignment: .leading, spacing: Dawn.sectionGap) {
                HStack(alignment: .top, spacing: 18) {
                    if Duet.active {
                        Image(systemName: "rectangle.3.group").font(.title2).frame(width: 48, height: 48)
                            .background(TerminalTheme.selection, in: Circle())
                    } else { DawnCover(width: 76, title: name) }
                    VStack(alignment: .leading, spacing: 12) {
                        DawnChapterHeading(subtitle: AuthCopy.text("Workspace", language: language), title: name)
                        if !Duet.active { DawnHorizon() }
                    }
                    Button { finishSelection() } label: { Image(systemName: "xmark").dawnCircle() }
                        .buttonStyle(.plain).accessibilityLabel(HomeCopy.text("Close", language: language))
                }.padding(Dawn.sectionGap)
                    .background { if !Duet.active { DawnHaze().clipShape(RoundedRectangle(cornerRadius: Dawn.heroRadius)) } }
                HStack(alignment: .firstTextBaseline) {
                    Text(t("Channels")).font(Dawn.section)
                    Text(String(rooms.count)).font(Dawn.cardFigure).foregroundStyle(TerminalTheme.secondary)
                }
                if rooms.isEmpty {
                    if model.loading { TerminalLoading(t("Loading…")) }
                    else { Text(t(query.isEmpty ? "No conversations yet." : "No matching conversations."))
                        .foregroundStyle(TerminalTheme.secondary) }
                }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 268), spacing: 18)], spacing: 18) {
                    ForEach(rooms) { room in
                        Button { guard !GuDuuContextDispatcher.swallowsTap else { return }; model.openRoom(room.id); finishSelection() } label: {
                            VStack(alignment: .leading, spacing: 12) {
                                HStack {
                                    Image(systemName: isPinned(room) ? "pin.fill" : room.external ? "globe" : "number")
                                        .frame(width: 38, height: 38).background(Duet.active ? TerminalTheme.selection : Dawn.color(Dawn.tint), in: Circle())
                                    Spacer()
                                    GuDuuUnreadBadgeView(badge: room.badge)
                                    Image(systemName: "arrow.up.right").font(Dawn.meta)
                                }
                                Text(model.conversationTitle(room)).font(Dawn.section).lineLimit(1)
                                Text(room.encrypted ? t("Encrypted conversation") : (room.messages().last?["content"]["body"].text.nonempty ?? t("No messages yet.")))
                                    .font(Dawn.ui).foregroundStyle(TerminalTheme.secondary).lineLimit(2, reservesSpace: true)
                            }.frame(maxWidth: .infinity, alignment: .leading).padding(20)
                                .dawnTile(selected: room.id == model.selectedRoom)
                                .contentShape(Rectangle())
                        }.buttonStyle(.plain)
                            .modifier(ChannelActionsMenu(model: model, room: room, pinned: isPinned(room)) { togglePin(room) })
                    }
                }
            }.padding(32).frame(maxWidth: Dawn.column)
        }.frame(maxWidth: .infinity, maxHeight: .infinity).background(TerminalTheme.background)
            .foregroundStyle(TerminalTheme.ink)
    }

    /// Names the list and holds its add actions. In a workspace it follows the invitations, which are not its channels.
    private var listHeader: some View {
        HStack {
            if showsWorkspaces {
                Text(t("Channels")).font(Dawn.active ? Dawn.reader : .system(size:17,weight:.semibold))
                if model.roomError == nil || !joined.isEmpty { Text(String(joined.count)).font(Dawn.active ? Dawn.serif(18) : .system(size:13,design:.monospaced)).foregroundStyle(.secondary) }
                Spacer()
                if model.rooms[activeWorkspaceID]?.canEditWorkspace(me:model.userID) == true {
                    Button { socialMode = "workspace-edit" } label: { TerminalControlIcon(symbol:"pencil") }
                        .buttonStyle(TerminalControlStyle()).accessibilityLabel(AuthCopy.text("Edit workspace", language: language))
                }
                GuDuuMenu { channelActions } label: { TerminalControlIcon(symbol:"plus") }
                    .buttonStyle(TerminalControlStyle()).accessibilityLabel(AuthCopy.interface("Add channel", language: language))
                    .accessibilityIdentifier("workspace.channel.add")
            } else if direct {
                Text(AuthCopy.text("Recent chats", language: language))
                    .font(.system(size:14,weight:.medium)).foregroundStyle(.secondary)
                Text(String(joined.count)).font(.system(size:12)).monospacedDigit().foregroundStyle(.secondary)
                Spacer()
                GuDuuMenu {
                    Button { socialMode = "friends" } label: {
                        Label(SocialCopy.text("Start direct chat",language:language),systemImage:"square.and.pencil")
                    }
                    Button { socialMode = "search" } label: {
                        Label(SocialCopy.text("Add friend",language:language),systemImage:"person.badge.plus")
                    }
                } label: { TerminalControlIcon(symbol:"plus") }
                    .buttonStyle(TerminalControlStyle())
                    .accessibilityLabel(AuthCopy.text("New chat or friend", language: language))
            } else {
            if direct || !showsWorkspaces || activeWorkspaceID == "personal" || model.rooms[activeWorkspaceID]?.canCreateWorkspaceChannel(me:model.userID) == true {
                Button { socialMode = direct ? "friends" : "channel" } label: { Label(SocialCopy.text(direct ? "Start direct chat" : "Create channel",language:language),systemImage:"plus") }
            }
            Spacer()
            if direct { Button(SocialCopy.text("Add friend",language:language)) { socialMode = "search" } }
            else { Button(AuthCopy.text("Join channel", language: language)) { socialMode = "join" } }
            }
        }.font(.system(size:14)).frame(minHeight:44)
    }

    private var directory: some View {
        VStack(alignment:.leading,spacing:16) {
            if !direct && showsWorkspaces {
                ScrollView {
                    workspaceGrid
                }.padding(.vertical, Dawn.active ? 8 : 0)
                    .frame(maxHeight:expandedWorkspaces ? 270 : (workspaces.count + 1 > workspaceColumns ? 152 : 76) + (Dawn.active ? 16 : 0))
                    .dawnTile()
                    .onGeometryChange(for: CGFloat.self) { $0.size.width.rounded() } action: { workspaceGridWidth = $0 }
                moreWorkspaces
            }
            if searchQuery == nil { searchField }
            if !showsWorkspaces { listHeader }
            if direct {
                Button { socialMode = "friends" } label: {
                    HStack {
                        Label(AuthCopy.text("Friend requests", language: language), systemImage: "person.crop.circle.badge.clock")
                        Spacer()
                        let count = model.friends.filter { $0.status == "incoming" }.count
                        if count > 0 { Text(String(count)).font(.caption.bold()).padding(7).background(TerminalTheme.button, in: Capsule()).foregroundStyle(TerminalTheme.buttonInk) }
                        Image(systemName: "chevron.right").font(.caption)
                    }.font(.system(size:14)).padding(.horizontal,12).frame(minHeight:48)
                        .background(TerminalTheme.ink.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
                }.buttonStyle(.plain)
            }
            ScrollView {
                roomList
            }.terminalRefreshable {
                await model.sync()
                if direct { await model.refreshFriends() }
            }
            if !showsWorkspaces && !direct {
                Button { Task { await model.sync() } } label: { Label(t("Refresh"),systemImage:"arrow.clockwise").frame(maxWidth:.infinity,minHeight:44) }.buttonStyle(TerminalActionStyle())
            }
        }.padding(Dawn.desktop && embedded ? 16 : 24)
    }

    private var pageMenu: some View {
        PageOptionsMenu(title: AuthCopy.text("Workspace", language: language), label: AuthCopy.interface("Workspace options", language: language),
                        help: AuthCopy.text("Join your team in a shared workspace.", language: language) + "\n\n" + AuthCopy.text("Channels and members are organized within this workspace.", language: language)) {
            Button { socialMode = "workspace-create" } label: { Label(AuthCopy.text("Create workspace", language: language), systemImage: "plus") }
            Button { socialMode = "workspace-join" } label: { Label(AuthCopy.text("Join workspace", language: language), systemImage: "arrow.down.right") }
            if model.rooms[activeWorkspaceID]?.canEditWorkspace(me: model.userID) == true {
                Button { socialMode = "workspace-edit" } label: { Label(AuthCopy.text("Edit workspace", language: language), systemImage: "pencil") }
            }
            Button { Task { await model.sync() } } label: { Label(t("Refresh"), systemImage: "arrow.clockwise") }.disabled(model.loading)
        }.accessibilityIdentifier("workspace.options")
    }
    /// Everything scrolls together, as on the other pages.
    private var directoryPage: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    VStack(alignment: .leading, spacing: 12) {
                        workspaceGrid.padding(.vertical, 8).dawnTile()
                            .onGeometryChange(for: CGFloat.self) { $0.size.width.rounded() } action: { workspaceGridWidth = $0 }
                        moreWorkspaces
                    }
                    searchField
                    roomList
                }.frame(maxWidth: Duet.pageWidth, alignment: .leading)
                    .padding(.horizontal, geometry.size.width < 500 ? 18 : 28)
                    .padding(.top, Duet.desk ? 30 : pageTopMargin).padding(.bottom, 24).frame(maxWidth: .infinity)
            }.scrollDismissesKeyboard(.interactively).terminalRefreshable { await model.sync() }
        }
    }

    private var workspaceGrid: some View {
        LazyVGrid(columns:Array(repeating:GridItem(.flexible(minimum:0),spacing:8),count:workspaceColumns),spacing:14) {
            ForEach(shownWorkspaces,id: \.id) { item in
                Button {
                    selectedWorkspace = item.id; if searchQuery == nil { query = "" }
                } label: {
                    VStack(spacing:7) {
                        ZStack {
                            Circle().fill(activeWorkspaceID == item.id ? TerminalTheme.button.opacity(0.35) : TerminalTheme.accent.opacity(0.08))
                            let badge = model.rooms[item.id]?.content("co.guduu.workspace.badge") ?? .null
                            let mark = String(badge["text"].text.prefix(4))
                            if !mark.isEmpty {
                                Text(mark.count > 2 ? String(mark.prefix(2)) + "\n" + String(mark.dropFirst(2)) : mark)
                                    .font(.system(size:12,weight:.semibold)).multilineTextAlignment(.center).lineLimit(2)
                            } else {
                                let symbol = badge["symbol"].text
                                Image(systemName:WorkspaceBadge.symbols.contains(symbol) ? symbol : (item.id == "personal" ? "person" : "rectangle.3.group"))
                                    .font(.system(size:18,weight:.regular))
                            }
                        }.frame(width:40,height:40)
                            .overlay { if let room = model.rooms[item.id] { WorkspaceAvatar(model:model,room:room) } }
                            .clipShape(Circle())
                            .overlay(Circle().stroke(activeWorkspaceID == item.id ? (Dawn.active ? Dawn.ember : TerminalTheme.accent) : TerminalTheme.ink.opacity(0.1),lineWidth:activeWorkspaceID == item.id ? 2 : 1))
                        Text(item.id == "personal" ? (AuthCopy.text("Personal", language: language)) : item.name)
                            .font(Duet.ui(11).weight(activeWorkspaceID == item.id ? .medium : .regular))
                            .lineLimit(1).frame(maxWidth:.infinity)
                    }.foregroundStyle(activeWorkspaceID == item.id ? TerminalTheme.accent : TerminalTheme.ink)
                        .frame(maxWidth:.infinity).padding(.vertical,3).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityLabel(item.name)
                    .accessibilityAddTraits(activeWorkspaceID == item.id ? .isSelected : [])
                    .guduuContextMenu(isEnabled: model.rooms[item.id]?.canEditWorkspace(me:model.userID) == true) {
                        Button { selectedWorkspace = item.id; socialMode = "workspace-edit" } label: {
                            Label(AuthCopy.text("Edit workspace", language: language),systemImage:"pencil")
                        }
                    }
            }
        GuDuuMenu {
            Button { socialMode = "workspace-create" } label: {
                Label(AuthCopy.text("Create workspace", language: language),systemImage:"plus")
            }
            Button { socialMode = "workspace-join" } label: {
                Label(AuthCopy.text("Join workspace", language: language),systemImage:"arrow.down.right")
            }
        } label: {
            VStack(spacing:7) {
                Image(systemName:"plus").font(.system(size:21,weight:.regular))
                    .frame(width:40,height:40)
                    .background(TerminalTheme.accent.opacity(0.05),in:Circle())
                    .overlay(Circle().stroke(TerminalTheme.accent.opacity(0.25),lineWidth:1))
                Text(AuthCopy.text("Add", language: language)).font(Duet.ui(11))
            }.foregroundStyle(TerminalTheme.accent).frame(maxWidth:.infinity).padding(.vertical,3)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(AuthCopy.text("Add workspace", language: language))
        }.padding(3)
    }

    @ViewBuilder private var moreWorkspaces: some View {
        if workspaces.count > workspacePreviewLimit {
            Button { expandedWorkspaces.toggle() } label: {
                HStack {
                    Text(AuthCopy.text(expandedWorkspaces ? "Show less" : "Show all", language: language))
                    Image(systemName:expandedWorkspaces ? "chevron.up" : "chevron.down")
                }.font(.system(size:12,weight:.medium)).frame(maxWidth:.infinity)
            }.buttonStyle(.plain)
        }
    }

    private var searchField: some View {
        HStack {
            Image(systemName:"magnifyingglass")
            TextField(t("Search"),text:Binding(get:{query},set:{query = $0})).textInputAutocapitalization(.never).autocorrectionDisabled()
            if !query.isEmpty { Button { query = "" } label: { Image(systemName:"xmark.circle.fill") }.accessibilityLabel(t("Clear search")) }
        }.font(Duet.desk ? Duet.row : nil).padding(14).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Duet.desk ? 12 : 8))
    }

    private var roomList: some View {
        LazyVStack(alignment:.leading,spacing:(showsWorkspaces || direct) ? 6 : 16) {
            if model.loading && model.rooms.isEmpty { TerminalLoading(t("Loading…")) }
            if let error = model.roomError ?? model.roomActionError ?? (showsWorkspaces && socialMode == nil && !invitations.isEmpty ? model.socialError : nil) {
                GuDuuNotice(text: t(error), boxed: true) { Button(t("Refresh")) { Task { await model.sync() } } }
            }
            if !invitations.isEmpty {
                Text(AuthCopy.interface("Invitations", language: language)).font(.system(size:14,weight:.medium)).foregroundStyle(.secondary)
                ForEach(invitations) { room in
                    VStack(alignment:.leading,spacing:12) {
                        Label(room.title(me:model.userID), systemImage: room.isWorkspace ? "rectangle.3.group" : direct ? "person" : "number").fontWeight(.medium)
                        if room.isWorkspace { Text(AuthCopy.interface("Workspace invitation", language: language)).font(.footnote).foregroundStyle(.secondary) }
                        if room.encrypted { Text(t("Encrypted conversations are not supported on this device yet.")).font(.footnote) }
                        HStack {
                            Button(direct ? t("Join conversation") : AuthCopy.text(room.isWorkspace ? "Join workspace" : "Join channel", language: language)) { Task { await accept(room) } }.disabled(model.roomActionBusy || model.socialBusy || room.encrypted)
                            Spacer()
                            Button(t("Decline"),role:.destructive) { decliningInvitation = room.id }.disabled(model.roomActionBusy || model.socialBusy)
                        }.buttonStyle(TerminalActionStyle())
                    }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Dawn.active ? Dawn.tileRadius : 12))
                        .id("invitation:" + room.id)
                }
            }
            if showsWorkspaces { listHeader }
            if !showsWorkspaces && !direct { Text(AuthCopy.interface("Joined", language: language) + " · \(joined.count)").font(.system(size:14,weight:.medium)).foregroundStyle(.secondary) }
            ForEach(joined) { room in
                Button { guard !GuDuuContextDispatcher.swallowsTap else { return }; model.openRoom(room.id); finishSelection() } label: {
                    HStack(alignment:.center,spacing:12) {
                        if direct { HomePeerAvatar(model: model, room: room, size: 44) } else { Image(systemName:room.external ? "globe" : "number").frame(width:24).foregroundStyle(TerminalTheme.accent) }
                        VStack(alignment:.leading,spacing:6) {
                            Text(model.conversationTitle(room)).font(Duet.ui(16).weight(room.badge.isUnread ? .semibold : .medium)).lineLimit(1)
                            Text(room.encrypted ? t("Encrypted conversation") : (room.messages().last?["content"]["body"].text.nonempty ?? t("No messages yet."))).font(Duet.ui(13)).lineLimit((showsWorkspaces || direct) ? 1 : 2)
                                .foregroundStyle(room.badge.isUnread ? TerminalTheme.ink.opacity(0.78) : Color.secondary)
                        }.frame(maxWidth:.infinity,alignment:.leading)
                        GuDuuUnreadBadgeView(badge: room.badge)
                        if showsWorkspaces { Image(systemName:"chevron.right").font(.system(size:11,weight:.medium)).foregroundStyle(TerminalTheme.ink.opacity(0.35)) }
                    }.padding(Dawn.desktop ? 14 : direct ? 12 : 16).frame(minHeight:Dawn.desktop ? 84 : 76)
                        .background((showsWorkspaces || direct) && model.selectedRoom == room.id ? (Dawn.active ? TerminalTheme.selection : TerminalTheme.accent.opacity(0.1)) : TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Dawn.active ? Dawn.tileRadius : (showsWorkspaces || direct) ? 12 : 8))
                }.buttonStyle(.plain).id("joined:" + room.id)
                    .accessibilityValue(room.badge.countText.map { AuthCopy.format("ui.HomePreviewView.4.yes", language: AuthCopy.languages.contains(language) ? language : "zh-Hant", $0) } ?? (room.badge.isUnread ? AuthCopy.text("ui.HomePreviewView.4.no", language: AuthCopy.languages.contains(language) ? language : "zh-Hant") : ""))
                    .modifier(ChannelActionsMenu(model: model, room: room, pinned: isPinned(room)) { togglePin(room) })
            }
            if joined.isEmpty && showsWorkspaces && query.isEmpty && model.roomError == nil && !model.loading {
                VStack(alignment:.leading,spacing:12) {
                    Text(AuthCopy.interface("No channels in this workspace yet", language: language)).font(.system(size:16,weight:.medium))
                    Text(AuthCopy.interface("A channel keeps one topic and its people together.", language: language)).font(.footnote).foregroundStyle(.secondary)
                    if canCreateChannel { Button(SocialCopy.text("Create channel",language:language)) { socialMode = "channel" }.buttonStyle(TerminalActionStyle(primary:true)) }
                }.padding(18).frame(maxWidth:.infinity,alignment:.leading).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:Dawn.active ? Dawn.tileRadius : 12))
            } else if joined.isEmpty && invitations.isEmpty && model.roomError == nil && !model.loading {
                AuthComment {
                    VStack(alignment:.leading,spacing:10) {
                        Text(t(query.isEmpty ? "No conversations yet." : "No matching conversations."))
                        if query.isEmpty { Text(t(direct ? "Existing direct conversations and invitations appear here." : "Joined channels and invitations appear here.")).font(.footnote).foregroundStyle(.secondary) }
                    }
                }.padding(.vertical,20)
            }
        }.frame(maxWidth:.infinity,alignment:.leading)
    }

    private func directoryActions(_ content: some View) -> some View {
        content.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(AuthAppearance())
            .actionConfirmation(.declineChannelInvitation, language: language, item: $decliningInvitation, busy: model.roomActionBusy || model.socialBusy) { id in
                Task { if model.rooms[id]?.isWorkspace == true { await model.declineWorkspace(id) } else { await model.respondToInvitation(id, accept: false) } }
            }
            .modifier(TerminalSheetNavigation(hidden:embedded, title: AuthCopy.text(direct ? "Direct messages" : showsWorkspaces ? "Workspace" : "Channels", language: language), quiet:true))
            .sheet(isPresented:Binding(get:{socialMode != nil},set:{if !$0 {socialMode = nil}})) {
                if socialMode == "workspace-edit" {
                    HomeWorkspaceForm(model:model,joining:false,onComplete:{ _ in socialMode = nil },editingID:activeWorkspaceID)
                }
                else if socialMode == "workspace-create" || socialMode == "workspace-join" {
                    HomeWorkspaceForm(model:model, joining:socialMode == "workspace-join") { id in selectedWorkspace = id; socialMode = nil }
                }
                else if socialMode == "join" { HomeJoinChannel(model: model, onOpen: { socialMode = nil; finishSelection() }) }
                else { HomeSocialView(model:model,mode:socialMode ?? "friends",onOpen:{ socialMode = nil; finishSelection() }, initialWorkspace:showsWorkspaces ? activeWorkspaceID : "personal") }
            }.task(id: direct) {
                await model.sync()
                if direct { await model.refreshFriends() }
                #if DEBUG
                await model.auditRoomCounts()
                #endif
            }
    }
}

struct HomeRoomDetails: View {
    let model: HomeModel
    let id: String
    /// A column beside the messages on the Mac, where the top bar already names the room.
    var embedded = false
    @State private var showInvite = false
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key:String) -> String { RoomCopy.text(key,language:language) }
    var body: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:20) {
                if let room = model.rooms[id] {
                    if !embedded { Text(t(room.title(me:model.userID))).font(.title2) }
                    if let topic = room.content("m.room.topic")["topic"].text.nonempty { AuthComment { Text(topic).textSelection(.enabled) } }
                    if !embedded || room.encrypted { Text(t(room.encrypted ? "Encrypted conversation" : room.direct ? "Direct messages" : "Channels")).foregroundStyle(.secondary) }
                    if room.canManagePersonal(me:model.userID) {
                        Button(SocialCopy.text("Invite friend",language:language)) { showInvite = true }.buttonStyle(TerminalActionStyle())
                    }
                    if room.direct {
                        if !embedded { HomePeerAvatar(model: model, room: room, size: 56) }
                        if let identity = model.peerIdentityLabel(for: room) { Text(identity).font(.caption).foregroundStyle(.secondary).textSelection(.enabled) }
                        let history = model.directHistory(for: room)
                        if history.count > 1 {
                            GuDuuDisclosure(AuthCopy.format("Previous conversations (%@)", language: language, String(history.count))) {
                                ForEach(history) { previous in
                                    Button { model.openRoom(previous.id); if !embedded { dismiss() } } label: {
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(previous.messages().last?["content"]["body"].text.nonempty ?? t("No messages yet.")).lineLimit(2)
                                            if let stamp = previous.events.last?["origin_server_ts"].number, stamp > 0 {
                                                Text(Date(timeIntervalSince1970: stamp / 1000), style: .date).font(.caption).foregroundStyle(.secondary)
                                            }
                                        }.frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                    }.buttonStyle(.plain)
                                }
                            }
                        }
                    }
                    if !room.direct { NativeRoomMemorySection(model: model, roomID: id) }
                    let members = room.state.values.filter { $0["type"].text == "m.room.member" && ["join","invite"].contains($0["content"]["membership"].text) }.sorted { $0["state_key"].text < $1["state_key"].text }
                    Text(AuthCopy.interface("Members", language: language) + " · \(members.count)").font(.system(size:14,weight:.medium)).foregroundStyle(.secondary)
                    ForEach(members,id:\.memberKey) { member in
                        HStack(spacing: embedded ? 12 : nil) { Image(systemName:"person.crop.circle"); Text(member["content"]["displayname"].text.nonempty ?? "GuDuu"); Spacer(); if member.memberKey == model.userID { Text(t("You")).foregroundStyle(.secondary) } else if member["content"]["membership"].text == "invite" { Text(SocialCopy.text("Waiting for acceptance",language:language)).font(.caption).foregroundStyle(.secondary) } }.padding(.vertical,8)
                    }
                    let files = embedded ? Array(room.messages().filter { ["m.file", "m.image", "m.video", "m.audio"].contains($0["content"]["msgtype"].text) && !$0["content"]["url"].text.isEmpty }.suffix(8).reversed()) : []
                    if !files.isEmpty {
                        Text(AuthCopy.interface("desk.Files", language: language)).font(.system(size: 14, weight: .medium)).foregroundStyle(.secondary).padding(.top, 8)
                        ForEach(files, id: \.eventID) { RoomAttachmentCard(content: $0["content"], api: model.api, roomID: id, compact: true) }
                    }
                } else { Text(t("This conversation is no longer available.")) }
            }.font(embedded ? .system(size: 17) : nil).frame(maxWidth:.infinity,alignment:.leading).padding(24)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).modifier(AuthAppearance())
            .modifier(TerminalSheetNavigation(hidden: embedded, title: t("Conversation details"), quiet: true))
            .sheet(isPresented:$showInvite) { HomeSocialView(model:model,mode:"invite",onOpen:{showInvite = false},channel:id) }
    }
}
extension NodeJSON { var memberKey: String { self["state_key"].text } }

enum RoomCopy {
    static func text(_ key:String,language:String) -> String {
        let values: [String:[String]] = AuthCopy.variantTable("RoomCopy.values", languages: ["zh-Hant", "ja", "ko"])
        if let index = ["zh-Hant","ja","ko"].firstIndex(of:language), let row = values[key] { return row[index] }
        return HomeCopy.text(key,language:language)
    }
}

struct HomeSocialView: View {
    let model: HomeModel
    let mode: String
    let onOpen: () -> Void
    var channel: String? = nil
    var initialWorkspace = "personal"
    @State private var destinationWorkspace = "personal"
    @State private var input = ""
    @State private var topic = ""
    @State private var createdRoom: String?
    @State private var showCreatedInvite = false
    @State private var scanFriend = false
    @State private var myCode = false
    @State private var findFriend = false
    @State private var confirmPeer: HomePerson?
    @State private var decliningFriend: String?
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private func t(_ key:String) -> String { SocialCopy.text(key,language:language) }
    var body: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:20) {
                if mode == "channel", let createdRoom {
                    Label(t("Channel created."), systemImage: "checkmark.circle.fill").font(.title2).foregroundStyle(TerminalTheme.accent)
                    Text(model.rooms[createdRoom]?.title(me: model.userID) ?? input).font(.headline)
                    Text(AuthCopy.text("Channel created. No one was invited automatically.", language: language)).font(.footnote).foregroundStyle(.secondary)
                    Button(t("Invite friend")) { showCreatedInvite = true }.buttonStyle(TerminalActionStyle(primary: true))
                    Button(t("Open conversation")) { model.openRoom(createdRoom); onOpen() }.buttonStyle(TerminalActionStyle())
                } else if mode == "channel" {
                    WorkspaceFormIntro(symbol:"number", text:AuthCopy.text("Keep a topic and its conversations together.", language: language))
                    VStack(alignment:.leading,spacing:20) {
                        VStack(alignment:.leading,spacing:8) {
                            WorkspaceFieldLabel(title:AuthCopy.text("Workspace", language: language))
                            GuDuuPicker(AuthCopy.text("Workspace", language: language), selection:$destinationWorkspace,
                                        options: [("personal", AuthCopy.text("Personal workspace", language: language))]
                                            + model.joinedWorkspaces.filter { $0.canCreateWorkspaceChannel(me:model.userID) }.map { ($0.id, $0.title(me:model.userID)) })
                            .frame(maxWidth:.infinity,alignment:.leading).padding(12)
                                .background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12)).disabled(model.socialBusy)
                        }
                        VStack(alignment:.leading,spacing:8) {
                            WorkspaceFieldLabel(title:t("Channel name"), detail:"\(input.count)/64")
                            TextField(AuthCopy.text("e.g. Product design", language: language),text:$input)
                                .padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12)).disabled(model.socialBusy)
                        }
                        if destinationWorkspace == "personal" {
                            VStack(alignment:.leading,spacing:8) {
                                WorkspaceFieldLabel(title:AuthCopy.text("Description", language: language), detail:AuthCopy.text("Optional", language: language))
                                TextField(AuthCopy.text("What is this channel for?", language: language), text:$topic,axis:.vertical)
                                    .lineLimit(3...5).padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:12)).disabled(model.socialBusy)
                            }
                        }
                    }
                    Label(AuthCopy.text("Private channel · Invitation only", language: language),systemImage:"lock")
                        .font(.system(size:13)).foregroundStyle(.secondary)
                } else if mode == "search" {
                    AuthComment { Text(t("Search by GuDuu number. A request is sent only after you confirm.")).font(.footnote) }
                    HStack {
                        #if !targetEnvironment(macCatalyst)
                        Button { scanFriend = true } label: { Label(AuthCopy.text("Scan QR", language: language), systemImage: "qrcode.viewfinder") }
                        #endif
                        Spacer()
                        Button { myCode = true } label: { Label(AuthCopy.text("My QR code", language: language), systemImage: "qrcode") }.disabled(model.number.isEmpty)
                    }.buttonStyle(TerminalActionStyle())
                    TextField(t("GuDuu number"),text:$input).keyboardType(.numberPad).textInputAutocapitalization(.never).autocorrectionDisabled().padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8)).disabled(model.socialBusy)
                    Button(t("Search")) { Task { await model.searchPeople(input) } }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy || input.isEmpty)
                    ForEach(model.people) { person in
                        VStack(alignment:.leading,spacing:12) {
                            Text(person.name).fontWeight(.semibold)
                            Text(person.number).font(.system(size:14,design:.monospaced)).foregroundStyle(.secondary)
                            if let row = model.friends.first(where:{$0.peer == person.id}) {
                                if row.status == "friend" {
                                    Button(t("Start direct chat")) { Task { if await model.startDirect(row.peer) { onOpen() } } }.buttonStyle(TerminalActionStyle(primary: true))
                                } else if row.status == "incoming" {
                                    Button(t("Accept friend")) { Task { await acceptAndOpen(row) } }.buttonStyle(TerminalActionStyle(primary: true))
                                } else { Text(t("Waiting for acceptance")).font(.footnote) }
                            } else { Button(t("Add friend")) { confirmPeer = person }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy) }
                        }.padding(16).frame(maxWidth:.infinity,alignment:.leading).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8))
                    }
                } else {
                    AuthComment { Text(t(mode == "invite" ? "Choose an accepted friend to invite to this channel." : "Choose an accepted friend to open a private conversation.")).font(.footnote) }
                    ForEach(model.friends.sorted { ($0.status == "incoming" ? 0 : $0.status == "friend" ? 1 : 2) < ($1.status == "incoming" ? 0 : $1.status == "friend" ? 1 : 2) }) { row in
                        VStack(alignment:.leading,spacing:12) {
                            Text(row.name).fontWeight(.semibold)
                            Text(model.verifiedNumbers[row.peer] ?? "").font(.system(size:13,design:.monospaced)).foregroundStyle(.secondary)
                            if row.status == "friend" {
                                Button(t(mode == "invite" ? "Invite friend" : "Start direct chat")) {
                                    if mode == "invite" { confirmPeer = HomePerson(id:row.peer,name:row.name,number:model.verifiedNumbers[row.peer] ?? "") }
                                    else { Task { if await model.startDirect(row.peer) { onOpen() } } }
                                }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy)
                            } else if row.status == "incoming" {
                                HStack {
                                    Button(t("Accept friend")) { Task { await acceptAndOpen(row) } }
                                    Spacer()
                                    Button(t("Decline"),role:.destructive) { decliningFriend = row.id }
                                }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy)
                            } else { Text(t("Waiting for acceptance")).font(.footnote) }
                        }.padding(16).background(TerminalTheme.panel,in:RoundedRectangle(cornerRadius:8))
                    }
                    if model.friends.isEmpty && !model.socialBusy && model.socialError == nil { Text(t("No friends yet. Use Add friend in the direct chat list.")).foregroundStyle(.secondary) }
                    HStack {
                        Button(t("Add friend")) { findFriend = true }.buttonStyle(TerminalActionStyle(primary: true))
                        Spacer()
                        Button(t("Refresh")) { Task { await model.refreshFriends() } }.buttonStyle(TerminalActionStyle()).disabled(model.socialBusy)
                    }
                }
                if model.socialBusy { TerminalLoading(t("Loading…")) }
                if let error = model.socialError { GuDuuNotice(t(error)) }
                if let notice = model.socialNotice { AuthComment { Text(t(notice)).font(.footnote).foregroundStyle(TerminalTheme.accent) } }
            }.padding(24).frame(maxWidth:.infinity,alignment:.leading)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent).modifier(AuthAppearance())
            .safeAreaInset(edge:.bottom,spacing:0) {
                if mode == "channel", createdRoom == nil {
                    Button { Task { if await model.createChannel(input,topic:topic,workspace:destinationWorkspace) { createdRoom = model.selectedRoom } } } label: {
                        Text(t("Create channel")).frame(maxWidth:.infinity,minHeight:24)
                    }.buttonStyle(TerminalActionStyle(primary:true))
                        .disabled(model.socialBusy || input.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || input.count > 64 || topic.count > 500)
                        .padding(.horizontal,24).padding(.vertical,16).background(TerminalTheme.background)
                }
            }
            .onAppear { destinationWorkspace = initialWorkspace }
            .modifier(TerminalSheetNavigation(title: t(mode == "channel" ? "Create channel" : mode == "search" ? "Add friend" : mode == "invite" ? "Invite friend" : "Friends"), quiet:mode == "channel"))
            .sheet(isPresented: $findFriend, onDismiss: { Task { await model.refreshFriends() } }) { HomeSocialView(model: model, mode: "search", onOpen: { findFriend = false }) }
            .sheet(isPresented: $scanFriend) { SocialCodeScanner { code in input = code; scanFriend = false } }
            .sheet(isPresented: $myCode) { SocialMyCode(number: model.number) }
            .sheet(isPresented: $showCreatedInvite) { if let createdRoom { HomeSocialView(model: model, mode: "invite", onOpen: { showCreatedInvite = false }, channel: createdRoom) } }
            .guduuDialog(t(mode == "invite" ? "Invite this friend to the channel?" : "Send friend request?"),isPresented:Binding(get:{confirmPeer != nil},set:{if !$0 {confirmPeer = nil}}),titleVisibility:.visible) {
                if let person = confirmPeer { Button(t("Send request") + " · " + person.number) { Task {
                    if mode == "invite", let channel { if await model.inviteFriendToChannel(person.id,channel:channel) { onOpen() } }
                    else { await model.requestFriend(person.id) }
                }; confirmPeer = nil } }
                Button(t("Cancel"),role:.cancel) { confirmPeer = nil }
            }
            .actionConfirmation(.declineFriendRequest, language: language, item: $decliningFriend, busy: model.socialBusy) { id in
                Task { await model.respondToFriend(id, accept: false) }
            }
            .onChange(of:input) { _,_ in if mode == "search" && !model.socialBusy { model.people = []; model.socialNotice = nil; model.socialError = nil } }
            .task {
                model.socialError = nil; model.socialNotice = nil; model.people = []
                if mode != "channel" { await model.refreshFriends() }
                if mode == "friends" || mode == "invite" {
                    while !Task.isCancelled {
                        do { try await Task.sleep(for:.seconds(10)) } catch { return }
                        if !Task.isCancelled { await model.refreshFriends() }
                    }
                }
            }
    }
    private func acceptAndOpen(_ row: HomeFriend) async {
        await model.respondToFriend(row.id, accept: true)
        guard mode != "invite", model.friends.contains(where: { $0.peer == row.peer && $0.status == "friend" }) else { return }
        if await model.startDirect(row.peer) { onOpen() }
    }

}

enum SocialCopy {
    static func text(_ key:String,language:String) -> String {
        let values:[String:[String]] = AuthCopy.variantTable("SocialCopy.values", languages: ["zh-Hant", "ja", "ko"])
        if let index = ["zh-Hant","ja","ko"].firstIndex(of:language), let row = values[key] { return row[index] }
        return RoomCopy.text(key,language:language)
    }
}

/// Compatibility wrapper for chat callers; internal command names stay out of product copy.
struct TerminalActivity: View {
    let command: String
    let label: String
    var showsCommand = true
    var body: some View {
        TerminalLoading(label.isEmpty ? nil : label, showsLabel: showsCommand)
    }
}

/// Keeps dismissal controls reachable while the form scrolls; uses the native sheet gesture.
struct TerminalSheetNavigation: ViewModifier {
    var hidden = false
    let title: String
    var quiet = false
    var onBack: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var backLabel: String {
        return AuthCopy.text("ui.LiveHomeView.1", language: AuthCopy.languages.contains(language) ? language : "en")
    }
    func body(content: Content) -> some View {
        content.safeAreaInset(edge: .top, spacing: 0) {
            if !hidden {
            HStack(spacing: 8) {
                if quiet {
                    Text(title).font(.system(size:24,weight:.semibold)).lineLimit(1).minimumScaleFactor(0.8)
                } else {
                Button { if let onBack { onBack() } else { dismiss() } } label: {
                    HStack(spacing: 8) {
                        TerminalControlIcon(symbol: "chevron.left")
                        Text(title).font(.system(size: 23, weight: .semibold, design: .monospaced)).lineLimit(1).minimumScaleFactor(0.75)
                    }.frame(minHeight: 44).contentShape(Rectangle())
                }.accessibilityLabel(backLabel).accessibilityIdentifier("sheet.back")
                }
                Spacer(minLength: 0)
                Button { dismiss() } label: {
                    TerminalControlIcon(symbol: "xmark")
                }.accessibilityLabel(HomeCopy.text("Close", language: language)).accessibilityIdentifier("sheet.close")
            }.buttonStyle(TerminalControlStyle()).foregroundStyle(TerminalTheme.ink)
                .padding(.leading, 24).padding(.trailing, 14).padding(.top, 10).padding(.bottom, 6)
                .background(TerminalTheme.background)
            }
        }
        .presentationDragIndicator(.visible)
        .interactiveDismissDisabled(false)
    }
}

/// After a refused Main AI message: why, then the same daily claim and plans as Settings.
struct CreditsPromptView: View {
    let model: HomeModel
    let prompt: CreditsPrompt
    let language: String
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 0) {
                Text(AuthCopy.interface("Your message is kept. Claim today's free credits or choose a plan, then send it again.", language: language))
                    .font(.subheadline).foregroundStyle(.secondary)
                    .padding(.horizontal, 20).padding(.top, 4).padding(.bottom, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                HomeMembershipView(model: model, language: language, embedded: true)
            }
            .navigationTitle(AuthCopy.interface(prompt.reason == .credits ? "Not enough credits" : "Membership needed", language: language))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(AuthCopy.text("Close", language: language)) { dismiss() }
                        .accessibilityIdentifier("credits.close")
                }
            }
        }
        .accessibilityIdentifier("credits.prompt")
        .modifier(AuthAppearance())
    }
}
