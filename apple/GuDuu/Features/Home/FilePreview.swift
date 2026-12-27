// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import QuickLook
import AVKit
import CryptoKit
import ImageIO
import PDFKit
import WebKit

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
    @State private var pdf: PDFDocument?
    @State private var officeReady = false
    @State private var officeBlocked = false
    @State private var failed = false
    @State private var ready = false
    private var ext: String { url.pathExtension.lowercased() }
    private var textual: Bool { ["md", "markdown", "txt", "log", "csv", "json"].contains(ext) }
    private var video: Bool { ["mp4", "mov", "m4v"].contains(ext) }
    private var audio: Bool { ["wav", "mp3", "m4a", "aac"].contains(ext) }
    /// Rendered in the app on iPhone and iPad, where the end of loading is known.
    /// WebKit on the Mac cannot show Office files, so the Mac keeps Quick Look.
    private var office: Bool {
        #if targetEnvironment(macCatalyst)
        false
        #else
        ["docx", "xlsx", "pptx", "doc", "xls", "ppt"].contains(ext)
        #endif
    }
    private var loading: some View {
        TerminalLoading(AuthCopy.interface("Loading preview…", language: language))
            .frame(maxWidth: .infinity, maxHeight: .infinity).background(TerminalTheme.background)
            .accessibilityIdentifier("file.preview.loading")
    }
    private func l(_ zh: String, _ en: String) -> String { language == "zh-Hant" ? zh : en }
    var body: some View {
        NavigationStack {
            Group {
                if !ready { loading }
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
                } else if video || audio, let player {
                    VideoPlayer(player: player)
                } else if let pdf { PDFFilePreview(document: pdf) }
                else if office && !officeBlocked {
                    OfficeFilePreview(url: url, ready: $officeReady, failed: $failed, unavailable: $officeBlocked)
                        .overlay { if !officeReady { loading } }
                }
                else if let text {
                    if ext == "csv" && !source { table }
                    else {
                        ScrollView([.vertical, .horizontal]) {
                            Group {
                                if ["md", "markdown"].contains(ext) && !source { ConversationMarkdown(value: text, language: language).textSelection(.enabled) }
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
        ready = false; failed = false; officeReady = false; officeBlocked = false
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
        } else if ext == "pdf" {
            pdf = PDFDocument(url: url)
            failed = pdf == nil
        } else if video || audio {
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

private struct PDFFilePreview: View {
    let document: PDFDocument
    @State private var page = 1
    var body: some View {
        PDFPages(document: document, page: $page)
            .overlay(alignment: .bottom) {
                if document.pageCount > 1 {
                    Text("\(page) / \(document.pageCount)").font(.system(size: 13, weight: .medium)).monospacedDigit()
                        .foregroundStyle(.white).padding(.horizontal, 12).padding(.vertical, 6)
                        .background(.black.opacity(0.55), in: Capsule()).padding(.bottom, 16).allowsHitTesting(false)
                }
            }
    }
}
private struct PDFPages: UIViewRepresentable {
    let document: PDFDocument
    @Binding var page: Int
    func makeCoordinator() -> Coordinator { Coordinator($page) }
    func makeUIView(context: Context) -> PDFView {
        let view = PDFView()
        view.displayMode = .singlePageContinuous
        view.autoScales = true
        view.backgroundColor = .clear
        view.document = document
        NotificationCenter.default.addObserver(context.coordinator, selector: #selector(Coordinator.pageChanged(_:)), name: .PDFViewPageChanged, object: view)
        return view
    }
    func updateUIView(_ view: PDFView, context: Context) {
        if view.document !== document { view.document = document }
    }
    static func dismantleUIView(_ view: PDFView, coordinator: Coordinator) { NotificationCenter.default.removeObserver(coordinator) }
    @MainActor final class Coordinator: NSObject {
        private let page: Binding<Int>
        init(_ page: Binding<Int>) { self.page = page }
        @objc func pageChanged(_ note: Notification) {
            guard let view = note.object as? PDFView, let current = view.currentPage, let index = view.document?.index(for: current) else { return }
            page.wrappedValue = index + 1
        }
    }
}

enum OfficePreviewRules {
    /// WebKit rule patterns have no "|", so each scheme pair needs its own rule.
    static let offline = #"[{"trigger":{"url-filter":"^https?://"},"action":{"type":"block"}},{"trigger":{"url-filter":"^wss?://"},"action":{"type":"block"}}]"#
}

/// Shows an Office file without scripts, stored website data or network access.
private struct OfficeFilePreview: UIViewRepresentable {
    let url: URL
    @Binding var ready: Bool
    @Binding var failed: Bool
    /// The network block could not be installed, so nothing was loaded here.
    @Binding var unavailable: Bool
    func makeCoordinator() -> Coordinator { Coordinator(ready: $ready, failed: $failed) }
    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.defaultWebpagePreferences.allowsContentJavaScript = false
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        let file = url, unavailable = $unavailable
        WKContentRuleListStore.default().compileContentRuleList(forIdentifier: "guduu-office-offline", encodedContentRuleList: OfficePreviewRules.offline) { [weak view] list, _ in
            // Without the network block the file is not loaded here; Quick Look shows it instead.
            guard let view, let list else { unavailable.wrappedValue = true; return }
            view.configuration.userContentController.add(list)
            view.loadFileURL(file, allowingReadAccessTo: file)
        }
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {}
    static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) { view.stopLoading(); view.navigationDelegate = nil }
    @MainActor final class Coordinator: NSObject, WKNavigationDelegate {
        private let ready: Binding<Bool>, failed: Binding<Bool>
        init(ready: Binding<Bool>, failed: Binding<Bool>) { self.ready = ready; self.failed = failed }
        func fail() { failed.wrappedValue = true }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { ready.wrappedValue = true }
        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { fail() }
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { fail() }
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { fail() }
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
            guard action.navigationType == .linkActivated, let link = action.request.url, ["http", "https"].contains(link.scheme?.lowercased() ?? "") else {
                decisionHandler(.allow); return
            }
            decisionHandler(.cancel)
            UIApplication.shared.open(link)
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

/// The icon for a file type, and a small first-page or first-frame picture when one can be made.
enum FileThumbnail {
    static let side: CGFloat = 52
    static func symbol(_ ext: String) -> String {
        switch ext.lowercased() {
        case "png", "jpg", "jpeg", "heic", "heif", "webp", "gif", "bmp", "tiff", "svg": "photo"
        case "mp4", "mov", "m4v": "film"
        case "wav", "mp3", "m4a", "aac": "waveform"
        case "pdf": "doc.richtext"
        case "doc", "docx": "doc.text"
        case "xls", "xlsx", "csv": "tablecells"
        case "ppt", "pptx": "rectangle.on.rectangle.angled"
        case "md", "markdown": "text.alignleft"
        case "json": "curlybraces"
        case "txt", "log": "doc.plaintext"
        case "zip": "doc.zipper"
        default: "doc"
        }
    }
    static func isVideo(_ ext: String) -> Bool { ["mp4", "mov", "m4v"].contains(ext.lowercased()) }
    /// JPEG bytes for the picture, or nil when this type only gets an icon.
    static func render(_ bytes: Data, ext: String, side: CGFloat = side) async throws -> Data? {
        let ext = ext.lowercased(), pixels = side * 3
        if ["wav", "mp3", "m4a", "aac", "zip"].contains(ext) { return nil }
        if ["png", "jpg", "jpeg", "heic", "heif", "webp", "gif", "bmp", "tiff"].contains(ext) {
            return await Task.detached(priority: .utility) { () -> Data? in
                guard let source = CGImageSourceCreateWithData(bytes as CFData, nil),
                      let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                        kCGImageSourceCreateThumbnailFromImageAlways: true,
                        kCGImageSourceCreateThumbnailWithTransform: true,
                        kCGImageSourceThumbnailMaxPixelSize: pixels * 2
                      ] as CFDictionary) else { return nil }
                return jpeg(CGSize(width: image.width, height: image.height)) { UIImage(cgImage: image).draw(in: $0) }
            }.value
        }
        if ext == "pdf" {
            return await Task.detached(priority: .utility) { () -> Data? in
                guard let page = PDFDocument(data: bytes)?.page(at: 0) else { return nil }
                let image = page.thumbnail(of: CGSize(width: pixels * 2, height: pixels * 2), for: .cropBox)
                return jpeg(image.size) { image.draw(in: $0) }
            }.value
        }
        if ["md", "markdown", "txt", "log", "csv", "json"].contains(ext) {
            // Only the opening lines, drawn large enough to tell files apart.
            guard let text = PreviewContent.text(bytes)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
            let opening = text.prefix(600).split(separator: "\n").prefix(8).joined(separator: "\n")
            return jpeg(CGSize(width: pixels, height: pixels)) { rect in
                let style = NSMutableParagraphStyle(); style.lineBreakMode = .byClipping
                (opening as NSString).draw(in: rect.insetBy(dx: 12, dy: 12), withAttributes: [
                    .font: UIFont.monospacedSystemFont(ofSize: 17, weight: .medium), .foregroundColor: UIColor.darkGray, .paragraphStyle: style
                ])
            }
        }
        // The system reads the remaining types from a file, never from memory.
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("guduu-thumbnail-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("file." + ext)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try bytes.write(to: file, options: [.atomic, .completeFileProtection])
        } catch { return nil }
        if isVideo(ext) {
            let generator = AVAssetImageGenerator(asset: AVURLAsset(url: file))
            generator.appliesPreferredTrackTransform = true
            generator.maximumSize = CGSize(width: pixels * 2, height: pixels * 2)
            guard let frame = try? await generator.image(at: .zero).image else { return nil }
            return jpeg(CGSize(width: frame.width, height: frame.height)) { UIImage(cgImage: frame).draw(in: $0) }
        }
        let request = QLThumbnailGenerator.Request(fileAt: file, size: CGSize(width: pixels, height: pixels), scale: 2, representationTypes: .thumbnail)
        // A stuck generator must not hold one of the few preview slots.
        let pending = PendingRequest(request: request)
        let timeout = Task.detached { try await Task.sleep(for: .seconds(15)); pending.cancel() }
        defer { timeout.cancel() }
        return try await withCheckedThrowingContinuation { continuation in
            QLThumbnailGenerator.shared.generateBestRepresentation(for: request) { @Sendable representation, error in
                // A timeout is not "this file has no picture": the next visit tries again.
                if let error = error as? QLThumbnailError, error.code == .requestCancelled { continuation.resume(throwing: error); return }
                let image = representation?.uiImage
                continuation.resume(returning: image.flatMap { image in jpeg(image.size) { image.draw(in: $0) } })
            }
        }
    }
    /// Lets the timeout cancel a request; the generator accepts that from any thread.
    private struct PendingRequest: @unchecked Sendable {
        let request: QLThumbnailGenerator.Request
        func cancel() { QLThumbnailGenerator.shared.cancel(request) }
    }
    /// Documents are drawn on white: transparent pages would turn black as JPEG.
    private static func jpeg(_ size: CGSize, draw: (CGRect) -> Void) -> Data? {
        guard size.width > 0, size.height > 0 else { return nil }
        let format = UIGraphicsImageRendererFormat(); format.scale = 1; format.opaque = true
        let fit = min(1, side * 6 / max(size.width, size.height))
        let rect = CGRect(x: 0, y: 0, width: max(1, size.width * fit), height: max(1, size.height * fit))
        return UIGraphicsImageRenderer(size: rect.size, format: format).jpegData(withCompressionQuality: 0.8) { context in
            UIColor.white.setFill(); context.fill(rect); draw(rect)
        }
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

/// What a library card shows besides the file itself.
struct LibraryFileCard {
    static let height: CGFloat = 170
    let date: String
    /// Actions of the conversation the file came from.
    let menu: AnyView
}
struct LibraryCardFrame: ViewModifier {
    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16)
        content.background(TerminalTheme.background).clipShape(shape).overlay(shape.strokeBorder(TerminalTheme.border).allowsHitTesting(false))
    }
}
/// Name, type and date below a card's preview, with its menu at the right.
struct LibraryCardFoot<Actions: View>: View {
    let symbol: String
    let name: String
    let detail: String
    @ViewBuilder let actions: () -> Actions
    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).font(.system(size: 18)).foregroundStyle(TerminalTheme.accent).frame(width: 24).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(name).font(.system(size: 17, weight: .medium)).lineLimit(1).truncationMode(.middle)
                Text(detail).font(.system(size: 14)).foregroundStyle(TerminalTheme.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
            GuDuuMenu { actions() } label: { Image(systemName: "ellipsis").frame(width: 40, height: 44).contentShape(Rectangle()) }
                .buttonStyle(.plain).accessibilityLabel(AuthCopy.interface("File options", language: AuthCopy.language) + " · " + name)
        }.padding(.leading, 14).padding(.trailing, 6).padding(.vertical, 12)
    }
}

struct LibraryFileRow: View {
    let model: HomeModel
    let thread: String
    let turn: String
    let kind: String
    let index: Int
    let name: String
    /// Mac: the file as a card with a large preview, instead of a row.
    var card: LibraryFileCard? = nil
    @State private var url: URL?
    @State private var directory: URL?
    @State private var loading = false
    @State private var failed = false
    @State private var copy = false
    @State private var attachError: String?
    @State private var operation: Task<Void, Never>?
    @State private var thumbnail: UIImage?
    @AppStorage("guduu.auth.language") private var language = "zh-Hant"
    private var ext: String { (name as NSString).pathExtension }
    private var tile: some View {
        let shape = RoundedRectangle(cornerRadius: 8)
        return picture(symbol: 21).frame(width: FileThumbnail.side, height: FileThumbnail.side).clipShape(shape)
            .overlay(shape.strokeBorder(TerminalTheme.ink.opacity(0.1), lineWidth: 1)).accessibilityHidden(true)
    }
    private func picture(symbol: CGFloat) -> some View {
        ZStack {
            TerminalTheme.accent.opacity(0.08)
            if let thumbnail {
                // Pages keep their top edge, where the title is.
                Color.clear.overlay(alignment: ["photo", "film"].contains(FileThumbnail.symbol(ext)) ? .center : .top) { Image(uiImage: thumbnail).resizable().scaledToFill() }
                if FileThumbnail.isVideo(ext) {
                    Image(systemName: "play.fill").font(.system(size: 11)).foregroundStyle(.white)
                        .frame(width: 24, height: 24).background(.black.opacity(0.5), in: Circle())
                }
            } else {
                Image(systemName: FileThumbnail.symbol(ext)).font(.system(size: symbol)).foregroundStyle(TerminalTheme.accent)
            }
        }
    }
    private func cardView(_ card: LibraryFileCard) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { operation = Task { await open() } } label: {
                picture(symbol: 34).overlay { if loading { TerminalLoading().padding(12).background(TerminalTheme.background, in: Circle()) } }
                    .frame(maxWidth: .infinity).frame(height: LibraryFileCard.height).clipped().contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(loading).accessibilityLabel(name).accessibilityHint(AuthCopy.interface("Preview file", language: language))
            LibraryCardFoot(symbol: FileThumbnail.symbol(ext), name: name, detail: [ext.uppercased(), card.date].filter { !$0.isEmpty }.joined(separator: " · ")) {
                fileActions
                card.menu
            }
            notices
        }.modifier(LibraryCardFrame())
    }
    @ViewBuilder private var fileActions: some View {
                Button(AuthCopy.interface("Preview file", language: language)) { operation = Task { await open() } }
                Button(AttachmentCopy.text("Library attach", language: language)) {
                    operation = Task {
                        loading = true; attachError = nil
                        let added = await model.attachLibraryOriginal(thread: thread, turn: turn, kind: kind, index: index, name: name)
                        if !added { attachError = model.attachmentError ?? "ATTACHMENT_CHANGED" }
                        loading = false
                    }
                }.disabled(model.selectedRoom != nil || !model.canAttach)
    }
    @ViewBuilder private var notices: some View {
            if let attachError { GuDuuNotice(AttachmentCopy.text(attachError, language: language)).padding(.horizontal, 12) }
            if copy { Text(AuthCopy.interface("ui.FilePreview.conditional.1", language: language)).font(.caption).padding(.horizontal, 12) }
            if failed { GuDuuNotice(AuthCopy.interface("ui.FilePreview.conditional.2", language: language)).padding(12) }
    }
    var body: some View {
        Group { if let card { cardView(card) } else { row } }
        .filePreview($url)
        .task(id: [thread, turn, kind, String(index), name].joined(separator: "|")) { await loadThumbnail() }
        .onChange(of: url) { _, value in if value == nil { cleanup() } }
        .onDisappear { operation?.cancel(); if url == nil { cleanup() } }
    }
    private var row: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 0) {
            Button {
                operation = Task { await open() }
            } label: {
                HStack(spacing: 12) {
                    tile
                    VStack(alignment: .leading, spacing: 4) {
                        Text(name).font(.system(size: 14)).lineLimit(2)
                        Text(ext.uppercased()).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 0)
                    if loading { TerminalLoading() }
                }.padding(12).contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(loading).accessibilityHint(AuthCopy.interface("Preview file", language: language))
            GuDuuMenu { fileActions } label: { Image(systemName: "ellipsis").frame(width: 44, height: 44).contentShape(Rectangle()) }
                .buttonStyle(.plain).disabled(loading).padding(.trailing, 4)
                .accessibilityLabel(AuthCopy.interface("File options", language: language) + " · " + name)
            }
            notices
        }.background(TerminalTheme.panel, in: RoundedRectangle(cornerRadius: 10))
    }
    private func cleanup() {
        if let directory { try? FileManager.default.removeItem(at: directory) }; directory = nil
    }
    private var request: [String: NodeJSON] {
        ["action": .string("personal_library_file"), "revision": model.ai["revision"], "thread": .string(thread), "turn": .string(turn), "kind": .string(kind), "index": .number(Double(index))]
    }
    /// A missing picture is not an error: the type icon stays and tapping still opens the file.
    @MainActor private func loadThumbnail() async {
        thumbnail = nil
        guard !thread.isEmpty, !["wav", "mp3", "m4a", "aac", "zip", ""].contains(ext.lowercased()) else { return }
        await AttachmentPreviewGate.shared.acquire()
        if !Task.isCancelled {
            let data = try? await model.api.previewThumbnail(identity: [thread, turn, kind, String(index), name] + (card == nil ? [] : ["card"])) {
                let result = try await model.api.previewAttachment(request)
                let (filename, bytes, _) = try PreviewContent.libraryBytes(result, thread: thread, turn: turn, kind: kind, index: index, name: name)
                return try await FileThumbnail.render(bytes, ext: (filename as NSString).pathExtension, side: card == nil ? FileThumbnail.side : 120)
            }
            if !Task.isCancelled { thumbnail = data.flatMap { UIImage(data: $0) } }
        }
        await AttachmentPreviewGate.shared.release()
    }
    @MainActor private func open() async {
        guard !loading else { return }
        loading = true; failed = false
        defer { loading = false }
        do {
            let result = try await model.api.previewAttachment(request)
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
