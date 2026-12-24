// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import QuickLook
import AVKit
import CryptoKit
import ImageIO

/// One presentation path for draft, sent, generated and library files.
struct FilePreviewModifier: ViewModifier {
    @Binding var url: URL?
    func body(content: Content) -> some View {
        // A full-screen presentation escapes the size of any enclosing sheet.
        content.fullScreenCover(isPresented: Binding(get: { url != nil }, set: { if !$0 { url = nil } })) {
            if let url { FilePreviewSurface(url: url) }
        }
    }
}
private struct FilePreviewSurface: View {
    let url: URL
    private var compactDevice: Bool {
        #if targetEnvironment(macCatalyst)
        false
        #else
        UIDevice.current.userInterfaceIdiom == .phone
        #endif
    }
    var body: some View {
        GeometryReader { geometry in
            let inset: CGFloat = compactDevice ? 0 : (geometry.size.width < 600 ? 12 : 32)
            ZStack {
                TerminalTheme.background.ignoresSafeArea()
                FilePreview(url: url)
                    .frame(width: min(max(geometry.size.width - inset * 2, 0), compactDevice ? geometry.size.width : 1440),
                           height: max(geometry.size.height - inset * 2, 0))
                    .background(TerminalTheme.background)
                    .clipShape(RoundedRectangle(cornerRadius: compactDevice ? 0 : 20))
                    .overlay {
                        if !compactDevice {
                            RoundedRectangle(cornerRadius: 20)
                                .strokeBorder(TerminalTheme.ink.opacity(0.12), lineWidth: 1)
                        }
                    }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

extension View {
    func filePreview(_ url: Binding<URL?>) -> some View { modifier(FilePreviewModifier(url: url)) }
}

enum PreviewContent {
    static func text(_ data: Data) -> String? {
        if data.starts(with: [0xff, 0xfe]) || data.starts(with: [0xfe, 0xff]) { return String(data: data, encoding: .utf16) }
        return String(data: data, encoding: .utf8).map { $0.hasPrefix("\u{feff}") ? String($0.dropFirst()) : $0 }
    }
    /// Quoted cells, escaped quotes and embedded newlines are retained. No formulas execute.
    static func csv(_ text: String, limit: Int = 2000) -> [[String]] {
        var rows: [[String]] = [], row: [String] = [], cell = "", quoted = false
        let chars = Array(text); var i = 0
        while i < chars.count && rows.count <= limit {
            let c = chars[i]
            if c == "\"" {
                if quoted && i + 1 < chars.count && chars[i + 1] == "\"" { cell.append("\""); i += 1 }
                else { quoted.toggle() }
            } else if c == "," && !quoted { row.append(cell); cell = "" }
            else if (c == "\n" || c == "\r\n" || c == "\r") && !quoted { row.append(cell); rows.append(row); row = []; cell = "" }
            else { cell.append(c) }
            i += 1
        }
        if !cell.isEmpty || !row.isEmpty { row.append(cell); rows.append(row) }
        return rows
    }
    static func libraryBytes(_ result: NodeJSON, thread: String, turn: String, kind: String, index: Int, name: String) throws -> (String, Data, Bool) {
        let item = result["library_download"]
        guard item["thread"].text == thread, item["turn"].text == turn, item["kind"].text == kind,
              item["index"] == .number(Double(index)), item["original_name"].text == name,
              item["encoding"].text == "base64", ["original", "processed_image", "extracted_text"].contains(item["rendition"].text),
              let bytes = Data(base64Encoded: item["content"].text), !bytes.isEmpty, bytes.count <= 4 * 1024 * 1024,
              Double(bytes.count) == item["size"].number,
              SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == item["digest"].text else { throw AuthFailure.invalidResponse }
        let filename = item["name"].text
        guard !filename.isEmpty, filename != ".", filename != "..", (filename as NSString).lastPathComponent == filename else { throw AuthFailure.invalidResponse }
        return (filename, bytes, item["rendition"].text != "original")
    }
}

struct FilePreview: View {
    let url: URL
    @Environment(\.dismiss) private var dismiss
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    @State private var bitmap: UIImage?
    @State private var magnification: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1
    @State private var imageOffset: CGSize = .zero
    @GestureState private var imageDrag: CGSize = .zero
    @State private var text: String?
    @State private var source = false
    @State private var rows: [[String]] = []
    @State private var player: AVPlayer?
    @State private var failed = false
    @State private var ready = false
    private var ext: String { url.pathExtension.lowercased() }
    private var textual: Bool { ["md", "markdown", "txt", "log", "csv", "json"].contains(ext) }
    private var video: Bool { ["mp4", "mov", "m4v"].contains(ext) }
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        NavigationStack {
            Group {
                if !ready { TerminalLoading() }
                else if failed {
                    ContentUnavailableView(AuthCopy.interface("Preview unavailable", language: language), systemImage: "doc.questionmark", description: Text(AuthCopy.interface("The file may be damaged or unsupported. Use Share to open it in another app.", language: language)))
                } else if let bitmap {
                    Image(uiImage: bitmap).resizable().scaledToFit()
                        .scaleEffect(max(1, min(5, magnification * pinch)))
                        .offset(x: imageOffset.width + imageDrag.width, y: imageOffset.height + imageDrag.height)
                        .frame(maxWidth: .infinity, maxHeight: .infinity).clipped()
                        .gesture(MagnifyGesture().updating($pinch) { value, state, _ in state = value.magnification }
                            .onEnded { magnification = max(1, min(5, magnification * $0.magnification)) })
                        .simultaneousGesture(DragGesture().updating($imageDrag) { value, state, _ in
                            if magnification > 1 { state = value.translation }
                        }.onEnded { value in
                            if magnification > 1 {
                                imageOffset.width += value.translation.width; imageOffset.height += value.translation.height
                            }
                        })
                        .onChange(of: magnification) { _, value in if value == 1 { imageOffset = .zero } }
                        .onTapGesture(count: 2) { magnification = magnification == 1 ? 2 : 1; imageOffset = .zero }
                } else if video, let player { VideoPlayer(player: player) }
                else if let text {
                    if ext == "csv" && !source { table }
                    else {
                        ScrollView([.vertical, .horizontal]) {
                            Group {
                                if ["md", "markdown"].contains(ext) && !source { ConversationMarkdown(value: text, language: language) }
                                else { Text(text).font(.system(size: 14, design: .monospaced)).textSelection(.enabled) }
                            }.frame(minWidth: 260, alignment: .leading).padding(20)
                        }
                    }
                } else { NativeFilePreview(url: url) }
            }
            .background(TerminalTheme.background)
            .guduuSheetBar(url.lastPathComponent) {
                Button(AuthCopy.interface("FilePreview.Done", language: language)) { dismiss() }.buttonStyle(GuDuuBarButtonStyle(role: .cancel))
            } trailing: {
                if ["md", "markdown", "csv"].contains(ext) { Button(source ? AuthCopy.interface("FilePreview.Preview", language: language) : AuthCopy.interface("FilePreview.Source", language: language)) { source.toggle() }.buttonStyle(GuDuuBarButtonStyle(role: .plain)) }
                ShareLink(item: url) { Image(systemName: "square.and.arrow.up") }.buttonStyle(GuDuuBarButtonStyle(role: .plain)).accessibilityLabel(AuthCopy.interface("Share or open in another app", language: language))
            }
        }.modifier(AuthAppearance())
        .task(id: url) { await load() }
        .onDisappear { player?.pause(); player = nil }
    }
    private var table: some View {
        ScrollView([.horizontal, .vertical]) {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(rows.prefix(2000).enumerated()), id: \.offset) { index, row in
                    HStack(spacing: 0) {
                        ForEach(Array(row.prefix(100).enumerated()), id: \.offset) { _, cell in
                            Text(cell).font(.system(size: 13, weight: index == 0 ? .semibold : .regular))
                                .textSelection(.enabled).frame(width: 180, alignment: .leading).padding(10)
                                .background(index == 0 ? TerminalTheme.accent.opacity(0.08) : TerminalTheme.panel)
                                .border(TerminalTheme.ink.opacity(0.12), width: 0.5)
                        }
                    }
                }
                if rows.count > 2000 || rows.contains(where: { $0.count > 100 }) {
                    Text(AuthCopy.interface("Table preview shows up to 2,000 rows and 100 columns; Source and Share retain the full file.", language: language)).padding()
                }
            }.padding(16)
        }
    }
    @MainActor private func load() async {
        ready = false; failed = false
        defer { ready = true }
        if ["png", "jpg", "jpeg", "heic", "heif", "webp", "bmp", "tiff"].contains(ext) {
            let file = url
            bitmap = await Task.detached(priority: .userInitiated) {
                guard let source = CGImageSourceCreateWithURL(file as CFURL, nil),
                      let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                        kCGImageSourceCreateThumbnailFromImageAlways: true,
                        kCGImageSourceCreateThumbnailWithTransform: true,
                        kCGImageSourceThumbnailMaxPixelSize: 4096,
                        kCGImageSourceShouldCacheImmediately: true
                      ] as CFDictionary) else { return nil as UIImage? }
                return UIImage(cgImage: image)
            }.value
            failed = bitmap == nil
        } else if video {
            let asset = AVURLAsset(url: url)
            do {
                guard try await asset.load(.isPlayable) else { failed = true; return }
                try Task.checkCancellation()
                player = AVPlayer(playerItem: AVPlayerItem(asset: asset))
            } catch { failed = true }
        } else if textual {
            guard let bytes = try? Data(contentsOf: url), let decoded = PreviewContent.text(bytes) else { failed = true; return }
            text = decoded
            if ext == "csv" { rows = PreviewContent.csv(decoded) }
        } else {
            #if targetEnvironment(macCatalyst)
            failed = !FileManager.default.fileExists(atPath: url.path)
            #else
            failed = !QLPreviewController.canPreview(url as NSURL)
            #endif
        }
    }
}

private struct NativeFilePreview: UIViewControllerRepresentable {
    let url: URL
    func makeCoordinator() -> Coordinator { Coordinator(url) }
    func makeUIViewController(context: Context) -> QLPreviewController {
        let controller = QLPreviewController(); controller.dataSource = context.coordinator; return controller
    }
    func updateUIViewController(_ controller: QLPreviewController, context: Context) {
        if context.coordinator.url != url { context.coordinator.url = url; controller.reloadData() }
    }
    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        var url: URL
        init(_ url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { url as NSURL }
    }
}

extension HomeModel {
    /// Explicitly copy a retained original into the current AI draft, never send it.
    func attachLibraryOriginal(thread: String, turn: String, kind: String, index: Int, name: String) async -> Bool {
        guard selectedRoom == nil, canAttach else { return false }
        let target = ai["thread"].text
        let revision = ai["revision"]
        attachmentBusy = true; attachmentError = nil
        defer { attachmentBusy = false }
        do {
            // This action creates a new draft copy: recheck ownership/deletion live,
            // even if a preview of the old file remains in the device cache.
            let result = try await api.ai(["action": .string("personal_library_file"), "revision": revision,
                                          "thread": .string(thread), "turn": .string(turn),
                                          "kind": .string(kind), "index": .number(Double(index))])
            try check()
            guard selectedRoom == nil, ai["thread"].text == target, ai["revision"] == revision else { throw AuthFailure.cancelled }
            let (filename, bytes, retainedCopy) = try PreviewContent.libraryBytes(result, thread: thread, turn: turn, kind: kind, index: index, name: name)
            guard !retainedCopy else { throw NodeFailure(status: 409, code: "LIBRARY_ORIGINAL_REQUIRED") }
            let file = try ComposerFile(name: filename, data: bytes)
            attachmentBusy = false
            guard stageFiles([file], thread: target) else { return false }
            selectedTab = "Main chat"
            return true
        } catch {
            if !Task.isCancelled { attachmentError = (error as? NodeFailure)?.code ?? "ATTACHMENT_CHANGED" }
            return false
        }
    }
}

struct LibraryFileRow: View {
    let model: HomeModel
    let thread: String
    let turn: String
    let kind: String
    let index: Int
    let name: String
    @State private var url: URL?
    @State private var directory: URL?
    @State private var loading = false
    @State private var failed = false
    @State private var copy = false
    @State private var attachError: String?
    @State private var operation: Task<Void, Never>?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                operation = Task { await open() }
            } label: {
                HStack(spacing: 12) {
                    Image(systemName: "doc.richtext").foregroundStyle(TerminalTheme.accent)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(name).font(.system(size: 14)).lineLimit(2)
                        Text((name as NSString).pathExtension.uppercased()).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if loading { TerminalLoading() } else { Image(systemName: "chevron.right") }
                }.padding(12).contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(loading)
            HStack {
                Spacer()
                Button(AttachmentCopy.text("Library attach", language: language)) {
                    operation = Task {
                        loading = true; attachError = nil
                        let added = await model.attachLibraryOriginal(thread: thread, turn: turn, kind: kind, index: index, name: name)
                        if !added { attachError = model.attachmentError ?? "ATTACHMENT_CHANGED" }
                        loading = false
                    }
                }.buttonStyle(TerminalActionStyle()).disabled(loading || model.selectedRoom != nil || !model.canAttach)
            }.padding(.horizontal, 12).padding(.bottom, 8)
            if let attachError { Text(AttachmentCopy.text(attachError, language: language)).font(.caption).foregroundStyle(TerminalTheme.error).padding(.horizontal, 12) }
            if copy { Text(AuthCopy.interface("ui.FilePreview.conditional.1", language: language)).font(.caption).padding(.horizontal, 12) }
            if failed { Text(AuthCopy.interface("ui.FilePreview.conditional.2", language: language)).font(.caption).foregroundStyle(TerminalTheme.error).padding(12) }
        }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
        .filePreview($url)
        .onChange(of: url) { _, value in if value == nil { cleanup() } }
        .onDisappear { operation?.cancel(); if url == nil { cleanup() } }
    }
    private func cleanup() {
        if let directory { try? FileManager.default.removeItem(at: directory) }; directory = nil
    }
    @MainActor private func open() async {
        guard !loading else { return }
        loading = true; failed = false
        defer { loading = false }
        do {
            let result = try await model.api.previewAttachment(["action": .string("personal_library_file"), "revision": model.ai["revision"], "thread": .string(thread), "turn": .string(turn), "kind": .string(kind), "index": .number(Double(index))])
            try Task.checkCancellation()
            let (filename, bytes, retainedCopy) = try PreviewContent.libraryBytes(result, thread: thread, turn: turn, kind: kind, index: index, name: name)
            cleanup()
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-library-" + UUID().uuidString)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            directory = folder
            let file = folder.appendingPathComponent(filename)
            try bytes.write(to: file, options: [.atomic, .completeFileProtection])
            copy = retainedCopy; url = file
        } catch { cleanup(); failed = !Task.isCancelled }
    }
}

#if DEBUG
/// Offline acceptance surface. No account, model or server writes.
struct FilePreviewAcceptance: View {
    @State private var files: [URL] = []
    @State private var selected: URL?
    var body: some View {
        NavigationStack {
            List(files, id: \.self) { file in
                Button(file.lastPathComponent) { selected = file }
            }.guduuSheetBar("附件預覽驗收 · 離線樣本")
        }.filePreview($selected)
        .task {
            let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("PreviewAcceptance")
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let renderer = UIGraphicsImageRenderer(size: CGSize(width: 800, height: 500))
            let image = renderer.image { context in
                UIColor.systemGreen.setFill(); context.fill(CGRect(x: 0, y: 0, width: 800, height: 500))
                ("GuDuu 圖片預覽 / Image preview" as NSString).draw(at: CGPoint(x: 40, y: 180), withAttributes: [.font: UIFont.systemFont(ofSize: 32), .foregroundColor: UIColor.white])
            }
            try? image.pngData()?.write(to: folder.appendingPathComponent("01-image.png"))
            let pdf = UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 595, height: 842)).pdfData { context in
                for page in 1...3 {
                    context.beginPage()
                    ("PDF 預覽驗收 / Page \(page) of 3" as NSString).draw(at: CGPoint(x: 40, y: 60), withAttributes: [.font: UIFont.systemFont(ofSize: 24)])
                    image.draw(in: CGRect(x: 40, y: 150, width: 500, height: 312))
                }
            }
            try? pdf.write(to: folder.appendingPathComponent("02-pages.pdf"))
            files = ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []).sorted { $0.lastPathComponent < $1.lastPathComponent }
        }
    }
}
#endif

/// Encrypted, bounded device cache shared by library and conversation previews.
/// OS may evict it; every miss safely falls back to the authenticated download.
actor PreviewDiskCache {
    static let shared = PreviewDiskCache()
    let root: URL
    let lifetime: TimeInterval
    let limit: Int
    init(root: URL = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("AttachmentPreviews-v1"), lifetime: TimeInterval = 86400, limit: Int = 128 * 1024 * 1024) {
        self.root = root; self.lifetime = lifetime; self.limit = limit
    }
    nonisolated static func key(scope: String, locator: String) -> String {
        SHA256.hash(data: Data((scope + "\n" + locator).utf8)).map { String(format: "%02x", $0) }.joined()
    }
    private func secret(_ scope: String) -> SymmetricKey { SymmetricKey(data: SHA256.hash(data: Data(scope.utf8))) }
    func read(scope: String, locator: String, now: Date = Date()) -> Data? {
        let file = root.appendingPathComponent(Self.key(scope: scope, locator: locator))
        do {
            let values = try file.resourceValues(forKeys: [.contentModificationDateKey])
            guard let date = values.contentModificationDate, now.timeIntervalSince(date) < lifetime else {
                try? FileManager.default.removeItem(at: file); return nil
            }
            return try AES.GCM.open(AES.GCM.SealedBox(combined: Data(contentsOf: file)), using: secret(scope))
        } catch { try? FileManager.default.removeItem(at: file); return nil }
    }
    func write(_ bytes: Data, scope: String, locator: String) {
        guard bytes.count <= min(limit, ComposerFile.roomLimit) else { return }
        do {
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let file = root.appendingPathComponent(Self.key(scope: scope, locator: locator))
            let sealed = try AES.GCM.seal(bytes, using: secret(scope)).combined!
            try sealed.write(to: file, options: [.atomic, .completeFileProtection])
            let files = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: [.fileSizeKey, .contentModificationDateKey])
                .compactMap { url -> (URL, Int, Date)? in
                    guard let v = try? url.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey]) else { return nil }
                    return (url, v.fileSize ?? 0, v.contentModificationDate ?? .distantPast)
                }.sorted { $0.2 < $1.2 }
            var total = files.reduce(0) { $0 + $1.1 }
            for (url, size, date) in files where total > limit || Date().timeIntervalSince(date) >= lifetime {
                try? FileManager.default.removeItem(at: url); total -= size
            }
        } catch { /* A cache failure must never prevent opening a downloaded file. */ }
    }
}
