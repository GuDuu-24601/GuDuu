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

/// Shares the account panel's server projection; no checkout or budget mutation.
struct HomeSubscriptionDetails: View {
    let value: NodeJSON
    let stale: Bool
    let language: String
    private var snapshot: HomeSubscriptionSnapshot { HomeSubscriptionSnapshot(value) }
    private func copy(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : AuthCopy.text(en, language: language) }
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if snapshot.sandbox { Text(AuthCopy.interface("inline.SettingsViews.Test plan · not a live bill", language: language)).foregroundStyle(TerminalTheme.accent) }
            if stale { GuDuuNotice(AuthCopy.interface("Disconnected · last confirmed information", language: language)) }
            switch snapshot.status {
            case "active":
                Text(AuthCopy.interface("inline.SettingsViews.Current plan", language: language) + (snapshot.plan.isEmpty ? "" : " · " + snapshot.plan.uppercased()))
                if let end = snapshot.endsAt {
                    Text(AuthCopy.interface("Current period ends: ", language: language) + end.formatted(date: .abbreviated, time: .shortened))
                }
                if snapshot.renewalCancelled { Text(AuthCopy.interface("Renewal cancelled · current-period access retained", language: language)) }
            case "inactive":
                Text(AuthCopy.interface("inline.SettingsViews.No active paid plan", language: language))
            default:
                Text(AuthCopy.interface("inline.SettingsViews.Plan status unavailable", language: language))
            }
        }.font(.system(size: 12)).foregroundStyle(.secondary)
            .accessibilityIdentifier("account.subscription.status")
    }
}

extension Dictionary where Key == String, Value == NodeJSON {
    var nonemptyMembership: Self? {
        for key in ["available", "used", "held"] {
            guard case .number(let value) = self[key], value.isFinite, value >= 0 else { return nil }
        }
        return self
    }
}


/// Settings presentation follows the grouped, rounded sheet layout; unavailable services stay disabled.
struct HomeSettingsView: View {
    let model: HomeModel?
    var onSignOut: (() -> Void)?
    var signOutBusy = false
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.dark") private var dark = true
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @AppStorage("guduu.sidebar.channelLimit") private var channelLimit = 5
    @AppStorage("guduu.sidebar.directLimit") private var directLimit = 5
    var initialPage = "Settings"
    var initialFeature: String? = nil
    /// Set where the settings are a page in the Mac window instead of a sheet: leaves that page.
    var onClose: (() -> Void)? = nil
    @State private var opened = false
    @State private var page = "Settings"
    @State private var petalDragging = false
    @State private var search = ""
    @State private var enteringChat = false
    @State private var chatEntryFailed = false
    @State private var replayTour = false
    @State private var membershipPresented = false
    @State private var confirmSignOut = false
    @State private var serverSetup: ServerSetupModel?
    /// The first setup of the user's own server, opened right after signing in.
    var firstSetup: ServerSetupModel? = nil
    /// The administrator's settings of the user's own server (owner decision 2026-12-26).
    private var serverPage: String { ServerSetupCopy.text("title", language) }
    private var subtle: Color { TerminalTheme.ink.opacity(0.50) }
    private func sidebarLimitControl(_ title: String, value: Binding<Int>) -> some View {
        GuDuuStepper(title, value: value, in: 1...20).padding(18)
    }
    private func t(_ key: String) -> String {
        let copy: [String: [String]] = AuthCopy.variantTable("Settings.copy", languages: ["zh-Hant", "en", "ja", "ko"])
        return copy[key]?[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
    var body: some View {
        GeometryReader { proxy in
            let wide = proxy.size.width >= 700
            HStack(spacing: 0) {
                if wide && onClose != nil { deskNavigation.frame(width: Duet.settingsWidth).overlay(alignment: .trailing) { Rectangle().fill(TerminalTheme.border).frame(width: 1).offset(x: 1) } }
                else if wide { settingsNavigation.frame(width: Dawn.desktop ? 272 : 248) }
                VStack(spacing: 0) {
                    if wide && onClose != nil {
                        // In the window's bar: this column's close button, and the line between the columns.
                        Text(t(page)).font(.system(size: 28, weight: .semibold)).frame(maxWidth: page == "Petal shortcuts" ? 1100 : 800, alignment: .leading)
                            .padding(.horizontal, 24).padding(.top, 24).padding(.bottom, 4).frame(maxWidth: .infinity)
                            .pageDetail(at: Duet.settingsWidth) { closeButton.buttonStyle(.plain).foregroundStyle(TerminalTheme.ink) }
                    } else {
                    HStack(spacing: 12) {
                        if !wide && page != "Settings" {
                            Button { page = "Settings" } label: { TerminalControlIcon(symbol: "chevron.left") }
                                .accessibilityLabel(t("Back"))
                        }
                        Text(t(page)).font(Dawn.active ? Dawn.page : .system(size: 25, weight: .semibold)).tracking(Dawn.active ? -0.5 : 0)
                        Spacer()
                        closeButton
                    }.buttonStyle(TerminalControlStyle()).padding(24)
                    if Dawn.active && !Duet.active { DawnHorizon().padding(.horizontal, 24) } else { Divider().opacity(0.4) }
                    }
                    if chatEntryFailed {
                        GuDuuNotice(AuthCopy.interface("ui.SettingsViews.conditional.1", language: language)).padding(.horizontal, 24)
                    }
                    if page == serverPage, let model, ownServer != nil {
                        ScrollView {
                            serverSettings(model: model).frame(maxWidth: 800, alignment: .leading)
                                .frame(maxWidth: .infinity).padding(24)
                        }
                    } else if page == "Plan" {
                        if ownServer == nil { HomeMembershipView(model: model, language: language, embedded: true) }
                        else { ScrollView { ownServerCard.padding(24) } }
                    } else if page == "Account", let model {
                        HomeProfileView(showsPreferences: false, embedded: true, model: model)
                    } else {
                        ScrollView {
                            settingsContent.frame(maxWidth: page == "Petal shortcuts" ? 1100 : 800, alignment: .leading)
                                .frame(maxWidth: .infinity).padding(24)
                        }.id(page).scrollDisabled(petalDragging)
                            .onPreferenceChange(PetalDraggingPreference.self) { petalDragging = $0 }
                    }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Dawn.active ? TerminalTheme.background : TerminalTheme.panel.opacity(0.45))
            }.onChange(of: wide, initial: true) { _, wide in
                guard onClose != nil else { return }
                if !opened { opened = true; page = initialPage }
                // The list beside it already shows every page, so the overview would only repeat it.
                if wide, page == "Settings" { page = model != nil ? "Account" : "Appearance" }
            }
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
            .buttonStyle(.plain).modifier(AuthAppearance())
            .onAppear {
                if onClose == nil { page = initialPage }
                if let request = model?.nativePresentation, request.target == initialFeature {
                    model?.acknowledgeNativePresentation(request)
                    if initialFeature == "sign_out" { confirmSignOut = true }
                }
            }
            .guduuDialog(t("Sign out"), isPresented: $confirmSignOut, titleVisibility: .visible) {
                Button(t("Sign out"), role: .destructive) { close(); onSignOut?() }
                Button(t("Cancel"), role: .cancel) {}
            }
            .overlay {
                if replayTour {
                    OnboardingFlow(model: model) { withAnimation(.easeInOut(duration: 0.3)) { replayTour = false } }
                        .modifier(AuthAppearance()).transition(.opacity)
                }
            }
    }

    private func enterSetting(_ title: String, fallback: @escaping () -> Void) {
        guard let starter = SettingsConversationStarter(rawValue: title), let model else { fallback(); return }
        guard !enteringChat else { return }
        enteringChat = true; chatEntryFailed = false
        Task { @MainActor in
            let opened = await model.prepareConversationIntent(starter.prompt(language))
            enteringChat = false
            if opened { close() } else { chatEntryFailed = true }
        }
    }

    private func close() { if let onClose { onClose() } else { dismiss() } }
    private var closeButton: some View {
        Button { close() } label: { TerminalControlIcon(symbol: "xmark") }
            .accessibilityLabel(t("Close")).accessibilityIdentifier("settings.close")
    }
    /// Mac: every settings page under three headings, drawn like the window's sidebar.
    private var deskNavigation: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 9) {
                Image(systemName: "magnifyingglass").foregroundStyle(subtle)
                TextField(AuthCopy.text("Search", language: language), text: $search).textFieldStyle(.plain)
            }.font(Duet.row).padding(.horizontal, 12).frame(height: 42)
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.border)).padding(.horizontal, 13).padding(.vertical, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 1) {
                    deskHeading("account")
                    navigationItem("Account", "person.crop.circle", enabled: model != nil) { page = "Account" }
                    if ownServer == nil { navigationItem("Plan", "crown") { page = "Plan" } }
                    else { navigationItem(serverPage, "server.rack", enabled: model != nil) { page = serverPage } }
                    navigationItem("GuDuu AI", "sparkle", enabled: model != nil) { page = "GuDuu AI" }
                    if onSignOut != nil {
                        navigationItem("Sign out", "rectangle.portrait.and.arrow.right", enabled: !signOutBusy) { confirmSignOut = true }
                    }
                    deskHeading("preferences")
                    navigationItem("Appearance", "sun.max") { page = "Appearance" }
                    navigationItem("Skin", "paintpalette") { page = "Skin" }
                    navigationItem("Language", "globe") { page = "Language" }
                    navigationItem("Notifications", "bell", enabled: model != nil) { page = "Notifications" }
                    navigationItem("Sidebar", "sidebar.left") { page = "Sidebar" }
                    navigationItem("Petal shortcuts", "circle.hexagongrid") { page = "Petal shortcuts" }
                    navigationItem(AuthCopy.text("Onboarding tour", language: language), "sparkles") { replayTour = true }
                    navigationItem("Voice", "waveform", enabled: false) {}
                    navigationItem("Alarms", "alarm", enabled: false) {}
                    deskHeading("services")
                    navigationItem("Connectors", "square.grid.2x2") { page = "Connectors" }
                    navigationItem("Devices", "desktopcomputer") { page = "Devices" }
                    navigationItem("Channels", "list.bullet.clipboard", enabled: model != nil) { page = "Channels" }
                    navigationItem("AI Channels", "bubble.left.and.bubble.right") { page = "AI Channels" }
                    navigationItem("MCP", "point.3.connected.trianglepath.dotted") { page = "MCP" }
                    navigationItem("Skills", "books.vertical") { page = "Skills" }
                    navigationItem("Device Data", "folder") { page = "Device Data" }
                    navigationItem("Permissions", "hand.raised", enabled: model != nil) { page = "Permissions" }
                    navigationItem("Wallet", "wallet.bifold", enabled: false) {}
                    navigationItem("Vault", "key.horizontal", enabled: false) {}
                }.padding(.horizontal, 13).padding(.bottom, 16)
            }
        }
    }
    @ViewBuilder private func deskHeading(_ key: String) -> some View {
        if search.isEmpty {
            Text(localizedSection(key)).font(.system(size: 15.5)).foregroundStyle(TerminalTheme.secondary)
                .frame(minHeight: 32).padding(.leading, 10).padding(.top, 14).accessibilityAddTraits(.isHeader)
        }
    }

    private var settingsNavigation: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(t("Settings")).font(Dawn.active ? Dawn.date : .system(size: 23, weight: .semibold)).padding(.top, 12)
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(subtle)
                TextField(AuthCopy.text("Search", language: language), text: $search)
                    .textFieldStyle(.plain)
            }.font(Dawn.desktop ? Dawn.desktopUI : .system(size: 14)).padding(Dawn.active ? 14 : 11)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            ScrollView {
                VStack(alignment: .leading, spacing: 5) {
                    navigationItem("Account", "person.crop.circle", enabled: model != nil) { page = "Account" }
                    if ownServer == nil { navigationItem("Plan", "chart.bar") { page = "Plan" } }
                    else { navigationItem(serverPage, "server.rack", enabled: model != nil) { page = serverPage } }
                    Divider().padding(.vertical, 12)
                    navigationItem("GuDuu AI", "sparkle", enabled: model != nil) { page = "GuDuu AI" }
                    navigationItem("Channels", "list.bullet.clipboard", enabled: model != nil) { page = "Channels" }
                    navigationItem("Skin", "paintpalette") { page = "Skin" }
                    navigationItem("Appearance", "sun.max") { page = "Appearance" }
                    navigationItem("Language", "globe") { page = "Language" }
                    navigationItem("Notifications", "bell", enabled: model != nil) { page = "Notifications" }
                    navigationItem("Petal shortcuts", "circle.hexagongrid") { page = "Petal shortcuts" }
                    navigationItem(AuthCopy.text("Onboarding tour", language: language), "sparkles") { replayTour = true }
                    navigationItem("Sidebar", "sidebar.left") { page = "Sidebar" }
                    navigationItem("Voice", "waveform", enabled: false) {}
                    navigationItem("Alarms", "alarm", enabled: false) {}
                    Divider().padding(.vertical, 12)
                    navigationItem("Devices", "desktopcomputer") { page = "Devices" }
                    navigationItem("Connectors", "square.grid.2x2") { page = "Connectors" }
                    navigationItem("AI Channels", "bubble.left.and.bubble.right") { page = "AI Channels" }
                    navigationItem("MCP", "point.3.connected.trianglepath.dotted") { page = "MCP" }
                    navigationItem("Skills", "books.vertical") { page = "Skills" }
                    navigationItem("Device Data", "folder") { page = "Device Data" }
                    navigationItem("Permissions", "hand.raised", enabled: model != nil) { page = "Permissions" }
                    navigationItem("Wallet", "wallet.bifold", enabled: false) {}
                    navigationItem("Vault", "key.horizontal", enabled: false) {}
                }
            }
            if onSignOut != nil {
                navigationItem("Sign out", "rectangle.portrait.and.arrow.right", enabled: !signOutBusy) { confirmSignOut = true }
            }
        }.padding(18).background(TerminalTheme.background)
            .overlay(alignment: .trailing) { Divider().opacity(0.4) }
    }
    @ViewBuilder private func navigationItem(_ title: String, _ icon: String, enabled: Bool = true, action: @escaping () -> Void) -> some View {
        if search.isEmpty || t(title).localizedCaseInsensitiveContains(search) || title.localizedCaseInsensitiveContains(search) {
            let button = Button { enterSetting(title, fallback: action) } label: {
                if onClose != nil {
                    HStack(spacing: 12) {
                        Image(systemName: icon).font(.system(size: 18)).foregroundStyle(page == title ? TerminalTheme.highlight : TerminalTheme.ink.opacity(0.75)).frame(width: 26)
                        Text(t(title)).font(page == title ? Duet.row.weight(.medium) : Duet.row).lineLimit(1)
                        Spacer(minLength: 0)
                    }.padding(.horizontal, 10).frame(minHeight: 38).contentShape(Rectangle())
                } else {
                HStack(spacing: 12) {
                    Image(systemName: icon).frame(width: 20)
                    Text(t(title)).font(Dawn.desktop ? Dawn.desktopUI : .system(size: 14)).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                }.padding(.horizontal, 12).padding(.vertical, 12).frame(minHeight: 44)
                    .foregroundStyle(Dawn.active && page == title ? TerminalTheme.buttonInk : TerminalTheme.ink)
                    .background(page == title ? (Dawn.active ? TerminalTheme.button : TerminalTheme.accent.opacity(0.10)) : .clear, in: RoundedRectangle(cornerRadius: Dawn.active ? 26 : 10))
                }
            }.disabled(!enabled || enteringChat).opacity(enabled ? 1 : 0.32)
                .guduuContextMenu(isEnabled: SettingsConversationStarter(rawValue: title) != nil) { Button(t(title)) { action() } }
                .guduuHelp(enabled ? t(title) : t("Soon"))
                .accessibilityIdentifier("settings.nav." + title)
                .accessibilityAddTraits(page == title ? .isSelected : [])
            if onClose != nil { button.buttonStyle(DeskRowStyle(selected: page == title)) } else { button }
        }
    }
    // Separate page builders bound stack frames and generic metadata on real devices.
    private var settingsContent: AnyView {
        if page == "Plan" { return AnyView(membershipSettings()) }
        else if page == "Settings" { return AnyView(settingsOverview()) }
        else if page == "GuDuu AI", let model { return AnyView(aiSettings(model: model)) }
        else if ["Connectors", "AI Channels", "MCP", "Skills", "Device Data"].contains(page) { return AnyView(connectorSettings()) }
        else if page == "Permissions", let model { return AnyView(authoritySettings(model: model)) }
        else if page == "Channels", let model { return AnyView(channelSettings(model: model)) }
        else if page == "Devices" { return AnyView(deviceSettings()) }
        else if page == "Notifications" { return AnyView(notificationSettings()) }
        else if page == "Petal shortcuts" { return AnyView(PetalShortcutSettings(language: language, model: model)) }
        else if page == "Sidebar" { return AnyView(sidebarSettings()) }
        else if page == "Skin" { return AnyView(skinSettings()) }
        else if page == "Appearance" { return AnyView(appearanceSettings()) }
        else if page == "Language" { return AnyView(languageSettings()) }
        return AnyView(EmptyView())
    }
    private func serverSettings(model: HomeModel) -> some View {
        let setup = firstSetup ?? serverSetup ?? ServerSetupModel(api: model.api)
        return ServerSetupView(setup: setup, welcome: firstSetup != nil, onDone: firstSetup == nil ? nil : { close() }).onAppear { if serverSetup == nil { serverSetup = setup } }
    }
    private func membershipSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        HomeMembershipView(model: model, language: language, embedded: true)
        }
    }
    private func settingsOverview() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        if ownServer == nil { Button { page = "Plan" } label: { planCard }.buttonStyle(.plain) }
                        else { Button { if model != nil { page = serverPage } } label: { ownServerCard }.buttonStyle(.plain) }
                        ViewThatFits(in: .horizontal) {
                            if Dawn.desktop {
                                HStack(alignment: .top, spacing: 22) {
                                    servicesColumn.frame(minWidth: 318)
                                    preferencesColumn.frame(minWidth: 318)
                                }
                            }
                            VStack(alignment: .leading, spacing: 20) { servicesColumn; preferencesColumn }
                        }
        }
    }
    private var servicesColumn: some View {
        VStack(alignment: .leading, spacing: 20) {
                        group {
                            row("GuDuu AI", "sparkle", enabled:model != nil) { page = "GuDuu AI" }
                            row("Channels", "list.bullet.clipboard", enabled: model != nil, last: true) { page = "Channels" }
                        }
                        sectionLabel("services")
                        group {
                            row("Connectors", "square.grid.2x2", enabled: true) { page = "Connectors" }
                            row("AI Channels", "bubble.left.and.bubble.right", enabled: true) { page = "AI Channels" }
                            row("MCP", "point.3.connected.trianglepath.dotted", enabled: true) { page = "MCP" }
                            row("Skills", "books.vertical", enabled: true) { page = "Skills" }
                            row("Device Data", "folder", enabled: true) { page = "Device Data" }
                            row("Devices", "iphone", enabled: true) { page = "Devices" }
                            row("Wallet", "wallet.bifold")
                            row("Vault", "key.horizontal")
                            row("Permissions", "hand.raised", enabled: model != nil, last: true) { page = "Permissions" }
                        }
        }
    }
    private var preferencesColumn: some View {
        VStack(alignment: .leading, spacing: 20) {
                        sectionLabel("preferences")
                        group {
                            row("Notifications", "bell", enabled: model != nil) { page = "Notifications" }
                            row("Petal shortcuts", "circle.hexagongrid", enabled: true) { page = "Petal shortcuts" }
                            row(AuthCopy.text("Onboarding tour", language: language), "sparkles", enabled: true) { replayTour = true }
                            row("Sidebar", "sidebar.left", enabled: true) { page = "Sidebar" }
                            row("Skin", "paintpalette", enabled: true) { page = "Skin" }
                            row("Appearance", "paintbrush", enabled: true) { page = "Appearance" }
                            row("Language", "globe", enabled: true) { page = "Language" }
                            row("Voice", "person.crop.circle")
                            row("Alarms", "alarm", last: true)
                        }
                        sectionLabel("account")
                        group {
                            row("Account", "person.crop.circle", enabled: model != nil, last: onSignOut == nil) { page = "Account" }
                            if onSignOut != nil { row("Sign out", "rectangle.portrait.and.arrow.right", enabled: !signOutBusy, last: true) { confirmSignOut = true } }
                        }
        }
    }
    private func aiSettings(model: HomeModel) -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        NativeAIPreferences(model:model, language:language, initialSection: initialFeature?.hasPrefix("ai_") == true ? ["ai_memory":"memory", "ai_rules":"rules", "ai_style":"style"][initialFeature!] : nil, openHistory:{ id, turn in
                            Task {
                                await model.openAI(id)
                                guard model.ai["thread"].text == id else { return }
                                model.revealedTurn = turn
                                close()
                            }
                        })
        }
    }
    private func connectorSettings() -> some View {
        ConnectorCatalogView(language: language, section: page,
                             githubAvailable: model?.githubConnector["configured"].flag == true,
                             model: model)
            .task { if page == "Connectors", let model { await model.loadConnectorsCatalog() } }
    }
    private func authoritySettings(model: HomeModel) -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        NativeAuthorityHubView(model: model, language: language, onOpenDevices: { page = "Devices" })
        }
    }
    private func channelSettings(model: HomeModel) -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        NativeChannelsSupervisorView(model: model, language: language, onDismissToChat: { close() })
        }
    }
    private func deviceSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
            if let model, model.ai["privacy_pairing"]["required"].flag, model.aiError == nil, !model.restoringCachedAI {
                PrivacyDevicePairCard(model: model).id(model.ai["privacy_pairing"]["binding"].text)
            }
            DesktopCLIWorkspaceView(model: model, embeddedInSettings: true)
        }
    }
    private func notificationSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        PhoneNotificationSettings()
        }
    }
    private func sidebarSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        group {
                            sidebarLimitControl(AuthCopy.text("Recent channels", language: language), value: $channelLimit)
                            Divider().padding(.horizontal, 18)
                            sidebarLimitControl(AuthCopy.text("Recent direct chats", language: language), value: $directLimit)
                        }
                        Text(AuthCopy.text("Show 5 of each by default, adjustable from 1–20. Pinned conversations appear separately and do not count toward the limit. Open View all for the complete list. Saved on this device.", language: language))
                            .font(.footnote).foregroundStyle(subtle)
        }
    }
    private func appearanceSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        group {
                            choice(AuthCopy.text("Light appearance", language: language), icon: "sun.max", selected: !dark) { dark = false }
                            choice(AuthCopy.text("Dark appearance", language: language), icon: "moon", selected: dark, last: true) { dark = true }
                        }
        }
    }
    /// Skins open directly: a local, reversible choice that needs no Main AI round trip.
    private func skinSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        group {
                            Button { SkinStore.shared.selectDuet() } label: {
                                HStack(spacing: 12) {
                                    Image(systemName: "bubble.left.and.bubble.right.fill").foregroundStyle(Duet.accent).frame(width: 44)
                                    Text(verbatim: "GuDuu Duet").font(.headline)
                                    Spacer()
                                    if Duet.active { Image(systemName: "checkmark") }
                                }.frame(minHeight: 60).contentShape(Rectangle())
                            }.accessibilityAddTraits(Duet.active ? .isSelected : [])
                                .accessibilityIdentifier("settings.skin.duet")
                            Divider()
                            Button { SkinStore.shared.restorePaper() } label: {
                                HStack(spacing: 12) {
                                    DawnCover(width: 42).padding(.vertical, 14).frame(width: 44)
                                    Text(verbatim: "Dawn Chapter").font(Dawn.section)
                                    Spacer()
                                    Image(systemName: "checkmark").opacity(Dawn.active && !Duet.active ? 1 : 0)
                                }.font(Dawn.label).frame(minHeight: 50).contentShape(Rectangle())
                            }.accessibilityAddTraits(Dawn.active && !Duet.active ? .isSelected : [])
                                .accessibilityIdentifier("settings.skin.dawn")
                            ForEach(Skin.allCases) { skin in
                                skinChoice(skin, last: skin == Skin.allCases.last)
                            }
                        }
                        Text(AuthCopy.text("A skin changes the colours of the app and the terminal. Saved on this device.", language: language))
                            .font(.footnote).foregroundStyle(subtle)
        }
    }
    /// One skin row with a preview of its page, sidebar and accent colours.
    private func skinChoice(_ skin: Skin, last: Bool) -> some View {
        let palette = skin.palette
        let pick: (SkinPalette.Pair) -> Color = { Color(uiColor: TerminalTheme.rgb(dark ? $0.0 : $0.1)) }
        let selected = !Dawn.active && SkinStore.shared.skin == skin
        return VStack(spacing: 0) {
            Button { SkinStore.shared.skin = skin } label: {
                HStack(spacing: 12) {
                    HStack(spacing: -6) {
                        ForEach([palette.background, palette.sidebar, palette.accent].indices, id: \.self) { index in
                            Circle().fill(pick([palette.background, palette.sidebar, palette.accent][index])).frame(width: 18, height: 18)
                                .overlay(Circle().stroke(TerminalTheme.ink.opacity(0.18), lineWidth: 0.75))
                        }
                    }.frame(width: 44, alignment: .leading).accessibilityHidden(true)
                    Text(skin.name(language)); Spacer()
                    Image(systemName: "checkmark").foregroundStyle(TerminalTheme.accent).opacity(selected ? 1 : 0)
                }.font(Dawn.active ? Dawn.ui : .system(size: 14, design: .monospaced)).frame(minHeight: 50).contentShape(Rectangle())
            }.accessibilityAddTraits(selected ? .isSelected : [])
                .accessibilityIdentifier("settings.skin." + skin.rawValue)
            if !last { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
        }
    }
    private func languageSettings() -> some View {
        VStack(alignment: .leading, spacing: 20) {
                        group {
                            ForEach(Array(zip(AuthCopy.languages, ["繁體中文", "English", "日本語", "한국어"])), id: \.0) { code, name in
                                choice(name, selected: language == code, last: code == AuthCopy.languages.last) { language = code }
                            }
                        }
        }
    }
    private func usageDetail(_ membership: [String: NodeJSON]) -> String {
        let used: String = membership["used"]!.number.formatted()
        let held: String = membership["held"]!.number.formatted()
        return "\(t("Used")) \(used) · \(t("Held")) \(held)"
    }
    private func usageFraction(_ membership: [String: NodeJSON]?) -> Double? {
        guard let membership else { return nil }
        let used = membership["used"]!.number
        let total = used + membership["available"]!.number + membership["held"]!.number
        guard total.isFinite, total > 0 else { return nil }
        return min(1, max(0, used / total))
    }
    private func usageMeter(_ fraction: Double?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if Dawn.active, let fraction {
                DawnRuler(fraction: fraction)
            } else {
                HStack(spacing: 4) {
                    Text("[")
                    ForEach(0..<20, id: \.self) { index in
                        GeometryReader { geometry in
                            let fill = min(1, max(0, (fraction ?? 0) * 20 - Double(index)))
                            ZStack(alignment: .leading) {
                                Rectangle().fill(TerminalTheme.ink.opacity(0.06))
                                Rectangle().fill(TerminalTheme.accent).frame(width: geometry.size.width * fill)
                            }.overlay(Rectangle().strokeBorder(TerminalTheme.ink.opacity(0.12), lineWidth: 0.5))
                        }.frame(height: 10)
                    }
                    Text("]")
                }.font(.system(size: 15, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
            }
            HStack {
                Text(t("Used"))
                Spacer()
                Text(fraction.map { $0.formatted(.percent.precision(.fractionLength(0...1))) } ?? "—")
                    .monospacedDigit()
            }.font(.system(size: 11, design: .monospaced)).foregroundStyle(subtle)
        }.accessibilityElement(children: .ignore)
            .accessibilityLabel(t("Used"))
            .accessibilityValue(fraction.map { $0.formatted(.percent.precision(.fractionLength(0...1))) } ?? t("Unavailable"))
            .accessibilityIdentifier("settings.usage.meter")
    }
    /// The user's own server has no GuDuu plan, credits or daily claim.
    private var ownServer: OwnServer? { ServerChoice.shared.server }
    private var ownServerCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(OwnServerCopy.text("inUse", language) + " · " + (ownServer?.name ?? ""), systemImage: "server.rack")
                .font(.system(size: 14, weight: .medium))
            Text(AuthCopy.interface("This server's administrator chose the AI model. GuDuu plans and credits do not apply here.", language: language))
                .font(.system(size: 13)).foregroundStyle(subtle).fixedSize(horizontal: false, vertical: true)
            if model != nil {
                HStack { Text(serverPage); Spacer(); Image(systemName: "chevron.right") }
                    .font(.system(size: 12)).foregroundStyle(TerminalTheme.accent).padding(.top, 4)
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .dawnCard(legacyRadius: 10, legacyOpacity: 0.55)
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.13), lineWidth: 0.75))
            .accessibilityElement(children: .combine).accessibilityIdentifier("settings.ownServer")
    }
    private var planCard: some View {
        let balances = AccountBalancePresentation(usage: model?.appleSubscriptions.usage ?? .null, ai: model?.ai ?? .null)
        let value = balances.free
        return VStack(alignment: .leading, spacing: 12) {
            HStack { Text("GuDuu").foregroundStyle(TerminalTheme.accent); Spacer(); Text(t("Plan")).foregroundStyle(subtle) }.font(.system(size: 12))
            HomeSubscriptionDetails(value: balances.subscription, stale: model?.aiError != nil || model?.appleSubscriptions.usageReadFailed == true, language: language)
            Text(t("Free balance")).font(.caption).foregroundStyle(subtle)
            if case .number = value["available"] {
                HStack(alignment: .firstTextBaseline) {
                    Text(t("Available") + " " + value["available"].number.formatted(.number.precision(.fractionLength(0...3))))
                        .font(Dawn.active ? Dawn.cardFigure : .system(size: 20, weight: .medium, design: .monospaced))
                    Text(AuthCopy.interface("credits", language: language)).font(.caption).foregroundStyle(subtle)
                }
            } else {
                Text(t("Unavailable")).font(.system(size: 13)).foregroundStyle(subtle)
            }
            if balances.plan["limit"].number > 0 {
                LabeledContent(t("Plan balance"), value: AuthCopy.format("%@ credits", language: language, balances.plan["available"].number.formatted(.number.precision(.fractionLength(0...2)))))
            }
            Divider().padding(.vertical, 3)
            HStack { Text(t("Plan")); Spacer(); Image(systemName: "chevron.right") }.font(.system(size: 13, weight: .medium)).foregroundStyle(TerminalTheme.accent)
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .dawnCard(legacyRadius: 10, legacyOpacity: 0.55)
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.13), lineWidth: 0.75))
            .accessibilityIdentifier("settings.plan")
    }
    private func localizedSection(_ key: String) -> String {
        let labels = ["services": ["服務", "Services", "サービス", "서비스"],
                      "preferences": ["偏好設定", "Preferences", "環境設定", "환경설정"],
                      "account": ["帳號", "Account", "アカウント", "계정"]]
        return labels[key]?[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1] ?? key
    }
    private func sectionLabel(_ value: String) -> some View {
        Text(Dawn.active ? localizedSection(value) : "// " + value).font(Dawn.active ? Dawn.section : .system(size: 10, design: .monospaced)).foregroundStyle(Dawn.active ? TerminalTheme.ink : subtle)
            .padding(.top, 2).padding(.bottom, -10)
    }
    private func group<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(spacing: 0, content: content).padding(.horizontal, 16)
            .dawnCard(legacyRadius: 10, legacyOpacity: 0.55)
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.13), lineWidth: 0.75))
    }
    private func row(_ key: String, _ icon: String, enabled: Bool = false, last: Bool = false, action: @escaping () -> Void = {}) -> some View {
        VStack(spacing: 0) {
            Button { enterSetting(key, fallback: action) } label: {
                HStack(spacing: 12) {
                    Image(systemName: icon).font(.system(size: 18, weight: .regular)).frame(width: Dawn.active ? 36 : 23, height: 36)
                        .background(Dawn.active ? Dawn.color(Dawn.chip) : .clear, in: Circle())
                    Text(t(key)).font(Dawn.desktop ? Dawn.desktopUI : Dawn.active ? Dawn.ui : .system(size: 14, design: .monospaced)).lineLimit(1).minimumScaleFactor(0.8)
                    Spacer(minLength: 4)
                    Image(systemName: "chevron.right").font(.system(size: 11, weight: .regular)).foregroundStyle(enabled ? TerminalTheme.accent : subtle)
                }.frame(minHeight: Dawn.active ? 60 : 50).contentShape(Rectangle())
            }.disabled(!enabled || enteringChat)
                .guduuContextMenu(isEnabled: SettingsConversationStarter(rawValue: key) != nil) { Button(t(key)) { action() } }
                .foregroundStyle(enabled ? TerminalTheme.ink : TerminalTheme.ink.opacity(0.55))
                .accessibilityIdentifier("settings." + key.lowercased())
                .accessibilityHint(enabled ? "" : t("Soon"))
            if !last { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
        }
    }
    private func choice(_ title: String, icon: String? = nil, selected: Bool, last: Bool = false, action: @escaping () -> Void) -> some View {
        VStack(spacing: 0) {
            Button(action: action) {
                HStack(spacing: 12) {
                    if let icon { Image(systemName: icon).frame(width: 28) }
                    Text(title); Spacer()
                    Image(systemName: "checkmark").foregroundStyle(TerminalTheme.accent).opacity(selected ? 1 : 0)
                }.font(Dawn.active ? Dawn.ui : .system(size: 14, design: .monospaced)).frame(minHeight: 50).contentShape(Rectangle())
            }.accessibilityAddTraits(selected ? .isSelected : [])
            if !last { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
        }
    }
}


struct ConnectorCatalogView: View {
    let language: String
    let section: String
    var githubAvailable = false
    var model: HomeModel? = nil
    @State private var selectedCategory = "all"
    @State private var query = ""
    private struct Category: Identifiable {
        let id: String
        let icon: String
        let names: [String]
        let titleKey: String
    }
    private var allCategories: [Category] { [
        .init(id: "google", icon: "person.crop.circle", names: [], titleKey: "category.SettingsViews.1"),
        .init(id: "files", icon: "folder", names: [ "OneDrive", "SharePoint", "Box", "WebDAV"], titleKey: "category.SettingsViews.2"),
        .init(id: "knowledge", icon: "doc.text", names: ["Microsoft 365", "OneNote", "Obsidian", "Confluence", "Airtable", "RSS / Atom"], titleKey: "category.SettingsViews.3"),
        .init(id: "development", icon: "chevron.left.forwardslash.chevron.right", names: (githubAvailable ? [] : ["GitHub"]) + ["GitLab", "Bitbucket"], titleKey: "category.SettingsViews.4"),
        .init(id: "projects", icon: "checklist", names: ["Linear", "Jira", "Asana", "Trello", "ClickUp", "Todoist"], titleKey: "category.SettingsViews.5"),
        .init(id: "messages", icon: "bubble.left.and.bubble.right", names: ["Microsoft Teams", "Discord", "Telegram · " + AuthCopy.interface("array.SettingsViews.Personal account", language: language), "Feishu / Lark", "DingTalk"], titleKey: "category.SettingsViews.6"),
        .init(id: "mail", icon: "envelope", names: ["Outlook Mail"], titleKey: "category.SettingsViews.7"),
        .init(id: "calendar", icon: "calendar", names: ["Outlook Calendar", "Calendly", "Zoom"], titleKey: "category.SettingsViews.8"),
        .init(id: "social", icon: "person.2", names: ["LinkedIn · " + AuthCopy.interface("array.SettingsViews.Publishing", language: language), "X · " + AuthCopy.interface("array.SettingsViews.Publishing", language: language), "Facebook Pages", "Instagram · " + AuthCopy.interface("array.SettingsViews.Professional account", language: language), "Threads"], titleKey: "category.SettingsViews.9"),
        .init(id: "design", icon: "paintbrush", names: ["Figma", "Canva"], titleKey: "category.SettingsViews.10"),
        .init(id: "business", icon: "briefcase", names: ["Shopify", "Stripe", "HubSpot", "Salesforce", "QuickBooks"], titleKey: "category.SettingsViews.11"),
        .init(id: "support", icon: "bubble.left.and.text.bubble.right", names: ["Zendesk", "Intercom"], titleKey: "category.SettingsViews.12"),
        .init(id: "automation", icon: "arrow.triangle.branch", names: ["Zapier", "n8n", "Make"], titleKey: "category.SettingsViews.13"),
        .init(id: "cloud", icon: "cloud", names: ["Vercel", "Cloudflare", "Supabase"], titleKey: "category.SettingsViews.14"),
        .init(id: "device", icon: "desktopcomputer", names: ["iCloud Drive", "Apple Calendar", AuthCopy.interface("array.SettingsViews.Local folders", language: language), AuthCopy.interface("array.SettingsViews.Apple Reminders", language: language), AuthCopy.interface("array.SettingsViews.Apple Contacts", language: language)], titleKey: "category.SettingsViews.15"),
        .init(id: "mcp", icon: "point.3.connected.trianglepath.dotted", names: (model == nil ? [AuthCopy.interface("array.SettingsViews.Remote MCP server", language: language)] : []) + [AuthCopy.interface("array.SettingsViews.Local MCP server", language: language)], titleKey: "category.SettingsViews.16"),
        .init(id: "skills", icon: "books.vertical", names: [AuthCopy.interface("array.SettingsViews.Skill library", language: language), AuthCopy.interface("array.SettingsViews.Import SKILL.md", language: language), AuthCopy.interface("array.SettingsViews.Installed skill management", language: language)], titleKey: "category.SettingsViews.17"),
        .init(id: "ai_channels", icon: "bubble.left.and.bubble.right", names: ["Telegram Bot", "Slack Bot", "Microsoft Teams Bot", "Discord Bot", AuthCopy.interface("array.SettingsViews.WeCom · Internal bot", language: language), AuthCopy.interface("array.SettingsViews.WeChat Customer Service", language: language), "WhatsApp Business"], titleKey: "category.SettingsViews.18")
    ] }
    private var categories: [Category] {
        let dedicated = ["AI Channels": "ai_channels", "MCP": "mcp", "Skills": "skills", "Device Data": "device"]
        if let id = dedicated[section] { return allCategories.filter { $0.id == id } }
        return allCategories.filter { !Set(dedicated.values).contains($0.id) }
    }
    private var introduction: String {
        switch section {
        case "Skills": return AuthCopy.interface("array.SettingsViews.Skills define how AI performs tasks and workflows, separately from account connections. These features are not available yet.", language: language)
        case "MCP": return AuthCopy.text("Give Main AI tools from remote MCP servers you add by address. Local MCP servers will become available separately.", language: language)
        case "AI Channels": return AuthCopy.interface("array.SettingsViews.Message your Main AI and receive replies from other apps. Each entry point will be enabled separately.", language: language)
        case "Device Data": return AuthCopy.interface("array.SettingsViews.Let AI use on-device data you choose. File or system permission will be requested when each feature is available.", language: language)
        default: return AuthCopy.interface("array.SettingsViews.Connections will become available one at a time. Grey items are not connected; account authorization is not available yet.", language: language)
        }
    }
    private func localized(_ values: [String]) -> String {
        values[["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1]
    }
    private var planned: String { AuthCopy.interface("array.SettingsViews.Not available yet", language: language) }
    private func matches(_ name: String, category: Category) -> Bool {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return (selectedCategory == "all" || selectedCategory == category.id) &&
            (q.isEmpty || (name + " " + AuthCopy.interface(category.titleKey, language: language) + " " + category.id).localizedCaseInsensitiveContains(q))
    }
    private func liveMatches(_ name: String, category: String) -> Bool {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let title = categories.first(where: { $0.id == category }).map { AuthCopy.interface($0.titleKey, language: language) } ?? category
        return (selectedCategory == "all" || selectedCategory == category) &&
            (q.isEmpty || (name + " " + title + " " + category).localizedCaseInsensitiveContains(q))
    }
    private var hasLiveMatches: Bool {
        section == "Connectors" && model != nil &&
            (liveMatches("Douyin", category: "social") || liveMatches("Google Gmail YouTube Drive Calendar", category: "google") ||
             liveMatches("X Twitter 個人關注", category: "social") ||
             liveMatches("Notion", category: "knowledge") ||
             liveMatches("Slack", category: "messages") ||
             liveMatches("Dropbox", category: "files") ||
             (githubAvailable && liveMatches("GitHub", category: "development")))
    }
    private func activeNames(_ category: String) -> [String] {
        guard section == "Connectors", model != nil else { return [] }
        switch category {
        case "messages": return ["Slack"]
        case "files": return ["Dropbox"]
        case "knowledge": return ["Notion"]
        case "google": return ["Google Gmail YouTube Drive Calendar"]
        case "social": return ["X Twitter 個人關注", "Douyin"]
        case "development": return githubAvailable ? ["GitHub"] : []
        default: return []
        }
    }
    private func activeRow(_ name: String) -> AnyView {
        guard let model else { return AnyView(EmptyView()) }
        if name == "Douyin" { return AnyView(DouyinConnectorView(model: model)) }
        if name == "Slack" { return AnyView(SlackConnectorView(embedded: true, model: model)) }
        if name == "Dropbox" { return AnyView(DropboxConnectorView(embedded: true, model: model)) }
        if name == "Notion" { return AnyView(NotionConnectorView(embedded: true, model: model)) }
        if name == "GitHub" { return AnyView(GitHubConnectorView(embedded: true, model: model)) }
        if name.hasPrefix("Google") { return AnyView(GoogleConnectorView(embedded: true, model: model)) }
        return AnyView(XConnectorView(embedded: true, model: model))
    }
    private var count: Int { categories.reduce(0) { total, category in
        total + category.names.filter { matches($0, category: category) }.count +
            activeNames(category.id).filter { liveMatches($0, category: category.id) }.count
    } }

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass").foregroundStyle(TerminalTheme.accent)
                TextField(AuthCopy.interface("array.SettingsViews.Search items or categories", language: language), text: $query)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .accessibilityIdentifier("connectors.search")
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill").frame(width: 30, height: 40) }
                        .accessibilityLabel(AuthCopy.interface("array.SettingsViews.Clear search", language: language))
                }
            }.font(Dawn.active ? Dawn.ui : .system(size: 13, design: .monospaced)).padding(.horizontal, 12).frame(minHeight: 46)
                .background(Dawn.active ? Dawn.color(Dawn.chip) : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: Dawn.active ? 25 : 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.13)))
            HStack {
                GuDuuPicker(AuthCopy.interface("array.SettingsViews.Category", language: language), selection: $selectedCategory,
                            options: [("all", AuthCopy.interface("array.SettingsViews.All categories", language: language))]
                                + categories.map { ($0.id, AuthCopy.interface($0.titleKey, language: language)) })
                Spacer()
                if section == "Connectors", let model {
                    Button { Task { await model.loadConnectorsCatalog() } } label: {
                        Image(systemName: "arrow.clockwise").frame(width: 36, height: 36)
                    }.accessibilityLabel(AuthCopy.interface("array.SettingsViews.Refresh", language: language))
                }
                FeatureHelp(text: introduction)
            }
            if let model { MainAICapabilityCatalogView(model: model, language: language) }
            if section == "MCP", let model { MCPServersView(model: model, language: language) }
            if section == "Connectors", let model {
                if !model.connectorsCatalog["personal_catalog"].flag && !model.connectorsCatalog["categories"].items.isEmpty {
                    LiveConnectorCatalogView(model: model, language: language)
                }
            }
            if count > 0 { HStack {
                Text(AuthCopy.interface("array.SettingsViews.Connectors", language: language))
                Spacer()
                Text(String(count) + " / " + String(categories.reduce(0) { $0 + $1.names.count + activeNames($1.id).count }))
            }.font(Dawn.active ? Dawn.meta : .system(size: 10, design: .monospaced)).foregroundStyle(TerminalTheme.ink.opacity(0.5))
            }
            if count == 0 && !hasLiveMatches {
                Text(AuthCopy.interface("array.SettingsViews.No matching items.", language: language))
                    .font(.system(size: 13)).foregroundStyle(.secondary).padding(.vertical, 20)
            }
            ForEach(categories) { category in
                let items = category.names.filter { matches($0, category: category) }
                let active = activeNames(category.id).filter { liveMatches($0, category: category.id) }
                if !items.isEmpty || !active.isEmpty {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            if Dawn.active {
                                Text(AuthCopy.interface(category.titleKey, language: language))
                                    .font(Dawn.section).foregroundStyle(TerminalTheme.ink)
                            } else {
                                Text("// " + category.id).font(.system(size: 10, design: .monospaced))
                            }
                            Spacer()
                            if !Dawn.active { Text(AuthCopy.interface(category.titleKey, language: language)).font(.system(size: 11)) }
                        }.foregroundStyle(TerminalTheme.ink.opacity(0.5))
                        VStack(spacing: 0) {
                            ForEach(active, id: \.self) { name in
                                activeRow(name)
                                if !items.isEmpty { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
                            }
                            ForEach(items, id: \.self) { name in
                                VStack(alignment: .leading, spacing: 0) {
                                    Button {} label: {
                                        HStack(spacing: 12) {
                                            Image(systemName: category.icon).font(.system(size: 17)).frame(width: 22)
                                            Text(name).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
                                            Spacer(minLength: 8)
                                            Text(planned).font(.system(size: 11)).fixedSize()
                                        }.padding(.vertical, 12).frame(minHeight: 52).contentShape(Rectangle())
                                    }
                                    .disabled(true)
                                    .foregroundStyle(TerminalTheme.ink.opacity(0.45))
                                    .accessibilityIdentifier("connector." + name)

                                }
                                if name != items.last { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
                            }
                        }.padding(.horizontal, 14)
                            .dawnCard(legacyRadius: 10, legacyOpacity: 0.55)
                            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.ink.opacity(Dawn.active ? 0 : 0.13), lineWidth: 0.75))
                    }
                }
            }
        }
    }
}
