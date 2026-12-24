// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Darwin
@preconcurrency import Network
import CryptoKit
import Security

/// The CLI only holds a loopback capability. Authenticated inference is carried
/// by HomeAPI in the containing app; account credentials never enter this process.
final class GeminiTerminal: @unchecked Sendable {
    private let queue = DispatchQueue(label: "co.guduu.gemini-terminal")
    private let pty = LocalTerminal()
    private let runtimeOverride: URL?
    init(testRuntime: URL? = nil) { runtimeOverride = testRuntime }
    private var listener: NWListener?
    private var starting: (@Sendable (String) -> Void)?
    private var connections: [UUID: NWConnection] = [:]
    private var pending: (UUID, [String: Any])?
    private var inference: UUID?
    private var account = "", session = "", key = "", revision = ""
    private var generation = UUID()
    static let models = ["gemini-3.8-flash", "gemini-3.1-flash-lite"]
    private var models: [String] { Self.models }
    private var model = GeminiTerminal.models[0]
    private func encode(_ value: [String: Any]) -> String {
        String(decoding: (try? JSONSerialization.data(withJSONObject: value)) ?? Data(), as: UTF8.self)
    }
    func perform(_ request: [String: String], completion: @escaping @Sendable (String) -> Void) {
        queue.async { self.handle(request, completion: completion) }
    }
    /// The user's real home. In the App Sandbox NSHomeDirectory() is the container, so it
    /// cannot be used to keep the whole home folder away from the CLI.
    static func realHomeDirectory() -> String {
        if let entry = getpwuid(getuid()), let dir = entry.pointee.pw_dir { return String(cString: dir) }
        return NSHomeDirectory()
    }

    /// A project must be a specific folder: never a filesystem or volume root, the home folder
    /// or one of its ancestors, anything under ~/Library, or a folder overlapping app support.
    static func allowsProject(_ rawPath: String, home rawHome: String, support rawSupport: String) -> Bool {
        func normalized(_ value: String) -> String {
            let path = URL(fileURLWithPath: value).standardizedFileURL.path
            return path.count > 1 && path.hasSuffix("/") ? String(path.dropLast()) : path
        }
        let path = normalized(rawPath), home = normalized(rawHome), support = normalized(rawSupport)
        func within(_ child: String, _ parent: String) -> Bool { child == parent || child.hasPrefix(parent == "/" ? "/" : parent + "/") }
        let roots: Set<String> = ["/", "/Users", "/Volumes", "/System", "/Library", "/Applications", "/private", "/usr", "/bin", "/sbin", "/etc", "/var", "/tmp", "/opt"]
        if roots.contains(path) { return false }
        if path.hasPrefix("/Volumes/"), path.split(separator: "/").count < 3 { return false } // a volume root
        if within(home, path) { return false }                 // home itself or an ancestor
        if within(path, home + "/Library") { return false }     // credentials, keychains, app data
        if within(support, path) || within(path, support) { return false }
        return true
    }

    private func reset() {
        generation = UUID(); listener?.cancel(); listener = nil
        let completion = starting; starting = nil; completion?(encode(["status": "stopped"]))
        connections.values.forEach { $0.cancel() }; connections.removeAll()
        pending = nil; inference = nil; key = ""; account = ""; session = ""; revision = ""
    }
    private func handle(_ r: [String: String], completion: @escaping @Sendable (String) -> Void) {
        if r["action"] == "start" {
            guard session.isEmpty else { completion(encode(["status": "busy"])); return }
            // sandbox-exec cannot apply a profile inside the App Sandbox; the CLI needs the
            // directly distributed (non-sandboxed, hardened) Mac build.
            guard runtimeOverride != nil || ProcessInfo.processInfo.environment["APP_SANDBOX_CONTAINER_ID"] == nil else {
                completion(encode(["status": "sandboxed_host"])); return
            }
            do {
                guard let account = r["account"], account.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil,
                      let session = r["session"], UUID(uuidString: session) != nil,
                      let revision = r["revision"], revision.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil,
                      let directory = r["directory"] else { throw CocoaError(.fileReadInvalidFileName) }
                let model = r["model"] ?? Self.models[0]
                guard Self.models.contains(model) else { throw CocoaError(.fileReadInvalidFileName) }
                let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
                let project: URL
                if directory.isEmpty {
                    // No folder chosen yet: a private per-account workspace, never shared
                    // with another account or with any terminal session's state directory.
                    project = try Self.defaultWorkspace(account: account, support: support)
                } else {
                    project = URL(fileURLWithPath: directory).resolvingSymlinksInPath()
                    guard Self.allowsProject(project.path, home: Self.realHomeDirectory(), support: support.path) else { throw CocoaError(.fileReadNoPermission) }
                }
                let runtime = runtimeOverride ?? Bundle(for: GeminiTerminalBundle.self).resourceURL!.appendingPathComponent("GeminiCLI")
                try Self.verify(runtime)
                let state = support.appendingPathComponent("GeminiCLI/" + account + "/" + session)
                let settings = state.appendingPathComponent(".gemini")
                try FileManager.default.createDirectory(at: settings, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                let cfg: [String: Any] = ["security": ["auth": ["selectedType": "gemini-api-key"]],
                    "ui": ["hideBanner": true, "hideTips": true, "theme": r["dark"] == "true" ? "Default Dark" : "Default Light", "useAlternateBuffer": true, "incrementalRendering": false],
                    "model": ["name": model, "requestTimeoutMs": 900_000], "privacy": ["usageStatisticsEnabled": false],
                    "telemetry": ["enabled": false], "advanced": ["ignoreLocalEnv": true],
                    "context": ["fileName": ["AGENTS.md", "GEMINI.md", "GUDUU_LANGUAGE.md"]]]
                try JSONSerialization.data(withJSONObject: cfg).write(to: settings.appendingPathComponent("settings.json"), options: .atomic)
                let languages = ["en": "English", "zh-Hant": "Traditional Chinese", "ja": "Japanese", "ko": "Korean"]
                let language = languages[r["locale"] ?? ""] ?? "English"
                try Data(("Default reply language: " + language + ". Preserve code, paths and verbatim tool output.").utf8).write(to: settings.appendingPathComponent("GUDUU_LANGUAGE.md"))
                let token = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0).base64EncodedString() }
                self.account = account; self.session = session; self.revision = revision; self.key = token; self.model = model
                let workspacePath = project.path
                let params = NWParameters.tcp
                params.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
                let listener = try NWListener(using: params)
                self.listener = listener; self.starting = completion
                let expected = generation
                listener.newConnectionHandler = { [weak self] connection in self?.accept(connection, generation: expected) }
                listener.stateUpdateHandler = { [weak self] status in
                    guard let self, self.generation == expected else { return }
                    switch status {
                    case .ready:
                        guard let port = listener.port else { return }
                        listener.stateUpdateHandler = nil
                        let node = runtime.appendingPathComponent("node/bin/node").path
                        let cli = runtime.appendingPathComponent("gemini/bundle/gemini.js").path
                        let profile = Self.sandbox(project: project.path, state: state.path, runtime: runtime.path, port: port.rawValue)
                        let env = ["PATH=" + runtime.appendingPathComponent("node/bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin", "HOME=" + NSHomeDirectory(), "TERM=xterm-256color", "COLORTERM=truecolor", "LANG=en_US.UTF-8", "GEMINI_CLI_HOME=" + state.path, "TMPDIR=" + state.path, "GEMINI_API_KEY=" + token, "GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:" + String(port.rawValue), "NO_BROWSER=true", "GUDUU_CLI_LOCALE=" + (r["locale"] == "zh-Hant" ? "zh-TW" : r["locale"] ?? "en"), "GUDUU_CLI_MODELS=" + self.encodeModels()]
                        self.pty.perform(r.merging(["directory": workspacePath]) { _, resolved in resolved }, launch: ["/usr/bin/sandbox-exec", "-p", profile, node, cli, "-m", model], environment: env) { result in
                            self.queue.async {
                                let callback = self.starting; self.starting = nil
                                guard result.contains("\"running\""),
                                      var value = (try? JSONSerialization.jsonObject(with: Data(result.utf8))) as? [String: Any] else {
                                    self.reset(); callback?(result); return
                                }
                                value["directory"] = workspacePath; value["model"] = model; value["models"] = Self.models
                                callback?(self.encode(value))
                            }
                        }
                    case .failed:
                        listener.stateUpdateHandler = nil; self.reset()
                    default: break
                    }
                }
                listener.start(queue: queue)
                queue.asyncAfter(deadline: .now() + 15) { [weak self] in
                    guard let self, self.generation == expected, self.starting != nil else { return }; self.reset()
                }
            } catch { reset(); completion(encode(["status": "runtime_unavailable"])) }
            return
        }
        guard r["account"] == account, r["session"] == session, !session.isEmpty else { completion(encode(["status": "session_changed"])); return }
        switch r["action"] {
        case "infer_poll":
            if let pending {
                self.pending = nil
                completion(encode(["status": "request", "request_id": pending.0.uuidString, "body": pending.1]))
            } else { completion(encode(["status": "idle"])) }
        case "infer_reply":
            guard let id = r["request_id"].flatMap(UUID.init(uuidString:)), id == inference,
                  let connection = connections[id], let data = r["response"]?.data(using: .utf8), data.count <= 1_048_576,
                  let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { completion(encode(["status": "stale"])); return }
            inference = nil
            reply(connection, id: id, code: r["failed"] == "true" ? 503 : 200, value: value, stream: r["failed"] != "true")
            completion(encode(["status": "accepted"]))
        case "stop":
            pty.perform(r, completion: completion); reset()
        default: pty.perform(r, completion: completion)
        }
    }
    /// Default project for a terminal opened before any folder is chosen.
    static func defaultWorkspace(account: String, support: URL) throws -> URL {
        let workspace = support.appendingPathComponent("GeminiCLI/" + account + "/workspace")
        try FileManager.default.createDirectory(at: workspace, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return workspace.resolvingSymlinksInPath()
    }
    private func encodeModels() -> String { String(decoding: try! JSONSerialization.data(withJSONObject: models), as: UTF8.self) }
    private func accept(_ connection: NWConnection, generation expected: UUID) {
        guard generation == expected, connections.count < 4 else { connection.cancel(); return }
        let id = UUID(); connections[id] = connection
        connection.start(queue: queue)
        queue.asyncAfter(deadline: .now() + 900) { [weak self] in
            guard let self, self.generation == expected, self.connections[id] != nil else { return }
            self.connections.removeValue(forKey: id)?.cancel()
            if self.inference == id { self.inference = nil; self.pending = nil }
        }
        receive(connection, id: id, data: Data(), generation: expected)
    }
    private func receive(_ connection: NWConnection, id: UUID, data: Data, generation expected: UUID) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] bytes, _, ended, error in
            guard let self, self.generation == expected, self.connections[id] != nil else { return }
            var data = data; data.append(bytes ?? Data())
            guard error == nil, data.count <= 205_000 else { self.connections.removeValue(forKey: id)?.cancel(); return }
            guard let boundary = data.range(of: Data("\r\n\r\n".utf8)) else {
                guard !ended, data.count < 8192 else { self.connections.removeValue(forKey: id)?.cancel(); return }
                self.receive(connection, id: id, data: data, generation: expected); return
            }
            let lines = String(decoding: data[..<boundary.lowerBound], as: UTF8.self).components(separatedBy: "\r\n")
            let first = lines[0].components(separatedBy: " ")
            var headers: [String: String] = [:]
            for line in lines.dropFirst() {
                let parts = line.split(separator: ":", maxSplits: 1).map(String.init)
                guard parts.count == 2, headers[parts[0].lowercased()] == nil else { self.reply(connection, id: id, code: 400); return }
                headers[parts[0].lowercased()] = parts[1].trimmingCharacters(in: .whitespaces)
            }
            guard first.count == 3, headers["origin"] == nil, headers["cookie"] == nil, headers["transfer-encoding"] == nil,
                  headers["x-goog-api-key"] == self.key else { self.reply(connection, id: id, code: 401); return }
            let selected = first[1].replacingOccurrences(of: "/v1beta/models/", with: "").components(separatedBy: ":")[0]
            // The CLI also calls the lite model for internal steps; both are in the node list.
            guard self.models.contains(selected) else { self.reply(connection, id: id, code: 400); return }
            if first[0] == "GET", first[1] == "/v1beta/models/" + selected {
                self.reply(connection, id: id, code: 200, value: ["name": "models/" + selected, "supportedGenerationMethods": ["generateContent", "streamGenerateContent"]]); return
            }
            guard first[0] == "POST", first[1] == "/v1beta/models/" + selected + ":streamGenerateContent?alt=sse",
                  let count = headers["content-length"].flatMap(Int.init), (1...196608).contains(count) else { self.reply(connection, id: id, code: 400); return }
            let body = Data(data[boundary.upperBound...])
            if body.count < count, !ended { self.receive(connection, id: id, data: data, generation: expected); return }
            guard body.count == count, let value = try? JSONSerialization.jsonObject(with: body) as? [String: Any], self.inference == nil else { self.reply(connection, id: id, code: 409); return }
            let scope = SHA256.hash(data: Data((self.session + ":" + selected).utf8)).map { String(format: "%02x", $0) }.joined().prefix(32)
            self.inference = id
            self.pending = (id, ["action": "gemini_cli_generate", "revision": self.revision, "terminal": "primary", "session": String(scope), "model": selected, "request": value])
        }
    }
    private func reply(_ connection: NWConnection, id: UUID, code: Int, value: [String: Any] = ["error": ["message": "SESSION_UNAVAILABLE"]], stream: Bool = false) {
        let body = Data((stream ? "data: " + encode(value) + "\n\n" : encode(value)).utf8)
        let header = "HTTP/1.1 \(code) Response\r\nContent-Type: \(stream ? "text/event-stream" : "application/json")\r\nContent-Length: \(body.count)\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n"
        connection.send(content: Data(header.utf8) + body, completion: .contentProcessed { [weak self] _ in
            connection.cancel(); self?.connections.removeValue(forKey: id)
        })
    }
    /// Every manifest file must match its build digest. TestFlight and App Store
    /// distribution re-sign nested Mach-O code, which changes those bytes after the
    /// manifest was written; such a file is accepted only when its signature is valid,
    /// Apple-anchored and carries the same team identifier as the running app.
    static func verify(_ runtime: URL, team: String? = hostTeam()) throws {
        let bytes = try Data(contentsOf: runtime.appendingPathComponent("manifest.json"))
        guard let manifest = try JSONSerialization.jsonObject(with: bytes) as? [String: Any], manifest["cli_version"] as? String == "0.70.0", manifest["node_version"] as? String == "v24.11.1", let files = manifest["files"] as? [String: String], !files.isEmpty else { throw CocoaError(.fileReadCorruptFile) }
        for (path, expected) in files {
            guard !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else { throw CocoaError(.fileReadCorruptFile) }
            let file = runtime.appendingPathComponent(path)
            guard file.resolvingSymlinksInPath().path.hasPrefix(runtime.resolvingSymlinksInPath().path + "/") else { throw CocoaError(.fileReadCorruptFile) }
            let data = try Data(contentsOf: file)
            let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            if digest == expected { continue }
            guard let team, isMachO(data), distributionSigned(file, team: team) else { throw CocoaError(.fileReadCorruptFile) }
        }
    }
    static func isMachO(_ data: Data) -> Bool {
        [Data([0xcf, 0xfa, 0xed, 0xfe]), Data([0xca, 0xfe, 0xba, 0xbe]), Data([0xfe, 0xed, 0xfa, 0xcf])].contains(data.prefix(4))
    }
    /// Team of the signed process hosting this plugin; nil for unsigned or ad-hoc hosts.
    static func hostTeam() -> String? {
        var code: SecCode?
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code else { return nil }
        var staticCode: SecStaticCode?
        guard SecCodeCopyStaticCode(code, [], &staticCode) == errSecSuccess, let staticCode else { return nil }
        return team(of: staticCode)
    }
    static func distributionSigned(_ file: URL, team expected: String) -> Bool {
        var code: SecStaticCode?
        var requirement: SecRequirement?
        guard expected.range(of: "^[A-Z0-9]{10}$", options: .regularExpression) != nil,
              SecStaticCodeCreateWithPath(file as CFURL, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString("anchor apple generic" as CFString, [], &requirement) == errSecSuccess, let requirement,
              SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures), requirement) == errSecSuccess
        else { return false }
        return team(of: code) == expected
    }
    private static func team(of code: SecStaticCode) -> String? {
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let values = info as? [String: Any] else { return nil }
        return values[kSecCodeInfoTeamIdentifier as String] as? String
    }
    static func sandbox(project: String, state: String, runtime: String, port: UInt16) -> String {
        func quote(_ s: String) -> String { String(decoding: try! JSONSerialization.data(withJSONObject: s, options: [.fragmentsAllowed, .withoutEscapingSlashes]), as: UTF8.self) }
        func canonical(_ path: String) -> String {
            guard let pointer = realpath(path, nil) else { return path }
            defer { free(pointer) }; return String(cString: pointer)
        }
        let project = canonical(project), state = canonical(state), runtime = canonical(runtime)
        let paths = [project, state, runtime]
        // Retain the reviewed legacy launcher profile: OS runtime reads are
        // allowed, user homes and temporary stores are denied outside the project.
        let exclusions = paths.map { "(require-not (subpath " + quote($0) + "))" }.joined(separator: " ")
        let parents = Set(paths.flatMap { path -> [String] in
            var url = URL(fileURLWithPath: path); var result: [String] = []
            while url.path != "/" { url.deleteLastPathComponent(); result.append(url.path) }
            return result
        }).map { "(require-not (literal " + quote($0) + "))" }.joined(separator: " ")
        return "(version 1)(deny default)(allow process* sysctl-read mach-lookup signal)(allow file-read*)(deny file-read-data (require-all (subpath \"/Users\") \(exclusions) \(parents)))(deny file-read-data (require-all (subpath \"/private/tmp\") \(exclusions) \(parents)))(deny file-read-data (require-all (subpath \"/private/var/folders\") \(exclusions) \(parents)))(allow file-ioctl (regex #\"^/dev/tty.*\"))(allow file-write* (subpath \(quote(project)))(subpath \(quote(state)))(literal \"/dev/null\")(literal \"/dev/tty\"))(allow network-outbound (remote tcp \"localhost:\(port)\"))"

    }
}
private final class GeminiTerminalBundle: NSObject {}
