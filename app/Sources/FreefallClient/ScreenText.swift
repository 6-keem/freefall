import AppKit
import CoreGraphics
import FreefallCore

/// The whole text of the target app's windows (`ax.read`, supervised mode's
/// local read). Unlike the element table, texts are not capped at a name's
/// length and static text is read however many elements there are.
///
/// Privacy: the same app only; never-touch apps and password managers read as
/// blocked; password fields and everything under them are skipped; the values
/// of personal and filled login fields are left out, as in the table. Nothing
/// is logged.
public enum ScreenText {
    static let maxNodes = 20_000
    static let maxChars = 200_000
    static let seconds = 10.0

    public struct Read: Equatable, Sendable {
        public var texts: [AXText.Item] = []
        public var truncated = false
        public var blocked = false
    }

    public static func read(of app: NSRunningApplication?, mapping: Mapping?, jpeg: Data? = nil,
                            recognizer: TextRecognizing? = nil, windowOwner: ((CGPoint) -> pid_t?)? = nil,
                            neverTouchBundleIDs: Set<String> = []) -> Read {
        guard let app, let m = mapping,
              !NeverTouchApps.blocksApp(bundleID: app.bundleIdentifier, ids: neverTouchBundleIDs),
              !PasswordManagers.matches(bundleID: app.bundleIdentifier, appName: app.localizedName, title: nil)
        else { return Read(blocked: true) }
        let reads = AXNode.Reads()
        return AXNode.$reads.withValue(reads) {
            var out = Read()
            let windows = AXNode.application(pid: app.processIdentifier).allWindows
                .filter { !PasswordManagers.matches(bundleID: app.bundleIdentifier, appName: app.localizedName, title: $0.title) }
            guard !windows.isEmpty else { return Read(blocked: true) }
            let display = CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
            let end = Date().addingTimeInterval(seconds)
            var walk = BoundedWalk(Array(windows.reversed()), maxNodes: maxNodes)
            var chars = 0
            while chars < maxChars, Date() < end, let n = walk.next() {
                let role = n.role, subrole = n.subrole
                if AXSearch.isSecure(role: role, subrole: subrole) { continue }  // nothing under it either
                if let f = n.frame, case let v = f.intersection(display), v.width > 1, v.height > 1,
                   let r = AXSearch.shotRect(v, m) {
                    let title = n.title, label = n.label
                    let hidden = ElementContext.isPersonal(role: role, subrole: subrole,
                                                           names: [title, label, n.identifier, n.string("AXPlaceholderValue") ?? ""])
                        || FilledLoginFields.contains(n)
                    var seen: [String] = []
                    for text in [title, label, hidden ? "" : n.value ?? ""] where !text.isEmpty && !seen.contains(text) {
                        seen.append(text)
                        let part = String(text.prefix(maxChars - chars))
                        if part.count < text.count { out.truncated = true }
                        chars += part.count
                        out.texts.append(AXText.Item(text: part, x: r.x, y: r.y, w: r.w, h: r.h))
                    }
                }
                walk.stack.append(contentsOf: n.children.reversed())
            }
            out.truncated = out.truncated || walk.unfinished || reads.incomplete
            // An app that exposes little: the text is in the picture.
            if out.texts.count < ElementReader.textThreshold, let jpeg, let recognizer {
                let rows = ElementReader.textEntries(recognizer.recognize(jpeg: jpeg, width: m.shotW, height: m.shotH),
                                                     mapping: m, pid: app.processIdentifier,
                                                     secureRects: SecureFields.rects(pid: app.processIdentifier),
                                                     windowOwner: windowOwner, limit: 1000, nameLimit: maxChars)
                out.texts += rows.compactMap { e in
                    e.info.label.map { AXText.Item(text: $0, x: e.info.x, y: e.info.y, w: e.info.w, h: e.info.h) }
                }
            }
            return out
        }
    }
}
