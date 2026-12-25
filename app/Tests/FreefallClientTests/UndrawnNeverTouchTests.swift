import CoreGraphics
import CoreVideo
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `undrawn` names no box the frame blacks out for a never-touch app, nor
/// any box of a frame blacked out whole because the window list could not be
/// read (#96): the brain learns nothing of such a window.
@Suite struct UndrawnNeverTouchTests {
    static func sent(windows: [CaptureSource.Window]?) throws -> CapturedFrame? {
        var frames = [CapturedFrame]()
        var options = CaptureOptions()
        options.neverTouchBundleIDs = ["com.example.vault"]
        let capture = ScreenCapturer(options: options, clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .mask([SecureFieldMaskTests.field]) }
        capture.screenWindows = { windows }
        capture.emit(try UndrawnFieldTests.frame(), width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        return frames.first
    }

    static func window(_ bundleID: String) -> CaptureSource.Window {
        CaptureSource.Window(pid: 42, onScreen: true, layer: 0, x: -230, y: 42, w: 40, h: 20, bundleID: bundleID)
    }

    @Test func aBoxInANeverTouchWindowIsNotNamed() throws {
        #expect(try #require(try Self.sent(windows: [Self.window("com.example.vault")])).undrawn == nil)
        #expect(try #require(try Self.sent(windows: nil)).undrawn == nil)  // the whole frame is black
    }

    @Test func aBoxInAnotherWindowStillIs() throws {
        #expect(try #require(try Self.sent(windows: [Self.window("com.example.notes")])).undrawn == [[38, 8, 44, 28]])
    }
}
