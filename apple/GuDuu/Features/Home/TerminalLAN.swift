// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
@preconcurrency import Network
import CryptoKit
import Observation

struct TerminalReplayWindow {
    private var seen: [String: TimeInterval] = [:]
    mutating func accept(id: String, timestamp: TimeInterval, now: TimeInterval) -> Bool {
        guard UUID(uuidString: id) != nil, timestamp.isFinite, abs(now - timestamp) < 30 else { return false }
        seen = seen.filter { now - $0.value < 90 }
        guard seen[id] == nil, seen.count < 2048 else { return false }
        seen[id] = now
        return true
    }
}

/// Why a pairing code was refused, so the page can say what to do next.
enum TerminalPairFailure: String, Error {
    case invalidCode = "code_invalid", expiredCode = "code_expired", macMissing = "mac_missing"
}

struct TerminalPairCode: Equatable {
    static let prefix = "guduu-terminal:"
    let host: String
    let secret: Data
    let expires: TimeInterval
    init(_ text: String, now: TimeInterval = Date().timeIntervalSince1970) throws {
        guard text.hasPrefix(Self.prefix), text.count < 2000,
              let bytes = Data(base64Encoded: String(text.dropFirst(Self.prefix.count))),
              let value = try? JSONDecoder().decode(NodeJSON.self, from: bytes),
              value["v"].number == 1, !value["host"].text.isEmpty,
              let secret = Data(base64Encoded: value["key"].text), secret.count == 32 else { throw TerminalPairFailure.invalidCode }
        guard value["expires"].number > now else { throw TerminalPairFailure.expiredCode }
        host = value["host"].text; self.secret = secret; expires = value["expires"].number
    }
}

/// A session-scoped, out-of-band pairing secret protects every LAN message.
/// No credentials or shell input are sent over the legacy plaintext CLI protocol.
enum TerminalWire {
    static func encrypt(_ value: NodeJSON, key: SymmetricKey, context: String) throws -> Data {
        let clear = try JSONEncoder().encode(value)
        guard clear.count <= 150_000, let box = try AES.GCM.seal(clear, using: key, authenticating: Data(context.utf8)).combined else { throw AuthFailure.invalidResponse }
        var length = UInt32(box.count).bigEndian
        return withUnsafeBytes(of: &length) { Data($0) } + box
    }
    static func decrypt(_ data: Data, key: SymmetricKey, context: String) throws -> NodeJSON {
        guard data.count <= 150_032 else { throw AuthFailure.invalidResponse }
        return try JSONDecoder().decode(NodeJSON.self, from: AES.GCM.open(AES.GCM.SealedBox(combined: data), using: key, authenticating: Data(context.utf8)))
    }
    static func receive(_ connection: NWConnection) async throws -> Data {
        let header = try await bytes(connection, count: 4)
        let size = header.reduce(0) { ($0 << 8) | Int($1) }
        guard (28...150_032).contains(size) else { throw AuthFailure.invalidResponse }
        return try await bytes(connection, count: size)
    }
    private static func bytes(_ connection: NWConnection, count: Int) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: count, maximumLength: count) { data, _, _, error in
                if let data, data.count == count { continuation.resume(returning: data) }
                else { continuation.resume(throwing: error ?? URLError(.badServerResponse)) }
            }
        }
    }
    static func send(_ data: Data, on connection: NWConnection) async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            connection.send(content: data, completion: .contentProcessed { error in
                if let error { continuation.resume(throwing: error) } else { continuation.resume() }
            })
        }
    }
}

@MainActor @Observable
final class TerminalLAN {
    struct Host: Identifiable { let id: String; let endpoint: NWEndpoint }
    var hosts: [Host] = []
    var pairingCode = ""
    var connected = false
    var sharing = false
    var notice = ""
    private var listener: NWListener?
    private var browser: NWBrowser?
    private var connections: [UUID: NWConnection] = [:]
    private var key: SymmetricKey?
    private var hostID = ""
    private var account = ""
    private var expires: TimeInterval = 0
    private var replay = TerminalReplayWindow()
    private var endpoint: NWEndpoint?
    private var handler: ((String, [String: String]) async -> NodeJSON)?
    private var generation = UUID()
    private var requestBusy = false
    private var lastContact = Date.distantPast
    private var contactWatch: Task<Void, Never>?
    /// The pairing still holds, so a dropped connection can continue without a new code.
    var canReconnect: Bool { endpoint != nil && key != nil && Date().timeIntervalSince1970 < expires }
    private var context: String { "guduu-terminal-v1|" + account + "|" + hostID }

    func host(account: String, handler: @escaping (String, [String: String]) async -> NodeJSON) throws {
        stop(); self.account = account; self.handler = handler
        hostID = UUID().uuidString.lowercased(); key = SymmetricKey(size: .bits256)
        expires = Date().addingTimeInterval(8 * 3600).timeIntervalSince1970
        let secret = key!.withUnsafeBytes { Data($0).base64EncodedString() }
        let code: NodeJSON = .object(["v": .number(1), "host": .string(hostID), "key": .string(secret), "expires": .number(expires)])
        pairingCode = TerminalPairCode.prefix + (try JSONEncoder().encode(code)).base64EncodedString()
        let parameters = NWParameters.tcp; parameters.includePeerToPeer = true
        let listener = try NWListener(using: parameters)
        listener.service = NWListener.Service(name: hostID, type: "_guduu-term2._tcp")
        let expected = generation
        listener.newConnectionHandler = { [weak self] connection in
            Task { @MainActor in
                guard self?.generation == expected else { connection.cancel(); return }; self?.accept(connection)
            }
        }
        listener.stateUpdateHandler = { [weak self] state in
            Task { @MainActor in
                guard self?.generation == expected else { return }
                if case .ready = state { self?.sharing = true; self?.notice = "" }
                if case .waiting = state { self?.notice = "network_failed" }
                if case .failed = state { self?.stop(); self?.notice = "network_failed" }
            }
        }
        self.listener = listener; listener.start(queue: .main)
    }
    private func accept(_ connection: NWConnection) {
        guard connections.count < 4, let key, sharing, Date().timeIntervalSince1970 < expires else { connection.cancel(); return }
        let id = UUID(); let generation = generation; let context = context
        connections[id] = connection
        connection.start(queue: .main)
        let timeout = Task { try? await Task.sleep(for: .seconds(8)); if !Task.isCancelled { connection.cancel() } }
        Task {
            defer { timeout.cancel(); connection.cancel(); connections.removeValue(forKey: id) }
            do {
                let frame = try await TerminalWire.receive(connection)
                let request = try TerminalWire.decrypt(frame, key: key, context: context)
                guard self.generation == generation, sharing,
                      Set(request.dictionary.keys) == ["id", "time", "operation", "parameters"],
                      UUID(uuidString: request["id"].text) != nil,
                      abs(Date().timeIntervalSince1970 - request["time"].number) < 30,
                      ["poll", "input"].contains(request["operation"].text),
                      request["parameters"].dictionary.values.allSatisfy({ if case .string = $0 { return true }; return false }) else { throw AuthFailure.invalidResponse }
                guard replay.accept(id: request["id"].text, timestamp: request["time"].number, now: Date().timeIntervalSince1970) else { throw AuthFailure.invalidResponse }
                noteContact()
                let operation = request["operation"].text
                let params = request["parameters"].dictionary.mapValues(\.text)
                guard Set(params.keys) == (operation == "poll" ? ["cursor"] : ["data"]) else { throw AuthFailure.invalidResponse }
                let result = await handler?(operation, params) ?? .null
                guard self.generation == generation, sharing else { throw AuthFailure.cancelled }
                let response = try TerminalWire.encrypt(result, key: key, context: context + "|reply|" + request["id"].text)
                try await TerminalWire.send(response, on: connection)
            } catch { /* Fail closed without exposing a protocol or credential oracle. */ }
        }
    }
    /// The Mac shows a phone as connected while its requests keep arriving.
    private func noteContact() {
        lastContact = Date()
        guard !connected else { return }
        connected = true
        contactWatch = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard let self, !Task.isCancelled else { return }
                if Date().timeIntervalSince(self.lastContact) > 8 { self.connected = false; return }
            }
        }
    }
    func stopBrowsing() { browser?.cancel(); browser = nil; hosts = [] }
    func browse(account: String) {
        guard browser == nil else { return }
        self.account = account
        let parameters = NWParameters.tcp; parameters.includePeerToPeer = true
        let browser = NWBrowser(for: .bonjour(type: "_guduu-term2._tcp", domain: nil), using: parameters)
        browser.browseResultsChangedHandler = { [weak self] results, _ in
            Task { @MainActor in
                self?.hosts = results.compactMap { result in
                    guard case .service(let name, _, _, _) = result.endpoint else { return nil }
                    return Host(id: name, endpoint: result.endpoint)
                }
            }
        }
        browser.stateUpdateHandler = { [weak self, weak browser] state in
            Task { @MainActor in
                guard let self, let browser, self.browser === browser else { return }
                switch state {
                case .ready: if self.notice == "network_failed" { self.notice = "" }
                case .waiting: self.notice = "network_failed" // Local network access is off, or there is no network.
                case .failed: self.stopBrowsing(); self.notice = "network_failed"
                default: break
                }
            }
        }
        self.browser = browser; browser.start(queue: .main)
    }
    func pair(_ code: String) async throws {
        let value = try TerminalPairCode(code)
        // A code scanned right after opening the page can arrive before the Mac is discovered.
        var host = hosts.first { $0.id == value.host }
        for _ in 0..<32 where host == nil {
            try await Task.sleep(for: .milliseconds(250))
            host = hosts.first { $0.id == value.host }
        }
        guard let host else { throw TerminalPairFailure.macMissing }
        endpoint = host.endpoint; hostID = host.id; key = SymmetricKey(data: value.secret); expires = value.expires
        do {
            let response = try await request("poll", parameters: ["cursor": "0"])
            guard ["running", "exited"].contains(response["status"].text) else { throw AuthFailure.invalidResponse }
        } catch { endpoint = nil; key = nil; throw error }
        connected = true; notice = ""
    }
    func request(_ operation: String, parameters: [String: String]) async throws -> NodeJSON {
        guard let endpoint, let key, !requestBusy, Date().timeIntervalSince1970 < expires else { throw AuthFailure.invalidResponse }
        requestBusy = true; defer { requestBusy = false }
        let generation = generation; let id = UUID().uuidString; let context = context
        let value: NodeJSON = .object(["id": .string(id), "time": .number(Date().timeIntervalSince1970), "operation": .string(operation), "parameters": .object(parameters.mapValues(NodeJSON.string))])
        let frame = try TerminalWire.encrypt(value, key: key, context: context)
        let options = NWParameters.tcp; options.includePeerToPeer = true
        let connection = NWConnection(to: endpoint, using: options)
        let connectionID = UUID(); connections[connectionID] = connection
        connection.start(queue: .main)
        let timeout = Task { try? await Task.sleep(for: .seconds(6)); if !Task.isCancelled { connection.cancel() } }
        defer { timeout.cancel(); connection.cancel(); connections.removeValue(forKey: connectionID) }
        do {
            try await TerminalWire.send(frame, on: connection)
            let response = try await TerminalWire.receive(connection)
            guard generation == self.generation else { throw AuthFailure.cancelled }
            return try TerminalWire.decrypt(response, key: key, context: context + "|reply|" + id)
        } catch {
            connected = false; throw error
        }
    }
    func stop() {
        generation = UUID(); listener?.cancel(); listener = nil; browser?.cancel(); browser = nil
        contactWatch?.cancel(); contactWatch = nil; notice = ""
        connections.values.forEach { $0.cancel() }; connections.removeAll()
        key = nil; endpoint = nil; handler = nil; pairingCode = ""; sharing = false; connected = false
        hosts = []; replay = TerminalReplayWindow()
    }
}
