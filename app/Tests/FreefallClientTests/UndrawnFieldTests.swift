import CoreGraphics
import CoreVideo
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A blacked-out field with nothing drawn under it is named in the frame's
/// metadata, so the brain can ask before typing into it (#96).
@Suite struct UndrawnFieldTests {
    /// A white 160x120 frame; `dark` rows of the field (frame pixels from the top) drawn black.
    static func frame(dark: Range<Int> = 0..<0) throws -> CVPixelBuffer {
        let pixels = try SecureFieldMaskTests.white()
        CVPixelBufferLockBaseAddress(pixels, [])
        let base = try #require(CVPixelBufferGetBaseAddress(pixels)), row = CVPixelBufferGetBytesPerRow(pixels)
        for y in dark { memset(base + y * row + 44 * 4, 0, 30 * 4) }  // inside the field, at x 44..<74
        CVPixelBufferUnlockBaseAddress(pixels, [])
        return pixels
    }

    static func sent(_ pixels: CVPixelBuffer) -> CapturedFrame? {
        var frames = [CapturedFrame]()
        let capture = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .mask([SecureFieldMaskTests.field]) }
        capture.emit(pixels, width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        return frames.first
    }

    @Test func aFieldWithNothingUnderItsBoxIsNamed() throws {
        // (-220, 45) pt, 20x12 pt -> (40, 10) px, 40x24 px, and the 2 px margin of the black box.
        let frame = try #require(Self.sent(try Self.frame()))
        #expect(frame.undrawn == [[38, 8, 44, 28]])
        #expect(frame.meta.undrawn == [[38, 8, 44, 28]])
        #expect(MaskTests.luma(frame.jpeg).px[20 * 160 + 60] < 10)  // still black in the frame
    }

    @Test func aFieldWithSomethingDrawnIsNot() throws {
        let frame = try #require(Self.sent(try Self.frame(dark: 18..<20)))
        #expect(frame.undrawn == nil && frame.meta.undrawn == nil)
    }
}
