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
    /// Past a limit above only personal fields are looked for, to drop earlier
    /// texts that show them again. Past these too, nothing is returned.
    static let maxSearched = 60_000
    static let searchSeconds = 4.0

    public struct Read: Equatable, Sendable {
        public var texts: [AXText.Item] = []
        public var truncated = false
        public var blocked = false

        /// Leaves out the lines that show one of `held`, then what is over `maxChars`.
        mutating func leaveOut(_ held: Set<String>, maxChars: Int = ScreenText.maxChars) {
            var room = maxChars
            texts = texts.compactMap { item in
                var item = item
                let lines = item.text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
                let kept = lines.filter { line in !held.contains { mentions(String(line), $0) } }
                if kept.count < lines.count { item.text = kept.joined(separator: "\n") }
                if item.text.count > room {
                    item.text = String(item.text.prefix(room))
                    truncated = true
                }
                room -= item.text.count
                return item.text.isEmpty ? nil : item
            }
        }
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
            var (out, held, fields, unsearched) = walk(windows, mapping: m, until: Date().addingTimeInterval(seconds),
                                                       saved: FilledLoginFields.contains)
            if unsearched { return out }
            out.truncated = out.truncated || reads.incomplete
            // An app that exposes little: the text is in the picture.
            if out.texts.count < ElementReader.textThreshold, let jpeg, let recognizer {
                let rows = ElementReader.textEntries(recognizer.recognize(jpeg: jpeg, width: m.shotW, height: m.shotH),
                                                     mapping: m, pid: app.processIdentifier,
                                                     secureRects: SecureFields.rects(pid: app.processIdentifier) + fields,
                                                     windowOwner: windowOwner, limit: 1000, nameLimit: maxChars)
                out.texts += rows.compactMap { e in
                    e.info.label.map { AXText.Item(text: $0, x: e.info.x, y: e.info.y, w: e.info.w, h: e.info.h) }
                }
            }
            out.leaveOut(held)
            return out
        }
    }

    private struct Step<N> {
        var node: N
        var pages: [Int] = []  // the web pages it is in, outermost first
        var around: [Int] = []  // the texts of what it is in
        var field: [String]?  // under a field that is left out: its names
    }

    /// The texts under `windows`, what the fields left out hold (`held`: the
    /// caller drops the texts that show it again) and where those fields are.
    /// A text around such a field that includes it (an app can name a group by
    /// all that is in it) is dropped here. `unsearched`: a personal field may
    /// not have been reached, so there are no texts.
    static func walk<N: ScreenNode>(_ windows: [N], mapping m: Mapping, until end: Date,
                                    maxNodes: Int = maxNodes, maxChars: Int = maxChars, maxSearched: Int = maxSearched,
                                    saved: (N) -> Bool) -> (read: Read, held: Set<String>, fields: [CGRect], unsearched: Bool) {
        var out = Read()
        var held = Set<String>(), dropped = Set<Int>(), fields: [CGRect] = []
        var outside: [(value: String, around: [Int])] = []  // of fields in no page
        var pages: [(node: N, host: String?)] = [], pagesOf: [[Int]] = []
        func hold(_ value: String, around: [Int]) {
            for line in value.split(whereSeparator: \.isNewline) {
                let line = line.trimmingCharacters(in: .whitespaces)
                if line.isEmpty { continue }
                held.insert(line)
                if line.count > 1 { dropped.formUnion(around.filter { out.texts[$0].text.range(of: line, options: .caseInsensitive) != nil }) }
            }
        }
        let display = CGRect(x: m.display.x, y: m.display.y, width: m.display.widthPt, height: m.display.heightPt)
        var walk = BoundedWalk(windows.reversed().map { Step(node: $0) }, maxNodes: maxSearched)
        var chars = 0, seen = 0
        while Date() < end.addingTimeInterval(searchSeconds), var step = walk.next() {
            seen += 1
            if chars >= maxChars || seen > maxNodes || Date() >= end { out.truncated = true }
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
                lazy var title = n.title
                lazy var label = n.label
                lazy var value = n.value ?? ""
                if !out.truncated, let f = n.frame, case let v = f.intersection(display), v.width > 1, v.height > 1,
                   let r = AXSearch.shotRect(v, m) {
                    var seen: [String] = []
                    for text in [title, label, hidden ? "" : value] where !text.isEmpty && !seen.contains(text) {
                        seen.append(text)
                        chars += text.count
                        step.around.append(out.texts.count)
                        pagesOf.append(step.pages)
                        out.texts.append(AXText.Item(text: text, x: r.x, y: r.y, w: r.w, h: r.h))
                    }
                }
                if hidden {
                    if let f = n.frame { fields.append(f) }
                    if step.pages.isEmpty { outside.append((value, step.around)) } else { hold(value, around: step.around) }
                    if !value.isEmpty { continue }  // what is under it is the same text
                    step.field = [title, label, n.string("AXPlaceholderValue") ?? ""]
                }
            }
            walk.stack.append(contentsOf: n.children.reversed().map {
                Step(node: $0, pages: step.pages, around: step.around, field: step.field)
            })
        }
        if walk.unfinished { return (Read(truncated: true), [], [], true) }
        // A browser's address bar is named like a personal field, but the
        // address of a page that was read is not a personal value.
        for (value, around) in outside where !pages.contains(where: { isAddress(value, of: $0.host) }) {
            hold(value, around: around)
        }
        // A page that went to another site while it was read has no known host.
        let hosts = pages.map { $0.host == $0.node.pageHost ? $0.host : nil }
        for (i, inside) in pagesOf.enumerated() where !inside.isEmpty {
            let known = inside.compactMap { hosts[$0] }
            out.texts[i].hosts = known.count == inside.count ? known : []
        }
        out.texts = out.texts.enumerated().filter { !dropped.contains($0.offset) }.map(\.element)
        return (out, held, fields, false)
    }

    static func isAddress(_ value: String, of host: String?) -> Bool {
        func bare(_ h: String) -> String { h.hasPrefix("www.") ? String(h.dropFirst(4)) : h }
        guard let host, !value.contains("@"), let shown = SavedLoginFill.host(fromAddress: value) else { return false }
        return bare(shown) == bare(host)
    }

    /// `text` shows `value`: all of it, or as words of its own ("Ann" is not
    /// in "Annual"), in upper or lower case. One or two letters or digits count only as all of it.
    static func mentions(_ text: String, _ value: String) -> Bool {
        if text.trimmingCharacters(in: .whitespacesAndNewlines).caseInsensitiveCompare(value) == .orderedSame { return true }
        guard value.count > (value.allSatisfy(\.isASCII) ? 2 : 1), let first = value.first, let last = value.last else { return false }
        func joined(_ a: Character, _ b: Character) -> Bool { [a, b].allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) } }
        var from = text.startIndex
        while let r = text.range(of: value, options: .caseInsensitive, range: from..<text.endIndex) {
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
