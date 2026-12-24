// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import CryptoKit
import Security

/// Official CLI adapter. No shell input, provider credentials or raw auth output cross the bridge.
final class DouyinRuntime: @unchecked Sendable {
    static let version = "1.0.12"
    static let base = "https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/"
    private let queue = DispatchQueue(label: "co.guduu.douyin")
    private let lock = NSLock()
    private var active: Process?
    private var activeID: String?
    private var cancellations = Set<String>()
    enum Failure: Error { case invalid, cancelled, storage, install, process, response, accountChanged }

    func cancel(_ id: String) {
        lock.lock(); cancellations.insert(id); let process = activeID == id ? active : nil; lock.unlock()
        if let process, process.isRunning { process.terminate() }
    }
    private func check(_ id: String) throws {
        lock.lock(); let cancelled = cancellations.contains(id); lock.unlock()
        if cancelled { throw Failure.cancelled }
    }
    func perform(_ request: [String: String], completion: @escaping @Sendable (String) -> Void) {
        queue.async {
            let result: [String: Any]
            do { result = try self.execute(request) }
            catch { result = ["status": "failed", "reason": (error as? Failure).map { String(describing: $0) } ?? "local_failure"] }
            let data = (try? JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])) ?? Data()
            completion(String(decoding: data, as: UTF8.self))
        }
    }
    static func arguments(_ operation: String, videoID: String) throws -> [String] {
        switch operation {
        case "status": return ["auth", "status"]
        case "connect": return ["auth", "login", "--begin"]
        case "complete": return ["auth", "login", "--complete"]
        case "disconnect": return ["auth", "logout"]
        case "videos": return ["video", "list", "--count", "10"]
        case "favorites": return ["user", "favorites", "--count", "10"]
        case "text":
            guard videoID.range(of: "^[1-9][0-9]{0,19}$", options: .regularExpression) != nil else { throw Failure.invalid }
            return ["video", "text", "--data", "{\"item_id\":\"" + videoID + "\"}"]
        default: throw Failure.invalid
        }
    }
    private func directory(_ url: URL) throws {
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        guard (try url.resourceValues(forKeys: [.isSymbolicLinkKey])).isSymbolicLink != true else { throw Failure.storage }
    }
    private func key(_ account: String) throws -> SymmetricKey {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "co.guduu.douyin.sealed-state", kSecAttrAccount as String: account]
        var value: CFTypeRef?
        let result = SecItemCopyMatching((query.merging([kSecReturnData as String: true]) { _, b in b }) as CFDictionary, &value)
        if result == errSecSuccess, let data = value as? Data, data.count == 32 { return SymmetricKey(data: data) }
        guard result == errSecItemNotFound else { throw Failure.storage }
        let fresh = SymmetricKey(size: .bits256)
        let data = fresh.withUnsafeBytes { Data($0) }
        let fields = query.merging([kSecValueData as String: data, kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]) { _, b in b }
        guard SecItemAdd(fields as CFDictionary, nil) == errSecSuccess else { throw Failure.storage }
        return fresh
    }
    private func restore(_ sealed: URL, to root: URL, account: String) throws {
        guard FileManager.default.fileExists(atPath: sealed.path) else { return }
        let encrypted = try Data(contentsOf: sealed)
        guard encrypted.count < 32_000_000 else { throw Failure.storage }
        let data = try AES.GCM.open(AES.GCM.SealedBox(combined: encrypted), using: key(account), authenticating: Data(account.utf8))
        let files = try JSONDecoder().decode([String: Data].self, from: data)
        for (name, bytes) in files {
            guard Self.relativePath(name), bytes.count < 8_000_000 else { throw Failure.storage }
            let target = root.appendingPathComponent(name)
            try directory(target.deletingLastPathComponent())
            try bytes.write(to: target, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: target.path)
        }
    }
    static func relativePath(_ value: String) -> Bool {
        !value.isEmpty && !value.hasPrefix("/") && !value.contains("\\") && !value.contains("\0") &&
        value.split(separator: "/", omittingEmptySubsequences: false).allSatisfy { !$0.isEmpty && $0 != "." && $0 != ".." }
    }
    private func seal(_ root: URL, to destination: URL, account: String) throws {
        var files: [String: Data] = [:]; var total = 0
        guard let entries = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]) else { throw Failure.storage }
        for case let url as URL in entries {
            let metadata = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
            guard metadata.isSymbolicLink != true else { throw Failure.storage }
            if metadata.isRegularFile == true {
                let size = metadata.fileSize ?? 0; total += size
                guard size < 8_000_000, total < 20_000_000, files.count < 512 else { throw Failure.storage }
                files[String(url.path.dropFirst(root.path.count + 1))] = try Data(contentsOf: url)
            }
        }
        let data = try JSONEncoder().encode(files)
        guard let sealed = try AES.GCM.seal(data, using: key(account), authenticating: Data(account.utf8)).combined else { throw Failure.storage }
        try sealed.write(to: destination, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
    }
    /// Output goes to private temporary files so a full pipe cannot deadlock the child.
    private func run(_ executable: URL, _ arguments: [String], cwd: URL, environment: [String: String], id: String, seconds: Double = 60, limit: Int = 2_000_000) throws -> (Int32, Data) {
        try check(id)
        let output = cwd.appendingPathComponent(UUID().uuidString + ".out")
        FileManager.default.createFile(atPath: output.path, contents: nil, attributes: [.posixPermissions: 0o600])
        defer { try? FileManager.default.removeItem(at: output) }
        let handle = try FileHandle(forWritingTo: output)
        defer { try? handle.close() }
        let process = Process(); process.executableURL = executable; process.arguments = arguments
        process.currentDirectoryURL = cwd; process.environment = environment
        process.standardOutput = handle; process.standardError = FileHandle.nullDevice; process.standardInput = FileHandle.nullDevice
        try process.run()
        lock.lock(); active = process; activeID = id; lock.unlock()
        defer { lock.lock(); active = nil; activeID = nil; lock.unlock() }
        let deadline = Date().addingTimeInterval(seconds)
        do {
            while process.isRunning {
                try check(id)
                let size = (try output.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? 0
                guard Date() < deadline, size <= limit else { throw Failure.process }
                Thread.sleep(forTimeInterval: 0.05)
            }
        } catch {
            process.terminate()
            Thread.sleep(forTimeInterval: 0.1)
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
            process.waitUntilExit(); throw error
        }
        process.waitUntilExit()
        let data = try Data(contentsOf: output)
        guard data.count <= limit else { throw Failure.response }
        return (process.terminationStatus, data)
    }
    private func install(_ root: URL, id: String) throws -> URL {
        let binary = root.appendingPathComponent("douyin-open-cli")
        if FileManager.default.isExecutableFile(atPath: binary.path) { return binary }
        try directory(root)
        #if arch(arm64)
        let arch = "arm64"
        #else
        let arch = "amd64"
        #endif
        let name = "douyin-open-cli-" + Self.version + "-darwin-" + arch + ".tar.gz"
        let stage = root.appendingPathComponent(UUID().uuidString)
        try directory(stage); defer { try? FileManager.default.removeItem(at: stage) }
        let environment = ["PATH": "/usr/bin:/bin", "HOME": stage.path, "TMPDIR": stage.path]
        for file in [name, "SHA256SUMS-" + Self.version] {
            let (exit, _) = try run(URL(fileURLWithPath: "/usr/bin/curl"), ["--fail", "--silent", "--show-error", "--proto", "=https", "--connect-timeout", "15", "--max-time", "120", "--max-filesize", "100000000", "--output", stage.appendingPathComponent(file).path, Self.base + file], cwd: stage, environment: environment, id: id, seconds: 130)
            guard exit == 0 else { throw Failure.install }
        }
        let manifest = try String(contentsOf: stage.appendingPathComponent("SHA256SUMS-" + Self.version), encoding: .utf8)
        let rows = manifest.split(separator: "\n").map { $0.split(whereSeparator: { $0.isWhitespace }).map(String.init) }.filter { $0.count == 2 && $0[1] == name }
        let archive = try Data(contentsOf: stage.appendingPathComponent(name), options: .mappedIfSafe)
        let digest = SHA256.hash(data: archive).map { String(format: "%02x", $0) }.joined()
        guard rows.count == 1, rows[0][0] == digest else { throw Failure.install }
        let tar = URL(fileURLWithPath: "/usr/bin/tar")
        let (listed, names) = try run(tar, ["-tzf", stage.appendingPathComponent(name).path], cwd: stage, environment: environment, id: id)
        let paths = String(decoding: names, as: UTF8.self).split(separator: "\n").map(String.init)
        guard listed == 0, !paths.isEmpty, paths.allSatisfy({ Self.relativePath($0.hasSuffix("/") ? String($0.dropLast()) : $0) }) else { throw Failure.install }
        let (typed, types) = try run(tar, ["-tvzf", stage.appendingPathComponent(name).path], cwd: stage, environment: environment, id: id)
        guard typed == 0, String(decoding: types, as: UTF8.self).split(separator: "\n").allSatisfy({ $0.first == "-" || $0.first == "d" }) else { throw Failure.install }
        let (extracted, _) = try run(tar, ["-xzf", stage.appendingPathComponent(name).path, "-C", stage.path], cwd: stage, environment: environment, id: id)
        guard extracted == 0 else { throw Failure.install }
        let candidate = stage.appendingPathComponent("douyin-open-cli")
        guard FileManager.default.isExecutableFile(atPath: candidate.path) else { throw Failure.install }
        let skills = stage.appendingPathComponent("skills")
        if FileManager.default.fileExists(atPath: skills.path) {
            let installedSkills = root.appendingPathComponent("skills")
            if FileManager.default.fileExists(atPath: installedSkills.path) { try FileManager.default.removeItem(at: installedSkills) }
            try FileManager.default.moveItem(at: skills, to: installedSkills)
        }
        try FileManager.default.moveItem(at: candidate, to: binary)
        return binary
    }
    private func execute(_ request: [String: String]) throws -> [String: Any] {
        guard Set(request.keys).isSubset(of: ["id", "operation", "account", "action", "video_id"]),
              let id = request["id"], UUID(uuidString: id) != nil,
              let account = request["account"], account.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil,
              let action = request["action"] else { throw Failure.invalid }
        let args = try Self.arguments(action, videoID: request["video_id"] ?? "")
        let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
        let root = support.appendingPathComponent("Douyin/" + account)
        try directory(root)
        var excluded = URLResourceValues(); excluded.isExcludedFromBackup = true
        var privateRoot = root; try privateRoot.setResourceValues(excluded)
        let state = root.appendingPathComponent("active-state")
        if FileManager.default.fileExists(atPath: state.path) { try FileManager.default.removeItem(at: state) }
        let installRoot = root.appendingPathComponent("installation")
        let sealed = root.appendingPathComponent("state.sealed")
        if action == "disconnect" {
            if FileManager.default.fileExists(atPath: sealed.path) { try FileManager.default.removeItem(at: sealed) }
            return ["status": "disconnected"]
        }
        if action == "status", !FileManager.default.isExecutableFile(atPath: installRoot.appendingPathComponent("douyin-open-cli").path) { return ["status": "not_installed"] }
        if action != "connect", !FileManager.default.fileExists(atPath: sealed.path) { return ["status": "disconnected"] }
        let binary = try install(installRoot, id: id)
        try directory(state); defer { try? FileManager.default.removeItem(at: state) }
        try restore(sealed, to: state, account: account)
        for child in ["home", "auth", "config", "tmp"] { try directory(state.appendingPathComponent(child)) }
        let environment = ["PATH": "/usr/bin:/bin", "HOME": state.appendingPathComponent("home").path,
            "TMPDIR": state.appendingPathComponent("tmp").path, "LANG": "en_US.UTF-8",
            "DOUYIN_OPEN_CLI_AUTH_DIR": state.appendingPathComponent("auth").path,
            "DOUYIN_OPEN_CLI_CONFIG_DIR": state.appendingPathComponent("config").path,
            "XDG_CONFIG_HOME": state.appendingPathComponent("config").path]
        if ["videos", "favorites", "text"].contains(action) {
            let (_, bytes) = try run(binary, ["auth", "status"], cwd: state, environment: environment, id: id)
            let current = (try JSONSerialization.jsonObject(with: bytes) as? [String: Any])?["data"] as? [String: Any] ?? [:]
            guard let expected = try? String(contentsOf: state.appendingPathComponent("binding"), encoding: .utf8),
                  !expected.isEmpty, current["open_id"] as? String == expected else { throw Failure.accountChanged }
        }
        let (exit, output) = try run(binary, args, cwd: state, environment: environment, id: id)
        guard let json = try JSONSerialization.jsonObject(with: output) as? [String: Any] else { throw Failure.response }
        let data = json["data"] as? [String: Any] ?? [:]
        if exit != 0 || (json["ok"] as? Bool) == false {
            try seal(state, to: sealed, account: account)
            let error = json["error"] as? [String: Any] ?? [:]
            let code = error["code"] as? String ?? "REQUEST_FAILED"
            return ["status": code == "AUTH_REQUIRED" ? "reauth" : "failed", "reason": Self.safeCode(code)]
        }
        if ["connect", "complete"].contains(action), data["status"] as? String == "pending" {
            guard let path = data["qr_image_path"] as? String else { throw Failure.response }
            let qr = URL(fileURLWithPath: path).resolvingSymlinksInPath()
            guard qr.path.hasPrefix(state.resolvingSymlinksInPath().path + "/"), (try qr.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? Int.max < 1_000_000 else { throw Failure.response }
            let image = try Data(contentsOf: qr)
            try seal(state, to: sealed, account: account)
            return ["status": "pending", "qr": image.base64EncodedString(), "expires_at": data["expires_at"] ?? NSNull(), "retry_after_seconds": data["retry_after_seconds"] ?? 3]
        }
        if ["connect", "complete", "status"].contains(action) {
            let statusData: [String: Any]
            if action == "status" { statusData = data }
            else {
                let (_, bytes) = try run(binary, ["auth", "status"], cwd: state, environment: environment, id: id)
                statusData = (try JSONSerialization.jsonObject(with: bytes) as? [String: Any])?["data"] as? [String: Any] ?? [:]
            }
            guard let openID = statusData["open_id"] as? String, !openID.isEmpty else { return ["status": "disconnected"] }
            let binding = state.appendingPathComponent("binding")
            if let previous = try? String(contentsOf: binding, encoding: .utf8), previous != openID { throw Failure.accountChanged }
            try Data(openID.utf8).write(to: binding, options: .atomic)
            try seal(state, to: sealed, account: account)
            return ["status": statusData["logged_in"] as? Bool == true ? "authorized" : "reauth", "account": String(SHA256.hash(data: Data(openID.utf8)).map { String(format: "%02x", $0) }.joined().prefix(12)),
                "token_expired": statusData["token_expired"] ?? false, "missing_scopes": statusData["missing_scopes"] ?? []]
        }
        let payload = Self.content(data)
        guard let fields = payload as? [String: Any], !fields.isEmpty else { throw Failure.response }
        try seal(state, to: sealed, account: account)
        return ["status": "verified", "operation": action, "payload": payload, "observed_at": Date().timeIntervalSince1970]
    }
    static func safeCode(_ value: String) -> String {
        value.range(of: "^[A-Za-z0-9_]{1,80}$", options: .regularExpression) != nil ? value : "REQUEST_FAILED"
    }
    /// Keep content fields only; arbitrary nested provider metadata is never forwarded.
    static func content(_ value: Any, depth: Int = 0) -> Any {
        guard depth < 8 else { return NSNull() }
        if let list = value as? [Any] { return list.prefix(30).map { content($0, depth: depth + 1) } }
        if let fields = value as? [String: Any] {
            let allowed: Set<String> = ["data", "items", "list", "videos", "video_list", "aweme_list", "aweme_id", "item_id", "id", "title", "desc", "description", "create_time", "duration", "high_quality_text", "text", "has_more", "cursor", "Cursor", "HasMore", "Items", "Videos", "Title", "Description", "ItemId", "VideoId"]
            return Dictionary(uniqueKeysWithValues: fields.filter { allowed.contains($0.key) }.map { key, value in
                let identifier = ["aweme_id", "item_id", "id", "ItemId", "VideoId"].contains(key)
                return (key, identifier && value is NSNumber ? String(describing: value) : content(value, depth: depth + 1))
            })
        }
        if let text = value as? String { return String(text.prefix(32_000)) }
        if value is NSNumber || value is NSNull { return value }
        return NSNull()
    }
}
