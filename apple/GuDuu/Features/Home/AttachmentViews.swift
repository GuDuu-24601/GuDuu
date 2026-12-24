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

#if DEBUG
/// Isolated design specimens. Never added to chat history or sent to an API.
struct ConversationDesignPreview: View {
    @State private var section = 0
    @State private var showDocument = false
    private let sections = ["訊息", "文件", "圖片 / 檔案包"]
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack {
                Text("// UI PREVIEW").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                Spacer()
                Text(AuthCopy.text("範例內容 · 非聊天記錄", language: AuthCopy.language)).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                ForEach(0..<sections.count, id: \.self) { i in
                    Button { section = i } label: {
                        Text(sections[i]).font(.system(size: 12, weight: .medium))
                            .frame(maxWidth: .infinity).padding(.vertical, 12)
                            .background(section == i ? TerminalTheme.accent.opacity(0.12) : .clear, in: RoundedRectangle(cornerRadius: 6))
                            .overlay(RoundedRectangle(cornerRadius: 6).stroke(TerminalTheme.accent.opacity(section == i ? 0.45 : 0.12)))
                    }.buttonStyle(.plain)
                }
            }
            if section == 0 {
                ConversationMessage(value: "幫我整理一份產品簡介，並示範設定方式。", own: true, label: "", language: "zh-Hant", richText: false)
                Text("> GuDuu").font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                ConversationMarkdown(value: "已整理完成。使用 `guduu.config` 設定專案，並將 **自動儲存** 開啟。\n\n> 重點：修改只影響目前專案，原始文件會保留。\n\n```json\n{\n  \"project\": \"GuDuu\",\n  \"autosave\": true\n}\n```", language: "zh-Hant")
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.circle")
                    Text(AuthCopy.text("文件已整理", language: AuthCopy.language)).font(.system(size: 12))
                    Spacer()
                    Text(AuthCopy.text("示例狀態", language: AuthCopy.language)).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                }.foregroundStyle(TerminalTheme.accent).padding(12)
                    .background(TerminalTheme.accent.opacity(0.07), in: RoundedRectangle(cornerRadius: 6))
            } else if section == 1 {
                Text("> artifacts_").font(.system(size: 16, weight: .medium, design: .monospaced))
                specimen(type: "DOCX", symbol: "doc.text", title: "GuDuu 產品簡介", detail: "產品定位、主要功能與使用方式。", metadata: "3 頁 · 128 KB · v2", featured: true)
                specimen(type: "PDF", symbol: "doc.richtext", title: "產品簡介 · 閱讀版", detail: nil, metadata: "3 頁 · 246 KB · v2", featured: false)
                specimen(type: "XLSX", symbol: "tablecells", title: "功能規劃清單", detail: nil, metadata: "2 個工作表 · 64 KB", featured: false)
            } else {
                Text("> media_").font(.system(size: 16, weight: .medium, design: .monospaced))
                VStack(alignment: .leading, spacing: 0) {
                    ZStack {
                        TerminalTheme.accent.opacity(0.07)
                        VStack(spacing: 10) {
                            Image(systemName: "photo").font(.system(size: 34, weight: .ultraLight))
                            Text("IMAGE PREVIEW").font(.system(size: 10, design: .monospaced))
                        }.foregroundStyle(TerminalTheme.accent.opacity(0.65))
                    }.frame(height: 150).overlay(alignment: .topLeading) {
                        Text("PNG / 範例縮圖").font(.system(size: 10, design: .monospaced)).padding(10)
                    }
                    HStack {
                        VStack(alignment: .leading, spacing: 5) {
                            Text(AuthCopy.text("品牌視覺.png", language: AuthCopy.language)).font(.system(size: 14, weight: .medium))
                            Text("1600 × 900 · 820 KB").font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Image(systemName: "arrow.up.left.and.arrow.down.right").foregroundStyle(.secondary)
                    }.padding(14)
                }.background(TerminalTheme.panel).clipShape(RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.accent.opacity(0.18)))
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        Image(systemName: "archivebox").foregroundStyle(TerminalTheme.accent)
                        Text(AuthCopy.text("專案交付包", language: AuthCopy.language)).font(.system(size: 15, weight: .medium))
                        Spacer()
                        Text("3 FILES").font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
                    }
                    ForEach(["產品簡介.docx", "功能清單.xlsx", AuthCopy.text("品牌視覺.png", language: AuthCopy.language)], id: \.self) { name in
                        HStack { Image(systemName: "doc"); Text(name); Spacer() }
                            .font(.system(size: 12)).foregroundStyle(.secondary)
                    }
                    Divider()
                    HStack {
                        Text(AuthCopy.text("檢視檔案", language: AuthCopy.language)); Spacer(); Label(AuthCopy.text("儲存全部", language: AuthCopy.language), systemImage: "arrow.down.to.line")
                    }.font(.system(size: 12, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.accent.opacity(0.18)))
                Text(AuthCopy.text("縮圖與檔案包為版型示例，尚未接入真實檔案。", language: AuthCopy.language)).font(.system(size: 11)).foregroundStyle(.secondary)
            }
        }.sheet(isPresented: $showDocument) {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text("// DOCUMENT PREVIEW · 範例").font(.system(size: 11, design: .monospaced)).foregroundStyle(TerminalTheme.accent)
                    Text("GuDuu 產品簡介").font(.system(size: 26, weight: .semibold))
                    ConversationMarkdown(value: "## 產品定位\nGuDuu 將 AI、團隊頻道與私聊整合在同一個工作空間。\n\n## 主要功能\n- 與主 AI 討論、整理想法。\n- 在頻道分享文件、協作。\n- 保留每次產出的版本。", language: "zh-Hant")
                    Text(AuthCopy.text("此為介面設計樣稿，並非帳號內的文件。", language: AuthCopy.language)).font(.footnote).foregroundStyle(.secondary)
                }.padding(24)
            }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink)
                .modifier(TerminalSheetNavigation(title: "document_"))
        }
    }
    private func specimen(type: String, symbol: String, title: String, detail: String?, metadata: String, featured: Bool) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 12) {
                VStack(spacing: 7) {
                    Image(systemName: symbol).font(.system(size: 21, weight: .light))
                    Text(type).font(.system(size: 8, weight: .medium, design: .monospaced))
                }.foregroundStyle(TerminalTheme.accent).frame(width: 46, height: 56)
                    .background(TerminalTheme.accent.opacity(0.07), in: RoundedRectangle(cornerRadius: 6))
                VStack(alignment: .leading, spacing: 6) {
                    Text(title).font(.system(size: 15, weight: .semibold))
                    Text(metadata).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                    if let detail { Text(detail).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(3) }
                }
                Spacer(minLength: 0)
            }
            if featured {
                Divider()
                HStack {
                    Button { showDocument = true } label: { Label(AuthCopy.text("預覽範例", language: AuthCopy.language), systemImage: "doc.text.magnifyingglass") }
                    Spacer()
                    Label(AuthCopy.text("儲存", language: AuthCopy.language), systemImage: "arrow.down.to.line").foregroundStyle(.secondary)
                }.font(.system(size: 12, design: .monospaced)).frame(minHeight: 30)
            }
        }.padding(16).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.accent.opacity(featured ? 0.3 : 0.14)))
    }
}
#endif


struct ComposerFile: Identifiable, Codable {
    let id: String
    let name: String
    let data: Data
    static let extensions = ["txt", "md", "csv", "json", "log", "xlsx", "docx", "pptx", "pdf", "png", "jpg", "jpeg", "webp", "mp4", "mov", "m4v", "wav"]
    /// Channels and private chats carry files between people; only Main AI needs readable formats.
    static let roomExtensions = extensions + ["gif", "mp3", "m4a", "aac", "zip"]
    var contentType: String { UTType(filenameExtension:(name as NSString).pathExtension)?.preferredMIMEType ?? "application/octet-stream" }
    var matrixType: String { contentType.hasPrefix("image/") ? "m.image" : contentType.hasPrefix("video/") ? "m.video" : "m.file" }
    static let maxCount = 9
    static let limit = 4 * 1024 * 1024
    static let roomLimit = 25 * 1024 * 1024
    static func allowed(room: Bool) -> [String] { room ? roomExtensions : extensions }
    static func limit(room: Bool) -> Int { room ? roomLimit : limit }
    static func validate(name: String, data: Data, room: Bool = false) throws {
        guard !data.isEmpty else { throw NodeFailure(status: 400, code: "ATTACHMENT_INVALID") }
        guard data.count <= limit(room: room) else { throw NodeFailure(status: 400, code: room ? "ATTACHMENT_SIZE_ROOM" : "ATTACHMENT_SIZE") }
        guard allowed(room: room).contains((name as NSString).pathExtension.lowercased()),
              (name as NSString).lastPathComponent == name, name.count <= 160,
              !name.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else {
            throw NodeFailure(status: 400, code: "ATTACHMENT_TYPE")
        }
    }
    /// Restores a saved draft under its original ID, so a retry never uploads it twice.
    init(restoring id: String, name: String, data: Data) { self.id = id; self.name = name; self.data = data }
    init(name: String, data: Data, room: Bool = false) throws {
        try Self.validate(name: name, data: data, room: room)
        id = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        self.name = name; self.data = data
    }
}
/// Local image work for room attachments. Nothing here contacts a server or a model.
enum RoomMedia {
    struct Preview: Sendable {
        var width = 0
        var height = 0
        var duration: Double?
        /// Nil when the original is small enough to be its own preview.
        var thumbnail: Data?
        var thumbnailWidth = 0
        var thumbnailHeight = 0
    }
    static let thumbnailSide = 800
    static let smallImage = 300 * 1024

    static func downsample(_ data: Data, side: Int) -> UIImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: side,
                kCGImageSourceShouldCacheImmediately: true
              ] as CFDictionary) else { return nil }
        return UIImage(cgImage: image)
    }
    private static func jpeg(_ image: UIImage, quality: CGFloat) -> Data? {
        let format = UIGraphicsImageRendererFormat(); format.scale = 1; format.opaque = true
        return UIGraphicsImageRenderer(size: image.size, format: format).jpegData(withCompressionQuality: quality) { context in
            UIColor.white.setFill(); context.fill(CGRect(origin: .zero, size: image.size))
            image.draw(at: .zero)
        }
    }
    /// A JPEG copy of a photo that fits the limit, keeping as much detail as possible.
    static func compressPhoto(_ raw: Data, limit: Int = ComposerFile.limit) -> Data? {
        for side in [4096, 3072, 2048, 1280] {
            guard let image = downsample(raw, side: side) else { return nil }
            for quality in [0.85, 0.7] {
                guard let data = jpeg(image, quality: quality) else { return nil }
                if data.count <= limit { return data }
            }
        }
        return nil
    }
    /// Dimensions and a small picture, so the other side sees it without downloading the file.
    static func preview(_ file: ComposerFile) async -> Preview? {
        if file.matrixType == "m.image" {
            let data = file.data
            return await Task.detached(priority: .userInitiated) { imagePreview(data) }.value
        }
        return file.matrixType == "m.video" ? await videoPreview(file) : nil
    }
    private static func imagePreview(_ data: Data) -> Preview? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let values = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              var width = values[kCGImagePropertyPixelWidth] as? Int, var height = values[kCGImagePropertyPixelHeight] as? Int,
              width > 0, height > 0 else { return nil }
        // Orientations 5...8 are stored sideways.
        if let orientation = values[kCGImagePropertyOrientation] as? Int, orientation >= 5 { swap(&width, &height) }
        var result = Preview(width: width, height: height)
        if data.count > smallImage, let image = downsample(data, side: thumbnailSide) {
            result.thumbnail = jpeg(image, quality: 0.75)
            result.thumbnailWidth = Int(image.size.width); result.thumbnailHeight = Int(image.size.height)
        }
        return result
    }
    private static func videoPreview(_ file: ComposerFile) async -> Preview? {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + "." + (file.name as NSString).pathExtension)
        defer { try? FileManager.default.removeItem(at: url) }
        do {
            try file.data.write(to: url, options: [.atomic, .completeFileProtection])
            let asset = AVURLAsset(url: url)
            let seconds = try await asset.load(.duration).seconds
            let generator = AVAssetImageGenerator(asset: asset)
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: thumbnailSide, height: thumbnailSide)
            let frame = UIImage(cgImage: try await generator.image(at: .zero).image)
            var result = Preview(width: Int(frame.size.width), height: Int(frame.size.height), duration: seconds.isFinite && seconds > 0 ? seconds : nil)
            if let track = try await asset.loadTracks(withMediaType: .video).first {
                let (size, transform) = try await track.load(.naturalSize, .preferredTransform)
                let shown = CGRect(origin: .zero, size: size).applying(transform)
                if shown.width >= 1, shown.height >= 1 { result.width = Int(shown.width); result.height = Int(shown.height) }
            }
            result.thumbnail = jpeg(frame, quality: 0.75)
            result.thumbnailWidth = Int(frame.size.width); result.thumbnailHeight = Int(frame.size.height)
            return result
        } catch { return nil }
    }
    /// The size is known before any download, so a finished picture never moves the conversation.
    static func tile(width: Double, height: Double) -> CGSize {
        guard width.isFinite, height.isFinite, width >= 1, height >= 1 else { return CGSize(width: 220, height: 165) }
        let scale = min(240 / width, 300 / height)
        return CGSize(width: max(120, width * scale), height: max(90, height * scale))
    }
}
extension NodeJSON { var attachmentID: String { self["id"].text } }

enum AttachmentCopy {
    static func text(_ key: String, language: String) -> String {
        let values: [String: [String]] = AuthCopy.variantTable("AttachmentCopy.values", languages: ["zh-Hant", "en", "ja", "ko"])
        let index = ["zh-Hant", "en", "ja", "ko"].firstIndex(of: language) ?? 1
        if let copy = values[key] { return copy[index] }
        if key.hasPrefix("ATTACHMENT_") { return values["ATTACHMENT_INVALID"]![index] + " (" + key + ")" }
        return key
    }
}

struct ComposerAttachments: View {
    let model: HomeModel
    let thread: String
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @Environment(\.dismiss) private var dismiss
    @State private var importing = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var selected: ComposerFile?
    @State private var error: String?
    @State private var reading = false
    @State private var previewURL: URL?
    @State private var tempDirectory: URL?
    @State private var active = true
    private func t(_ key: String) -> String { AttachmentCopy.text(key, language: language) }
    private var room: Bool { model.selectedRoom != nil }
    private var remoteAttachments: [NodeJSON] { model.selectedRoom == nil ? model.ai["attachments"].items : [] }
    var body: some View {
        let photoLabel = t("Choose photo")
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let file = selected {
                    VStack(alignment: .leading, spacing: 0) {
                        HStack(alignment: .center, spacing: 14) {
                            Button { do { try preview(file.name, data: file.data) } catch { self.error = "ATTACHMENT_INVALID" } } label: {
                                AttachmentThumbnail(file: file).frame(width: 88, height: 88).clipShape(RoundedRectangle(cornerRadius: 8))
                            }.accessibilityLabel(t("Preview"))
                            VStack(alignment: .leading, spacing: 7) {
                                Text(file.name).font(.system(size: 14, weight: .medium)).lineLimit(2)
                                Text(ByteCountFormatter.string(fromByteCount: Int64(file.data.count), countStyle: .binary))
                                    .font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                                Text(t("Local")).font(.system(size: 11)).foregroundStyle(.secondary)
                            }.frame(maxWidth: .infinity, alignment: .leading)
                            Button { selected = nil; error = nil } label: { TerminalControlIcon(symbol: "xmark") }
                                .accessibilityLabel(t("Remove")).disabled(model.attachmentBusy)
                        }.padding(12)
                    }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.accent.opacity(0.16)))
                    Button {
                        if model.stageFiles([file], thread: thread) { selected = nil; dismiss() }
                    } label: {
                        HStack {
                            Text(t("Upload")); Spacer()
                            if model.attachmentBusy { TerminalLoading(color: TerminalTheme.buttonInk) }
                            else { Image(systemName: "plus") }
                        }.font(.system(size: 14, weight: .medium)).padding(16)
                            .foregroundStyle(TerminalTheme.buttonInk).background(TerminalTheme.button, in: RoundedRectangle(cornerRadius: 8))
                    }.disabled(!model.canAttach)
                } else {
                    HStack(spacing: 12) {
                        PhotosPicker(selection: $photos, maxSelectionCount: max(1, ComposerFile.maxCount - model.attachmentCount), matching: .any(of: [.images, .videos])) {
                            AttachmentPickerTile(symbol: "photo.on.rectangle", label: photoLabel, hint: "IMAGE")
                        }
                        Button { importing = true } label: {
                            AttachmentPickerTile(symbol: "doc.badge.plus", label: t("Choose file"), hint: "DOCUMENT")
                        }
                    }.buttonStyle(.plain).disabled(!model.canAttach || reading)
                }
                if reading { TerminalActivity(command: "read_file", label: "") }
                if let code = error ?? model.attachmentError { Text(t(code)).font(.footnote).foregroundStyle(TerminalTheme.error) }
                if !remoteAttachments.isEmpty {
                    Text("// " + t("Attached")).font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                    ForEach(remoteAttachments, id: \.attachmentID) { item in
                        HStack(spacing: 10) {
                            Button { Task { await previewUploaded(item) } } label: {
                                Label(item["name"].text, systemImage: item["kind"].text == "image" ? "photo" : "doc.text")
                                    .font(.system(size: 13)).lineLimit(2).multilineTextAlignment(.leading)
                            }.disabled(reading)
                            Spacer(minLength: 0)
                            Button { Task { await model.removeAttachment(item["id"].text) } } label: { TerminalControlIcon(symbol: "xmark") }
                                .accessibilityLabel(t("Remove")).disabled(model.chatRunning)
                        }.padding(.horizontal, 12).background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 8))
                    }
                }
                HStack {
                    Text(AuthCopy.format("%@ / 9 files", language: language, String(model.attachmentCount)))
                    Spacer()
                    Text(AuthCopy.format("%@ MB / file", language: language, String(ComposerFile.limit(room: room) / 1024 / 1024)))
                }.font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                if selected != nil { Text(t("After adding")).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(3) }
            }.padding(.horizontal, 24).padding(.top, 12).padding(.bottom, 16)
        }.background(TerminalTheme.background).foregroundStyle(TerminalTheme.ink).tint(TerminalTheme.accent)
            .modifier(AuthAppearance()).modifier(TerminalSheetNavigation(title: "attach_"))
            .presentationDetents([.height(min(540, (selected != nil ? 330 : 260) + CGFloat(remoteAttachments.count) * 58)), .large])
            .presentationContentInteraction(.scrolls)
            .presentationCornerRadius(24)
            .fileImporter(isPresented: $importing, allowedContentTypes: ComposerFile.allowed(room: room).compactMap { UTType(filenameExtension: $0) }, allowsMultipleSelection: true) { result in
                do {
                    let urls = try result.get()
                    guard urls.count + model.attachmentCount <= ComposerFile.maxCount else { throw NodeFailure(status: 400, code: "ATTACHMENT_LIMIT") }
                    let files = try urls.map { url -> ComposerFile in
                        let access = url.startAccessingSecurityScopedResource()
                        defer { if access { url.stopAccessingSecurityScopedResource() } }
                        let handle = try FileHandle(forReadingFrom: url); defer { try? handle.close() }
                        let bytes = try handle.read(upToCount: ComposerFile.limit(room: room) + 1) ?? Data()
                        return try ComposerFile(name: url.lastPathComponent, data: bytes, room: room)
                    }
                    if model.stageFiles(files, thread: thread) { dismiss() }
                } catch { self.error = (error as? NodeFailure)?.code ?? "ATTACHMENT_INVALID" }
            }
            .task(id: photos) {
                guard !photos.isEmpty else { return }
                reading = true; defer { reading = false; photos = [] }
                do {
                    var files: [ComposerFile] = []
                    for photo in photos {
                    if photo.supportedContentTypes.contains(where: { $0.conforms(to: .movie) }) {
                        guard let video = try await photo.loadTransferable(type: PickedVideo.self), !Task.isCancelled, active else { return }
                        files.append(try ComposerFile(name: video.name, data: video.data, room: room))
                        continue
                    }
                    guard let raw = try await photo.loadTransferable(type: Data.self), !Task.isCancelled, active else { return }
                    // Keep originals that fit. HEIC and larger photos become a JPEG copy within 4 MB;
                    // an animated GIF stays as it is in channels and private chats.
                    guard raw.count <= 100 * 1024 * 1024 else { throw NodeFailure(status: 400, code: room ? "ATTACHMENT_SIZE_ROOM" : "ATTACHMENT_SIZE") }
                    let type = photo.supportedContentTypes.first
                    var suffix = "jpg"
                    let data: Data
                    if type == .gif && room { data = raw; suffix = "gif" }
                    else if (type == .png || type == .jpeg) && raw.count <= ComposerFile.limit { data = raw; if type == .png { suffix = "png" } }
                    else {
                        guard let jpeg = await Task.detached(priority: .userInitiated, operation: { RoomMedia.compressPhoto(raw) }).value else { throw NodeFailure(status: 400, code: "ATTACHMENT_INVALID") }
                        guard !Task.isCancelled, active else { return }
                        data = jpeg
                    }
                    files.append(try ComposerFile(name: "photo-" + String(UUID().uuidString.prefix(8)) + "." + suffix, data: data, room: room))
                    }
                    if model.stageFiles(files, thread: thread) { dismiss() }
                } catch { self.error = (error as? NodeFailure)?.code ?? "ATTACHMENT_INVALID" }
            }
            .filePreview($previewURL)
            .onChange(of: model.destination) { _, value in if value != "ai:" + thread && value != thread { dismiss() } }
            .onAppear { active = true }
            .onDisappear { active = false; if previewURL == nil, let tempDirectory { try? FileManager.default.removeItem(at: tempDirectory) } }
    }
    private func preview(_ name: String, data: Data) throws {
        guard active, !Task.isCancelled else { return }
        if let tempDirectory { try? FileManager.default.removeItem(at: tempDirectory) }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-attachment-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        tempDirectory = directory
        let safeName = (name as NSString).lastPathComponent
        guard !safeName.isEmpty, safeName != ".", safeName != ".." else { throw AuthFailure.invalidResponse }
        let url = directory.appendingPathComponent(safeName)
        try data.write(to: url, options: [.atomic, .completeFileProtection]); previewURL = url
    }
    private func previewUploaded(_ item: NodeJSON) async {
        guard !reading else { return }
        reading = true; error = nil; defer { reading = false }
        do {
            let file = ChatFile(turn: "", index: nil, pdf: false, upload: true, value: item)
            let result = try await model.api.previewAttachment(["action":.string("attachment_download"),"revision":model.ai["revision"],"thread":.string(thread),"id":item["id"]])
            guard active, model.destination == "ai:" + thread else { return }
            try preview(file.name, data: file.verifiedBytes(result, thread: thread))
        } catch { self.error = "ATTACHMENT_INVALID" }
    }
}

struct AttachmentThumbnail: View {
    let file: ComposerFile
    @State private var thumbnail: UIImage?
    var body: some View {
        ZStack {
            TerminalTheme.accent.opacity(0.08)
            if let thumbnail { Image(uiImage: thumbnail).resizable().scaledToFill() }
            else {
                VStack(spacing: 6) {
                    Image(systemName: ["mp4", "mov", "m4v", "wav", "mp3", "m4a", "aac"].contains((file.name as NSString).pathExtension.lowercased()) ? "play.rectangle" : "doc.text").font(.system(size: 28, weight: .light))
                    Text((file.name as NSString).pathExtension.uppercased()).font(.system(size: 9, design: .monospaced))
                }.foregroundStyle(TerminalTheme.accent)
            }
        }.task(id: file.id) {
            thumbnail = UIImage(data: file.data)?.preparingThumbnail(of: CGSize(width: 176, height: 176))
        }
    }
}

struct AttachmentPickerTile: View {
    let symbol: String
    let label: String
    let hint: String
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Image(systemName: symbol).font(.system(size: 23, weight: .light)).foregroundStyle(TerminalTheme.accent)
                Spacer()
                Text("+").font(.system(size: 18, design: .monospaced)).foregroundStyle(TerminalTheme.accent.opacity(0.6))
            }
            VStack(alignment: .leading, spacing: 5) {
                Text(label).font(.system(size: 14, weight: .medium))
                Text(hint).font(.system(size: 9, design: .monospaced)).foregroundStyle(.secondary)
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(TerminalTheme.accent.opacity(0.18)))
    }
}

struct PickedVideo: Transferable, Sendable {
    let name: String
    let data: Data
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(importedContentType: .movie) { received in
            let handle = try FileHandle(forReadingFrom: received.file)
            defer { try? handle.close() }
            let data = try handle.read(upToCount: ComposerFile.roomLimit + 1) ?? Data()
            let ext = received.file.pathExtension.lowercased()
            let name = "video-" + String(UUID().uuidString.prefix(8)) + "." + ext
            // The composer applies the limit of the conversation it is used in.
            return PickedVideo(name: name, data: data)
        }
    }
}
