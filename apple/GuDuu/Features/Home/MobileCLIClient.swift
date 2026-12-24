// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import Network
import UIKit
import CryptoKit

@MainActor @Observable
final class MobileCLIClient {
    struct DiscoveredMac: Identifiable {
        let id: String
        var name: String
        var endpoint: NWEndpoint
        var shell: String
        var hasSession: Bool
        var actorMatched: Bool
        var incomingOfferID: String?
        var incomingPIN: String?
    }
    struct SyncedTurn: Identifiable {
        let id: String
        var kind: String // "user" | "assistant" | "command"
        var text: String
        var commandOutput: String?
        var exitCode: Int?
        var state: String?
    }
    struct SyncedSlot: Identifiable {
        let id: String
        var shortTitle: String
        var fullTitle: String
        var started: Bool
        var path: String?
        var project: String?
        var modelName: String
        var permissionMode: String
        var taskState: String
        var executing: Bool
        var liveOutput: String
        var pendingRequest: String?
        var pendingCommand: String?
        var turns: [SyncedTurn]
    }

    var discovered: [DiscoveredMac] = []
    var connectedEndpoint: NWEndpoint?
    var connectedHostName: String?
    var connectedHostID: String?
    var handoffSlotID: String?
    var remoteEngine = "local-coding"
    var macFolders: [String] = []
    /// Macs send this fixed label for automatic selection; compare it, never show it.
    private static let macAutomaticModel = "GuDuu 自動選擇"
    /// Labels are catalog keys or server model names.
    var serverModels: [(id: String, label: String)] = [("auto", "GuDuu automatic selection")]
    var slots: [SyncedSlot] = MobileCLIClient.defaultSlots()
    var pairingHostID: String?
    var pairingPIN: String?
    var busySlotID: String?
    var errorMessage: String?

    private var browser: NWBrowser?
    private var pollTask: Task<Void, Never>?
    private var currentActor = ""
    private var currentShell = "https://app.guduu.co"
    private let deviceID: String = {
        if let saved = UserDefaults.standard.string(forKey: "guduu.mobilecli.device_id") { return saved }
        let created = UUID().uuidString.lowercased()
        UserDefaults.standard.set(created, forKey: "guduu.mobilecli.device_id")
        return created
    }()

    static func defaultSlots() -> [SyncedSlot] {
        [
            .init(id: "main-ai", shortTitle: "Main", fullTitle: AuthCopy.interface("Main terminal", language: AuthCopy.language), started: false, path: nil, project: nil, modelName: "auto", permissionMode: "project", taskState: "idle", executing: false, liveOutput: "", pendingRequest: nil, pendingCommand: nil, turns: []),
            .init(id: "primary", shortTitle: "1", fullTitle: AuthCopy.format("Terminal %1$@", language: AuthCopy.language, "1"), started: false, path: nil, project: nil, modelName: "auto", permissionMode: "project", taskState: "idle", executing: false, liveOutput: "", pendingRequest: nil, pendingCommand: nil, turns: []),
            .init(id: "terminal-2", shortTitle: "2", fullTitle: AuthCopy.format("Terminal %1$@", language: AuthCopy.language, "2"), started: false, path: nil, project: nil, modelName: "auto", permissionMode: "project", taskState: "idle", executing: false, liveOutput: "", pendingRequest: nil, pendingCommand: nil, turns: []),
            .init(id: "terminal-3", shortTitle: "3", fullTitle: AuthCopy.format("Terminal %1$@", language: AuthCopy.language, "3"), started: false, path: nil, project: nil, modelName: "auto", permissionMode: "project", taskState: "idle", executing: false, liveOutput: "", pendingRequest: nil, pendingCommand: nil, turns: []),
            .init(id: "terminal-4", shortTitle: "4", fullTitle: AuthCopy.format("Terminal %1$@", language: AuthCopy.language, "4"), started: false, path: nil, project: nil, modelName: "auto", permissionMode: "project", taskState: "idle", executing: false, liveOutput: "", pendingRequest: nil, pendingCommand: nil, turns: []),
        ]
    }

    // Pairing tokens control a Mac terminal: keep them in the device-only Keychain, scoped by
    // account, and never in UserDefaults (plain, included in backups).
    private var pairTokens: [String: String] = [:]
    nonisolated static let tokenStore = CredentialStore(service: "co.guduu.mobile.mobilecli")
    nonisolated static let legacyTokenPrefix = "guduu.mobilecli.token."

    private func token(hostID: String) -> String? { pairTokens[hostID] }

    private func setToken(_ value: String?, hostID: String) {
        guard !currentActor.isEmpty else { pairTokens = [:]; return }
        pairTokens[hostID] = value
        do {
            if pairTokens.isEmpty { try Self.tokenStore.remove(account: currentActor) }
            else { try Self.tokenStore.save(pairTokens, account: currentActor) }
        } catch { errorMessage = AuthCopy.interface("Could not store the computer pairing securely. Pair again.", language: AuthCopy.language) }
    }

    /// Loads one account's tokens, moving any legacy UserDefaults copies into the Keychain.
    static func loadTokens(actor: String, store: CredentialStore = tokenStore, defaults: UserDefaults = .standard) -> [String: String] {
        guard !actor.isEmpty else { return [:] }
        var tokens = (try? store.load([String: String].self, account: actor)) ?? [:]
        let prefix = legacyTokenPrefix + actor + "."
        var migrated = false
        for (key, value) in defaults.dictionaryRepresentation() where key.hasPrefix(prefix) {
            if let text = value as? String, !text.isEmpty, tokens[String(key.dropFirst(prefix.count))] == nil {
                tokens[String(key.dropFirst(prefix.count))] = text
            }
            defaults.removeObject(forKey: key)
            migrated = true
        }
        if migrated, !tokens.isEmpty { try? store.save(tokens, account: actor) }
        return tokens
    }

    /// Sign-out removes every pairing secret on this device, including legacy copies.
    static func removeAllTokens(store: CredentialStore = tokenStore, defaults: UserDefaults = .standard) {
        try? store.removeAll()
        for key in defaults.dictionaryRepresentation().keys where key.hasPrefix(legacyTokenPrefix) {
            defaults.removeObject(forKey: key)
        }
    }

    func start(model: HomeModel?) {
        let actor = model?.userID ?? ""
        if actor != currentActor || pairTokens.isEmpty {
            currentActor = actor
            pairTokens = Self.loadTokens(actor: actor)
            if connectedHostID.map({ pairTokens[$0] == nil }) ?? false {
                connectedEndpoint = nil; connectedHostID = nil; connectedHostName = nil
            }
        }
        if let origin = model?.api.configuration.origin.absoluteString { currentShell = origin.trimmingCharacters(in: CharacterSet(charactersIn: "/")) }
        if browser == nil {
            let params = NWParameters.tcp
            params.includePeerToPeer = true
            let b = NWBrowser(for: .bonjourWithTXTRecord(type: "_guduu-cli._tcp", domain: nil), using: params)
            b.browseResultsChangedHandler = { [weak self] results, _ in
                let list = Array(results)
                Task { @MainActor [weak self] in self?.handleBrowseResults(list) }
            }
            b.start(queue: .main)
            browser = b
        }
        if pollTask == nil {
            let discovery = browser
            pollTask = Task { [weak self] in
                while !Task.isCancelled {
                    // End discovery and polling once the client is released without stop().
                    guard self != nil else { discovery?.cancel(); return }
                    await self?.pollCycle()
                    try? await Task.sleep(for: .milliseconds(1200))
                }
            }
        }
        if let model {
            Task { await loadServerModels(model: model) }
        }
    }

    func stop() {
        pollTask?.cancel(); pollTask = nil
        browser?.cancel(); browser = nil
    }

    private func loadServerModels(model: HomeModel) async {
        if model.ai == .null { await model.refreshAI() }
        let rev = model.ai["revision"].text
        guard !rev.isEmpty else { return }
        if let res = try? await model.api.ai(["action": .string("terminal_options"), "revision": .string(rev)]) {
            let items = res["terminal_options"]["models"].items
            if !items.isEmpty {
                var parsed: [(id: String, label: String)] = [("auto", "GuDuu automatic selection")]
                for m in items where m["available"].flag {
                    let id = m["id"].text; let label = m["label"].text
                    if !id.isEmpty, !label.isEmpty, !parsed.contains(where: { $0.id == id }) {
                        parsed.append((id, label))
                    }
                }
                serverModels = parsed
            }
        }
    }

    private func handleBrowseResults(_ results: [NWBrowser.Result]) {
        var next: [DiscoveredMac] = []
        for item in results {
            guard case let .service(name, _, _, _) = item.endpoint else { continue }
            var shell = ""
            if case let .bonjour(txt) = item.metadata { shell = txt["shell"] ?? "" }
            let existing = discovered.first(where: { $0.id == name })
            next.append(DiscoveredMac(
                id: name,
                name: name,
                endpoint: item.endpoint,
                shell: shell,
                hasSession: existing?.hasSession ?? false,
                actorMatched: existing?.actorMatched ?? false,
                incomingOfferID: existing?.incomingOfferID,
                incomingPIN: existing?.incomingPIN
            ))
        }
        discovered = next
        Task { await pollCycle() }
    }

    private func pollCycle() async {
        if let endpoint = connectedEndpoint, let hostID = connectedHostID,
           let token = token(hostID: hostID) {
            if let (code, json) = try? await request(endpoint: endpoint, method: "GET", path: "/v1/state", token: token) {
                if code == 200 {
                    applyState(json)
                    return
                } else if code == 401 || code == 403 {
                    setToken(nil, hostID: hostID)
                    connectedEndpoint = nil; connectedHostID = nil; connectedHostName = nil
                }
            }
        }
        // Probe discovered Macs via /v1/hello and auto-reconnect if we hold a valid paired token
        let snapshot = discovered
        for mac in snapshot {
            let encodedActor = currentActor.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
            let encodedShell = currentShell.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
            let path = "/v1/hello?actor=\(encodedActor)&shell=\(encodedShell)&device_id=\(deviceID)"
            guard let (code, json) = try? await request(endpoint: mac.endpoint, method: "GET", path: path, token: nil), code == 200 else { continue }
            let matched = json["actor_matched"].flag
            let hasSession = json["has_session"].flag
            let offer = json["incoming_offer"]
            if let idx = discovered.firstIndex(where: { $0.id == mac.id }) {
                discovered[idx].name = json["host_name"].text.isEmpty ? mac.name : json["host_name"].text
                discovered[idx].hasSession = hasSession
                discovered[idx].actorMatched = matched
                discovered[idx].incomingOfferID = offer != .null ? offer["id"].text : nil
                discovered[idx].incomingPIN = offer != .null ? offer["pin"].text : nil
            }
            if connectedEndpoint == nil, matched, let savedToken = token(hostID: mac.id),
               let (sc, stateJSON) = try? await request(endpoint: mac.endpoint, method: "GET", path: "/v1/state", token: savedToken), sc == 200 {
                connectedEndpoint = mac.endpoint
                connectedHostID = mac.id
                connectedHostName = json["host_name"].text.isEmpty ? mac.name : json["host_name"].text
                applyState(stateJSON)
            }
        }
    }

    func triggerPair(mac: DiscoveredMac) async {
        guard mac.actorMatched else {
            errorMessage = !mac.hasSession ? AuthCopy.interface("The computer is not signed in to GuDuu.", language: AuthCopy.language) : AuthCopy.interface("The computer and phone are signed in to different accounts.", language: AuthCopy.language)
            return
        }
        errorMessage = nil
        let pin = "\(Int.random(in: 100...999))-\(Int.random(in: 100...999))"
        pairingHostID = mac.id
        pairingPIN = pin
        defer { pairingHostID = nil; pairingPIN = nil }
        let body: [String: Any] = [
            "device_id": deviceID,
            "device_name": UIDevice.current.name,
            "actor": currentActor,
            "shell": currentShell,
            "pin": pin
        ]
        do {
            let (code, json) = try await request(endpoint: mac.endpoint, method: "POST", path: "/v1/pair/request", token: nil, body: body, timeout: 60)
            if code == 200, let tok = json["token"].text.nonempty {
                setToken(tok, hostID: mac.id)
                connectedEndpoint = mac.endpoint
                connectedHostID = mac.id
                connectedHostName = json["host_name"].text.nonempty ?? mac.name
                await pollCycle()
            } else {
                errorMessage = AuthCopy.interface("The computer declined the connection or verification timed out.", language: AuthCopy.language)
            }
        } catch {
            errorMessage = AuthCopy.format("Could not connect to %1$@. Make sure the computer is on.", language: AuthCopy.language, mac.name)
        }
    }

    func acceptIncomingOffer(mac: DiscoveredMac) async {
        guard let offerID = mac.incomingOfferID, let pin = mac.incomingPIN else { return }
        errorMessage = nil
        let body: [String: Any] = [
            "offer_id": offerID,
            "pin": pin,
            "device_id": deviceID,
            "device_name": UIDevice.current.name,
            "actor": currentActor,
            "shell": currentShell
        ]
        if let (code, json) = try? await request(endpoint: mac.endpoint, method: "POST", path: "/v1/pair/accept", token: nil, body: body),
           code == 200, let tok = json["token"].text.nonempty {
            setToken(tok, hostID: mac.id)
            connectedEndpoint = mac.endpoint
            connectedHostID = mac.id
            connectedHostName = json["host_name"].text.nonempty ?? mac.name
            if let idx = discovered.firstIndex(where: { $0.id == mac.id }) {
                discovered[idx].incomingOfferID = nil; discovered[idx].incomingPIN = nil
            }
            await pollCycle()
        } else {
            errorMessage = AuthCopy.interface("The pairing request has expired. Start again on the computer.", language: AuthCopy.language)
        }
    }

    func disconnect() async {
        if let endpoint = connectedEndpoint, let hostID = connectedHostID,
           let tok = token(hostID: hostID) {
            _ = try? await request(endpoint: endpoint, method: "POST", path: "/v1/pair/unlink", token: tok, body: [:])
            setToken(nil, hostID: hostID)
        }
        connectedEndpoint = nil; connectedHostID = nil; connectedHostName = nil
        slots = Self.defaultSlots()
    }

    private var activeToken: String? {
        guard let hostID = connectedHostID else { return nil }
        return token(hostID: hostID)
    }

    func openSlot(slotID: String, path: String, modelName: String, permissionMode: String) async -> Bool {
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return false }
        errorMessage = nil
        do {
            let (code, json) = try await request(
                endpoint: endpoint, method: "POST", path: "/v1/slot/open", token: tok,
                body: ["slot": slotID, "path": path, "model": modelName, "permission_mode": permissionMode.lowercased()],
                timeout: 120
            )
            if code == 200 {
                applyState(json)
                return true
            }
            errorMessage = AuthCopy.format("Could not open the terminal (%1$@).", language: AuthCopy.language, json["error"].text.nonempty ?? "ERROR")
            return false
        } catch {
            errorMessage = AuthCopy.interface("The connection to the computer was lost.", language: AuthCopy.language)
            return false
        }
    }

    func closeSlot(slotID: String) async {
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        if let (code, json) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/close", token: tok, body: ["slot": slotID]), code == 200 {
            applyState(json)
        }
    }

    func ackHandoff() async {
        handoffSlotID = nil
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        _ = try? await request(endpoint: endpoint, method: "POST", path: "/v1/handoff/ack", token: tok, body: [:])
    }

    func focusMac(slotID: String) async {
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        _ = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/focus", token: tok, body: ["slot": slotID])
    }

    func stopSlot(slotID: String) async {
        busySlotID = nil
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        if let (code, json) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/stop", token: tok, body: ["slot": slotID]), code == 200 {
            applyState(json)
        }
    }

    func approveCommand(slotID: String, requestID: String, home: HomeModel?) async {
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        errorMessage = nil
        busySlotID = slotID
        defer { if busySlotID == slotID { busySlotID = nil } }
        do {
            let (code, json) = try await request(endpoint: endpoint, method: "POST", path: "/v1/slot/approve", token: tok, body: ["slot": slotID, "request": requestID], timeout: 140)
            guard code == 200 else {
                errorMessage = AuthCopy.format("The command failed (%1$@).", language: AuthCopy.language, json["error"].text)
                return
            }
            applyState(json)
            if remoteEngine != "gemini-cli", let home { await runInferenceLoop(slotID: slotID, initialMessage: nil, home: home) }
        } catch {
            errorMessage = AuthCopy.interface("Timed out waiting for the computer's result. Refresh the status.", language: AuthCopy.language)
        }
    }

    func rejectCommand(slotID: String, requestID: String) async {
        guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
        if let (code, json) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/reject", token: tok, body: ["slot": slotID, "request": requestID]), code == 200 {
            applyState(json)
        }
    }

    func sendPrompt(slotID: String, message: String, home: HomeModel?) async {
        errorMessage = nil
        busySlotID = slotID
        defer { if busySlotID == slotID { busySlotID = nil } }
        if remoteEngine == "gemini-cli" {
            guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
            if let (code, json) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/pty_send", token: tok, body: ["slot": slotID, "message": message], timeout: 15), code == 200 {
                applyState(json)
            } else {
                errorMessage = AuthCopy.interface("Could not send the instruction to the CLI on the computer.", language: AuthCopy.language)
            }
            return
        }
        guard let home else { errorMessage = AuthCopy.interface("This is an offline preview, so models are unavailable.", language: AuthCopy.language); return }
        await runInferenceLoop(slotID: slotID, initialMessage: message, home: home)
    }

    private func runInferenceLoop(slotID: String, initialMessage: String?, home: HomeModel) async {
        var nextMessage = initialMessage
        for _ in 0..<8 {
            guard let endpoint = connectedEndpoint, let tok = activeToken else { return }
            var prepBody: [String: Any] = ["slot": slotID]
            if let msg = nextMessage { prepBody["message"] = msg; nextMessage = nil }
            guard let (pCode, prep) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/prepare", token: tok, body: prepBody), pCode == 200 else {
                errorMessage = AuthCopy.interface("The computer could not prepare the context.", language: AuthCopy.language)
                await pollCycle()
                return
            }
            let reqID = prep["request"].text
            let contextJSON = prep["context"]
            let selectedModel = prep["model"].text
            if home.ai == .null || home.ai["revision"].text.isEmpty { await home.refreshAI() }
            var rev = home.ai["revision"].text

            var aiReq: [String: NodeJSON] = [
                "action": .string("local_coding_decide"),
                "revision": .string(rev),
                "request": .string(reqID),
                "context": contextJSON
            ]
            if !selectedModel.isEmpty && selectedModel != "auto" && selectedModel != Self.macAutomaticModel {
                aiReq["selection"] = .object(["mode": .string("manual"), "model": .string(selectedModel)])
            }

            let aiRes: NodeJSON
            do {
                aiRes = try await home.api.ai(aiReq)
            } catch {
                // Only a definitive revision conflict proves the decision was not run.
                // Timeouts or lost responses may already have run (and billed) the model.
                guard Self.mayRetryDecision(after: error) else {
                    errorMessage = AuthCopy.interface("The model's decision is unconfirmed and was not resent. Check the terminal on the computer before trying again.", language: AuthCopy.language)
                    await pollCycle()
                    return
                }
                await home.refreshAI()
                rev = home.ai["revision"].text
                aiReq["revision"] = .string(rev)
                do {
                    aiRes = try await home.api.ai(aiReq)
                } catch {
                    errorMessage = AuthCopy.interface("The model request failed. Try again later.", language: AuthCopy.language)
                    await pollCycle()
                    return
                }
            }

            let lc = aiRes["local_coding"]
            let decision = lc["decision"]
            guard decision != .null,
                  let decData = try? JSONEncoder().encode(decision),
                  let decObj = try? JSONSerialization.jsonObject(with: decData) else {
                errorMessage = AuthCopy.interface("The model did not return a valid terminal decision.", language: AuthCopy.language)
                await pollCycle()
                return
            }
            var recBody: [String: Any] = ["slot": slotID, "request": reqID, "decision": decObj]
            if lc["search"] != .null, let sData = try? JSONEncoder().encode(lc["search"]), let sObj = try? JSONSerialization.jsonObject(with: sData) {
                recBody["web_search"] = sObj
            }

            guard let (rCode, recJSON) = try? await request(endpoint: endpoint, method: "POST", path: "/v1/slot/record", token: tok, body: recBody, timeout: 140), rCode == 200 else {
                errorMessage = AuthCopy.interface("Could not save the terminal receipt on the computer.", language: AuthCopy.language)
                await pollCycle()
                return
            }
            applyState(recJSON)
            if decision["action"].text != "command" || !recJSON["auto_executed"].flag {
                return
            }
        }
    }

    enum HTTPParseResult: Equatable { case incomplete, invalid, response(Int, Data) }
    nonisolated static let maxHTTPResponseBytes = 8 * 1024 * 1024

    /// Parses a minimal HTTP/1.1 response from an untrusted LAN peer. Never traps on
    /// malformed lengths and bounds the total buffered size.
    nonisolated static func parseHTTPResponse(_ all: Data, complete: Bool) -> HTTPParseResult {
        guard all.count <= maxHTTPResponseBytes else { return .invalid }
        let sep = Data("\r\n\r\n".utf8)
        guard let r = all.range(of: sep) else { return complete ? .invalid : .incomplete }
        guard let head = String(data: all[all.startIndex..<r.lowerBound], encoding: .utf8) else { return .invalid }
        let lines = head.components(separatedBy: "\r\n")
        guard let firstLine = lines.first else { return .invalid }
        var expectedLen: Int?
        for line in lines.dropFirst() where line.lowercased().hasPrefix("content-length:") {
            guard let val = Int(line.dropFirst("content-length:".count).trimmingCharacters(in: .whitespaces)),
                  val >= 0, val <= maxHTTPResponseBytes else { return .invalid }
            expectedLen = val
        }
        let receivedBody = all.endIndex - r.upperBound
        if let expectedLen {
            if receivedBody < expectedLen { return complete ? .invalid : .incomplete }
        } else if !complete {
            return .incomplete
        }
        let take = min(receivedBody, expectedLen ?? receivedBody)
        let parts = firstLine.split(separator: " ")
        let code = parts.count >= 2 ? (Int(parts[1]) ?? 500) : 500
        return .response(code, Data(all[r.upperBound..<(r.upperBound + take)]))
    }

    nonisolated static func mayRetryDecision(after error: Error) -> Bool {
        (error as? NodeFailure)?.status == 409
    }

    private func applyState(_ json: NodeJSON) {
        if let name = json["host_name"].text.nonempty { connectedHostName = name }
        if let eng = json["engine"].text.nonempty { remoteEngine = eng }
        let macModels = json["models"].items.map(\.text).filter { !$0.isEmpty }
        if !macModels.isEmpty {
            serverModels = macModels.map { ($0, $0) }
        }
        handoffSlotID = json["handoff_slot"] == .null ? nil : json["handoff_slot"].text.nonempty
        let folderItems = json["folders"].items.map(\.text).filter { !$0.isEmpty }
        if !folderItems.isEmpty { macFolders = folderItems }

        let defaults = Self.defaultSlots()
        var updated: [SyncedSlot] = []
        for base in defaults {
            guard let raw = json["slots"].items.first(where: { $0["id"].text == base.id }) else {
                updated.append(base); continue
            }
            var turns: [SyncedTurn] = []
            for ev in raw["events"].items {
                let kind = ev["kind"].text
                if kind == "user" || kind == "assistant" {
                    turns.append(.init(id: ev["id"].text, kind: kind, text: ev["text"].text))
                } else if kind == "command" {
                    let rc = ev["receipt"]
                    turns.append(.init(
                        id: ev["id"].text,
                        kind: "command",
                        text: ev["text"].text,
                        commandOutput: rc == .null ? nil : rc["output"].text,
                        exitCode: rc == .null ? nil : Int(rc["exit_code"].number),
                        state: rc == .null ? nil : rc["state"].text
                    ))
                }
            }
            updated.append(.init(
                id: base.id,
                shortTitle: base.shortTitle,
                fullTitle: base.fullTitle,
                started: raw["started"].flag,
                path: raw["path"] == .null ? nil : raw["path"].text.nonempty,
                project: raw["project"] == .null ? nil : raw["project"].text.nonempty,
                modelName: raw["model"].text.nonempty ?? "auto",
                permissionMode: raw["permission_mode"].text.nonempty ?? "project",
                taskState: raw["task_state"].text.nonempty ?? "idle",
                executing: raw["executing"].flag,
                liveOutput: raw["live_output"].text,
                pendingRequest: raw["pending_request"] == .null ? nil : raw["pending_request"].text.nonempty,
                pendingCommand: raw["pending_command"] == .null ? nil : raw["pending_command"].text.nonempty,
                turns: turns
            ))
        }
        slots = updated
    }

    private func request(endpoint: NWEndpoint, method: String, path: String, token: String?, body: [String: Any]? = nil, timeout: TimeInterval = 8) async throws -> (Int, NodeJSON) {
        let bodyData = try body.map { try JSONSerialization.data(withJSONObject: $0) } ?? Data()
        var reqHeader = "\(method) \(path) HTTP/1.1\r\nHost: guduu-cli.local\r\nConnection: close\r\n"
        if let token { reqHeader += "Authorization: Bearer \(token)\r\n" }
        if body != nil { reqHeader += "Content-Type: application/json\r\nContent-Length: \(bodyData.count)\r\n" }
        reqHeader += "\r\n"
        let payload = Data(reqHeader.utf8) + bodyData

        return try await withCheckedThrowingContinuation { continuation in
            let params = NWParameters.tcp
            params.includePeerToPeer = true
            let conn = NWConnection(to: endpoint, using: params)
            final class Box: @unchecked Sendable { var done = false; var buf = Data(); let lock = NSLock() }
            let box = Box()
            @Sendable func finish(_ result: Result<(Int, NodeJSON), Error>) {
                box.lock.lock()
                let already = box.done
                box.done = true
                box.lock.unlock()
                guard !already else { return }
                conn.cancel()
                continuation.resume(with: result)
            }
            let queue = DispatchQueue(label: "co.guduu.mobilecli.http")
            queue.asyncAfter(deadline: .now() + timeout) {
                finish(.failure(URLError(.timedOut)))
            }
            @Sendable func tryParse(force: Bool) -> Bool {
                box.lock.lock(); let all = box.buf; box.lock.unlock()
                switch MobileCLIClient.parseHTTPResponse(all, complete: force) {
                case .incomplete: return false
                case .invalid: finish(.failure(URLError(.badServerResponse))); return true
                case .response(let code, let bodyBytes):
                    let decoded = (try? JSONDecoder().decode(NodeJSON.self, from: bodyBytes)) ?? .null
                    finish(.success((code, decoded)))
                    return true
                }
            }
            @Sendable func receiveLoop() {
                conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, isComplete, err in
                    if let data {
                        box.lock.lock(); box.buf.append(data); box.lock.unlock()
                    }
                    if tryParse(force: isComplete || err != nil) { return }
                    if let err { finish(.failure(err)); return }
                    if isComplete { finish(.failure(URLError(.badServerResponse))); return }
                    receiveLoop()
                }
            }
            conn.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    conn.send(content: payload, completion: .contentProcessed { err in
                        if let err { finish(.failure(err)) } else { receiveLoop() }
                    })
                case .failed(let err):
                    finish(.failure(err))
                default:
                    break
                }
            }
            conn.start(queue: queue)
        }
    }
}
