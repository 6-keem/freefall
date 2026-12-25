import AppKit
import CoreGraphics
import FreefallCore

/// The whole text of the target app's windows (`ax.read`, supervised mode's
/// local read). Unlike the element table, texts are not capped at a name's
/// length and static text is read however many elements there are.
///
/// Privacy: the same app only; never-touch apps and password managers read as
/// blocked; password fields and everything under them are skipped; what
/// personal fields (those blacked out in frames) and filled login fields hold
/// is left out, also where another element shows it again. Each text of a web
/// page says its site, for the brain's allowed_hosts. Nothing is logged.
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
            let windows = AXNode.application(pid: app.processIdentifier).allWindows
                .filter { !PasswordManagers.matches(bundleID: app.bundleIdentifier, appName: app.localizedName, title: $0.title) }
            guard !windows.isEmpty else { return Read(blocked: true) }
            var (out, held) = walk(windows, mapping: m, until: Date().addingTimeInterval(seconds), saved: FilledLoginFields.contains)
            out.truncated = out.truncated || reads.incomplete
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
            out.texts.removeAll { item in held.contains { mentions(item.text, $0) } }
            return out
        }
    }

    private struct Step<N> {
        var node: N
        var pages: [Int] = []  // the web pages it is in, outermost first
        var around: [Int] = []  // the texts of what it is in
        var field: [String]?  // under a field that is left out: its names
    }

    /// The texts under `windows`, and what the fields left out hold (`held`):
    /// the caller drops the texts that show it again. A text around such a
    /// field that includes it (an app can name a group by all that is in it)
    /// is dropped here.
    static func walk<N: ScreenNode>(_ windows: [N], mapping m: Mapping, until end: Date,
                                    saved: (N) -> Bool) -> (read: Read, held: Set<String>) {
        var out = Read()
        var held = Set<String>(), dropped = Set<Int>()
        var pages: [(node: N, host: String?)] = [], pagesOf: [[Int]] = []
        func hold(_ value: String, around: [Int]) {
            for line in value.split(whereSeparator: \.isNewline) {
                let line = line.trimmingCharacters(in: .whitespaces)
                if line.isEmpty { continue }
                held.insert(line)
                if line.count > 1 { dropped.formUnion(around.filter { out.texts[$0].text.contains(line) }) }
            }
        }
        let display = CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
        var walk = BoundedWalk(windows.reversed().map { Step(node: $0) }, maxNodes: maxNodes)
        var chars = 0
        while chars < maxChars, Date() < end, var step = walk.next() {
            let n = step.node, role = n.role, subrole = n.subrole
            if AXSearch.isSecure(role: role, subrole: subrole) { continue }  // nothing under it either
            if let names = step.field {
                let text = n.value ?? n.title
                if role == "AXStaticText", !names.contains(text) { hold(text, around: step.around) }  // not its placeholder
            } else {
                if role == "AXWebArea" {
                    step.pages.append(pages.count)
                    pages.append((n, n.pageHost))
                }
                let hidden = SecureFieldMask.isPersonal(role: role, subrole: subrole, name: n.string) || saved(n)
                let title = n.title, label = n.label
                lazy var value = n.value ?? ""
                if let f = n.frame, case let v = f.intersection(display), v.width > 1, v.height > 1,
                   let r = AXSearch.shotRect(v, m) {
                    var seen: [String] = []
                    for text in [title, label, hidden ? "" : value] where !text.isEmpty && !seen.contains(text) {
                        seen.append(text)
                        let part = String(text.prefix(maxChars - chars))
                        if part.count < text.count { out.truncated = true }
                        chars += part.count
                        step.around.append(out.texts.count)
                        pagesOf.append(step.pages)
                        out.texts.append(AXText.Item(text: part, x: r.x, y: r.y, w: r.w, h: r.h))
                    }
                }
                if hidden {
                    hold(value, around: step.around)
                    if !value.isEmpty { continue }  // what is under it is the same text
                    step.field = [title, label, n.string("AXPlaceholderValue") ?? ""]
                }
            }
            walk.stack.append(contentsOf: n.children.reversed().map {
                Step(node: $0, pages: step.pages, around: step.around, field: step.field)
            })
        }
        out.truncated = out.truncated || walk.unfinished
        // A page that went to another site while it was read has no known host.
        let hosts = pages.map { $0.host == $0.node.pageHost ? $0.host : nil }
        for (i, inside) in pagesOf.enumerated() where !inside.isEmpty {
            let known = inside.compactMap { hosts[$0] }
            out.texts[i].hosts = known.count == inside.count ? known : []
        }
        out.texts = out.texts.enumerated().filter { !dropped.contains($0.offset) }.map(\.element)
        return (out, held)
    }

    /// `text` shows `value`: all of it, or as words of its own ("Ann" is not
    /// in "Annual"). One or two letters or digits count only as all of it.
    static func mentions(_ text: String, _ value: String) -> Bool {
        if text.trimmingCharacters(in: .whitespacesAndNewlines) == value { return true }
        guard value.count > (value.allSatisfy(\.isASCII) ? 2 : 1), let first = value.first, let last = value.last else { return false }
        func joined(_ a: Character, _ b: Character) -> Bool { [a, b].allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) } }
        var from = text.startIndex
        while let r = text.range(of: value, range: from..<text.endIndex) {
            let before = r.lowerBound > text.startIndex && joined(text[text.index(before: r.lowerBound)], first)
            let after = r.upperBound < text.endIndex && joined(last, text[r.upperBound])
            if !before && !after { return true }
            from = text.index(after: r.lowerBound)
        }
        return false
    }
}

/// What `ScreenText` reads of an element. Tests give it a page of their own.
protocol ScreenNode: ContextNode {
    var frame: CGRect? { get }
    /// The host of a web area's page.
    var pageHost: String? { get }
    func string(_ name: String) -> String?
}

extension AXNode: ScreenNode {
    var pageHost: String? {
        if let url = attr("AXURL") as? URL { return url.host?.lowercased() }
        return string("AXURL").flatMap { URL(string: $0)?.host?.lowercased() }
    }
}
