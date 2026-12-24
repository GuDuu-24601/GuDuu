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

struct LegacyDesktopCLIWorkspaceView: View {
    var model: HomeModel? = nil
    var embeddedInSettings = false
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var cli = MobileCLIClient()
    @State private var showHostSwitcher = false
    @State private var showNewTerminalSheet = false
    @State private var showRawSheet = false
    @State private var selectedSlotID = "main-ai"
    @State private var newFolder = "__choose__"
    @State private var newModel = "gemini-4-carbon"
    @State private var newPermission = "Project"
    @State private var openingSlot = false
    @State private var scrollTrigger = 0
    @State private var draft = ""
    @FocusState private var composing: Bool

    private let permissionOptions = [
        ("Ask", "ui.LegacyPermission.Ask"),
        ("Project", "ui.LegacyPermission.Project"),
        ("Full", "ui.LegacyPermission.Full"),
    ]

    private var muted: Color { TerminalTheme.ink.opacity(0.48) }
    private var line: Color { TerminalTheme.ink.opacity(0.12) }
    private func l(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : AuthCopy.text(en, language: language) }

    private var activeSlot: MobileCLIClient.SyncedSlot? {
        if let hit = cli.slots.first(where: { $0.id == selectedSlotID && $0.started }) { return hit }
        return cli.slots.first(where: \.started)
    }
    private var nextIdleSlot: MobileCLIClient.SyncedSlot? {
        cli.slots.first(where: { !$0.started })
    }

    var body: some View {
        Group {
            if embeddedInSettings {
                connectSurface(inSheet: true)
            } else if cli.connectedEndpoint == nil {
                connectSurface(inSheet: false)
            } else {
                conversationWindow
                    .sheet(isPresented: $showHostSwitcher) {
                        NavigationStack {
                            ScrollView { connectSurface(inSheet: true).padding(24) }
                                .background(TerminalTheme.background)
                                .foregroundStyle(TerminalTheme.ink)
                        }
                        .presentationDetents([.medium, .large])
                        .presentationCornerRadius(28)
                        .presentationDragIndicator(.visible)
                    }
                    .sheet(isPresented: $showNewTerminalSheet) {
                        newTerminalSheet
                            .presentationDetents([.large])
                            .presentationCornerRadius(28)
                            .presentationDragIndicator(.visible)
                    }
                    .sheet(isPresented: $showRawSheet) {
                        rawTerminalSheet
                            .presentationDetents([.medium, .large])
                            .presentationCornerRadius(28)
                            .presentationDragIndicator(.visible)
                    }
            }
        }
        .onAppear {
            cli.start(model: model)
            if let first = cli.macFolders.first { newFolder = first }
        }
        .onDisappear {
            if !embeddedInSettings { cli.stop() }
        }
        .onChange(of: cli.macFolders) { _, folders in
            if newFolder == "__choose__", let first = folders.first { newFolder = first }
        }
    }

    private func connectSurface(inSheet: Bool) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if !inSheet {
                    HStack {
                        Text("~ / cli").font(.system(size: 11, design: .monospaced)).foregroundStyle(muted)
                        Spacer()
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(">").foregroundStyle(TerminalTheme.accent)
                        Text("connect").fontWeight(.semibold)
                        TerminalCursor(active: true).foregroundStyle(TerminalTheme.accent)
                    }.font(.system(size: 36, design: .monospaced)).padding(.top, 8)

                    Text(AuthCopy.interface("Connect a Mac to sync CLI.", language: language))
                        .font(.system(size: 22, weight: .medium)).padding(.top, 16)
                    AuthComment {
                        Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Discovers same-account GuDuu Desktop apps on your network and syncs open CLI terminals.", language: language))
                            .font(.system(size: 13)).foregroundStyle(muted).lineSpacing(4)
                    }.padding(.top, 14)
                } else {
                    HStack(spacing: 7) {
                        Text(">").foregroundStyle(TerminalTheme.accent)
                        Text("computers_")
                        Spacer()
                        if cli.connectedEndpoint != nil {
                            Button {
                                Task { await cli.disconnect(); showHostSwitcher = false }
                            } label: {
                                Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Disconnect", language: language)).font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.error)
                            }
                        }
                    }.font(.system(size: 21, weight: .semibold, design: .monospaced)).padding(.bottom, 10)
                }

                if let err = cli.errorMessage {
                    Text(err).font(.system(size: 12.5)).foregroundStyle(TerminalTheme.error).padding(.top, 14)
                }

                // Incoming desktop-triggered offers
                ForEach(cli.discovered.filter { $0.incomingPIN != nil }) { mac in
                    VStack(alignment: .leading, spacing: 10) {
                        Text("// incoming · PIN \(mac.incomingPIN ?? "")").font(.system(size: 10.5, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                        Text(AuthCopy.format("%@ wants to connect & sync CLI", language: language, mac.name))
                            .font(.system(size: 14, weight: .medium))
                        HStack(spacing: 10) {
                            Button {
                                if let i = cli.discovered.firstIndex(where: { $0.id == mac.id }) {
                                    cli.discovered[i].incomingPIN = nil; cli.discovered[i].incomingOfferID = nil
                                }
                            } label: {
                                Text(AuthCopy.interface("Dismiss", language: language)).font(.system(size: 12.5, design: .monospaced))
                                    .foregroundStyle(muted).padding(.horizontal, 14).frame(minHeight: 34)
                                    .overlay(Capsule().strokeBorder(line, lineWidth: 0.75))
                            }
                            Button {
                                Task { await cli.acceptIncomingOffer(mac: mac); showHostSwitcher = false }
                            } label: {
                                Text(AuthCopy.interface("Accept & sync", language: language)).font(.system(size: 12.5, weight: .medium, design: .monospaced))
                                    .foregroundStyle(TerminalTheme.buttonInk).padding(.horizontal, 16).frame(minHeight: 34)
                                    .background(TerminalTheme.button, in: Capsule())
                            }
                        }
                    }
                    .padding(16)
                    .background(TerminalTheme.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(TerminalTheme.accent.opacity(0.35), lineWidth: 0.75))
                    .padding(.top, 22)
                }

                HStack {
                    Text("// computers")
                    Spacer()
                    Text(cli.discovered.isEmpty ? "scanning…" : "01—0\(cli.discovered.count)")
                }.font(.system(size: 10, design: .monospaced)).foregroundStyle(muted)
                    .padding(.top, 28).padding(.bottom, 10)

                if cli.discovered.isEmpty {
                    TerminalActivity(command: "bonjour_discover", label: AuthCopy.interface("LegacyDesktopWorkspaceView.Searching for GuDuu Desktop on local network…", language: language))
                        .padding(.vertical, 12)
                } else {
                    ForEach(Array(cli.discovered.enumerated()), id: \.element.id) { idx, mac in
                        let isConnected = cli.connectedHostID == mac.id
                        let isPairing = cli.pairingHostID == mac.id
                        Button {
                            guard !isPairing else { return }
                            if isConnected { showHostSwitcher = false; return }
                            Task { await cli.triggerPair(mac: mac); if cli.connectedEndpoint != nil { showHostSwitcher = false } }
                        } label: {
                            HStack(spacing: 14) {
                                Circle()
                                    .fill(isConnected || mac.actorMatched ? TerminalTheme.accent : muted.opacity(0.4))
                                    .frame(width: 7, height: 7)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(mac.name).font(.system(size: 15, weight: isConnected ? .semibold : .regular))
                                    Text(
                                        isPairing ? AuthCopy.format("format.LegacyDesktopWorkspaceView.1", language: language, String(describing: cli.pairingPIN ?? "")) :
                                        isConnected ? AuthCopy.interface("Connected · Live CLI sync", language: language) :
                                        mac.actorMatched ? AuthCopy.interface("Same account online · Tap to connect", language: language) :
                                        !mac.hasSession ? AuthCopy.interface("Not signed in on Mac", language: language) :
                                        AuthCopy.interface("Different account on Mac", language: language)
                                    )
                                    .font(.system(size: 12)).foregroundStyle(isPairing ? TerminalTheme.accent : muted)
                                }
                                Spacer()
                                Image(systemName: isConnected ? "checkmark" : "arrow.up.right")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(isConnected ? TerminalTheme.accent : muted)
                            }.frame(minHeight: 58).contentShape(Rectangle())
                        }.buttonStyle(.plain)
                        if idx < cli.discovered.count - 1 { Rectangle().fill(line).frame(height: 1) }
                    }
                }
            }
            .frame(maxWidth: 480)
            .padding(.horizontal, inSheet ? 0 : 26)
            .padding(.top, inSheet ? 4 : 18)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity)
        }.buttonStyle(.plain)
    }

    private var conversationWindow: some View {
        let slot = activeSlot
        let isBusy = slot?.executing == true || (slot != nil && cli.busySlotID == slot?.id)
        let canSend = slot != nil && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty

        return VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Button { showHostSwitcher = true } label: {
                        HStack(spacing: 6) {
                            Circle().fill(TerminalTheme.accent).frame(width: 6, height: 6)
                            Text("~ / " + (cli.connectedHostName?.lowercased().replacingOccurrences(of: " ", with: "-") ?? "mac"))
                                .font(.system(size: 11.5, design: .monospaced)).lineLimit(1)
                            Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
                        }.foregroundStyle(muted).contentShape(Rectangle())
                    }
                    Spacer()
                    if slot != nil {
                        Button { showRawSheet = true } label: {
                            Text(">_").font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                .foregroundStyle(muted)
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .overlay(Capsule().strokeBorder(line, lineWidth: 0.75))
                        }.accessibilityLabel(AuthCopy.interface("Raw terminal", language: language))
                    }
                }.frame(height: 28)

                HStack(spacing: 5) {
                    ForEach(cli.slots) { item in
                        let started = item.started
                        let selected = started && item.id == slot?.id
                        let hasAlert = item.pendingCommand != nil
                        Button {
                            guard started else { return }
                            selectedSlotID = item.id
                        } label: {
                            HStack(spacing: 4) {
                                Circle()
                                    .fill(!started ? muted.opacity(0.32) : (hasAlert ? TerminalTheme.error : TerminalTheme.accent))
                                    .frame(width: 5.5, height: 5.5)
                                Text(item.shortTitle)
                                    .font(.system(size: 11.5, weight: selected ? .semibold : .regular, design: .monospaced))
                                    .lineLimit(1)
                            }
                            .frame(maxWidth: .infinity).frame(minHeight: 32)
                            .foregroundStyle(!started ? muted.opacity(0.45) : (selected ? TerminalTheme.accent : TerminalTheme.ink))
                            .background(selected ? TerminalTheme.panel : TerminalTheme.panel.opacity(started ? 0.42 : 0.16), in: Capsule())
                            .overlay(Capsule().strokeBorder(selected ? TerminalTheme.accent.opacity(0.6) : line.opacity(started ? 1 : 0.55), lineWidth: 0.75))
                            .contentShape(Capsule())
                        }
                        .disabled(!started)
                        .accessibilityIdentifier("cli.slot.\(item.id)")
                    }

                    Button { showNewTerminalSheet = true } label: {
                        Image(systemName: "plus")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(nextIdleSlot != nil ? TerminalTheme.accent : muted.opacity(0.35))
                            .frame(width: 32, height: 32)
                            .background(TerminalTheme.panel.opacity(nextIdleSlot != nil ? 0.6 : 0.16), in: Capsule())
                            .overlay(Capsule().strokeBorder(nextIdleSlot != nil ? TerminalTheme.accent.opacity(0.4) : line.opacity(0.5), lineWidth: 0.75))
                            .contentShape(Capsule())
                    }
                    .disabled(nextIdleSlot == nil)
                    .accessibilityLabel(AuthCopy.interface("Open new terminal", language: language))
                    .accessibilityIdentifier("cli.slot.new")
                }
            }
            .padding(.horizontal, 24).padding(.top, 6).padding(.bottom, 10)

            Rectangle().fill(line).frame(height: 0.5).padding(.horizontal, 24)

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        if let err = cli.errorMessage {
                            HStack {
                                Text(err).font(.system(size: 12.5)).foregroundStyle(TerminalTheme.error)
                                Spacer()
                                Button { cli.errorMessage = nil } label: { Image(systemName: "xmark").font(.system(size: 11)).foregroundStyle(muted) }
                            }
                        }

                        if let handoffID = cli.handoffSlotID,
                           let target = cli.slots.first(where: { $0.id == handoffID }) {
                            HStack(spacing: 10) {
                                Text("// mac → \(target.fullTitle)")
                                    .font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                                Spacer()
                                Button { Task { await cli.ackHandoff() } } label: {
                                    Text(AuthCopy.interface("Dismiss", language: language)).font(.system(size: 11.5)).foregroundStyle(muted)
                                }
                                Button {
                                    Task {
                                        await cli.ackHandoff()
                                        if target.started { selectedSlotID = handoffID }
                                        else { showNewTerminalSheet = true }
                                    }
                                } label: {
                                    Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Accept", language: language)).font(.system(size: 11.5, weight: .medium, design: .monospaced))
                                        .foregroundStyle(TerminalTheme.buttonInk)
                                        .padding(.horizontal, 11).padding(.vertical, 5)
                                        .background(TerminalTheme.button, in: Capsule())
                                }
                            }
                            .padding(.horizontal, 14).padding(.vertical, 10)
                            .background(TerminalTheme.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
                            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(TerminalTheme.accent.opacity(0.3), lineWidth: 0.75))
                        }

                        if let slot {
                            HStack {
                                Text("\(slot.fullTitle) · \(slot.project ?? slot.path ?? "")")
                                    .font(.system(size: 11.5, design: .monospaced)).foregroundStyle(muted).lineLimit(1)
                                Spacer()
                                let modelTitle = AuthCopy.interface(cli.serverModels.first(where: { $0.id == slot.modelName })?.label ?? slot.modelName, language: language)
                                Text("\(modelTitle) · \(slot.permissionMode.capitalized)")
                                    .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(muted).lineLimit(1)
                            }

                            if slot.turns.isEmpty && !isBusy {
                                AuthComment {
                                    Text(AuthCopy.format("format.LegacyDesktopWorkspaceView.2", language: language, String(describing: slot.path ?? "")))
                                        .font(.system(size: 13)).foregroundStyle(muted)
                                }.padding(.top, 6)
                            }

                            ForEach(slot.turns) { turn in
                                if turn.kind == "command" {
                                    VStack(alignment: .leading, spacing: 6) {
                                        AuthComment {
                                            VStack(alignment: .leading, spacing: 4) {
                                                Text("$ " + turn.text)
                                                    .font(.system(size: 11.5, design: .monospaced)).foregroundStyle(TerminalTheme.ink.opacity(0.8))
                                                if let code = turn.exitCode {
                                                    Text("exit \(code)" + ((turn.commandOutput?.isEmpty == false) ? " · \(String((turn.commandOutput ?? "").prefix(240)))" : ""))
                                                        .font(.system(size: 11, design: .monospaced))
                                                        .foregroundStyle(code == 0 ? muted : TerminalTheme.error)
                                                        .lineLimit(4)
                                                }
                                            }
                                        }
                                    }
                                } else {
                                    ConversationMessage(
                                        value: turn.text,
                                        own: turn.kind == "user",
                                        label: turn.kind == "user" ? HomeCopy.text("You", language: language) : "CLI · \(slot.shortTitle)",
                                        language: language,
                                        richText: true
                                    )
                                }
                            }

                            if isBusy {
                                TerminalActivity(
                                    command: slot.executing ? "sandbox_exec" : "local_coding_decide",
                                    label: slot.executing ? AuthCopy.interface("Executing on Mac…", language: language) : AuthCopy.interface("Planning next step…", language: language)
                                )
                                if !slot.liveOutput.isEmpty {
                                    Text(String(slot.liveOutput.suffix(600)))
                                        .font(.system(size: 11.5, design: .monospaced))
                                        .foregroundStyle(muted)
                                        .padding(10)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(TerminalTheme.panel.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
                                }
                            }

                            if let approval = slot.pendingCommand, let reqID = slot.pendingRequest {
                                VStack(alignment: .leading, spacing: 10) {
                                    Text("// confirm_command").font(.system(size: 10.5, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                                    Text(approval)
                                        .font(.system(size: 12, design: .monospaced))
                                        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                                        .background(TerminalTheme.panel.opacity(0.65), in: RoundedRectangle(cornerRadius: 10))
                                        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(line, lineWidth: 0.75))
                                    HStack(spacing: 10) {
                                        Spacer()
                                        Button {
                                            Task { await cli.rejectCommand(slotID: slot.id, requestID: reqID) }
                                        } label: {
                                            Text(AuthCopy.interface("Reject", language: language)).font(.system(size: 12.5, design: .monospaced))
                                                .foregroundStyle(TerminalTheme.error)
                                                .padding(.horizontal, 14).frame(minHeight: 34)
                                                .overlay(Capsule().strokeBorder(TerminalTheme.error.opacity(0.35), lineWidth: 0.75))
                                        }
                                        Button {
                                            Task { await cli.approveCommand(slotID: slot.id, requestID: reqID, home: model); scrollTrigger += 1 }
                                        } label: {
                                            Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Accept.c289c470", language: language)).font(.system(size: 12.5, weight: .medium, design: .monospaced))
                                                .foregroundStyle(TerminalTheme.buttonInk)
                                                .padding(.horizontal, 16).frame(minHeight: 34)
                                                .background(TerminalTheme.button, in: Capsule())
                                        }
                                    }
                                }.padding(.top, 4)
                            }
                        } else {
                            // Connected to Mac, 0 terminals currently open on Mac
                            VStack(alignment: .leading, spacing: 14) {
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    Text(">").foregroundStyle(TerminalTheme.accent)
                                    Text("ready").fontWeight(.semibold)
                                    TerminalCursor(active: true).foregroundStyle(TerminalTheme.accent)
                                }.font(.system(size: 32, design: .monospaced)).padding(.top, 8)

                                Text(AuthCopy.interface("No terminal is open on Mac yet.", language: language))
                                    .font(.system(size: 20, weight: .medium))
                                AuthComment {
                                    Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Tap + above to pick a folder and model to start your first Mac CLI terminal.", language: language))
                                        .font(.system(size: 13)).foregroundStyle(muted)
                                }
                                Button { showNewTerminalSheet = true } label: {
                                    Text(AuthCopy.interface("+ Open terminal", language: language))
                                        .font(.system(size: 13.5, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(TerminalTheme.buttonInk)
                                        .padding(.horizontal, 18).frame(minHeight: 42)
                                        .background(TerminalTheme.button, in: Capsule())
                                }.padding(.top, 8)
                            }
                        }

                        Color.clear.frame(height: 1).id("cli-bottom")
                    }
                    .padding(.horizontal, 24).padding(.top, 18).padding(.bottom, 16)
                }
                .scrollClipDisabled()
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: scrollTrigger) { _, _ in
                    withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("cli-bottom", anchor: .bottom) }
                }
            }

            if let slot {
                HStack(alignment: .bottom, spacing: 6) {
                    TextField(AuthCopy.format("Message %@…", language: language, slot.fullTitle), text: $draft, axis: .vertical)
                        .lineLimit(1...6)
                        .focused($composing)
                        .font(.system(size: 15))
                        .padding(.leading, 14).padding(.vertical, 12)
                        .accessibilityIdentifier("cli.sync.input")

                    Button {
                        if isBusy {
                            Task { await cli.stopSlot(slotID: slot.id) }
                        } else if canSend {
                            let msg = draft.trimmingCharacters(in: .whitespacesAndNewlines)
                            draft = ""
                            scrollTrigger += 1
                            Task { await cli.sendPrompt(slotID: slot.id, message: msg, home: model); scrollTrigger += 1 }
                        }
                    } label: {
                        Image(systemName: isBusy ? "stop.fill" : "arrow.up")
                            .font(.system(size: isBusy ? 13 : 17, weight: .semibold))
                            .foregroundStyle(isBusy || canSend ? TerminalTheme.buttonInk : muted)
                            .frame(width: 36, height: 36)
                            .background(isBusy || canSend ? TerminalTheme.button : .clear, in: Circle())
                            .frame(width: 44, height: 44)
                    }
                    .disabled(!isBusy && !canSend)
                }
                .padding(.horizontal, 4).padding(.vertical, 4)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24))
                .overlay(RoundedRectangle(cornerRadius: 24).strokeBorder(composing ? TerminalTheme.accent.opacity(0.45) : line, lineWidth: 0.75))
                .padding(.horizontal, 18).padding(.top, 6).padding(.bottom, 6)
            }
        }
        .buttonStyle(.plain)
    }

    private var newTerminalSheet: some View {
        let targetSlot = nextIdleSlot
        return ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 7) {
                    Text(">").foregroundStyle(TerminalTheme.accent)
                    Text("open_\(targetSlot?.shortTitle.lowercased() ?? "cli")_")
                    Spacer()
                    Button { showNewTerminalSheet = false } label: {
                        TerminalControlIcon(symbol: "xmark")
                    }
                }.font(.system(size: 21, weight: .semibold, design: .monospaced))

                AuthComment {
                    Text(AuthCopy.format("format.LegacyDesktopWorkspaceView.3", language: language, String(describing: cli.connectedHostName ?? "Mac"), String(describing: targetSlot?.fullTitle ?? AuthCopy.interface("New terminal", language: language)), String(describing: targetSlot?.fullTitle ?? AuthCopy.interface("New terminal", language: language))))
                        .font(.system(size: 12.5)).foregroundStyle(muted)
                }

                if let err = cli.errorMessage {
                    Text(err).font(.system(size: 12.5)).foregroundStyle(TerminalTheme.error)
                }

                HStack { Text("// folder"); Spacer(); Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Mac project folder", language: language)) }
                    .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(muted)
                VStack(spacing: 0) {
                    ForEach(Array(cli.macFolders.enumerated()), id: \.element) { idx, folder in
                        Button { newFolder = folder } label: {
                            HStack(spacing: 12) {
                                Image(systemName: "folder").font(.system(size: 14)).foregroundStyle(newFolder == folder ? TerminalTheme.accent : muted).frame(width: 20)
                                Text((folder as NSString).abbreviatingWithTildeInPath).font(.system(size: 13, design: .monospaced)).lineLimit(1)
                                Spacer()
                                if newFolder == folder { Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
                            }.padding(.horizontal, 16).frame(minHeight: 48).contentShape(Rectangle())
                        }
                        Rectangle().fill(line).frame(height: 0.5).padding(.leading, 48)
                    }
                    Button { newFolder = "__choose__" } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "macwindow.badge.plus").font(.system(size: 14)).foregroundStyle(newFolder == "__choose__" ? TerminalTheme.accent : muted).frame(width: 20)
                            Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Choose folder on Mac…", language: language)).font(.system(size: 13.5))
                            Spacer()
                            if newFolder == "__choose__" { Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
                        }.padding(.horizontal, 16).frame(minHeight: 48).contentShape(Rectangle())
                    }
                }
                .background(TerminalTheme.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(line, lineWidth: 0.75))

                HStack { Text("// model"); Spacer(); Text(AuthCopy.interface("LegacyDesktopWorkspaceView.Model", language: language)) }
                    .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(muted)
                VStack(spacing: 0) {
                    ForEach(Array(cli.serverModels.enumerated()), id: \.element.id) { idx, option in
                        Button { newModel = option.id } label: {
                            HStack(spacing: 12) {
                                Image(systemName: "sparkles").font(.system(size: 14)).foregroundStyle(newModel == option.id ? TerminalTheme.accent : muted).frame(width: 20)
                                Text(AuthCopy.interface(option.label, language: language)).font(.system(size: 13.5))
                                Spacer()
                                if newModel == option.id { Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
                            }.padding(.horizontal, 16).frame(minHeight: 48).contentShape(Rectangle())
                        }
                        if idx < cli.serverModels.count - 1 { Rectangle().fill(line).frame(height: 0.5).padding(.leading, 48) }
                    }
                }
                .background(TerminalTheme.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(line, lineWidth: 0.75))

                HStack { Text("// permission"); Spacer(); Text(AuthCopy.interface("Permissions", language: language)) }
                    .font(.system(size: 10.5, design: .monospaced)).foregroundStyle(muted)
                VStack(spacing: 0) {
                    ForEach(Array(permissionOptions.enumerated()), id: \.element.0) { idx, perm in
                        Button { newPermission = perm.0 } label: {
                            HStack(spacing: 12) {
                                Image(systemName: "hand.raised").font(.system(size: 14)).foregroundStyle(newPermission == perm.0 ? TerminalTheme.accent : muted).frame(width: 20)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(perm.0).font(.system(size: 13.5, weight: .medium, design: .monospaced))
                                    Text(AuthCopy.interface(perm.1, language: language)).font(.system(size: 11.5)).foregroundStyle(muted)
                                }
                                Spacer()
                                if newPermission == perm.0 { Image(systemName: "checkmark").font(.system(size: 12, weight: .semibold)).foregroundStyle(TerminalTheme.accent) }
                            }.padding(.horizontal, 16).padding(.vertical, 10).frame(minHeight: 50).contentShape(Rectangle())
                        }
                        if idx < permissionOptions.count - 1 { Rectangle().fill(line).frame(height: 0.5).padding(.leading, 48) }
                    }
                }
                .background(TerminalTheme.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(line, lineWidth: 0.75))

                if let target = targetSlot {
                    Button {
                        guard !openingSlot else { return }
                        openingSlot = true
                        Task {
                            let ok = await cli.openSlot(slotID: target.id, path: newFolder, modelName: newModel, permissionMode: newPermission)
                            openingSlot = false
                            if ok {
                                selectedSlotID = target.id
                                showNewTerminalSheet = false
                            }
                        }
                    } label: {
                        HStack {
                            Spacer()
                            Text(openingSlot ? AuthCopy.interface("Starting on Mac…", language: language) : AuthCopy.format("Start %@", language: language, target.fullTitle))
                                .font(.system(size: 14, weight: .semibold, design: .monospaced))
                            Spacer()
                        }
                        .foregroundStyle(TerminalTheme.buttonInk)
                        .frame(minHeight: 46)
                        .background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 12))
                        .opacity(openingSlot ? 0.6 : 1)
                    }.disabled(openingSlot).padding(.top, 4)
                }
            }.padding(24)
        }
        .background(TerminalTheme.background)
        .foregroundStyle(TerminalTheme.ink)
        .buttonStyle(.plain)
    }

    private var rawTerminalSheet: some View {
        let slot = activeSlot
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("> \(slot?.fullTitle ?? "CLI") · \(slot?.project ?? "")")
                    .font(.system(size: 14, weight: .semibold, design: .monospaced)).lineLimit(1)
                Spacer()
                if let slot, slot.id != "main-ai" {
                    Button {
                        Task {
                            await cli.closeSlot(slotID: slot.id)
                            selectedSlotID = cli.slots.first(where: \.started)?.id ?? "main-ai"
                            showRawSheet = false
                        }
                    } label: {
                        Text(AuthCopy.interface("Close slot", language: language)).font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.error)
                    }.padding(.trailing, 8)
                }
                if let slot {
                    Button {
                        Task { await cli.focusMac(slotID: slot.id); showRawSheet = false }
                    } label: {
                        Text(AuthCopy.interface("Focus Mac", language: language)).font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                    }
                }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if let slot {
                        Text("path: \(slot.path ?? "") · state: \(slot.taskState)")
                            .font(.system(size: 11, design: .monospaced)).foregroundStyle(Color.white.opacity(0.5))
                        ForEach(slot.turns.filter { $0.kind == "command" }) { cmd in
                            Text("$ " + cmd.text).font(.system(size: 12, design: .monospaced)).foregroundStyle(Color(red: 0.65, green: 0.94, blue: 0.53))
                            if let out = cmd.commandOutput, !out.isEmpty {
                                Text(out).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(Color(red: 0.88, green: 0.92, blue: 0.88))
                            }
                        }
                        if !slot.liveOutput.isEmpty {
                            Text(slot.liveOutput).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(Color(red: 1.0, green: 0.82, blue: 0.45))
                        }
                    }
                }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(Color(red: 0.055, green: 0.07, blue: 0.06), in: RoundedRectangle(cornerRadius: 12))
        }
        .padding(22)
        .background(TerminalTheme.background)
        .foregroundStyle(TerminalTheme.ink)
        .buttonStyle(.plain)
    }
}
