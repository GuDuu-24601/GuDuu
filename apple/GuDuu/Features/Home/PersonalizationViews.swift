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

/// Edits a single revision-checked account section; never stores account data in global defaults.
struct NativePersonalizationEditor: View {
    let model: HomeModel
    let language: String
    @State private var style: [String: NodeJSON] = [:]
    @State private var revision = ""
    @State private var baseline: NodeJSON = .null
    @State private var saving = false
    private var supported: Bool { model.ai["personalization_supported"].flag }
    private var locked: Bool { !supported || saving || model.busy || model.chatRunning || model.preferencesUnknown || model.aiError != nil }
    private var value: NodeJSON { .object(style) }
    private var dirty: Bool { value != baseline }
    private func l(_ zh: String, _ en: String, _ ja: String, _ ko: String) -> String {
        language.hasPrefix("zh") ? zh : language == "ja" ? ja : language == "ko" ? ko : en
    }
    private var title: String {
        AuthCopy.interface("Communication style", language: language)
    }
    private func load() {
        revision = model.ai["revision"].text
        baseline = model.ai["personalization"]["style"]
        style = baseline.dictionary
        if baseline == .null {
            style = ["tone": .string("natural"), "detail": .string("adaptive"), "initiative": .string("balanced")]
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(title).font(.system(size: 24, weight: .semibold))
            if !supported {
                Text(AuthCopy.interface("This node needs an update to save personalization. Memory and personal rules remain available.", language: language))
                    .font(.system(size: 13)).foregroundStyle(.secondary)
            }
            styleFields
            if let notice = model.preferenceNotice {
                Text(notice).font(.system(size: 12)).foregroundStyle(TerminalTheme.accent)
            }
            if supported && revision != model.ai["revision"].text && dirty {
                Text(AuthCopy.interface("Settings changed elsewhere. Reload before editing.", language: language))
                    .font(.system(size: 12)).foregroundStyle(TerminalTheme.error)
            }
            HStack {
                Button {
                    Task { await model.reviewAIPreferences(); load() }
                } label: { Label(AuthCopy.interface("PersonalizationViews.Reload", language: language), systemImage: "arrow.clockwise") }
                    .disabled(saving || model.busy)
                Spacer()
                Button {
                    saving = true
                    let submitted = value; let version = revision
                    Task {
                        if await model.saveAIPreference(["action": .string("personalization_save"), "section": .string("style"), "value": submitted], revision: version) { load() }
                        saving = false
                    }
                } label: {
                    Text(saving ? AuthCopy.interface("Saving…", language: language) : AuthCopy.interface("Save", language: language))
                        .font(.system(size: 14, weight: .semibold)).padding(.horizontal, 22).frame(minHeight: 44)
                        .background(TerminalTheme.button, in: Capsule()).foregroundStyle(TerminalTheme.buttonInk)
                }.disabled(locked || !dirty || revision != model.ai["revision"].text)
                    .opacity(locked || !dirty || revision != model.ai["revision"].text ? 0.4 : 1)
                    .accessibilityIdentifier("personalization.save")
            }.font(.system(size: 13)).padding(.top, 4)
        }
        .task { load() }
        .onChange(of: model.ai["revision"].text) { _, _ in if !dirty { load() } }
    }
    private func styleBinding(_ key: String, _ fallback: String) -> Binding<String> {
        Binding(get: { style[key]?.text ?? fallback }, set: { style[key] = .string($0) })
    }
    private var styleFields: some View {
        VStack(alignment: .leading, spacing: 16) {
            GuDuuPicker(AuthCopy.interface("Tone", language: language), selection: styleBinding("tone", "natural"),
                        options: [("natural", AuthCopy.interface("Natural", language: language)), ("warm", AuthCopy.interface("Warm", language: language)), ("direct", AuthCopy.interface("Direct", language: language))], showsTitle: true)
            GuDuuPicker(AuthCopy.interface("Detail", language: language), selection: styleBinding("detail", "adaptive"),
                        options: [("adaptive", AuthCopy.interface("Adaptive", language: language)), ("concise", AuthCopy.interface("Concise", language: language)), ("thorough", AuthCopy.interface("Thorough", language: language))], showsTitle: true)
            GuDuuPicker(AuthCopy.interface("Suggestions in replies", language: language), selection: styleBinding("initiative", "balanced"),
                        options: [("balanced", AuthCopy.interface("Balanced", language: language)), ("on_request", AuthCopy.interface("When asked", language: language)), ("suggest", AuthCopy.interface("Offer suggestions", language: language))], showsTitle: true)
            Group {
                GuDuuPicker(AuthCopy.interface("Emoji", language: language), selection: styleBinding("emoji", "adaptive"),
                            options: [("adaptive", AuthCopy.interface("PersonalizationViews.Adaptive", language: language)), ("none", AuthCopy.interface("PersonalizationViews.None", language: language)), ("more", AuthCopy.interface("More", language: language))], showsTitle: true)
                GuDuuPicker(AuthCopy.interface("Headings and lists", language: language), selection: styleBinding("structure", "adaptive"),
                            options: [("adaptive", AuthCopy.interface("PersonalizationViews.Adaptive.bd15d4bb", language: language)), ("prose", AuthCopy.interface("Paragraphs", language: language)), ("structured", AuthCopy.interface("Structured", language: language))], showsTitle: true)
            }.disabled(model.ai["personalization_style_version"].number < 2)
            Text(AuthCopy.interface("Changes replies only; does not enable notifications or authorize actions.", language: language))
                .font(.system(size: 12)).foregroundStyle(.secondary)
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 16)).disabled(locked)
    }
}


struct NativeRoomMemorySection: View {
    let model: HomeModel
    let roomID: String
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var editing: String?
    @State private var text = ""
    @State private var deleting: String?
    private func t(_ zh: String, _ en: String) -> String { language.hasPrefix("zh") ? zh : AuthCopy.text(en, language: language) }
    private var snapshot: NodeJSON { model.roomMemories[roomID] ?? .null }
    private var locked: Bool { snapshot == .null || model.roomMemoryBusy.contains(roomID) }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(AuthCopy.interface("Conversation memory", language: language)).font(.headline)
            Text(AuthCopy.interface("inline.PersonalizationViews.Remembers lasting details from your own messages for this conversation only. Does not merge into main AI memory or reply to other people for you.", language: language))
                .font(.caption).foregroundStyle(.secondary)
            if !model.ai["runtime"]["room_memory"].flag {
                Text(AuthCopy.interface("Conversation memory is not available on this node yet.", language: language)).font(.caption).foregroundStyle(.secondary)
            } else {
                GuDuuToggle(AuthCopy.interface("Remember automatically", language: language), isOn: Binding(get: { snapshot["enabled"].flag }, set: { enabled in
                    Task { await model.updateRoomMemory(roomID, fields:["action":.string("room_memory_preferences"),"enabled":.bool(enabled)]) }
                })).disabled(locked)
                if let error = model.roomMemoryErrors[roomID] { Text(error).font(.caption).foregroundStyle(.secondary) }
                if snapshot == .null { Button(AuthCopy.interface("Load memories", language: language)) { Task { await model.refreshRoomMemories(roomID) } } }
                ForEach(snapshot["memories"].items, id: \.turnID) { item in
                    VStack(alignment: .leading, spacing: 10) {
                        if editing == item["id"].text {
                            TextField(AuthCopy.interface("Memory content", language: language), text: $text, axis: .vertical).lineLimit(3...8)
                            HStack {
                                Button(AuthCopy.interface("Cancel", language: language)) { editing = nil }
                                Spacer()
                                Button(AuthCopy.interface("Save", language: language)) {
                                    Task {
                                        await model.updateRoomMemory(roomID, fields:["action":.string("room_memory_save"),"id":item["id"],"content":.string(text),"enabled":item["enabled"]])
                                        if model.roomMemoryErrors[roomID] == nil { editing = nil }
                                    }
                                }.disabled(text.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || text.count > 500)
                            }
                        } else {
                            Text(item["content"].text).font(.subheadline).textSelection(.enabled)
                            if item["available"] == .bool(false) {
                                Text(AuthCopy.interface("Membership or permissions changed. AI no longer uses this memory; you can delete it.", language: language)).font(.caption).foregroundStyle(.secondary)
                            }
                            HStack {
                                Button(AuthCopy.interface("inline.PersonalizationViews.Edit", language: language)) { editing = item["id"].text; text = item["content"].text }.disabled(item["available"] == .bool(false))
                                Button(item["enabled"].flag ? AuthCopy.interface("Pause", language: language) : AuthCopy.interface("Enable", language: language)) {
                                    Task { await model.updateRoomMemory(roomID, fields:["action":.string("room_memory_save"),"id":item["id"],"content":item["content"],"enabled":.bool(!item["enabled"].flag)]) }
                                }.disabled(item["available"] == .bool(false))
                                Spacer()
                                Button(AuthCopy.interface("Delete", language: language), role:.destructive) { deleting = item["id"].text }
                            }.font(.caption)
                        }
                    }.padding(14).background(TerminalTheme.panel, in:RoundedRectangle(cornerRadius:12)).disabled(locked)
                }
                if snapshot != .null && snapshot["memories"].items.isEmpty { Text(AuthCopy.interface("No memories yet", language: language)).font(.caption).foregroundStyle(.secondary) }
            }
        }.padding(.vertical, 8)
            .task(id:roomID) { await model.refreshRoomMemories(roomID) }
            .guduuDialog(AuthCopy.interface("Delete this memory?", language: language),isPresented:Binding(get:{deleting != nil},set:{if !$0 { deleting = nil }})) {
                Button(AuthCopy.interface("Delete", language: language),role:.destructive) {
                    if let id = deleting { Task { await model.updateRoomMemory(roomID,fields:["action":.string("room_memory_delete"),"id":.string(id)]) } }
                    deleting = nil
                }
            }
    }
}
