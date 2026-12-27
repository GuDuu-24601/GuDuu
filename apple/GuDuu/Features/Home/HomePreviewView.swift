// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import QuickLook
import UIKit
import AVFoundation

/// Shared terminal layout: offline design preview or authenticated live model.
struct HomePreviewView: View {
    var onSignOut: (() -> Void)? = nil
    var signOutBusy = false
    var model: HomeModel? = nil
    /// Mac: the user's own server still needs its first setup, which opens as the Settings page.
    var serverSetup: ServerSetupModel? = nil
    var onServerSetupClosed: () -> Void = {}
    @AppStorage(QuickMenuLayout.storageKey) private var quickMenuLayout = ""
    @AppStorage("guduu.quickMenu.accounts.v2") private var accountLayouts = ""
    private var menuTitles: [String] { QuickMenuLayout.decode(QuickMenuLayout.scoped(accountLayouts, scope: model?.commandPreferenceKey, fallback: quickMenuLayout)) }
    @State private var menuCenter: CGPoint?
    @State private var menuClosing = false
    @State private var hoveredNavigationIcon: String?
    @State private var menuHovered: Int?
    @State private var menuOrigin: CGPoint?
    @State private var menuMoved = false
    @State private var nativePermissionRequest: NativeAppPresentation?
    @State private var showHistory = false
    @State private var duetMake = false
    @State private var showMembership = false
    @State private var showProfile = false
    @State private var settingsInitialPage = "Settings"
    @AppStorage("guduu.desk.info") private var deskInfo = true
    @State private var deskAssistant = false
    @State private var settingsInitialFeature: String?
    @State private var showGoalWorkbench = false
    @State private var showCompanionSpace = false
    @State private var showCompanionChat = false
    @State private var showAttachments = false
    @State private var localPreviewURL: URL?
    @State private var previewDirectory: URL?
    @State private var dismissedSuggestion = ""
    @State private var chatTool: String?
    @State private var roomDirectory: String?
    @State private var socialEntry: String?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    #if DEBUG
    @State private var showConversations = ProcessInfo.processInfo.arguments.contains("--preview-sidebar")
    @State private var showInvite = ProcessInfo.processInfo.arguments.contains("--preview-invite")
    #else
    @State private var showConversations = false
    @State private var showInvite = false
    #endif
    @State private var previewDraft = ""
    @StateObject private var voice = VoiceInputModel()
    @StateObject private var quickVoice = VoiceInputModel()
    @Environment(\.scenePhase) private var voiceScenePhase
    @State private var previewCLI = false
    @State private var showTerminal = false
    @State private var keyboardShown = false
    @State private var manualMentionPicker = false
    @State private var showCommands = false
    @State private var expandedComposer = false
    @FocusState private var expandedEditorFocused: Bool
    @State private var composerTextHeight: CGFloat = 0
    private var compactAttachments: Bool { expandedComposer || composerTextHeight > 52 }
    private var draft: String {
        get { model?.draft ?? previewDraft }
        nonmutating set { if let model { model.writeDraft(newValue) } else { previewDraft = newValue } }
    }
    @State private var settingsViewport = CGSize(width: 1024, height: 768)
    @State private var wideLayout = false
    @State private var horizontalLayout = false
    @State private var lastSidebarSwipe = Date.distantPast
    @State private var drawer = HomeDrawer()
    private var swipedSidebar: Bool { drawer.swallowsTap || Date().timeIntervalSince(lastSidebarSwipe) <= 0.35 }
    @AppStorage("guduu.home.sidebarCollapsed") private var sidebarCollapsed = false
    @State private var search = ""
    @State private var deskSearching = false
    @FocusState private var deskSearchFocused: Bool
    @State private var deskTrail = DeskTrail()
    @State private var selectedWorkspace = "personal"
    private struct RoomReview: Identifiable {
        let id = UUID()
        let model: HomeModel
        let room: String
        let recipient: String
        let draft: String
        let mention: String?
        let files: [ComposerFile]
        let audio: VoiceMessageDraft?
        let text: String
    }
    @State private var roomReview: RoomReview?
    @State private var notice = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.serviceConnection) private var connection
    @FocusState private var composing: Bool
    @FocusState private var companionComposing: Bool
    private func text(_ key: String) -> String { HomeCopy.text(key, language: language) }
    private var muted: Color { TerminalTheme.ink.opacity(0.52) }
    private var line: Color { TerminalTheme.ink.opacity(0.13) }

    var body: some View {
        GeometryReader { geometry in
            let isWide = geometry.size.width >= 760
            let isHorizontal = geometry.size.width >= 1100
            let desk = Duet.desk && isWide
            let panelWidth: CGFloat = desk ? (sidebarCollapsed ? 0 : Duet.sidebarWidth) : isWide && sidebarCollapsed ? 60 : isHorizontal ? 88 : isWide ? 280 : min(geometry.size.width * 0.84, 360)
            let directoryWidth: CGFloat = Dawn.desktop ? Dawn.directoryWidth : 300
            let navigationWidth: CGFloat = !desk && isHorizontal && !sidebarCollapsed ? panelWidth + directoryWidth : panelWidth
            ZStack(alignment: .leading) {
                TerminalTheme.background.ignoresSafeArea().zIndex(-2)
                if isWide || showConversations {
                    HStack(spacing:0) {
                        if desk {
                            if !sidebarCollapsed {
                                AnyView(deskSidebar).frame(width: panelWidth)
                                    .overlay(alignment: .trailing) { Rectangle().fill(TerminalTheme.border).frame(width: 1) }
                            }
                        } else if isHorizontal || (isWide && sidebarCollapsed) {
                            AnyView(tabletNavigation).frame(width:panelWidth)
                                .overlay(alignment:.trailing) { Rectangle().fill(TerminalTheme.border).frame(width:1) }
                            if !sidebarCollapsed {
                                AnyView(tabletConversationList).background(TerminalTheme.sidebar).frame(width:directoryWidth)
                                    .overlay(alignment:.trailing) { Rectangle().fill(TerminalTheme.border).frame(width:1) }
                            }
                        } else {
                            // Bound the sidebar's generic metadata depth on physical iPads.
                            // Its nested navigation/settings types otherwise exhaust the
                            // main-thread stack while Swift instantiates this HStack.
                            AnyView(conversationPanel).frame(width:panelWidth)
                                .overlay(alignment:.trailing) { if isWide { Rectangle().fill(TerminalTheme.border).frame(width:1) } }
                        }
                    }.frame(maxHeight:.infinity)
                        .contentShape(Rectangle())
                        .simultaneousGesture(
                            DragGesture(minimumDistance: 24)
                                .onChanged { value in
                                    if isWide && abs(value.translation.width) > 24 &&
                                        abs(value.translation.width) > abs(value.translation.height) * 1.5 {
                                        lastSidebarSwipe = Date()
                                    }
                                }
                                .onEnded { value in
                                    guard isWide,
                                          abs(value.translation.width) > 48,
                                          abs(value.translation.width) > abs(value.translation.height) * 1.5 else { return }
                                    lastSidebarSwipe = Date()
                                    let collapse = value.translation.width < 0
                                    // Finish the touch before moving controls beneath its end point.
                                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
                                        sidebarCollapsed = collapse
                                    }
                                }
                        )
                        .blocksQuickMenu().accessibilityIdentifier("home.navigation.sidebar")
                        .transition(HomeDrawerHold.transition).zIndex(-1)
                }
                primaryContent(safeInsets: geometry.safeAreaInsets)
                    .background(TerminalTheme.background)
                    .accessibilityHidden((!isWide && showConversations) || (isWide && (desk || !isHorizontal || sidebarCollapsed || showingWorkspace) && roomDirectory != nil && !workspacePage && !deskSettings))
                    .overlay {
                        if !desk && isWide && isHorizontal && !sidebarCollapsed && showingWorkspace, let model {
                            HomeRoomDirectory(model: model, direct: false, showsWorkspaces: true, embedded: true,
                                onOpen: { roomDirectory = nil }, searchQuery: $search,
                                workspaceSelection: $selectedWorkspace, desk: true)
                        } else if isWide && (desk || !isHorizontal || sidebarCollapsed) && !workspacePage && !deskSettings, let directory = roomDirectory, let model {
                            HomeRoomDirectory(model:model, direct:directory == "direct", embedded:true, onOpen:{ roomDirectory = nil }, searchQuery:$search).id(directory)
                                .safeAreaInset(edge:.top, spacing:0) {
                                    HStack {
                                        Text(text(directory == "direct" ? "Direct messages" : "Channels"))
                                            .font(.system(size:24,weight:.semibold))
                                        Spacer()
                                        iconButton("xmark",label:"Close") { roomDirectory = nil }
                                    }.padding(.horizontal,24).padding(.top, desk ? Duet.barHeight : 0).padding(.vertical,12).background(TerminalTheme.background)
                                }
                        }
                    }
                    .padding(.leading, isWide ? navigationWidth : 0)
                    // Slide the page as one piece, so labels and controls inside it never move separately.
                    .geometryGroup()
                    .modifier(HomeDrawerPage(drawer: drawer, compact: !isWide, open: showConversations, width: panelWidth) { togglePanel(false) })
                if quickVoice.quick { VoiceHoldOverlay(voice: quickVoice, language: language).zIndex(200) }
                if let menuCenter {
                    SevenPetalMenu(language: language, titles: menuTitles, center: menuCenter, closing: menuClosing, hovered: $menuHovered,
                                   close: { dismissQuickMenu() }) { tab in
                        dismissQuickMenu(); composing = false; choose(tab)
                    }.zIndex(100)
                }
            }
                .onAppear {
                    settingsViewport = geometry.size
                    wideLayout = isWide; horizontalLayout = isHorizontal
                    #if DEBUG
                    // Open real signed-in settings during physical-device crash regression.
                    let args = ProcessInfo.processInfo.arguments
                    if args.contains("--preview-chat-cards"), args.contains("--workspaces") { roomDirectory = "workspaces" }
                    if let index = args.firstIndex(of: "--acceptance-settings-page"), args.indices.contains(index + 1),
                       ["Settings", "Connectors", "Appearance", "Language", "Sidebar", "Notifications", "Petal shortcuts", "Devices", "Skin"].contains(args[index + 1]) {
                        settingsInitialPage = args[index + 1]
                        showProfile = true
                    }
                    #endif
                }
                .onChange(of: roomDirectory) { _, value in
                    if value != nil, deskSettings { showProfile = false }
                }
                .onChange(of: geometry.size) { _, size in settingsViewport = size }
                .onChange(of: model?.terminalOpenRequest ?? 0) { _, value in if value > 0 { choose("CLI") } }
                .onChange(of: isHorizontal) { _, value in horizontalLayout = value }
                .onChange(of: isWide) { _, value in wideLayout = value; showConversations = false }
                .onChange(of: model?.destination) { old, _ in
                    // The first chat arriving after sign-in is not a move away from Settings.
                    if deskSettings, old != "ai:" { showProfile = false }
                    if workspacePage, model?.selectedRoom != nil { roomDirectory = nil }
                    showCommands = false; voice.cancel(); voice.panel = false; quickVoice.cancel(); quickVoice.quickNotice = nil }
                .onChange(of: voice.phase) { _, phase in
                    if phase == .review, model?.destination == voice.destination {
                        draft = VoiceInputModel.append(voice.transcript, to: draft)
                    }
                }
                .onChange(of: voiceScenePhase) { _, phase in if phase == .background { if voice.active { voice.interrupt() }; if quickVoice.active { quickVoice.interrupt() } } }
                .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { _ in if voice.active { voice.interrupt() }; if quickVoice.active { quickVoice.interrupt() } }
                .onDisappear { voice.cancel(); quickVoice.cancel() }
                .scrollDisabled(menuCenter != nil || quickVoice.quick)
                .coordinateSpace(name: "home-surface")
                // Keep moving bubble frames local to the gesture observer during scrolling.
                .backgroundPreferenceValue(QuickMenuExclusions.self) { menuExclusions in
                    BlankAreaLongPress(exclusions: menuExclusions,
                        enabled: !showCompanionSpace && !expandedComposer && !showHistory && !showConversations && !showProfile && !showAttachments && chatTool == nil && (roomDirectory == nil || workspacePage) && localPreviewURL == nil,
                        canBegin: { menuCenter == nil }) { point, phase in
                        switch phase {
                        case .began:
                            menuOrigin = point; menuMoved = false; menuHovered = nil; menuClosing = false
                            let margin: CGFloat = 164
                            withAnimation(nil) {
                                menuCenter = CGPoint(x: min(max(point.x, margin), max(margin, geometry.size.width-margin)),
                                                     y: min(max(point.y, margin), max(margin, geometry.size.height-margin)))
                            }
                        case .changed:
                            if let origin = menuOrigin, hypot(point.x-origin.x, point.y-origin.y) > 8 { menuMoved = true }
                            if menuMoved, let center = menuCenter { menuHovered = QuickMenuSelection.index(point: point, center: center, titles: menuTitles) }
                        case .ended:
                            if menuMoved {
                                let target = menuHovered.map { menuTitles[$0] }
                                dismissQuickMenu()
                                if let target { composing = false; choose(target) }
                            }
                        default: dismissQuickMenu()
                        }
                    }
                }
                .accessibilityAction(named: Text(AuthCopy.interface("Quick menu", language: language))) {
                    menuClosing = false
                    menuCenter = CGPoint(x: geometry.size.width/2, y: geometry.size.height/2)
                }
                .simultaneousGesture(DragGesture(minimumDistance: 35).onEnded { value in
                    guard !isWide, menuCenter == nil, !expandedComposer else { return }
                    guard abs(value.translation.width) > abs(value.translation.height) * 1.5 else { return }
                    if value.startLocation.x < 48 && value.translation.width > 50 { togglePanel(true) }
                })
                .modifier(HomeDrawerClosing(drawer: drawer, enabled: !isWide && showConversations, width: panelWidth) { closePanel() })
        }
        // The Mac page starts at the window's own buttons instead of below an empty title bar.
        .ignoresSafeArea(.container, edges: Duet.desk && wideLayout ? .top : [])
        .deskWindow().deskPlainScrollEdge()
        .onChange(of: serverSetup != nil, initial: true) { _, needed in if needed { openSettings(ServerSetupCopy.text("title", language)) } }
        .onChange(of: showProfile) { _, shown in if !shown, serverSetup != nil { onServerSetupClosed() } }
        .onChange(of: deskPlace) { old, new in deskTrail.moved(from: old, to: new) }
        .background(TerminalTheme.background.ignoresSafeArea())
        .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
        .modifier(AuthAppearance())
        .sheet(isPresented: $showGoalWorkbench) {
            if let model { GoalWorkbench(model: model, openCompanion: { showCompanionSpace = true }) }
        }
        .fullScreenCover(isPresented: $showCompanionSpace, onDismiss: { composing = false }) {
            companionSpace
                .preferredColorScheme(.dark)
                .sheet(isPresented: $showCompanionChat, onDismiss: { companionComposing = false }) {
                    companionChat
                        .presentationDetents([.medium, .large])
                        .presentationDragIndicator(.visible)
                        .presentationBackground(TerminalTheme.background)
                        .sheet(isPresented: $showAttachments) {
                            if let model { ComposerAttachments(model: model, thread: model.selectedRoom ?? model.ai["thread"].text) }
                        }
                        .filePreview($localPreviewURL)
                }
        }
        .sheet(isPresented: $expandedComposer, onDismiss: { expandedEditorFocused = false }) {
            expandedComposerView
                .presentationDetents([.large])
                .presentationCornerRadius(28)
                .presentationDragIndicator(.visible)
                .presentationBackground(TerminalTheme.background)
                .modifier(AuthAppearance())
                .onAppear { expandedEditorFocused = true }
        }
        .sheet(item: $roomReview) { review in
            VStack(alignment: .leading, spacing: 16) {
                Text(AuthCopy.interface("array.HomePreviewView.Review send", language: language)).font(.title2.bold())
                Label(review.recipient, systemImage: "person.2.fill").font(.headline)
                Text(review.room).font(.caption).foregroundStyle(.secondary)
                Divider()
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if let mention = review.mention { Text(mention).foregroundStyle(.secondary) }
                        Text(review.text).textSelection(.enabled)
                        ForEach(review.files) { Label($0.name, systemImage: "paperclip") }
                        if let audio = review.audio { Label(String(format: "voice.m4a · %.1f s", audio.duration), systemImage: "waveform") }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
                Button {
                    roomReview = nil
                    Task { await submit(review) }
                } label: { Text(text("Send")).frame(maxWidth: .infinity).padding(6) }
                    .buttonStyle(.borderedProminent).tint(TerminalTheme.button).foregroundStyle(TerminalTheme.buttonInk)
                Button(text("Cancel"), role: .cancel) { roomReview = nil }.frame(maxWidth: .infinity)
            }.padding(24).presentationDetents([.medium,.large])
        }
        .guduuDialog(text("Preview"), isPresented: $notice) {
            Button(text("Keep editing"), role: .cancel) {}
        } message: { Text(model == nil ? text("Home actions are not connected yet. Your draft stays on this device.") : text("This feature is not available in this build.")) }
    }

    @ViewBuilder private func primaryContent(safeInsets: EdgeInsets) -> some View {
        #if targetEnvironment(macCatalyst)
        HStack(spacing: 0) {
            mainContent(safeInsets: safeInsets)
                .environment(\.deskRoomInfo, Duet.desk && wideLayout ? DeskRoomInfo(shown: deskInfoColumn, toggle: deskInfoFits ? { deskInfo.toggle() } : nil) : nil)
            if deskInfoColumn, let model, let room = model.selectedRoom {
                HomeRoomDetails(model: model, id: room, embedded: true).id(room).frame(width: Duet.sidebarWidth)
                    .overlay(alignment: .leading) { Rectangle().fill(TerminalTheme.border).frame(width: 1) }
                    .accessibilityIdentifier("desk.info")
            }
            if deskAssistantColumn { deskAssistantPanel }
        }
        .overlay(alignment: .trailing) {
            if deskAssistantShown, !deskAssistantColumn { deskAssistantPanel.shadow(color: .black.opacity(0.18), radius: 18) }
        }
        #else
        mainContent(safeInsets: safeInsets)
        #endif
    }

    /// On the Mac the settings are a page in the window; elsewhere, and in a narrow window, a sheet.
    private var deskSettings: Bool { Duet.desk && wideLayout && showProfile }
    private var deskRoom: HomeRoom? { showsTab("Main chat") ? model?.currentRoom : nil }
    /// The room's people and files get a column of their own only while the messages keep a comfortable width.
    private var deskInfoFits: Bool { settingsViewport.width - (sidebarCollapsed ? 0 : Duet.sidebarWidth) >= 1020 }
    private var deskInfoColumn: Bool { Duet.desk && wideLayout && deskInfo && deskInfoFits && deskRoom != nil }
    /// The AI's own panel: a column while the chat keeps a comfortable width, otherwise over the chat.
    private var deskAssistantShown: Bool { deskAssistant && Duet.desk && wideLayout && model != nil && showsMainAIChat && !workspacePage && !deskSettings }
    private var deskAssistantColumn: Bool { deskAssistantShown && settingsViewport.width - (sidebarCollapsed ? 0 : Duet.sidebarWidth) >= DeskAssistantPanel.width + 620 }
    @ViewBuilder private var deskAssistantPanel: some View {
        if let model {
            DeskAssistantPanel(model: model, face: GuDuuCompanion(thinking: awaitingAI, working: model.sendingBatch || model.attachmentBusy,
                                                                  activity: companionActivity, stageWidth: 72, size: 128),
                               openCompanion: { showCompanionSpace = true }, close: { toggleAssistant() })
                .blocksQuickMenu().transition(.move(edge: .trailing))
        }
    }
    private func toggleAssistant() { withAnimation(.easeOut(duration: 0.2)) { deskAssistant.toggle() } }
    private func openSettings(_ page: String) {
        composing = false; settingsInitialPage = page; settingsInitialFeature = nil; showProfile = true
    }

    private func choose(_ tab: String) {
        if deskSettings { showProfile = false }
        roomDirectory = nil
        if let target = QuickMenuLayout.roomTarget(tab) {
            guard let model, target.scope == model.commandPreferenceKey,
                  let room = model.rooms[target.id], room.visible, !room.invited,
                  room.content("m.room.member", key: model.userID)["membership"].text == "join" else { notice = true; return }
            togglePanel(false)
            model.openRoom(target.id)
            return
        }
        if tab == "Channels" || tab == "Direct chats" { roomDirectory = tab == "Channels" ? "channels" : "direct"; togglePanel(false); return }
        if QuickMenuLayout.settingActions.contains(tab) { settingsInitialPage = tab; settingsInitialFeature = nil; showProfile = true; return }
        if tab == "Settings" { settingsInitialPage = "Settings"; settingsInitialFeature = nil; showProfile = true; return }
        if tab == "History" { showHistory = true; return }
        // Mac opens the terminal in its own window; iPhone and iPad show it as a page, like Feed.
        if tab == "CLI", TerminalWindowHub.usesSeparateWindow { togglePanel(false); showTerminal = true; return }
        guard let model else { if tab == "CLI" { togglePanel(false); previewCLI = true } else if tab == "Main chat" { togglePanel(false); previewCLI = false } else { notice = true }; return }
        togglePanel(false)
        if tab == "Main chat" { Task { await model.openAI() } }
        else { Task { await model.loadResource(tab, force: false) } }
    }

    /// The Main chat row opens the main conversation itself, wherever the chat was before.
    private func chooseMainChat() {
        guard let model else { choose("Main chat"); return }
        if deskSettings { showProfile = false }
        roomDirectory = nil
        togglePanel(false)
        Task { await model.openMainChat() }
    }

    private func startNewChat() {
        composing = false
        if deskSettings { showProfile = false }
        guard let model else { draft = ""; togglePanel(false); return }
        roomDirectory = nil
        togglePanel(false)
        Task { await model.openAI(new: true) }
    }

    private func hasConversation(_ model: HomeModel) -> Bool {
        // A new conversation opens empty at once instead of showing the previous one first.
        if model.startingNewChat && model.selectedRoom == nil { return false }
        return model.selectedRoom != nil || !model.turns.isEmpty || model.loading || model.aiError != nil ||
            !model.ai["can_send"].flag || model.error != nil || model.pending[model.destination] != nil
    }

    private var showingWorkspace: Bool {
        Dawn.desktop && roomDirectory == "workspaces" && model != nil
    }

    /// The workspace is a page in the main area, like Feed, wherever no list column sits beside it.
    private var workspacePage: Bool {
        roomDirectory == "workspaces" && model != nil && !deskSettings && (Duet.desk || !wideLayout || !horizontalLayout || sidebarCollapsed)
    }

    private func showsTab(_ tab: String) -> Bool {
        guard !workspacePage, !deskSettings else { return false }
        return model?.selectedTab == tab || (model == nil && tab == "CLI" && previewCLI)
    }

    private var terminalSelected: Bool { showsTab("CLI") || showTerminal || TerminalWindowHub.shared.windowOpen }

    /// The main AI chat fills the page, so its composer and options apply.
    private var showsMainAIChat: Bool { showsTab("Main chat") && model?.selectedRoom == nil }

    private var duetSelection: Int? {
        if duetMake { return 2 }
        if tabletDirectory != nil || (model == nil && previewCLI) { return nil }
        if model?.selectedTab == "Goals" { return 1 }
        return model == nil || model?.selectedTab == "Main chat" ? 0 : nil
    }

    private func duetTab(_ index: Int) {
        composing = false
        switch index {
        case 0: choose("Main chat")
        case 1: choose("Goals")
        default: duetMake = true
        }
    }

    private func prepareDuetDraft(_ prompt: String) {
        if let model {
            Task { @MainActor in
                if await model.prepareConversationIntent(prompt) {
                    roomDirectory = nil
                    duetMake = false
                    composing = true
                }
            }
        } else {
            draft = draft.isEmpty ? prompt : draft + "\n\n" + prompt
            duetMake = false
            composing = true
        }
    }

    private var duetCreate: some View {
        VStack(spacing: 18) {
            HStack {
                Text(Duet.labels(language)[2]).font(.title2.weight(.medium))
                Spacer()
                iconButton("xmark", label: "Close") { duetMake = false }
            }
            ScrollView {
                VStack(spacing: 16) {
                    DuetStarters(language: language, onPrompt: prepareDuetDraft)
                        .disabled(model?.busy == true || model?.sendingBatch == true || model?.attachmentBusy == true)
                    if model != nil {
                        ForEach(["Ideas", "Library"], id: \.self) { target in
                            Button { duetMake = false; choose(target) } label: {
                                HStack {
                                    Label(text(target), systemImage: target == "Ideas" ? "lightbulb" : "folder")
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                }.padding(18).dawnCard()
                            }.buttonStyle(.plain)
                        }
                    }
                }.padding(2)
            }
        }.padding(22).foregroundStyle(TerminalTheme.ink).background(TerminalTheme.background)
            .presentationDetents([.medium, .large])
    }

    private var duetWelcome: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(Date.now, format: .dateTime.weekday(.wide).hour().minute().locale(Locale(identifier: language)))
                    .font(.footnote).foregroundStyle(TerminalTheme.secondary)
                    .frame(maxWidth: .infinity).padding(.top, 24)
                Text(text("Where shall we start today?")).font(Duet.body)
                    .padding(14).background(TerminalTheme.selection, in: RoundedRectangle(cornerRadius: Duet.radius))
                DuetStarters(language: language, onPrompt: prepareDuetDraft)
            }.padding(18).frame(maxWidth: 560).frame(maxWidth: .infinity)
        }.scrollDismissesKeyboard(.interactively)
    }

    private var paperWelcome: Bool {
        guard Dawn.active, !workspacePage else { return false }
        guard let model else { return !previewCLI }
        return model.switchingThreadID == nil && model.selectedTab == "Main chat" && !hasConversation(model)
    }

    private var skeletonHistory: Bool {
        #if DEBUG
        if model == nil && ProcessInfo.processInfo.arguments.contains("--preview-skeleton") { return true }
        #endif
        guard let model else { return false }
        guard DuetSkeleton.enabled, !workspacePage, model.selectedTab == "Main chat", model.selectedRoom == nil else { return false }
        return DuetSkeleton.needsHistory(
            switching: model.switchingThreadID != nil, loading: model.loading,
            hasContent: !model.turns.isEmpty || model.pending[model.destination] != nil ||
                !model.ai["active_runs"].items.isEmpty,
            failed: model.aiError != nil || model.error != nil)
    }

    private func mainContent(safeInsets: EdgeInsets) -> some View {
        Group {
            if deskSettings {
                HomeSettingsView(model: model, onSignOut: onSignOut, signOutBusy: signOutBusy, initialPage: settingsInitialPage,
                                 initialFeature: settingsInitialFeature, onClose: { showProfile = false }, firstSetup: serverSetup)
                    .id(settingsInitialPage + "|" + (settingsInitialFeature ?? ""))
            } else if skeletonHistory {
                DuetSkeleton(layout: .history, label: text("Loading…"))
                    .frame(maxHeight: .infinity, alignment: .bottom).padding(.bottom, 24).clipped()
                    .accessibilityIdentifier("composer.loading")
            } else if workspacePage, let model {
                HomeRoomDirectory(model: model, direct: false, showsWorkspaces: true, embedded: true,
                    onOpen: { roomDirectory = nil }, workspaceSelection: $selectedWorkspace, page: true)
            } else if let model, let target = model.switchingThreadID {
                VStack(alignment: .leading, spacing: 18) {
                    Text(model.ai["threads"].items.first { $0["id"].text == target }?["title"].text ?? "GuDuu")
                        .font(.system(size: TerminalTypography.readingSize(15))).foregroundStyle(muted).lineLimit(1).truncationMode(.tail)
                    Spacer()
                }.padding(26).frame(maxWidth: .infinity, alignment: .leading)
            } else if model == nil && previewCLI {
                DesktopCLIWorkspaceView()
            } else if let model, model.selectedTab != "Main chat" {
                HomeAuxiliaryPane(model:model).id(model.selectedTab)
            } else if let model, hasConversation(model) {
                LiveConversationPane(model:model, inputExpanded: composing || voice.panel)
                    // Keep the viewport and reading state through acknowledgements
                    // and rotation; only a different conversation resets its identity.
                    .id(model.destination)
            } else if paperWelcome && Duet.active {
                duetWelcome.accessibilityIdentifier(wideLayout ? "home.welcome.tablet" : "home.welcome.phone")
            } else if paperWelcome {
                DawnWelcome(language: language, name: model?.aiName ?? "GuDuu",
                    menu: wideLayout ? nil : { togglePanel(true) },
                    options: model == nil ? nil : { composing = false; chatTool = "menu" },
                    onNew: {
                        if let model { Task { await model.openAI(new: true) } } else { draft = "" }
                        composing = false
                    }, onPrompt: { draft = $0; composing = true })
                .accessibilityIdentifier(wideLayout ? "home.welcome.tablet" : "home.welcome.phone")
            } else if wideLayout {
                tabletWelcome
            } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text("~ / main").font(.system(size: 11, design: .monospaced)).foregroundStyle(muted)
                        Spacer()
                        iconButton("square.and.pencil", label: "New conversation") { if let model { Task { await model.openAI(new:true) } } else { draft = "" }; composing = false }
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(">").foregroundStyle(TerminalTheme.highlight)
                        Text("hello").fontWeight(.semibold)
                        TerminalCursor(active: !composing).foregroundStyle(TerminalTheme.highlight)
                    }.font(.system(size: 38, design: .monospaced)).padding(.top, 8)
                    AuthText("Where shall we start today?")
                        .font(.system(size: 23, weight: .medium)).padding(.top, 18)
                    AuthComment {
                        AuthText("Bring an idea. We will find the next step together.")
                            .font(.system(size: TerminalTypography.readingSize(13))).foregroundStyle(muted).lineSpacing(4)
                    }.padding(.top, 18)
                    HStack {
                        Text("// start here")
                        Spacer()
                        Text("01—03")
                    }.font(.system(size: 10, design: .monospaced)).foregroundStyle(muted)
                        .padding(.top, 34).padding(.bottom, 8)
                    command("/think", title: "Explore an idea", prompt: "Help me explore an idea.")
                    Rectangle().fill(line).frame(height: 1)
                    command("/plan", title: "Make a plan", prompt: "Help me make a plan.")
                    Rectangle().fill(line).frame(height: 1)
                    command("/chat", title: "Just talk", prompt: "Let’s talk.")
                }.frame(maxWidth: 480).padding(.horizontal, 26).padding(.top, 22).padding(.bottom, 20)
                    .frame(maxWidth: .infinity)
            }.scrollClipDisabled().scrollDismissesKeyboard(.interactively)
            }
        }
        .frame(maxWidth: wideLayout && model?.selectedTab != "CLI" && !deskSplit && !deskSettings ? (Duet.active ? Duet.columnWidth : Dawn.desktop ? Dawn.column : 820) : .infinity)
        .frame(maxWidth: .infinity)
        .safeAreaInset(edge: .top, spacing: 0) {
            if !paperWelcome || Duet.active {
                header.blocksQuickMenu().background {
                    if deskSplit || deskSettings { TerminalTheme.background } else { featheredGlass(top: true, safeInset: safeInsets.top) }
                }.zIndex(20)
            }
        }
        .showsPageOptions(plain: Duet.desk && wideLayout) {
            if showsMainAIChat {
                iconButton("ellipsis", label: ChatToolsCopy.text("Chat options", language: language)) {
                    composing = false
                    if Duet.desk && wideLayout { toggleAssistant() } else { chatTool = "menu" }
                }.topBarControl()
            }
        } always: {
            if !deskSettings {
                iconButton("square.and.arrow.up", label: AuthCopy.interface("Invite friends", language: language)) {
                    composing = false; showInvite = true
                }.topBarControl().accessibilityIdentifier("home.invite")
            }
        }
        .sheet(isPresented: $showInvite) { InviteFriendsSheet(number: model?.number ?? InviteCampaign.previewNumber, api: model?.api) }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 0) {
            if (model == nil && !previewCLI) || showsTab("Main chat") {
                if let model, let roomID = model.selectedRoom, let room = model.currentRoom, !room.encrypted {
                    let activeQ = ChannelMentionFormat.activeQuery(in: draft)
                    if manualMentionPicker || activeQ != nil {
                        channelMentionPicker(model: model, roomID: roomID, query: activeQ?.query ?? "")
                            .blocksQuickMenu()
                            .padding(.horizontal, 18).padding(.bottom, 6)
                    }
                }
                HStack(alignment: .bottom, spacing: 10) {
                    VStack(spacing: 0) {
                        if let model, hasComposerExtras(model) { composerExtras(model) }
                        if let model, let roomID = model.selectedRoom, let chosen = model.selectedMentions[roomID] {
                            channelMentionChip(model: model, roomID: roomID, chosen: chosen)
                        }
                        composer.disabled(model?.switchingThreadID != nil || model?.startingNewChat == true)
                    }.modifier(PersonalComposerSurface(focused: composing))
                        .overlay(alignment: .topTrailing) {
                            if composerTextHeight > 52 { composerExpandHandle.offset(x: 18, y: -22) }
                        }
                        .overlay(alignment: .top) {
                            if !DuetSkeleton.enabled || model?.selectedRoom != nil { conversationLoading.offset(y: -30) }
                        }
                        .blocksQuickMenu()
                    if paperWelcome && !Duet.active {
                        companionPortrait(width: 72).frame(width: Dawn.dock, height: Dawn.dock)
                            .blocksQuickMenu()
                    }
                }
                    .padding(.horizontal, 18).padding(.bottom, deskNote ? 8 : Dawn.desktop ? 18 : 4)
                if deskNote {
                    Text(AuthCopy.interface("desk.AINote", language: language)).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary)
                        .padding(.bottom, 12)
                }
                if voice.panel {
                    VoiceComposerPanel(voice: voice, language: language, destination: model?.destination ?? "preview", audioAvailable: model?.canSendVoice == true, audioSupported: model?.voiceMessagesSupported == true)
                        .padding(.horizontal, 18).padding(.top, 8).blocksQuickMenu()
                }
            }
            if Duet.active && !(Duet.desk && wideLayout) && (!horizontalLayout || sidebarCollapsed) && !composing && !keyboardShown && !voice.panel {
                DuetNavigation(language: language, vertical: false, selected: duetSelection, activate: duetTab)
                    .frame(maxWidth: 336).padding(.horizontal, 32).padding(.top, 6).padding(.bottom, 6)
                    .blocksQuickMenu()
                    .transition(.opacity)
            }
            }.frame(maxWidth: wideLayout ? (Duet.active ? Duet.columnWidth : Dawn.desktop ? Dawn.column : 820) : .infinity).frame(maxWidth:.infinity)
            // The tab bar folds away with the keyboard instead of vanishing first, so the composer never drops.
            .animation(.easeOut(duration: 0.25), value: composing || keyboardShown)
            .padding(.top, deskBare ? 0 : 6).background {
                if deskBare { EmptyView() } else if voice.panel {
                    voicePanelBackdrop(safeInset: safeInsets.bottom)
                } else {
                    featheredGlass(top: false, safeInset: safeInsets.bottom)
                }
            }
        }
        .sheet(isPresented: $duetMake) { duetCreate }
        .onChange(of: model?.selectedTab) { _, _ in if workspacePage { roomDirectory = nil } }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in keyboardShown = true }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardShown = false }
        .sheet(item: $nativePermissionRequest) { request in
            PhonePermissionIntroduction()
                .onAppear { model?.acknowledgeNativePresentation(request) }
        }
        .onChange(of: model?.nativePresentation) { _, request in
            guard let request, let model, model.selectedRoom == nil,
                  request.context == model.nativeActionContext,
                  let feature = NativeCapabilityRegistry.feature(request.target) else { return }
            composing = false
            if let page = feature.page {
                settingsInitialPage = page; settingsInitialFeature = request.target; showProfile = true
            } else if let tab = feature.tab {
                roomDirectory = nil; togglePanel(false)
                model.selectedTab = tab
                model.acknowledgeNativePresentation(request)
                if tab != "Main chat" { Task { await model.loadResource(tab, force: false) } }
            } else {
                switch request.target {
                case "chat_history": showHistory = true
                case "attachments": showAttachments = true
                case "voice_transcription", "voice_messages":
                    if NativeVoicePermissions.needsRecovery(target: request.target) {
                        nativePermissionRequest = request
                        return // The sheet acknowledges only after it is actually presented.
                    }
                    voice.panel = true
                case "channels": roomDirectory = "channels"
                case "direct_messages": roomDirectory = "direct"
                case "workspaces": roomDirectory = "workspaces"
                case "friends": socialEntry = "hub"
                default: return
                }
                model.acknowledgeNativePresentation(request)
            }
        }
        .sheet(isPresented: Binding(get: { socialEntry != nil }, set: { if !$0 { socialEntry = nil } })) {
            if let model {
                if socialEntry == "hub" { HomeSocialHub(model: model, onOpen: { socialEntry = nil; togglePanel(false) }) }
                else { HomeSocialView(model: model, mode: socialEntry ?? "search", onOpen: { socialEntry = nil; togglePanel(false) }) }
            }
        }
        .sheet(isPresented:Binding(get:{ roomDirectory != nil && !wideLayout && !workspacePage },set:{ if !$0 { roomDirectory = nil } })) {
            if let model { HomeRoomDirectory(model:model, direct:roomDirectory == "direct") }
        }
        .sheet(isPresented: Binding(get: { chatTool != nil }, set: { if !$0 { chatTool = nil } })) {
            if let model { AIChatTools(model: model, initialPage: chatTool ?? "menu") }
        }
        .filePreview(Binding(get: { expandedComposer || showCompanionSpace ? nil : localPreviewURL }, set: { localPreviewURL = $0 }))
        .onDisappear { if localPreviewURL == nil, let previewDirectory { try? FileManager.default.removeItem(at: previewDirectory) } }
        .onChange(of: localPreviewURL) { _, value in if value == nil, let previewDirectory { try? FileManager.default.removeItem(at: previewDirectory); self.previewDirectory = nil } }
        .sheet(isPresented: Binding(get: { showAttachments && !expandedComposer && !showCompanionSpace }, set: { showAttachments = $0 })) {
            if let model { ComposerAttachments(model: model, thread: model.selectedRoom ?? model.ai["thread"].text) }
        }
        .modifier(TerminalWindowPresentation(isPresented: $showTerminal, model: model))
        .sheet(isPresented: $showHistory) {
            if let model { AIConversationHistory(model: model) }
        }
        .sheet(isPresented: $showMembership) {
            HomeSettingsView(model: model, onSignOut: onSignOut, signOutBusy: signOutBusy, initialPage: "Plan")
                .modifier(SettingsPagePresentation(viewport: settingsViewport))
        }
        .sheet(isPresented: Binding(get: { showProfile && !deskSettings }, set: { if !$0, !deskSettings { showProfile = false } })) {
            HomeSettingsView(model: model, onSignOut: onSignOut, signOutBusy: signOutBusy, initialPage: settingsInitialPage, initialFeature: settingsInitialFeature, firstSetup: serverSetup)
                .modifier(SettingsPagePresentation(viewport: settingsViewport))
                .presentationDetents([.large])
                .presentationCornerRadius(28)
                .presentationDragIndicator(.visible)
        }
    }

    /// Keep controls opaque; only the short edge above the composer fades into chat.
    private func voicePanelBackdrop(safeInset: CGFloat) -> some View {
        GeometryReader { proxy in
            VStack(spacing: 0) {
                LinearGradient(colors: [TerminalTheme.background.opacity(0), TerminalTheme.background],
                               startPoint: .top, endPoint: .bottom)
                    .frame(height: 24)
                TerminalTheme.background
                    .frame(height: proxy.size.height + safeInset)
            }
            .offset(y: -24)
        }.allowsHitTesting(false).accessibilityHidden(true)
    }

    private func featheredGlass(top: Bool, safeInset: CGFloat) -> some View { FeatheredGlass(top: top, safeInset: safeInset) }

    private var companionActivity: CompanionActivity {
        CompanionActivity(scope: model?.ai["thread"].text ?? "",
            pending: turnIDs("pending"), succeeded: turnIDs("succeeded"),
            failed: turnIDs("failed").union(turnIDs("uncertain")), asking: turnsAskingToConfirm,
            openGoals: goalIDs(completed: false), finishedGoals: goalIDs(completed: true),
            ideas: Set((model?.ideas ?? []).filter { $0.goal == nil }.map(\.id)))
    }

    private func turnIDs(_ status: String) -> Set<String> {
        Set((model?.turns ?? []).filter { $0["status"].text == status }.map(\.turnID))
    }

    /// Only the newest reply is parsed: older cards are history.
    private var turnsAskingToConfirm: Set<String> {
        guard let turn = model?.turns.last, turn["status"].text == "succeeded" else { return [] }
        let action = HarnessActionProposal.extract(from: turn["native_action_reply"].text.nonempty ?? turn["reply"].text).action
        return turn["email_draft"] != .null || (action != nil && action?.intent != "app.open") ? [turn.turnID] : []
    }

    private func goalIDs(completed: Bool) -> Set<UUID> {
        Set((model?.ideas ?? []).filter { $0.goal != nil && ($0.goal?.currentStatus == "completed") == completed }.map(\.id))
    }

    private func companionCopy(_ values: [String]) -> String {
        values[language == "en" ? 1 : language == "ja" ? 2 : language == "ko" ? 3 : 0]
    }

    private var companionConnectionColor: Color {
        connection?.phase == .connected ? TerminalTheme.success :
            connection?.phase == .offline ? .red : .gray
    }

    private func companionControl(_ symbol: String) -> some View {
        Image(systemName: symbol).font(.system(size: 19, weight: .regular))
            .frame(width: 44, height: 44)
            .background(.ultraThinMaterial, in: Circle())
            .overlay(Circle().strokeBorder(.white.opacity(0.18), lineWidth: 0.75))
    }

    private var companionSpace: some View {
        GeometryReader { geometry in
            ZStack {
                Color.clear
                LinearGradient(stops: [.init(color: .black.opacity(0.65), location: 0),
                    .init(color: .clear, location: 0.28), .init(color: .clear, location: 0.63),
                    .init(color: .black.opacity(0.86), location: 1)], startPoint: .top, endPoint: .bottom)
                    .ignoresSafeArea().allowsHitTesting(false)
                VStack {
                    HStack {
                        Button { showCompanionSpace = false } label: { companionControl("chevron.down") }
                            .accessibilityLabel(AuthCopy.interface("array.HomePreviewView.Minimize", language: language))
                            .accessibilityIdentifier("companion.minimize")
                        Spacer()
                        HStack(spacing: 8) {
                            Text(model?.aiName ?? "GuDuu").font(.system(size: TerminalTypography.readingSize(19), weight: .medium, design: .monospaced))
                            Circle().fill(companionConnectionColor).frame(width: 6, height: 6)
                                .accessibilityLabel(connection?.phase.rawValue ?? "unchecked")
                        }
                        Spacer()
                        GuDuuMenu {
                            Button(AuthCopy.interface("array.HomePreviewView.Text chat", language: language)) { showCompanionChat = true }
                            Button(AuthCopy.interface("array.HomePreviewView.Change character · coming soon", language: language)) {}.disabled(true)
                            Button(AuthCopy.interface("array.HomePreviewView.Close", language: language)) { showCompanionSpace = false }
                        } label: { companionControl("ellipsis") }
                        .accessibilityLabel(AuthCopy.interface("array.HomePreviewView.More", language: language))
                    }.padding(.top, 8)
                    Spacer()
                    Text(AuthCopy.interface("array.HomePreviewView.AI companion · Preview", language: language))
                        .font(.system(size: 11, design: .monospaced))
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(.ultraThinMaterial, in: Capsule())
                        .overlay(Capsule().strokeBorder(.white.opacity(0.18), lineWidth: 0.75))
                        .padding(.bottom, 18)
                    HStack(spacing: 8) {
                        Button {} label: { companionControl("mic") }.disabled(true).opacity(0.4)
                            .accessibilityLabel(AuthCopy.interface("array.HomePreviewView.Voice · unavailable", language: language))
                        Button {} label: { companionControl("video.slash") }.disabled(true).opacity(0.4)
                            .accessibilityLabel(AuthCopy.interface("array.HomePreviewView.Video · unavailable", language: language))
                        Button { showCompanionChat = true } label: {
                            HStack(spacing: 6) {
                                Text(AuthCopy.interface("array.HomePreviewView.Let's talk…", language: language))
                                    .font(.system(size: TerminalTypography.readingSize(13))).foregroundStyle(.white.opacity(0.65)).lineLimit(1)
                                Spacer(minLength: 0)
                                Image(systemName: "keyboard").font(.system(size: 18))
                            }.padding(.horizontal, 14).frame(height: 44)
                                .background(.ultraThinMaterial, in: Capsule())
                                .overlay(Capsule().strokeBorder(.white.opacity(0.18), lineWidth: 0.75))
                        }.accessibilityIdentifier("companion.chat")
                        Button { showCompanionChat = true } label: {
                            Image(systemName: "bubble.left").font(.system(size: 20))
                                .foregroundStyle(TerminalTheme.buttonInk).frame(width: 44, height: 44)
                                .background(TerminalTheme.button, in: Circle())
                        }.accessibilityLabel(AuthCopy.interface("array.HomePreviewView.Chat", language: language))
                    }.padding(.bottom, 12)
                }.padding(.horizontal, 18)
            }.frame(width: geometry.size.width, height: geometry.size.height)
                .background {
                Image("CompanionPortrait").resizable().scaledToFill()
                    .frame(width: geometry.size.width, height: geometry.size.height + geometry.safeAreaInsets.top + geometry.safeAreaInsets.bottom)
                    .clipped().ignoresSafeArea()
                    .accessibilityLabel(AuthCopy.interface("array.HomePreviewView.GuDuu digital companion", language: language))
                }
                .foregroundStyle(.white).buttonStyle(.plain)
        }
    }

    @ViewBuilder private var conversationLoading: some View {
        if let model, (model.loading && (model.currentRoom.map { $0.latestMessageTime() == nil } ?? model.turns.isEmpty)) || model.switchingThreadID != nil {
            TerminalActivity(command: "sync_history", label: text("Loading…"), showsCommand: false)
                .font(.caption).padding(.horizontal, 12).padding(.vertical, 4)
                .background(TerminalTheme.background.opacity(0.96), in: Capsule())
                .allowsHitTesting(false).accessibilityIdentifier("composer.loading")
        }
    }

    private var companionChat: some View {
        VStack(spacing: 0) {
            HStack {
                Text(model?.aiName ?? "GuDuu").font(.system(size: TerminalTypography.readingSize(16), weight: .semibold, design: .monospaced))
                Spacer()
                Button { companionComposing = false; showCompanionChat = false } label: {
                    Image(systemName: "chevron.down").frame(width: 44, height: 44)
                }.accessibilityLabel(AuthCopy.interface("array.HomePreviewView.Minimize chat", language: language))
            }.padding(.horizontal, 20).padding(.top, 8)
            if let model { LiveConversationPane(model: model) } else { Spacer() }
            VStack(spacing: 0) {
                if let model, hasComposerExtras(model) { composerExtras(model) }
                makeComposer(companion: true).disabled(model?.switchingThreadID != nil || model?.startingNewChat == true)
            }
            .modifier(PersonalComposerSurface(focused: companionComposing))
            .overlay(alignment: .top) { conversationLoading.offset(y: -30) }
            .padding(.horizontal, 18).padding(.vertical, 8)
            if voice.panel {
                VoiceComposerPanel(voice: voice, language: language, destination: model?.destination ?? "preview", audioAvailable: model?.canSendVoice == true, audioSupported: model?.voiceMessagesSupported == true)
                    .padding(.horizontal, 18)
            }
        }.background(TerminalTheme.background)
            .foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
    }

    private func companionPortrait(width: CGFloat) -> some View {
        GuDuuCompanion(thinking: awaitingAI,
            working: model?.sendingBatch == true || model?.attachmentBusy == true,
            activity: companionActivity,
            stageWidth: Dawn.active ? 72 : width,
            size: Dawn.active ? 60 : 72,
            onOpen: showsMainAIChat || (model == nil && !previewCLI) ? {
                composing = false
                dismissQuickMenu()
                showGoalWorkbench = true
            } : nil)
    }

    @ViewBuilder private var header: some View {
        if Duet.desk && wideLayout {
            deskHeader
        } else if Duet.active {
            ZStack {
                HStack(spacing: 6) {
                    if !wideLayout {
                        iconButton("line.3.horizontal", label: "Open conversations") { togglePanel(true) }.dawnCircle()
                    } else if sidebarCollapsed { sidebarToggle.dawnCircle() }
                    Spacer()
                }.padding(.horizontal, 16)
                companionPortrait(width: 72).frame(width: 72, height: 72)
            }.frame(height: 82)
        } else if Dawn.desktop && wideLayout, showsMainAIChat, let model {
            let current = model.switchingThreadID ?? model.ai["thread"].text
            let title = model.recentAIThreads.first { $0["id"].text == current }?["title"].text.nonempty
            HStack(spacing: 16) {
                companionPortrait(width: 72).frame(width: 72, height: 72)
                DawnChapterHeading(subtitle: model.aiName, title: title ?? text("Main chat"))
                iconButton("ellipsis", label: ChatToolsCopy.text("Chat options", language: language)) {
                    composing = false; chatTool = "menu"
                }.dawnCircle()
            }.padding(.horizontal, Dawn.readingMargin).padding(.vertical, 12)
                .background { DawnHaze().opacity(0.48).clipped() }
                .overlay(alignment: .bottom) { Divider() }
        } else { legacyHeader }
    }

    @ViewBuilder private var deskHeader: some View {
        Group { if showsMainAIChat && !workspacePage && !deskSettings { deskChatHeader } else { deskPageHeader } }
            .background(alignment: .top) { DeskDragArea().frame(height: Duet.barHeight) }
    }

    /// Mac, a chat with the AI: the face floats in the middle above the messages, with the chat's name under it.
    private var deskChatHeader: some View {
        VStack(spacing: -4) {
            if !deskAssistantColumn { deskFace(size: 60) }
            Button { composing = false; showHistory = true } label: {
                HStack(spacing: 6) {
                    Text(deskTitle).font(.system(size: 15, weight: .semibold)).lineLimit(1)
                    Image(systemName: "chevron.down").font(.system(size: 10, weight: .semibold)).foregroundStyle(muted)
                }.padding(.horizontal, 14).frame(height: 32)
                    .background(TerminalTheme.composer, in: Capsule())
                    .overlay { Capsule().strokeBorder(TerminalTheme.border, lineWidth: 1) }
                    .contentShape(Capsule())
            }.buttonStyle(.plain).disabled(model == nil).accessibilityIdentifier("desk.title").frame(maxWidth: 340)
        }.frame(maxWidth: .infinity).padding(.top, deskAssistantColumn ? 0 : 4).padding(.bottom, deskAssistantColumn ? 0 : 6)
            .frame(height: deskAssistantColumn ? Duet.barHeight : nil)
            .overlay(alignment: .topLeading) {
                if sidebarCollapsed { deskControls.padding(.leading, Duet.windowButtons).frame(height: Duet.barHeight) }
            }
    }

    private func deskFace(size: CGFloat) -> some View {
        GuDuuCompanion(thinking: awaitingAI, working: model?.sendingBatch == true || model?.attachmentBusy == true,
                       activity: companionActivity, stageWidth: 72, size: size,
                       onOpen: showsMainAIChat || (model == nil && !previewCLI) ? {
                           composing = false; dismissQuickMenu()
                           if model != nil { toggleAssistant() }
                       } : nil)
    }

    /// Mac pages: the face and the page's name sit at the left, level with the window's own buttons.
    private var deskPageHeader: some View {
        HStack(spacing: 12) {
            if sidebarCollapsed { deskControls.padding(.leading, Duet.windowButtons - 22).padding(.trailing, 10) }
            if let room = deskRoom, let model {
                if room.direct { HomePeerAvatar(model: model, room: room, size: 40).frame(width: 44, height: 44) }
                else { Image(systemName: "number").font(.system(size: 21, weight: .medium)).foregroundStyle(TerminalTheme.highlight).frame(width: 44, height: 44).accessibilityHidden(true) }
            } else if deskSettings {
                Image(systemName: "gearshape").font(.system(size: 21)).foregroundStyle(TerminalTheme.highlight).frame(width: 44, height: 44).accessibilityHidden(true)
            } else {
                deskFace(size: 44).frame(width: 44, height: 44)
            }
            Text(deskTitle).font(Duet.barTitle).lineLimit(1).accessibilityAddTraits(.isHeader).accessibilityIdentifier("desk.title")
            Spacer(minLength: deskRoom == nil ? 120 : 190)
        }.padding(.horizontal, 22).frame(height: Duet.barHeight)
    }

    private var deskTitle: String {
        if deskSettings { return text("Settings") }
        if workspacePage { return AuthCopy.text("dictionary.HomePreviewView.1", language: AuthCopy.languages.contains(language) ? language : "en") }
        guard let model else { return text(previewCLI ? "CLI" : "Main chat") }
        if model.selectedTab == "Goals" { return Duet.labels(language)[1] }
        if model.selectedTab == "Schedules" { return AuthCopy.interface("ui.HomePreviewView.conditional.2", language: language) }
        guard model.selectedTab == "Main chat" else { return text(model.selectedTab) }
        if let room = model.currentRoom { return room.title(me: model.userID) }
        guard !model.showingMainChat else { return text("Main chat") }
        return model.startingNewChat ? text("New conversation") : model.chatTitle.nonempty ?? "GuDuu"
    }

    /// Mac pages without the chat composer: nothing sits at the bottom, so no shade may cover the page's own controls.
    private var deskNote: Bool { Duet.desk && wideLayout && (showsMainAIChat || model == nil) && !voice.panel }
    private var deskBare: Bool { Duet.desk && wideLayout && model != nil && !showsTab("Main chat") }
    /// Goals and Ideas show their list and the chosen item side by side, so they use the whole width.
    private var deskSplit: Bool {
        Duet.desk && !workspacePage && !deskSettings && ["Goals", "Ideas"].contains(model?.selectedTab ?? "")
    }

    private var legacyHeader: some View {
        GeometryReader { geometry in
            ZStack {
                companionPortrait(width: geometry.size.width)
                    .zIndex(2)
                HStack(spacing: 0) {
                    if !wideLayout { iconButton("line.3.horizontal", label: "Open conversations") { togglePanel(true) }.dawnCircle() }
                    Spacer()
                    if showsMainAIChat {
                        iconButton("ellipsis", label: ChatToolsCopy.text("Chat options", language: language)) { composing = false; chatTool = "menu" }.dawnCircle()
                    }
                }.padding(.horizontal, 14).zIndex(1)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }.frame(height: 76).padding(.top, 2).padding(.bottom, 8)
    }

    private func command(_ command: String, title: String, prompt: String) -> some View {
        Button { draft = text(prompt); composing = true } label: {
            HStack(spacing: 16) {
                Text(command).font(.system(size: TerminalTypography.readingSize(13), design: .monospaced))
                    .foregroundStyle(TerminalTheme.accent).frame(width: 65, alignment: .leading)
                Text(text(title)).font(.system(size: TerminalTypography.readingSize(14)))
                Spacer(minLength: 4)
                Image(systemName: "arrow.up.left").font(.system(size: 12)).foregroundStyle(muted)
            }.frame(minHeight: 55).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private var awaitingAI: Bool {
        guard let model, model.selectedRoom == nil else { return false }
        return !model.ai["active_runs"].items.isEmpty || model.turns.contains { $0["status"].text == "pending" } ||
            (model.busy && model.pending[model.destination] != nil)
    }
    private var sendEnabled: Bool {
        (voice.panel && voice.phase == .review && voice.mode != .text
            ? (model?.canSendVoice == true && voice.hasAudio && voice.destination == model?.destination
                && (voice.mode == .audio || !draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty))
            : (model?.canSend ?? !draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty))
            && connection?.phase != .offline && !awaitingAI && !voice.active
    }
    private func hasComposerExtras(_ model: HomeModel) -> Bool {
        if !model.composerFiles.isEmpty || !model.composerUploads.isEmpty || model.attachmentBusy || model.attachmentError != nil { return true }
        guard let suggestion = model.replySuggestion else { return false }
        return draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && dismissedSuggestion != model.ai["thread"].text + suggestion
    }

    private func composerExtras(_ model: HomeModel) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            if !model.composerFiles.isEmpty || !model.composerUploads.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(model.composerFiles) { file in
                            VStack(alignment: .leading, spacing: 6) {
                                Button { previewLocal(file) } label: {
                                    AttachmentThumbnail(file: file).frame(width: compactAttachments ? 56 : 104, height: compactAttachments ? 44 : 72).clipShape(RoundedRectangle(cornerRadius: 10))
                                }.accessibilityLabel(AttachmentCopy.text("Preview", language: language))
                                if !compactAttachments { Text(file.name).font(.system(size: 12)).foregroundStyle(muted).lineLimit(1).truncationMode(.middle).frame(width: 104, alignment: .leading) }
                            }.padding(6).background(TerminalTheme.selection.opacity(0.72), in: RoundedRectangle(cornerRadius: 14))
                                .overlay(alignment: .topTrailing) {
                                    Button { Task { await model.discardStagedFile(file.id) } } label: {
                                        Image(systemName: "xmark").font(.system(size: 10, weight: .semibold)).frame(width: 28, height: 28)
                                            .background(TerminalTheme.panel, in: Circle())
                                    }.accessibilityLabel(AttachmentCopy.text("Remove", language: language)).disabled(model.busy || model.pending[model.destination] != nil || (model.selectedRoom == nil && model.chatRunning))
                                }
                        }
                        ForEach(model.composerUploads, id: \.attachmentID) { item in
                            HStack(spacing: 8) {
                                Button { showAttachments = true } label: {
                                    Label(compactAttachments ? (item["name"].text as NSString).pathExtension.uppercased() : item["name"].text, systemImage: item["kind"].text == "image" ? "photo" : "doc.text").lineLimit(1).frame(maxWidth: compactAttachments ? 60 : 165)
                                }
                                Button { Task { await model.removeAttachment(item["id"].text) } } label: { Image(systemName: "xmark").frame(width: 32, height: 32) }
                                    .accessibilityLabel(AttachmentCopy.text("Remove", language: language)).disabled(model.attachmentBusy || model.chatRunning)
                            }.font(.footnote).padding(.leading, 12)
                                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 14))
                                .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(line))
                        }
                    }
                }
            }
            if model.attachmentBusy { TerminalActivity(command: "sync_attachment", label: text("Loading…")) }
            if let error = model.attachmentError { GuDuuNotice(AttachmentCopy.text(error, language: language)) }
            if let suggestion = model.replySuggestion, draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
               dismissedSuggestion != model.ai["thread"].text + suggestion {
                HStack(alignment: .center, spacing: 4) {
                    Button { model.useSuggestion(suggestion); composing = true } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Label(AttachmentCopy.text("Suggested reply", language: language), systemImage: "arrowshape.turn.up.left")
                                .font(.footnote).foregroundStyle(muted)
                            Text(suggestion).font(.system(size: TerminalTypography.readingSize(15))).lineLimit(2).multilineTextAlignment(.leading)
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 14).padding(.vertical, 10)
                    }
                    Button { dismissedSuggestion = model.ai["thread"].text + suggestion } label: { TerminalControlIcon(symbol: "xmark") }
                        .accessibilityLabel(AttachmentCopy.text("Dismiss suggestion", language: language))
                }.background(TerminalTheme.selection.opacity(0.72), in: RoundedRectangle(cornerRadius: 14))
            }
        }.padding(.horizontal, 10).padding(.top, model.composerFiles.isEmpty && model.composerUploads.isEmpty ? 0 : 10).padding(.bottom, 6)
    }

    private func previewLocal(_ file: ComposerFile) {
        do {
            if let previewDirectory { try? FileManager.default.removeItem(at: previewDirectory) }
            let directory = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-composer-preview-" + UUID().uuidString)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            previewDirectory = directory
            let url = directory.appendingPathComponent((file.name as NSString).lastPathComponent)
            try file.data.write(to: url, options: [.atomic, .completeFileProtection]); localPreviewURL = url
        } catch { model?.attachmentError = "ATTACHMENT_INVALID" }
    }

    private func composerLabel(expanded: Bool) -> String {
        return expanded ? AuthCopy.text("ui.HomePreviewView.1.yes", language: AuthCopy.languages.contains(language) ? language : "zh-Hant") : AuthCopy.text("ui.HomePreviewView.1.no", language: AuthCopy.languages.contains(language) ? language : "zh-Hant")
    }

    private var composerExpandHandle: some View {
        Button { composing = false; expandedComposer = true } label: {
            Path { path in
                path.addArc(center: CGPoint(x: 12, y: 32), radius: 19,
                            startAngle: .degrees(-78), endAngle: .degrees(-12), clockwise: false)
            }
            .stroke(TerminalTheme.button, style: StrokeStyle(lineWidth: 4, lineCap: .round))
            .frame(width: 44, height: 44)
            .phaseAnimator(reduceMotion ? [false] : [false, true]) { content, lifted in
                content.offset(y: lifted ? -3 : 0).opacity(lifted ? 1 : 0.72)
            } animation: { _ in .easeInOut(duration: 1.2) }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(composerLabel(expanded: false))
        .accessibilityIdentifier("composer.expand")
        .simultaneousGesture(DragGesture(minimumDistance: 8).onChanged { value in
            guard model?.switchingThreadID == nil,
                  value.translation.height < -24,
                  abs(value.translation.height) > abs(value.translation.width) else { return }
            composing = false
            expandedComposer = true
        })
        .disabled(model?.switchingThreadID != nil || model?.startingNewChat == true)
    }

    private var expandedComposerView: some View {
        VStack(spacing: 12) {
            HStack {
                Button { expandedEditorFocused = false; expandedComposer = false } label: {
                    Image(systemName: "chevron.down").frame(width: 36, height: 36).background(TerminalTheme.ink.opacity(0.05), in: Circle())
                }.accessibilityLabel(composerLabel(expanded: true)).accessibilityIdentifier("composer.collapse")
                Spacer()
            }
            TextEditor(text: Binding(get: { draft }, set: { draft = $0 }))
                .font(.system(size: TerminalTypography.readingSize(Duet.active ? 17 : 16))).lineSpacing(3).scrollContentBackground(.hidden)
                .focused($expandedEditorFocused)
                .accessibilityLabel(text("Message GuDuu…"))
                .accessibilityIdentifier("composer.expandedDraft")
                .overlay(alignment: .topLeading) {
                    if draft.isEmpty { Text(text("Message GuDuu…")).foregroundStyle(muted).padding(.top, 8).padding(.leading, 5).allowsHitTesting(false) }
                }
        }.padding(.horizontal, 20).padding(.vertical, 12)
            .background(TerminalTheme.background.ignoresSafeArea())
            .blocksQuickMenu()
    }


    private func channelMentionChip(model: HomeModel, roomID: String, chosen: ChannelMentionCandidate) -> some View {
        VStack(alignment: .leading, spacing: 5) {
        HStack(spacing: 6) {
            HStack(spacing: 5) {
                Image(systemName: chosen.isAI ? "sparkles" : "at")
                    .font(.system(size: 11, weight: .semibold))
                Text("@" + chosen.displayName)
                    .font(.system(size: 12.5, weight: .semibold))
                if chosen.isAI {
                    Text("AI").font(.system(size: 9.5, weight: .semibold, design: .monospaced))
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background(TerminalTheme.accent.opacity(0.16), in: Capsule())
                }
                Button {
                    model.selectedMentions.removeValue(forKey: roomID)
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 10, weight: .bold))
                        .frame(width: 20, height: 20)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(text("Remove mention"))
            }
            .foregroundStyle(TerminalTheme.accent)
            .padding(.leading, 10).padding(.trailing, 6).padding(.vertical, 5)
            .background(TerminalTheme.accent.opacity(0.12), in: Capsule())
            .overlay(Capsule().strokeBorder(TerminalTheme.accent.opacity(0.32), lineWidth: 0.75))
            Spacer()
        }
        if chosen.isAI, model.rooms[roomID]?.direct == true {
            Text(AuthCopy.text("Reads the latest 20 messages here. Uses your AI credits.", language: language))
                .font(.caption2).foregroundStyle(muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("composer.mention.notice")
        }
        }
        .padding(.horizontal, 12).padding(.top, 10).padding(.bottom, 2)
        .accessibilityIdentifier("composer.mention.chip")
    }

    private func channelMentionPicker(model: HomeModel, roomID: String, query: String) -> some View {
        let candidates = model.mentionCandidates(for: roomID, query: query)
        return VStack(alignment: .leading, spacing: 0) {
            HStack {
                Label(AuthCopy.text("Mention someone", language: language), systemImage: "at").font(.footnote).foregroundStyle(muted)
                Spacer()
                if manualMentionPicker {
                    Button { manualMentionPicker = false } label: {
                        Image(systemName: "xmark").font(.system(size: 11, weight: .semibold)).foregroundStyle(muted).frame(width: 28, height: 28)
                    }.buttonStyle(.plain)
                }
            }.padding(.horizontal, 14).padding(.top, 8).padding(.bottom, 4)

            if candidates.isEmpty {
                Text(AuthCopy.text(model.rooms[roomID]?.direct == true ? "The AI avatars have not joined this chat yet" : "No matching AI or members in this channel", language: language))
                    .font(.system(size: 12.5)).foregroundStyle(muted)
                    .padding(.horizontal, 14).padding(.vertical, 12)
            } else {
                ForEach(Array(candidates.prefix(5).enumerated()), id: \.element.id) { idx, item in
                    Button {
                        model.selectMention(item, in: roomID)
                        manualMentionPicker = false
                        composing = true
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: item.isAI ? "sparkles" : "person.crop.circle")
                                .font(.system(size: 15, weight: .medium))
                                .foregroundStyle(item.isAI ? TerminalTheme.highlight : muted)
                                .frame(width: 22)
                            Text("@" + item.displayName)
                                .font(.system(size: TerminalTypography.readingSize(14), weight: item.isOwnAI ? .semibold : .regular))
                                .foregroundStyle(TerminalTheme.ink)
                                .lineLimit(1)
                            if item.isAI {
                                Text(item.isOwnAI ? (AuthCopy.text("MY AI", language: language)) : "AI")
                                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                                    .foregroundStyle(TerminalTheme.ink)
                                    .padding(.horizontal, 6).padding(.vertical, 2)
                                    .background(TerminalTheme.highlight.opacity(0.2), in: Capsule())
                            }
                            Spacer()
                        }
                        .padding(.horizontal, 14).frame(minHeight: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("mention.option.\(item.userID)")
                    if idx < min(candidates.count, 5) - 1 {
                        Rectangle().fill(line).frame(height: 0.5).padding(.leading, 46)
                    }
                }
            }
        }
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(line, lineWidth: 0.75))
        .onChange(of: model.destination) { _, _ in manualMentionPicker = false }
    }

    private var composer: some View { makeComposer() }
    private var supportsCommands: Bool {
        model?.currentRoom?.direct != true && model?.currentRoom?.encrypted != true
    }

    private func makeComposer(companion: Bool = false) -> some View {
        VStack(spacing: 4) {
            if supportsCommands {
                NativeSlashCommandBar(draft: showCommands ? "/" : draft, language: language,
                                      context: model?.currentRoom == nil ? .mainAI : model?.currentRoom?.direct == true ? .direct : .channel,
                                      skills: model?.ai["skills"].items ?? [], commands: model?.ai["commands"].items ?? [], accountKey: model?.commandPreferenceKey ?? "preview") { item in
                    draft = NativeSlashCommandItem.applying(item, to: draft)
                    showCommands = false
                    if companion { companionComposing = true } else { composing = true }
                }
            }
            PersonalComposerRow {
                iconButton("plus", label: "Add attachment") { composing = false; showAttachments = true }
                    .disabled(model?.canAttach != true)
                if supportsCommands, model?.currentRoom != nil {
                Button {
                    showCommands.toggle()
                    manualMentionPicker = false
                } label: {
                    ZStack {
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(showCommands ? TerminalTheme.accent.opacity(0.08) : .clear)
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .strokeBorder(showCommands ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.35), lineWidth: 1)
                        Path { path in
                            path.move(to: CGPoint(x: 15.5, y: 6.5))
                            path.addLine(to: CGPoint(x: 10.5, y: 19.5))
                        }
                        .stroke(showCommands ? TerminalTheme.accent : TerminalTheme.ink.opacity(0.8),
                                style: StrokeStyle(lineWidth: 1.7, lineCap: .round))
                    }
                        .frame(width: 26, height: 26)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }.buttonStyle(.plain)
                    .disabled(model?.currentRoom?.encrypted == true)
                    .accessibilityLabel(text("Commands"))
                    .accessibilityIdentifier("composer.commands.toggle")
                }
                PersonalComposerField(placeholder: model?.currentRoom == nil ? text("Message GuDuu…") : SocialCopy.text("Write a message…",language:language), text: Binding(get: { draft }, set: { draft = $0 }), focused: companion ? $companionComposing : $composing)
                    .onGeometryChange(for: CGFloat.self) { max(0, $0.size.height - 24) } action: { composerTextHeight = $0 }
                    .accessibilityIdentifier("home.draft")
                    .task(id: ChannelMentionFormat.activeQuery(in: draft) != nil) {
                        if ChannelMentionFormat.activeQuery(in: draft) != nil,
                           let model, let room = model.currentRoom, !room.encrypted {
                            await model.loadChannelDirectory(room.id)
                        }
                    }
                    // Hold-to-talk only while the field is not being edited: a long press in an edited
                    // field selects or pastes text and must never take focus away for the microphone.
                    .background(VoiceHoldSurface(enabled: model != nil && !awaitingAI && !voice.panel && model?.currentRoom?.encrypted != true
                                                 && !(companion ? companionComposing : composing) && draft.isEmpty) { delta, state in
                        switch state {
                        case .began:
                            composing = false; companionComposing = false
                            quickVoice.onQuickSend = { value, destination in
                                if sendVoiceText(value, destination: destination) { quickVoice.cancel() }
                                else { restoreQuickText(value, destination: destination) }
                            }
                            quickVoice.onQuickEdit = { value, destination in restoreQuickText(value, destination: destination) }
                            quickVoice.begin(language: language, destination: model?.destination ?? "preview", quick: true)
                        case .changed: quickVoice.releaseAction = VoiceInputModel.releaseAction(x: delta.width, y: delta.height)
                        case .ended: quickVoice.release()
                        case .cancelled, .failed: quickVoice.interrupt()
                        default: break
                        }
                    })
                let voicePrimary = Duet.active && draft.isEmpty && !sendEnabled && !awaitingAI && !voice.panel
                Button {
                    composing = false; companionComposing = false
                    quickVoice.cancel(); quickVoice.quickNotice = nil
                    voice.panel.toggle()
                    if !voice.panel { voice.cancel() }
                } label: {
                    if voicePrimary {
                        PersonalComposerAction(symbol: "waveform", enabled: true)
                    } else {
                        Image(systemName: voice.panel ? "keyboard" : "mic").font(.system(size: 17)).frame(width: 44, height: 44)
                    }
                }.buttonStyle(.plain).disabled(model == nil || awaitingAI || model?.currentRoom?.encrypted == true)
                    .accessibilityLabel(voiceCopy("title", language)).accessibilityIdentifier("composer.voice")


                if !voicePrimary {
                Button {
                    if awaitingAI, let model { Task { await model.stopReply() } }
                    else if sendEnabled {
                        if voice.panel && voice.phase == .review && voice.mode != .text, let model, let url = voice.audioURL {
                            let target = voice.destination
                            let text = voice.mode == .audio ? "" : draft
                            do {
                                let audio = VoiceMessageDraft(data:try Data(contentsOf:url),duration:voice.duration)
                                if target == model.destination { reviewRoom(model, text: text, audio: audio) }
                            } catch { model.error = AuthCopy.interface("Could not read the recording. Record it again.", language: language) }
                        } else {
                            showPreviewNotice()
                            if voice.panel && voice.phase == .review { voice.cancel(); voice.panel = false }
                        }
                    }
                } label: {
                    PersonalComposerAction(symbol: awaitingAI ? "stop.fill" : "arrow.up", enabled: awaitingAI || sendEnabled)
                }.buttonStyle(.plain)
                    .accessibilityLabel(text(awaitingAI ? "Stop" : "Send"))
                    .accessibilityIdentifier("home.send")
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(awaitingAI ? (model?.stopping == true || connection?.phase == .offline) : !sendEnabled)
                }
            }
            if let error = model?.error {
                GuDuuNotice(text: HomeCopy.text(error, language: language),
                            symbol: error == HomeModel.checkingDelivery ? "clock" : "exclamationmark.circle") { EmptyView() }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 12).padding(.bottom, 6)
                    .accessibilityIdentifier("home.composer.error")
            }
            if let issue = quickVoice.quickNotice {
                HStack(alignment: .top) {
                    GuDuuNotice(voiceCopy(issue, language))
                    Spacer(minLength: 4)
                    Button { quickVoice.quickNotice = nil } label: { TerminalControlIcon(symbol: "xmark") }
                        .accessibilityLabel(voiceCopy("close", language))
                }.padding(.horizontal, 12).accessibilityIdentifier("voice.quick.notice")
            }

        }
    }

    private func restoreQuickText(_ value: String, destination: String) {
        guard model?.destination == destination else { return }
        draft = VoiceInputModel.append(value, to: draft)
        composing = true
    }

    private func sendVoiceText(_ value: String, destination: String) -> Bool {
        guard let model, model.destination == destination, !awaitingAI,
              connection?.phase != .offline, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
        // The release is the explicit send action; use the existing outbox and deduplication path.
        let previous = draft
        draft = VoiceInputModel.append(value, to: previous)
        guard model.canSend else { draft = previous; return false }
        showPreviewNotice()
        return true
    }

    private func dismissQuickMenu() {
        guard !menuClosing else { return }
        menuClosing = true
        Task { @MainActor in
            if !reduceMotion { try? await Task.sleep(for: .milliseconds(145)) }
            menuCenter = nil; menuHovered = nil; menuClosing = false
        }
    }

    @AppStorage("guduu.sidebar.channelLimit") private var channelLimit = 5
    @AppStorage("guduu.sidebar.directLimit") private var directLimit = 5
    @AppStorage("guduu.sidebar.pinnedRooms") private var pinnedRooms = ""
    private func roomPinned(_ room: HomeRoom, model: HomeModel) -> Bool {
        pinnedRooms.components(separatedBy: "\n").contains(model.commandPreferenceKey + "|" + room.id)
    }
    private func togglePin(_ room: HomeRoom, model: HomeModel) {
        let key = model.commandPreferenceKey + "|" + room.id
        var keys = pinnedRooms.components(separatedBy: "\n").filter { !$0.isEmpty }
        if keys.contains(key) { keys.removeAll { $0 == key } } else { keys.append(key) }
        pinnedRooms = keys.joined(separator: "\n")
    }

    private var tabletWelcome: some View {
        PersonalAIWelcome(language: language, composing: composing, onNew: {
            if let model { Task { await model.openAI(new: true) } } else { draft = "" }
            composing = false
        }, onPrompt: { draft = $0; composing = true })
    }

    private var sidebarSearch: some View {
        PersonalConversationSearch(
            placeholder: AuthCopy.text(tabletDirectory == "direct" ? "Search direct chats" : tabletDirectory != nil ? "Search channels" : "Search conversations", language: language),
            search: $search, clearLabel: text("Clear search"))
    }

    private var tabletDirectory: String? {
        if let roomDirectory { return roomDirectory }
        guard model?.selectedTab == "Main chat", let room = model?.currentRoom else { return nil }
        return room.direct ? "direct" : "workspaces"
    }

    private var sidebarToggle: some View {
        let label: String = {
            return sidebarCollapsed ? AuthCopy.text("ui.HomePreviewView.2.yes", language: AuthCopy.languages.contains(language) ? language : "zh-Hant") : AuthCopy.text("ui.HomePreviewView.2.no", language: AuthCopy.languages.contains(language) ? language : "zh-Hant")
        }()
        return Button {
            sidebarCollapsed.toggle()
        } label: {
            Image(systemName: sidebarCollapsed ? "chevron.right" : "chevron.left")
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(muted)
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
        .accessibilityIdentifier("home.sidebar.toggle")
        .guduuHelp(label)
    }

    /// Landscape uses separate app navigation, conversation discovery and chat surfaces.
    private var tabletNavigation: some View {
        VStack(spacing: 0) {
            ServiceConnectionBar(compact: true, logoSignal: true)
                .frame(height: 76).accessibilityIdentifier("home.logo.connection")
            ScrollView {
                VStack(spacing: 10) {
                    if !Duet.active || sidebarCollapsed {
                        navigationIcon("Main chat",icon:"bubble.left",selected:tabletDirectory == nil && (model == nil ? !previewCLI : model?.selectedTab == "Main chat")) { choose("Main chat") }
                    }
                    navigationIcon(AuthCopy.text("Workspace", language: language),icon:"rectangle.3.group",selected:tabletDirectory == "workspaces",badge:model?.navigationBadge(direct:false) ?? .none) { composing = false; roomDirectory = "workspaces" }
                    navigationIcon("Direct chats",icon:"bubble.left.and.bubble.right",selected:tabletDirectory == "direct",badge:model?.navigationBadge(direct:true) ?? .none) { composing = false; roomDirectory = "direct" }
                    Rectangle().fill(line).frame(height:1).padding(.vertical, 8)
                    navigationIcon("Feed",icon:"rectangle.on.rectangle",selected:showsTab("Feed"),available:model != nil) { choose("Feed") }
                    navigationIcon("Ideas",icon:"lightbulb",selected:showsTab("Ideas"),available:model != nil) { choose("Ideas") }
                    if !Duet.active || sidebarCollapsed {
                        navigationIcon("Goals",icon:"checkmark.square",selected:showsTab("Goals"),available:model != nil) { choose("Goals") }
                    }
                    navigationIcon(AuthCopy.interface("ui.HomePreviewView.conditional.1", language: language),icon:"clock",selected:showsTab("Schedules"),available:model != nil) { choose("Schedules") }
                    navigationIcon("Library",icon:"square.grid.2x2",selected:showsTab("Library"),available:model != nil) { choose("Library") }
                    navigationIcon("CLI",icon:"apple.terminal",selected: terminalSelected) { choose("CLI") }
                }.padding(.horizontal, sidebarCollapsed ? 4 : 12).padding(.vertical, 16)
            }
            if ServerChoice.shared.server == nil {
                MembershipRailButton(model: model, language: language) {
                    composing = false; showMembership = true
                }.padding(.bottom, 10)
            }
            navigationIcon("Settings", icon: "gearshape") {
                composing = false; settingsInitialPage = "Settings"; settingsInitialFeature = nil; showProfile = true
            }.padding(.bottom, 12)
        }.frame(maxWidth: .infinity)
            .background(TerminalTheme.rail)
            .contentShape(Rectangle())
            .accessibilityAction(named: Text(sidebarExpandLabel)) { sidebarCollapsed = false }
    }

    // MARK: Mac sidebar

    private var deskControls: some View {
        let label = AuthCopy.text(sidebarCollapsed ? "ui.HomePreviewView.2.yes" : "ui.HomePreviewView.2.no",
                                  language: AuthCopy.languages.contains(language) ? language : "zh-Hant")
        return HStack(spacing: 0) {
            deskControl("sidebar.left", label) {
                deskSearching = false; search = ""
                withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.22)) { sidebarCollapsed.toggle() }
            }.accessibilityIdentifier("home.sidebar.toggle")
            deskControl("magnifyingglass", text("Search conversations")) {
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.18)) {
                    if sidebarCollapsed { sidebarCollapsed = false; deskSearching = true } else { deskSearching.toggle() }
                }
                if deskSearching { deskSearchFocused = true } else { search = "" }
            }.accessibilityIdentifier("desk.search")
            deskControl("chevron.left", AuthCopy.interface("inline.AppleSubscriptions.Back", language: language)) { deskStep(back: true) }
                .disabled(deskTrail.back.isEmpty).accessibilityIdentifier("desk.back")
            deskControl("chevron.right", AuthCopy.interface("desk.Forward", language: language)) { deskStep(back: false) }
                .disabled(deskTrail.forward.isEmpty).accessibilityIdentifier("desk.forward")
        }
    }

    private func deskControl(_ icon: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Image(systemName: icon).font(.system(size: 19)).frame(width: 34, height: 40).contentShape(Rectangle()) }
            .buttonStyle(DeskIconStyle()).accessibilityLabel(label).guduuHelp(label)
    }

    /// The page on screen, as one value the back and forward buttons can return to.
    private var deskPlace: String {
        if deskSettings { return "settings:" + settingsInitialPage }
        if roomDirectory == "workspaces" { return "workspaces" }
        guard let model else { return "" }
        if model.selectedTab != "Main chat" { return "tab:" + model.selectedTab }
        if let room = model.selectedRoom { return "room:" + room }
        return model.ai["thread"].text.isEmpty || model.startingNewChat ? "" : "chat:" + model.ai["thread"].text
    }

    private func deskStep(back: Bool) {
        guard let model, let place = deskTrail.step(back: back, from: deskPlace) else { return }
        composing = false
        let parts = place.split(separator: ":", maxSplits: 1).map(String.init)
        if parts[0] == "settings" { openSettings(parts[1]); return }
        if deskSettings { showProfile = false }
        switch parts[0] {
        case "workspaces": roomDirectory = "workspaces"
        case "tab": choose(parts[1])
        case "room": roomDirectory = nil; model.openRoom(parts[1])
        default:
            roomDirectory = nil
            Task { await model.openAI(parts.last) }
        }
    }

    /// One labelled sidebar for the Mac: pages, workspace channels, direct chats and conversations.
    private var deskSidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 0) { deskControls; Spacer(minLength: 0) }
                .padding(.leading, Duet.windowButtons).frame(height: Duet.barHeight).background { DeskDragArea() }
            if deskSearching {
                HStack(spacing: 9) {
                    Image(systemName: "magnifyingglass").foregroundStyle(muted)
                    TextField(text("Search conversations"), text: $search).focused($deskSearchFocused)
                        .onSubmit { if search.isEmpty { deskSearching = false } }
                        .accessibilityIdentifier("desk.search.field")
                    if !search.isEmpty {
                        Button { search = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(muted) }
                            .buttonStyle(.plain).accessibilityLabel(text("Clear search"))
                    }
                }.font(Duet.row).padding(.horizontal, 12).frame(height: 42)
                    .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.border))
                    .padding(.horizontal, 13).padding(.bottom, 10)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if sidebarQuery.isEmpty { deskPages; deskChannels; deskDirect; deskConversations }
                    else { conversationSearchSection }
                }.padding(.horizontal, 13).padding(.bottom, 16)
            }
            if let phase = connection?.phase, phase != .connected {
                ServiceConnectionBar(compact: true).padding(.horizontal, 24)
            }
            deskAccount
        }.background(Dawn.color(Duet.sidebar))
    }

    private var deskPages: AnyView {
        AnyView(VStack(alignment: .leading, spacing: 1) {
            let labels = Duet.labels(language)
            let here = deskPlace
            deskRow(labels[0], "ellipsis.bubble", selected: model == nil ? !previewCLI : here.hasPrefix("chat:") && model?.showingMainChat == true) { chooseMainChat() }
            deskRow(labels[1], "checklist", selected: here == "tab:Goals") { choose("Goals") }
            deskRow(labels[2], "square.and.pencil", selected: duetMake) { composing = false; duetMake = true }
            deskHeading(AuthCopy.interface("desk.Explore", language: language))
            deskRow(text("Feed"), "rectangle.on.rectangle", selected: here == "tab:Feed", available: model != nil) { choose("Feed") }
            deskRow(text("Ideas"), "lightbulb", selected: here == "tab:Ideas", available: model != nil) { choose("Ideas") }
            deskRow(AuthCopy.interface("ui.HomePreviewView.conditional.2", language: language), "clock", selected: here == "tab:Schedules", available: model != nil) { choose("Schedules") }
            deskRow(text("Library"), "square.grid.2x2", selected: here == "tab:Library", available: model != nil) { choose("Library") }
            deskRow(text("CLI"), "apple.terminal", selected: terminalSelected) { choose("CLI") }
        })
    }

    private var deskChannels: AnyView {
        let rows = model.map { sidebarRooms($0, direct: false) } ?? SidebarRooms()
        return AnyView(VStack(alignment: .leading, spacing: 1) {
            deskHeading(AuthCopy.text("dictionary.HomePreviewView.1", language: AuthCopy.languages.contains(language) ? language : "en"),
                        badge: SidebarRooms.badge(hidden: rows.hidden.map(\.badge), invited: model?.hasInvitation(direct: false) == true),
                        id: "channels", selected: deskPlace == "workspaces",
                        open: { composing = false; roomDirectory = "workspaces" },
                        add: ("Create channel", { composing = false; socialEntry = "channel" }))
            deskRooms(rows, direct: false)
        })
    }

    private var deskDirect: AnyView {
        let rows = model.map { sidebarRooms($0, direct: true) } ?? SidebarRooms()
        return AnyView(VStack(alignment: .leading, spacing: 1) {
            deskHeading(text("Direct chats"),
                        badge: SidebarRooms.badge(hidden: rows.hidden.map(\.badge), invited: model?.hasInvitation(direct: true) == true),
                        id: "direct", open: { openDirectory(true) },
                        add: ("Add friend", { composing = false; socialEntry = "search" }))
            deskRooms(rows, direct: true)
        })
    }

    @ViewBuilder private func deskRooms(_ rows: SidebarRooms, direct: Bool) -> some View {
        if let model {
            ForEach(rows.pinned + rows.recent) { room in
                deskRow(model.conversationTitle(room), "number", selected: deskPlace == "room:" + room.id,
                        badge: room.badge, avatarRoom: direct ? room : nil) {
                    roomDirectory = nil; model.openRoom(room.id)
                }.modifier(ChannelActionsMenu(model: model, room: room, pinned: roomPinned(room, model: model)) { togglePin(room, model: model) })
            }
            if !rows.hidden.isEmpty {
                deskMore(AuthCopy.text("View all", language: language) + " · \(rows.total)") { openDirectory(direct) }
            }
            if let error = model.roomError { sidebarNote(text(error), error: true) }
            else if rows.total == 0 && !model.loading { sidebarNote(text(direct ? "No conversations yet." : "Your channels will appear here.")) }
        } else { sidebarNote(text(direct ? "No conversations yet." : "Your channels will appear here.")) }
    }

    private var deskConversations: AnyView {
        AnyView(VStack(alignment: .leading, spacing: 1) {
            deskHeading(AuthCopy.interface("desk.Conversations", language: language), id: "chats",
                        open: { composing = false; showHistory = true }, add: ("New conversation", { startNewChat() }))
            if let model {
                sessionSkeleton(model)
                ForEach(Array(model.subAIThreads.prefix(5)), id: \.turnID) { thread in
                    deskRow(thread["title"].text.nonempty ?? "GuDuu", "text.bubble", selected: deskPlace == "chat:" + thread["id"].text) {
                        roomDirectory = nil
                        Task { await model.openAI(thread["id"].text) }
                    }.modifier(ChatDeletionMenu(model: model, thread: thread["id"].text))
                }
                if model.subAIThreads.count > 5 {
                    deskMore(AuthCopy.text("View all", language: language)) { composing = false; showHistory = true }
                }
            }
        })
    }

    /// The install guide's pictures show the public edition, which has no local AI page.
    private func deskHides(_ icon: String) -> Bool {
        #if DEBUG
        icon == "desktopcomputer" && OwnServerSample.active
        #else
        false
        #endif
    }

    @ViewBuilder private func deskRow(_ title: String, _ icon: String, selected: Bool = false, available: Bool = true, badge: GuDuuUnreadBadge = .none,
                         avatarRoom: HomeRoom? = nil, action: @escaping () -> Void) -> some View {
        if !deskHides(icon) {
            Button {
                guard !GuDuuContextDispatcher.swallowsTap && !swipedSidebar else { return }
                if deskSettings { showProfile = false }
                action()
            } label: {
                HStack(spacing: 12) {
                    Group {
                        if let avatarRoom, let model { HomePeerAvatar(model: model, room: avatarRoom, size: 26) }
                        else { Image(systemName: icon).font(.system(size: 18)).foregroundStyle(selected ? TerminalTheme.highlight : TerminalTheme.ink.opacity(0.75)) }
                    }.frame(width: 26).accessibilityHidden(true)
                    Text(title).font(selected ? Duet.row.weight(.medium) : Duet.row).lineLimit(1).truncationMode(.tail)
                    Spacer(minLength: 0)
                    GuDuuUnreadBadgeView(badge: badge)
                }.padding(.horizontal, 10).frame(minHeight: 38).contentShape(Rectangle())
            }.buttonStyle(DeskRowStyle(selected: selected)).disabled(!available).opacity(available ? 1 : 0.35)
                .accessibilityValue(navigationBadgeDescription(badge))
                .accessibilityAddTraits(selected ? [.isSelected] : [])
        }
    }

    private func deskMore(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(Duet.row).foregroundStyle(muted).padding(.leading, 48).frame(maxWidth: .infinity, minHeight: 36, alignment: .leading).contentShape(Rectangle())
        }.buttonStyle(DeskRowStyle(selected: false))
    }

    /// A section name; where it opens a full list it is a button, with the section's add button beside it.
    private func deskHeading(_ title: String, badge: GuDuuUnreadBadge = .none, id: String = "", selected: Bool = false,
                             open: (() -> Void)? = nil, add: (label: String, action: () -> Void)? = nil) -> some View {
        HStack(spacing: 0) {
            if let open {
                Button(action: open) {
                    HStack(spacing: 6) {
                        Text(title).foregroundStyle(selected ? TerminalTheme.ink : TerminalTheme.secondary)
                        GuDuuUnreadBadgeView(badge: badge); Spacer(minLength: 0)
                    }.frame(minHeight: 32).contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(model == nil).accessibilityValue(navigationBadgeDescription(badge))
                    .accessibilityIdentifier("sidebar.directory." + id)
            } else {
                Text(title).foregroundStyle(TerminalTheme.secondary).frame(minHeight: 32)
                Spacer(minLength: 0)
            }
            if let add {
                Button(action: add.action) { Image(systemName: "plus").font(.system(size: 15)).frame(width: 32, height: 32).contentShape(Rectangle()) }
                    .buttonStyle(DeskIconStyle()).disabled(model == nil).accessibilityLabel(text(add.label)).guduuHelp(text(add.label))
            }
        }.font(.system(size: 15.5)).padding(.leading, 10).padding(.top, 14)
    }

    private var deskAccount: some View {
        let name = model?.profileName.nonempty ?? "GuDuu"
        let tier = HomeMembershipRailSnapshot(model?.ai ?? .null).tier
        return HStack(spacing: 4) {
            Button { openSettings("Settings") } label: {
                HStack(spacing: 11) {
                    Text(String(name.prefix(1)).uppercased()).font(.system(size: 15, weight: .semibold)).foregroundStyle(TerminalTheme.buttonInk)
                        .frame(width: 32, height: 32).background(TerminalTheme.button, in: Circle()).accessibilityHidden(true)
                    Text(name).font(Duet.row).lineLimit(1)
                    if !tier.isEmpty { Text(verbatim: "· " + tier.capitalized).font(.system(size: 16)).foregroundStyle(TerminalTheme.secondary).lineLimit(1) }
                    Spacer(minLength: 0)
                }.frame(minHeight: 44).contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityLabel(text("Settings") + ", " + name)
            if ServerChoice.shared.server == nil {
                deskControl("crown", AuthCopy.interface("GuDuu membership", language: language)) { if wideLayout { openSettings("Plan") } else { composing = false; showMembership = true } }
                    .accessibilityIdentifier("home.membership")
            }
            deskControl("gearshape", text("Settings")) { openSettings("Settings") }.accessibilityIdentifier("home.settings")
        }.padding(.horizontal, 12).padding(.vertical, 4)
            .background(deskSettings ? Dawn.color(Duet.selected) : .clear, in: RoundedRectangle(cornerRadius: 10))
            .padding(.horizontal, 10).padding(.vertical, 4)
    }

    private var sidebarExpandLabel: String {
        return AuthCopy.text("ui.HomePreviewView.3", language: AuthCopy.languages.contains(language) ? language : "zh-Hant")
    }

    private func navigationIcon(_ title: String, icon: String, selected: Bool = false, available: Bool = true, badge: GuDuuUnreadBadge = .none, action: @escaping () -> Void) -> some View {
        Button {
            guard !swipedSidebar else { return }
            action()
        } label: {
            Image(systemName: icon).font(.system(size: sidebarCollapsed ? 18 : 24, weight: .regular))
                .scaleEffect(hoveredNavigationIcon == icon && !reduceMotion ? 1.12 : 1)
                .frame(width: sidebarCollapsed ? 44 : 52, height: sidebarCollapsed ? 44 : 52)
                .foregroundStyle(selected && Dawn.desktop ? TerminalTheme.buttonInk : selected ? TerminalTheme.accent : TerminalTheme.ink)
                .background(selected && Dawn.desktop ? TerminalTheme.button : hoveredNavigationIcon == icon ? TerminalTheme.ink.opacity(0.06) : selected ? TerminalTheme.selection : .clear, in: RoundedRectangle(cornerRadius: Dawn.desktop ? 26 : 12))
                .contentShape(RoundedRectangle(cornerRadius: 14))
                .overlay(alignment: .topTrailing) {
                    GuDuuUnreadBadgeView(badge: badge, ring: TerminalTheme.background)
                        .offset(x: badge.countText == nil ? -4 : -1, y: badge.countText == nil ? 4 : 1)
                }
        }.buttonStyle(.plain).disabled(!available)
            .opacity(available ? 1 : 0.35)
            .accessibilityLabel(text(title))
            .accessibilityValue(navigationBadgeDescription(badge))
            .accessibilityAddTraits(selected ? [.isSelected] : [])
            .guduuHelp(text(title), edge: .trailing)
            .onHover { inside in
                guard available else { return }
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.18)) {
                    if inside { hoveredNavigationIcon = icon }
                    else if hoveredNavigationIcon == icon { hoveredNavigationIcon = nil }
                }
            }
    }

    private func navigationBadgeDescription(_ badge: GuDuuUnreadBadge) -> String {
        let copyLanguage = AuthCopy.languages.contains(language) ? language : "zh-Hant"
        switch badge {
        case .none: return ""
        case .count: return AuthCopy.format("ui.HomePreviewView.4.yes", language: copyLanguage, badge.countText ?? "")
        case .quiet, .alert: return AuthCopy.text("ui.HomePreviewView.4.no", language: copyLanguage)
        }
    }

    @ViewBuilder private func sessionSkeleton(_ model: HomeModel) -> some View {
        if DuetSkeleton.enabled && model.loading && model.recentAIThreads.isEmpty &&
            search.isEmpty && model.aiError == nil && model.error == nil {
            DuetSkeleton(layout: .sessions, label: text("Loading…"))
        }
    }

    private var tabletConversationList: some View {
        VStack(alignment:.leading,spacing:0) {
            PersonalConversationListHeader(
                title: Duet.active && tabletDirectory == nil ? "GuDuu" : tabletDirectory == "workspaces" ? AuthCopy.text("Workspace", language: language) : text(tabletDirectory == "direct" ? "Direct messages" : tabletDirectory == "channels" ? "Channels" : "Recent conversations"),
                icon: tabletDirectory == "direct" ? "bubble.left.and.bubble.right" : tabletDirectory == "workspaces" ? "rectangle.3.group" : nil
            ) {
                if tabletDirectory == nil {
                    iconButton("square.and.pencil",label:"New conversation") {
                        if let model { Task { await model.openAI(new:true) } } else { draft = "" }
                    }
                }
                sidebarToggle
            }
            if Duet.active {
                DuetNavigation(language: language, vertical: true, selected: duetSelection, activate: duetTab)
                    .padding(.horizontal, 14).padding(.bottom, 12)
            } else if Dawn.desktop { DawnHorizon().padding(.horizontal, 20).padding(.bottom, 14) }
            sidebarSearch.padding(.bottom, 12)
            if let directory = tabletDirectory, let model {
                HomeRoomDirectory(model:model,direct:directory == "direct",showsWorkspaces:directory == "workspaces",embedded:true,onOpen:{ if showingWorkspace { roomDirectory = nil } },searchQuery:$search, workspaceSelection:$selectedWorkspace).id(directory)
            } else if tabletDirectory != nil {
                ContentUnavailableView(AuthCopy.text("Sign in to view conversations", language: language),systemImage:"bubble.left.and.bubble.right",description:Text(AuthCopy.text("Your workspaces, channels and direct chats appear here.", language: language)))
                    .frame(maxHeight:.infinity)
            } else {
                PersonalConversationList {
                        if let model {
                            sessionSkeleton(model)
                            if search.isEmpty {
                                menuRow("Main chat", icon: "bubble.left", selected: model.selectedTab == "Main chat" && model.showingMainChat) {
                                    Task { await model.openMainChat() }
                                }
                            }
                            ForEach(model.subAIThreads.filter { search.isEmpty || $0["title"].text.localizedCaseInsensitiveContains(search) },id:\.turnID) { thread in
                                menuRow(thread["title"].text.nonempty ?? "GuDuu",icon:"text.bubble",selected:model.selectedRoom == nil && model.ai["thread"].text == thread["id"].text) {
                                    Task { await model.openAI(thread["id"].text) }
                                }.modifier(ChatDeletionMenu(model: model, thread: thread["id"].text))
                            }
                            Button(text("More")) { showHistory = true }.font(.system(size: TerminalTypography.readingSize(13))).padding(12)
                        } else {
                            Text(AuthCopy.text("No conversations yet", language: language)).font(.system(size: TerminalTypography.readingSize(15),weight:.medium))
                            Text(AuthCopy.text("Start a chat, or sign in to sync your conversations.", language: language)).font(.system(size: TerminalTypography.readingSize(13))).foregroundStyle(muted).lineSpacing(4)
                        }
                }
            }
        }.background(TerminalTheme.sidebar)
    }

    private var conversationPanel: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                GuDuuWordmark().frame(width: 105, height: 28)
                Spacer()
                if wideLayout { sidebarToggle } else { iconButton("xmark", label: "Close menu") { togglePanel(false) } }
            }.padding(.leading, 28).padding(.trailing, 16).padding(.top, 8)
            ServiceConnectionBar().padding(.horizontal, 28)
            PersonalConversationSearch(placeholder: AuthCopy.text("Search conversations", language: language),
                                       search: $search, clearLabel: text("Clear search"))
                .padding(.horizontal, 4).padding(.bottom, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if sidebarQuery.isEmpty {
                        conversationMainSection
                        conversationToolsSection
                        Rectangle().fill(line).frame(height: 1).padding(.horizontal, 12).padding(.vertical, 12)
                        conversationRoomsSection
                    } else {
                        conversationSearchSection
                    }
                }.padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 20)
            }.scrollDismissesKeyboard(.immediately).modifier(HomeDrawerScrollLock(drawer: drawer))
            Rectangle().fill(line).frame(height: 1)
            HStack(spacing: 4) {
                Button {
                    guard !swipedSidebar else { return }
                    composing = false; settingsInitialPage = "Settings"; settingsInitialFeature = nil; showProfile = true; togglePanel(false)
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "gearshape").font(.system(size: 18)).frame(width: 22).accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(text("Settings")).font(.system(size: TerminalTypography.readingSize(15)))
                            if let number = model?.number.nonempty {
                                Text(verbatim: "ID " + number).font(.system(size: 11)).monospacedDigit().foregroundStyle(muted)
                            }
                        }.lineLimit(1)
                        Spacer(minLength: 0)
                    }.padding(.horizontal, 12).frame(minHeight: 48).contentShape(Rectangle())
                }.buttonStyle(TerminalControlStyle()).accessibilityIdentifier("home.settings")
                iconButton("person.badge.plus", label: "Add") { if model != nil { composing = false; socialEntry = "hub" } else { notice = true } }
            }.padding(.horizontal, 16).padding(.vertical, 6)
        }.background(TerminalTheme.background)
    }

    private var sidebarQuery: String { search.trimmingCharacters(in: .whitespacesAndNewlines) }

    // Bound the generic metadata depth of the compact sidebar. The Release
    // build overflowed the iPad main-thread stack while decoding its combined
    // TupleView type. Keep stable, separately erased sections (not one huge tree).
    private var conversationMainSection: AnyView {
        AnyView(VStack(alignment: .leading, spacing: 0) {
                    HStack(spacing: 0) {
                        menuRow("Main chat", icon: "bubble.left", selected: model == nil ? !previewCLI : (showsTab("Main chat") && model?.showingMainChat == true)) { chooseMainChat() }
                        // A new conversation joins the list under Main chat; the main one stays as it is.
                        iconButton("square.and.pencil", label: "New conversation") { startNewChat() }
                            .accessibilityIdentifier("sidebar.main.new")
                    }
                    if let model {
                        VStack(spacing: 0) {
                            sessionSkeleton(model)
                            ForEach(Array(model.subAIThreads.prefix(2)),id: \.turnID) { thread in sidebarThread(thread, model: model) }
                            menuRow(HistoryCopy.text("More", language: language), icon: "ellipsis") {
                                composing = false; togglePanel(false); showHistory = true
                            }
                        }.padding(.leading, 18)
                    }
        })
    }

    private func sidebarThread(_ thread: NodeJSON, model: HomeModel) -> some View {
        menuRow(thread["title"].text.nonempty ?? "GuDuu", icon: "text.bubble",
                selected: showsMainAIChat && model.ai["thread"].text == thread["id"].text) {
            roomDirectory = nil; togglePanel(false)
            Task { await model.openAI(thread["id"].text) }
        }.modifier(ChatDeletionMenu(model: model, thread: thread["id"].text))
    }

    /// Same order as the iPad and Mac navigation.
    private var conversationToolsSection: AnyView {
        AnyView(VStack(alignment: .leading, spacing: 0) {
                    menuRow("Feed", icon: "rectangle.on.rectangle", selected:showsTab("Feed")) { choose("Feed") }
                    menuRow("Ideas", icon: "lightbulb", selected:showsTab("Ideas")) { choose("Ideas") }
                    menuRow("Goals", icon: "checkmark.square", selected:showsTab("Goals")) { choose("Goals") }
                    menuRow(AuthCopy.interface("ui.HomePreviewView.conditional.2", language: language), icon: "clock", selected:showsTab("Schedules")) { choose("Schedules") }
                    menuRow("Library", icon: "square.grid.2x2", selected:showsTab("Library")) { choose("Library") }
                    menuRow("CLI", icon: "apple.terminal", selected: terminalSelected) { choose("CLI") }
                    menuRow(AuthCopy.text("dictionary.HomePreviewView.1", language: AuthCopy.languages.contains(language) ? language : "en"), icon: "rectangle.3.group", selected: roomDirectory == "workspaces", available:model != nil,
                            badge: model?.hasInvitation(direct: false) == true ? .alert : .none) {
                        composing = false; roomDirectory = "workspaces"; togglePanel(false)
                    }

        })
    }

    private var conversationRoomsSection: AnyView {
        AnyView(VStack(alignment: .leading, spacing: 0) {
                    panelSection("Channels", direct: false, actionLabel: "Create channel") { composing = false; socialEntry = "channel" }
                    panelSection("Direct chats", direct: true, actionLabel: "Add friend") { composing = false; socialEntry = "search" }.padding(.top, 12)
        })
    }

    /// One heading per section: it opens the full list, and shows unread conversations that are not listed below it.
    private func panelSection(_ title: String, direct: Bool, actionLabel: String, action: @escaping () -> Void) -> some View {
        let rows = model.map { sidebarRooms($0, direct: direct) } ?? SidebarRooms()
        let badge = model.map { SidebarRooms.badge(hidden: rows.hidden.map(\.badge), invited: direct && $0.hasInvitation(direct: true)) } ?? .none
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 0) {
                Button {
                    guard !swipedSidebar else { return }
                    openDirectory(direct)
                } label: {
                    HStack(spacing: 6) {
                        Text(text(title)).font(.system(size: TerminalTypography.readingSize(13), weight: .medium))
                        if rows.total > 0 { Text(verbatim: "\(rows.total)").font(.system(size: 12)).monospacedDigit() }
                        Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).accessibilityHidden(true)
                        GuDuuUnreadBadgeView(badge: badge)
                        Spacer(minLength: 0)
                    }.foregroundStyle(muted).padding(.horizontal, 12).frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(TerminalControlStyle()).disabled(model == nil)
                    .accessibilityLabel(text(title)).accessibilityValue(navigationBadgeDescription(badge))
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("sidebar.directory." + (direct ? "direct" : "channels"))
                iconButton("plus", label: actionLabel, action: action).disabled(model == nil)
            }
            if let model { liveRooms(model, rows: rows, direct: direct) }
            else { sidebarNote(text(direct ? "No conversations yet." : "Your channels will appear here.")) }
        }
    }

    private func openDirectory(_ direct: Bool) {
        composing = false
        roomDirectory = direct ? "direct" : "channels"
        togglePanel(false)
    }

    private func sidebarNote(_ note: String, error: Bool = false) -> some View {
        Text(note).font(.footnote).foregroundStyle(error ? TerminalTheme.error : muted)
            .padding(.horizontal, 12).padding(.vertical, 6)
    }

    /// Searching looks at every conversation, not only those listed in the sidebar.
    private var conversationSearchSection: AnyView {
        let threads = model?.subAIThreads.filter { $0["title"].text.localizedCaseInsensitiveContains(sidebarQuery) } ?? []
        let rooms = model.map { model in
            model.conversationRooms.filter { model.conversationTitle($0).localizedCaseInsensitiveContains(sidebarQuery) }
        } ?? []
        return AnyView(LazyVStack(alignment: .leading, spacing: 0) {
            if let model {
                ForEach(threads, id: \.turnID) { thread in sidebarThread(thread, model: model) }
                ForEach(rooms) { room in sidebarRoom(room, model: model, direct: room.direct) }
            }
            if threads.isEmpty && rooms.isEmpty { sidebarNote(RoomCopy.text("No matching conversations.", language: language)) }
        })
    }

    private func menuRow(_ title: String, icon: String, selected: Bool = false, available: Bool = true, avatarRoom: HomeRoom? = nil, badge: GuDuuUnreadBadge = .none, action: @escaping () -> Void) -> some View {
        PersonalConversationRow(title: text(title), selected: selected, available: available, badge: badge, badgeLabel: navigationBadgeDescription(badge)) {
            if let avatarRoom, let model { HomePeerAvatar(model: model, room: avatarRoom, size: 28).frame(width: 22) }
            else { Image(systemName: icon).font(.system(size: 18)).frame(width: 22).accessibilityHidden(true) }
        } action: {
            guard !swipedSidebar else { return }
            action()
        }
    }

    private func iconButton(_ icon: String, label: String, action: @escaping () -> Void) -> some View {
        Button {
            guard !swipedSidebar else { return }
            action()
        } label: {
            TerminalControlIcon(symbol: icon)
        }.buttonStyle(TerminalControlStyle()).accessibilityLabel(text(label))
    }
    private func reviewRoom(_ model: HomeModel, text: String, audio: VoiceMessageDraft? = nil) {
        guard let room = model.currentRoom else { return }
        let review = RoomReview(model: model, room: room.id, recipient: model.conversationTitle(room),
                                draft: model.draft, mention: audio == nil ? model.selectedMentions[room.id]?.userID : nil,
                                files: audio == nil ? model.stagedFiles : [], audio: audio, text: text)
        if room.sendsWithoutReview { Task { await submit(review) } } else { roomReview = review }
    }

    @MainActor private func submit(_ review: RoomReview) async {
        guard let model, model === review.model, connection?.phase != .offline,
              model.destination == review.room, model.draft == review.draft else { return }
        if let audio = review.audio {
            if await model.sendVoice(audio, text: review.text, destination: review.room) {
                voice.cancel(); voice.panel = false
            }
        } else {
            guard model.selectedMentions[review.room]?.userID == review.mention,
                  model.stagedFiles.map(\.id) == review.files.map(\.id) else { return }
            await model.send()
        }
    }

    private func showPreviewNotice() {
        guard connection?.phase != .offline else { return }
        if let model {
            composing = false
            if model.currentRoom != nil { reviewRoom(model, text: model.draft) }
            else if model.selectedRoom == nil {
                let destination = model.destination
                Task { if model.destination == destination { await model.send() } }
            }
        }
        else { notice = true }
    }
    private func sidebarRooms(_ model: HomeModel, direct: Bool) -> SidebarRooms {
        let shown = model.conversationRooms.filter { $0.direct == direct }
        // Read each room's newest time once, not in every comparison of the sort.
        let times = Dictionary(shown.map { ($0.id, $0.latestMessageTime() ?? 0) }, uniquingKeysWith: { a, _ in a })
        let rows = shown.sorted {
            let a = times[$0.id] ?? 0, b = times[$1.id] ?? 0
            return a == b ? $0.id < $1.id : a > b
        }
        let recent = rows.filter { !roomPinned($0, model: model) }
        let limit = min(20, max(1, direct ? directLimit : channelLimit))
        return SidebarRooms(pinned: rows.filter { roomPinned($0, model: model) },
                            recent: Array(recent.prefix(limit)), hidden: Array(recent.dropFirst(limit)))
    }
    @ViewBuilder private func liveRooms(_ model: HomeModel, rows: SidebarRooms, direct: Bool) -> some View {
        if !rows.pinned.isEmpty {
            sidebarRoomLabel(AuthCopy.text("Pinned", language: language))
            ForEach(rows.pinned) { room in sidebarRoom(room, model: model, direct: direct) }
            if !rows.recent.isEmpty { sidebarRoomLabel(AuthCopy.text("Recent", language: language)) }
        }
        ForEach(rows.recent) { room in sidebarRoom(room, model: model, direct: direct) }
        // The heading already opens the full list, so this row appears only when something is left out.
        if !rows.hidden.isEmpty {
            menuRow(AuthCopy.text("View all", language: language) + " · \(rows.total)", icon: "ellipsis") { openDirectory(direct) }
                .accessibilityIdentifier(direct ? "sidebar.direct.all" : "sidebar.channels.all")
        }
        if let error = model.roomError { sidebarNote(text(error), error: true) }
        else if rows.total == 0 && !model.loading { sidebarNote(text(direct ? "No conversations yet." : "Your channels will appear here.")) }
    }
    private func sidebarRoomLabel(_ title: String) -> some View {
        Text(title).font(.system(size: 11)).foregroundStyle(muted).padding(.horizontal, 12).padding(.top, 4)
    }
    private func sidebarRoom(_ room: HomeRoom, model: HomeModel, direct: Bool) -> some View {
        menuRow(model.conversationTitle(room), icon: direct ? "bubble.left.and.bubble.right" : "number", selected: model.selectedRoom == room.id && !workspacePage, avatarRoom: direct ? room : nil, badge: room.badge) { if !horizontalLayout { roomDirectory = nil }; model.openRoom(room.id); togglePanel(false) }
            .modifier(ChannelActionsMenu(model: model, room: room, pinned: roomPinned(room, model: model)) { togglePin(room, model: model) })
    }
    private func togglePanel(_ visible: Bool) {
        composing = false
        withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.22)) {
            if visible { showConversations = true } else { closePanel() }
        }
    }
    /// The caller supplies the animation. Focus and the search text belong to the open sidebar only.
    private func closePanel() {
        guard showConversations else { return }
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        showConversations = false
        guard !search.isEmpty else { return }
        Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(350))
            if !showConversations && !wideLayout { search = "" }
        }
    }
}

/// The conversations of one sidebar section, and those left to the full list.
struct SidebarRooms {
    var pinned: [HomeRoom] = []
    var recent: [HomeRoom] = []
    var hidden: [HomeRoom] = []
    var total: Int { pinned.count + recent.count + hidden.count }

    /// The mark on a section heading, so unread conversations below the limit are not missed.
    static func badge(hidden: [GuDuuUnreadBadge], invited: Bool) -> GuDuuUnreadBadge {
        let people = hidden.reduce(0) { total, badge in if case .count(let count) = badge { total + count } else { total } }
        if people > 0 { return .count(people) }
        if invited { return .alert }
        return hidden.contains(where: \.isUnread) ? .quiet : .none
    }
}

#Preview("Home") { HomePreviewView() }
#Preview("Small screen", traits: .fixedLayout(width: 320, height: 640)) { HomePreviewView() }

/// Extend the theme background into the conversation and fade its opacity instead of cutting
/// the material at the safe-area inset. This layer never intercepts scrolling.
struct FeatheredGlass: View {
    let top: Bool
    let safeInset: CGFloat
    var body: some View {
        // Marked hidden, the shade still took the assistive clicks meant for the Mac's top bar. A plain shape is no element at all.
        if Duet.desk { shade } else { shade.accessibilityHidden(true) }
    }
    private var shade: some View {
        GeometryReader { proxy in
            Rectangle().fill(TerminalTheme.background)
                .mask {
                    LinearGradient(stops: [
                        .init(color: .black, location: 0),
                        .init(color: .black, location: 0.38),
                        .init(color: .black.opacity(0.85), location: 0.56),
                        .init(color: .black.opacity(0.4), location: 0.76),
                        .init(color: .clear, location: 1)
                    ], startPoint: top ? .top : .bottom, endPoint: top ? .bottom : .top)
                }
                .frame(height: proxy.size.height + 56 + safeInset)
                .offset(y: top ? -safeInset : -56)
        }.allowsHitTesting(false)
    }
}
