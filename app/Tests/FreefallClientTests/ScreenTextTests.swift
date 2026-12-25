import AppKit
import CoreGraphics
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `ax.read` reads nothing from an app it must not (no real window needed).
@Suite struct ScreenTextTests {
    let m = Mapping(shotW: 1000, shotH: 1000,
                    display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func noAppNoFrameOrANeverTouchAppReadsAsBlocked() {
        let app = NSRunningApplication.current
        let blocked = ScreenText.Read(blocked: true)
        #expect(ScreenText.read(of: nil, mapping: m) == blocked)
        #expect(ScreenText.read(of: app, mapping: nil) == blocked)
        guard let id = app.bundleIdentifier else { return }
        #expect(ScreenText.read(of: app, mapping: m, neverTouchBundleIDs: [id]) == blocked)
    }
}
