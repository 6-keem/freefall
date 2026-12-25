import Testing
@testable import FreefallCore

/// Issue #68: one key at a time, the pointer through the way. Fixed
/// intervals and straight lines only; both off by default.
@Suite struct InputOptionsPlanTests {
    // Frame pixel N is global point N + 0.5 (its centre); the pointer starts at pixel 0.
    let m = Mapping(shotW: 2000, shotH: 2000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 2000, heightPt: 2000, scale: 1))

    func plan(_ cmd: Command, _ o: InputOptions = InputOptions(), pointer: (x: Double, y: Double)? = (0.5, 0.5)) -> [OSEvent] {
        var held = HeldState()
        return try! EventPlanner.plan(cmd, mapping: m, held: &held, options: o, pointer: pointer)
    }

    @Test func bothAreOffByDefault() {
        let o = InputOptions()
        #expect(!o.typePerKey && !o.pointerPath)
        #expect(o.keyIntervalMs == 30 && o.pointerStepMs == 15)
        // Off: the same plans as before the options existed.
        #expect(plan(.type(text: "hello")).map(\.describe) == ["unicode(\"hello\")"])
        #expect(plan(.click(x: 500, y: 0, button: .left, count: 1)).map(\.kind) == [.mouseMove, .mouseDown, .mouseUp])
    }

    @Test func perKeyTypesOneCharacterAtAFixedInterval() {
        let evs = plan(.type(text: "ab c"), InputOptions(typePerKey: true))
        #expect(evs.map(\.describe) == ["unicode(\"a\")", "sleep(30ms)", "unicode(\"b\")", "sleep(30ms)",
                                        "unicode(\" \")", "sleep(30ms)", "unicode(\"c\")"])
    }

    @Test func keyIntervalStaysInItsRange() {
        let fast = plan(.type(text: "ab"), InputOptions(typePerKey: true, keyIntervalMs: 1))
        #expect(fast[1].ms == InputOptions.keyIntervalRange.lowerBound)
        let slow = plan(.type(text: "ab"), InputOptions(typePerKey: true, keyIntervalMs: 5000))
        #expect(slow[1].ms == InputOptions.keyIntervalRange.upperBound)
    }

    @Test func textThatNeedsAnInputMethodKeepsTheUsualWay() {
        let o = InputOptions(typePerKey: true)
        for text in ["안녕하세요", "東京へ", "abc한", "ひらがな"] {
            #expect(!o.typesPerKey(text))
            #expect(plan(.type(text: text), o).map(\.describe) == plan(.type(text: text)).map(\.describe))
        }
        #expect(o.typesPerKey("café 123 ✓"))
    }

    @Test func pointerGoesInAStraightLineInFixedSteps() {
        let o = InputOptions(pointerPath: true)
        let evs = plan(.click(x: 100, y: 0, button: .left, count: 1), o)
        // 100 points: 5 steps of 20, the last one is the click's own move.
        #expect(evs.map(\.describe) == ["mouse_move(20.5,0.5)", "sleep(15ms)", "mouse_move(40.5,0.5)", "sleep(15ms)",
                                        "mouse_move(60.5,0.5)", "sleep(15ms)", "mouse_move(80.5,0.5)", "sleep(15ms)",
                                        "mouse_move(100.5,0.5)", "mouse_down(100.5,0.5) left", "mouse_up(100.5,0.5) left"])
        // A hover gets the same way.
        #expect(plan(.move(x: 100, y: 0), o).filter { $0.kind == .mouseMove }.count == 5)
    }

    @Test func aMoveTakesAtMost300Ms() {
        for step in [1, 5, 15, 37, 50, 400] {
            let evs = plan(.click(x: 1900, y: 1900, button: .left, count: 1), InputOptions(pointerPath: true, pointerStepMs: step))
            let sleeps = evs.filter { $0.kind == .sleep }
            #expect(sleeps.reduce(0) { $0 + $1.ms } <= InputOptions.maxMoveMs)
            #expect(sleeps.allSatisfy { InputOptions.pointerStepRange.contains($0.ms) })
            #expect(sleeps.count >= 1)
        }
    }

    @Test func noWayWithoutAPointerOrWhenAlreadyThere() {
        let o = InputOptions(pointerPath: true)
        #expect(plan(.click(x: 100, y: 0, button: .left, count: 1), o, pointer: nil).count == 3)
        #expect(plan(.click(x: 100, y: 0, button: .left, count: 1), o, pointer: (100.5, 0.5)).count == 3)
    }

    @Test func aHeldButtonDragsThroughTheWay() {
        var held = HeldState()
        held.button = .right
        let evs = try! EventPlanner.plan(.move(x: 60, y: 0), mapping: m, held: &held, options: InputOptions(pointerPath: true),
                                         pointer: (0.5, 0.5))
        let moves = evs.filter { $0.kind != .sleep }
        #expect(moves.count == 3 && moves.allSatisfy { $0.kind == .mouseDrag && $0.button == .right })
        #expect(moves.last?.x == 60.5)
    }

    @Test func aDragGoesToItsStartThenThroughTheWay() {
        let evs = plan(.drag(x1: 40, y1: 0, x2: 40, y2: 100), InputOptions(pointerPath: true))
        let kinds = evs.filter { $0.kind != .sleep }.map(\.kind)
        #expect(kinds == [.mouseMove, .mouseMove, .mouseDown] + Array(repeating: .mouseDrag, count: 5) + [.mouseUp])
        let drags = evs.filter { $0.kind == .mouseDrag }
        #expect(drags.map { ($0.y! * 10).rounded() / 10 } == [20.5, 40.5, 60.5, 80.5, 100.5])
        #expect(evs.last?.y == 100.5)
    }

    @Test func japaneseFormTextIsSplitByWhatNeedsAnInputMethod() {
        let o = InputOptions(typePerKey: true)
        // Mixed text, katakana and half-width katakana keep the usual way, whole.
        for text in ["Tokyo 東京", "カタカナ", "ｶﾞｯｺｳ", "第１高校"] {
            #expect(!o.typesPerKey(text), "\(text)")
        }
        // Full-width digits and letters need no input method: one at a time.
        #expect(o.typesPerKey("１２３ＡＢＣ"))
        #expect(plan(.type(text: "１２"), o).map(\.describe) == ["unicode(\"１\")", "sleep(30ms)", "unicode(\"２\")"])
    }

    @Test func aDragWaitsAtTheDropPointBeforeTheRelease() {
        // Without the way the last drag step is followed by a sleep before the
        // release; with it too, or some apps miss the drop.
        for (from, to) in [((40, 0), (40, 100)), ((40, 0), (45, 0))] {
            let evs = plan(.drag(x1: from.0, y1: from.1, x2: to.0, y2: to.1), InputOptions(pointerPath: true))
            #expect(evs.suffix(3).map(\.kind) == [.mouseDrag, .sleep, .mouseUp])
        }
    }

    /// Issue #103: one key at a time keeps the set interval, and one `type`
    /// pauses at most `typeBudgetMs` in all: past it the interval gets shorter.
    @Test func perKeyTypingKeepsToTheTimeLimit() {
        for interval in [10, 30, 200] {
            for count in [2, 76, 151, 500, 2000] {
                let o = InputOptions(typePerKey: true, keyIntervalMs: interval)
                let sleeps = plan(.type(text: String(repeating: "a", count: count)), o).filter { $0.kind == .sleep }.map(\.ms)
                #expect(sleeps.count == count - 1)
                #expect(Set(sleeps).count == 1, "\(interval) \(count)")  // fixed: never random
                #expect(sleeps.reduce(0, +) <= InputOptions.typeBudgetMs, "\(interval) \(count)")
                if (count - 1) * interval <= InputOptions.typeBudgetMs {
                    #expect(sleeps.first == interval, "\(interval) \(count)")
                }
            }
        }
    }
}

