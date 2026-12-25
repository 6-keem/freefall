import CoreGraphics

/// Whether a text field is visibly shown, from what the accessibility tree
/// gives (issue #96). The client types into, or focuses for typing, only a
/// field that passes; otherwise the line is refused with `field_not_shown`
/// and nothing is posted.
///
/// What the tree cannot tell: a web page's CSS opacity, a colour equal to the
/// background, a clip path, and a container that clips without being a scroll
/// area. The brain looks at the frame for those (unseen_field.py). A hit test
/// the app does not answer, or answers with a container of the field, leaves
/// "covered" unknown, and the field counts as not covered.
public enum FieldVisibility {
    /// Points: a field smaller than this either way cannot be seen or read.
    public static let minSide: CGFloat = 4

    public enum Hit: Equatable, Sendable {
        case field  // the field, or something inside it
        case other  // another element is on top at that point
        case unknown  // no answer, or a container of the field
    }

    /// nil when the field is shown; otherwise why not. Frames in Quartz global
    /// points. `clips`: the frames of the scroll areas and web areas around
    /// the field. `hit`: what the app has at a point.
    public static func problem(frame: CGRect, hidden: Bool, window: CGRect?, displays: [CGRect],
                               clips: [CGRect], hit: (CGPoint) -> Hit) -> String? {
        if hidden { return "the field is hidden" }
        if frame.width < minSide || frame.height < minSide { return "the field is too small to be seen" }
        func big(_ r: CGRect) -> Bool { !r.isNull && r.width >= minSide && r.height >= minSide }
        var shown = frame
        if let window {
            shown = shown.intersection(window)
            if !big(shown) { return "the field is outside its window" }
        }
        let screens = displays.map { shown.intersection($0) }.filter(big)
        guard let screen = screens.max(by: { $0.width * $0.height < $1.width * $1.height }) else {
            return "the field is off screen"
        }
        shown = screen
        for c in clips {
            shown = shown.intersection(c)
            if !big(shown) { return "the field is scrolled or clipped out of view" }
        }
        if hit(CGPoint(x: shown.midX, y: shown.midY)) == .other { return "another element covers the field" }
        return nil
    }
}
