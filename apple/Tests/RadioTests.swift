// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
import UIKit
@testable import GuDuu

private final class RadioFixture: @unchecked Sendable {
    let lock = NSLock()
    var savedFeed: [String: Data] = [:]
    var episode: Data?
    var uploads = 0
    var writes = 0
    var loseWriteResponse = false
    var loseUploadResponse = false
    var paths: [String] = []
    var cloudJob: Data?
    var cloudAudio = Data([7,8,9])
    var schedulesFail = false
    var healthFail = false
    /// Answer to a schedule write. 503 leaves the result unknown.
    var scheduleWrite: (Int, String) = (200, "{}")
    func reset(lose: Bool = false) { lock.lock(); defer { lock.unlock() }; savedFeed = [:]; episode = nil; cloudJob = nil; uploads = 0; writes = 0; paths = []; loseWriteResponse = lose; loseUploadResponse = false; schedulesFail = false; healthFail = false; scheduleWrite = (200, "{}") }
    func response(_ request: URLRequest) -> (Int, Data, Bool) {
        lock.lock(); defer { lock.unlock() }
        let path = request.url!.path; paths.append(path)
        guard request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture" else { return (401, Data("{}".utf8), false) }
        if path == "/_matrix/client/v3/sync" {
            let events = savedFeed.map { key, value in "{\"type\":\"" + key + "\",\"content\":" + String(data:value,encoding:.utf8)! + "}" }.joined(separator: ",")
            return (200, Data(("{\"account_data\":{\"events\":[" + events + "]}}").utf8), false)
        }
        if path.hasPrefix("/_matrix/client/v3/user/@radio:test/account_data/" + FeedBookmark.prefix) || path.hasSuffix("/account_data/co.guduu.feed.preferences.v1") || path.hasPrefix("/_matrix/client/v3/user/@radio:test/account_data/co.guduu.feed.learning.") {
            let key = String(path.split(separator: "/").last!)
            if request.httpMethod == "PUT" {
                writes += 1
                var data = request.httpBody ?? Data()
                if let stream = request.httpBodyStream {
                    stream.open(); defer { stream.close() }; var buffer = [UInt8](repeating:0,count:4096)
                    while stream.hasBytesAvailable { let n=stream.read(&buffer,maxLength:buffer.count); if n<=0 { break }; data.append(contentsOf:buffer.prefix(n)) }
                }
                savedFeed[key] = data
                return (200, Data("{}".utf8), loseWriteResponse)
            }
            return (savedFeed[key] == nil ? 404 : 200, savedFeed[key] ?? Data("{}".utf8), false)
        }
        if path.hasPrefix("/radio/v1/schedules"), request.httpMethod == "POST" { writes += 1; return (scheduleWrite.0, Data(scheduleWrite.1.utf8), false) }
        if path == "/radio/v1/schedules" { return (schedulesFail ? 503 : 200, Data(#"{"schedules":[],"runs":[]}"#.utf8), false) }
        if path == "/radio/v1/health" { return (healthFail ? 503 : 200, Data(#"{"connected":true,"scope":"cloud"}"#.utf8), false) }
        if path == "/radio/v1/jobs" || path == "/radio/v1/library" {
            let name = path.hasSuffix("library") ? "episodes" : "jobs"
            let body = "{\"" + name + "\":[" + (cloudJob.flatMap { String(data:$0,encoding:.utf8) } ?? "") + "]}"
            return (200, Data(body.utf8), false)
        }
        if path.hasPrefix("/radio/v1/jobs/") {
            return (cloudJob == nil ? 404 : 200, path.hasSuffix("/audio") ? cloudAudio : (cloudJob ?? Data("{}".utf8)), false)
        }
        if path == "/_matrix/media/v3/upload" { uploads += 1; return (200, Data(#"{"content_uri":"mxc://test/radio"}"#.utf8), loseUploadResponse) }
        guard path == "/_matrix/client/v3/user/@radio:test/account_data/co.guduu.radio.latest.v1" else { return (403, Data("{}".utf8), false) }
        if request.httpMethod == "PUT" {
            writes += 1
            var data = request.httpBody ?? Data()
            if let stream = request.httpBodyStream {
                stream.open(); defer { stream.close() }; var buffer = [UInt8](repeating: 0, count: 4096)
                while stream.hasBytesAvailable { let n = stream.read(&buffer, maxLength: buffer.count); if n <= 0 { break }; data.append(contentsOf: buffer.prefix(n)) }
            }
            episode = data
            return (200, Data("{}".utf8), loseWriteResponse)
        }
        return (episode == nil ? 404 : 200, episode ?? Data("{}".utf8), false)
    }
}
private let radioFixture = RadioFixture()
private final class RadioProtocol: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body, lose) = radioFixture.response(request)
        if lose { client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body); client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
private final class FeedReadStartRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var expectation: XCTestExpectation?
    private var remaining = 0
    func set(_ value: XCTestExpectation?) {
        lock.lock(); defer { lock.unlock() }
        expectation = value; remaining = value?.expectedFulfillmentCount ?? 0
    }
    func get() -> XCTestExpectation? {
        lock.lock(); defer { lock.unlock() }; return expectation
    }
    func record() {
        lock.lock(); defer { lock.unlock() }
        guard remaining > 0 else { return }
        remaining -= 1
        expectation?.fulfill()
    }
}
private final class SuspendedFeedReadProtocol: URLProtocol, @unchecked Sendable {
    private static let recorder = FeedReadStartRecorder()
    static var started: XCTestExpectation? {
        get { recorder.get() }
        set { recorder.set(newValue) }
    }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() { Self.recorder.record() } // Hold the network response until task cancellation.
    override func stopLoading() {}
}
@MainActor final class RadioTests: XCTestCase {
    func testPublicXCacheExpiresWithoutAProviderRequest() {
        let item: NodeJSON = .object(["source_id": .string("x-public"), "title": .string("Public update"), "expires_at": .number(2000)])
        XCTAssertTrue(HomeModel.feedMatches(item, keywords: [], sources: ["x-public"], now: 1999))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: [], sources: ["x-public"], now: 2000))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: [], sources: [], now: 1999))
        XCTAssertFalse(HomeModel.feedMatches(.object(["source_id": .string("x-public")]), keywords: [], sources: ["x-public"], now: 1999))
    }

    func testSemanticRankingHonorsTimelineAndDateBands() {
        func item(_ id: String, _ date: Double) -> NodeJSON { .object(["id":.string(id),"url":.string("https://example.com/"+id),"source_id":.string("bbc-world"),"kind":.string("news"),"published":.number(date)]) }
        let a = item("new", 200010), b = item("relevant", 200000), old = item("old", 100000)
        let scores = ["https://example.com/relevant":4.0, "https://example.com/old":4.0]
        XCTAssertEqual(HomeModel.orderFeed([old,b,a],mode:"latest",interests:["topic"],semantic:scores).map { $0["id"].text }, ["new","relevant","old"])
        XCTAssertEqual(HomeModel.orderFeed([old,b,a],mode:"recommended",interests:["topic"],semantic:scores).map { $0["id"].text }, ["relevant","new","old"])
    }
    func testSemanticRankerEmptyInterestsNeverPromotesContent() async {
        let scores = await FeedSemanticRanker().scores(items:[.object(["title":.string("A story"),"url":.string("https://example.com")])],interests:[])
        XCTAssertTrue(scores.isEmpty)
    }
    func testIndependentPageReadsStartWhileOtherEndpointsAreStalled() async throws {
        for feed in [false, true] {
            let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@radio:test", deviceID: UUID().uuidString, accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
            let api = HomeAPI(protocolClasses: [SuspendedFeedReadProtocol.self], credentials: { session }, stillCurrent: { _ in true })
            let model = HomeModel(userID: session.userID, deviceID: session.deviceID, api: api, store: CredentialStore(service: "co.guduu.parallel-tests." + UUID().uuidString))
            let started = expectation(description: feed ? "All Feed sections start independently" : "Profile, conversation and rooms start independently")
            started.expectedFulfillmentCount = feed ? 6 : 3
            SuspendedFeedReadProtocol.started = started
            let task = Task { if feed { await model.refreshFeedPage() } else { await model.refreshInitialContent() } }
            await fulfillment(of: [started], timeout: 3)
            SuspendedFeedReadProtocol.started = nil
            task.cancel(); await task.value
            XCTAssertFalse(model.feedBusy)
            XCTAssertFalse(model.feedPreferencesBusy)
            model.shutdown()
        }
    }
    func testCancellingPendingPreferenceReadsReleasesBusyWithoutErrors() async throws {
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@radio:test", deviceID: UUID().uuidString, accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [SuspendedFeedReadProtocol.self], credentials: { session }, stillCurrent: { _ in true })
        let client = HomeModel(userID: session.userID, deviceID: session.deviceID, api: api, store: CredentialStore(service: "co.guduu.cancel-tests." + UUID().uuidString))
        defer { client.shutdown(); SuspendedFeedReadProtocol.started = nil }
        for preferences in [true, false] {
            let started = expectation(description: "Read began")
            SuspendedFeedReadProtocol.started = started
            let task = Task { if preferences { await client.refreshFeedPreferences() } else { await client.refreshFeedLearning() } }
            await fulfillment(of: [started], timeout: 2)
            XCTAssertTrue(preferences ? client.feedPreferencesBusy : client.feedLearningSyncBusy)
            task.cancel()
            await task.value
            XCTAssertFalse(client.feedPreferencesBusy)
            XCTAssertFalse(client.feedLearningSyncBusy)
            XCTAssertNil(client.feedPreferencesError)
            XCTAssertNil(client.feedLearningSyncError)
        }
    }
    func testSharedMainAIProfileInfluencesRankingWithoutFiltering() {
        func tag(_ name: String, _ enabled: Bool, _ feed: Bool) -> NodeJSON {
            .object(["name":.string(name),"enabled":.bool(enabled),"feed":.bool(feed)])
        }
        let snapshot: NodeJSON = .object(["personalization":.object([
            "personal":.array([tag("AI",true,true),tag("Music",true,false),tag("Film",false,true)]),
            "work":.array([tag("AI",true,true),tag("Design",true,true)])])])
        let topics = HomeModel.feedProfileTopics(snapshot)
        XCTAssertEqual(topics,["AI","Design"])
        let a: NodeJSON = .object(["id":.string("a"),"url":.string("https://example.com/a"),"title":.string("AI research"),"source_id":.string("a"),"published":.number(100)])
        let b: NodeJSON = .object(["id":.string("b"),"url":.string("https://example.com/b"),"title":.string("Music"),"source_id":.string("b"),"published":.number(200)])
        XCTAssertEqual(HomeModel.orderFeed([b,a],mode:"recommended",interests:topics),[a,b])
        XCTAssertEqual(HomeModel.orderFeed([b,a],mode:"latest",interests:topics),[b,a])
        XCTAssertEqual(HomeModel.orderFeed([b,a],mode:"recommended",interests:[]),[b,a])
        XCTAssertTrue(HomeModel.suggestFeedInterests(from:["我不喜\u{6b22}金融", "金融不感\u{5174}趣"]).isEmpty)
    }
    func testCrossDeviceFeedbackMergePreservesSeparateActionsAndReset() {
        let item: NodeJSON = .object(["url":.string("https://example.com/a"),"title":.string("AI"),"source":.string("source")])
        var first = FeedLearning(), second = FeedLearning()
        first.record(item,action:"save",now:100)
        second.record(item,action:"read",now:200)
        let merged = FeedLearning.merged([first,second],enabled:true,reset:0,now:300)
        XCTAssertTrue(merged.entries.values.first!.saved)
        XCTAssertTrue(merged.entries.values.first!.read)
        second.record(item,action:"unsave",now:250)
        XCTAssertFalse(FeedLearning.merged([first,second],enabled:true,reset:0,now:300).entries.values.first!.saved)
        XCTAssertTrue(FeedLearning.merged([first,second],enabled:true,reset:300,now:400).entries.isEmpty)
        second.record(item,action:"hide",now:350)
        let afterClear = FeedLearning.merged([first,second],enabled:true,reset:300,now:400)
        XCTAssertFalse(afterClear.entries.values.first!.read)
        XCTAssertFalse(afterClear.entries.values.first!.saved)
        XCTAssertTrue(afterClear.hidden(item,now:400))
    }
    func testFeedbackSyncAcrossDevicesAndLostResponseDoesNotReplay() async throws {
        radioFixture.reset(lose:true)
        let first = model(), second = model()
        await first.refreshFeedPreferences()
        let item: NodeJSON = .object(["url":.string("https://example.com/sync"),"title":.string("AI"),"source":.string("source")])
        first.learnFeed(item,action:"hide")
        for _ in 0..<100 {
            await Task.yield()
            if radioFixture.writes > 0 && !first.feedLearningSyncBusy { break }
            try await Task.sleep(for:.milliseconds(10))
        }
        XCTAssertEqual(radioFixture.writes,1)
        XCTAssertNil(first.feedLearningSyncError)
        await second.refreshFeedPreferences()
        XCTAssertTrue(second.effectiveFeedLearning.hidden(item))
        await second.updateFeedLearningControl(enabled:false,clear:false)
        await first.refreshFeedPreferences()
        XCTAssertFalse(first.feedLearning.enabled)
        await second.updateFeedLearningControl(enabled:true,clear:true)
        await first.refreshFeedPreferences()
        XCTAssertTrue(first.feedLearning.enabled)
        XCTAssertFalse(first.effectiveFeedLearning.hidden(item))
        XCTAssertEqual(radioFixture.writes,3, "Lost responses must reconcile without replay")
    }

    func testMacConnectionImportDropsStorageAndRejectsUnrelatedCookies() throws {
        let valid = Data(#"{"cookies":[{"name":"SID","value":"synthetic","domain":".google.com"}],"origins":[{"private":"discard"}]}"#.utf8)
        let result = try RadioMacConnection.session(valid)
        XCTAssertTrue(result["origins"].items.isEmpty)
        XCTAssertEqual(result["cookies"].items.count, 1)
        XCTAssertThrowsError(try RadioMacConnection.session(Data(#"{"cookies":[{"name":"SID","value":"synthetic","domain":"evil.example"}]}"#.utf8)))
        XCTAssertThrowsError(try RadioMacConnection.session(Data(#"{"cookies":[]}"#.utf8)))
        XCTAssertThrowsError(try RadioMacConnection.session(Data(repeating: 65, count: 131073)))
    }

    func testVideoReferencesRejectForeignHostsAndNormalize() {
        XCTAssertEqual(FeedVideoReference.parse("https://youtu.be/abcdefghijk?t=20")?.canonical, "https://www.youtube.com/watch?v=abcdefghijk")
        XCTAssertNotNil(FeedVideoReference.parse("https://www.bilibili.com/video/BV1xx411c7mD"))
        for url in ["https://youtube.com.evil.test/watch?v=abcdefghijk", "http://youtu.be/abcdefghijk", "https://user@youtu.be/abcdefghijk", "https://youtu.be/invalid", "https://www.bilibili.com/"] { XCTAssertNil(FeedVideoReference.parse(url)) }
    }
    func testLanguagesAndCustomVideosPersistAcrossClients() async {
        radioFixture.reset()
        let first = model(); await first.refreshFeedPreferences()
        let video = FeedCustomVideo.item(url: "https://youtu.be/abcdefghijk", title: "AI research", summary: "A video", language: "en")!
        let saved = await first.saveFeedPreferences(keywords: [], sources: ["bbc-tech"], languages: ["zh-Hant", "en", "ja", "ko"], customVideos: [video])
        XCTAssertTrue(saved)
        let second = model(); await second.refreshFeedPreferences()
        XCTAssertEqual(second.feedCustomVideos, [video])
        XCTAssertEqual(second.feedLanguages, ["zh-Hant", "en", "ja", "ko"])
        XCTAssertTrue(FeedContentLanguage.matches(video, selected: second.feedLanguages))
        XCTAssertFalse(FeedContentLanguage.matches(.object(["language": .string("zh-Hans")]), selected: second.feedLanguages))
        XCTAssertFalse(FeedContentLanguage.matches(.object(["title": .string("AI")]), selected: second.feedLanguages))
        XCTAssertEqual(second.preferredFeedItems, [video])
    }
    func testSharedConnectorRequiresFeedCapabilityAndReader() {
        let connected: NodeJSON = .object(["status": .string("connected"), "supported": .bool(true)])
        XCTAssertFalse(SharedConnectorAccess(service: connected).feedReadable)
        var data = connected.dictionary
        data["feed_reader_ready"] = .bool(true); data["capabilities"] = .array([.string("feed.read")])
        XCTAssertTrue(SharedConnectorAccess(service: .object(data)).feedReadable)
        data["status"] = .string("reauth")
        XCTAssertFalse(SharedConnectorAccess(service: .object(data)).feedReadable)
    }
    func testConnectorRefreshClearsUnverifiedCachedAuthorization() async {
        radioFixture.reset()
        let client = model()
        client.connectorsCatalog = .object(["categories": .array([.object(["services": .array([.object(["status": .string("connected")])])])])])
        await client.loadConnectorsCatalog()
        XCTAssertEqual(client.connectorsCatalog, .null)
        XCTAssertNotNil(client.connectorsError)
        XCTAssertFalse(client.connectorsLoaded)
    }
    func testFeedImagesRejectUnsafeURLsAndKeepFourUniqueImages() {
        let urls = ["https://127.0.0.1/a", "https://[::1]/a", "http://images.example.com/a", "https://a.local/a", "https://user@images.example.com/a"] + (0..<8).map { "https://images.example.com/\($0).jpg" }
        let item: NodeJSON = .object(["images": .array((urls + [urls.last!]).map { .object(["url": .string($0), "alt": .string("Photo")]) })])
        let images = FeedStoryImage.parse(item)
        XCTAssertEqual(images.count, 4)
        XCTAssertEqual(images.first?.url.absoluteString, "https://images.example.com/0.jpg")
        XCTAssertEqual(images.first?.alt, "Photo")
        XCTAssertTrue(FeedStoryImage.parse(.null).isEmpty)
    }

    @MainActor
    func testYouTubeAppLaunchFallsBackOnlyWhenAppCannotOpen() async {
        let video = FeedVideoReference.parse("https://youtu.be/1TVq4MMySik")!
        var attempts: [URL] = [], web: [URL] = []
        await FeedYouTubeLauncher.open(video, attemptApp: { attempts.append($0); return true }, openWeb: { web.append($0) })
        XCTAssertEqual(attempts.map(\.absoluteString), [video.canonical])
        XCTAssertTrue(web.isEmpty)
        await FeedYouTubeLauncher.open(video, attemptApp: { attempts.append($0); return false }, openWeb: { web.append($0) })
        XCTAssertEqual(web.map(\.absoluteString), [video.canonical])
        await FeedYouTubeLauncher.open(FeedVideoReference(provider: "youtube", id: "invalid"), attemptApp: { attempts.append($0); return false }, openWeb: { web.append($0) })
        XCTAssertEqual(attempts.count, 2)
        XCTAssertEqual(web.count, 1)
    }

    func testVideoLoginNavigationUsesOnlyOfficialHTTPSHosts() {
        XCTAssertTrue(FeedVideoReference.isOfficialNavigation(URL(string: "https://accounts.google.com/ServiceLogin")!))
        XCTAssertTrue(FeedVideoReference.isOfficialNavigation(URL(string: "https://www.youtube.com/watch?v=abcdefghijk")!))
        for url in ["http://accounts.google.com", "https://accounts.google.com.evil.test", "https://user@accounts.google.com", "javascript:alert(1)", "https://accounts.google.com:444"] {
            XCTAssertFalse(FeedVideoReference.isOfficialNavigation(URL(string: url)!))
        }
        XCTAssertEqual(FeedVideoReference.playerOrigin, "https://co.guduu.mobile")
    }

    func testPersonalRankingLearnsAndLatestRemainsChronological() {
        let now = Date().timeIntervalSince1970
        let day = floor(now / 86400) * 86400
        func item(_ id: String, _ title: String, _ date: Double) -> NodeJSON {
            .object(["id":.string(id),"url":.string("https://example.com/" + id),"title":.string(title),"source":.string(id),"source_id":.string(id),"kind":.string("news"),"published":.number(date)])
        }
        let read = item("read", "AI software", day)
        let ai = item("ai", "AI research", day + 10)
        let music = item("music", "Music release", day + 20)
        let old = item("old", "AI update", day - 1)
        var learning = FeedLearning()
        learning.record(read, action: "save", now: now)
        XCTAssertGreaterThan(learning.score(ai, now: now), learning.score(music, now: now))
        XCTAssertEqual(HomeModel.orderFeed([music, old, ai], mode: "recommended", learning: learning).map { $0["id"].text }, ["ai", "music", "old"])
        XCTAssertEqual(HomeModel.orderFeed([music, old, ai], mode: "latest", learning: learning).map { $0["id"].text }, ["music", "ai", "old"])
        learning.enabled = false
        XCTAssertEqual(learning.score(ai, now: now), 0)
        learning.record(music, action: "read", now: now)
        XCTAssertEqual(learning.entries.count, 1)
    }
    func testFeedbackDeduplicatesDecaysAndCanBeCleared() throws {
        let item: NodeJSON = .object(["url":.string("https://example.com/item"),"title":.string("AI"),"source":.string("publisher")])
        let candidate: NodeJSON = .object(["url":.string("https://example.com/other"),"title":.string("AI"),"source":.string("publisher")])
        var learning = FeedLearning()
        learning.record(item, action: "read", now: 1000)
        let initial = learning.score(candidate, now: 1000)
        learning.record(item, action: "read", now: 2000)
        XCTAssertEqual(learning.entries.count, 1)
        XCTAssertEqual(learning.entries.values.first?.date, 1000)
        XCTAssertEqual(learning.score(candidate, now: 1000 + 14 * 86400), initial / 2, accuracy: 0.0001)
        learning.record(item, action: "hide", now: 2000)
        XCTAssertTrue(learning.hidden(item, now: 2000))
        XCTAssertLessThan(learning.score(candidate, now: 2000), 0)
        let restored = try JSONDecoder().decode(FeedLearning.self, from: JSONEncoder().encode(learning))
        XCTAssertTrue(restored.hidden(item, now: 2000))
        XCTAssertFalse(restored.hidden(item, now: 2000 + 91 * 86400))
        learning.entries = [:]
        XCTAssertFalse(learning.hidden(item, now: 2000))
        XCTAssertEqual(learning.score(candidate, now: 2000), 0)
    }

    func testFeedOrderingMixesRecentSourcesWithoutPromotingOldOrUndatedItems() {
        func item(_ id: String, _ source: String, _ kind: String, _ date: Double) -> NodeJSON {
            .object(["id":.string(id),"url":.string("https://example.com/" + id),"source_id":.string(source),"kind":.string(kind),"published":.number(date)])
        }
        let input = [item("v1","youtube","video",90010), item("v2","youtube","video",90009), item("v3","youtube","video",90008), item("n1","bbc","news",90007), item("s1","mastodon","social",90006), item("old","bbc","news",100), item("unknown","custom","video",0)]
        let mixed = HomeModel.orderFeed(input.reversed(),mode:"recommended").map { $0["id"].text }
        XCTAssertEqual(Array(mixed.prefix(3)), ["v1","v2","n1"])
        XCTAssertEqual(Array(mixed.suffix(2)), ["old","unknown"])
        XCTAssertEqual(HomeModel.orderFeed(input.reversed(),mode:"latest").map { $0["id"].text }, input.map { $0["id"].text })
        XCTAssertEqual(HomeModel.orderFeed(input + [input[0]],mode:"latest").count, input.count)
        XCTAssertEqual(HomeModel.orderFeed(Array(input.prefix(3)),mode:"recommended").count, 3)
    }
    func testFeedSortPreferencePersistsAndSurvivesOtherPreferenceEdits() async {
        radioFixture.reset()
        let first = model(); await first.refreshFeedPreferences()
        XCTAssertEqual(first.feedSortMode,"recommended")
        let saved = await first.saveFeedPreferences(keywords:[],sources:first.feedSourceIDs,sortMode:"latest")
        XCTAssertTrue(saved)
        let second = model(); await second.refreshFeedPreferences()
        XCTAssertEqual(second.feedSortMode,"latest")
        _ = await second.saveFeedPreferences(keywords:["AI"],sources:second.feedSourceIDs)
        await first.refreshFeedPreferences()
        XCTAssertEqual(first.feedSortMode,"latest")
        let invalid = await first.saveFeedPreferences(keywords:[],sources:first.feedSourceIDs,sortMode:"random")
        XCTAssertFalse(invalid)
    }
    private func model(current: Bool = true, device: String = UUID().uuidString) -> HomeModel {
        let session = AuthSession(clientID: "fixture", issuer: AuthConfiguration.production.issuer, userID: "@radio:test", deviceID: device, accessToken: "fixture", refreshToken: nil, expiresAt: Date().addingTimeInterval(3600))
        let api = HomeAPI(protocolClasses: [RadioProtocol.self], credentials: { session }, stillCurrent: { _ in current })
        let result = HomeModel(userID: session.userID, deviceID: device, api: api, store: CredentialStore(service: "co.guduu.radio-tests." + UUID().uuidString))
        addTeardownBlock { await result.awaitFeedLearningSync(); await MainActor.run { result.shutdown() } }
        return result
    }
    func testSemanticInterestReceiptRequiresConfirmedProfileAndRemovedSuggestion() {
        let body: [String: NodeJSON] = ["action":.string("interest_accept"), "id":.string("pending"), "name":.string("動畫角色一致性")]
        let empty: NodeJSON = .object(["feed_interest_discovery":.object(["supported":.bool(true), "suggestions":.array([])])])
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, empty))
        var confirmed = empty.dictionary
        confirmed["personalization"] = .object(["personal":.array([.object(["name":.string("動畫角色一致性"), "enabled":.bool(true), "feed":.bool(true)])])])
        XCTAssertTrue(HomeModel.preferenceReceiptMatches(body, .object(confirmed)))
        confirmed["feed_interest_discovery"] = .object(["supported":.bool(true), "suggestions":.array([.object(["id":.string("pending")])])])
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(body, .object(confirmed)))
        XCTAssertFalse(HomeModel.preferenceReceiptMatches(["action":.string("interest_preferences"), "enabled":.bool(false)], .null))
    }
    func testInterestSuggestionsRequireRepeatedTopicsAndExcludeSubstringMatches() {
        XCTAssertEqual(HomeModel.suggestFeedInterests(from: ["AI design", "email details"]), [])
        XCTAssertEqual(HomeModel.suggestFeedInterests(from: ["Discuss AI", "人工智能的進展"]), ["AI"])
        let client = model(); client.ai = .object(["turns": .array([.object(["text":.string("AI")]), .object(["text":.string("AI")])])])
        XCTAssertTrue(client.feedInterestSuggestions.isEmpty)
        client.feedDiscoverInterests = true
        XCTAssertTrue(client.feedInterestSuggestions.isEmpty) // No category inference from local turns.
        let pending: NodeJSON = .object(["id":.string("suggestion"), "name":.string("動畫角色一致性"), "evidence":.string("我持續研究動畫角色一致性")])
        client.ai = .object(["feed_interest_discovery":.object(["supported":.bool(true), "enabled":.bool(true), "suggestions":.array([pending])])])
        XCTAssertEqual(client.feedInterestSuggestions, [pending])
        XCTAssertTrue(client.feedProfileTopics.isEmpty) // Pending is not confirmed personalization.
        XCTAssertTrue(client.feedKeywords.isEmpty)
    }
    func testFeedPreferencesPersistFilterAndReconcile() async {
        radioFixture.reset(lose: true)
        let first = model()
        await first.refreshFeedPreferences()
        XCTAssertTrue(first.feedPreferencesLoaded)
        let saved = await first.saveFeedPreferences(keywords: ["AI"], sources: ["bbc-tech"])
        XCTAssertTrue(saved)
        let second = model(); await second.refreshFeedPreferences()
        XCTAssertEqual(second.feedKeywords, ["AI"])
        XCTAssertEqual(second.feedSourceIDs, ["bbc-tech"])
        let item: NodeJSON = .object(["source_id":.string("bbc-tech"), "title":.string("New machine learning research")])
        XCTAssertTrue(HomeModel.feedMatches(item, keywords: second.feedKeywords, sources: second.feedSourceIDs))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: ["金融"], sources: second.feedSourceIDs))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: [], sources: ["bbc-world"]))
        let invalid = await first.saveFeedPreferences(keywords: [], sources: [])
        XCTAssertFalse(invalid)
    }
    func testFeedBookmarksPersistAndUnsaveAcrossClientsWithoutOverwritingOtherURLs() async {
        radioFixture.reset()
        let a: NodeJSON = .object(["title":.string("A"),"url":.string("https://example.com/a"),"summary":.string("Saved excerpt"),"images":.array([.object(["url":.string("https://images.example.com/cover.jpg"),"alt":.string("Cover")])])])
        let b: NodeJSON = .object(["title":.string("B"),"url":.string("https://example.com/b")])
        let first=model(), second=model()
        await first.refreshFeedBookmarks(); await second.refreshFeedBookmarks()
        await first.setFeedBookmark(a,saved:true); await second.setFeedBookmark(b,saved:true)
        await first.refreshFeedBookmarks()
        XCTAssertEqual(first.feedBookmarks.count,2)
        XCTAssertEqual(FeedStoryImage.parse(first.feedBookmarks[FeedBookmark.key("https://example.com/a")!]!).first?.alt,"Cover")
        XCTAssertTrue(first.feedIsSaved("https://example.com/a#section"))
        await second.setFeedBookmark(a,saved:false)
        await first.refreshFeedBookmarks()
        XCTAssertFalse(first.feedIsSaved("https://example.com/a"))
        XCTAssertTrue(first.feedIsSaved("https://example.com/b"))
    }
    func testFeedUncertainWriteReadbackDoesNotReplayAndRejectsChangedAccount() async {
        radioFixture.reset(lose:true)
        let story: NodeJSON = .object(["title":.string("A"),"url":.string("https://example.com/a")])
        let client=model(); await client.setFeedBookmark(story,saved:true)
        XCTAssertNil(client.feedBookmarksError); XCTAssertTrue(client.feedIsSaved("https://example.com/a")); XCTAssertEqual(radioFixture.writes,1)
        let stale=model(current:false); await stale.setFeedBookmark(story,saved:false)
        XCTAssertEqual(radioFixture.writes,1); XCTAssertTrue(stale.feedBookmarks.isEmpty)
    }
    func testFeedFolderMoveSyncUnfileAndDeletedFolderPreserveBookmark() async {
        radioFixture.reset()
        let first=model(), second=model(), folder=String(repeating:"a",count:32)
        let collection: NodeJSON = .object(["folders":.array([.object(["id":.string(folder),"name":.string("Reading")])])])
        first.libraryCollection=collection; second.libraryCollection=collection
        let story: NodeJSON = .object(["title":.string("A"),"url":.string("https://example.com/folder")])
        await first.setFeedBookmark(story,saved:true)
        let created=first.feedBookmarks.values.first!["created"]
        await first.setFeedBookmark(story,saved:true,folder:folder)
        await second.refreshFeedBookmarks()
        XCTAssertEqual(second.feedBookmarkFolder(second.feedBookmarks.values.first!)?["name"].text,"Reading")
        XCTAssertEqual(second.feedBookmarks.values.first!["created"],created)
        let writes=radioFixture.writes
        await first.setFeedBookmark(story,saved:true,folder:"unknown")
        XCTAssertEqual(radioFixture.writes,writes)
        second.libraryCollection = .object(["folders":.array([])])
        XCTAssertNil(second.feedBookmarkFolder(second.feedBookmarks.values.first!))
        XCTAssertTrue(second.feedIsSaved(story["url"].text))
        await first.setFeedBookmark(story,saved:true,folder:"")
        await second.refreshFeedBookmarks()
        XCTAssertEqual(second.feedBookmarks.values.first!["folder"].text,"")
        XCTAssertTrue(second.feedIsSaved(story["url"].text))
    }
    func testFeedBookmarkURLValidation() {
        XCTAssertNil(FeedBookmark.key("http://example.com"))
        XCTAssertNil(FeedBookmark.key("https://user:password@example.com"))
        XCTAssertEqual(FeedBookmark.key("https://EXAMPLE.com/a#one"),FeedBookmark.key("https://example.com/a#two"))
        XCTAssertNotEqual(FeedBookmark.key("https://example.com/a?x=1"),FeedBookmark.key("https://example.com/a?x=2"))
    }
    func testHostedHistoryLoadsWithoutClientUploadAndRemainsAccountBound() async throws {
        radioFixture.reset()
        let id = UUID().uuidString.lowercased()
        radioFixture.cloudJob = Data(("{\"id\":\"" + id + "\",\"title\":\"Cloud episode\",\"status\":\"completed\",\"transport\":\"hosted\",\"created\":1,\"duration\":60,\"sources\":[]}").utf8)
        let first = model(); await first.refreshRadioGeneration()
        XCTAssertTrue(first.radioGenerator.connected)
        XCTAssertEqual(first.radioLibrary.first?["id"].text,id)
        XCTAssertEqual(first.radioEpisode["transport"].text,"hosted")
        let second = model(); await second.refreshRadioGeneration()
        XCTAssertEqual(second.radioLibrary,first.radioLibrary)
        XCTAssertEqual(radioFixture.uploads,0);XCTAssertEqual(radioFixture.writes,0)
        let bytes = try await second.api.media(path:"/radio/v1/jobs/"+id+"/audio")
        XCTAssertEqual(bytes,radioFixture.cloudAudio)
        let stale = model(current:false)
        do { _ = try await stale.api.media(path:"/radio/v1/jobs/"+id+"/audio");XCTFail("Changed account must not read audio") } catch {}
    }
    func testScheduleReadErrorClearsAfterASuccessfulRead() async {
        radioFixture.reset(); radioFixture.schedulesFail = true
        let generator = model().radioGenerator
        await generator.refreshSchedules()
        XCTAssertNotNil(generator.scheduleError)
        radioFixture.schedulesFail = false
        await generator.refreshSchedules()
        XCTAssertNil(generator.scheduleError)
        // An unconfirmed save is the owner's to check; a later read must not hide it.
        generator.scheduleError = "unconfirmed save"
        await generator.refreshSchedules()
        XCTAssertEqual(generator.scheduleError, "unconfirmed save")
    }
    func testRefusedScheduleSaysSoAndIsNeverSentTwice() async {
        radioFixture.reset()
        let generator = model().radioGenerator
        await generator.refreshSchedules()
        for (status, body, copy) in [(400, #"{"error":"INVALID_REQUEST"}"#, "Not saved. Check the time, keywords and sources, then try again."),
                                     (409, #"{"error":"NOTEBOOKLM_CONNECTION_REQUIRED"}"#, "Reconnect NotebookLM first."),
                                     (404, #"{"error":"NOT_FOUND"}"#, "This schedule no longer exists.")] {
            radioFixture.scheduleWrite = (status, body); radioFixture.writes = 0
            let saved = await generator.saveSchedule(.object(["id": .string("one")]))
            XCTAssertFalse(saved)
            XCTAssertEqual(generator.scheduleError, AuthCopy.interface(copy, language: AuthCopy.language))
            XCTAssertEqual(radioFixture.writes, 1)
            generator.clearRejectedSave()
            XCTAssertNil(generator.scheduleError)
        }
        // Without an answer the save may have worked, so the notice stays after the editor closes.
        radioFixture.scheduleWrite = (503, "{}"); radioFixture.writes = 0
        let uncertain = await generator.saveSchedule(.object(["id": .string("one")]))
        XCTAssertFalse(uncertain); XCTAssertEqual(radioFixture.writes, 1)
        let notice = generator.scheduleError
        XCTAssertEqual(notice, AuthCopy.interface("The save is unconfirmed. Refresh and check; nothing was submitted twice.", language: AuthCopy.language))
        generator.clearRejectedSave()
        XCTAssertEqual(generator.scheduleError, notice)
    }
    func testFailedStatusReadIsNotReportedAsDisconnected() async {
        radioFixture.reset(); radioFixture.healthFail = true
        let generator = model().radioGenerator
        XCTAssertFalse(generator.statusKnown); XCTAssertFalse(generator.schedulesRead)
        await generator.refreshSchedules()
        XCTAssertFalse(generator.connected); XCTAssertFalse(generator.statusKnown); XCTAssertTrue(generator.statusFailed)
        XCTAssertTrue(generator.schedulesRead)
        radioFixture.healthFail = false
        await generator.refreshSchedules()
        XCTAssertTrue(generator.connected); XCTAssertTrue(generator.statusKnown); XCTAssertFalse(generator.statusFailed)
    }
    func testScheduleOffersOnlySourcesTheCloudAccepts() {
        // Same list as SOURCE_IDS in the server's scheduling.py; anything else refuses the whole schedule.
        XCTAssertEqual(Set(RadioSchedule.sources.map { $0.0 }), ["bbc-world", "bbc-tech", "hacker-news", "mastodon"])
        XCTAssertEqual(RadioSchedule.keywords("金融、AI，科技; AI\n音樂 ,"), ["金融", "AI", "科技", "音樂"])
    }
    func testScheduleStateAndTimes() throws {
        let now = Date(timeIntervalSince1970: 1797206400)  // 2026-12-14 00:00 UTC
        func rule(_ enabled: Bool, _ recurrence: String, _ next: Double) -> NodeJSON {
            .object(["enabled": .bool(enabled), "repeat": .string(recurrence), "next_target": .number(now.timeIntervalSince1970 + next)])
        }
        XCTAssertEqual(RadioSchedule.state(rule(true, "daily", 60), now: now), .on)
        XCTAssertEqual(RadioSchedule.state(rule(false, "daily", -60), now: now), .paused)
        XCTAssertEqual(RadioSchedule.state(rule(false, "once", 60), now: now), .paused)
        XCTAssertEqual(RadioSchedule.state(rule(false, "once", -60), now: now), .finished)
        // 08:00 in Taipei becomes 08:00 in Los Angeles, not the same instant.
        let moved = RadioSchedule.moving(now, from: "Asia/Taipei", to: "America/Los_Angeles")
        XCTAssertEqual(moved.timeIntervalSince(now), 16 * 3600)
        XCTAssertEqual(RadioSchedule.moving(moved, from: "America/Los_Angeles", to: "Asia/Taipei"), now)
        // A past clock time moves to its next occurrence; a future one is kept.
        XCTAssertEqual(RadioSchedule.upcoming(now.addingTimeInterval(-3600), timezone: "Asia/Taipei", now: now), now.addingTimeInterval(23 * 3600))
        XCTAssertEqual(RadioSchedule.upcoming(now.addingTimeInterval(3600), timezone: "Asia/Taipei", now: now), now.addingTimeInterval(3600))
        XCTAssertEqual(RadioSchedule.zoneName("UTC", language: "en"), "UTC")
        XCTAssertFalse(RadioSchedule.zoneName("Asia/Taipei", language: "zh-Hant").contains("/"))
    }
    func testScheduleEditorNamesWhatIsMissing() {
        let now = Date()
        func missing(title: String = "Radio", words: [String] = ["AI"], sources: Set<String> = ["bbc-tech"], once: Bool = false, after: Double = 3600, authorized: Bool = true) -> String? {
            RadioSchedule.missing(title: title, words: words, sources: sources, once: once, target: now.addingTimeInterval(after), authorized: authorized, now: now)
        }
        XCTAssertNil(missing()); XCTAssertNil(missing(after: -60)); XCTAssertNil(missing(once: true))
        let reasons = [missing(title: "  "), missing(words: []), missing(words: Array(repeating: "a", count: 9)), missing(sources: []), missing(once: true, after: 30), missing(authorized: false)]
        for reason in reasons {
            guard let reason else { XCTFail("Expected a reason"); continue }
            XCTAssertNotEqual(AuthCopy.interface(reason, language: "zh-Hant"), reason)
        }
        XCTAssertEqual(RoutineScheduleSection.days([1, 2, 3, 4, 5], language: "en"), "Weekdays")
        XCTAssertEqual(RoutineScheduleSection.days([1, 2, 3, 4, 5, 6, 7], language: "en"), "Every day")
        XCTAssertEqual(RoutineScheduleSection.days([6, 7], language: "en"), "Sat Sun")
    }
    func testHostedMediaRejectsArbitraryRadioPaths() async {
        radioFixture.reset();let client=model()
        for path in ["/radio/api/status","/radio/v1/jobs/not-a-uuid/audio","/radio/v1/jobs/../../audio"] {
            do { _ = try await client.api.media(path:path);XCTFail("Invalid media path accepted") } catch {}
        }
        XCTAssertEqual(radioFixture.paths,[])
    }
    func testSelectedSourcesPersistAcrossClients() async {
        radioFixture.reset(); let first = model()
        let id = UUID().uuidString
        let sources = [RadioSource(kind: "text", title: "公開資料", text: "這是已確認的內容。").json]
        await first.importRadio(data: Data([9,8,7]), title: "來源驗收", duration: 60, episodeID: id, sources: sources, language: "en")
        XCTAssertNil(first.radioError)
        let second = model(); await second.refreshRadio()
        XCTAssertEqual(second.radioEpisode["id"].text, id)
        XCTAssertEqual(second.radioEpisode["language"].text, "en")
        XCTAssertEqual(second.radioEpisode["sources"].items, sources)
    }
    func testUncertainUploadIsNotReplayed() async {
        radioFixture.reset(); radioFixture.loseUploadResponse = true
        let client = model()
        await client.importRadio(data: Data([4,4]), title: "radio", duration: 30)
        XCTAssertNotNil(client.radioError)
        await client.importRadio(data: Data([4,4]), title: "radio", duration: 30)
        XCTAssertEqual(radioFixture.uploads, 1)
    }
    func testSourceValidation() {
        XCTAssertFalse(RadioSource(kind: "url", title: "Bad", url: "http://example.com").valid)
        XCTAssertFalse(RadioSource(kind: "url", title: "Bad", url: "https://user:secret@example.com").valid)
        XCTAssertFalse(RadioSource(kind: "text", title: "Empty", text: "  ").valid)
        XCTAssertTrue(RadioSource(kind: "url", title: "Public", url: "https://example.com/article").valid)
    }
    func testImportAndSecondClientReadSameEpisode() async {
        radioFixture.reset(); let first = model()
        await first.importRadio(data: Data([1,2,3]), title: "中文電台", duration: 120)
        XCTAssertNil(first.radioError); XCTAssertEqual(first.radioEpisode["title"].text, "中文電台")
        let second = model(); await second.refreshRadio()
        XCTAssertEqual(first.radioEpisode, second.radioEpisode)
        XCTAssertEqual(radioFixture.uploads, 1); XCTAssertEqual(radioFixture.writes, 1)
    }
    func testRepeatedImportDoesNotDuplicateMedia() async {
        radioFixture.reset(); let client = model()
        await client.importRadio(data: Data([5]), title: "radio", duration: 30)
        await client.importRadio(data: Data([5]), title: "radio", duration: 30)
        XCTAssertNil(client.radioError); XCTAssertEqual(radioFixture.uploads, 1); XCTAssertEqual(radioFixture.writes, 1)
    }
    func testLostWriteResponseReconcilesWithoutReplay() async {
        radioFixture.reset(lose: true); let client = model()
        await client.importRadio(data: Data([1]), title: "radio", duration: 30)
        XCTAssertNil(client.radioError); XCTAssertEqual(radioFixture.writes, 1); XCTAssertEqual(radioFixture.uploads, 1)
        XCTAssertEqual(client.radioEpisode["url"].text, "mxc://test/radio")
    }
    func testChangedAccountCannotUpload() async {
        radioFixture.reset(); let client = model(current: false)
        await client.importRadio(data: Data([1]), title: "radio", duration: 30)
        XCTAssertNotNil(client.radioError); XCTAssertEqual(radioFixture.uploads, 0)
    }
    func testInvalidSizeAndDurationNeverUpload() async {
        radioFixture.reset(); let client = model()
        await client.importRadio(data: Data([1]), title: "radio", duration: .nan)
        await client.importRadio(data: Data(repeating: 0, count: 4*1024*1024+1), title: "radio", duration: 30)
        XCTAssertEqual(radioFixture.uploads, 0)
    }
    func testEmptyAccountDoesNotShowAnotherEpisode() async {
        radioFixture.reset(); let client = model(); await client.refreshRadio()
        XCTAssertEqual(client.radioEpisode, .null); XCTAssertNil(client.radioError)
    }
}

@MainActor
final class GoogleConnectorCallbackTests: XCTestCase {
    func testCallbackIsBoundToExpectedStateAndDestination() throws {
        XCTAssertEqual(try HomeModel.googleConnectorCode(URL(string: "co.guduu.mobile://google-connector?state=fixture&code=valid")!, state: "fixture"), "valid")
        for raw in ["https://evil.test?state=fixture&code=valid", "co.guduu.mobile://google-connector?state=other&code=valid", "co.guduu.mobile://google-connector?state=fixture&state=fixture&code=valid", "co.guduu.mobile://google-connector?state=fixture&code=valid#extra"] {
            XCTAssertThrowsError(try HomeModel.googleConnectorCode(URL(string: raw)!, state: "fixture"))
        }
    }

    private func access(_ values: [String: NodeJSON]) -> (GoogleConnectorAccess, Bool) {
        let connection = NodeJSON.object(values.merging(["configured": .bool(true), "email": .string("owner@example.com")]) { a, _ in a })
        let access = GoogleConnectorAccess(connection)
        return (access, access.ready(connection))
    }

    func testOlderNodeKeepsTheYouTubeRow() {
        let (idle, idleReady) = access(["status": .string("disconnected")])
        XCTAssertEqual(idle.startAction, "google_start"); XCTAssertFalse(idle.linked); XCTAssertFalse(idleReady); XCTAssertFalse(idle.gmailOnly)
        let (linked, ready) = access(["status": .string("connected"), "youtube_readable": .bool(true)])
        XCTAssertTrue(linked.linked); XCTAssertTrue(ready); XCTAssertEqual(linked.email, "owner@example.com")
    }

    func testGmailOnlyNodeOffersGmailAndAllowsDisconnect() {
        let offered: NodeJSON = .array([.string("google_gmail_start")])
        let (idle, _) = access(["start_actions": offered, "status": .string("disconnected")])
        XCTAssertEqual(idle.startAction, "google_gmail_start"); XCTAssertTrue(idle.gmailOnly); XCTAssertFalse(idle.linked)
        let (linked, ready) = access(["start_actions": offered, "status": .string("connected"), "gmail_readable": .bool(true)])
        XCTAssertTrue(linked.linked); XCTAssertTrue(ready); XCTAssertEqual(linked.email, "owner@example.com")
        // An older YouTube permission can be removed, and Gmail still needs its own.
        let (older, olderReady) = access(["start_actions": offered, "status": .string("connected"), "gmail_readable": .bool(false)])
        XCTAssertTrue(older.linked); XCTAssertFalse(olderReady)
    }

    func testNodeWithoutAReleasedGooglePermissionOffersNothing() {
        let (closed, ready) = access(["start_actions": .array([]), "status": .string("disconnected")])
        XCTAssertNil(closed.startAction); XCTAssertFalse(closed.linked); XCTAssertFalse(ready)
    }
}


private final class FeedImageFixture: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var count = 0
    static func reset() { lock.lock(); defer { lock.unlock() }; count = 0 }
    static func calls() -> Int { lock.lock(); defer { lock.unlock() }; return count }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Self.lock.lock(); Self.count += 1; Self.lock.unlock()
        // Tiny fixture PNG; never uses a live provider or account.
        let data = Data(base64Encoded: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1sAAAAASUVORK5CYII=")!
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type":"image/png"])!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@MainActor final class FeedImageCacheTests: XCTestCase {
    func testConcurrentAndRepeatedThumbnailReadsShareDownload() async throws {
        FeedImageFixture.reset()
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FeedImageFixture.self]
        let pipeline = FeedImagePipeline(configuration: config)
        let url = URL(string: "https://images.example.org/photo.png")!
        async let first = pipeline.image(url)
        async let second = pipeline.image(url)
        let images = await (first, second)
        XCTAssertNotNil(images.0); XCTAssertNotNil(images.1)
        let repeated = await pipeline.image(url)
        XCTAssertNotNil(repeated)
        XCTAssertEqual(FeedImageFixture.calls(), 1)
    }
    func testPrefetchOnlyUniquePostersAndImagesNeverVideo() throws {
        let item: NodeJSON = .object(["url": .string("https://youtu.be/dQw4w9WgXcQ")])
        let urls = FeedImagePipeline.urls([item, item])
        XCTAssertEqual(urls.map(\.absoluteString), ["https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg"])
    }
}

@MainActor
final class XConnectorCallbackTests: XCTestCase {
    func testAppHandoffRejectsUnofficialDestinations() async {
        let auth = SystemAuthentication()
        for raw in ["twitter://oauth", "https://x.com/home", "https://x.com.evil.test/i/oauth2/authorize", "https://user@x.com/i/oauth2/authorize", "https://x.com:123/i/oauth2/authorize"] {
            do {
                _ = try await auth.authenticateX(url: URL(string: raw)!, state: "fixture")
                XCTFail("Invalid destination accepted")
            } catch { XCTAssertEqual(error as? AuthFailure, .invalidResponse) }
        }
    }
    func testUnsolicitedAppCallbackIsIgnored() {
        XCTAssertFalse(SystemAuthentication.receiveXCallback(URL(string: "co.guduu.mobile://x-connector?state=fixture&code=unsolicited")!))
    }

    func testCallbackRejectsOtherProviderReplayAndDuplicateParameters() throws {
        XCTAssertEqual(try HomeModel.xConnectorCode(URL(string: "co.guduu.mobile://x-connector?state=fixture&code=valid")!, state: "fixture"), "valid")
        for raw in ["co.guduu.mobile://google-connector?state=fixture&code=valid", "https://x.com?state=fixture&code=valid", "co.guduu.mobile://x-connector?state=other&code=valid", "co.guduu.mobile://x-connector?state=fixture&code=a&code=b", "co.guduu.mobile://x-connector?state=fixture&code=valid#x"] {
            XCTAssertThrowsError(try HomeModel.xConnectorCode(URL(string: raw)!, state: "fixture"))
        }
    }
    func testPersonalPostsExpireAndRespectSourceSelection() {
        let item: NodeJSON = .object(["source_id":.string("x-personal"), "expires_at":.number(2000), "title":.string("fixture")])
        XCTAssertTrue(HomeModel.feedMatches(item, keywords: [], sources: ["x-personal"], now: 1999))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: [], sources: ["x-personal"], now: 2000))
        XCTAssertFalse(HomeModel.feedMatches(item, keywords: [], sources: ["x-public"], now: 1999))
    }
}
