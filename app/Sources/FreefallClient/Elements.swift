import AppKit
import CoreGraphics
import FreefallCore

/// The frontmost on-screen window under a point (Quartz global points), from
/// the window server. Every layer counts, except Freefall's own windows.
public enum WindowOwnership {
    public static func frontmostOwner(at point: CGPoint,
                                      excluding own: pid_t = ProcessInfo.processInfo.processIdentifier) -> pid_t? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] else { return nil }
        for w in list {
            guard let owner = w[kCGWindowOwnerPID as String] as? pid_t, owner != own,
                  ((w[kCGWindowAlpha as String] as? Double) ?? 1) > 0,
                  let b = w[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b), r.width > 0, r.height > 0, r.contains(point) else { continue }
            return owner
        }
        return nil
    }
}

/// A recognized-text row: a box in frame pixels. There is no AX handle to
/// re-read; the box is clicked directly.
public struct TextTarget: Equatable, Sendable {
    public var x: Int
    public var y: Int
    public var w: Int
    public var h: Int
    public init(x: Int, y: Int, w: Int, h: Int) {
        self.x = x
        self.y = y
        self.w = w
        self.h = h
    }
}

public enum ElementTarget {
    case ax(AXNode)
    case text(TextTarget)
}

/// Reads the target app's element table (`ax.elements`) with the same walk
/// `ax.query` uses (`AXSearch`), and re-reads one element before acting.
/// When the app exposes few AX elements, on-device text recognition adds
/// `source: "text"` rows from the same frame; boxes overlapping a secure
/// field are dropped.
///
/// Privacy: only the app the capture is bound to (pid plus start time) is
/// read, never another app; password fields are listed by role and frame
/// only and nothing under them is read; elements whose top-left is not on the frame are skipped.
public enum ElementReader {
    /// Roles the model acts on directly (listed first).
    static let actionable: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union(["AXCell", "AXRow", "AXSecureTextField"])
    /// Recognize frame text only when AX exposes fewer elements than this.
    public static let textThreshold = 10

    static let snapshotAttributes = [kAXRoleAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXTitleAttribute,
                                     kAXDescriptionAttribute, "AXPlaceholderValue", kAXIdentifierAttribute, kAXEnabledAttribute]

    /// What an element is now, in one batched read (no value: typing into a
    /// field does not make it stale).
    public static func snapshot(_ n: AXNode) -> ElementSnapshot? {
        snapshot(values: n.attrs(snapshotAttributes), pid: n.pid)
    }

    static func snapshot(values v: [CFTypeRef?], pid: pid_t) -> ElementSnapshot? {
        let role = AXNode.text(v[0]) ?? ""
        guard !role.isEmpty, let f = AXNode.rect(position: v[1], size: v[2]) else { return nil }  // gone, or not on screen
        let name = (3...6).map { AXNode.text(v[$0]) ?? "" }.joined(separator: "\u{1F}")
        return ElementSnapshot(role: role, name: name, frame: [Double(f.minX), Double(f.minY), Double(f.width), Double(f.height)],
                               enabled: (v[7] as? Bool) ?? true, pid: pid)
    }

    /// The numbered table for one frame: AX entries first, then (when enabled
    /// and AX exposes fewer than `textThreshold` entries) recognized text rows,
    /// at most `limit`. Never-touch apps list nothing, fail closed when
    /// ownership is unknown. `truncated`: some of the app was not listed,
    /// because of a cap or because the app did not answer in time.
    /// `keep` drops elements before they are numbered (whole-screen tables:
    /// ScreenTableFilter).
    /// `menuOpener`: the page's menu button whose press opened its menu (AXSearch.collect).
    public static func table(of app: NSRunningApplication?, mapping: Mapping?, jpeg: Data? = nil,
                             recognizer: TextRecognizing? = nil, windowOwner: ((CGPoint) -> pid_t?)? = nil,
                             limit: Int = ElementOrdering.defaultLimit, neverTouchBundleIDs: Set<String> = [],
                             keep: ((ElementSnapshot, AXElementInfo) -> Bool)? = nil, menuOpener: AXNode? = nil)
        -> (entries: [ElementEntry<ElementTarget>], truncated: Bool, textMs: Double?)
    {
        if NeverTouchApps.blocksApp(bundleID: app?.bundleIdentifier, ids: neverTouchBundleIDs) {
            return ([], false, nil)
        }
        let reads = AXNode.Reads()
        var (entries, wasCut): ([ElementEntry<ElementTarget>], Bool) = AXNode.$reads.withValue(reads) {
            let (_, found, cut) = AXSearch.collect(of: app, mapping: mapping, limit: limit * 3, maxNodes: 4000,
                                                   neverTouchBundleIDs: neverTouchBundleIDs, menuOpener: menuOpener)
            var lastRow: (node: AXNode, text: String)?  // a row's controls are listed one after another
            return (found.compactMap { node, info, dialog, row in
                guard let snap = snapshot(node) else { return nil }
                if let keep, !keep(snap, info) { return nil }
                var entry = ElementEntry(info: info, actionable: actionable.contains(info.role), snapshot: snap, ref: ElementTarget.ax(node))
                guard entry.actionable, dialog != nil || row != nil else { return entry }
                if let row, lastRow.map({ CFEqual($0.node.element, row.element) }) != true {
                    lastRow = (row, ElementContext.rowText(of: row))
                }
                let around = ElementSurroundings(dialog: dialog.map { ($0, info.dialog ?? "") }, row: row == nil ? nil : lastRow,
                                                 readAt: ProcessInfo.processInfo.systemUptime)
                entry.row = around.row?.text
                entry.recheck = { around.changed(answers: $0, now: ProcessInfo.processInfo.systemUptime) }
                return entry
            }, cut)
        }
        wasCut = wasCut || reads.incomplete
        var textMs: Double?
        if entries.count < textThreshold, let m = mapping, let jpeg, let recognizer, let pid = app?.processIdentifier {
            let t0 = Date()
            let foundText = recognizer.recognize(jpeg: jpeg, width: m.shotW, height: m.shotH)
            textMs = Date().timeIntervalSince(t0) * 1000
            entries += textEntries(foundText, mapping: m, pid: pid, secureRects: SecureFields.rects(pid: pid),
                                   windowOwner: windowOwner)
        }
        let (numbered, cut) = ElementOrdering.numbered(entries, limit: limit)
        return (numbered, cut || wasCut, textMs)
    }

    /// Turn recognized lines into table rows: clamp boxes to the frame, map
    /// them to global points, and drop any box intersecting a secure field.
    public static func textEntries(_ found: [RecognizedText], mapping m: Mapping, pid: pid_t, secureRects: [CGRect],
                                   windowOwner: ((CGPoint) -> pid_t?)? = nil,
                                   limit: Int = TextRecognition.maxRows,
                                   nameLimit: Int = ElementContext.nameLimit) -> [ElementEntry<ElementTarget>] {
        var out: [ElementEntry<ElementTarget>] = []
        for row in TextRecognition.rows(found, width: m.shotW, height: m.shotH, limit: limit) {
            let x0 = max(0, Int(row.rect.minX.rounded(.down)))
            let y0 = max(0, Int(row.rect.minY.rounded(.down)))
            let x1 = min(m.shotW, Int(row.rect.maxX.rounded(.up)))
            let y1 = min(m.shotH, Int(row.rect.maxY.rounded(.up)))
            guard x1 > x0, y1 > y0 else { continue }
            let w = x1 - x0, h = y1 - y0
            let global = m.globalRect(x: x0, y: y0, w: w, h: h)
            guard !secureRects.contains(where: { $0.intersects(global) }) else { continue }
            // Whole-screen capture: text in another app's frontmost window is
            // that app's, not the target app's. Freefall's own windows are
            // skipped by WindowOwnership; in Private mode the frame is the target.
            if let windowOwner, windowOwner(CGPoint(x: global.midX, y: global.midY)) != pid { continue }
            let name = String(row.text.prefix(nameLimit))
            let info = AXElementInfo(role: "text", label: name, x: x0, y: y0, w: w, h: h, source: "text")
            let snap = ElementSnapshot(role: "text", name: name,
                                       frame: [Double(global.minX), Double(global.minY), Double(global.width), Double(global.height)],
                                       enabled: true, pid: pid)
            out.append(ElementEntry(info: info, actionable: true, snapshot: snap,
                                    ref: .text(TextTarget(x: x0, y: y0, w: w, h: h))))
        }
        return out
    }
}
