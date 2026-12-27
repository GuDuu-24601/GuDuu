// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import GuDuu

@MainActor final class AssistantTasksTests: XCTestCase {
    private var calendar: Calendar { var value = Calendar(identifier: .gregorian); value.timeZone = TimeZone(identifier: "UTC")!; return value }
    private func item(_ id: String, _ seconds: Double) -> AssistantActivity {
        AssistantActivity(id: id, title: id, detail: "", date: Date(timeIntervalSince1970: seconds), symbol: "circle")
    }

    func testActivityIsGroupedByDayNewestFirstAndNeedsATime() {
        let days = AssistantActivity.days([item("old", 1_000), item("unknown", 0), item("late", 86_400 * 2 + 50), item("early", 86_400 * 2 + 10)], calendar: calendar)
        XCTAssertEqual(days.map { $0.items.map(\.id) }, [["late", "early"], ["old"]])
        XCTAssertEqual(AssistantActivity.days([item("a", 10), item("b", 20)], limit: 1, calendar: calendar).flatMap(\.items).map(\.id), ["b"])
    }

    func testChatSummariesNeedATitleAndAConversation() {
        func digest(_ title: String, _ thread: String) -> NodeJSON {
            .object(["title": .string(title), "summary": .string("s"), "thread": .string(thread), "turn": .string("u"), "updated": .number(50)])
        }
        let items = AssistantActivity.chats([digest("Trip", "t"), digest("", "t"), digest("Lost", ""), .object([:])])
        XCTAssertEqual(items.map(\.title), ["Trip"])
        XCTAssertEqual([items[0].detail, items[0].thread, items[0].turn], ["s", "t", "u"])
    }

    func testAGoalShowsOnlyItsLatestStepOfTheDay() {
        func event(_ at: Double, _ state: String) -> NodeJSON { .object(["at": .number(at), "state": .string(state)]) }
        let goal = HomeIdeaGoal(id: UUID(), title: "Mail", thread: "t", executionEvents: [event(10, "succeeded"), event(30, "failed"), event(86_500, "verified"), event(0, "succeeded")])
        let items = AssistantActivity.goals([HomeIdea(id: UUID(), text: "x", created: Date(), goal: goal), HomeIdea(id: UUID(), text: "no goal", created: Date())],
                                            calendar: calendar) { $0["state"].text }.sorted { $0.date < $1.date }
        XCTAssertEqual(items.map(\.detail), ["failed", "verified"])
        XCTAssertEqual(items.map(\.symbol), ["circle.dotted", "checkmark.circle"])
        XCTAssertEqual(items.first?.thread, "t")
    }
}
