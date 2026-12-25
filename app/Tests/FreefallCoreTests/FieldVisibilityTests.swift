import CoreGraphics
import Testing
@testable import FreefallCore

/// Issue #96: typing goes only into a field the person can see.
@Suite struct FieldVisibilityTests {
    let screen = CGRect(x: 0, y: 0, width: 1440, height: 900)
    let window = CGRect(x: 100, y: 100, width: 800, height: 600)
    let page = CGRect(x: 100, y: 180, width: 800, height: 520)
    let field = CGRect(x: 200, y: 300, width: 240, height: 24)

    func why(_ f: CGRect, hidden: Bool = false, window w: CGRect? = nil, clips: [CGRect]? = nil,
             hit: FieldVisibility.Hit = .field) -> String? {
        FieldVisibility.problem(frame: f, hidden: hidden, window: w ?? window, displays: [screen],
                                clips: clips ?? [page], hit: { _ in hit })
    }

    @Test func aFieldInPlainSightIsShown() {
        #expect(why(field) == nil)
        #expect(why(field, hit: .unknown) == nil)  // no answer from the app: not known to be covered
    }

    @Test func aFieldNobodyCanSeeIsNot() {
        #expect(why(field, hidden: true) == "the field is hidden")
        #expect(why(CGRect(x: 200, y: 300, width: 1, height: 1)) == "the field is too small to be seen")
        #expect(why(CGRect(x: 200, y: 300, width: 240, height: 0)) == "the field is too small to be seen")
        #expect(why(CGRect(x: 1000, y: 300, width: 240, height: 24)) == "the field is outside its window")
        let offScreen = CGRect(x: -900, y: 300, width: 240, height: 24)
        #expect(why(offScreen, window: CGRect(x: -1000, y: 100, width: 2000, height: 600)) == "the field is off screen")
        // Inside the window, but scrolled out of the page above it.
        #expect(why(CGRect(x: 200, y: 120, width: 240, height: 24)) == "the field is scrolled or clipped out of view")
        #expect(why(field, hit: .other) == "another element covers the field")
    }

    @Test func onlyThePartThatIsShownIsHitTested() {
        var at: CGPoint?
        let half = CGRect(x: 200, y: 170, width: 240, height: 40)  // its top 10 points are under the toolbar
        _ = FieldVisibility.problem(frame: half, hidden: false, window: window, displays: [screen], clips: [page],
                                    hit: { at = $0; return .field })
        #expect(at == CGPoint(x: 320, y: 195))
    }
}
