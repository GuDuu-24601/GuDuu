// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import Observation
import CryptoKit
import UIKit
import NaturalLanguage

struct HomePerson: Identifiable { let id: String; let name: String; let number: String }
struct HomeFriend: Identifiable { let id: String; let peer: String; let name: String; let status: String }
struct HomeCreationReceipt: Codable {
    let request: String; var room: String?
    /// When the request was first sent (nil for receipts saved by older builds).
    var created: Date? = nil
    /// Longest time a create request can stay in flight (the session resource timeout) plus margin.
    static let settleInterval: TimeInterval = 400
    /// An unanswered create is known to have failed once a sync that began well after it
    /// succeeded and still does not show the room.
    func provenAbsent(lastSyncStart: Date?) -> Bool {
        guard room == nil, let created, let lastSyncStart else { return false }
        return lastSyncStart.timeIntervalSince(created) > Self.settleInterval
    }
}

extension HomeModel {
    static func validPublicNumber(_ value:String) -> Bool {
        value.range(of:"^[1-9][0-9]{1,11}$",options:.regularExpression) != nil
    }
    private func localPeer(_ id:String) -> Bool {
        guard id != userID, id.hasPrefix("@"), let colon = id.firstIndex(of:":"), let ownColon = userID.firstIndex(of:":"), !id.contains(where: { $0.isWhitespace }) else { return false }
        return id[colon...] == userID[ownColon...]
    }
    var friendCandidates: [HomeFriend] {
        rooms.values.compactMap { room in
            let create = room.content("m.room.create")
            let pair = create["co.guduu.friend.participants"].items.map(\.text)
            guard room.kind == "friend.v1", create["m.federate"] == .bool(false),
                  create["co.guduu.organization"] == .null, pair.count == 2, Set(pair).count == 2, pair.contains(userID),
                  let peer = pair.first(where: { $0 != userID }), localPeer(peer),
                  !room.state.values.contains(where: { $0["type"].text == "m.room.member" && ["join","invite"].contains($0["content"]["membership"].text) && !pair.contains($0["state_key"].text) }) else { return nil }
            let me = room.invited ? "invite" : room.content("m.room.member",key:userID)["membership"].text
            let other = room.content("m.room.member",key:peer)["membership"].text
            let status: String
            if me == "join", other == "join" { status = "friend" }
            else if me == "invite", pair[1] == userID, other == "join" { status = "incoming" }
            else if me == "join", pair[0] == userID, other == "invite" { status = "outgoing" }
            else { return nil }
            let name = room.content("m.room.member",key:peer)["displayname"].text
            return HomeFriend(id:room.id,peer:peer,name:name.hasPrefix("@") ? "GuDuu" : (name.nonempty ?? "GuDuu"),status:status)
        }.sorted { $0.id < $1.id }
    }
    var friends: [HomeFriend] { friendCandidates.filter { verifiedNumbers[$0.peer] != nil } }
    private func humanNumbers(_ ids:[String]) async throws -> [String:String] {
        let ids = Array(Set(ids.filter(localPeer)))
        var numbers: [String:String] = [:]
        for start in stride(from:0,to:ids.count,by:100) {
            let batch = Array(ids[start..<min(start+100,ids.count)])
            let value = try await api.request("/organizations/api/v1/people/numbers",method:"POST",body:.object(["ids":.array(batch.map(NodeJSON.string))]))
            try check()
            guard case .array = value["people"] else { throw AuthFailure.invalidResponse }
            for row in value["people"].items where batch.contains(row["id"].text) && Self.validPublicNumber(row["number"].text) { numbers[row["id"].text] = row["number"].text }
        }
        return numbers
    }
    func refreshFriends() async {
        guard !socialBusy else { return }
        socialBusy = true; socialError = nil
        defer { socialBusy = false }
        await sync(force:true)
        do { verifiedNumbers = try await humanNumbers(friendCandidates.map(\.peer)); try check(); displayNumbers = verifiedNumbers; saveHistoryCache() }
        catch { verifiedNumbers = [:]; socialError = describe(error) }
    }
    func searchPeople(_ input:String) async {
        guard !socialBusy else { return }
        let query = input.trimmingCharacters(in:.whitespacesAndNewlines)
        guard Self.validPublicNumber(query) else { socialError = "Enter a valid GuDuu number."; people = []; return }
        socialBusy = true; socialError = nil; socialNotice = nil; people = []
        defer { socialBusy = false }
        do {
            let result = try await api.request("/organizations/api/v1/people/search",method:"POST",body:.object(["query":.string(query)]))
            try check(); guard case .array = result["people"] else { throw AuthFailure.invalidResponse }
            let rows = result["people"].items.filter { localPeer($0["id"].text) && Self.validPublicNumber($0["number"].text) }
            let numbers = try await humanNumbers(rows.map { $0["id"].text })
            people = rows.filter { numbers[$0["id"].text] == $0["number"].text }.map { HomePerson(id:$0["id"].text,name:$0["name"].text.nonempty ?? "GuDuu",number:$0["number"].text) }
            verifiedNumbers.merge(numbers) { _,new in new }
            displayNumbers.merge(numbers) { _,new in new }; saveHistoryCache()
            if people.isEmpty { socialNotice = "No matching person." }
        } catch { socialError = describe(error) }
    }
    private func saveCreations() throws { try store.save(creationReceipts,account:scope + "|creations") }
    /// An external conversation, created at most once per person (see HomeModel+External).
    func createExternalRoom(user: String, body: [String: NodeJSON]) async throws -> String {
        try await createOnce(key: "external:" + user,
                             content: ["m.federate": .bool(true), "co.guduu.kind": .string("external.v1"),
                                       "co.guduu.external.participants": .array([.string(userID), .string(user)])],
                             body: body, requestKey: "co.guduu.external.request")
    }
    /// Drop the creation receipt of a room that was removed again.
    func forgetCreation(_ key: String) throws {
        creationReceipts.removeValue(forKey: key); try saveCreations()
    }
    private func createOnce(key:String,content:[String:NodeJSON],body:[String:NodeJSON],requestKey:String) async throws -> String {
        // Matrix createRoom has no idempotency key. Keep a durable receipt across ambiguous failures.
        if let receipt = creationReceipts[key] {
            if let room = receipt.room { return room }
            if let room = rooms.values.first(where: { $0.content("m.room.create")[requestKey].text == receipt.request }) {
                creationReceipts[key]?.room = room.id; try saveCreations(); return room.id
            }
            if receipt.created == nil {
                // Older receipt: start its settle window now so it cannot lock creation forever.
                creationReceipts[key]?.created = Date(); try saveCreations()
                throw SocialFailure.unconfirmed
            }
            guard receipt.provenAbsent(lastSyncStart: lastSuccessfulSyncStart) else { throw SocialFailure.unconfirmed }
            creationReceipts.removeValue(forKey:key); try saveCreations()
        }
        let request = UUID().uuidString
        creationReceipts[key] = HomeCreationReceipt(request:request,room:nil,created:Date())
        do { try saveCreations() } catch { creationReceipts.removeValue(forKey:key); throw error }
        var create = content; create[requestKey] = .string(request)
        var payload = body; payload["creation_content"] = .object(create)
        do {
            let result = try await api.request("/_matrix/client/v3/createRoom",method:"POST",body:.object(payload))
            try check(); guard result["room_id"].text.hasPrefix("!") else { throw AuthFailure.invalidResponse }
            creationReceipts[key]?.room = result["room_id"].text; try saveCreations()
            return result["room_id"].text
        } catch {
            if (error as? NodeFailure)?.definitive == true { creationReceipts.removeValue(forKey:key); try saveCreations(); throw error }
            throw SocialFailure.unconfirmed
        }
    }
    private var privateRoomBody: [String:NodeJSON] {
        ["preset":.string("private_chat"),"room_version":.string("11"),"initial_state":.array([
            .object(["type":.string("m.room.history_visibility"),"state_key":.string(""),"content":.object(["history_visibility":.string("joined")])]),
            .object(["type":.string("m.room.guest_access"),"state_key":.string(""),"content":.object(["guest_access":.string("forbidden")])])])]
    }
    private func socialFailure(_ error:Error) { socialError = error is SocialFailure ? "Result unconfirmed. Refresh before trying again; no duplicate will be created." : describe(error) }
    var joinedWorkspaces: [HomeRoom] { rooms.values.filter { $0.isWorkspace && !$0.invited && $0.content("m.room.member",key:userID)["membership"].text == "join" }.sorted { $0.title(me:userID) < $1.title(me:userID) } }
    var workspaceInvitations: [HomeRoom] { rooms.values.filter { $0.isWorkspace && $0.invited }.sorted { $0.id < $1.id } }
    func createWorkspace(_ title: String, badgeSymbol: String = "rectangle.3.group", badgeText: String = "", badgeImage: Data? = nil) async -> String? {
        let name = title.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !socialBusy, !name.isEmpty, name.count <= 80, !name.unicodeScalars.contains(where:CharacterSet.controlCharacters.contains) else { return nil }
        let mark = badgeText.trimmingCharacters(in:.whitespacesAndNewlines)
        guard mark.count <= 4, !mark.unicodeScalars.contains(where:CharacterSet.controlCharacters.contains),
              WorkspaceBadge.symbols.contains(badgeSymbol) else { return nil }
        if let badgeImage {
            guard badgeImage.count <= 2_000_000, let image = UIImage(data:badgeImage),
                  image.size.width <= 1024, image.size.height <= 1024 else { return nil }
        }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            await sync(force:true); try check()
            let key = "workspace:" + name.lowercased()
            if creationReceipts[key] == nil, joinedWorkspaces.contains(where:{ $0.title(me:userID).lowercased() == name.lowercased() }) { throw NodeFailure(status:409,code:"WORKSPACE_NAME_EXISTS") }
            var body = privateRoomBody; body["name"] = .string(name)
            body["power_level_content_override"] = .object(["invite":.number(50)])
            var initialState = body["initial_state"]?.items ?? []
            // On an uncertain create, reconcile the existing request before any new upload.
            if let badgeImage, creationReceipts[key] == nil {
                let result = try await api.media(path:"/_matrix/media/v3/upload?filename=workspace.jpg",data:badgeImage,contentType:"image/jpeg")
                try check()
                let uri = try JSONDecoder().decode(NodeJSON.self,from:result)["content_uri"].text
                _ = try HomeAPI.audioDownloadPath(uri)
                initialState.append(.object(["type":.string("m.room.avatar"),"state_key":.string(""),
                    "content":.object(["url":.string(uri)])]))
            }
            initialState.append(.object(["type":.string("co.guduu.workspace.badge"),"state_key":.string(""),
                "content":.object(["symbol":.string(badgeSymbol),"text":.string(mark)])]))
            body["initial_state"] = .array(initialState)
            let id = try await createOnce(key:key,content:["type":.string("m.space"),"m.federate":.bool(false),"co.guduu.kind":.string("organization")],body:body,requestKey:"co.guduu.mobile.workspace.request")
            await sync(force:true); try check()
            guard rooms[id]?.isWorkspace == true else { throw SocialFailure.unconfirmed }
            creationReceipts.removeValue(forKey:key); try saveCreations()
            return id
        } catch { socialFailure(error); return nil }
    }
    func updateWorkspace(_ id: String, title: String, badgeSymbol: String, badgeText: String,
                         badgeImage: Data?, keepImage: Bool, expected: HomeRoom) async -> Bool {
        let name = title.trimmingCharacters(in:.whitespacesAndNewlines)
        let mark = badgeText.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !socialBusy, !name.isEmpty, name.count <= 80, mark.count <= 4,
              !name.unicodeScalars.contains(where:CharacterSet.controlCharacters.contains),
              !mark.unicodeScalars.contains(where:CharacterSet.controlCharacters.contains),
              WorkspaceBadge.symbols.contains(badgeSymbol) else { return false }
        if let badgeImage {
            guard badgeImage.count <= 2_000_000, let image = UIImage(data:badgeImage),
                  image.size.width <= 1024, image.size.height <= 1024 else { return false }
        }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        let path = "/_matrix/client/v3/rooms/" + HomeAPI.component(id) + "/state"
        do {
            let raw = try await api.request(path,allowArray:true); try check()
            var current = HomeRoom(id:id)
            current.merge(.object(["state":.object(["events":raw])]))
            guard current.canEditWorkspace(me:userID) else { throw NodeFailure(status:403,code:"FORBIDDEN") }
            let types = ["m.room.name","m.room.avatar","co.guduu.workspace.badge"]
            guard types.allSatisfy({ current.content($0) == expected.content($0) }) else {
                rooms[id] = current
                socialError = AuthCopy.interface("This workspace was changed elsewhere. Close and reopen the editor.", language: AuthCopy.language)
                return false
            }
            var avatar = keepImage ? current.content("m.room.avatar") : .object([:])
            if let badgeImage {
                let bytes = try await api.media(path:"/_matrix/media/v3/upload?filename=workspace.jpg",data:badgeImage,contentType:"image/jpeg")
                try check()
                let uri = try JSONDecoder().decode(NodeJSON.self,from:bytes)["content_uri"].text
                _ = try HomeAPI.audioDownloadPath(uri)
                avatar = .object(["url":.string(uri)])
            }
            let changes: [(String,NodeJSON)] = [
                ("co.guduu.workspace.badge",.object(["symbol":.string(badgeSymbol),"text":.string(mark)])),
                ("m.room.avatar",avatar),
                ("m.room.name",.object(["name":.string(name)]))
            ]
            for (type,value) in changes where current.content(type) != value {
                _ = try await api.request(path + "/" + HomeAPI.component(type),method:"PUT",body:value)
                try check()
            }
            let saved = try await api.request(path,allowArray:true); try check()
            var refreshed = current
            refreshed.merge(.object(["state":.object(["events":saved])]))
            rooms[id] = refreshed
            guard changes.allSatisfy({ refreshed.content($0.0) == $0.1 }) else { throw SocialFailure.unconfirmed }
            return true
        } catch {
            await sync(force:true)
            socialError = AuthCopy.interface("Not all changes could be confirmed. Close and check the workspace before editing again.", language: AuthCopy.language)
            return false
        }
    }
    func workspaceApplication(code: String, submit: Bool) async throws -> NodeJSON {
        guard code.range(of:"^[A-Za-z0-9_-]{43}$",options:.regularExpression) != nil else { throw NodeFailure(status:400,code:"APPLICATION_CODE_INVALID") }
        let result = try await api.request("/organizations/api/v1/workspace/join-applications",method:"POST",body:.object(["action":.string(submit ? "submit" : "preview"),"code":.string(code),"consent":.bool(true)]))
        try check(); guard result["room_id"].text.hasPrefix("!"), !result["name"].text.isEmpty else { throw AuthFailure.invalidResponse }
        return result
    }
    func acceptWorkspace(_ id: String) async -> Bool {
        guard !socialBusy, workspaceInvitations.contains(where:{$0.id == id}) else { return false }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            _ = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(id) + "/join",method:"POST",body:.object([:]))
            try check(); await sync(force:true)
            return joinedWorkspaces.contains { $0.id == id }
        } catch { socialFailure(error); return false }
    }
    @discardableResult func declineWorkspace(_ id: String) async -> Bool {
        guard !socialBusy, workspaceInvitations.contains(where:{$0.id == id}) else { return false }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            _ = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(id) + "/leave",method:"POST",body:.object([:]))
            try check(); rooms.removeValue(forKey:id); await sync(force:true)
            return true
        } catch { socialFailure(error); return false }
    }
    func createChannel(_ title: String, topic: String, workspace: String) async -> Bool {
        if workspace == "personal" { return await createPersonalChannel(title,topic:topic) }
        let name = title.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !socialBusy, !name.isEmpty, name.count <= 64 else { return false }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        let key = "workspace-channel:" + workspace + ":" + name
        do {
            await sync(force:true); try check()
            guard rooms[workspace]?.canCreateWorkspaceChannel(me:userID) == true else { throw NodeFailure(status:403,code:"FORBIDDEN") }
            let path = "/organizations/api/v1/workspace"
            let scopeQuery = [URLQueryItem(name:"room_id",value:workspace)]
            let association = try await api.request(path,query:scopeQuery); try check()
            if association["status"].text == "unlinked", association["can_prepare"] == .bool(true) {
                _ = try await api.request(path,method:"POST",body:.object(["room_id":.string(workspace),"fingerprint":association["fingerprint"],"consent":.bool(true)])); try check()
            }
            let existing = creationReceipts[key]
            if existing == nil { creationReceipts[key] = HomeCreationReceipt(request:UUID().uuidString.lowercased(),room:nil); try saveCreations() }
            var task: NodeJSON
            if let receiptID = existing?.room {
                do {
                    task = try await api.request(path + "/executions",query:scopeQuery + [URLQueryItem(name:"id",value:receiptID)])["task"]
                } catch let failure as NodeFailure where failure.status == 404 {
                    // The server has no such task: nothing was created, so a new request may follow.
                    creationReceipts.removeValue(forKey:key); try saveCreations(); throw failure
                }
            } else {
                task = try await api.request(path + "/executions",method:"POST",body:.object(["action":.string("submit"),"room_id":.string(workspace),"request_id":.string(creationReceipts[key]!.request),"name":.string(name),"kind":.string("text"),"visibility":.string("private"),"consent":.bool(true)]))
                try check(); guard !task["id"].text.isEmpty else { throw AuthFailure.invalidResponse }
                creationReceipts[key]?.room = task["id"].text; try saveCreations()
            }
            if task["status"].text == "queued" {
                task = try await api.request(path + "/executions",method:"POST",body:.object(["action":.string("run"),"id":task["id"],"consent":.bool(true)]))
            }
            try check()
            if ["failed", "cancelled", "rejected"].contains(task["status"].text) {
                // A terminal failure is settled: release the receipt so the user can try again.
                creationReceipts.removeValue(forKey:key); try saveCreations()
                throw NodeFailure(status:409,code:"CHANNEL_CREATE_FAILED")
            }
            await sync(force:true); try check()
            guard task["status"].text == "succeeded", let room = rooms[task["result"]["channel_id"].text], room.workspaceIDs(in:Array(rooms.values)).contains(workspace) else { throw SocialFailure.unconfirmed }
            openRoom(room.id); creationReceipts.removeValue(forKey:key); try saveCreations()
            return selectedRoom == room.id
        } catch { socialFailure(error); return false }
    }
    func createPersonalChannel(_ title:String, topic: String = "") async -> Bool {
        let name = title.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !socialBusy, !name.isEmpty, name.count <= 64, !name.unicodeScalars.contains(where:CharacterSet.controlCharacters.contains) else { socialError = "Use a channel name of 1–64 characters."; return false }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            await sync(force:true); try check()
            var body = privateRoomBody; body["name"] = .string(name)
            body["topic"] = .string(String(topic.trimmingCharacters(in: .whitespacesAndNewlines).prefix(500)))
            let key = "channel:" + name
            let id = try await createOnce(key:key,content:["m.federate":.bool(false),"co.guduu.kind":.string("personal")],body:body,requestKey:"co.guduu.mobile.channel.request")
            await sync(force:true); openRoom(id)
            // Retain successful receipt until this room has arrived through sync.
            if rooms[id] != nil { creationReceipts.removeValue(forKey:key); try saveCreations() }
            socialNotice = "Channel created."; return selectedRoom == id
        } catch { socialFailure(error); return false }
    }
    func requestFriend(_ peer:String) async {
        guard !socialBusy, localPeer(peer), people.contains(where:{$0.id == peer}) else { return }
        socialBusy = true; socialError = nil; socialNotice = nil; defer { socialBusy = false }
        do {
            guard try await humanNumbers([peer])[peer] != nil else { throw NodeFailure(status:403,code:"NOT_PERSON") }
            await sync(force:true); try check()
            guard !friendCandidates.contains(where:{$0.peer == peer}) else { socialNotice = "Friend request already exists."; return }
            var body = privateRoomBody; body["invite"] = .array([.string(peer)])
            body["power_level_content_override"] = .object(["events_default":.number(100),"state_default":.number(100),"invite":.number(100)])
            _ = try await createOnce(key:"friend:"+peer,content:["m.federate":.bool(false),"co.guduu.kind":.string("friend.v1"),"co.guduu.friend.participants":.array([.string(userID),.string(peer)])],body:body,requestKey:"co.guduu.friend.request")
            await sync(force:true)
            if friendCandidates.contains(where:{$0.peer == peer}) { creationReceipts.removeValue(forKey:"friend:"+peer); try saveCreations() }
            socialNotice = "Friend request sent. Waiting for acceptance."
        } catch { socialFailure(error) }
    }
    func respondToFriend(_ id:String,accept:Bool) async {
        guard !socialBusy, let row = friends.first(where:{$0.id == id && $0.status == "incoming"}) else { return }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            if accept {
                guard try await humanNumbers([row.peer])[row.peer] != nil else { throw NodeFailure(status:403,code:"NOT_PERSON") }
            }
            _ = try await api.request("/_matrix/client/v3/rooms/"+HomeAPI.component(id)+(accept ? "/join" : "/leave"),method:"POST",body:.object([:]))
            try check()
            if accept {
                let other = try await api.request("/_matrix/client/v3/rooms/"+HomeAPI.component(id)+"/state/m.room.member/"+HomeAPI.component(row.peer))
                if other["membership"].text != "join" {
                    _ = try await api.request("/_matrix/client/v3/rooms/"+HomeAPI.component(id)+"/leave",method:"POST",body:.object([:]))
                    await sync(force:true); throw NodeFailure(status:409,code:"FRIENDSHIP_CHANGED")
                }
            }
            await sync(force:true)
            socialNotice = accept ? "Friend added." : "Request declined."
        } catch { socialFailure(error) }
    }
    func publishFriendshipProof(peer: String, room: String) async throws {
        // A received DM needs the same verified relationship hint as a locally created DM.
        // The server still revalidates friendship and privacy on every message.
        for user in [userID, peer] {
            let member = try await api.request("/_matrix/client/v3/rooms/" + HomeAPI.component(room) + "/state/m.room.member/" + HomeAPI.component(user))
            try check()
            guard member["membership"].text == "join" else { throw NodeFailure(status: 403, code: "FRIENDSHIP_CHANGED") }
        }
        let path = "/_matrix/client/v3/user/" + HomeAPI.component(userID) + "/account_data/co.guduu.direct.friendships.v1"
        var proof: [String: NodeJSON]
        do { proof = try await api.request(path).dictionary }
        catch let error as NodeFailure where error.status == 404 { proof = [:] }
        try check()
        guard proof[peer] != .string(room) else { return }
        proof[peer] = .string(room)
        _ = try await api.request(path, method: "PUT", body: .object(proof))
        try check()
    }
    func startDirect(_ peer:String) async -> Bool {
        guard !socialBusy, localPeer(peer) else { return false }
        socialBusy = true; socialError = nil; defer { socialBusy = false }
        do {
            await sync(force:true); try check()
            guard try await humanNumbers([peer])[peer] != nil,
                  let friend = friendCandidates.first(where:{$0.peer == peer && $0.status == "friend"}) else { throw NodeFailure(status:403,code:"FRIEND_REQUIRED") }
            try await publishFriendshipProof(peer: peer, room: friend.id)
            let existing = rooms.values.filter { room in
                let pair = room.content("m.room.create")["co.guduu.direct.participants"].items.map(\.text)
                return room.direct && pair.count == 2 && Set(pair) == Set([userID,peer])
            }.sorted { lhs, rhs in
                let left = lhs.events.last?["origin_server_ts"].number ?? 0
                let right = rhs.events.last?["origin_server_ts"].number ?? 0
                return left == right ? lhs.id < rhs.id : left > right
            }.first
            let id:String
            if let existing {
                guard !existing.encrypted else { throw NodeFailure(status:403,code:"ENCRYPTED_ROOM") }
                id = existing.id
                if existing.invited { _ = try await api.request("/_matrix/client/v3/rooms/"+HomeAPI.component(id)+"/join",method:"POST",body:.object([:])) }
            } else {
                var body = privateRoomBody; body["is_direct"] = .bool(true); body["invite"] = .array([.string(peer)])
                id = try await createOnce(key:"direct:"+peer,content:["m.federate":.bool(false),"co.guduu.kind":.string("direct.v1"),"co.guduu.direct.participants":.array([.string(userID),.string(peer)])],body:body,requestKey:"co.guduu.direct.request")
            }
            await sync(force:true); openRoom(id); socialNotice = "Conversation ready."; return selectedRoom == id
        } catch { socialFailure(error); return false }
    }
}
private enum SocialFailure: Error { case unconfirmed }


extension HomeModel {
    func inviteFriendToChannel(_ peer:String,channel:String) async -> Bool {
        guard !socialBusy else { return false }
        socialBusy = true; socialError = nil; socialNotice = nil
        defer { socialBusy = false }
        do {
            guard try await humanNumbers([peer])[peer] != nil else { throw NodeFailure(status:403,code:"NOT_PERSON") }
            await sync(force:true); try check()
            guard let relation = friendCandidates.first(where:{$0.peer == peer && $0.status == "friend"}) else { throw NodeFailure(status:403,code:"FRIEND_REQUIRED") }
            let prefix = "/_matrix/client/v3/rooms/"
            let raw = try await api.request(prefix+HomeAPI.component(channel)+"/state",allowArray:true)
            guard case .array = raw else { throw AuthFailure.invalidResponse }
            var room = HomeRoom(id:channel)
            room.merge(.object(["state":.object(["events":raw])]))
            guard room.canManagePersonal(me:userID) else { throw NodeFailure(status:403,code:"CHANNEL_MANAGER_REQUIRED") }
            if ["invite","join"].contains(room.content("m.room.member",key:peer)["membership"].text) { socialNotice = "Already invited or joined."; return true }
            let friendship = try await api.request(prefix+HomeAPI.component(relation.id)+"/state",allowArray:true)
            guard case .array = friendship else { throw AuthFailure.invalidResponse }
            var current = HomeRoom(id:relation.id)
            current.merge(.object(["state":.object(["events":friendship])]))
            let pair = current.content("m.room.create")["co.guduu.friend.participants"].items.map(\.text)
            guard current.kind == "friend.v1", current.content("m.room.create")["m.federate"] == .bool(false),
                  current.content("m.room.create")["type"] == .null, current.content("m.room.create")["co.guduu.organization"] == .null,
                  pair.count == 2, Set(pair) == Set([userID,peer]),
                  pair.allSatisfy({current.content("m.room.member",key:$0)["membership"].text == "join"}),
                  !current.state.values.contains(where:{$0["type"].text == "m.room.member" && ["join","invite"].contains($0["content"]["membership"].text) && !pair.contains($0["state_key"].text)}) else { throw NodeFailure(status:403,code:"FRIENDSHIP_CHANGED") }
            try check()
            _ = try await api.request(prefix+HomeAPI.component(channel)+"/invite",method:"POST",body:.object(["user_id":.string(peer)]))
            await sync(force:true); socialNotice = "Channel invitation sent."; return true
        } catch { socialFailure(error); return false }
    }

    /// Every private chat holds both people and each person's own AI avatar. The server adds a
    /// missing avatar and never one that was removed. This request carries no message.
    func connectPrivateChatAvatars(_ roomID: String) async {
        guard let room = rooms[roomID], let peer = room.directPeer(me: userID), !room.encrypted, !room.invited,
              room.content("m.room.member", key: peer)["membership"].text == "join",
              channelDirectories[roomID] == nil, connectingAvatars.insert(roomID).inserted else { return }
        defer { connectingAvatars.remove(roomID) }
        guard let directory = try? await api.ai(["action": .string("personal_channel_ensure"), "revision": .string(""), "room": .string(roomID)]),
              (try? check()) != nil else { return }
        let avatars = directory["channel_identities"].items
        let joined = { (user: String) in self.rooms[roomID]?.content("m.room.member", key: user)["membership"].text == "join" }
        if avatars.contains(where: { $0["state"].text == "joined" && !joined($0["user_id"].text) }) { await sync(force: true) }
        // Remember only a finished answer; an avatar still being prepared is asked for again next time.
        if !avatars.isEmpty, directory["unavailable_owners"].items.isEmpty,
           avatars.allSatisfy({ ["joined", "removed", "blocked"].contains($0["state"].text) }) { channelDirectories[roomID] = avatars }
    }

    func loadChannelDirectory(_ roomID: String) async {
        if rooms[roomID]?.direct == true { await connectPrivateChatAvatars(roomID); return }
        guard rooms[roomID]?.kind == "personal" else { return }
        if let directory = try? await api.ai(["action": .string("personal_channel_directory"), "revision": .string(""), "room": .string(roomID)]) {
            channelDirectories[roomID] = directory["channel_identities"].items
        }
    }

    var aiDisplayName: String {
        ai["settings"]["name"].text.nonempty ?? "GuDuu"
    }

    func mentionCandidates(for roomID: String, query: String = "") -> [ChannelMentionCandidate] {
        guard let room = rooms[roomID], !room.encrypted else { return [] }
        let identities = channelDirectories[roomID] ?? []
        // Server lists may repeat an identity; keep the first instead of trapping.
        let aiByUser = Dictionary(identities.compactMap { item -> (String, NodeJSON)? in
            let uid = item["user_id"].text
            return uid.hasPrefix("@") ? (uid, item) : nil
        }, uniquingKeysWith: { first, _ in first })
        var results: [ChannelMentionCandidate] = []
        for (stateKey, event) in room.state where stateKey.hasPrefix("m.room.member|") {
            let uid = String(stateKey.dropFirst("m.room.member|".count))
            guard uid != userID, uid.hasPrefix("@"),
                  event["content"]["membership"].text == "join" else { continue }
            // In a private chat only the AI avatars answer a mention; the other person is already notified.
            if room.direct, !room.isAvatar(uid, me: userID) { continue }
            let aiEntry = aiByUser[uid]
            let isOwnAI = aiEntry?["owner"].text == userID
            let isAI = aiEntry != nil || room.direct
            let rawName = event["content"]["displayname"].text.nonempty
                ?? aiEntry?["display_name"].text.nonempty
                ?? (isOwnAI ? aiDisplayName : String(uid.dropFirst().split(separator: ":").first ?? "Member"))
            let finalName = isOwnAI ? aiDisplayName : rawName
            let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
            if !q.isEmpty && !finalName.localizedCaseInsensitiveContains(q) && !uid.localizedCaseInsensitiveContains(q) && !(isAI && "ai".localizedCaseInsensitiveContains(q)) {
                continue
            }
            results.append(ChannelMentionCandidate(userID: uid, displayName: finalName, isAI: isAI, isOwnAI: isOwnAI))
        }
        return results.sorted { a, b in
            if a.isOwnAI != b.isOwnAI { return a.isOwnAI }
            if a.isAI != b.isAI { return a.isAI }
            return a.displayName.localizedStandardCompare(b.displayName) == .orderedAscending
        }
    }

    func selectMention(_ candidate: ChannelMentionCandidate, in roomID: String) {
        var current = drafts[roomID] ?? ""
        if let active = ChannelMentionFormat.activeQuery(in: current) {
            current.removeSubrange(active.range)
            drafts[roomID] = current.trimmingCharacters(in: .whitespaces)
        }
        selectedMentions[roomID] = candidate
    }

    // MARK: - Unified Main AI Authority, Supervisor, Connectors & UI Surface

    func loadMainAIControlState() async {
        await withTaskGroup(of: Void.self) { group in
            group.addTask { await self.loadAuthoritySystem() }
            group.addTask { await self.loadSupervisorSystem() }
            group.addTask { await self.loadConnectorsCatalog() }
            group.addTask { await self.loadUISurface() }
        }
    }

    func runMainAIHarness(
        intent: String,
        confirmed: Bool = true,
        roomID: String? = nil,
        channel: String? = nil,
        params: [String: NodeJSON] = [:],
        turn: String? = nil,
        confirmation: String? = nil
    ) async -> NodeJSON? {
        harnessRejection = nil
        if intent.hasPrefix("app.") {
            guard roomID == nil, channel == nil else { controlError = "Native actions are private to the Main AI conversation."; return nil }
            return await runNativeAction(intent: intent, params: params, confirmed: confirmed)
        }
        guard !controlBusy, !busy else { return nil }
        // A server action runs only from the newest finished turn of the private Main AI thread.
        guard let turn, harnessTurnIsCurrent(turn) else {
            controlError = "Action is stale, busy or not authorized in this conversation."; return nil
        }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        if intent == NativeAppCapabilities.preferenceIntent {
            guard selectedRoom == nil, roomID == nil, channel == nil else {
                controlError = "Settings can only be changed from your Main AI conversation."
                return nil
            }
            do {
                let receipt = try NativeAppCapabilities.apply(params, confirmed: confirmed)
                await loadUISurface()
                controlNotice = receipt["summary"].text
                return receipt
            } catch {
                controlError = AuthCopy.text("Settings were not changed. Check the option or ask again for the current setting.", language: AuthCopy.language)
                return nil
            }
        }
        // Local preference changes above work everywhere; server actions need the node's harness.
        guard !unavailableMainAIServices.contains("harness"), !unavailableHarnessIntents.contains(intent) else {
            controlError = "This node does not offer Main AI actions yet."; return nil
        }
        var body = Self.harnessBody(intent: intent, confirmed: confirmed, roomID: roomID, channel: channel, params: params)
        if let confirmation { body["confirmation"] = .string(confirmation) }
        let outcomeKey: String? = Self.harnessOutcomeKey(turn: turn, intent: intent)
        if let outcomeKey, harnessOutcomes[outcomeKey] != nil {
            // Already ran (or may have run) for this turn: never replay the side effect.
            controlError = "This action was already submitted. Check its result before asking again."
            return nil
        }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-harness", method: "POST", body: .object(body))
            noteMainAIService("harness", failure: nil)
            if let outcomeKey {
                recordHarnessOutcome(outcomeKey, status: res["status"].text.nonempty ?? "completed", summary: res["summary"].text)
            }
            await loadAuthoritySystem()
            await loadSupervisorSystem()
            return res
        } catch {
            noteMainAIService("harness", failure: error)
            let failure = error as? NodeFailure
            if failure?.definitive == true { harnessRejection = failure?.code }
            if failure?.code == "ACTION_UNAVAILABLE" {
                unavailableHarnessIntents.insert(intent)
                controlError = "This node does not offer this Main AI action yet."
            } else if failure?.code == "CONFIRMATION_REQUIRED" {
                // Expired, mismatched or missing confirmation: nothing ran. The card fetches a
                // fresh proposal for the user to review; the write is never resent on its own.
                harnessConfirmIntents.insert(intent)
                controlError = AuthCopy.interface("The confirmation expired or the details changed. Review the refreshed details and confirm again.", language: AuthCopy.language)
            } else if let outcomeKey, failure?.definitive != true {
                // The server may have executed the action before the response was lost.
                recordHarnessOutcome(outcomeKey, status: "unknown", summary: "")
                controlError = "The action result could not be confirmed. Check its result before asking again."
            } else {
                controlError = "Could not run Main AI action."
            }
            return nil
        }
    }

    /// Server harness reads; they run with a single confirmation tap.
    nonisolated static let harnessReadIntents: Set<String> = ["scan_channels", "check_email", "check_github"]

    /// Writes (and any read the node asked to confirm) are shown from the node's own proposal.
    func harnessNeedsProposal(_ intent: String) -> Bool {
        !intent.hasPrefix("app.") && intent != NativeAppCapabilities.preferenceIntent
            && (!Self.harnessReadIntents.contains(intent) || harnessConfirmIntents.contains(intent))
    }

    nonisolated static func harnessBody(intent: String, confirmed: Bool, roomID: String?, channel: String?, params: [String: NodeJSON]) -> [String: NodeJSON] {
        var body: [String: NodeJSON] = ["intent": .string(intent), "confirmed": .bool(confirmed), "consent": .bool(true)]
        if let roomID, !roomID.isEmpty { body["room_id"] = .string(roomID) }
        if let channel, !channel.isEmpty { body["channel"] = .string(channel) }
        if !params.isEmpty { body["params"] = .object(params) }
        return body
    }

    /// Step one of a confirmed write: asks the node for the exact normalized action and its
    /// content-bound `confirmation`. Nothing runs and no outcome is recorded for a proposal.
    func proposeMainAIHarness(intent: String, roomID: String? = nil, channel: String? = nil,
                              params: [String: NodeJSON] = [:], turn: String) async -> NodeJSON? {
        guard harnessNeedsProposal(intent) else { return nil }
        guard harnessTurnIsCurrent(turn) else {
            controlError = "Action is stale, busy or not authorized in this conversation."; return nil
        }
        guard !unavailableMainAIServices.contains("harness"), !unavailableHarnessIntents.contains(intent) else { return nil }
        let outcomeKey = Self.harnessOutcomeKey(turn: turn, intent: intent)
        guard harnessOutcomes[outcomeKey] == nil else { return nil }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-harness", method: "POST",
                                            body: .object(Self.harnessBody(intent: intent, confirmed: false, roomID: roomID, channel: channel, params: params)))
            noteMainAIService("harness", failure: nil)
            guard harnessTurnIsCurrent(turn), res["intent"].text == intent else { throw AuthFailure.invalidResponse }
            if res["status"].text == "awaiting_confirmation" { return res }
            // The node ran a read under the account's L1 policy: record it so it never repeats.
            recordHarnessOutcome(outcomeKey, status: res["status"].text.nonempty ?? "completed", summary: res["summary"].text)
            return res
        } catch {
            noteMainAIService("harness", failure: error)
            if (error as? NodeFailure)?.code == "ACTION_UNAVAILABLE" { unavailableHarnessIntents.insert(intent) }
            else { controlError = AuthCopy.interface("Could not load the exact action from your node. Try again.", language: AuthCopy.language) }
            return nil
        }
    }

    /// Watches keyed by channel (or room); a duplicated server entry keeps the first one.
    nonisolated static func watchesByChannel(_ watches: [NodeJSON]) -> [String: NodeJSON] {
        Dictionary(watches.map { ($0["channel"].text.nonempty ?? $0["room_id"].text, $0) }, uniquingKeysWith: { first, _ in first })
    }

    static func harnessOutcomeKey(turn: String, intent: String) -> String { turn + "|" + intent }

    /// True only for the latest finished turn of the open Main AI thread, outside any room.
    func harnessTurnIsCurrent(_ turn: String) -> Bool {
        guard alive, !turn.isEmpty, selectedRoom == nil, !restoringCachedAI, !ai["thread"].text.isEmpty,
              let last = turns.last else { return false }
        return last["id"].text == turn && last["status"].text == "succeeded"
    }

    func recordHarnessOutcome(_ key: String, status: String, summary: String) {
        harnessOutcomes[key] = .object(["status": .string(status), "summary": .string(summary)])
        do { try store.save(harnessOutcomes, account: scope + "|harness-outcomes") }
        catch { controlError = "Operation finished, but its status could not be saved on this device." }
    }

    /// Records whether the node serves a Main AI service: 404 means the node has no such
    /// endpoint, so its UI stays grey instead of offering actions that cannot run.
    func noteMainAIService(_ name: String, failure: Error?) {
        if let failure {
            if (failure as? NodeFailure)?.status == 404 { unavailableMainAIServices.insert(name) }
        } else {
            unavailableMainAIServices.remove(name)
        }
    }

    func loadAuthoritySystem() async {
        do {
            authoritySystem = try await api.request(
                "/organizations/api/v1/workspace/main-ai-authority",
                query: [URLQueryItem(name: "scope", value: "system")]
            )
            controlError = nil
            noteMainAIService("authority", failure: nil)
        } catch {
            // Older nodes without authority tables degrade cleanly.
            noteMainAIService("authority", failure: error)
            if unavailableMainAIServices.contains("authority") { authoritySystem = .null }
        }
    }

    func loadSupervisorSystem() async {
        do {
            supervisorSystem = try await api.request(
                "/organizations/api/v1/workspace/main-ai-supervisor",
                query: [URLQueryItem(name: "scope", value: "system")]
            )
            controlError = nil
            noteMainAIService("supervisor", failure: nil)
        } catch {
            // Older nodes without supervisor tables degrade cleanly.
            noteMainAIService("supervisor", failure: error)
            if unavailableMainAIServices.contains("supervisor") { supervisorSystem = .null }
        }
    }

    func readNotionPage(_ pageID: String? = nil) async throws -> NodeJSON {
        let body: [String: NodeJSON] = pageID.map { ["action": .string("notion_page"), "revision": .string(""), "page_id": .string($0)] }
            ?? ["action": .string("notion_search"), "revision": .string(""), "query": .string("")]
        let result = try await api.ai(body)
        try check()
        return result["notion_result"]
    }

    func readDropboxFolder(_ path: String = "", cursor: String = "") async throws -> NodeJSON {
        let result = try await api.ai(["action": .string("dropbox_list"), "revision": .string(""), "path": .string(path), "cursor": .string(cursor)])
        try check()
        return result["dropbox_result"]
    }

    func readSlack(_ channel: String = "", cursor: String = "") async throws -> NodeJSON {
        let body: [String: NodeJSON] = channel.isEmpty
            ? ["action": .string("slack_list"), "revision": .string(""), "cursor": .string(cursor)]
            : ["action": .string("slack_history"), "revision": .string(""), "channel": .string(channel)]
        let result = try await api.ai(body)
        try check()
        return result["slack_result"]
    }

    func refreshSlackConnection() async {
        do { let result = try await api.ai(["action":.string("slack_status"),"revision":.string("")]); try check(); slackConnection = result["slack"] }
        catch { if alive { slackConnection = .null } }
    }
    func connectSlack(writing: Bool = false, events: Bool = false) async {
        guard alive, !slackBusy else { return }
        slackBusy = true; slackError = nil
        defer { slackBusy = false }
        do {
            let start = try await api.ai(["action":.string(events ? "slack_events_start" : writing ? "slack_write_start" : "slack_start"),"revision":.string(""),"consent":.bool(true)])
            try check()
            if start["already_connected"].flag { slackConnection = start["slack"]; return }
            guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "slack.com", !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await slackBrowser.authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false)
            try check()
            let code = try Self.slackConnectorCode(callback, state: start["state"].text)
            let result = try await api.ai(["action":.string("slack_finish"),"revision":.string(""),"state":start["state"],"code":.string(code)])
            try check(); slackConnection = result["slack"]
        } catch AuthFailure.cancelled { }
        catch { if alive { slackError = AuthCopy.interface("Slack authorization was not completed. Try again later.", language: AuthCopy.language) } }
    }
    static func slackConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "slack-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count, items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
    func disconnectSlack() async {
        guard alive, !slackBusy else { return }
        slackBusy = true; slackError = nil
        defer { slackBusy = false }
        do { let result = try await api.ai(["action":.string("slack_disconnect"),"revision":.string("")]); try check(); slackConnection = result["slack"] }
        catch { if alive { slackError = AuthCopy.interface("Could not confirm the disconnection. Refresh the connection status.", language: AuthCopy.language); await refreshSlackConnection() } }
    }

    func refreshDropboxConnection() async {
        do { let result = try await api.ai(["action":.string("dropbox_status"),"revision":.string("")]); try check(); dropboxConnection = result["dropbox"] }
        catch { if alive { dropboxConnection = .null } }
    }
    func connectDropbox(writing: Bool = false) async {
        guard alive, !dropboxBusy else { return }
        dropboxBusy = true; dropboxError = nil
        defer { dropboxBusy = false }
        do {
            let start = try await api.ai(["action":.string(writing ? "dropbox_write_start" : "dropbox_start"),"revision":.string(""),"consent":.bool(true)])
            try check()
            if start["already_connected"].flag { dropboxConnection = start["dropbox"]; return }
            guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "www.dropbox.com", !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await dropboxBrowser.authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false)
            try check()
            let code = try Self.dropboxConnectorCode(callback, state: start["state"].text)
            let result = try await api.ai(["action":.string("dropbox_finish"),"revision":.string(""),"state":start["state"],"code":.string(code)])
            try check(); dropboxConnection = result["dropbox"]
        } catch AuthFailure.cancelled { }
        catch { if alive { dropboxError = AuthCopy.interface("Dropbox authorization was not completed. Try again later.", language: AuthCopy.language) } }
    }
    static func dropboxConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "dropbox-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count, items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
    func disconnectDropbox() async {
        guard alive, !dropboxBusy else { return }
        dropboxBusy = true; dropboxError = nil
        defer { dropboxBusy = false }
        do { let result = try await api.ai(["action":.string("dropbox_disconnect"),"revision":.string("")]); try check(); dropboxConnection = result["dropbox"] }
        catch { if alive { dropboxError = AuthCopy.interface("Could not confirm the disconnection. Refresh the connection status.", language: AuthCopy.language); await refreshDropboxConnection() } }
    }

    func refreshNotionConnection() async {
        do { let result = try await api.ai(["action":.string("notion_status"),"revision":.string("")]); try check(); notionConnection = result["notion"] }
        catch { if alive { notionConnection = .null } }
    }
    func connectNotion(switchAccount: Bool = false) async {
        guard alive, !notionBusy else { return }
        notionBusy = true; notionError = nil
        defer { notionBusy = false }
        do {
            if switchAccount {
                let cleared = try await api.ai(["action":.string("notion_disconnect"),"revision":.string("")])
                try check()
                guard cleared["notion"]["status"].text == "disconnected" else { throw AuthFailure.invalidResponse }
                notionConnection = cleared["notion"]
            }
            let start = try await api.ai(["action":.string("notion_start"),"revision":.string(""),"consent":.bool(true)])
            try check()
            if start["already_connected"].flag {
                notionConnection = start["notion"]
                guard !switchAccount else { throw AuthFailure.invalidResponse }
                return
            }
            guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "api.notion.com", !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await notionBrowser.authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: switchAccount)
            try check()
            let code = try Self.notionConnectorCode(callback, state: start["state"].text)
            let result = try await api.ai(["action":.string("notion_finish"),"revision":.string(""),"state":start["state"],"code":.string(code)])
            try check(); notionConnection = result["notion"]
        } catch AuthFailure.cancelled { }
        catch { if alive { notionError = AuthCopy.interface("Notion authorization was not completed. Try again later.", language: AuthCopy.language) } }
    }
    static func notionConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "notion-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count, items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
    func disconnectNotion() async {
        guard alive, !notionBusy else { return }
        notionBusy = true; notionError = nil
        defer { notionBusy = false }
        do { let result = try await api.ai(["action":.string("notion_disconnect"),"revision":.string("")]); try check(); notionConnection = result["notion"] }
        catch { if alive { notionError = AuthCopy.interface("Could not confirm the disconnection. Refresh the connection status.", language: AuthCopy.language); await refreshNotionConnection() } }
    }

    func refreshGoogleConnection() async {
        do { let result = try await api.ai(["action":.string("google_status"),"revision":.string("")]); try check(); googleConnection = result["google"] }
        catch { if alive { googleConnection = .null; youtubeFeed = .null } }
    }
    func connectGoogle(updateFeed: Bool = true, action: String = "google_start") async {
        guard alive, !googleBusy else { return }
        googleBusy = true; googleError = nil
        defer { googleBusy = false }
        do {
            let start = try await api.ai(["action":.string(action),"revision":.string(""),"consent":.bool(true)])
            try check()
            if start["already_connected"].flag { googleConnection = start["google"]; return }
            guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "accounts.google.com", !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await googleBrowser.authenticate(url: url, callbackScheme: "co.guduu.mobile", ephemeral: false)
            try check()
            let code = try Self.googleConnectorCode(callback, state: start["state"].text)
            let result = try await api.ai(["action":.string("google_finish"),"revision":.string(""),"state":start["state"],"code":.string(code)])
            try check(); googleConnection = result["google"]
            if action != "google_start" { await refreshAI() }
            if updateFeed && action == "google_start" && googleConnection["youtube_readable"].flag {
                await refreshFeedPreferences()
                if feedPreferencesLoaded { _ = await saveFeedPreferences(keywords: feedKeywords, sources: feedSourceIDs.union(["youtube-subscriptions"])) }
                await refreshFeed()
            }
        } catch AuthFailure.cancelled { }
        catch { if alive { googleError = action == "google_start" ? AuthCopy.interface("Google authorization was not completed. Try again later.", language: AuthCopy.language) : AuthCopy.interface("Authorization was not completed. Try again.", language: AuthCopy.language) } }
    }
    static func googleConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "google-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count, items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
    func disconnectGoogle() async {
        guard alive, !googleBusy else { return }
        googleBusy = true; googleError = nil
        defer { googleBusy = false }
        do { let result = try await api.ai(["action":.string("google_disconnect"),"revision":.string("")]); try check(); googleConnection = result["google"]; youtubeFeed = .null; await refreshAI() }
        catch { if alive { googleError = AuthCopy.interface("Could not confirm the disconnection. Refresh the connection status.", language: AuthCopy.language); await refreshGoogleConnection() } }
    }

    func refreshXConnection() async {
        let revision = xRevision
        do { let result = try await api.ai(["action":.string("x_status"),"revision":.string("")]); try check(); guard revision == xRevision else { return }; xConnection = result["x"] }
        catch { if alive && revision == xRevision { xConnection = .null; xFeed = .null } }
    }
    func connectX() async {
        guard alive, !xBusy else { return }
        xBusy = true; xError = nil
        let revision = xRevision
        defer { xBusy = false }
        do {
            let start = try await api.ai(["action":.string("x_start"),"revision":.string(""),"consent":.bool(true)])
            try check()
            guard revision == xRevision else { throw AuthFailure.cancelled }
            if start["already_connected"].flag { xConnection = start["x"]; return }
            guard let url = URL(string: start["authorization_url"].text), url.scheme == "https", url.host == "x.com", !start["state"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let callback = try await xBrowser.authenticateX(url: url, state: start["state"].text)
            try check()
            let code = try Self.xConnectorCode(callback, state: start["state"].text)
            let result = try await api.ai(["action":.string("x_finish"),"revision":.string(""),"state":start["state"],"code":.string(code)])
            try check(); xConnection = result["x"]
            await refreshXConnection()
        } catch AuthFailure.cancelled { }
        catch { if alive { xError = AuthCopy.interface("X authorization was not completed. Try again later.", language: AuthCopy.language) } }
    }
    func cancelXConnection() { xRevision = UUID(); xBrowser.cancel() }
    func enableXFeedReading() async {
        await refreshXConnection()
        guard xConnection["timeline_readable"].flag,
              xConnection["package"]["member_active"].flag,
              xConnection["package"]["status"].text == "active" else { return }
        await refreshFeedPreferences()
        if feedPreferencesLoaded { _ = await saveFeedPreferences(keywords: feedKeywords, sources: feedSourceIDs.union(["x-personal"])) }
        await refreshFeed()
    }
    static func xConnectorCode(_ url: URL, state: String) throws -> String {
        guard url.scheme == "co.guduu.mobile", url.host == "x-connector", url.path.isEmpty,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment == nil else { throw AuthFailure.invalidCallback }
        let items = parts.queryItems ?? []
        guard Set(items.map(\.name)).isSubset(of: ["state", "code", "error"]), Set(items.map(\.name)).count == items.count, items.first(where: { $0.name == "state" })?.value == state else { throw AuthFailure.invalidCallback }
        if items.contains(where: { $0.name == "error" }) { throw AuthFailure.cancelled }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty, code.count <= 4096 else { throw AuthFailure.invalidCallback }
        return code
    }
    func disconnectX() async {
        guard alive, !xBusy else { return }
        xRevision = UUID(); xFeed = .null
        xBusy = true; xError = nil
        defer { xBusy = false }
        do { let result = try await api.ai(["action":.string("x_disconnect"),"revision":.string("")]); try check(); xConnection = result["x"]; xFeed = .null }
        catch { if alive { xError = AuthCopy.interface("Could not confirm the disconnection. Refresh the connection status.", language: AuthCopy.language); await refreshXConnection() } }
    }

    func refreshXFeed() async {
        let revision = xRevision
        await refreshXConnection()
        guard revision == xRevision, xConnection["timeline_readable"].flag, xConnection["package"]["member_active"].flag, xConnection["package"]["status"].text == "active", feedSourceIDs.contains("x-personal") else { xFeed = .null; return }
        do {
            let value = try await api.ai(["action":.string("x_timeline"),"revision":.string("")]); try check()
            guard revision == xRevision else { return }
            xFeed = value["timeline"]
        } catch { if alive { xFeed = .null } }
    }

    func refreshGitHubConnector() async {
        do {
            let result = try await api.ai(); try check()
            githubConnector = result["github_connection"]
        } catch { if alive { githubConnector = .null } }
    }

    func githubConnectorAction(_ action: String) async {
        guard alive, !githubConnectorBusy, ["github_start", "github_check", "github_disconnect"].contains(action) else { return }
        githubConnectorBusy = true; githubConnectorError = nil
        defer { githubConnectorBusy = false }
        do {
            let current = try await api.ai(); try check()
            guard !current["revision"].text.isEmpty else { throw AuthFailure.invalidResponse }
            let result = try await api.ai(["action": .string(action), "revision": current["revision"]]); try check()
            githubConnector = result["github_connection"]
            githubConnectorError = result["github_notice"].text.nonempty
            await refreshAI()
        } catch {
            if alive { githubConnectorError = AuthCopy.interface("Could not confirm the GitHub connection. Refresh before trying again.", language: AuthCopy.language); await refreshGitHubConnector() }
        }
    }

    func loadConnectorsCatalog() async {
        async let slack: Void = refreshSlackConnection()
        async let dropbox: Void = refreshDropboxConnection()
        async let notion: Void = refreshNotionConnection()
        async let google: Void = refreshGoogleConnection()
        async let x: Void = refreshXConnection()
        async let github: Void = refreshGitHubConnector()
        do {
            let value = try await api.request("/organizations/api/v1/workspace/main-ai-connectors")
            try check()
            guard case .array = value["categories"] else { throw AuthFailure.invalidResponse }
            connectorsCatalog = value; connectorsError = nil; connectorsLoaded = true
            noteMainAIService("connectors", failure: nil)
        } catch {
            guard alive else { return }
            noteMainAIService("connectors", failure: error)
            // Never display cached authorization as current after a failed check.
            connectorsCatalog = .null; connectorsLoaded = false
            connectorsError = AuthCopy.interface("Connector status is not available yet. Refresh to try again. Unavailable services stay dimmed.", language: AuthCopy.language)
        }
        await slack
        await dropbox
        await notion
        await google
        await x
        await github
        if !connectorsLoaded {
            // Current personal-node connectors are authoritative even when the
            // legacy organization catalog is unavailable. Never invent access.
            let rows: [NodeJSON] = [
                .object(["id": .string("google"), "name": .string("Google"), "supported": .bool(googleConnection["configured"].flag), "status": googleConnection["status"]]),
                .object(["id": .string("x"), "name": .string("X"), "supported": .bool(xConnection["configured"].flag), "status": xConnection["status"]]),
                .object(["id": .string("github"), "name": .string("GitHub"), "supported": .bool(githubConnector["configured"].flag), "status": githubConnector["status"]])
            ]
            if rows.contains(where: { !$0["status"].text.isEmpty }) {
                connectorsCatalog = .object(["personal_catalog": .bool(true), "categories": .array([.object(["id": .string("personal"), "services": .array(rows)])])])
                connectorsLoaded = true; connectorsError = nil
            }
        }
    }

    func loadUISurface() async {
        if ai["runtime"]["surface_context_version"].number >= 3 { nativePermissions = await NativeSystemPermissions.snapshot() }
        uiSurface = capabilitySnapshot()
    }

    func requestChannelEscalation(
        roomID: String,
        channel: String? = nil,
        capability: String,
        requestKind: String,
        scope: String,
        reason: String,
        proposedAction: String = ""
    ) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("request"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "capability": .string(capability),
            "request_kind": .string(requestKind),
            "scope": .string(scope),
            "reason": .string(reason),
        ]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        if !proposedAction.isEmpty { body["proposed_action"] = .string(proposedAction) }
        do {
            _ = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST", body: .object(body))
            controlNotice = "Escalation sent to Main AI."
            await loadAuthoritySystem()
            await loadSupervisorSystem()
        } catch {
            controlError = "Could not send escalation request."
        }
    }

    func resolveEscalation(roomID: String, channel: String? = nil, escalationID: String, decision: String, resultSummary: String? = nil) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("resolve"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "escalation_id": .string(escalationID),
            "decision": .string(decision),
            "view": .string("system"),
        ]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        if let resultSummary, !resultSummary.isEmpty { body["result_summary"] = .string(resultSummary) }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST", body: .object(body))
            if case .object = res["system"] { authoritySystem = res["system"] }
            await loadSupervisorSystem()
            await loadUISurface()
        } catch {
            controlError = "Could not update escalation."
        }
    }

    func brokerExecuteEscalation(roomID: String, channel: String? = nil, escalationID: String, capability: String? = nil) async {
        guard !controlBusy else { return }
        if let capability, let reason = NativeAuthorityHubView.brokerBlockedReason(capability) {
            controlError = AuthCopy.interface(reason, language: AuthCopy.language); return
        }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("broker_execute"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "escalation_id": .string(escalationID),
            "view": .string("system"),
        ]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST", body: .object(body))
            if case .object = res["system"] { authoritySystem = res["system"] }
            let msg = res["message"].text.nonempty ?? res["summary"].text.nonempty
            if let msg { controlNotice = msg }
            await loadSupervisorSystem()
        } catch {
            controlError = "Main AI broker execution failed."
        }
    }

    enum ChannelChangeResult: Equatable { case executed, notApplied, unknown, expired, failed }

    private func channelManageBody(roomID: String, channel: String?, escalationID: String, operation: String?, value: String?, confirmation: String?) -> [String: NodeJSON] {
        var body: [String: NodeJSON] = ["action": .string("broker_execute"), "consent": .bool(true), "room_id": .string(roomID),
                                        "escalation_id": .string(escalationID), "view": .string("system")]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        if let operation, let value { body["params"] = .object(["operation": .string(operation), "value": .string(value)]) }
        if let confirmation { body["confirmation"] = .string(confirmation) }
        return body
    }

    /// Step one of a brokered channel rename/topic change: the node returns the exact change
    /// (current and proposed value) and a confirmation bound to it. Nothing is written.
    func proposeChannelChange(roomID: String, channel: String? = nil, escalationID: String, operation: String, value: String) async -> NodeJSON? {
        guard !controlBusy, ["set_name", "set_topic"].contains(operation) else { return nil }
        let proposed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !proposed.isEmpty, proposed.count <= 300, !proposed.contains("\0") else {
            controlError = AuthCopy.interface("Enter a name or topic of up to 300 characters.", language: AuthCopy.language); return nil
        }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST",
                                            body: .object(channelManageBody(roomID: roomID, channel: channel, escalationID: escalationID, operation: operation, value: proposed, confirmation: nil)))
            if case .object = res["system"] { authoritySystem = res["system"] }
            guard res["status"].text == "awaiting_confirmation", res["capability"].text == "channel.manage",
                  res["escalation_id"].text == escalationID, res["confirmation"].text.nonempty != nil,
                  res["change"]["operation"].text == operation, res["change"]["proposed"].text == proposed else { throw AuthFailure.invalidResponse }
            return res
        } catch {
            controlError = AuthCopy.interface("Could not load the exact channel change. Try again.", language: AuthCopy.language)
            await loadAuthoritySystem()
            return nil
        }
    }

    /// Step two: sends the same change with the node's confirmation. An unconfirmed result is
    /// "unknown" and is settled by checking, never by sending the change again.
    func confirmChannelChange(roomID: String, channel: String? = nil, escalationID: String, operation: String, value: String, confirmation: String) async -> ChannelChangeResult {
        guard !controlBusy, !brokerResultUnknown.contains(escalationID) else { return .failed }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let unknownCopy = AuthCopy.interface("Result unknown. The channel change will not be resent; check its result.", language: AuthCopy.language)
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST",
                                            body: .object(channelManageBody(roomID: roomID, channel: channel, escalationID: escalationID, operation: operation, value: value, confirmation: confirmation)))
            if case .object = res["system"] { authoritySystem = res["system"] }
            switch res["status"].text {
            case "executed": controlNotice = res["summary"].text.nonempty; return .executed
            case "not_applied": controlNotice = res["message"].text.nonempty; return .notApplied
            default: brokerResultUnknown.insert(escalationID); controlError = unknownCopy; return .unknown
            }
        } catch {
            guard let failure = error as? NodeFailure, failure.definitive else {
                brokerResultUnknown.insert(escalationID); controlError = unknownCopy
                await loadAuthoritySystem()
                return .unknown
            }
            switch failure.code {
            case "CONFIRMATION_REQUIRED":
                controlError = AuthCopy.interface("The confirmation expired or the details changed. Review the refreshed details and confirm again.", language: AuthCopy.language)
                return .expired
            case "ALREADY_SUBMITTED": controlError = AuthCopy.interface("This change was already submitted. Check its result before asking again.", language: AuthCopy.language)
            case "BROKER_IN_PROGRESS": controlError = AuthCopy.interface("This channel change is still in progress. Check its result shortly.", language: AuthCopy.language)
            case "CHANNEL_MANAGE_REJECTED": controlError = AuthCopy.interface("The channel refused this change. Nothing was changed.", language: AuthCopy.language)
            default:
                controlError = failure.status == 403
                    ? AuthCopy.interface("You can no longer manage this channel.", language: AuthCopy.language)
                    : AuthCopy.interface("The channel change was not made.", language: AuthCopy.language)
            }
            await loadAuthoritySystem()
            return .failed
        }
    }

    /// Settles an unknown channel change. When the node recorded the write as executing or
    /// uncertain, broker_execute without a change asks it to read room state; it never resends.
    func checkChannelChange(roomID: String, channel: String? = nil, escalationID: String, state: String) async {
        guard !controlBusy else { return }
        guard ["uncertain", "executing"].contains(state) else {
            await loadAuthoritySystem()
            let current = authoritySystem["escalations"].items.first { $0["id"].text == escalationID }?["state"].text ?? ""
            if !["uncertain", "executing"].contains(current) { brokerResultUnknown.remove(escalationID) }
            return
        }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST",
                                            body: .object(channelManageBody(roomID: roomID, channel: channel, escalationID: escalationID, operation: nil, value: nil, confirmation: nil)))
            if case .object = res["system"] { authoritySystem = res["system"] }
            controlNotice = res["summary"].text.nonempty ?? res["message"].text.nonempty
            if ["executed", "not_applied"].contains(res["status"].text) { brokerResultUnknown.remove(escalationID) }
        } catch {
            controlError = (error as? NodeFailure)?.code == "BROKER_IN_PROGRESS"
                ? AuthCopy.interface("This channel change is still in progress. Check its result shortly.", language: AuthCopy.language)
                : AuthCopy.interface("Could not check the channel change. Try again.", language: AuthCopy.language)
        }
    }

    func revokeCapabilityGrant(roomID: String, channel: String? = nil, capability: String) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("revoke"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "capability": .string(capability),
            "view": .string("system"),
        ]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-authority", method: "POST", body: .object(body))
            if case .object = res["system"] { authoritySystem = res["system"] }
        } catch {
            controlError = "Could not revoke capability."
        }
    }

    func upsertChannelWatch(roomID: String, channel: String? = nil, sourceType: String, enabled: Bool, intervalSeconds: Int, label: String) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("watch_upsert"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "source_type": .string(sourceType),
            "enabled": .bool(enabled),
            "interval_seconds": .number(Double(intervalSeconds)),
            "label": .string(label),
            "view": .string("system"),
        ]
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-supervisor", method: "POST", body: .object(body))
            if case .object = res["system"] { supervisorSystem = res["system"] }
            await loadUISurface()
        } catch {
            controlError = "Could not update channel watch."
        }
    }

    func scanSupervisorNow() async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let body: [String: NodeJSON] = ["action": .string("scan_now"), "consent": .bool(true)]
        do {
            supervisorSystem = try await api.request("/organizations/api/v1/workspace/main-ai-supervisor", method: "POST", body: .object(body))
            await loadUISurface()
        } catch {
            controlError = "Could not scan watched channels."
        }
    }

    func actOnAttentionItem(roomID: String, channel: String? = nil, itemID: String, itemAction: String) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        var body: [String: NodeJSON] = [
            "action": .string("item_action"),
            "consent": .bool(true),
            "room_id": .string(roomID),
            "item_id": .string(itemID),
            "item_action": .string(itemAction),
            "view": .string("system"),
        ]
        if itemAction == "snooze" { body["snooze_seconds"] = .number(3600) }
        if let channel, !channel.isEmpty, channel != roomID { body["channel"] = .string(channel) }
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-supervisor", method: "POST", body: .object(body))
            if case .object = res["system"] { supervisorSystem = res["system"] }
        } catch {
            controlError = "Could not update attention item."
        }
    }

    func updateAutonomyPolicy(_ updates: [String: Bool]) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let encoded = updates.mapValues { NodeJSON.bool($0) }
        let body: [String: NodeJSON] = [
            "action": .string("policy_update"),
            "consent": .bool(true),
            "policy": .object(encoded),
        ]
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-supervisor", method: "POST", body: .object(body))
            if case .object = res["system"] { supervisorSystem = res["system"] }
        } catch {
            controlError = "Could not update autonomy policy."
        }
    }

    /// Returns whether the server accepted the connection, so the editor keeps input on failure.
    @discardableResult
    func connectService(connectorID: String, config: [String: String], secret: [String: String], verifyLive: Bool = false) async -> Bool {
        guard !controlBusy else { return false }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let body: [String: NodeJSON] = [
            "action": .string("connect"),
            "consent": .bool(true),
            "connector_id": .string(connectorID),
            "config": .object(config.mapValues(NodeJSON.string)),
            "secret": .object(secret.mapValues(NodeJSON.string)),
            "verify_live": .bool(verifyLive),
        ]
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-connectors", method: "POST", body: .object(body))
            if case .object = res["catalog"] { connectorsCatalog = res["catalog"] }
            controlNotice = AuthCopy.format("Connected %@.", language: AuthCopy.language, connectorID)
            await loadUISurface()
            return true
        } catch {
            controlError = "Could not connect service."
            return false
        }
    }

    func testConnector(connectorID: String) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let body: [String: NodeJSON] = [
            "action": .string("test"),
            "consent": .bool(true),
            "connector_id": .string(connectorID),
        ]
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-connectors", method: "POST", body: .object(body))
            if case .object = res["catalog"] { connectorsCatalog = res["catalog"] }
            controlNotice = res["summary"].text.nonempty ?? "Connection verified."
        } catch {
            controlError = "Connection check failed."
        }
    }

    func disconnectConnector(connectorID: String) async {
        guard !controlBusy else { return }
        controlBusy = true; controlError = nil; controlNotice = nil
        defer { controlBusy = false }
        let body: [String: NodeJSON] = [
            "action": .string("disconnect"),
            "consent": .bool(true),
            "connector_id": .string(connectorID),
        ]
        do {
            let res = try await api.request("/organizations/api/v1/workspace/main-ai-connectors", method: "POST", body: .object(body))
            if case .object = res["catalog"] { connectorsCatalog = res["catalog"] }
            controlNotice = AuthCopy.format("Disconnected %@.", language: AuthCopy.language, connectorID)
            await loadUISurface()
        } catch {
            controlError = "Could not disconnect service."
        }
    }

    func discussBriefingInMainAI(_ prompt: String) {
        selectedRoom = nil
        selectedTab = "Main chat"
        writeDraft(prompt)
    }

}


/// Native-owned inventory: display availability is distinct from conversational execution.
/// Invitation input never changes the authenticated node or follows arbitrary URLs.
enum SocialInvitationInput {
    static func channelCode(_ input: String, origin: URL) -> String? {
        let value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let pattern = "^[A-Za-z0-9_-]{43}$"
        if value.range(of: pattern, options: .regularExpression) != nil { return value }
        guard let url = URLComponents(string: value), url.scheme == "https",
              url.host == origin.host, url.port == origin.port, url.user == nil, url.password == nil,
              url.path == "/apply", url.query == nil, let fragment = url.fragment,
              fragment.hasPrefix("channel="), !fragment.contains("&") else { return nil }
        let code = String(fragment.dropFirst(8))
        return code.range(of: pattern, options: .regularExpression) != nil ? code : nil
    }
}

extension HomeModel {
    func channelInvitation(_ code: String, submit: Bool) async throws -> NodeJSON {
        guard !socialBusy, SocialInvitationInput.channelCode(code, origin: api.configuration.origin) == code else { throw AuthFailure.invalidResponse }
        socialBusy = true
        defer { socialBusy = false }
        let result = try await api.request("/organizations/api/v1/workspace/channel-invite-use", method: "POST", body: .object([
            "code": .string(code), "action": .string(submit ? "submit" : "preview"), "consent": .bool(true)]))
        try check()
        guard result["name"].text.count <= 80,
              ["room_id", "channel"].allSatisfy({ result[$0].text.range(of: "^![^\\s/?#\\\\]{1,254}$", options: .regularExpression) != nil }),
              ["approval", "direct"].contains(result["mode"].text),
              case .bool = result["available"], case .number(let expiry) = result["expires_at"], expiry.isFinite, expiry >= 0,
              result["request"] == .null || ["pending", "uncertain", "invited", "rejected"].contains(result["request"]["status"].text)
        else { throw AuthFailure.invalidResponse }
        return result
    }
}

// Workspace identity is stored with the space, independently of its display name or node.
enum WorkspaceBadge {
    static let symbols = ["rectangle.3.group", "person.2", "briefcase", "paintbrush", "chevron.left.forwardslash.chevron.right", "book.closed", "lightbulb", "globe"]
}


extension HomeModel {
    func capabilitySnapshot() -> NodeJSON {
        var states: [String: String] = [:]
        // Cached records are not current connectivity evidence. Execution checks the service again.
        states["ai_preferences"] = aiError != nil ? "unavailable" : "unknown"
        var snapshot = NativeCapabilityRegistry.snapshot(context: nativeActionContext, version: ai["runtime"]["surface_context_version"].number >= 3 ? 3 : 2, permissions: nativePermissions, serviceStates: states,
                                                          skins: ai["runtime"]["skins_version"].number >= 1)
        if case .object(var fields) = snapshot {
            if ai["runtime"]["surface_context_version"].number >= 3 && nativeIdeaActions.isSuperset(of: ["app.idea_edit", "app.idea_delete"]) {
                fields["actions"] = .array(fields["actions", default: .null].items + ["app.idea_edit", "app.idea_delete"].map(NodeJSON.string))
            }
            if ai["goal_automation"]["feature_cards_version"].number >= 1,
               fields["actions", default: .null].items.contains(.string("app.idea_edit")) {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.feature_update")])
            }
            if ai["goal_automation"]["feature_cards_version"].number >= 2,
               fields["actions", default: .null].items.contains(.string("app.feature_update")) {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.feature_manage")])
            }
            if ai["goal_automation"]["feature_cards_version"].number >= 3,
               fields["actions", default: .null].items.contains(.string("app.feature_update")) {
                fields["interest_tag_controls"] = .bool(true)
            }
            if ai["goal_automation"]["feature_cards_version"].number >= 4,
               fields["actions", default: .null].items.contains(.string("app.feature_update")) {
                fields["routine_cards"] = .bool(true)
            }
            if ai["goal_automation"]["feature_cards_version"].number >= 5,
               fields["actions", default: .null].items.contains(.string("app.feature_update")) {
                fields["routine_pages"] = .bool(true)
            }
            if ai["goal_automation"]["connector_writes_version"].number >= 1,
               fields["actions", default: .null].items.contains(.string("app.idea_edit")) {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.connector_write")])
            }
            if ai["goal_automation"]["connector_writes_version"].number >= 2,
               fields["actions", default: .null].items.contains(.string("app.connector_write")) {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.connector_publish")])
            }
            if ai["goal_automation"]["connector_writes_version"].number >= 3,
               fields["actions", default: .null].items.contains(.string("app.connector_publish")) {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.workspace_publish"), .string("app.local_file")])
                if NativeMacOperations.adapter != nil {
                    fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.mac_command"), .string("app.mac_screen")])
                    fields["mac_operations"] = NativeMacOperations.status()
                }
            }
            if ai["runtime"]["douyin_local_version"].number >= 1, NativeMacOperations.adapter != nil {
                fields["actions"] = .array(fields["actions", default: .null].items + [.string("app.douyin")])
                let state = douyinConnection["status"].text
                fields["douyin_local"] = .object(["version": .number(1), "status": .string(["not_installed", "disconnected", "pending", "authorized", "reauth", "failed"].contains(state) ? state : "unknown")])
            }
            if ai["runtime"]["terminal_local_version"].number >= 1 {
                let state = localTerminal.isMac ? (localTerminal.lan.sharing ? "sharing" : localTerminal.running ? "running" : "idle") : (localTerminal.running ? "connected" : "idle")
                fields["terminal_local"] = .object(["version": .number(1), "status": .string(state)])
            }
            // Reported last: the channels this account has joined, so Main AI can propose leaving one
            // or deleting a personal channel it created. Each still needs confirmation on this device.
            if ai["runtime"]["surface_context_version"].number >= 3, ai["runtime"]["channel_actions_version"].number >= 1,
               fields["actions", default: .null].items.contains(.string("app.idea_edit")) {
                fields["actions"] = .array(fields["actions", default: .null].items + NativeChannelCommand.intents.map(NodeJSON.string))
                fields["channels"] = .object(["version": .number(1), "items": .array(nativeChannels().map {
                    .object(["room": .string($0.room), "name": .string($0.name), "delete": .bool($0.delete)])
                })])
            }
            // After the channel actions: external conversations with people on other servers, so Main AI
            // can list them and propose starting one or blocking someone, each confirmed on this device.
            if ai["runtime"]["external_conversations_version"].number >= 1, federation != nil,
               fields["actions", default: .null].items.suffix(NativeChannelCommand.intents.count).map(\.text) == NativeChannelCommand.intents {
                fields["actions"] = .array(fields["actions", default: .null].items + NativeExternalCommand.intents.map(NodeJSON.string))
                fields["external"] = .object(["version": .number(1), "items": .array(nativeExternalConversations().map {
                    .object(["room": .string($0.room), "name": .string($0.name), "peer": .string($0.peer)])
                })])
            }
            let allowed = ["status", "target", "action", "setting", "value"]
            if case .object(let receipt) = nativeLastReceipt {
                fields["last_receipt"] = .object(receipt.filter { allowed.contains($0.key) })
            } else { fields["last_receipt"] = .null }
            snapshot = .object(fields)
        }
        return snapshot
    }

    /// Recheck account lifetime and conversation scope at execution, not just rendering.
    func runNativeAction(intent: String, params: [String: NodeJSON], confirmed: Bool) async -> NodeJSON? {
        guard alive, confirmed, selectedRoom == nil, !busy, !controlBusy, !nativeActionBusy, !restoringCachedAI,
              Date().timeIntervalSince(nativeActionIssuedAt) < 600,
              params["context"]?.text == nativeActionContext, nativeActionThread == ai["thread"].text,
              !nativeActionThread.isEmpty else {
            controlError = "Action is stale, busy or not authorized in this conversation."; return nil
        }
        nativeActionBusy = true
        defer { nativeActionBusy = false }
        let expectedThread = nativeActionThread
        let sharedReceipt = nativeReceiptBody(intent: intent, context: nativeActionContext)
        var p = params; p.removeValue(forKey: "context")
        controlError = nil
        do {
            let result: NodeJSON
            switch intent {
            case "app.feature_update", "app.feature_manage":
                guard ai["goal_automation"]["feature_cards_version"].number >= 1 else { throw NativeAppCapabilities.Failure.invalid }
                let command = try NativeFeatureCommand(p)
                let before = try await api.ai(["action": .string("feature_card_state"), "revision": ai["revision"], "feature": .string(command.feature)])
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread, params["context"]?.text == nativeActionContext,
                      before["feature_state"]["token"].text == command.token else { throw NativeAppCapabilities.Failure.stale }
                nativeActionContext = UUID().uuidString
                let saved: NodeJSON
                do {
                    var body: [String: NodeJSON] = ["action": .string("feature_card_apply"), "revision": ai["revision"], "token": .string(command.token), "command": command.command, "consent": .bool(true)]
                    if command.operation == "routine_save", ai["privacy_pairing"]["required"].flag {
                        body["device_proof"] = try routineGrantProof(try RoutineGrant(command.command["routine"]))
                    }
                    saved = try await api.ai(body)
                } catch { await refreshAI(); throw error }
                try check()
                let receipt = saved["feature_receipt"]
                guard receipt["status"].text == "saved", receipt["operation"].text == command.operation,
                      receipt["before_token"].text == command.token,
                      receipt["after_token"] == saved["feature_state"]["token"],
                      saved["feature_state"]["feature"].text == command.feature else { throw NativeAppCapabilities.Failure.verificationFailed }
                let readback = try await api.ai(["action": .string("feature_card_state"), "revision": ai["revision"], "feature": .string(command.feature)])
                try check()
                guard readback["feature_state"] == saved["feature_state"], selectedRoom == nil, ai["thread"].text == expectedThread else { throw NativeAppCapabilities.Failure.verificationFailed }
                await refreshAI()
                result = .object(["status": .string("verified"), "summary": .string("Saved and verified."), "action": .string(command.operation)])
            case "app.open":
                guard Set(p.keys) == ["target"], let target = p["target"]?.text,
                      let feature = NativeCapabilityRegistry.feature(target), feature.state != "unavailable",
                      nativePresentation == nil else { throw NativeAppCapabilities.Failure.invalid }
                let request = NativeAppPresentation(id: UUID(), target: target, context: nativeActionContext)
                nativePresentation = request
                // The UI acknowledges presentation; queuing it is not completion.
                return .object(["status": .string("awaiting_presentation"), "summary": .string("Opening the requested screen; no data has been changed.")])
            case "app.set_preference":
                result = try NativeCapabilityRegistry.applyPreference(p, confirmed: true)
            case "app.ai_update":
                guard Set(p.keys) == ["fields"], case .object(let fields) = p["fields"],
                      NativeCapabilityRegistry.validAIFields(fields),
                      !fields.keys.contains("revision"), !nativeActionAIRevision.isEmpty, nativeActionAIRevision == ai["revision"].text else { throw NativeAppCapabilities.Failure.invalid }
                nativeActionContext = UUID().uuidString
                guard await saveAIPreference(fields, revision: nativeActionAIRevision) else {
                    controlError = preferenceNotice; return nil
                }
                result = .object(["status": .string("verified"), "summary": .string("AI preference saved and verified."), "action": fields["action"]!])
            case "app.account_name":
                guard Set(p.keys) == ["name"], case .string(let name) = p["name"],
                      profileLoaded, nativeExpectedProfileName == profileName, !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      name.count <= 64 else { throw NativeAppCapabilities.Failure.invalid }
                nativeActionContext = UUID().uuidString
                await saveProfile(name.trimmingCharacters(in: .whitespacesAndNewlines))
                guard error == nil, profileName == name.trimmingCharacters(in: .whitespacesAndNewlines) else { controlError = error ?? "Account update is unconfirmed."; return nil }
                result = .object(["status": .string("verified"), "summary": .string("Account nickname saved and verified.")])
            case "app.goal_update":
                guard ai["runtime"]["surface_context_version"].number >= 3 else { throw NativeAppCapabilities.Failure.invalid }
                let command = try NativeGoalCommand(params: p)
                await refreshIdeas()
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread, params["context"]?.text == nativeActionContext,
                      ideasError == nil, let idea = ideas.first(where: { $0.id == command.id }),
                      idea.revision == command.revision else { throw NativeAppCapabilities.Failure.stale }
                // Consume before the write. A timeout must never leave a replayable card.
                nativeActionContext = UUID().uuidString
                if let status = command.status {
                    try await setGoalState(idea, status: status)
                } else if let step = idea.goal?.steps.first(where: { $0.id == command.stepID }) {
                    try await confirmManualGoalStep(idea, step: step)
                } else { throw NativeAppCapabilities.Failure.invalid }
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread,
                      ideasError == nil, let current = ideas.first(where: { $0.id == command.id }),
                      command.matches(current) else { throw NativeAppCapabilities.Failure.verificationFailed }
                result = .object(["status": .string("verified"), "summary": .string("Goal change saved and verified.")])
            case "app.idea_edit", "app.idea_delete":
                let command = try NativeIdeaCommand(intent: intent, params: p)
                await refreshIdeas()
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread,
                      params["context"]?.text == nativeActionContext, ideasError == nil,
                      nativeIdeaActions.contains(intent),
                      let idea = ideas.first(where: { $0.id == command.id }),
                      idea.goal == nil, idea.revision == command.revision else { throw NativeAppCapabilities.Failure.stale }
                nativeActionContext = UUID().uuidString
                guard await changeIdea(idea, text: command.text, delete: command.delete) else {
                    throw NativeAppCapabilities.Failure.verificationFailed
                }
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread else { throw NativeAppCapabilities.Failure.stale }
                result = .object(["status": .string("verified"), "summary": .string(command.delete ? "Idea deleted and verified." : "Idea text saved and verified.")])
            case "app.channel_leave", "app.channel_delete":
                guard ai["runtime"]["channel_actions_version"].number >= 1 else { throw NativeAppCapabilities.Failure.invalid }
                let command = try NativeChannelCommand(intent: intent, params: p)
                await sync(force: true)
                try check()
                // The channel must still be joined, keep the name Main AI saw and, for deletion,
                // still be a personal channel this account created.
                guard selectedRoom == nil, ai["thread"].text == expectedThread, params["context"]?.text == nativeActionContext,
                      !socialBusy, let current = nativeChannels().first(where: { $0.room == command.room }),
                      current.name == command.name, !command.delete || current.delete else { throw NativeAppCapabilities.Failure.stale }
                // Consume before the write. A lost response must never leave a replayable card.
                nativeActionContext = UUID().uuidString
                let done = command.delete ? await deleteChannel(command.room) : await leaveChannel(command.room)
                try check()
                guard done, rooms[command.room] == nil else { throw NativeAppCapabilities.Failure.verificationFailed }
                guard selectedRoom == nil, ai["thread"].text == expectedThread else { throw NativeAppCapabilities.Failure.stale }
                result = .object(["status": .string("verified"), "summary": .string(command.delete ? "Channel deleted and verified." : "Left the channel and verified.")])
            case "app.external_start":
                guard federation != nil else { throw NativeAppCapabilities.Failure.invalid }
                let command = try NativeExternalCommand(intent: intent, params: p)
                await sync(force: true)
                try check()
                guard selectedRoom == nil, ai["thread"].text == expectedThread, params["context"]?.text == nativeActionContext,
                      !socialBusy, let user = command.user, HomeFederation.externalUser(user, me: userID) == user
                else { throw NativeAppCapabilities.Failure.stale }
                // Consume before the write. A lost response must never leave a replayable card.
                nativeActionContext = UUID().uuidString
                let opened = await startExternal(user)
                try check()
                guard let id = opened, let room = rooms[id], room.external,
                      ["invite", "join"].contains(room.content("m.room.member", key: user)["membership"].text)
                else { throw NativeAppCapabilities.Failure.verificationFailed }
                result = .object(["status": .string("verified"), "summary": .string("External conversation started and the invitation verified.")])
            case "app.external_block":
                guard federation != nil else { throw NativeAppCapabilities.Failure.invalid }
                let command = try NativeExternalCommand(intent: intent, params: p)
                await sync(force: true)
                try check()
                // Still joined, same name and same person as Main AI saw.
                guard selectedRoom == nil, ai["thread"].text == expectedThread, params["context"]?.text == nativeActionContext,
                      !socialBusy, let current = nativeExternalConversations().first(where: { $0.room == command.room }),
                      current.name == command.name, current.peer == command.peer else { throw NativeAppCapabilities.Failure.stale }
                nativeActionContext = UUID().uuidString
                let done = await blockExternal(current.room)
                try check()
                guard done, rooms[current.room] == nil else { throw NativeAppCapabilities.Failure.verificationFailed }
                guard selectedRoom == nil, ai["thread"].text == expectedThread else { throw NativeAppCapabilities.Failure.stale }
                result = .object(["status": .string("verified"), "summary": .string("Blocked, left the conversation and verified.")])
            case "app.idea_add":
                guard Set(p.keys) == ["text"], case .string(let text) = p["text"], !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      text.count <= 4000 else { throw NativeAppCapabilities.Failure.invalid }
                let before = Set(ideas.map(\.id)); error = nil; nativeActionContext = UUID().uuidString; addIdea(text)
                guard error == nil, ideas.contains(where: { !before.contains($0.id) && $0.text == text.trimmingCharacters(in: .whitespacesAndNewlines) }) else {
                    controlError = error ?? "Idea save is unconfirmed."; return nil
                }
                result = .object(["status": .string("verified"), "summary": .string("Idea saved on this device.")])
            default: throw NativeAppCapabilities.Failure.invalid
            }
            nativeActionContext = UUID().uuidString // No second action from an obsolete confirmation.
            nativeLastReceipt = result
            queueNativeReceipt(sharedReceipt, status: "verified")
            await flushNativeReceipts()
            await loadUISurface()
            return result
        } catch {
            controlError = "Unsupported or changed action. Review the current app state before trying again."
            return nil
        }
    }

    func acknowledgeNativePresentation(_ request: NativeAppPresentation) {
        guard alive, nativePresentation == request, request.context == nativeActionContext,
              selectedRoom == nil, nativeActionThread == ai["thread"].text else {
            if nativePresentation == request { nativePresentation = nil }; return
        }
        nativeLastReceipt = .object(["status": .string("opened"), "target": .string(request.target), "context": .string(request.context),
            "summary": .string("Opened " + request.target + ". Any remaining operation or system permission is still pending.")])
        queueNativeReceipt(nativeReceiptBody(intent: "app.open", context: request.context), status: "opened")
        nativePresentation = nil; nativeActionContext = UUID().uuidString
        Task { await flushNativeReceipts() }
    }
}


extension HomeModel {
    func nativeReceiptBody(intent: String, context: String) -> NodeJSON? {
        guard let turn = turns.first(where: {
            guard let proposal = HarnessActionProposal.extract(from: $0["reply"].text).action else { return false }
            return proposal.intent == intent && proposal.params["context"]?.text == context
        }) else { return nil }
        return .object(["action": .string("native_action_receipt"), "thread": ai["thread"], "turn": turn["id"],
                        "context": .string(context), "intent": .string(intent), "consent": .bool(true),
                        "platform": NativeCapabilityRegistry.snapshot(context: context)["platform"]])
    }
    func queueNativeReceipt(_ body: NodeJSON?, status: String) {
        guard case .object(var fields) = body, let turn = fields["turn"]?.text, !turn.isEmpty else { return }
        fields["status"] = .string(status)
        nativeReceiptOutbox[turn] = .object(fields)
        do { try store.save(nativeReceiptOutbox, account: scope + "|native-receipts") }
        catch { controlError = "Operation completed locally; receipt could not be saved for sync." }
    }
    func flushNativeReceipts() async {
        guard alive, !syncingNativeReceipts, !nativeReceiptOutbox.isEmpty else { return }
        syncingNativeReceipts = true
        defer { syncingNativeReceipts = false }
        for (turn, body) in nativeReceiptOutbox {
            guard alive else { return }
            guard case .object(let fields) = body else { dropNativeReceipt(turn); continue }
            do {
                let response = try await api.ai(fields); try check()
                // A mismatched record is left for a later sync but must not block the rest.
                guard response["receipt"]["status"] == body["status"], response["receipt"]["intent"] == body["intent"] else { continue }
                dropNativeReceipt(turn)
            } catch let failure as NodeFailure where failure.definitive && failure.status != 401 && failure.status != 429 {
                // The server refused this receipt (e.g. its thread is gone); it can never succeed.
                dropNativeReceipt(turn)
            } catch { return } // Transient: retry only the idempotent receipt sync later, never the operation.
        }
    }
    private func dropNativeReceipt(_ turn: String) {
        nativeReceiptOutbox.removeValue(forKey: turn)
        try? store.save(nativeReceiptOutbox, account: scope + "|native-receipts")
    }
    func dismissNativeAction(_ action: HarnessActionProposal) async {
        guard alive, selectedRoom == nil, action.params["context"]?.text == nativeActionContext else { return }
        queueNativeReceipt(nativeReceiptBody(intent: action.intent, context: nativeActionContext), status: "dismissed")
        nativeActionContext = UUID().uuidString
        await flushNativeReceipts()
    }
}

// MARK: - Leaving and deleting channels

extension HomeRoom {
    /// A channel this account has joined and may leave. Direct chats and workspaces are not channels.
    func canLeaveChannel(me: String) -> Bool {
        visible && !direct && !invited && content("m.room.member", key: me)["membership"].text == "join"
    }
    /// Only the creator of a personal channel, holding the power to remove members, can delete it.
    /// Workspace channels belong to their workspace and are managed there.
    func canDeleteChannel(me: String) -> Bool {
        guard canLeaveChannel(me: me), canManagePersonal(me: me) else { return false }
        let powers = content("m.room.power_levels")
        let own = powers["users"][me] == .null ? powers["users_default"].number : powers["users"][me].number
        return own >= (powers["kick"] == .null ? 50 : powers["kick"].number)
    }
}

extension HomeModel {
    nonisolated static let nativeChannelLimit = 100
    /// Room ids the server accepts in a native channel report.
    nonisolated static func isNativeChannelID(_ id: String) -> Bool {
        id.range(of: "^![^\\s/?#\\\\]{1,254}$", options: .regularExpression) != nil
    }
    /// Channels this account has joined, as reported to Main AI: the exact room id, the name the
    /// list shows (at most 80 characters) and whether it is a personal channel this account
    /// created and may delete. Workspace channels can only be left.
    func nativeChannels() -> [(room: String, name: String, delete: Bool)] {
        rooms.values.compactMap { room -> (room: String, name: String, delete: Bool)? in
            // External conversations are reported on their own list, with their own actions.
            guard room.canLeaveChannel(me: userID), !room.external, Self.isNativeChannelID(room.id) else { return nil }
            let title = room.title(me: userID).trimmingCharacters(in: .whitespacesAndNewlines)
            let name = String(String.UnicodeScalarView(title.unicodeScalars.prefix(80))).trimmingCharacters(in: .whitespacesAndNewlines)
            guard !name.isEmpty else { return nil }
            return (room.id, name, room.canDeleteChannel(me: userID))
        }
        .sorted { ($0.name, $0.room) < ($1.name, $1.room) }
        .prefix(Self.nativeChannelLimit).map { $0 }
    }

    /// Leave a channel and forget it, so it disappears from every list on this account.
    func leaveChannel(_ id: String) async -> Bool {
        guard !socialBusy, let room = rooms[id], room.canLeaveChannel(me: userID) else { return false }
        socialBusy = true; roomError = nil; defer { socialBusy = false }
        do {
            try await leaveAndForget(id)
            return await confirmGone(id)
        } catch { roomError = describe(error); await sync(force: true); return false }
    }

    /// Delete a personal channel created by this account: remove every other member and pending
    /// invitation, then leave and forget it. Members are re-read from the server first so nobody
    /// stays behind in a room that no longer appears anywhere.
    func deleteChannel(_ id: String) async -> Bool {
        guard !socialBusy, let room = rooms[id], room.canDeleteChannel(me: userID) else { return false }
        socialBusy = true; roomError = nil; defer { socialBusy = false }
        let base = "/_matrix/client/v3/rooms/" + HomeAPI.component(id)
        do {
            let members = try await api.request(base + "/members"); try check()
            let others = members["chunk"].items.filter {
                $0["type"].text == "m.room.member" && $0["state_key"].text != userID
                    && ["join", "invite"].contains($0["content"]["membership"].text)
            }.map { $0["state_key"].text }.filter { $0.hasPrefix("@") }
            for member in Set(others).sorted() {
                _ = try await api.request(base + "/kick", method: "POST",
                    body: .object(["user_id": .string(member), "reason": .string("Channel deleted by its creator")]))
                try check()
            }
            try await leaveAndForget(id)
            return await confirmGone(id)
        } catch { roomError = describe(error); await sync(force: true); return false }
    }

    private func leaveAndForget(_ id: String) async throws {
        let base = "/_matrix/client/v3/rooms/" + HomeAPI.component(id)
        _ = try await api.request(base + "/leave", method: "POST", body: .object([:])); try check()
        _ = try await api.request(base + "/forget", method: "POST", body: .object([:])); try check()
    }

    /// The result counts only once sync no longer lists the room as joined.
    private func confirmGone(_ id: String) async -> Bool {
        await sync(force: true)
        guard rooms[id] == nil else { roomError = "Result unconfirmed. Refresh before trying again."; return false }
        if selectedRoom == id { selectedRoom = nil }
        error = nil
        return true
    }
}
