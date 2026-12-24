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

struct AIPillLabel: View {
    let title: String
    var icon: String? = nil
    var primary: Bool = false
    var destructive: Bool = false
    var enabled: Bool = true
    var body: some View {
        let subtle = TerminalTheme.ink.opacity(0.52)
        let border = TerminalTheme.ink.opacity(0.13)
        HStack(spacing: 5) {
            if let icon { Image(systemName: icon).font(.system(size: 11, weight: .medium)) }
            Text(title).font(.system(size: 12.5, weight: .medium)).lineLimit(1)
        }
        .padding(.horizontal, 12).frame(minHeight: 34)
        .foregroundStyle(primary ? (enabled ? TerminalTheme.buttonInk : subtle) : destructive ? TerminalTheme.error : TerminalTheme.ink)
        .background(primary ? (enabled ? TerminalTheme.button : TerminalTheme.ink.opacity(0.08)) : destructive ? TerminalTheme.error.opacity(0.08) : TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(primary ? (enabled ? TerminalTheme.accent.opacity(0.35) : border) : destructive ? TerminalTheme.error.opacity(0.30) : TerminalTheme.ink.opacity(0.18), lineWidth: 0.75))
        .opacity(enabled ? 1 : 0.45)
        .contentShape(Rectangle())
    }
}

struct PrivateMemoryReviewButton: View {
    let model: HomeModel
    let language: String
    @State private var reviewing = false

    var body: some View {
        Button { reviewing = true } label: {
            AIPillLabel(title: AuthCopy.text("dictionary.PreferencesViews.1", language: AuthCopy.languages.contains(language) ? language : "en"),
                        icon:"checklist", primary:true, enabled:true)
        }
        .accessibilityIdentifier("ai.memory.review")
        .sheet(isPresented:$reviewing) {
            ScrollView {
                NativeAIPreferences(model:model, language:language, initialSection:"memory") { id, turn in
                    Task {
                        await model.openAI(id)
                        if model.ai["thread"].text == id && model.selectedTab == "Main chat" {
                            model.revealedTurn = turn
                            reviewing = false
                        }
                    }
                }.padding()
            }
        }
    }
}

/// Projects the same account snapshot as web; edits carry the revision captured by the editor.
struct NativeAIPreferences: View {
    let model: HomeModel
    let language: String
    var initialSection: String? = nil
    let openHistory: (String, String?) -> Void
    @State private var personalizationPage: String?
    @State private var name = ""
    @State private var revision = ""
    @State private var memoryID: String?
    @State private var selectedMemoryID: String?
    @State private var memoryQuery = ""
    @State private var memoryFilter = "all"
    @State private var profileKind = ""
    @State private var profileName = ""
    @State private var profileField = ""
    @State private var memoryText = ""
    @State private var memoryEnabled = false
    @State private var memoryPinned = false
    @State private var memoryExpiry: NodeJSON = .null
    @State private var memoryRevision = ""
    @State private var memorySuggestion = false
    @State private var expiryEnabled = false
    @State private var expiryDate = Date().addingTimeInterval(86400 * 30)
    @State private var replacements: Set<String> = []
    @State private var keepBoth = false
    @State private var confirmation: String?
    @State private var confirmationRevision = ""
    @State private var deleteID = ""
    @State private var importAvatar = false
    @State private var avatarPhoto: PhotosPickerItem?
    @State private var avatarData: Data?
    @State private var avatarRevision = ""
    @State private var dataNotice: AIDataNoticeRequest?
    @State private var withdrawingConsent: NodeJSON?

    private var subtle: Color { TerminalTheme.ink.opacity(0.52) }
    private var border: Color { TerminalTheme.ink.opacity(0.13) }
    private var hairline: some View { Rectangle().fill(TerminalTheme.ink.opacity(0.10)).frame(height: 0.5) }
    private func t(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : AuthCopy.text(en, language: language) }
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        if language.hasPrefix("zh") { return zh }
        if language == "ja" { return ja }
        if language == "ko" { return ko }
        return en
    }
    private var locked: Bool { model.busy || model.chatRunning || model.preferencesUnknown || model.aiError != nil }
    private var trimmedName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var canSaveName: Bool {
        !locked && !trimmedName.isEmpty && name.unicodeScalars.count <= 32 &&
        name != model.ai["settings"]["name"].text && revision == model.ai["revision"].text
    }

    private func sectionHeader(_ code: String, title: String, badge: String? = nil) -> some View {
        HStack(spacing: 6) {
            Text(title).font(.system(size: 13, weight: .semibold)).foregroundStyle(TerminalTheme.ink)
            Spacer(minLength: 8)
            if let badge {
                Text(badge).font(.system(size: 10, weight: .medium, design: .monospaced))
                    .padding(.horizontal, 7).padding(.vertical, 2)
                    .background(TerminalTheme.ink.opacity(0.07), in: Capsule())
            }
            Text("/ " + code).font(.system(size: 10, design: .monospaced))
        }.foregroundStyle(subtle).padding(.top, 6).padding(.bottom, -8)
    }

    private func card<Content: View>(padding: CGFloat = 0, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0, content: content)
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel.opacity(0.86), in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(border, lineWidth: 0.75))
    }


    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if let page = personalizationPage {
                personalizationContent(page)
            } else {
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(AuthCopy.interface("Your personal AI", language: language)).font(.system(size: 20, weight: .semibold))
                    Text(AuthCopy.interface("Synced across mobile, desktop and web", language: language))
                        .font(.system(size: 11.5)).foregroundStyle(subtle)
                }
                Spacer(minLength: 8)
                Button {
                    Task { await model.reviewAIPreferences(); if memoryID == nil { loadName() } }
                } label: { Image(systemName: "arrow.clockwise").font(.system(size: 15, weight: .medium)).frame(width: 44, height: 44).background(TerminalTheme.panel, in: Circle()) }
                .disabled(model.busy).accessibilityLabel(AuthCopy.interface("Reload", language: language))
            }
            if let error = model.aiError { noticeBanner(error, icon: "exclamationmark.triangle.fill", tint: TerminalTheme.error) }
            if let notice = model.preferenceNotice { noticeBanner(notice, icon: "info.circle.fill", tint: TerminalTheme.accent) }

            sectionHeader("identity", title: AuthCopy.interface("Identity", language: language))
            identityCard

            sectionHeader("model", title: AuthCopy.interface("Model & data", language: language))
            modelControls

            sectionHeader("personalize", title: AuthCopy.interface("Personalization", language: language))
            card {
                personalizationRow("menu", title: AuthCopy.interface("Personalization", language: language), subtitle: AuthCopy.interface("Memory and communication", language: language), icon: "slider.horizontal.3")
            }
            sectionHeader("history", title: AuthCopy.interface("Conversation history", language: language), badge: String(model.recentAIThreads.count))
            historyCard

            }
        }.font(.system(size: 14)).tint(TerminalTheme.accent)
        .task { personalizationPage = initialSection; await model.refreshAI(); loadName() }
        .guduuDialog(AuthCopy.interface("Confirm change", language: language),isPresented:Binding(get:{confirmation != nil},set:{if !$0 { confirmation = nil }}),titleVisibility:.visible) {
            Button(AuthCopy.interface("Confirm", language: language),role:.destructive) {
                let action = confirmation; confirmation = nil
                guard confirmationRevision == model.ai["revision"].text else { model.preferenceNotice = AuthCopy.interface("State changed. Review again.", language: language); return }
                if action == "replace", let id = memoryID { saveMemory(id) }
                else if action == "delete" { mutate(["action":.string("memory_delete"),"id":.string(deleteID)]) }
                else if action == "reject" { mutate(["action":.string("memory_reject"),"id":.string(deleteID)]) }
                else if action == "suggestions" { mutate(["action":.string("memory_preferences"),"enabled":.bool(false)]) }
                else if action == "disable" { saveEnabled(false) }
            }
            Button(AuthCopy.interface("Cancel", language: language),role:.cancel) { confirmation = nil }
        } message: {
            Text(confirmation == "suggestions" ? AuthCopy.interface("Disabling clears pending suggestions.", language: language) : confirmation == "disable" ? AuthCopy.interface("Disabling personal AI prevents new replies.", language: language) : AuthCopy.interface("Deletion, replacement and rejection cannot be undone in the app. Review the selected content first.", language: language))
        }
        .fileImporter(isPresented:$importAvatar,allowedContentTypes:[.png,.jpeg,.webP]) { result in
            do {
                let url = try result.get(); let access = url.startAccessingSecurityScopedResource(); defer { if access { url.stopAccessingSecurityScopedResource() } }
                let handle = try FileHandle(forReadingFrom:url); defer {try? handle.close()}
                let data = try handle.read(upToCount:2 * 1024 * 1024 + 1) ?? Data()
                guard data.count <= 2 * 1024 * 1024, let image = UIImage(data:data), image.size.width * image.scale <= 4096, image.size.height * image.scale <= 4096 else { throw AuthFailure.invalidResponse }
                avatarData = data; avatarRevision = model.ai["revision"].text
            } catch { model.preferenceNotice = AuthCopy.interface("Choose PNG, JPEG or WebP up to 2 MB and 4096 × 4096.", language: language) }
        }
        .sheet(item: $dataNotice) { request in
            AIDataNoticeView(language: language, agree: { await model.agreeToAIDataNotice(request) }, agreed: { loadName() })
        }
        .onChange(of:avatarPhoto) { _,item in
            Task {
                do {
                    guard let data = try await item?.loadTransferable(type:Data.self), data.count <= 2 * 1024 * 1024,
                          let image = UIImage(data:data), image.size.width * image.scale <= 4096, image.size.height * image.scale <= 4096 else { throw AuthFailure.invalidResponse }
                    avatarData = data; avatarRevision = model.ai["revision"].text
                } catch { model.preferenceNotice = AuthCopy.interface("Could not read photo. Select an image up to 2 MB.", language: language) }
            }
        }

    }
    private func personalizationRow(_ page: String, title: String, subtitle: String, icon: String) -> some View {
        Button { personalizationPage = page } label: {
            HStack(spacing: 12) {
                Image(systemName: icon).font(.system(size: 18)).foregroundStyle(TerminalTheme.accent).frame(width: 24)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.system(size: 15, weight: .medium))
                    Text(subtitle).font(.system(size: 12)).foregroundStyle(subtle)
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(subtle)
            }.padding(16).frame(minHeight: 72).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("personalization." + page)
    }

    @ViewBuilder private func personalizationContent(_ page: String) -> some View {
        Button {
            personalizationPage = page == "menu" ? nil : "menu"
            memoryID = nil; selectedMemoryID = nil; editingRules = false
        } label: {
            Label(page == "menu" ? "GuDuu AI" : AuthCopy.interface("Personalization", language: language), systemImage: "chevron.left")
                .font(.system(size: 13, weight: .medium)).frame(minHeight: 44)
        }.accessibilityIdentifier("personalization.back")
        if page == "menu" {
            VStack(alignment: .leading, spacing: 6) {
                Text(AuthCopy.interface("Personalization", language: language)).font(.system(size: 24, weight: .semibold))
                FeatureHelp(text: AuthCopy.interface("Help GuDuu understand you and your preferences.", language: language)).font(.system(size: 13)).foregroundStyle(subtle)
            }
            sectionHeader("about you", title: AuthCopy.interface("About you", language: language))
            card {
                personalizationRow("memory", title: AuthCopy.interface("Memory", language: language), subtitle: !model.ai["memory_overview"]["review"].items.isEmpty ? AuthCopy.interface("Memories need review", language: language) : AuthCopy.interface("Facts, preferences and important context", language: language), icon: "book.closed")
            }
            sectionHeader("your AI", title: AuthCopy.interface("Your AI", language: language))
            card {
                personalizationRow("style", title: AuthCopy.interface("Communication style", language: language), subtitle: AuthCopy.interface("Tone, detail and suggestions in replies", language: language), icon: "bubble.left.and.bubble.right")
                hairline.padding(.leading, 52)
                personalizationRow("rules", title: AuthCopy.interface("Custom instructions", language: language), subtitle: AuthCopy.interface("Personal instructions for your AI", language: language), icon: "checklist")
            }
        } else if page == "memory" {
            Text(AuthCopy.interface("Memory", language: language)).font(.system(size: 24, weight: .semibold))
            if let notice = model.preferenceNotice { noticeBanner(notice, icon: "info.circle", tint: TerminalTheme.accent) }
            memorySection
        } else if page == "rules" {
            Text(AuthCopy.interface("Custom instructions", language: language)).font(.system(size: 24, weight: .semibold))
            if let notice = model.preferenceNotice { noticeBanner(notice, icon: "info.circle", tint: TerminalTheme.accent) }
            rulesCard
        } else if page == "style" {
            NativePersonalizationEditor(model: model, language: language)
        }
    }

    private func loadName() { name = model.ai["settings"]["name"].text; revision = model.ai["revision"].text }
    private func edit(_ item:NodeJSON?) {
        memoryID = item?["id"].text ?? UUID().uuidString.replacingOccurrences(of:"-",with:"").lowercased()
        profileKind = item?["profile"]["kind"].text ?? ""
        profileName = item?["profile"]["name"].text ?? ""
        profileField = item?["profile"]["field"].text ?? ""
        memoryText = item?["content"].text ?? ""; memoryEnabled = item?["enabled"].flag ?? true
        memoryPinned = item?["pinned"].flag ?? false; memoryExpiry = item?["expires_at"] ?? .null
        memoryRevision = model.ai["revision"].text
        memorySuggestion = false; replacements = []; keepBoth = false
        expiryEnabled = memoryExpiry != .null
        expiryDate = expiryEnabled ? Date(timeIntervalSince1970:memoryExpiry.number) : Date().addingTimeInterval(86400 * 30)
    }
    private func confirm(_ kind:String) { confirmationRevision = model.ai["revision"].text; confirmation = kind }
    private func mutate(_ fields:[String:NodeJSON]) {
        let version = model.ai["revision"].text
        Task { if await model.saveAIPreference(fields,revision:version) { loadName() } }
    }
    private func saveMemory(_ id:String) {
        var fields:[String:NodeJSON] = ["action":.string(memorySuggestion ? "memory_accept" : "memory_save"),"id":.string(id),"content":.string(memoryText.trimmingCharacters(in:.whitespacesAndNewlines)),"enabled":.bool(memoryEnabled),"pinned":.bool(memoryPinned),"expires_at":expiryEnabled ? .number(expiryDate.timeIntervalSince1970) : .null,"replaces":.array(replacements.sorted().map(NodeJSON.string)),"keep_both":.bool(keepBoth)]
        if model.ai["memory_overview"] != .null {
            fields["profile"] = profileKind.isEmpty ? NodeJSON.null : .object([
                "kind":.string(profileKind), "name":.string(profileName.trimmingCharacters(in:.whitespacesAndNewlines)),
                "field":.string(profileField.trimmingCharacters(in:.whitespacesAndNewlines))
            ])
        }
        let version = memoryRevision
        Task { if await model.saveAIPreference(fields,revision:version) { memoryID = nil; loadName() } }
    }
    private func openDataNotice() { dataNotice = AIDataNoticeRequest(policy: model.ai["ai_data_notice"]["policy_version"].text) }
    private func saveEnabled(_ enabled:Bool) {
        if enabled && model.needsAIDataNotice { openDataNotice(); return }
        mutate(["action":.string("settings"),"enabled":.bool(enabled),"source":.string("platform"),"selection":.string("auto"),"platform_model":.string("")])
    }
    private func chooseModel(_ item:NodeJSON?) {
        if item?["pool"].text == "fable" && model.needsAIDataNotice { openDataNotice(); return }
        mutate(["action":.string("model_preferences"),"selection":.string(item == nil ? "auto" : "manual"),"platform_model":item?["id"] ?? .string(""),"auto_premium_pools":model.ai["model_controls"]["auto_premium_pools"]])
    }

    private func noticeBanner(_ message: String, icon: String, tint: Color) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).font(.system(size: 14, weight: .semibold)).foregroundStyle(tint).padding(.top, 1)
            Text(message).font(.system(size: 12.5)).foregroundStyle(TerminalTheme.ink).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(tint.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(tint.opacity(0.28), lineWidth: 0.75))
    }

    private var statusBadge: some View {
        let isNull = model.ai["settings"]["enabled"] == .null
        let isOn = model.ai["settings"]["enabled"].flag
        let color: Color = isNull ? subtle : (isOn ? TerminalTheme.accent : subtle)
        let label = isNull ? AuthCopy.interface("AI status unavailable", language: language) : (isOn ? AuthCopy.interface("AI enabled", language: language) : AuthCopy.interface("AI disabled", language: language))
        return HStack(spacing: 6) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(label).font(.system(size: 11, weight: .medium, design: .monospaced))
        }
        .foregroundStyle(color)
        .padding(.horizontal, 9).padding(.vertical, 4)
        .background(color.opacity(isOn && !isNull ? 0.12 : 0.08), in: Capsule())
    }

    private var identityCard: some View {
        card {
            HStack(alignment: .center, spacing: 14) {
                ZStack {
                    if let data = avatarData ?? Data(base64Encoded: model.ai["settings"]["avatar"].text), let image = UIImage(data: data) {
                        Image(uiImage: image).resizable().scaledToFill()
                            .frame(width: 72, height: 72).clipShape(Circle())
                            .accessibilityLabel(AuthCopy.interface("AI avatar preview", language: language))
                    } else {
                        Circle().fill(TerminalTheme.accent.opacity(0.12)).frame(width: 72, height: 72)
                            .overlay(Image(systemName: "sparkles").font(.system(size: 22, weight: .medium)).foregroundStyle(TerminalTheme.accent))
                            .accessibilityLabel(AuthCopy.interface("AI avatar preview", language: language))
                    }
                }
                .overlay(Circle().strokeBorder(avatarData != nil ? TerminalTheme.accent : border, lineWidth: avatarData != nil ? 1.5 : 1))

                VStack(alignment: .leading, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack { Text(AuthCopy.interface("AI avatar", language: language)).font(.system(size: 14, weight: .semibold)); Spacer(minLength: 4); statusBadge }
                        Text(AuthCopy.interface("Choose an avatar image, up to 2 MB", language: language))
                            .font(.system(size: 11)).foregroundStyle(subtle)
                    }
                    let photosTitle = AuthCopy.interface("Photos", language: language)
                    let isLocked = locked
                    HStack(spacing: 8) {
                        PhotosPicker(selection: $avatarPhoto, matching: .images) {
                            AIPillLabel(title: photosTitle, icon: "photo", enabled: !isLocked)
                        }.disabled(isLocked)
                        Button { importAvatar = true } label: {
                            AIPillLabel(title: AuthCopy.interface("PreferencesViews.Choose file", language: language), icon: "folder", enabled: !locked)
                        }.disabled(locked)
                    }
                }
                Spacer(minLength: 0)
            }.padding(16)

            if let data = avatarData {
                hairline
                HStack(spacing: 8) {
                    Text(AuthCopy.interface("Unsaved preview", language: language)).font(.system(size: 11.5, weight: .medium)).foregroundStyle(TerminalTheme.accent)
                    Spacer(minLength: 4)
                    Button { avatarData = nil } label: { AIPillLabel(title: AuthCopy.interface("inline.PreferencesViews.Discard", language: language), enabled: true) }
                    let canSaveAvatar = !locked && avatarRevision == model.ai["revision"].text
                    Button {
                        Task { if await model.saveAIPreference(["action": .string("avatar"), "image": .string(data.base64EncodedString())], revision: avatarRevision) { avatarData = nil; loadName() } }
                    } label: { AIPillLabel(title: AuthCopy.interface("Save avatar", language: language), icon: "checkmark", primary: true, enabled: canSaveAvatar) }
                    .disabled(!canSaveAvatar)
                }.padding(.horizontal, 16).padding(.vertical, 11).background(TerminalTheme.accent.opacity(0.05))
            }

            hairline

            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(AuthCopy.interface("AI name", language: language)).font(.system(size: 12, weight: .medium)).foregroundStyle(subtle)
                    Spacer()
                    Text("\(name.unicodeScalars.count)/32")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(name.unicodeScalars.count > 32 ? TerminalTheme.error : subtle)
                }
                HStack(spacing: 8) {
                    TextField(AuthCopy.interface("AI name", language: language), text: $name)
                        .font(.system(size: 14, weight: .medium))
                        .padding(.horizontal, 12).frame(minHeight: 40)
                        .background(TerminalTheme.background.opacity(0.85), in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(border, lineWidth: 0.75))
                        .accessibilityIdentifier("ai.settings.name")
                    Button {
                        Task { if await model.saveAIPreference(["action": .string("name"), "name": .string(trimmedName)], revision: revision) { loadName() } }
                    } label: { AIPillLabel(title: AuthCopy.interface("Save", language: language), primary: true, enabled: canSaveName).frame(minHeight: 40) }
                    .disabled(!canSaveName)
                }
            }.padding(16)
        }
    }

    private var historyCard: some View {
        card {
            let threads = model.recentAIThreads
            if threads.isEmpty {
                HStack(spacing: 10) {
                    Image(systemName: "bubble.left").font(.system(size: 14)).foregroundStyle(subtle)
                    Text(AuthCopy.interface("No conversation history yet.", language: language)).font(.system(size: 13)).foregroundStyle(subtle)
                }.padding(16)
            } else {
                ForEach(Array(threads.enumerated()), id: \.element.turnID) { index, thread in
                    let isMain = thread["id"] == model.ai["main_thread"]
                    let isCurrent = thread["id"] == model.ai["thread"]
                    Button { openHistory(thread["id"].text, nil) } label: {
                        HStack(spacing: 12) {
                            Image(systemName: isMain ? "sparkles" : "bubble.left")
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(isMain ? TerminalTheme.accent : subtle)
                                .frame(width: 20)
                            VStack(alignment: .leading, spacing: 4) {
                                HStack(spacing: 6) {
                                    Text(thread["title"].text.nonempty ?? AuthCopy.interface("Untitled conversation", language: language))
                                        .font(.system(size: 13.5, weight: isCurrent ? .semibold : .regular))
                                        .lineLimit(1).truncationMode(.tail)
                                    if isMain {
                                        Text(AuthCopy.interface("MAIN", language: language))
                                            .font(.system(size: 10, weight: .medium, design: .monospaced))
                                            .foregroundStyle(TerminalTheme.accent)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(TerminalTheme.accent.opacity(0.12), in: Capsule())
                                    }
                                }
                            }
                            Spacer(minLength: 8)
                            if isCurrent {
                                Image(systemName: "checkmark.circle.fill").font(.system(size: 14)).foregroundStyle(TerminalTheme.accent)
                            }
                            Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold)).foregroundStyle(subtle)
                        }
                        .padding(.horizontal, 16).padding(.vertical, 13).frame(minHeight: 50).contentShape(Rectangle())
                    }.disabled(model.busy)
                    if index < threads.count - 1 { hairline.padding(.leading, 48) }
                }
            }
        }
    }

    @State private var editingRules = false
    @State private var rulesEnabled = false
    @State private var rulesDraft = ""

    private var rulesCard: some View {
        card {
            if model.ai["personal_rules"] != .null {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: "doc.text").font(.system(size: 14)).foregroundStyle(TerminalTheme.accent).padding(.top, 2)
                        Text(model.ai["personal_rules"]["text"].text.nonempty ?? AuthCopy.interface("No personal rules yet.", language: language))
                            .font(.system(size: 13)).foregroundStyle(model.ai["personal_rules"]["text"].text.nonempty == nil ? subtle : TerminalTheme.ink)
                        Spacer(minLength: 8)
                        Button {
                            rulesEnabled = model.ai["personal_rules"]["enabled"].flag
                            rulesDraft = model.ai["personal_rules"]["text"].text
                            editingRules.toggle()
                        } label: {
                            Text(editingRules ? AuthCopy.interface("Cancel", language: language) : AuthCopy.interface("Edit", language: language))
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(TerminalTheme.accent)
                        }
                        .disabled(locked)
                    }
                    if editingRules {
                        GuDuuToggle(AuthCopy.interface("Enable personal rules", language: language), isOn: $rulesEnabled)
                            .font(.system(size: 13))
                        TextField(AuthCopy.interface("Enter personal rules for Main AI…", language: language), text: $rulesDraft, axis: .vertical)
                            .lineLimit(3...6)
                            .font(.system(size: 13))
                            .padding(10)
                            .background(TerminalTheme.background, in: RoundedRectangle(cornerRadius: 8))
                        Button {
                            let rev = model.ai["revision"].text
                            let trimmed = rulesDraft.trimmingCharacters(in: .whitespacesAndNewlines)
                            Task {
                                let ok = await model.saveAIPreference([
                                    "action": .string("rules_save"),
                                    "enabled": .bool(rulesEnabled && !trimmed.isEmpty),
                                    "text": .string(trimmed),
                                ], revision: rev)
                                if ok { editingRules = false }
                            }
                        } label: {
                            Text(AuthCopy.interface("Save rules", language: language))
                                .font(.system(size: 12.5, weight: .semibold))
                                .padding(.horizontal, 14).padding(.vertical, 7)
                                .background(TerminalTheme.accent, in: Capsule())
                                .foregroundStyle(TerminalTheme.buttonInk)
                        }
                        .disabled(locked || (rulesEnabled && rulesDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
                    }
                }.padding(16)
            }
            let standing = model.ai["standing_rules"].items
            if !standing.isEmpty {
                if model.ai["personal_rules"] != .null { hairline }
                ForEach(Array(standing.enumerated()), id: \.element.turnID) { index, item in
                    Text(item["content"].text).font(.system(size: 12.5)).foregroundStyle(subtle)
                        .padding(.horizontal, 16).padding(.vertical, 12)
                    if index < standing.count - 1 { hairline.padding(.leading, 16) }
                }
            }
        }
    }

    private var modelControls: some View {
        let controls = model.ai["model_controls"]
        let isAuto = model.ai["settings"]["source"].text == "platform" && model.ai["settings"]["selection"].text != "manual"
        let routeLabel = isAuto
            ? AuthCopy.interface("GuDuu selects the model automatically", language: language)
            : AuthCopy.interface("Current model: ", language: language) + (controls["selected_name"].text.nonempty ?? model.ai["settings"]["platform_model"].text.nonempty ?? model.ai["settings"]["model"].text)
        return card {
            HStack(spacing: 12) {
                Image(systemName: "sparkles").font(.system(size: 16, weight: .medium)).foregroundStyle(TerminalTheme.accent).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    Text(AuthCopy.interface("Enable personal AI", language: language)).font(.system(size: 14, weight: .medium))
                    Text(routeLabel).font(.system(size: 11.5)).foregroundStyle(subtle)
                }
                Spacer(minLength: 8)
                GuDuuToggle("", isOn: Binding(get: { model.ai["settings"]["enabled"].flag }, set: { enabled in
                    if enabled { saveEnabled(true) } else { confirm("disable") }
                })).switchOnly().disabled(locked || model.ai["settings"]["enabled"] == .null)
            }.padding(16)

            hairline

            if controls == .null {
                HStack(spacing: 10) {
                    Image(systemName: "slider.horizontal.3").font(.system(size: 13)).foregroundStyle(subtle).frame(width: 22)
                    Text(AuthCopy.interface("inline.PreferencesViews.Model selection is not enabled by the server.", language: language))
                        .font(.system(size: 12.5)).foregroundStyle(subtle)
                }.padding(.horizontal, 16).padding(.vertical, 13)
            } else {
                if controls["unified"].flag {
                    HStack(spacing: 10) {
                        Image(systemName: "checkmark.seal").font(.system(size: 14)).foregroundStyle(TerminalTheme.accent).frame(width: 22)
                        Text(AuthCopy.interface("inline.PreferencesViews.Automatic model selection under your plan", language: language)).font(.system(size: 13)).foregroundStyle(subtle)
                    }.padding(.horizontal, 16).padding(.vertical, 13)
                } else {
                    HStack {
                        Text(AuthCopy.interface("Model preference", language: language)).font(.system(size: 12, weight: .medium)).foregroundStyle(subtle)
                        Spacer()
                        Button { Task { await model.loadAIModels(); loadName() } } label: {
                            AIPillLabel(title: AuthCopy.interface("Load models", language: language), icon: "arrow.triangle.2.circlepath", enabled: !locked)
                        }.disabled(locked)
                    }.padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 8)

                    let autoSelected = model.ai["settings"]["selection"].text != "manual"
                    Button { chooseModel(nil) } label: {
                        HStack(spacing: 10) {
                            Image(systemName: autoSelected ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(autoSelected ? TerminalTheme.accent : subtle)
                            Text(AuthCopy.interface("Automatic", language: language)).font(.system(size: 13.5, weight: autoSelected ? .medium : .regular))
                            Spacer()
                        }.padding(.horizontal, 16).padding(.vertical, 11).contentShape(Rectangle())
                    }.disabled(locked)

                    ForEach(model.availableAIModels, id: \.turnID) { item in
                        let selected = !autoSelected && model.ai["settings"]["platform_model"] == item["id"]
                        hairline.padding(.leading, 42)
                        Button { chooseModel(item) } label: {
                            HStack(spacing: 10) {
                                Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                                    .foregroundStyle(selected ? TerminalTheme.accent : subtle)
                                Text(item["name"].text).font(.system(size: 13.5, weight: selected ? .medium : .regular))
                                Spacer()
                            }.padding(.horizontal, 16).padding(.vertical, 11).contentShape(Rectangle())
                        }.disabled(locked)
                    }

                    ForEach(["opus", "fable"], id: \.self) { pool in
                        hairline
                        HStack {
                            Text(AuthCopy.interface("Allow automatic ", language: language) + pool.capitalized).font(.system(size: 13.5))
                            Spacer()
                            GuDuuToggle("", isOn: Binding(get: { controls["auto_premium_pools"].items.contains(.string(pool)) }, set: { enabled in
                                if enabled && pool == "fable" && model.needsAIDataNotice { openDataNotice(); return }
                                var values = Set(controls["auto_premium_pools"].items.map(\.text)); if enabled { values.insert(pool) } else { values.remove(pool) }
                                mutate(["action": .string("model_preferences"), "selection": model.ai["settings"]["selection"], "platform_model": model.ai["settings"]["platform_model"], "auto_premium_pools": .array(values.sorted().map(NodeJSON.string))])
                            })).switchOnly().disabled(locked)
                        }.padding(.horizontal, 16).padding(.vertical, 11)
                    }
                }
            }

            let notice = model.ai["ai_data_notice"]
            if !notice["policy_version"].text.isEmpty {
                let accepted = notice["accepted"].flag
                hairline
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(AuthCopy.interface("GuDuu AI data", language: language)).font(.system(size: 13, weight: .medium))
                        Text(AuthCopy.interface(accepted ? "Agreed" : "Not agreed yet", language: language))
                            .font(.system(size: 11, design: .monospaced)).foregroundStyle(accepted ? TerminalTheme.accent : subtle)
                    }
                    Spacer()
                    Button {
                        if accepted { withdrawingConsent = notice["policy_version"] } else { openDataNotice() }
                    } label: {
                        AIPillLabel(title: AuthCopy.interface(accepted ? "Withdraw" : "Review notice", language: language),
                                    destructive: accepted, enabled: !locked)
                    }.disabled(locked).accessibilityIdentifier("ai.data.settings")
                }.padding(16)
                .actionConfirmation(.withdrawAIDataConsent, language: language, item: $withdrawingConsent, busy: locked) { policy in
                    mutate(["action": .string("ai_data_consent"), "accepted": .bool(false), "policy_version": policy])
                }
            }
        }
    }

    private var memorySection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HistoryRecallSettingsView(model: model, language: language)
            if !model.ai["runtime"]["memory"].flag {
                card(padding: 16) {
                    Text(AuthCopy.interface("Memory service is currently unavailable.", language: language)).font(.system(size: 13)).foregroundStyle(subtle)
                }
            } else {
                card {
                    HStack(spacing: 12) {
                        Image(systemName: "lightbulb").font(.system(size: 15, weight: .medium)).foregroundStyle(TerminalTheme.accent).frame(width: 22)
                        Text(memoryPreferenceTitle).font(.system(size: 13.5, weight: .medium))
                        Spacer(minLength: 8)
                        GuDuuToggle(memoryPreferenceTitle, isOn: Binding(get: { memoryExtractionEnabled }, set: { enabled in
                            if enabled { mutate(["action": .string("memory_preferences"), "enabled": .bool(true)]) } else { confirm("suggestions") }
                        })).switchOnly().disabled(locked || !model.ai["runtime"]["memory"].flag)
                    }.padding(16)
                    hairline
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "info.circle").font(.system(size: 12)).foregroundStyle(subtle).padding(.top, 2)
                        Text(automaticMemorySaving ? AuthCopy.interface("Automatically saves explicit lasting preferences and context without individual confirmation. Edit, pause or delete anytime; chat history is retained.", language: language) : AuthCopy.interface("Your AI suggests memories from chats. Each suggestion is added to memory only after you review and save it.", language: language))
                            .font(.system(size: 11.5)).foregroundStyle(subtle)
                    }.padding(.horizontal, 16).padding(.vertical, 12)
                }

                if let id = memoryID {
                    memoryEditorCard(id)
                } else if let selected = model.ai["memories"].items.first(where: { $0["id"].text == selectedMemoryID }) {
                    memoryDetailCard(selected)
                } else {
                    memoryOverview
                    let suggestions = model.ai["memory_suggestions"].items
                    ForEach(suggestions, id: \.turnID) { item in
                        card(padding: 16) {
                            HStack {
                                Text("$ suggestion").font(.system(size: 10.5, weight: .semibold, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                                Spacer()
                                Text(AuthCopy.interface("Pending suggestion", language: language)).font(.system(size: 11)).foregroundStyle(subtle)
                            }.padding(.bottom, 8)
                            Text(item["content"].text).font(.system(size: 13.5)).padding(.bottom, 12)
                            HStack(spacing: 8) {
                                Spacer()
                                Button { deleteID = item["id"].text; confirm("reject") } label: {
                                    AIPillLabel(title: AuthCopy.interface("inline.PreferencesViews.Reject", language: language), icon: "xmark", destructive: true, enabled: !locked)
                                }.disabled(locked)
                                Button { edit(item); memorySuggestion = true } label: {
                                    AIPillLabel(title: AuthCopy.interface("Review & save", language: language), icon: "checkmark", primary: true, enabled: !locked)
                                }.disabled(locked)
                            }
                        }
                    }

                    let canAdd = !locked && memoryHasCapacity
                    Button { edit(nil); memorySuggestion = false } label: {
                        HStack(spacing: 8) {
                            Image(systemName: "plus.circle.fill").font(.system(size: 15)).foregroundStyle(TerminalTheme.accent)
                            Text(AuthCopy.interface("Add memory", language: language)).font(.system(size: 13.5, weight: .medium))
                            Spacer()
                            Text(memoryCapacityLabel).font(.system(size: 11, design: .monospaced)).foregroundStyle(subtle)
                        }
                        .padding(.horizontal, 16).frame(minHeight: 46)
                        .background(TerminalTheme.panel.opacity(0.62), in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(TerminalTheme.accent.opacity(0.32), lineWidth: 0.75))
                        .opacity(canAdd ? 1 : 0.45)
                        .contentShape(Rectangle())
                    }.disabled(!canAdd)

                    memoryLibraryTools
                    ForEach(filteredMemories, id: \.turnID) { item in
                        memoryItemCard(item)
                    }
                    if filteredMemories.isEmpty {
                        Text(AuthCopy.interface("No matching memories", language: language))
                            .font(.system(size: 13)).foregroundStyle(subtle).padding(.vertical, 12)
                    }
                }
            }
        }
    }

    private var filteredMemories: [NodeJSON] {
        let query = memoryQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        return model.ai["memories"].items.filter { item in
            let active = item["enabled"].flag && !item["expired"].flag
            let matches = memoryFilter == "all" || (memoryFilter == "active" ? active : !active)
            return matches && (query.isEmpty || item["content"].text.localizedCaseInsensitiveContains(query)
                || memorySummary(item).localizedCaseInsensitiveContains(query))
        }
    }
    private var memoryExportText: String {
        let entries = model.ai["memories"].items.map { item in
            let status = item["expired"].flag ? AuthCopy.interface("Expired", language: language) : item["enabled"].flag ? AuthCopy.interface("Active", language: language) : AuthCopy.interface("Paused", language: language)
            return "## " + memorySummary(item) + "\n\n" + status + "\n\n" + item["content"].text
        }
        return "# GuDuu · " + AuthCopy.interface("Memories", language: language) + "\n\n" + entries.joined(separator: "\n\n---\n\n")
    }
    private var memoryLibraryTools: some View {
        VStack(spacing: 12) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass").foregroundStyle(subtle)
                TextField(AuthCopy.interface("Search memories", language: language), text: $memoryQuery)
                    .accessibilityIdentifier("ai.memory.search")
                if !memoryQuery.isEmpty {
                    Button { memoryQuery = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .accessibilityLabel(AuthCopy.interface("Clear search", language: language))
                }
            }.font(.system(size: 14)).padding(12)
                .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            GuDuuSegmented(AuthCopy.interface("Memory status", language: language), selection: $memoryFilter, options: [
                ("all", AuthCopy.interface("All", language: language)), ("active", AuthCopy.interface("Active", language: language)), ("inactive", AuthCopy.interface("Inactive", language: language))])
            HStack {
                Text("\(filteredMemories.count) " + AuthCopy.interface("inline.PreferencesViews.memories", language: language)).font(.system(size: 12)).foregroundStyle(subtle)
                Spacer()
                ShareLink(item: memoryExportText) {
                    Label(AuthCopy.interface("Export all memory text", language: language), systemImage: "square.and.arrow.up")
                        .font(.system(size: 12))
                }.disabled(model.ai["memories"].items.isEmpty)
            }
        }.padding(.vertical, 4)
    }

    private var automaticMemorySaving: Bool { model.ai["memory_preferences"]["automatic"].flag }
    private var memoryPreferenceTitle: String {
        automaticMemorySaving ? AuthCopy.interface("Automatically remember key details", language: language)
            : AuthCopy.interface("Suggest memories from chats", language: language)
    }

    private var memoryExtractionEnabled: Bool {
        let value = model.ai["memory_preferences"]["enabled"]
        if value != .null { return value.flag }
        return model.ai["suggestions_enabled"] == .null ? true : model.ai["suggestions_enabled"].flag
    }
    private var memoryHasCapacity: Bool {
        let capacity = model.ai["memory_capacity"]
        return capacity == .null || capacity["limit"] == .null || Int(capacity["used"].number) < Int(capacity["limit"].number)
    }
    private var memoryCapacityLabel: String {
        let count = model.ai["memories"].items.count
        let capacity = model.ai["memory_capacity"]
        guard capacity != .null else { return "\(count) " + AuthCopy.interface("inline.PreferencesViews.memories.54d8f99d", language: language) }
        return capacity["limit"] == .null ? "\(count) · " + AuthCopy.interface("inline.PreferencesViews.No count limit", language: language) : "\(count) / \(Int(capacity["limit"].number))"
    }
    private func memorySummary(_ item: NodeJSON) -> String {
        if let summary = item["summary"].text.nonempty { return summary }
        let text = item["content"].text.replacingOccurrences(of: "\n", with: " ")
        return String(text.prefix(60)) + (text.count > 60 ? "…" : "")
    }
    private func memoryItemCard(_ item: NodeJSON) -> some View {
        Button { selectedMemoryID = item["id"].text } label: {
            card(padding: 16) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(memorySummary(item)).font(.system(size: 14, weight: .medium)).lineLimit(2).multilineTextAlignment(.leading)
                        HStack(spacing: 6) {
                            Circle().fill(item["enabled"].flag ? TerminalTheme.accent : subtle).frame(width: 5, height: 5)
                            Text(item["expired"].flag ? AuthCopy.interface("Expired", language: language) : item["enabled"].flag ? AuthCopy.interface("Active", language: language) : AuthCopy.interface("Paused", language: language))
                            Text("·")
                            Text(item["source"].text == "chat" || item["source"].text == "confirmed_suggestion" ? AuthCopy.interface("From chat", language: language) : AuthCopy.interface("Added manually", language: language))
                        }.font(.system(size: 11)).foregroundStyle(subtle)
                    }
                    Spacer(minLength: 4)
                    Image(systemName: "chevron.right").font(.system(size: 12)).foregroundStyle(subtle)
                }
            }
        }.buttonStyle(.plain).accessibilityIdentifier("ai.memory.detail." + item["id"].text)
    }
    private func memoryDetailCard(_ item: NodeJSON) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Button { selectedMemoryID = nil } label: { Label(AuthCopy.interface("All memories", language: language), systemImage: "chevron.left").font(.system(size: 13)).frame(minHeight: 44) }
            card(padding: 16) {
                Text(AuthCopy.interface("Summary", language: language)).font(.system(size: 12)).foregroundStyle(subtle).padding(.bottom, 8)
                Text(memorySummary(item)).font(.system(size: 16, weight: .semibold)).padding(.bottom, 18)
                Text(AuthCopy.interface("Full memory", language: language)).font(.system(size: 12)).foregroundStyle(subtle).padding(.bottom, 8)
                Text(item["content"].text).font(.system(size: 14)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                let origin = HomeModel.memoryOrigin(item, snapshot: model.ai)
                if origin["kind"].text == "conversation" {
                    let threadID = origin["thread"].text
                    let title = model.ai["threads"].items.first { $0["id"].text == threadID }?["title"].text
                    Button { openHistory(threadID, origin["turn"].text) } label: {
                        HStack(spacing: 10) {
                            Image(systemName: "bubble.left")
                            VStack(alignment: .leading, spacing: 3) {
                                Text(AuthCopy.interface("Open source conversation", language: language))
                                if let title = title?.nonempty { Text(title).font(.caption).lineLimit(1) }
                            }
                            Spacer()
                            Image(systemName: "chevron.right").font(.caption)
                        }
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(TerminalActionStyle())
                    .disabled(model.busy || model.sendingBatch || model.attachmentBusy)
                    .accessibilityIdentifier("ai.memory.openSource")
                    Text(AuthCopy.interface("Source record", language: language) + " · " + origin["turn"].text)
                        .font(.caption).foregroundStyle(subtle).textSelection(.enabled)
                } else if origin["kind"].text == "import" {
                    Text(AuthCopy.interface("Import record", language: language) + " · " + origin["record"].text)
                        .font(.caption).foregroundStyle(subtle).textSelection(.enabled)
                } else if origin["kind"].text == "manual" {
                    Text(AuthCopy.interface("Entered manually", language: language)).font(.caption).foregroundStyle(subtle)
                } else if origin["kind"].text == "unavailable" {
                    Text(AuthCopy.interface("Source record unavailable", language: language)).font(.caption).foregroundStyle(subtle)
                }
                if let evidence = item["evidence"].text.nonempty {
                    Text(AuthCopy.interface("Source excerpt", language: language)).font(.system(size: 12)).foregroundStyle(subtle).padding(.top, 18).padding(.bottom, 8)
                    Text(evidence).font(.system(size: 13)).foregroundStyle(subtle).textSelection(.enabled)
                }
                hairline.padding(.vertical, 16)
                Text(item["enabled"].flag ? AuthCopy.interface("Active", language: language) : AuthCopy.interface("Paused", language: language)).font(.system(size: 12)).foregroundStyle(subtle)
                if item["updated"].number > 0 {
                    Text(Date(timeIntervalSince1970: item["updated"].number).formatted(date: .abbreviated, time: .shortened)).font(.system(size: 12)).foregroundStyle(subtle).padding(.top, 4)
                }
                if item["expires_at"] != .null {
                    Text(AuthCopy.interface("Expires: ", language: language) + Date(timeIntervalSince1970: item["expires_at"].number).formatted(date: .abbreviated, time: .omitted)).font(.system(size: 12)).foregroundStyle(subtle).padding(.top, 4)
                }
                HStack {
                    Button { edit(item); memorySuggestion = false } label: { AIPillLabel(title: AuthCopy.interface("inline.PreferencesViews.Edit", language: language), icon: "pencil", enabled: !locked) }
                    Spacer()
                    Button { deleteID = item["id"].text; confirm("delete") } label: { AIPillLabel(title: AuthCopy.interface("Delete", language: language), icon: "trash", destructive: true, enabled: !locked) }
                }.padding(.top, 18).disabled(locked)
            }
        }
    }

    @ViewBuilder private var memoryOverview: some View {
        let overview = model.ai["memory_overview"]
        let records = model.ai["memories"].items
        ForEach(overview["profiles"].items.indices, id: \.self) { index in
            let profile = overview["profiles"].items[index]
            card(padding: 16) {
                GuDuuDisclosure {
                    ForEach(profile["ids"].items.map(\.text), id: \.self) { id in
                        if let item = records.first(where: { $0["id"].text == id }) {
                            Text(item["profile"]["field"].text).font(.caption).foregroundStyle(subtle)
                            memoryItemCard(item)
                        }
                    }
                } label: {
                    Label(profile["name"].text, systemImage: profile["kind"].text == "group" ? "person.3" : "person")
                }
            }
        }
        if !overview["review"].items.isEmpty {
            card(padding: 16) {
                GuDuuDisclosure(AuthCopy.interface("Memories to review", language: language)) {
                    ForEach(overview["review"].items.indices, id: \.self) { index in
                        let finding = overview["review"].items[index]
                        let reason = finding["reason"].text
                        Text(reason == "expired" ? AuthCopy.interface("Expired", language: language) : reason == "expiring" ? AuthCopy.interface("Expires within seven days", language: language) : AuthCopy.interface("Review entries in the same field", language: language))
                        ForEach(finding["ids"].items.map(\.text), id: \.self) { id in
                            if let item = records.first(where: { $0["id"].text == id }) { memoryItemCard(item) }
                        }
                    }
                }
            }
        }
    }

    private func memoryEditorCard(_ id: String) -> some View {
        let validText = !memoryText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && memoryText.unicodeScalars.count <= 500
        let profileValid = profileKind.isEmpty || [profileName, profileField].allSatisfy { (1...80).contains($0.trimmingCharacters(in:.whitespacesAndNewlines).unicodeScalars.count) }
        let canSave = !locked && validText && profileValid && memoryRevision == model.ai["revision"].text && (!expiryEnabled || expiryDate > Date())
        return card(padding: 16) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("$ memory_editor").font(.system(size: 11, weight: .semibold, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                    Spacer()
                    Text("\(memoryText.unicodeScalars.count)/500")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(memoryText.unicodeScalars.count > 500 ? TerminalTheme.error : subtle)
                }
                TextField(AuthCopy.interface("Memory content", language: language), text: $memoryText, axis: .vertical)
                    .lineLimit(3...8)
                    .padding(10)
                    .background(TerminalTheme.background.opacity(0.85), in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(border, lineWidth: 0.75))
                    .accessibilityIdentifier("ai.memory.content")

                VStack(spacing: 10) {
                    if model.ai["memory_overview"] != .null {
                        GuDuuPicker(AuthCopy.interface("File under", language: language), selection: $profileKind,
                                    options: [("", AuthCopy.interface("General memory", language: language)), ("person", AuthCopy.interface("Person", language: language)), ("group", AuthCopy.interface("Group", language: language))], showsTitle: true)
                        if !profileKind.isEmpty {
                            TextField(AuthCopy.interface("Name", language: language), text:$profileName)
                            TextField(AuthCopy.interface("Field (e.g. relationship, background or interaction)", language: language), text:$profileField)
                        }
                    }
                    GuDuuToggle(AuthCopy.interface("Enable this memory", language: language), isOn: $memoryEnabled)
                    GuDuuToggle(AuthCopy.interface("Pin memory", language: language), isOn: $memoryPinned)
                    GuDuuToggle(AuthCopy.interface("Set expiration", language: language), isOn: $expiryEnabled)
                    if expiryEnabled {
                        GuDuuDatePicker(AuthCopy.interface("Expires", language: language), selection: $expiryDate, in: Date().addingTimeInterval(60)...)
                            .font(.system(size: 13))
                    }
                }.font(.system(size: 13.5))

                let others = model.ai["memories"].items.filter { $0["id"].text != id }
                if !others.isEmpty {
                    GuDuuDisclosure(AuthCopy.interface("Resolve similar or conflicting memories", language: language)) {
                        VStack(alignment: .leading, spacing: 8) {
                            GuDuuToggle(AuthCopy.interface("Keep existing memories as well", language: language), isOn: $keepBoth)
                                .onChange(of: keepBoth) { _, v in if v { replacements.removeAll() } }
                            ForEach(others, id: \.turnID) { other in
                                GuDuuToggle(AuthCopy.interface("Replace: ", language: language) + other["content"].text, isOn: Binding(get: { replacements.contains(other["id"].text) }, set: { selected in
                                    if selected { keepBoth = false; replacements.insert(other["id"].text) } else { replacements.remove(other["id"].text) }
                                }))
                            }
                        }.font(.system(size: 12.5)).padding(.top, 8)
                    }.font(.system(size: 13, weight: .medium))
                }

                if memoryRevision != model.ai["revision"].text {
                    noticeBanner(AuthCopy.interface("Preferences changed elsewhere. Cancel and reopen before saving.", language: language),
                                 icon: "exclamationmark.triangle.fill", tint: TerminalTheme.error)
                }

                HStack(spacing: 8) {
                    Spacer()
                    Button { memoryID = nil } label: { AIPillLabel(title: AuthCopy.interface("inline.PreferencesViews.Cancel", language: language), enabled: true) }
                    Button {
                        if replacements.isEmpty { saveMemory(id) } else { confirmationRevision = memoryRevision; confirmation = "replace" }
                    } label: { AIPillLabel(title: AuthCopy.interface("Save memory", language: language), icon: "checkmark", primary: true, enabled: canSave) }
                    .disabled(!canSave)
                }
            }
        }
    }
}
