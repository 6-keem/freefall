import Foundation
import Testing
@testable import FreefallCore

/// Issue #69: human-like input. A varying pace between keys, a curved and
/// shaky way, and a click that sometimes stops a few points off first. The
/// press is always on the point and the typed text is unchanged.
@Suite struct HumanLikeInputTests {
    let m = Mapping(shotW: 2000, shotH: 2000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 2000, heightPt: 2000, scale: 1))

    func plan(_ cmd: Command, _ o: InputOptions, pointer: (x: Double, y: Double)? = (0.5, 0.5)) -> [OSEvent] {
        var held = HeldState()
        return try! EventPlanner.plan(cmd, mapping: m, held: &held, options: o, pointer: pointer)
    }

    func human(_ seed: UInt64) -> InputOptions { InputOptions(humanLike: true, seed: seed) }

    @Test func offByDefault() {
        #expect(!InputOptions().humanLike)
        #expect(plan(.click(x: 500, y: 0, button: .left, count: 1), InputOptions()).map(\.kind) == [.mouseMove, .mouseDown, .mouseUp])
    }

    @Test func typesOneKeyAtATimeAtAVaryingPace() {
        let text = "hello, world 123"
        let evs = plan(.type(text: text), human(3))
        #expect(evs.filter { $0.kind == .unicode }.compactMap(\.text).joined() == text)
        #expect(evs.filter { $0.kind == .unicode }.allSatisfy { $0.text?.count == 1 })
        let sleeps = evs.filter { $0.kind == .sleep }.map(\.ms)
        #expect(sleeps.count == text.count - 1)
        // The default pace, 85 ms: 42 to 127 ms at random, about a person's.
        #expect(sleeps.allSatisfy { (42...127).contains($0) })
        #expect(Set(sleeps).count > 3)
        // Text that needs an input method keeps the usual way, as with typePerKey.
        #expect(plan(.type(text: "안녕"), human(3)).map(\.describe) == ["unicode(\"안녕\")"])
    }

    @Test func theWayCurvesAndEndsOnThePoint() {
        let evs = plan(.move(x: 800, y: 600), human(1))
        let moves = evs.filter { $0.kind == .mouseMove }
        #expect(moves.last?.x == 800.5 && moves.last?.y == 600.5)
        #expect(moves.count >= 3)
        // Off the straight line from (0.5, 0.5) to (800.5, 600.5) somewhere.
        let off = moves.map { abs(600 * ($0.x! - 0.5) - 800 * ($0.y! - 0.5)) / 1000 }.max()!
        #expect(off > 5)
        let sleeps = evs.filter { $0.kind == .sleep }
        #expect(sleeps.allSatisfy { InputOptions.humanStepMs.contains($0.ms) })
        #expect(sleeps.reduce(0) { $0 + $1.ms } <= InputOptions.maxMoveMs)
    }

    @Test func aClickPressesOnThePointAndAMissIsCorrectedFirst() {
        var misses = 0
        for seed in UInt64(0)..<200 {
            let evs = plan(.click(x: 500, y: 500, button: .left, count: 1), human(seed))
            let presses = evs.filter { $0.kind == .mouseDown || $0.kind == .mouseUp }
            #expect(presses.allSatisfy { $0.x == 500.5 && $0.y == 500.5 })
            let i = evs.firstIndex { $0.kind == .mouseDown }!
            #expect(evs[i - 1].kind == .mouseMove && evs[i - 1].x == 500.5 && evs[i - 1].y == 500.5)
            // A correction pause (longer than any step) right before the last move: a miss.
            if evs[i - 2].kind == .sleep, InputOptions.humanCorrectMs.contains(evs[i - 2].ms), evs[i - 2].ms > InputOptions.humanStepMs.upperBound {
                misses += 1
                let miss = evs[i - 3]
                let r = hypot(miss.x! - 500.5, miss.y! - 500.5)
                #expect(r >= InputOptions.humanMissPoints.lowerBound - 1e-9 && r <= InputOptions.humanMissPoints.upperBound + 1e-9)
            }
        }
        #expect(misses > 20 && misses < 120)
    }

    @Test func aSeedRepeatsAndNoSeedVaries() {
        let a = plan(.click(x: 300, y: 200, button: .left, count: 1), human(7)).map(\.describe)
        #expect(a == plan(.click(x: 300, y: 200, button: .left, count: 1), human(7)).map(\.describe))
        let runs = Set((0..<5).map { _ in plan(.move(x: 900, y: 700), InputOptions(humanLike: true)).map(\.describe) })
        #expect(runs.count > 1)
    }

    @Test func takesThePlaceOfTheStraightWayAndTheFixedInterval() {
        // With all three on, one way and one character per event: nothing twice.
        let all = InputOptions(typePerKey: true, keyIntervalMs: 200, pointerPath: true, humanLike: true, seed: 5)
        let typed = plan(.type(text: "abc"), all)
        #expect(typed.filter { $0.kind == .unicode }.count == 3)
        // Its own pace (85 ms), not the one-key-at-a-time 200 ms.
        #expect(typed.filter { $0.kind == .sleep }.allSatisfy { (42...127).contains($0.ms) })
        let moved = plan(.move(x: 800, y: 600), all)
        #expect(moved.filter { $0.kind == .mouseMove }.count == plan(.move(x: 800, y: 600), human(5)).filter { $0.kind == .mouseMove }.count)
    }

    @Test func aDragPressesAndReleasesWhereItWasPlanned() {
        let evs = plan(.drag(x1: 100, y1: 100, x2: 600, y2: 400), human(2))
        let down = evs.first { $0.kind == .mouseDown }!
        let up = evs.first { $0.kind == .mouseUp }!
        #expect(down.x == 100.5 && down.y == 100.5 && up.x == 600.5 && up.y == 400.5)
        #expect(evs.suffix(3).map(\.kind) == [.mouseDrag, .sleep, .mouseUp])
    }

    @Test func aStrokeWithAButtonDownStaysStraight() {
        let evs = plan(.drag(x1: 100, y1: 100, x2: 600, y2: 100), human(4))
        let down = evs.firstIndex { $0.kind == .mouseDown }!
        // Every point of the stroke is on the line from the press to the drop.
        #expect(evs[down...].filter { $0.kind == .mouseDrag }.allSatisfy { $0.y == 100.5 })
        var held = HeldState()
        _ = try! EventPlanner.plan(.holdMouse(button: .left), mapping: m, held: &held, options: human(4), pointer: (0.5, 0.5))
        let moved = try! EventPlanner.plan(.move(x: 800, y: 0), mapping: m, held: &held, options: human(4), pointer: (0.5, 0.5))
        #expect(moved.filter { $0.kind == .mouseDrag }.allSatisfy { $0.y == 0.5 })
    }

    @Test func theWayAndTheMissStayInsideTheDisplay() {
        let e = InputOptions.humanEdgePoints
        for seed in UInt64(0)..<100 {
            // From one corner to near another, and a click on the very edge.
            for (cmd, from) in [(Command.move(x: 1999, y: 0), (0.5, 1999.5)), (.click(x: 1999, y: 1999, button: .left, count: 1), (1000.5, 1999.5))] {
                let evs = plan(cmd, human(seed), pointer: from)
                let last = evs.lastIndex { $0.kind == .mouseMove }!
                for ev in evs[..<last] where ev.kind == .mouseMove {
                    #expect(ev.x! >= e && ev.x! <= 2000 - e && ev.y! >= e && ev.y! <= 2000 - e, "seed \(seed) \(ev.describe)")
                }
            }
        }
    }

    /// Issue #103: the speed is set, the pace varies around it.
    @Test func thePaceVariesAroundTheSetSpeed() {
        // 40 characters: within the time limit even at 200 ms (39 x 300 ms).
        let text = String(repeating: "a", count: 40)
        for interval in [30, 85, 100, 200] {
            let o = InputOptions(keyIntervalMs: 10, humanLike: true, humanKeyIntervalMs: interval, seed: 2)
            let sleeps = plan(.type(text: text), o).filter { $0.kind == .sleep }.map(\.ms)
            let lo = Int(Double(interval) * InputOptions.humanKeyShare.lowerBound)
            let hi = Int(Double(interval) * InputOptions.humanKeyShare.upperBound)
            #expect(sleeps.allSatisfy { (lo...hi).contains($0) }, "\(interval)")
            #expect(Set(sleeps).count > 3, "\(interval)")
            // Slower set, slower typed: the average follows the setting.
            let mean = Double(sleeps.reduce(0, +)) / Double(sleeps.count)
            #expect(abs(mean - Double(interval)) < Double(interval) * 0.25, "\(interval)")
        }
    }

    @Test func aLongTextPausesAtMostTheBudget() {
        for interval in [30, 85, 200] {
            for count in [2, 50, 76, 108, 500, 2000] {
                let text = String(repeating: "a", count: count)
                let o = InputOptions(humanLike: true, humanKeyIntervalMs: interval, seed: 9)
                let sleeps = plan(.type(text: text), o).filter { $0.kind == .sleep }.map(\.ms)
                #expect(sleeps.count == count - 1)
                #expect(sleeps.reduce(0, +) <= InputOptions.typeBudgetMs, "\(interval) \(count)")
                #expect(sleeps.allSatisfy { $0 >= 1 && $0 <= interval * 3 / 2 })
            }
        }
        // A short text keeps the whole range.
        #expect(InputOptions(humanLike: true, humanKeyIntervalMs: 100).keyPauses(count: 20) == 50...150)
        // The pace stays in its range.
        #expect(InputOptions(humanLike: true, humanKeyIntervalMs: 1).keyPauses(count: 2) == 15...45)
        #expect(InputOptions(humanLike: true, humanKeyIntervalMs: 9999).keyPauses(count: 2) == 100...300)
    }
}

