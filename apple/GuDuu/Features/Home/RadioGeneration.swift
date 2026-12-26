// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import CryptoKit
import NaturalLanguage

struct RadioSource: Identifiable, Hashable {
    let id: UUID
    var kind: String
    var title: String
    var url: String
    var text: String
    init(kind: String, title: String, url: String = "", text: String = "") {
        id = UUID(); self.kind = kind; self.title = title; self.url = url; self.text = text
    }
    var json: NodeJSON { .object(["kind": .string(kind), "title": .string(title), "url": .string(url), "text": .string(text)]) }
    var valid: Bool {
        guard !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, title.count <= 300 else { return false }
        if kind == "text" { return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && text.count <= 20000 }
        guard kind == "url", let parsed = URLComponents(string: url), parsed.scheme == "https", let host = parsed.host,
              !host.isEmpty, host != "localhost", host != "127.0.0.1", parsed.user == nil, parsed.password == nil,
              parsed.port == nil || parsed.port == 443, url.count <= 2048 else { return false }
        return true
    }
}

private final class RadioNoRedirect: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) { completionHandler(nil) }
}

@MainActor @Observable final class RadioGenerationModel {
    let actor: String
    let origin: String
    private let api: HomeAPI?
    var usesHosted: Bool { api != nil && origin.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == AuthConfiguration.production.origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) }
    var library: [NodeJSON] = []
    private var alive = true
    private var refreshing = false
    var connected = false
    var macImportAvailable = false
    var busy = false
    var jobs: [NodeJSON] = []
    var schedules: [NodeJSON] = []
    var scheduleRuns: [NodeJSON] = []
    var scheduleError: String?
    /// Whether `scheduleError` is the read notice, which the next successful read clears.
    @ObservationIgnored private var scheduleReadFailed = false
    /// Whether the cloud refused the last save outright, so nothing is left to check.
    @ObservationIgnored private var scheduleRejected = false
    /// The schedules were read at least once, so an empty list is really empty.
    private(set) var schedulesRead = false
    /// The last status read answered. Until then `connected == false` does not mean disconnected.
    private(set) var statusKnown = false
    private(set) var statusFailed = false
    var error: String?
    var lastSubmission: String?
    var validationMessage: String?
    private let session: URLSession
    init(actor: String, origin: String, api: HomeAPI? = nil) {
        self.api = api
        self.actor = actor; self.origin = origin
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil; config.httpShouldSetCookies = false; config.urlCache = nil
        config.timeoutIntervalForRequest = 20; config.timeoutIntervalForResource = 120
        session = URLSession(configuration: config, delegate: RadioNoRedirect(), delegateQueue: nil)
    }
    var active: NodeJSON? { jobs.first { ["queued","preparing","generating","waiting","downloading"].contains($0["status"].text) } }
    var canGenerate: Bool { connected && !busy && error == nil && active == nil && !jobs.contains { $0["status"].text == "needs_review" } }
    func shutdown() { alive = false; connected = false; session.invalidateAndCancel() }
    private var directory: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("RadioBridge") }
    private func pairing() throws -> NodeJSON {
        #if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.environment["GUDUU_RADIO_PAIR"] == "1" {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let identity: NodeJSON = .object(["actor": .string(actor),"origin": .string(origin)])
            try JSONEncoder().encode(identity).write(to: directory.appendingPathComponent("identity.json"), options: [.atomic,.completeFileProtection])
        }
        let data = try Data(contentsOf: directory.appendingPathComponent("pairing.json"))
        guard data.count < 8192 else { throw AuthFailure.invalidResponse }
        let value = try JSONDecoder().decode(NodeJSON.self, from: data)
        guard value["actor"].text == actor, value["origin"].text == origin, value["token"].text.count >= 40,
              let url = URLComponents(string: value["base"].text), url.scheme == "http", url.host == "127.0.0.1",
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil, url.path.isEmpty,
              let port = url.port, (1024...65535).contains(port) else { throw AuthFailure.invalidResponse }
        return value
        #else
        throw AuthFailure.invalidResponse
        #endif
    }
    private func request(_ path: String, body: NodeJSON? = nil) async throws -> Data {
        guard alive, !Task.isCancelled else { throw AuthFailure.cancelled }
        if usesHosted, let api {
            guard path.hasPrefix("/v1/"), !path.contains("..") else { throw AuthFailure.invalidResponse }
            let hostedPath = "/radio" + path
            if path.hasSuffix("/audio") { return try await api.media(path: hostedPath) }
            let value = try await api.request(hostedPath, method: body == nil ? "GET" : "POST", body: body)
            guard alive, !Task.isCancelled else { throw AuthFailure.cancelled }
            return try JSONEncoder().encode(value)
        }
        let pair = try pairing()
        guard path.hasPrefix("/v1/"), !path.contains(".."), let url = URL(string: pair["base"].text + path) else { throw AuthFailure.invalidResponse }
        var request = URLRequest(url: url)
        request.setValue("Bearer " + pair["token"].text, forHTTPHeaderField: "Authorization")
        request.setValue(actor, forHTTPHeaderField: "X-GuDuu-Actor")
        request.setValue(origin, forHTTPHeaderField: "X-GuDuu-Origin")
        if let body { request.httpMethod = "POST"; request.httpBody = try JSONEncoder().encode(body); request.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        let (data, response) = try await session.data(for: request)
        guard alive, !Task.isCancelled else { throw AuthFailure.cancelled }
        guard let response = response as? HTTPURLResponse, data.count <= 4*1024*1024 else { throw AuthFailure.invalidResponse }
        guard (200...299).contains(response.statusCode) else {
            let value = (try? JSONDecoder().decode(NodeJSON.self, from: data)) ?? .null
            throw NodeFailure(status: response.statusCode, code: value["error"].text)
        }
        return data
    }
    func refresh() async {
        guard alive, !refreshing else { return }; refreshing = true; defer { refreshing = false }
        do {
            let health = try JSONDecoder().decode(NodeJSON.self, from: await request("/v1/health"))
            let result = try JSONDecoder().decode(NodeJSON.self, from: await request("/v1/jobs"))
            guard alive else { return }; connected = health["connected"].flag; statusKnown = true; statusFailed = false; macImportAvailable = health["mac_import_available"].flag; jobs = result["jobs"].items
            if usesHosted {
                let history = try JSONDecoder().decode(NodeJSON.self, from: await request("/v1/library"))
                guard alive else { return }; library = history["episodes"].items
            }
            if let lastSubmission, jobs.contains(where: { $0["id"].text == lastSubmission }) { error = nil }
        } catch {
            // Leaving the page cancels the read; that says nothing about the connection.
            if alive, !Task.isCancelled { connected = false; statusKnown = false; statusFailed = true }
        }
    }
    func importMacSession(_ data: Data) async throws {
        guard usesHosted, macImportAvailable, data.count <= 49152 else { throw AuthFailure.invalidResponse }
        let state = try RadioMacConnection.session(data)
        _ = try await request("/v1/connection/import", body: .object([
            "accepted": .bool(true), "version": .string("notebooklm-hosted-session-v1"), "session": state
        ]))
        await refresh()
    }
    func disconnect() async {
        guard usesHosted else { return }
        do { _ = try await request("/v1/disconnect", body: .object([:])); await refresh(); await refreshSchedules() }
        catch { if alive { self.error = AuthCopy.interface("Could not confirm the disconnection. Refresh to check.", language: AuthCopy.language) } }
    }
    func submit(id: UUID, title: String, topic: String, mode: String, sources: [RadioSource], language: String = "zh_Hans") async -> Bool {
        guard alive, canGenerate, ["zh_Hans", "zh_Hant", "en", "ja", "ko"].contains(language), (1...8).contains(sources.count), sources.allSatisfy(\.valid), !title.isEmpty else { return false }
        busy = true; error = nil; validationMessage = nil; defer { busy = false }
        let identifier = id.uuidString.lowercased(); lastSubmission = identifier
        let body: NodeJSON = .object(["id":.string(identifier),"title":.string(title),"topic":.string(topic),"mode":.string(mode),"confirmed":.bool(true),"language":.string(language),"sources":.array(sources.map(\.json))])
        do {
            let result = try JSONDecoder().decode(NodeJSON.self, from: await request("/v1/jobs", body: body))
            guard alive else { return false }
            jobs.removeAll { $0["id"].text == identifier }; jobs.insert(result, at: 0)
            return true
        } catch let failure as NodeFailure where failure.status == 400 {
            lastSubmission = nil
            validationMessage = AuthCopy.interface("The sources did not pass the check. Make sure the URLs are publicly accessible and the text totals no more than 12,000 characters, then go back and edit.", language: AuthCopy.language)
            return false
        } catch let failure as NodeFailure where failure.status == 409 {
            lastSubmission = nil
            validationMessage = failure.code == "GENERATION_LIMIT" ? AuthCopy.interface("During testing, each account can generate up to 5 episodes every 24 hours. Try again later.", language: AuthCopy.language) : failure.code == "NOTEBOOKLM_CONNECTION_REQUIRED" ? AuthCopy.interface("Reconnect NotebookLM first.", language: AuthCopy.language) : AuthCopy.interface("A generation is already running or needs review. Go back and check the history.", language: AuthCopy.language)
            await refresh(); return false
        } catch {
            // Read back the stable ID; never retry an uncertain generation POST.
            if let data = try? await request("/v1/jobs/" + identifier), let recovered = try? JSONDecoder().decode(NodeJSON.self, from: data) {
                jobs.removeAll { $0["id"].text == identifier }; jobs.insert(recovered, at: 0); return true
            }
            if alive { self.error = AuthCopy.interface("Could not confirm the submission. Refresh the status first and do not generate again.", language: AuthCopy.language) }
            return false
        }
    }
    /// `statusRead` is set when the caller has just read the connection and episodes itself.
    func refreshSchedules(statusRead: Bool = false) async {
        if !statusRead { await refresh() }
        guard connected || usesHosted else { return }
        do {
            let value = try JSONDecoder().decode(NodeJSON.self, from: await request("/v1/schedules"))
            guard alive else { return }
            schedulesRead = true; schedules = value["schedules"].items; scheduleRuns = value["runs"].items
            // Clear only the read notice; an unconfirmed save must stay visible.
            if scheduleReadFailed { scheduleError = nil; scheduleReadFailed = false }
        } catch {
            // Leaving the page cancels the read; that is not a failure to report.
            if alive, !Task.isCancelled, scheduleError == nil {
                scheduleReadFailed = true
                scheduleError = AuthCopy.interface("Could not load schedules. Refresh and try again.", language: AuthCopy.language)
            }
        }
    }
    func saveSchedule(_ body: NodeJSON, toggle: Bool = false) async -> Bool {
        guard connected, !busy else { return false }; busy = true; defer { busy = false }
        clearScheduleNotice()
        do { _ = try await request(toggle ? "/v1/schedules/toggle" : "/v1/schedules", body: body) }
        catch let failure as NodeFailure where [400, 404, 409].contains(failure.status) {
            // A clear refusal: nothing was saved, so there is nothing to confirm.
            let key = failure.code == "NOTEBOOKLM_CONNECTION_REQUIRED" ? "Reconnect NotebookLM first." : failure.status == 404 ? "This schedule no longer exists." : "Not saved. Check the time, keywords and sources, then try again."
            await refreshSchedules()
            scheduleReadFailed = false; scheduleRejected = true
            scheduleError = AuthCopy.interface(key, language: AuthCopy.language)
            return false
        } catch {
            // Reconcile by stable schedule ID; never blindly repeat a write.
            await refreshSchedules()
            guard let saved = schedules.first(where: { $0["id"] == body["id"] }),
                  body.dictionary.allSatisfy({ saved[$0.key] == $0.value }) else {
                scheduleReadFailed = false
                scheduleError = AuthCopy.interface("The save is unconfirmed. Refresh and check; nothing was submitted twice.", language: AuthCopy.language); return false
            }
        }
        await refreshSchedules(); return true
    }
    func clearScheduleNotice() { scheduleError = nil; scheduleReadFailed = false; scheduleRejected = false }
    /// Leaving the editor drops a refusal, but an unconfirmed save stays for the owner to check.
    func clearRejectedSave() { if scheduleRejected { clearScheduleNotice() } }
    func audio(_ job: NodeJSON) async throws -> Data {
        guard UUID(uuidString: job["id"].text) != nil, job["status"].text == "completed" else { throw AuthFailure.invalidResponse }
        let data = try await request("/v1/jobs/" + job["id"].text + "/audio")
        let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        guard hash == job["sha256"].text else { throw AuthFailure.invalidResponse }
        return data
    }
}


struct FeedStoryImage: Identifiable, Equatable {
    let url: URL
    let alt: String
    var id: String { url.absoluteString }
    var json: NodeJSON { .object(["url": .string(url.absoluteString), "alt": .string(alt)]) }
    static func parse(_ item: NodeJSON) -> [Self] {
        var seen = Set<String>()
        return Array(item["images"].items.prefix(40).compactMap { value -> Self? in
            let raw = value["url"].text
            guard raw.count <= 2048, let parts = URLComponents(string: raw), parts.scheme == "https",
                  let host = parts.host?.lowercased(), host.contains("."), !host.contains(":"),
                  !host.allSatisfy({ $0.isNumber || $0 == "." }),
                  ![".local", ".internal", ".localhost"].contains(where: host.hasSuffix),
                  parts.user == nil, parts.password == nil, parts.port == nil || parts.port == 443,
                  let url = parts.url, seen.insert(raw).inserted else { return nil }
            return Self(url: url, alt: String(value["alt"].text.prefix(240)))
        }.prefix(4))
    }
}

struct FeedVideoReference: Equatable {
    // YouTube requires the native store bundle identity as the explicit Referer origin.
    static let playerOrigin = "https://co.guduu.mobile"
    static func isOfficialNavigation(_ url: URL) -> Bool {
        guard url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443 else { return false }
        return ["accounts.google.com", "www.youtube.com", "m.youtube.com", "youtube.com",
                "www.bilibili.com", "passport.bilibili.com"].contains(url.host?.lowercased() ?? "")
    }
    let provider: String
    let id: String
    var canonical: String { provider == "youtube" ? "https://www.youtube.com/watch?v=\(id)" : "https://www.bilibili.com/video/\(id)" }
    var embed: String { provider == "youtube" ? "https://www.youtube.com/embed/\(id)?playsinline=1&autoplay=0&origin=https%3A%2F%2Fco.guduu.mobile" : "https://player.bilibili.com/player.html?bvid=\(id)&autoplay=0&danmaku=0&poster=1" }
    static func parse(_ raw: String) -> Self? {
        guard raw.count <= 2048, let u = URLComponents(string: raw), u.scheme == "https", u.user == nil, u.password == nil, u.port == nil || u.port == 443 else { return nil }
        let host = u.host?.lowercased() ?? "", parts = u.path.split(separator: "/").map(String.init)
        var id = "", provider = ""
        if ["youtube.com", "www.youtube.com", "m.youtube.com"].contains(host) {
            provider = "youtube"
            if parts == ["watch"] { id = u.queryItems?.first(where: { $0.name == "v" })?.value ?? "" }
            else if parts.count == 2 && ["shorts", "embed", "live"].contains(parts[0]) { id = parts[1] }
        } else if host == "youtu.be", parts.count == 1 { provider = "youtube"; id = parts[0] }
        else if ["bilibili.com", "www.bilibili.com", "m.bilibili.com"].contains(host), parts.count == 2, parts[0] == "video" { provider = "bilibili"; id = parts[1] }
        let pattern = provider == "youtube" ? "^[A-Za-z0-9_-]{11}$" : "^BV[A-Za-z0-9]{10}$"
        guard !provider.isEmpty, id.range(of: pattern, options: .regularExpression) != nil else { return nil }
        return Self(provider: provider, id: id)
    }
}

enum FeedContentLanguage {
    /// The second value is a catalog key; language names read the same everywhere.
    static let options = [("zh-Hant", "繁體中文"), ("zh-Hans", "簡體中文"), ("en", "English"), ("ja", "日本語"), ("ko", "한국어"), ("unknown", "Unrecognized / other languages")]
    static func identify(_ item: NodeJSON) -> String {
        let explicit = item["language"].text
        if options.contains(where: { $0.0 == explicit }) { return explicit }
        let text = item["title"].text + " " + item["summary"].text
        guard text.trimmingCharacters(in: .whitespacesAndNewlines).count >= 15 else { return "unknown" }
        let recognizer = NLLanguageRecognizer(); recognizer.processString(text)
        guard let best = recognizer.languageHypotheses(withMaximum: 1).first, best.value >= 0.65 else { return "unknown" }
        let code = best.key.rawValue
        return options.contains(where: { $0.0 == code }) ? code : "unknown"
    }
    static func matches(_ item: NodeJSON, selected: Set<String>) -> Bool { selected.isEmpty || selected.contains(identify(item)) }
}

struct FeedCustomVideo {
    /// `source` is saved with the preference and feeds the publisher digest, so it never changes with the language.
    static func sourceLabel(_ value: NodeJSON, language: String) -> String {
        guard value["source_id"].text == "custom" else { return value["source"].text }
        return AuthCopy.interface(value["id"].text.hasPrefix("youtube:") ? "YouTube · Custom source" : "Bilibili · Custom source", language: language)
    }
    static func valid(_ value: NodeJSON) -> Bool {
        guard let video = FeedVideoReference.parse(value["url"].text), value["id"].text == video.provider + ":" + video.id,
            !value["title"].text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, value["title"].text.count <= 240,
            value["summary"].text.count <= 1000, FeedContentLanguage.options.contains(where: { $0.0 == value["language"].text }) else { return false }
        return true
    }
    static func item(url: String, title: String, summary: String, language: String) -> NodeJSON? {
        guard let video = FeedVideoReference.parse(url) else { return nil }
        let value: NodeJSON = .object(["id":.string(video.provider + ":" + video.id), "source_id":.string("custom"), "source":.string(video.provider == "youtube" ? "YouTube · 自訂來源" : "Bilibili · 自訂來源"), "kind":.string("video"), "url":.string(video.canonical), "title":.string(title.trimmingCharacters(in:.whitespacesAndNewlines)), "summary":.string(summary), "language":.string(language)])
        return valid(value) ? value : nil
    }
}

/// User-selected credential import; never reads a browser profile or persists a file.
enum RadioMacConnection {
    static func session(_ data: Data) throws -> NodeJSON {
        guard data.count <= 49152 else { throw AuthFailure.invalidResponse }
        let value = try JSONDecoder().decode(NodeJSON.self, from: data)
        let cookies = value["cookies"].items
        let domains: Set<String> = [".google.com", "google.com", "accounts.google.com", "notebooklm.google.com", "notebook.google.com"]
        guard !cookies.isEmpty, cookies.count <= 200,
              cookies.allSatisfy({ domains.contains($0["domain"].text) && !$0["name"].text.isEmpty && !$0["value"].text.isEmpty }) else { throw AuthFailure.invalidResponse }
        return .object(["cookies": .array(cookies), "origins": .array([])])
    }
}
