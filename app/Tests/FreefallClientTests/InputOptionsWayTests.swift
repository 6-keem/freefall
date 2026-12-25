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

    /// Issue #69: a human-like way or miss that crosses a never-touch window
    /// goes again without it, so the option never refuses a line that would
    /// go without it; one the straight way crosses too is still refused.
    @Test func aHumanWayNeverRefusesALineThePlainOneWouldNot() {
        // A never-touch window just right of the point: a miss or a bow may reach it.
        let beside = [StackedWindow(x: 904, y: 0, w: 96, h: 100, isTarget: false, owner: "Passwords", bundleID: "com.apple.Passwords")]
        for seed in UInt64(0)..<60 {
            let poster = RecordingPoster()
            let e = Executor(mode: .drive, poster: poster)
            e.neverTouchBundleIDs = ["com.apple.Passwords"]
            e.windowStack = { beside }
            e.pidAtPoint = { _ in nil }
            e.pointerLocation = { (900.5, 800.5) }
            e.inputOptions = InputOptions(humanLike: true, seed: seed)
            let out = e.execute(.click(x: 900, y: 50, button: .left, count: 1), mapping: m)
            #expect(out.ok, "seed \(seed)")
            #expect(out.planned.filter { $0.kind == .mouseMove }.allSatisfy { ($0.x ?? 0) < 904 }, "seed \(seed)")
        }
        // In the way of the straight line: refused when that way is on as
        // well, allowed when the plain line has no way (it jumps there).
        let between = [StackedWindow(x: 400, y: 0, w: 100, h: 100, isTarget: false, owner: "Passwords", bundleID: "com.apple.Passwords")]
        for straight in [true, false] {
            let poster = RecordingPoster()
            let e = Executor(mode: .drive, poster: poster)
            e.neverTouchBundleIDs = ["com.apple.Passwords"]
            e.windowStack = { between }
            e.pidAtPoint = { _ in nil }
            e.pointerLocation = { (0.5, 50.5) }
            e.inputOptions = InputOptions(pointerPath: straight, humanLike: true, seed: 1)
            let out = e.execute(.click(x: 900, y: 50, button: .left, count: 1), mapping: m)
            if straight {
                #expect(!out.ok && out.error == "never_touch_app" && poster.log.isEmpty)
            } else {
                #expect(out.ok)
            }
        }
    }
}
