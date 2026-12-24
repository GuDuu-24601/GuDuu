// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Darwin

/// One PTY per signed-in app session. The host app's sandbox is retained.
final class LocalTerminal: @unchecked Sendable {
    private let queue = DispatchQueue(label: "co.guduu.local-terminal")
    private var master: Int32 = -1
    private var pid: pid_t = 0
    /// forkpty makes the shell a session and group leader; its group outlives the leader's exit.
    private var group: pid_t = 0
    private var owner = ""
    private var session = ""
    private var output = Data()
    private var offset = 0
    private var source: DispatchSourceRead?
    private var exitCode: Int32?
    deinit { if master >= 0 { close(master) }; if group > 0 { kill(-group, SIGHUP); kill(-group, SIGKILL) } }

    func perform(_ request: [String: String], launch: [String]? = nil, environment: [String]? = nil, completion: @escaping @Sendable (String) -> Void) {
        queue.async {
            let result = self.handle(request, launch: launch, environment: environment)
            let bytes = (try? JSONSerialization.data(withJSONObject: result)) ?? Data()
            completion(String(decoding: bytes, as: UTF8.self))
        }
    }
    private func stop() {
        if group > 0 { kill(-group, SIGHUP) }
        if pid > 0 { kill(pid, SIGHUP) }
        source?.cancel(); source = nil
        if master >= 0 { close(master); master = -1 }
        if pid > 0 || group > 0 {
            // This runs on the dedicated PTY queue. Reap before acknowledging
            // stop, keeping the PID reserved until the process group is killed.
            // Background jobs keep the group alive after the shell exits, so kill it regardless.
            usleep(200_000)
            if group > 0 { kill(-group, SIGKILL) }
            if pid > 0 {
                let child = pid
                kill(child, SIGKILL)
                var status: Int32 = 0
                while waitpid(child, &status, 0) < 0 && errno == EINTR {}
            }
        }
        pid = 0; group = 0; session = ""; owner = ""; output.removeAll(); offset = 0
    }
    /// Writes all bytes to the non-blocking PTY within a short deadline. While waiting it keeps
    /// draining output: the shell echoes input, and a full output buffer would stall its reads.
    private func writeAll(_ data: Data, deadline: TimeInterval = 2) -> Int {
        var written = 0
        let end = Date().addingTimeInterval(deadline)
        while written < data.count, master >= 0 {
            let count = data.withUnsafeBytes { write(master, $0.baseAddress! + written, data.count - written) }
            if count > 0 { written += count; continue }
            if count < 0 && errno == EINTR { continue }
            guard count < 0, errno == EAGAIN || errno == EWOULDBLOCK else { break }
            let remaining = end.timeIntervalSinceNow
            guard remaining > 0 else { break }
            var ready = pollfd(fd: master, events: Int16(POLLOUT | POLLIN), revents: 0)
            if poll(&ready, 1, Int32(min(remaining, 0.25) * 1000)) < 0 && errno != EINTR { break }
            readAvailable()
        }
        return written
    }
    private func handle(_ request: [String: String], launch: [String]?, environment: [String]?) -> [String: Any] {
        guard let account = request["account"], account.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil else { return ["status": "invalid"] }
        let operation = request["action"] ?? ""
        if operation == "start" {
            guard pid == 0, let path = request["directory"], path.hasPrefix("/"), !path.contains("\0"),
                  let requested = request["session"], UUID(uuidString: requested) != nil else { return ["status": "busy"] }
            var isDirectory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory), isDirectory.boolValue else { return ["status": "invalid_directory"] }
            // Allocate all argument storage before fork. The child only invokes POSIX calls.
            let args = (launch ?? ["/bin/zsh", "-f", "-i"]).map { (value: String) in strdup(value) } + [nil]
            let home = FileManager.default.homeDirectoryForCurrentUser.path
            let env = (environment ?? ["PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "TERM=xterm-256color", "COLORTERM=truecolor", "LANG=en_US.UTF-8", "HOME=" + home, "SHELL=/bin/zsh", "TMPDIR=" + NSTemporaryDirectory()]).map { (value: String) in strdup(value) } + [nil]
            let dir = strdup(path)
            defer { args.forEach { free($0) }; env.forEach { free($0) }; free(dir) }
            var fd: Int32 = -1
            var size = winsize(ws_row: 28, ws_col: 100, ws_xpixel: 0, ws_ypixel: 0)
            let child: pid_t = args.withUnsafeBufferPointer { argv in
                env.withUnsafeBufferPointer { environment in
                    let forked = forkpty(&fd, nil, nil, &size)
                    if forked == 0 {
                        if chdir(dir!) != 0 { _exit(126) }
                        execve(argv[0]!, argv.baseAddress!, environment.baseAddress!)
                        _exit(127)
                    }
                    return forked
                }
            }
            guard child > 0 else { return ["status": "sandbox_denied"] }
            master = fd; pid = child; group = child; owner = account; session = requested; exitCode = nil
            output.removeAll(); offset = 0
            _ = fcntl(fd, F_SETFL, O_NONBLOCK)
            let reader = DispatchSource.makeReadSource(fileDescriptor: fd, queue: queue)
            reader.setEventHandler { [weak self] in self?.readAvailable() }
            source = reader; reader.resume()
            return ["status": "running", "session": session]
        }
        guard owner == account, request["session"] == session, !session.isEmpty else { return ["status": "session_changed"] }
        switch operation {
        case "stop": stop(); return ["status": "stopped"]
        case "input":
            guard master >= 0, let text = request["data"], let data = Data(base64Encoded: text), data.count <= 16384 else { return ["status": "invalid"] }
            let written = writeAll(data)
            return ["status": written == data.count ? "accepted" : "input_uncertain"]
        case "resize":
            guard master >= 0, let columns = Int(request["columns"] ?? ""), let rows = Int(request["rows"] ?? ""), (10...400).contains(columns), (2...200).contains(rows) else { return ["status": "invalid"] }
            var size = winsize(ws_row: UInt16(rows), ws_col: UInt16(columns), ws_xpixel: 0, ws_ypixel: 0)
            let result = ioctl(master, TIOCSWINSZ, &size)
            return ["status": result == 0 ? "accepted" : "failed"]
        case "poll":
            readAvailable()
            let cursor = max(0, Int(request["cursor"] ?? "0") ?? 0)
            let from = max(offset, min(cursor, offset + output.count))
            let bytes = output.dropFirst(from - offset).prefix(65536)
            return ["status": exitCode == nil ? "running" : "exited", "session": session,
                    "cursor": from + bytes.count, "gap": cursor < offset, "data": Data(bytes).base64EncodedString(), "exit_code": exitCode.map { $0 as Any } ?? NSNull()]
        default: return ["status": "invalid"]
        }
    }
    private func readAvailable() {
        guard master >= 0 else { return }
        var buffer = [UInt8](repeating: 0, count: 16384)
        while true {
            let count = read(master, &buffer, buffer.count)
            if count <= 0 { break }
            output.append(contentsOf: buffer.prefix(count))
            if output.count > 2_000_000 { let removed = output.count - 2_000_000; output.removeFirst(removed); offset += removed }
        }
        if pid > 0 {
            var status: Int32 = 0
            if waitpid(pid, &status, WNOHANG) == pid {
                exitCode = (status & 127) == 0 ? (status >> 8) & 255 : 128 + (status & 127); pid = 0
                // The shell is gone; end jobs it left in its group while the group ID is still held by them.
                if group > 0 { kill(-group, SIGHUP); kill(-group, SIGKILL); group = 0 }
                source?.cancel(); source = nil; close(master); master = -1
            }
        }
    }
}
