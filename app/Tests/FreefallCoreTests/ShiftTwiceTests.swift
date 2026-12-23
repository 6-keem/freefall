import Testing
@testable import FreefallCore

@Suite struct ShiftTwiceTests {
    /// Press at `t`, release 0.05 s later.
    func tap(_ s: inout ShiftTwice, _ t: Double) -> Bool {
        _ = s.onFlags(shift: true, others: false, at: t)
        return s.onFlags(shift: false, others: false, at: t + 0.05)
    }

    @Test func twoQuickTapsAndNoFewer() {
        var s = ShiftTwice()
        let r1 = tap(&s, 1)
        #expect(!r1)
        let r2 = tap(&s, 1.2)
        #expect(r2)
        let r3 = tap(&s, 1.4)  // a third tap starts over
        #expect(!r3)
        let r4 = tap(&s, 3)  // too late for the third
        #expect(!r4)
    }

    @Test func typingHoldingAndOtherModifiersAreNotTaps() {
        var s = ShiftTwice()
        // Two capital letters: Shift down, key, Shift up, twice.
        for t in [1.0, 1.2] {
            _ = s.onFlags(shift: true, others: false, at: t)
            s.reset()
            let r5 = s.onFlags(shift: false, others: false, at: t + 0.05)
            #expect(!r5)
        }
        // A letter between two taps.
        let r6 = tap(&s, 2)
        #expect(!r6)
        s.reset()
        let r7 = tap(&s, 2.2)
        #expect(!r7)
        // Held long.
        s.reset()
        let r8 = tap(&s, 4)
        #expect(!r8)
        _ = s.onFlags(shift: true, others: false, at: 4.2)
        let r9 = s.onFlags(shift: false, others: false, at: 5)
        #expect(!r9)
        // With another modifier (a shortcut).
        let r10 = tap(&s, 6)
        #expect(!r10)
        _ = s.onFlags(shift: true, others: true, at: 6.2)
        let r11 = s.onFlags(shift: false, others: false, at: 6.25)
        #expect(!r11)
    }
}
