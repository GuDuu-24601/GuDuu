// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import XCTest
@testable import GuDuu

@MainActor final class GuDuuFaceTests: XCTestCase {
    func testConnectionComesBeforeWorkAndReactions() {
        func face(_ phase: ServiceConnection.Phase, working: Bool = false, thinking: Bool = false, reaction: GuDuuExpression? = nil) -> GuDuuExpression {
            GuDuuCompanion.expression(phase: phase, working: working, thinking: thinking, reaction: reaction)
        }
        for phase in [ServiceConnection.Phase.offline, .checking, .unchecked] {
            XCTAssertEqual(face(phase, working: true, thinking: true, reaction: .happy), .sleeping)
        }
        XCTAssertEqual(face(.connected), .listening)
        XCTAssertEqual(face(.connected, thinking: true), .thinking)
        XCTAssertEqual(face(.connected, working: true, thinking: true), .working)
        XCTAssertEqual(face(.connected, thinking: true, reaction: .happy), .happy)
    }

    func testReactionsNeedAnObservedChange() {
        let pending = CompanionActivity(scope: "a", pending: ["t"])
        XCTAssertEqual(CompanionActivity(scope: "a", succeeded: ["t"]).reaction(after: pending), .happy)
        XCTAssertEqual(CompanionActivity(scope: "a", succeeded: ["t"], asking: ["t"]).reaction(after: pending), .asking)
        XCTAssertEqual(CompanionActivity(scope: "a", failed: ["t"]).reaction(after: pending), .sorry)
        // Loading history or switching conversations is not a result.
        XCTAssertNil(CompanionActivity(scope: "a", succeeded: ["t"]).reaction(after: CompanionActivity(scope: "a")))
        XCTAssertNil(CompanionActivity(scope: "b", succeeded: ["t"]).reaction(after: pending))
    }

    func testGoalsAndIdeasOnlyReactToRealChanges() {
        let goal = UUID(), first = UUID(), second = UUID()
        XCTAssertEqual(CompanionActivity(finishedGoals: [goal]).reaction(after: CompanionActivity(openGoals: [goal])), .celebrating)
        XCTAssertNil(CompanionActivity(finishedGoals: [goal]).reaction(after: CompanionActivity()))
        XCTAssertEqual(CompanionActivity(ideas: [first, second]).reaction(after: CompanionActivity(ideas: [first])), .idea)
        XCTAssertNil(CompanionActivity(ideas: [first]).reaction(after: CompanionActivity()))
    }

    func testMorphStartsAndEndsOnThePoses() {
        let a = GuDuuFacePose.resting(.listening, detailed: true), b = GuDuuFacePose.resting(.celebrating, detailed: true)
        XCTAssertEqual(a.mixed(with: b, 0), a)
        XCTAssertEqual(a.mixed(with: b, 1).leftEye, b.leftEye)
        XCTAssertEqual(a.mixed(with: b, 1).rightBrow, b.rightBrow)
    }

    func testLaunchStartsClosedThenOpensAndBlinksEarly() {
        func lid(_ time: Double) -> Double { GuDuuFacePose.moving(.waking, time: time, detailed: true).leftEye.top }
        XCTAssertEqual(lid(0), -1)
        XCTAssertEqual(lid(0.5), 1)
        XCTAssertLessThan(lid(1.14), -0.9)
        XCTAssertEqual(lid(1.5), 1)
        // Reduce Motion shows the resting face: eyes open.
        XCTAssertEqual(GuDuuFacePose.resting(.waking, detailed: true).leftEye.top, 1)
    }

    func testOrangeBrowHopsBigThenSettles() {
        let rest = GuDuuFacePose.resting(.waking, detailed: true).rightBrow[1]
        /// How far the brow travels between its highest and lowest point.
        func travel(_ from: Double, _ to: Double) -> Double {
            let heights = stride(from: from, to: to, by: 1.0 / 30).map { GuDuuFacePose.helloHop($0) }
            return heights.max()! - heights.min()!
        }
        XCTAssertEqual(GuDuuFacePose.helloHop(0), 0)
        XCTAssertGreaterThan(travel(0, 1.5), 15)
        XCTAssertLessThan(travel(12, 16), 5)
        XCTAssertGreaterThan(travel(12, 16), 2)
        for step in 0..<600 {
            let p = GuDuuFacePose.moving(.waking, time: Double(step) / 30, detailed: true)
            // The frame ends about 71 above the eyes; the brow is 9 thick.
            let middle = (p.rightBrow[1] + 2 * p.rightBrow[3] + p.rightBrow[5]) / 4
            XCTAssertGreaterThan(middle * p.stretch + p.y - 4.5, -62.5 / p.zoom - p.drop)
            XCTAssertLessThan(p.rightBrow[1], rest + 8)
        }
    }

    func testMotionStaysInsideTheAvatar() {
        for face in GuDuuExpression.allCases {
            for step in 0..<600 {
                let p = GuDuuFacePose.moving(face, time: Double(step) / 30, detailed: false)
                XCTAssertLessThanOrEqual(abs(p.x), 8, face.rawValue)
                XCTAssertLessThanOrEqual(abs(p.y), 12, face.rawValue)
                XCTAssertTrue((-1...1).contains(p.leftEye.top) && (-1...1).contains(p.rightEye.top), face.rawValue)
            }
        }
    }
}
