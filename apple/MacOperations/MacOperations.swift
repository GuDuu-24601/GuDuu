// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import ScreenCaptureKit
import Foundation
import Darwin

/// Loaded only by the Catalyst client. It retains the containing app's sandbox.
@objc(GuDuuMacOperations)
final class MacOperations: NSObject, GuDuuMacOperationsProtocol, @unchecked Sendable {
    private let rootOverride: URL?
    override init() { rootOverride = nil; super.init() }
    init(testRoot: URL) { rootOverride = testRoot; super.init() }
    private let lock = NSLock()
    private var processes: [String: pid_t] = [:]
    private var cancelled: Set<String> = []
    private let douyin = DouyinRuntime()
    private let terminal = GeminiTerminal()
    private func encode(_ value: [String: Any]) -> String {
        String(data: (try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])) ?? Data(), encoding: .utf8) ?? "{}"
    }
    func status() -> String {
        encode(["version": 1, "command": "app_sandbox", "screen": CGPreflightScreenCaptureAccess() ? "granted" : "permission_required",
                "input": AXIsProcessTrusted() ? "granted" : "permission_required"])
    }
    func placeWindowButtons(center: Double, except title: String) {
        MainActor.assumeIsolated { WindowButtons.shared.start(center: center, except: title) }
    }
    func dragWindow(_ step: String) { MainActor.assumeIsolated { WindowButtons.shared.drag(step) } }
    func cancel(_ operation: String) {
        douyin.cancel(operation)
        lock.lock(); cancelled.insert(operation); let pid = processes[operation]; lock.unlock()
        if let pid { kill(-pid, SIGTERM) }
    }
    private func stopped(_ id: String) -> Bool { lock.lock(); defer { lock.unlock() }; return cancelled.contains(id) }
    func perform(_ request: String, completion: @escaping @Sendable (String) -> Void) {
        guard let bytes = request.data(using: .utf8), let value = try? JSONSerialization.jsonObject(with: bytes) as? [String: String],
              let id = value["id"], UUID(uuidString: id) != nil else { completion(encode(["status": "invalid"])); return }
        switch value["operation"] {
        case "terminal": terminal.perform(value, completion: completion)
        case "douyin": douyin.perform(value, completion: completion)
        case "command":
            DispatchQueue.global(qos: .userInitiated).async { completion(self.command(value, id: id)) }
        case "screen":
            Task { @MainActor in
                do {
                    guard !self.stopped(id) else { throw CancellationError() }
                    guard CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() else {
                        completion(self.encode(["status": "permission_required", "permission": "screen"])); return
                    }
                    let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                    guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) else { throw CocoaError(.featureUnsupported) }
                    let filter = SCContentFilter(display: display, excludingWindows: [])
                    let configuration = SCStreamConfiguration()
                    configuration.width = min(display.width, 1920)
                    configuration.height = max(1, display.height * configuration.width / max(1, display.width))
                    configuration.showsCursor = true
                    let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: configuration)
                    guard !self.stopped(id), let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]), data.count <= 4 * 1024 * 1024 else { throw CocoaError(.fileReadTooLarge) }
                    completion(self.encode(["status": "verified", "image": data.base64EncodedString(), "display": display.displayID, "width": image.width, "height": image.height]))
                } catch { completion(self.encode(["status": self.stopped(id) ? "cancelled" : "unconfirmed"])) }
            }
        default: completion(encode(["status": "unsupported"]))
        }
    }
    /// Separate process group, stripped environment, bounded runtime/output, no automatic retry.
    private func command(_ request: [String: String], id: String) -> String {
        guard let command = request["command"], !command.isEmpty, command.utf8.count <= 6000, !command.contains("\0"), !stopped(id) else { return encode(["status": "invalid"]) }
        let fm = FileManager.default
        guard let root = rootOverride ?? (try? fm.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)) else { return encode(["status": "unavailable"]) }
        let directory = root.appendingPathComponent("CommandTasks/" + id, isDirectory: true)
        do { try fm.createDirectory(at: directory, withIntermediateDirectories: true) } catch { return encode(["status": "unavailable"]) }
        let output = directory.appendingPathComponent("output.txt")
        let fd = open(output.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, S_IRUSR | S_IWUSR)
        guard fd >= 0 else { return encode(["status": "unconfirmed", "reason": "already_dispatched"]) }
        defer { close(fd) }
        var actions: posix_spawn_file_actions_t?
        var attributes: posix_spawnattr_t?
        guard posix_spawn_file_actions_init(&actions) == 0, posix_spawnattr_init(&attributes) == 0 else { return encode(["status": "unavailable"]) }
        defer { posix_spawn_file_actions_destroy(&actions); posix_spawnattr_destroy(&attributes) }
        guard posix_spawn_file_actions_adddup2(&actions, fd, STDOUT_FILENO) == 0,
              posix_spawn_file_actions_adddup2(&actions, fd, STDERR_FILENO) == 0,
              posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0) == 0,
              posix_spawn_file_actions_addchdir_np(&actions, directory.path) == 0,
              posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETPGROUP)) == 0,
              posix_spawnattr_setpgroup(&attributes, 0) == 0 else { return encode(["status": "unavailable"]) }
        let quoted = "\"" + directory.resolvingSymlinksInPath().path.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
        let readable = "(require-any (literal \"/\") (literal \"/private\") (subpath \"/System\") (subpath \"/usr\") (subpath \"/bin\") (subpath \"/sbin\") (subpath \"/private/etc\") (subpath \"/dev\") (subpath \"/Library/Apple\") (subpath \"/private/preboot\") (subpath \"/private/var/db/com.apple.dyld\") (subpath \"/Library/Caches/com.apple.dyld\") (subpath " + quoted + "))"
        let profile = "(version 1)(allow default)(deny network*)(deny file-read-data (require-not " + readable + "))(deny file-write* (require-not (require-any (subpath " + quoted + ")(literal \"/dev/null\"))))"
        let arguments = ["/usr/bin/sandbox-exec", "-p", profile, "/bin/zsh", "-f", "-c", command].map { strdup($0) } + [nil]
        let environment = ["PATH=/usr/bin:/bin", "HOME=" + directory.path, "TMPDIR=" + directory.path, "LANG=en_US.UTF-8"].map { strdup($0) } + [nil]
        defer { arguments.forEach { free($0) }; environment.forEach { free($0) } }
        var pid: pid_t = 0
        let result = arguments.withUnsafeBufferPointer { argv in
            environment.withUnsafeBufferPointer { env in
                posix_spawn(&pid, "/usr/bin/sandbox-exec", &actions, &attributes, argv.baseAddress!, env.baseAddress!)
            }
        }
        guard result == 0 else { return encode(["status": "unavailable", "reason": "sandbox_or_spawn_denied"]) }
        lock.lock(); processes[id] = pid; lock.unlock()
        defer { lock.lock(); processes.removeValue(forKey: id); lock.unlock() }
        let deadline = Date().addingTimeInterval(30)
        var status: Int32 = 0
        var interrupted = false
        while true {
            let waited = waitpid(pid, &status, WNOHANG)
            if waited == pid { break }
            if waited < 0 {
                if errno == EINTR { continue }
                interrupted = true; break
            }
            var metadata = stat(); _ = fstat(fd, &metadata)
            if stopped(id) || Date() >= deadline || metadata.st_size > 1024 * 1024 {
                interrupted = true; kill(-pid, SIGTERM); usleep(100_000); kill(-pid, SIGKILL)
                _ = waitpid(pid, &status, 0); break
            }
            usleep(20_000)
        }
        // A completed foreground shell must not leave detached work running.
        kill(-pid, SIGKILL)
        let handle = try? FileHandle(forReadingFrom: output)
        let data = (try? handle?.read(upToCount: 64000)) ?? Data()
        try? handle?.close()
        let exit = (status >> 8) & 0xff
        return encode(["status": interrupted ? "unconfirmed" : (status & 0x7f) == 0 && exit == 0 ? "verified" : "failed",
                       "exit_code": exit, "signal": status & 0x7f, "output": String(decoding: data, as: UTF8.self), "directory": directory.path,
                       "partial": ((try? fm.attributesOfItem(atPath: output.path)[.size] as? NSNumber)?.intValue ?? 0) > 64000])
    }
}
