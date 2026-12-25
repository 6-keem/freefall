import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #68: the options reach the executor, and every step of the
/// pointer's way counts for never touch. Recording posters only.
@Suite struct InputOptionsWayTests {
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func theSessionGivesTheOptionsToTheExecutor() {
        var config = SessionConfig()
        config.inputTap = false
        config.inputOptions = InputOptions(typePerKey: true, keyIntervalMs: 50, pointerPath: true, pointerStepMs: 20)
        #expect(ClientSession(config: config).executor.inputOptions == config.inputOptions)
    }

    @Test func aWayOverANeverTouchWindowIsRefused() {
        // The pointer at the left, the point at the right, a never-touch
        // window in between: refused with the way, allowed without it.
        let stack = [StackedWindow(x: 400, y: 0, w: 100, h: 100, isTarget: false, owner: "Passwords", bundleID: "com.apple.Passwords")]
        for way in [true, false] {
            let poster = RecordingPoster()
            let e = Executor(mode: .drive, poster: poster)
            e.neverTouchBundleIDs = ["com.apple.Passwords"]
            e.windowStack = { stack }
            e.pidAtPoint = { _ in nil }
            e.pointerLocation = { (0.5, 50.5) }
            e.inputOptions = InputOptions(pointerPath: way)
            let out = e.execute(.click(x: 900, y: 50, button: .left, count: 1), mapping: m)
            if way {
                #expect(!out.ok && out.error == "never_touch_app" && poster.log.isEmpty)
            } else {
                #expect(out.ok)
            }
        }
    }
}
