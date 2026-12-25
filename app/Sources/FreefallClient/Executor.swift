import AppKit
import ApplicationServices
import Foundation
import FreefallCore
import LocalAuthentication

/// What happened when one command ran.
public struct ExecOutcome: Sendable {
    public var ok: Bool
    public var error: String?
    /// How it was done: "ax-press", "ax-focus", "ax-insert", "ax-value", "ax-confirm", "pid-events",
    /// "hid-events", "dry-run", "virtual", "noop".
    public var via: String
    /// Session-clock time when the OS event (or AX call) was issued.
    public var postedAt: Double?
    /// AX read-back and other facts for `computer.command.results.observed`.
    public var observed: [String: String]
    /// The OS events this command maps to (always filled, also in dry-run).
    public var planned: [OSEvent]
    /// Global point the companion should fly to, if any.
    public var cursor: CGPoint?
    /// For the user only (client log, pill), never sent to the brain: may
    /// name other apps, e.g. "Blocked by Slack".
    public var localNote: String?
    /// `point #N`: the element's frame now (global points), for the overlay.
    /// Local only, never sent.
    public var area: CGRect?

    public init(ok: Bool, error: String? = nil, via: String, postedAt: Double? = nil, observed: [String: String] = [:],
                planned: [OSEvent] = [], cursor: CGPoint? = nil)
    {
        self.ok = ok
        self.error = error
        self.via = via
        self.postedAt = postedAt
        self.observed = observed
        self.planned = planned
        self.cursor = cursor
    }

    public var observedJSON: JSONValue {
        var o: [String: JSONValue] = ["via": .string(via)]
        for (k, v) in observed { o[k] = .string(v) }
        return .object(o)
    }
}

/// Runs parsed commands in one of three modes.
///
/// * dry-run: plans OS events, posts nothing.
/// * background: AX first (press, focus, insert text, confirm), else
///   `CGEventPostToPid` to the target app; the real pointer never moves.
/// * drive: real `CGEventPost` to the HID stream (moves the pointer).
///
/// Tracks held keys and buttons and releases them on stop, NACK or crash.
/// Every posted event carries `Freefall.eventTag`.
public final class Executor {
    public var mode: InputMode
    /// App name or bundle id to aim background input at; nil = the app under the point.
    public var targetApp: String?
    /// Bundle ids of apps the user chose to never touch: any acting line
    /// whose point, topmost window, target app or element owner belongs to
    /// one is refused with `never_touch_app`, in every mode.
    public var neverTouchBundleIDs: Set<String> = []
    /// Bundle id of the process under a pid; replaceable in tests.
    public var bundleIDForPID: (pid_t) -> String? = { pid in
        NSRunningApplication(processIdentifier: pid)?.bundleIdentifier
    }
    /// Bundle id of the app named or identified by `targetApp`'s spelling; replaceable in tests.
    public var bundleIDForTarget: (String) -> String? = { name in
        if let pid = Int32(name) { return NSRunningApplication(processIdentifier: pid)?.bundleIdentifier }
        return Apps.find(name)?.bundleIdentifier
    }
    /// Bundle id of the app bundle at a path; replaceable in tests.
    public var bundleIDAtPath: (String) -> String? = { path in
        let url = URL(fileURLWithPath: path).standardizedFileURL
        if let id = Bundle(url: url)?.bundleIdentifier { return id }
        return NSWorkspace.shared.runningApplications.first {
            $0.bundleURL?.standardizedFileURL.path == url.path
        }?.bundleIdentifier
    }
    public let poster: EventPoster
    public let clock: SessionClock
    public private(set) var held = HeldState()
    /// Where the last posted pointer event went, and where the held mouse
    /// button went down (global points). A stop lets go there, not over
    /// whatever the pointer was dragged onto.
    var lastPoint: CGPoint?
    public private(set) var pressedAt: CGPoint?
    /// Our own pid, never targeted.
    let ownPID = ProcessInfo.processInfo.processIdentifier
    /// Where the last pid-targeted command went (keyboard follows the last click).
    public private(set) var lastPID: pid_t?
    /// Background mode tries AX before events. Off = always CGEventPostToPid.
    public var preferAX = true
    /// Settings > Input: one key at a time, the pointer through the way, human-like input. Off by default.
    public var inputOptions = InputOptions()
    /// The options that apply in this mode: per-key typing in Background and
    /// Drive, the pointer's way and human-like input in Drive only (Background
    /// never moves the pointer).
    var planOptions: InputOptions {
        var o = inputOptions
        if mode != .background && mode != .drive { o.typePerKey = false }
        if mode != .drive { o.pointerPath = false; o.humanLike = false }
        return o
    }
    /// OS events actually posted (not planned), for proofs and tests.
    public private(set) var postedCount = 0
    /// Element focused by the last background click, used by `type`.
    var lastFocused: AXNode?
    /// Only the next command can use a verified background Cmd+A.
    private(set) var selectedAll: SelectedAll?
    /// Drive mode with a target app refuses clicks that would land on another
    /// app's window. Sessions set this from the capture mode: on in Private
    /// mode, off when the whole screen is shared (the agent may act on any window).
    public var restrictClicksToTarget = true
    /// Drive mode with a target app: every on-screen window that can take the
    /// click now, front to back, marked when the target owns it; nil when the
    /// target is not running. Replaceable in tests.
    public lazy var windowStack: () -> [StackedWindow]? = { [unowned self] in
        var targetPID: pid_t = -1
        if let name = self.targetApp {
            guard let pid = Apps.find(name)?.processIdentifier else { return nil }
            targetPID = pid
        }
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return nil  // unreadable window list: fail closed
        }
        let own = OwnWindows.snapshot()
        return Self.clickStack(info, target: targetPID, own: self.ownPID, ownClickThrough: own.clickThrough,
                               ownTakingClicks: own.takingClicks, pointer: self.pointerLocation(),
                               dockPids: Self.dockPids, displays: Self.displayBounds, bundleID: self.bundleIDForPID)
    }

    /// The windows a HID click can land on, front to back, from
    /// CGWindowListCopyWindowInfo rows (already front to back, all layers):
    /// floating panels, banners, menus and popovers count like any window, so
    /// another app's on top of the target blocks the point. The Dock's
    /// display-covering background window is skipped (`dockPids` +
    /// `displays`): no click lands on it, a real click passes through to the
    /// window behind (#2693). Rows with alpha 0 are dropped, and so is the
    /// mouse pointer: macOS 27 lists it as a pointer-sized Window Server
    /// window, which would block every click where the pointer already is. A
    /// row counts as the pointer only when it is at the cursor level, owned
    /// by the real WindowServer process (`windowServer`, by pid: any app may
    /// name its process "Window Server"), at most `pointerMaxSide` on each
    /// side, and contains `pointer` (Quartz global points); with no pointer or
    /// no WindowServer pid, no row is dropped as the pointer. Freefall's own
    /// windows are dropped only when they ignore mouse events
    /// (`ownClickThrough`, by window number), and the parts of those that
    /// still take clicks (`ownTakingClicks`, Quartz global points) go on top
    /// as blocking.
    static func clickStack(_ info: [[String: Any]], target pid: pid_t, own: pid_t,
                           ownClickThrough: Set<Int>, ownTakingClicks: [CGRect],
                           pointer: (x: Double, y: Double)? = nil,
                           windowServer: pid_t? = WindowServerProcess.pid,
                           dockPids: Set<pid_t> = [], displays: [CGRect] = [],
                           bundleID: (pid_t) -> String? = { NSRunningApplication(processIdentifier: $0)?.bundleIdentifier }) -> [StackedWindow] {
        let ownBundle = Bundle.main.bundleIdentifier ?? "ai.freefall.app"
        var out = ownTakingClicks.map {
            StackedWindow(x: Double($0.minX), y: Double($0.minY), w: Double($0.width), h: Double($0.height), isTarget: false,
                          owner: "Freefall", bundleID: ownBundle)
        }
        for w in info {
            guard let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { continue }
            if let a = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, a <= 0 { continue }
            let ownerPID = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value
            if let pointer, let windowServer, ownerPID == windowServer,
               (w[kCGWindowLayer as String] as? NSNumber)?.int32Value == CGWindowLevelForKey(.cursorWindow),
               let x = b["X"], let y = b["Y"], let bw = b["Width"], let bh = b["Height"],
               bw <= pointerMaxSide, bh <= pointerMaxSide,
               CGRect(x: x, y: y, width: bw, height: bh).insetBy(dx: -0.5, dy: -0.5)
                   .contains(CGPoint(x: pointer.x, y: pointer.y)) { continue }
            if let ownerPID, dockPids.contains(ownerPID), Self.coversEveryDisplay(b, displays) { continue }
            if ownerPID == own, let n = (w[kCGWindowNumber as String] as? NSNumber)?.intValue, ownClickThrough.contains(n) { continue }
            let layer = (w[kCGWindowLayer as String] as? Int) ?? 0
            out.append(StackedWindow(x: Double(b["X"] ?? 0), y: Double(b["Y"] ?? 0), w: Double(b["Width"] ?? 0), h: Double(b["Height"] ?? 0),
                                     isTarget: ownerPID == pid && ownerPID != own, owner: w[kCGWindowOwnerName as String] as? String,
                                     bundleID: ownerPID.flatMap(bundleID), layer: layer))
        }
        return out
    }

    /// A window's CGWindowList bounds cover a whole display.
    static func coversDisplay(_ b: [String: CGFloat], _ d: CGRect) -> Bool {
        let x = b["X"] ?? 0, y = b["Y"] ?? 0
        return x <= d.minX && y <= d.minY && x + (b["Width"] ?? 0) >= d.maxX && y + (b["Height"] ?? 0) >= d.maxY
    }

    /// The Dock background shape the pass-through skips: a window covering
    /// every display it touches. A Dock window spanning a second display
    /// while covering only part of the clicked one still blocks there (#2693).
    static func coversEveryDisplay(_ b: [String: CGFloat], _ displays: [CGRect]) -> Bool {
        guard !displays.isEmpty else { return false }
        let x = b["X"] ?? 0, y = b["Y"] ?? 0
        let rect = CGRect(x: x, y: y, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
        let touched = displays.filter { rect.intersects($0) }
        return !touched.isEmpty && touched.allSatisfy { coversDisplay(b, $0) }
    }

    /// Pids of the Dock process: its per-display background window never
    /// takes a click, the visible Dock strip and Dock menus do.
    static var dockPids: Set<pid_t> {
        Set(NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.dock").map(\.processIdentifier))
    }

    /// Global bounds of every active display.
    static var displayBounds: [CGRect] {
        var ids = [CGDirectDisplayID](repeating: 0, count: 16)
        var count: UInt32 = 0
        guard CGGetActiveDisplayList(UInt32(ids.count), &ids, &count) == .success else { return [] }
        return (0..<Int(count)).map { CGDisplayBounds(ids[$0]) }
    }
    /// The largest side a pointer row may have, so a larger window at the
    /// cursor level still blocks.
    static let pointerMaxSide: CGFloat = 256
    /// The `off_target_window` error line for the brain, plus a note for the
    /// user only. Another app's name never goes to the brain or a model: the
    /// error says just "blocked by another app's window", and the owner's name
    /// (kCGWindowOwnerName; "Window Server" for the menu bar) goes into the
    /// local note for the client log and the pill.
    static func offTarget(app: String, blocker: StackedWindow?) -> (error: String, localNote: String?) {
        guard let blocker else {
            return ("off_target_window: that point is not on a visible part of \(app)'s windows (a gap or the border "
                + "around them); aim inside a visible part of the app", nil)
        }
        let name = blocker.owner.flatMap { $0.isEmpty ? nil : $0 }
        return ("off_target_window: blocked by another app's window", name.map { "Blocked by \($0)" } ?? "Blocked by another window")
    }

    /// The real pointer (Quartz points), where a press without a point lands.
    public var pointerLocation: () -> (x: Double, y: Double) = {
        let p = CGEvent(source: nil)?.location ?? .zero
        return (Double(p.x), Double(p.y))
    }

    /// The frontmost app's pid: where drive-mode key events land.
    public var frontmostPID: () -> pid_t? = { Apps.frontmost?.processIdentifier }
    /// Running pid for a target app name/bundle id. Replaceable in tests.
    public var appPID: (String) -> pid_t? = { Apps.find($0)?.processIdentifier }
    /// Saved-login: user presence, protected Keychain lookup, target app
    /// identity/page URL context and fillable form. Replaceable in tests.
    public var loginAuthorize: (String) -> LoginAuthorization = { LoginPresence.authorize(reason: $0) }
    public var loginLookup: (String, LAContext?) -> SavedLogin? = { SavedLogins.load(name: $0, context: $1) }
    public var loginContext: (pid_t) -> SavedLoginContext? = { SavedLoginContext.current(pid: $0) }
    public var loginForm: (pid_t) -> LoginFillForm? = { LoginFillForm.live(pid: $0) }
    /// Called with the filled form so frames can redact its fields.
    public var loginFilled: (LoginFillForm) -> Void = { _ in }
    /// Esc twice / stop: abort a fill or presence prompt in progress.
    public var isCancelled: () -> Bool = { false }
    public var cancelLogin: () -> Void = { LoginPresence.cancel() }
    /// Private mode: only the capture-bound process may be filled.
    public var privateMode = false
    /// Asks macOS to bring a process to the front. The accessibility request
    /// is the fallback: macOS may decline `activate` from an app that is not
    /// active itself.
    var bringForward: (pid_t) -> Void = { pid in
        if NSRunningApplication(processIdentifier: pid)?.activate() != true {
            _ = AXNode.application(pid: pid).set(kAXFrontmostAttribute, kCFBooleanTrue)
        }
    }
    /// The process's window under a global point.
    var windowUnder: (pid_t, CGPoint) -> CGWindowID? = { CGEventPoster.windowID(pid: $0, at: $1) }
    /// Private mode: the process instance capture is bound to (the app the
    /// user shares). The session sets it; nil falls back to the target app
    /// by name, taken once per command.
    public var boundTarget: () -> ProcessIdentity? = { nil }
    /// The process instance is still the one running under its pid.
    public var targetAlive: (ProcessIdentity) -> Bool = { ProcessIdentity.stillBound($0, current: ProcessIdentity.of($0.pid)) }

    func keyTarget() -> ProcessIdentity? {
        if let bound = boundTarget() { return bound }
        return targetApp.flatMap { Apps.find($0)?.processIdentifier }.flatMap { ProcessIdentity.of($0) }
    }

    struct TargetLeftFront: Error {}
    /// A stop or the person's input came while events were going out.
    struct Stopped: Error, CustomStringConvertible { var description: String { "stopped" } }
    /// Keys refused before they are posted; `message` is the outcome's error.
    struct RefusedKeys: Error { let message: String }
    static let sessionChordRefused = "bad_command: system chord (lock, log out or Force Quit) is never sent"
    static let appOnlyChordRefused = "bad_command: system shortcut (app search, app switcher, screenshot, Dock, "
        + "VoiceOver or a focus key) is not sent while keys go only to the shared app"
    static let modifiedTypeRefused = "bad_command: text is not typed while cmd or control is held (it would run "
        + "shortcuts); release them first"
    /// Chords loginwindow handles even when posted to one process (control+cmd+q
    /// posted to one pid locked a Mac): refused in every acting mode.
    static let sessionChords: [Set<String>] = [
        ["control", "cmd", "q"], ["cmd", "shift", "q"], ["cmd", "option", "shift", "q"],
        ["cmd", "option", "escape"], ["cmd", "option", "shift", "escape"],
    ]
    /// System shortcuts refused where keys go only to the shared app (Private
    /// Drive, Background), whether or not posting to a process reaches the
    /// system: app search, the app switcher, screenshots, the Dock, VoiceOver
    /// and the keyboard focus keys (menu bar, Dock, status menus).
    static let appOnlyChords: [Set<String>] = [
        ["cmd", "space"], ["cmd", "option", "space"], ["cmd", "tab"], ["cmd", "shift", "tab"],
        ["cmd", "option", "d"], ["cmd", "f5"], ["cmd", "option", "f5"],
        ["control", "f2"], ["control", "f3"], ["control", "f8"],
    ] + ["3", "4", "5"].flatMap { k -> [Set<String>] in [["cmd", "shift", k], ["cmd", "shift", "control", k]] }
    /// The chord as compared: names normalized, right-hand modifiers as left,
    /// fn and globe dropped (only control, cmd, option, shift and the main key count).
    static func chordKeys(_ keys: [String]) -> Set<String> {
        Set(keys.compactMap { name in
            let k = Keys.normalize(name) ?? name.lowercased()
            let base = k.hasPrefix("right") && k != "right" ? String(k.dropFirst(5)) : k
            return base == "fn" || base == "globe" ? nil : base
        })
    }
    /// Why these keys down together are never sent, or nil.
    static func refusedChord(_ keys: [String], appOnly: Bool) -> String? {
        let set = chordKeys(keys)
        if sessionChords.contains(set) { return sessionChordRefused }
        return appOnly && appOnlyChords.contains(set) ? appOnlyChordRefused : nil
    }
    static func isSessionChord(_ keys: [String]) -> Bool { sessionChords.contains(chordKeys(keys)) }
    /// Keys go only to the shared app: Private Drive and Background.
    var keysStayInApp: Bool { mode == .background || (mode == .drive && targetApp != nil && restrictClicksToTarget) }
    /// cmd or control is down, so typed text would run shortcuts.
    var shortcutModifierHeld: Bool { !Self.chordKeys(held.keys).isDisjoint(with: ["cmd", "control"]) }
    static let shortcutFlags = (Keys.modifierFlags["cmd"] ?? 0) | (Keys.modifierFlags["control"] ?? 0)
    /// Private Drive: the shared app's pid once keys went to it.
    private(set) var keyPID: pid_t?
    static func isKey(_ e: OSEvent) -> Bool { e.kind == .keyDown || e.kind == .keyUp || e.kind == .unicode }
    static let keysOffTarget = "target_not_front: the shared app is not in front; keys would reach another app"
    static let pressOffTarget = "target_not_front: the shared app did not come to the front; nothing was clicked"
    static let targetChanged = "target_changed: the shared app left the front while typing; stopped and released held keys"
    /// The app owning the on-screen window under a point (fallback when no
    /// window stack is available). Replaceable in tests.
    public lazy var pidAtPoint: (CGPoint) -> pid_t? = { [unowned self] p in
        Apps.pidAt(p, excluding: [self.ownPID])
    }
    /// How long drive mode waits for the target to come forward after a click.
    public var frontmostWait: Double = 0.5
    /// How long a click waits for Freefall's own status pill to let it through.
    var pillWait: Double = 0.15
    /// How long `axType` polls `AXValue` after an AX write returns success, so
    /// asynchronous AX trees (Chromium/Electron `contenteditable`) settle before
    /// falling back to key events (which would otherwise insert a duplicate copy).
    public var axTypeSettleTimeout: Double = 0.2
    var axTypeSleep: (useconds_t) -> Void = { usleep($0) }

    public init(mode: InputMode, targetApp: String? = nil, poster: EventPoster? = nil, clock: SessionClock = SessionClock(),
                neverTouchBundleIDs: Set<String> = [])
    {
        self.mode = mode
        self.targetApp = targetApp
        self.neverTouchBundleIDs = neverTouchBundleIDs
        // Dry-run and Guide never get a poster that can reach the OS.
        self.poster = poster ?? (mode == .dryRun || mode == .guide ? RecordingPoster() : CGEventPoster())
        self.clock = clock
    }

    public var inputBackend: String {
        switch mode {
        case .dryRun, .guide: return "none"
        case .background: return "ax+pid"
        case .drive: return "cgevent"
        }
    }

    /// Guide mode's refusal, for every command that is not guide-safe.
    public static let guideRefusal = "guide_mode: Guide never acts; point, circle or say instead"

    // MARK: - Never touch

    var hasNeverTouch: Bool { NeverTouchApps.isActive(neverTouchBundleIDs) }

    func neverTouch(_ bundleID: String?) -> Bool {
        NeverTouchApps.matches(bundleID: bundleID, ids: neverTouchBundleIDs)
    }

    /// True when the pid belongs to a never-touch app. While the list is
    /// active, an unknown owner (missing pid or unresolved bundle id) fails
    /// closed too: we never post input to an app we cannot identify.
    func pidIsNeverTouch(_ pid: pid_t?) -> Bool {
        guard hasNeverTouch else { return false }
        guard let pid else { return true }
        guard let id = bundleIDForPID(pid), !NeverTouchApps.normalize(id).isEmpty else { return true }
        return neverTouch(id)
    }

    func targetIsNeverTouch() -> Bool {
        guard hasNeverTouch, let target = targetApp else { return false }
        if NeverTouchApps.blocksTarget(targetApp: target, bundleID: bundleIDForTarget(target), ids: neverTouchBundleIDs) {
            return true
        }
        if let pid = Int32(target), pidIsNeverTouch(pid) { return true }
        if let app = Apps.find(target), pidIsNeverTouch(app.processIdentifier) { return true }
        return false
    }

    /// True when a window belongs to a never-touch app. While the list is
    /// active, an unknown owner fails closed for normal app windows (layer 0),
    /// but macOS's own menu bar / Window Server chrome (system chrome owners
    /// and non-normal layers) is allowed through.
    func windowIsNeverTouch(_ w: StackedWindow) -> Bool {
        guard hasNeverTouch else { return false }
        if let id = w.bundleID, !NeverTouchApps.normalize(id).isEmpty {
            return neverTouch(id)
        }
        if CaptureSource.isSystemChrome(owner: w.owner, layer: w.layer) { return false }
        return true
    }

    /// Commands that could act on or read an app. Speech, bookkeeping, waits,
    /// overlay-only drawing and releases (so held input can always be let go)
    /// are never refused here.
    static func touchesApps(_ cmd: Command) -> Bool {
        switch cmd {
        case .say, .done, .note, .taskAdd, .taskActivate, .taskDone, .wait,
             .release, .releaseMouse,
             .pointAt, .pointElement, .draw, .clearInk:
            return false
        default:
            return true
        }
    }

    /// True when this action would reach a never-touch app: its configured
    /// target app, any window under a point it presses or scrolls (not only
    /// the topmost Dock/floating/Freefall overlay), the app that would
    /// actually receive the event, or the app that would receive keyboard
    /// input. Unknown owners fail closed while the list is active.
    func neverTouchRefusal(cmd: Command, planned: [OSEvent], cursor: CGPoint?) -> Bool {
        guard hasNeverTouch else { return false }
        if targetIsNeverTouch() { return true }
        var points: [CGPoint] = []
        if let c = cursor, cmd.point != nil { points.append(c) }
        for e in planned {
            switch e.kind {
            case .mouseMove, .mouseDown, .mouseUp, .mouseDrag, .scroll:
                if let x = e.x, let y = e.y { points.append(CGPoint(x: x, y: y)) }
            default:
                break
            }
        }
        // holdMouse presses at the real pointer without a planned point.
        if planned.contains(where: { $0.kind == .mouseDown && ($0.x == nil || $0.y == nil) }) {
            let p = pointerLocation()
            points.append(CGPoint(x: p.x, y: p.y))
        }
        if !points.isEmpty {
            for p in points {
                // An unreadable window list must not let input through. A
                // configured target that is not running has no target window
                // at all: let the normal no_target_app path report it.
                guard let stack = windowStack() else {
                    if let target = targetApp, Apps.find(target) == nil { return false }
                    return true
                }
                let x = Double(p.x), y = Double(p.y)
                // Every on-screen window under the point counts: an overlay
                // (Dock, floating panel, Freefall pill/popover) on top of a
                // listed window must not hide it.
                for w in stack where w.contains(x, y) {
                    if windowIsNeverTouch(w) { return true }
                }
                // Also check the app that will actually receive the event:
                // the resolved background target, and the normal-layer window
                // under the point for drive input. Not targetPID in Drive: with
                // no window there it is the app in front, which a click at the
                // point does not reach.
                if mode != .drive, let pid = targetPID(at: p), pidIsNeverTouch(pid) { return true }
                if let pid = pidAtPoint(p), pidIsNeverTouch(pid) { return true }
            }
        } else if let pid = targetPID(at: nil) {
            if pidIsNeverTouch(pid) { return true }
        }
        // No target app to resolve (no targetApp, lastPID or other frontmost):
        // let the normal no_target_app path handle it.
        // (No return here: a point-less command with no target falls through.)
        let hasKeyEvent = planned.contains { $0.kind == .keyDown || $0.kind == .keyUp }
        if mode == .drive, (points.isEmpty || hasKeyEvent), pidIsNeverTouch(frontmostPID()) { return true }
        return false
    }

    // MARK: - Target resolution

    public func targetPID(at point: CGPoint?) -> pid_t? {
        if let name = targetApp {
            return appPID(name)
        }
        if let p = point, let pid = pidAtPoint(p) { return pid }
        if let path = launchingPath {
            // A Background `open` of an app still launching: its keys wait for
            // it, and never go to the app used before or the one in front.
            guard let pid = waitRunning(path) else { return nil }
            launchingPath = nil
            lastPID = pid
            return pid
        }
        if let last = lastPID { return last }
        if let f = frontmostPID(), f != ownPID { return f }
        return nil
    }

    // MARK: - Execute

    /// Marks the time this executor acts, so nothing it posts can approve
    /// the confirmation pill.
    var injected = InjectedInput.shared

    /// Runs `cmd`, then checks typed text: the focused field is read back and
    /// `observed.typed_match` says "match" or "mismatch", never the value.
    /// Nothing is added when the field cannot be read (a password field, no
    /// focus, no Accessibility): the brain records the step as unchecked.
    ///
    /// `confirmed`: the user said yes to this line (`WireCommand.confirmed`).
    /// Without it, typing into a password field is refused (`secure_field`).
    public func execute(_ cmd: Command, mapping: Mapping?, confirmed: Bool = false) -> ExecOutcome {
        noteTyping(cmd)
        defer { noteTyping(cmd) }  // where the keys ended up, too
        var out = executeUnchecked(cmd, mapping: mapping, confirmed: confirmed)
        guard out.ok, mode != .dryRun, mode != .guide, case .type(let text) = cmd else { return out }
        // How it was typed, when one key at a time is on.
        if planOptions.typePerKey || planOptions.humanLike {
            if !planOptions.typesPerKey(text) {
                out.observed["typing"] = "input_method"
            } else if out.via == "pid-events" || out.via == "hid-events" {
                out.observed["typing"] = "per_key"
            }
        }
        guard out.observed["typed_match"] == nil else { return out }
        if let m = readBack(text) { out.observed["typed_match"] = m }
        return out
    }

    /// "match" once the focused text field holds `text` (polled up to the
    /// settle timeout, keys take a moment), "mismatch" when it is readable
    /// and never does, nil when it cannot be read.
    /// The focused text field's value in the app keys went to. Replaceable in tests.
    lazy var readFocusedValue: () -> String? = { [unowned self] in
        guard let pid = self.targetPID(at: nil) ?? NSWorkspace.shared.frontmostApplication?.processIdentifier
        else { return nil }
        let app = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(app.element, 0.1)
        guard let f = app.focused, f.isText, !f.isSecure else { return nil }
        return f.value
    }

    /// Answers are registered (FieldAnswers): the fields this executor types
    /// into are noted, and never compared with them.
    public var notesTyping = false
    /// The focused element of the app keys go to. Replaceable in tests.
    lazy var focusedForTyping: () -> (pid: pid_t, node: AXNode?)? = { [unowned self] in
        guard let pid = self.mode == .drive ? self.frontmostPID() : self.targetPID(at: nil) else { return nil }
        let app = AXNode.application(pid: pid)
        AXUIElementSetMessagingTimeout(app.element, 0.1)
        return (pid, app.focused)
    }

    func noteTyping(_ cmd: Command) {
        guard notesTyping, mode == .drive || mode == .background, TypedFields.changesText(cmd, held: held.names) else { return }
        guard let at = focusedForTyping() else { return }
        if let focused = at.node { TypedFields.add(focused) }
        // A Tab in the text goes on to fields nobody sees here.
        var tabbed = false
        if case .type(let text) = cmd { tabbed = text.contains("\t") }
        if case .typeElement(_, let text) = cmd { tabbed = text.contains("\t") }
        if tabbed || at.node == nil { TypedFields.add(pid: at.pid) }
    }

    func readBack(_ text: String) -> String? {
        let want = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !want.isEmpty else { return nil }
        var readable = false
        let maxPolls = max(1, Int((axTypeSettleTimeout * 1000 / 10).rounded()))
        for attempt in 0...maxPolls {
            if let v = readFocusedValue() {
                readable = true
                if v.contains(want) { return "match" }
            }
            if attempt < maxPolls { axTypeSleep(10_000) }
        }
        return readable ? "mismatch" : nil
    }

    /// A human-like way or miss crossed a never-touch window (issue #69):
    /// plan the line again without it. True when that plan is not refused, so
    /// the option never refuses a line that would go without it.
    func replannedWithoutHumanWay(_ cmd: Command, mapping: Mapping?, held planHeld: inout HeldState, planned: inout [OSEvent],
                                  cursor: CGPoint?) -> Bool {
        var options = planOptions
        guard options.humanLike else { return false }
        options.humanLike = false
        var again = held
        guard let plain = try? EventPlanner.plan(cmd, mapping: mapping, held: &again, options: options,
                                                 pointer: options.walksPointer ? pointerLocation() : nil),
              !neverTouchRefusal(cmd: cmd, planned: plain, cursor: cursor)
        else { return false }
        planned = plain
        planHeld = again
        return true
    }

    func executeUnchecked(_ cmd: Command, mapping: Mapping?, confirmed: Bool = false) -> ExecOutcome {
        injected.begin()
        defer { injected.end() }
        let selection = selectedAll
        selectedAll = nil
        if case .open(let name) = cmd { return open(name) }
        if case .fillLogin(let name) = cmd { return fillLogin(name) }
        // The picture travels with the wire command; the session calls copyPicture.
        if case .copyRegion = cmd { return copyPicture(nil) }
        var planHeld = held
        var planned: [OSEvent] = []
        var planFailed = false
        if cmd.element == nil {
            do {
                let options = planOptions
                planned = try EventPlanner.plan(cmd, mapping: mapping, held: &planHeld, options: options,
                                                pointer: options.walksPointer ? pointerLocation() : nil)
            } catch {
                planFailed = true
            }
        }
        let cursor: CGPoint? = cmd.point.flatMap { p in
            mapping.map { m in let g = m.toGlobal(Double(p.x), Double(p.y)); return CGPoint(x: g.x, y: g.y) }
        }
        // Never touch is refused before anything is shown, posted or held, in
        // every mode (including Guide, Dry-run, Background and Drive).
        if hasNeverTouch && Self.touchesApps(cmd) && !cmd.isShow
            && neverTouchRefusal(cmd: cmd, planned: planned, cursor: cursor)
            && !replannedWithoutHumanWay(cmd, mapping: mapping, held: &planHeld, planned: &planned, cursor: cursor)
        {
            return ExecOutcome(ok: false, error: "never_touch_app", via: "none", planned: planned, cursor: cursor)
        }
        // Guide never acts: refused before anything is posted or held.
        if mode == .guide && !cmd.isGuideSafe {
            return ExecOutcome(ok: false, error: Self.guideRefusal, via: "none")
        }
        // Lock, log out and Force Quit chords: never, whatever the mode or the
        // path (AX, pid or HID), including keys held earlier. Where keys go only
        // to the shared app, no system shortcut either. Text typed while cmd or
        // control is held would be shortcuts too.
        if mode != .dryRun && mode != .guide {
            if case .press(let keys) = cmd, let why = Self.refusedChord(held.keys + keys, appOnly: keysStayInApp) {
                return ExecOutcome(ok: false, error: why, via: "none")
            }
            if case .type = cmd, shortcutModifierHeld {
                return ExecOutcome(ok: false, error: Self.modifiedTypeRefused, via: "none")
            }
        }
        if cmd.element != nil {  // only executeElement acts on table ids
            return ExecOutcome(ok: false, error: "bad_command: element commands need an element table", via: "none")
        }
        // Before the focus is read: Freefall never reads its own fields either (#2488).
        if mode == .background, Self.goesToFocusedField(cmd), targetPID(at: nil) == ownPID {
            return refuseOwnInput(planned, cursor: cursor)
        }
        if !confirmed, mode == .background || mode == .drive, Self.goesToFocusedField(cmd), typesIntoSecureField() {
            return Self.secureFieldRefusal
        }
        if mode == .background || mode == .drive, case .type = cmd, let why = typesIntoHiddenField() {
            return ExecOutcome(ok: false, error: Self.fieldNotShownError, via: "none", observed: ["detail": why])
        }
        if planFailed { return ExecOutcome(ok: false, error: "no_frame_mapping", via: "none") }
        if cmd.isShow {  // points and ink: the overlay draws them, in every mode
            return ExecOutcome(ok: true, via: "overlay", postedAt: clock.now(), cursor: cursor)
        }
        switch mode {
        case .guide:
            // Only guide-safe commands get here, and they plan no input
            // (a wait plans a sleep, which the session runs off this queue).
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), cursor: cursor)
        case .dryRun:
            held = planHeld
            for e in planned { try? poster.post(e, to: .system) }
            return ExecOutcome(ok: true, via: cmd.isMutating || cursor != nil ? "dry-run" : "noop", postedAt: clock.now(),
                               planned: planned, cursor: cursor)
        case .drive:
            // A release without a point (`release_mouse`) always goes through.
            if targetApp != nil, restrictClicksToTarget, planned.contains(where: { $0.kind == .mouseDown || $0.kind == .scroll || ($0.kind == .mouseUp && $0.x != nil) }) {
                // HID events land on the frontmost window under the point:
                // refuse any where that is not the target app's.
                OwnWindows.yieldPill()
                guard var stack = windowStack() else {
                    return ExecOutcome(ok: false, error: "no_target_app", via: "none", planned: planned, cursor: cursor)
                }
                // Freefall's own pill is over the point: it yields within a frame or two.
                let deadline = Date().addingTimeInterval(pillWait)
                while CaptureSource.offTarget(planned, stack: stack, pointer: pointerLocation())?.blocker?.owner == "Freefall",
                      Date() < deadline {
                    usleep(10_000)
                    stack = windowStack() ?? []
                }
                if let off = CaptureSource.offTarget(planned, stack: stack, pointer: pointerLocation()) {
                    let msg = Self.offTarget(app: targetApp ?? "the target app", blocker: off.blocker)
                    var out = ExecOutcome(ok: false, error: msg.error, via: "none", planned: planned, cursor: cursor)
                    out.localNote = msg.localNote
                    return out
                }
                if let press = planned.first(where: { $0.kind == .mouseDown }), let refused = frontBeforePress(press) {
                    return ExecOutcome(ok: false, error: refused, via: "none", planned: planned, cursor: cursor)
                }
            }
            // Private mode: HID keys go to whatever app is in front, and focus
            // can move between the chunks of one long `type`. Each key down
            // and each typed chunk first checks the bound target is still the
            // frontmost app; on a change nothing more is typed and held keys
            // are let go. (Whole-display Drive acts on any app, as before.)
            // Keys go to the shared app's process, not the HID stream, so a
            // panel that takes keyboard focus while the app stays in front
            // (Spotlight, Alfred, the emoji picker) and system shortcuts
            // (screenshots) never get them. Clicks stay HID events.
            var keyGuard: (() -> Bool)?
            var keysTo: PostTarget?
            if targetApp != nil, restrictClicksToTarget {
                if planned.contains(where: { $0.kind == .keyDown || $0.kind == .unicode }) {
                    guard let target = keyTarget() else {
                        releaseAll()  // keys an earlier `hold` line left down
                        return ExecOutcome(ok: false, error: "no_target_app", via: "none", planned: planned, cursor: cursor)
                    }
                    // Brought forward for the first key only, never once
                    // anything was typed.
                    guard comesToFront(target) else {
                        releaseAll()
                        return ExecOutcome(ok: false, error: Self.keysOffTarget, via: "none", planned: planned, cursor: cursor)
                    }
                    keyGuard = { [unowned self] in self.frontmostPID() == target.pid && self.targetAlive(target) }
                    keyPID = target.pid
                }
                // A release goes where its key went down.
                keysTo = keyPID.map { .process($0) }
            }
            let t = clock.now()
            do {
                try postAll(planned, to: .system, keysTo: keysTo, beforeKey: keyGuard)
            } catch is TargetLeftFront {
                // Keys stop only on the pid path, so what went out went to the pid.
                return ExecOutcome(ok: false, error: Self.targetChanged, via: keysTo != nil ? "pid-events" : "hid-events",
                                   postedAt: t, planned: planned, cursor: cursor)
            } catch let refused as RefusedKeys {
                return ExecOutcome(ok: false, error: refused.message, via: "none", planned: planned, cursor: cursor)
            } catch {
                return ExecOutcome(ok: false, error: "\(error)", via: "hid-events", planned: planned, cursor: cursor)
            }
            // Keys posted to the shared app's process are not HID events.
            let via = planned.isEmpty ? "noop"
                : keysTo != nil && planned.allSatisfy({ Self.isKey($0) || $0.kind == .sleep }) ? "pid-events" : "hid-events"
            return ExecOutcome(ok: true, via: via, postedAt: t, planned: planned, cursor: cursor)
        case .background:
            return background(cmd, planned: planned, planHeld: planHeld, cursor: cursor, selection: selection)
        }
    }

    /// `beforeKey`: checked before each key down and unicode chunk; false
    /// stops the batch (held keys are released) with `TargetLeftFront`.
    /// `keysTo`: where key and unicode events go instead of `target`
    /// (Private Drive: the shared app's pid).
    func postAll(_ evs: [OSEvent], to target: PostTarget, keysTo: PostTarget? = nil, beforeKey: (() -> Bool)? = nil) throws {
        do {
            for e in evs {
                // Stop and the person's input end the batch at once (one key
                // or one step at most), not after the last event.
                if isCancelled() { throw Stopped() }
                if let beforeKey, e.kind == .keyDown || e.kind == .unicode, !beforeKey() { throw TargetLeftFront() }
                // Lock, log out and Force Quit chords reach loginwindow even when
                // posted to one process: never, in any acting mode, however the
                // keys were held. Nor system shortcuts where keys stay in the
                // app, nor text while cmd or control is down.
                if e.kind == .keyDown, let key = e.key, let why = Self.refusedChord(held.keys + [key], appOnly: keysStayInApp) {
                    throw RefusedKeys(message: why)
                }
                if e.kind == .unicode, shortcutModifierHeld || e.flags & Self.shortcutFlags != 0 {
                    throw RefusedKeys(message: Self.modifiedTypeRefused)
                }
                try poster.post(e, to: Self.isKey(e) ? keysTo ?? target : target)
                if e.kind != .sleep { postedCount += 1 }
                let at = e.x.flatMap { x in e.y.map { CGPoint(x: x, y: $0) } }
                // Track only events actually posted, including partial chords and drags.
                switch e.kind {
                case .keyDown:
                    if let key = e.key, !held.keys.contains(key) { held.keys.append(key) }
                case .keyUp: held.keys.removeAll { $0 == e.key }
                case .mouseDown:
                    held.button = e.button
                    pressedAt = at ?? lastPoint  // `hold mouse` goes down where the last move left the pointer
                case .mouseUp:
                    held.button = nil
                    pressedAt = nil
                default: break
                }
                if let at { lastPoint = at }
            }
        } catch {
            releaseAll()
            throw error
        }
    }

    // Our own AX actions can call AppKit on freefall.exec. Stop waits for
    // this queue, so do not synchronously dispatch back to the main queue.
    private func refuseOwnInput(_ planned: [OSEvent], cursor: CGPoint? = nil) -> ExecOutcome {
        if !held.isEmpty && lastPID != ownPID {
            releaseAll()
            return ExecOutcome(ok: false, error: "target_changed", via: "none", planned: planned, cursor: cursor)
        }
        return ExecOutcome(ok: false, error: "bad_command: Freefall cannot operate its own controls. Open Settings manually.",
                           via: "none", planned: planned, cursor: cursor)
    }

    func background(_ cmd: Command, planned: [OSEvent], planHeld: HeldState, cursor: CGPoint?, selection: SelectedAll?) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none", planned: planned, cursor: cursor) }

        switch cmd {
        case .say, .done, .note, .taskAdd, .taskActivate, .taskDone:
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), planned: planned)
        case .wait(let ms):
            usleep(useconds_t(max(0, ms)) * 1000)
            return ExecOutcome(ok: true, via: "noop", postedAt: clock.now(), planned: planned)
        case .inspect:
            guard let p = cursor, let pid = targetPID(at: p) else { return fail("no_target_app") }
            let node = AXNode.application(pid: pid).element(at: p)
            return ExecOutcome(ok: true, via: "ax-read", postedAt: clock.now(), observed: node?.summary ?? [:], planned: planned, cursor: cursor)
        default:
            break
        }

        guard let pid = targetPID(at: cursor) else { return fail("no_target_app") }
        if pid == ownPID { return refuseOwnInput(planned, cursor: cursor) }
        if !held.isEmpty && lastPID != pid {
            releaseAll()
            return fail("target_changed")
        }
        lastPID = pid
        launchingPath = nil  // a click on another app names where keys go now
        if let selection, case .type(let text) = cmd {
            return replaceSelection(selection, text: text, pid: pid, requested: nil, planned: planned)
        }
        let app = AXNode.application(pid: pid)

        // AX first.
        switch preferAX ? cmd : .wait(ms: 0) {
        case .click(_, _, let button, let count) where button == .left && count == 1:
            if let p = cursor, let hit = app.elementOrDeepest(at: p) {
                if let out = axClick(hit, planned: planned, cursor: p) { return out }
            }
        case .type(let text):
            if let out = axType(text, app: app, planned: planned) { return out }
        case .press(let keys) where Self.isSelectAll(keys, held: planHeld):
            if let node = app.focused, node.pid == pid, node.isText, !node.isSecure {
                guard let process = ProcessIdentity.of(pid) else { return fail("stale_target") }
                return selectAll(field: AXTextField(node), pid: pid, planned: planned) { requested in
                    guard ProcessIdentity.stillBound(process, current: ProcessIdentity.of(pid)),
                          let focused = app.focused, focused.pid == pid, CFEqual(focused.element, node.element),
                          focused.isText, !focused.isSecure, focused.enabled else { return false }
                    return requested.map { CFEqual($0.element, focused.element) } ?? true
                }
            }
        case .press(let keys) where keys.count == 1:
            if let out = axPress(keys[0], app: app, planned: planned) { return out }
        case .scroll(_, _, let dx, let dy):
            if let p = cursor, let hit = app.elementOrDeepest(at: p) {
                if let out = axScroll(hit, dx: dx, dy: dy, planned: planned, cursor: p) { return out }
            }
        default:
            break
        }

        // Fallback: events to the process; the real pointer stays put.
        let t = clock.now()
        do {
            try postAll(planned, to: .process(pid))
        } catch let refused as RefusedKeys {
            return fail(refused.message)
        } catch {
            return fail("\(error)")
        }
        var observed: [String: String] = ["pid": String(pid)]
        if let f = app.focused { observed.merge(f.summary.mapValues { $0 }, uniquingKeysWith: { a, _ in a }) }
        return ExecOutcome(ok: true, via: planned.isEmpty ? "noop" : "pid-events", postedAt: t, observed: observed, planned: planned, cursor: cursor)
    }

    /// Press a button-like element, or focus a text element.
    func axClick(_ hit: AXNode, planned: [OSEvent], cursor: CGPoint) -> ExecOutcome? {
        var node: AXNode? = hit
        for _ in 0..<4 {
            guard let n = node else { break }
            if n.pid == ownPID { return refuseOwnInput(planned, cursor: cursor) }
            if n.isText {
                let t = clock.now()
                guard n.set(kAXFocusedAttribute, kCFBooleanTrue) else { return nil }
                lastFocused = n
                var obs = n.summary
                obs["focused"] = String(AXNode.application(pid: n.pid).focused.map { CFEqual($0.element, n.element) } ?? false)
                return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: obs, planned: planned, cursor: cursor)
            }
            if AXNode.pressRoles.contains(n.role), n.actions.contains(kAXPressAction) {
                let t = clock.now()
                guard n.perform(kAXPressAction) else { return nil }
                return ExecOutcome(ok: true, via: "ax-press", postedAt: t, observed: n.summary, planned: planned, cursor: cursor)
            }
            node = n.parent
        }
        return nil
    }

    /// Testable seam for `axType`: wraps the AX attributes of one focused text field.
    struct AXTextField {
        var isSecure: Bool
        /// Named for personal information: its value never goes in `observed`.
        var isPersonal = false
        var readValue: () -> String?
        var isSettable: (String) -> Bool
        var set: (String, String) -> Bool
        var summary: () -> [String: String]
        var readRange: () -> NSRange? = { nil }
        var setRange: (NSRange) -> Bool = { _ in false }

        init(_ node: AXNode) {
            isSecure = node.isSecure
            isPersonal = node.isPersonal
            readValue = { node.value }
            isSettable = { node.isSettable($0) }
            set = { node.set($0, $1 as CFString) }
            summary = { node.summary }
            readRange = {
                guard let raw = node.attr(kAXSelectedTextRangeAttribute), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
                var r = CFRange()
                guard AXValueGetValue(raw as! AXValue, .cfRange, &r) else { return nil }
                return NSRange(location: r.location, length: r.length)
            }
            setRange = { range in
                var r = CFRange(location: range.location, length: range.length)
                guard let value = AXValueCreate(.cfRange, &r) else { return false }
                return node.set(kAXSelectedTextRangeAttribute, value)
            }
        }

        init(isSecure: Bool = false, readValue: @escaping () -> String?, isSettable: @escaping (String) -> Bool,
             set: @escaping (String, String) -> Bool, summary: @escaping () -> [String: String] = { ["role": "AXTextArea"] })
        {
            self.isSecure = isSecure
            self.readValue = readValue
            self.isSettable = isSettable
            self.set = set
            self.summary = summary
        }
    }

    struct SelectedAll {
        let pid: pid_t
        let field: AXTextField
        let matchesFocus: (AXNode?) -> Bool
        let range: NSRange
        let valueHash: Int  // detect edits without retaining the field's text
    }

    static func isSelectAll(_ keys: [String], held: HeldState) -> Bool {
        held.isEmpty && keys.count == 2 && keys.contains("a") && (keys.contains("cmd") || keys.contains("rightcmd"))
    }

    /// A background app can ignore posted shortcuts. Verify the selection
    /// in the field before acknowledging Cmd+A.
    func selectAll(field: AXTextField, pid: pid_t, planned: [OSEvent], matchesFocus: @escaping (AXNode?) -> Bool) -> ExecOutcome {
        selectedAll = nil
        let t = clock.now()
        guard !field.isSecure, matchesFocus(nil), let value = field.readValue() else {
            return ExecOutcome(ok: false, error: "stale_target", via: "none")
        }
        let range = NSRange(location: 0, length: value.utf16.count)
        guard field.isSettable(kAXSelectedTextRangeAttribute), field.setRange(range), field.readRange() == range else {
            return ExecOutcome(ok: false, error: "selection_unverified", via: "none")
        }
        selectedAll = SelectedAll(pid: pid, field: field, matchesFocus: matchesFocus, range: range, valueHash: value.hashValue)
        return ExecOutcome(ok: true, via: "ax-select-all", postedAt: t, planned: planned)
    }

    /// Refocusing can collapse the selection. Replace in place and check the
    /// whole result, even when the original text already matched.
    func replaceSelection(_ selection: SelectedAll, text: String, pid: pid_t, requested: AXNode?, planned: [OSEvent]) -> ExecOutcome {
        let field = selection.field
        guard mode == .background, preferAX, held.isEmpty, selection.pid == pid, selection.matchesFocus(requested),
              let value = field.readValue(), value.utf16.count == selection.range.length,
              value.hashValue == selection.valueHash, field.readRange() == selection.range else {
            return ExecOutcome(ok: false, error: "stale_target", via: "none")
        }
        let t = clock.now()
        let expected = Self.normalizeAXText(text)
        guard let attribute = [kAXSelectedTextAttribute, kAXValueAttribute].first(where: field.isSettable),
              field.set(attribute, text), waitForAXValue(field, matching: { Self.normalizeAXText($0) == expected }) != nil else {
            // An ambiguous write must never be retried as an append.
            return ExecOutcome(ok: false, error: "replacement_unverified", via: "none")
        }
        return ExecOutcome(ok: true, via: attribute == kAXSelectedTextAttribute ? "ax-insert" : "ax-value",
                           postedAt: t, observed: field.summary(), planned: planned)
    }

    static func normalizeAXText(_ s: String) -> String {
        s.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .replacingOccurrences(of: "\u{00A0}", with: " ")
    }

    static func occurrenceCount(of needle: String, in haystack: String) -> Int {
        guard !needle.isEmpty else { return 0 }
        var count = 0
        var start = haystack.startIndex
        while let range = haystack.range(of: needle, range: start..<haystack.endIndex) {
            count += 1
            start = range.upperBound
        }
        return count
    }

    /// True when `after` reflects inserting `text` into `before`, allowing
    /// editor normalization (e.g. Electron/Chromium `contenteditable` reporting
    /// `"\n"` when empty and `text + "\n"` after insert, or NBSP spaces).
    static func didAXInsert(_ text: String, before: String, after: String, requireCountIncrease: Bool) -> Bool {
        let normText = normalizeAXText(text)
        guard !normText.isEmpty else { return false }
        let normBefore = normalizeAXText(before)
        let normAfter = normalizeAXText(after)
        guard normAfter != normBefore, normAfter.contains(normText) else { return false }
        if requireCountIncrease && normBefore.contains(normText) {
            return occurrenceCount(of: normText, in: normAfter) > occurrenceCount(of: normText, in: normBefore)
        }
        return true
    }

    func waitForAXInsert(_ text: String, before: String, field: AXTextField, requireCountIncrease: Bool) -> String? {
        waitForAXValue(field) { Self.didAXInsert(text, before: before, after: $0, requireCountIncrease: requireCountIncrease) }
    }

    func waitForAXValue(_ field: AXTextField, matching accept: (String) -> Bool) -> String? {
        let stepUs: useconds_t = 10_000  // 10 ms
        let maxPolls = max(0, Int((axTypeSettleTimeout * 1000 / 10).rounded()))
        for attempt in 0...maxPolls {
            if let after = field.readValue(), accept(after) { return after }
            if attempt < maxPolls { axTypeSleep(stepUs) }
        }
        return nil
    }

    /// Insert text into the focused text element of the app.
    func axType(_ text: String, app: AXNode, planned: [OSEvent]) -> ExecOutcome? {
        let candidates = [app.focused, lastFocused].compactMap { $0 }.filter { $0.pid == app.pid && $0.isText }
        guard let node = candidates.first else { return nil }
        return axType(text, field: AXTextField(node), planned: planned)
    }

    func axType(_ text: String, field: AXTextField, planned: [OSEvent]) -> ExecOutcome? {
        guard !text.isEmpty, !planOptions.typesPerKey(text) else { return nil }  // one key at a time: events, not one insert
        let before = field.isSecure ? "" : (field.readValue() ?? "")
        let t = clock.now()
        // 1) Replace the selection (inserts at the caret, like typing).
        if field.isSettable(kAXSelectedTextAttribute), field.set(kAXSelectedTextAttribute, text) {
            if field.isSecure {
                return ExecOutcome(ok: true, via: "ax-insert", postedAt: t, observed: field.summary(), planned: planned)
            }
            if let after = waitForAXInsert(text, before: before, field: field, requireCountIncrease: false) {
                var obs = field.summary()
                if !field.isPersonal { obs["value"] = after }
                obs["typed_match"] = "match"
                return ExecOutcome(ok: true, via: "ax-insert", postedAt: t, observed: obs, planned: planned)
            }
        }
        // 2) Set the whole value. Empty Chromium/Electron `contenteditable`
        // fields report `"\n"` as their empty-block sentinel; drop it so we do
        // not prepend a stray leading newline/space before the dictated text.
        let nextValue = (before == "\n" || before == "\r\n") && !text.hasPrefix("\n") ? text : before + text
        if field.isSettable(kAXValueAttribute), field.set(kAXValueAttribute, nextValue) {
            if field.isSecure {
                return ExecOutcome(ok: true, via: "ax-value", postedAt: clock.now(), observed: field.summary(), planned: planned)
            }
            if let after = waitForAXInsert(text, before: before, field: field, requireCountIncrease: true) {
                var obs = field.summary()
                if !field.isPersonal { obs["value"] = after }
                obs["typed_match"] = "match"
                return ExecOutcome(ok: true, via: "ax-value", postedAt: clock.now(), observed: obs, planned: planned)
            }
        }
        return nil
    }

    /// Return confirms and Escape cancels the focused element when it supports it.
    func axPress(_ key: String, app: AXNode, planned: [OSEvent]) -> ExecOutcome? {
        let action: String
        switch key {
        case "return": action = kAXConfirmAction
        case "escape": action = kAXCancelAction
        default: return nil
        }
        guard let f = app.focused else { return nil }
        if f.pid == ownPID { return refuseOwnInput(planned) }
        guard f.actions.contains(action) else { return nil }
        let t = clock.now()
        guard f.perform(action) else { return nil }
        return ExecOutcome(ok: true, via: "ax-confirm", postedAt: t, observed: f.summary, planned: planned)
    }

    /// Scroll a background window via Accessibility scroll bar or `AXScrollToVisible` (#2673).
    /// When at least one axis is handled by AX, never replay the full wheel event.
    func axScroll(_ hit: AXNode, dx: Int, dy: Int, planned: [OSEvent], cursor: CGPoint) -> ExecOutcome? {
        let t = clock.now()
        let result = BackgroundScroll.perform(
            dx: dx,
            dy: dy,
            scrollArea: AXScrollArea.live(from: hit),
            webArea: AXScrollWebArea.live(from: hit),
            now: { self.clock.now() }
        )
        guard result.handled else { return nil }
        var observed: [String: String] = [
            "role": hit.role,
            "scroll_axes": result.movedAxes.map(\.rawValue).joined(separator: ","),
        ]
        if !result.skippedAxes.isEmpty {
            observed["scroll_skipped_axes"] = result.skippedAxes.map(\.rawValue).joined(separator: ",")
        }
        return ExecOutcome(ok: true, via: "ax-scroll", postedAt: t, observed: observed, planned: planned, cursor: cursor)
    }

    // MARK: - open "name"

    /// Name -> app or folder on this Mac (OpenTarget), else a running app by
    /// name or bundle id. Replaceable in tests.
    public var resolveOpen: (String) -> OpenTarget? = { name in
        let fm = FileManager.default
        let isFolder: (String) -> Bool = { p in
            var dir: ObjCBool = false
            return fm.fileExists(atPath: p, isDirectory: &dir) && dir.boolValue && !NSWorkspace.shared.isFilePackage(atPath: p)
        }
        if let t = OpenTarget.resolve(name, home: fm.homeDirectoryForCurrentUser.path, isFolder: isFolder,
                                      list: { (try? fm.contentsOfDirectory(atPath: $0)) ?? [] }) {
            return t
        }
        if !name.hasPrefix("/"), !name.hasPrefix("~"), let url = Apps.find(name)?.bundleURL { return .app(path: url.path) }
        return ApplicationNames.installed(name)
    }

    /// Opens the app (NSWorkspace) or the folder (in Finder). `activate`:
    /// bring it forward (drive); background opens without taking focus.
    /// Returns an error string or nil. Replaceable in tests.
    public var performOpen: (OpenTarget, Bool) -> String? = { target, activate in
        let ws = NSWorkspace.shared
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = activate
        let done = DispatchSemaphore(value: 0)
        var failed = false
        switch target {
        case .link(let url, let browser):
            if let browser {
                ws.open([url], withApplicationAt: browser, configuration: cfg) { _, e in
                    failed = e != nil
                    done.signal()
                }
            } else {
                ws.open(url, configuration: cfg) { _, e in
                    failed = e != nil
                    done.signal()
                }
            }
        case .app(let path):
            ws.openApplication(at: URL(fileURLWithPath: path), configuration: cfg) { _, e in
                failed = e != nil
                done.signal()
            }
        case .folder(let path):
            // Finder, never the folder's default handler: a folder only ever shows in Finder.
            guard let finder = ws.urlForApplication(withBundleIdentifier: "com.apple.finder") else { return "open_failed" }
            ws.open([URL(fileURLWithPath: path, isDirectory: true)], withApplicationAt: finder, configuration: cfg) { _, e in
                failed = e != nil
                done.signal()
            }
        }
        if done.wait(timeout: .now() + 5) == .timedOut { return "open_timeout" }
        return failed ? "open_failed" : nil
    }

    /// Set by the session. Missing capture identity must never select a default browser.
    public var targetBrowser: () -> URL? = { nil }
    public var defaultHandler: (URL) -> URL? = { NSWorkspace.shared.urlForApplication(toOpen: $0) }

    /// With a target app, `open` may only bring that app forward.
    func isTargetApp(_ path: String) -> Bool {
        guard let t = targetApp?.lowercased() else { return true }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        if let running = Apps.find(t)?.bundleURL, Executor.sameBundle(running, url) { return true }
        if url.deletingPathExtension().lastPathComponent.lowercased() == t { return true }
        return Bundle(url: url)?.bundleIdentifier?.lowercased() == t
    }

    /// `open "name"`: no input events. Dry-run resolves and reports only.
    /// Background opens without bringing anything forward; drive brings it
    /// forward. A session with a target app opens only that app. Drive
    /// reports only the opened app's display name for verification.
    func open(_ name: String) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none") }
        // Refuse a never-touch app by the requested bundle id even before
        // resolving or checking Guide/target restrictions, in every mode.
        if hasNeverTouch, neverTouch(name) || NeverTouchApps.matchesAppName(name, ids: neverTouchBundleIDs) || targetIsNeverTouch() {
            return fail("never_touch_app")
        }
        // execute() refuses this first in Guide; kept here too so no path opens an app.
        // With Never touch active we resolve first so a listed link handler or
        // Finder refuses as never_touch_app in every mode, including Guide.
        if mode == .guide && !hasNeverTouch { return fail(Self.guideRefusal) }
        let target: OpenTarget
        do {
            if let url = try OpenTarget.linkURL(name) {
                var browser: URL?
                let web = url.scheme?.lowercased() != "mailto"
                if targetApp != nil {
                    guard web, let app = targetBrowser() else {
                        return fail("off_target_app")
                    }
                    browser = app
                } else if web, let app = targetBrowser() {
                    browser = app
                }
                target = .link(url: url, browser: browser)
            } else {
                guard let resolved = resolveOpen(name) else { return fail("open_not_found") }
                target = resolved
            }
        } catch let error as OpenTarget.LinkError {
            return fail(error.rawValue)
        } catch {
            return fail("open_invalid_url")
        }
        if let refusal = OpenTarget.neverTouchRefusal(target, requested: name, neverTouch: neverTouchBundleIDs,
                                                      bundleID: bundleIDAtPath, handler: defaultHandler) {
            return fail(refusal)
        }
        if mode == .guide { return fail(Self.guideRefusal) }
        let kind: String
        switch target {
        case .link(let url, _):
            kind = url.scheme?.lowercased() == "mailto" ? "draft" : "url"
        case .app(let path):
            kind = "app"
            if !isTargetApp(path) { return fail("off_target_app") }
        case .folder:
            kind = "folder"
            if targetApp != nil { return fail("off_target_app") }
        }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: ["open": kind])
        }
        let t = clock.now()
        if let err = performOpen(target, mode == .drive) { return fail(err) }
        // Background opens without bringing the app forward, so nothing says
        // where the next keys go: a `press cmd+l` straight after `open
        // "Safari"` came back as no_target_app, or went to the app used before.
        // The app just opened is now the one that receives pointless commands
        // (keys, typing) until a click names another.
        if mode == .background, held.isEmpty {
            launchingPath = nil
            switch target {
            case .app(let path):
                // NSWorkspace's list of running apps catches up on the main
                // run loop, after the launch completes: an app that was not
                // running can be missing from it here. Keys then went to the
                // app in front ("open calculator and add 2 and 2" typed into
                // Finder, public benchmark). Its keys wait for it instead.
                if let pid = runningPID(path) {
                    lastPID = pid
                } else {
                    lastPID = nil
                    launchingPath = path
                }
            case .link(let url, let browser):
                // A following key must not go to the app used before the link.
                // A browser the link is only now launching is waited for, as an
                // app is above.
                let handler = (browser ?? defaultHandler(url))?.path
                lastPID = handler.flatMap { runningPID($0) }
                if lastPID == nil { launchingPath = handler }
            case .folder: break
            }
        }
        var observed = ["open": kind]
        if mode == .drive, case .app(let path) = target, let pid = runningPID(path),
           let app = NSRunningApplication(processIdentifier: pid), let bundle = app.bundleURL, Executor.sameBundle(bundle, URL(fileURLWithPath: path)) {
            observed["opened_app"] = app.localizedName
        }
        return ExecOutcome(ok: true, via: "workspace", postedAt: t, observed: observed)
    }

    // MARK: - fill login "name"

    /// Fill one saved login after the brain's confirmation, user presence
    /// (Touch ID or account password) and exact code-signature/page/site
    /// checks. Only the login name goes into the outcome; values go straight
    /// from the protected Keychain item to the two fields in the same form.
    /// Never clicks, focuses or submits.
    func fillLogin(_ name: String) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none") }
        if mode == .guide { return fail(Self.guideRefusal) }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: ["login": name])
        }
        if isCancelled() { return fail("login_cancelled") }
        // Resolve the one app this session may touch; never another frontmost app.
        let pid: pid_t
        if privateMode {
            guard targetApp != nil, let bound = boundTarget() else { return fail("login_scope_mismatch") }
            pid = bound.pid
        } else if targetApp != nil {
            guard let target = targetApp, let resolved = appPID(target) else { return fail("no_target_app") }
            pid = resolved
        } else {
            guard let front = frontmostPID() else { return fail("login_scope_mismatch") }
            pid = front
        }
        if pidIsNeverTouch(pid) || targetIsNeverTouch() { return fail("never_touch_app") }
        if pid == ownPID { return refuseOwnInput([]) }
        guard let ctx = loginContext(pid), ctx.pid == pid else { return fail("login_scope_mismatch") }
        if isCancelled() { return fail("login_cancelled") }

        // User presence every time; the prompt names the target app and site.
        let reason = SavedLogin.prompt(loginName: name, appName: ctx.appName, host: ctx.host)
        let auth = loginAuthorize(reason)
        if isCancelled() { return fail("login_cancelled") }
        guard auth.allowed else { return fail("login_auth_denied") }

        guard let login = loginLookup(name, auth.context) else { return fail("login_not_found") }
        if isCancelled() { return fail("login_cancelled") }
        guard login.matches(identity: ctx.identity, host: ctx.host) else { return fail("login_scope_mismatch") }
        guard let form = loginForm(pid) else { return fail("login_fields_not_found") }
        if isCancelled() { return fail("login_cancelled") }
        // The page the fields are on, read again now: the prompt can stay open
        // while the page changes, and a frame can belong to another site.
        guard form.isOn(ctx.host) else { return fail("login_scope_mismatch") }
        guard form.fillUsername(login.username) else { return fail("login_fill_failed") }
        if isCancelled() {
            _ = form.fillUsername("")  // undo the partial fill; password was never entered
            return fail("login_cancelled")
        }
        guard form.isOn(ctx.host) else {
            _ = form.fillUsername("")
            return fail("login_scope_mismatch")
        }
        guard form.fillPassword(login.password) else { return fail("login_fill_failed") }
        if isCancelled() {
            _ = form.fillUsername("")
            _ = form.fillPassword("")
            return fail("login_cancelled")
        }
        // Stop here: never press Return or submit.
        if !form.frames.isEmpty { loginFilled(form) }
        return ExecOutcome(ok: true, via: "keychain-fill", postedAt: clock.now(), observed: ["login": name])
    }

    // MARK: - copy X Y W H

    /// Largest picture accepted for the clipboard (a full 1280 px frame as PNG is well under this).
    public static let maxClipboardPNG = 12 * 1024 * 1024

    /// Puts PNG data on the general pasteboard. Replaceable in tests.
    public var writeClipboard: (Data) -> Bool = { png in
        guard NSImage(data: png) != nil else { return false }
        let pb = NSPasteboard.general
        pb.clearContents()
        return pb.setData(png, forType: .png)
    }

    /// `copy X Y W H`: the picture the brain sent with the command goes to the
    /// clipboard. No input events. Dry-run reports only; Guide refuses.
    public func copyPicture(_ png: Data?) -> ExecOutcome {
        func fail(_ why: String) -> ExecOutcome { ExecOutcome(ok: false, error: why, via: "none") }
        if mode == .guide { return fail(Self.guideRefusal) }
        guard let png, !png.isEmpty, png.count <= Self.maxClipboardPNG,
              png.starts(with: [0x89, 0x50, 0x4E, 0x47]) else { return fail("bad_command: copy came without a picture") }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: ["copied": "picture"])
        }
        let t = clock.now()
        guard writeClipboard(png) else { return fail("copy_failed") }
        return ExecOutcome(ok: true, via: "clipboard", postedAt: t, observed: ["copied": "picture"])
    }

    /// The running process for an app bundle path. Replaceable in tests.
    public var runningPID: (String) -> pid_t? = { path in
        Executor.pickPID(path, NSWorkspace.shared.runningApplications.map { ($0.bundleURL, $0.processIdentifier) })
    }

    /// An exact bundle path wins; the link-resolved path counts only when it
    /// names one process, so which app gets the next key never depends on
    /// the order macOS lists running apps in.
    static func pickPID(_ path: String, _ apps: [(bundle: URL?, pid: pid_t)]) -> pid_t? {
        let url = URL(fileURLWithPath: path)
        if let exact = apps.first(where: { $0.bundle?.standardizedFileURL.path == url.standardizedFileURL.path }) {
            return exact.pid
        }
        let target = bundlePath(url)
        let linked = apps.filter { $0.bundle.map { bundlePath($0) == target } ?? false }
        return linked.count == 1 ? linked[0].pid : nil
    }

    /// Whether two bundle paths name the same app, links resolved: on recent
    /// macOS /Applications/Safari.app is a link into the Safari cryptex, and
    /// the running Safari reports its bundle at the link's target, so a plain
    /// comparison never matched and Background keys after `open "Safari"`
    /// came back as no_target_app.
    static func sameBundle(_ a: URL, _ b: URL) -> Bool { bundlePath(a) == bundlePath(b) }

    static func bundlePath(_ url: URL) -> String { url.standardizedFileURL.resolvingSymlinksInPath().path }

    /// The app (or a link's browser) a Background `open` launched that was not
    /// in the running list yet (bundle path); nil once found, or after a click names another app.
    public private(set) var launchingPath: String?
    /// How long a key line waits for that app to appear. Replaceable in tests.
    public var launchWait: TimeInterval = 2.0

    /// `runningPID(path)`, asked again every 50 ms for up to `launchWait`.
    func waitRunning(_ path: String) -> pid_t? {
        let deadline = Date().addingTimeInterval(launchWait)
        while true {
            if let pid = runningPID(path) { return pid }
            if Date() >= deadline { return nil }
            usleep(50_000)
        }
    }

    // MARK: element commands (press #N, type #N "...", focus #N)

    /// Act on an element of an `ax.elements` table. Refuses an element that
    /// is not in the target app (`off_target_element`) and one whose role,
    /// name or frame changed since the table was sent, or whose dialog or list
    /// row did (`recheck`), as `stale_target`.
    /// Dry-run only re-reads it. Otherwise the AX action comes first; when the
    /// element has none, the command falls back to a click or typed keys at
    /// the element (the same path, and checks, as pixel commands).
    /// `axOnly` (the brain's fast safety path): never fall back to a click or
    /// typed keys at the element's centre when AX focus or press fails;
    /// refuse with `ax_focus_failed` instead, so the brain checks the line
    /// the normal way before it is sent again.
    public func executeElement(_ cmd: Command, node: AXNode, expected: ElementSnapshot, mapping: Mapping?,
                               axOnly: Bool = false, confirmed: Bool = false, recheck: ((_ answers: Bool) -> String?)? = nil) -> ExecOutcome {
        injected.begin()
        defer { injected.end() }
        let selection = selectedAll
        selectedAll = nil
        func fail(_ why: String, _ detail: String? = nil) -> ExecOutcome {
            ExecOutcome(ok: false, error: why, via: "none", observed: detail.map { ["detail": $0] } ?? [:])
        }
        if hasNeverTouch {
            if targetIsNeverTouch() { return fail("never_touch_app") }
            if pidIsNeverTouch(node.pid) || pidIsNeverTouch(expected.pid) { return fail("never_touch_app") }
        }
        if mode == .guide && !cmd.isGuideSafe { return fail(Self.guideRefusal) }
        guard let name = targetApp, let pid = appPID(name) else { return fail("no_target_app") }
        guard expected.pid == pid, node.pid == pid else { return fail("off_target_element") }
        if pid == ownPID, mode == .background || mode == .drive, !cmd.isShow { return refuseOwnInput([]) }
        // Before the element itself, so its own state is the last thing read.
        let answers: Bool
        switch cmd {
        case .pressElement: answers = true
        case .typeElement(_, let text): answers = text.contains(where: \.isNewline)
        default: answers = false
        }
        if let why = recheck?(answers) { return fail("stale_target", why) }
        let now = ElementReader.snapshot(node)
        if let why = ElementCheck.changed(expected, now) { return fail("stale_target", why) }
        guard let now else { return fail("stale_target", "element gone") }
        let center = now.center.map { CGPoint(x: $0.x, y: $0.y) }
        if cmd.isShow {
            // Re-read and checked like any element line; then only shown.
            var out = ExecOutcome(ok: true, via: "overlay", postedAt: clock.now(), observed: node.summary, cursor: center)
            if now.frame.count == 4 { out.area = CGRect(x: now.frame[0], y: now.frame[1], width: now.frame[2], height: now.frame[3]) }
            return out
        }
        if case .focusElement = cmd {} else if !now.enabled { return fail("element_disabled") }
        // Typing, or focus for typing, only into a field the person can see (#96).
        var forTyping = false
        switch cmd {
        case .typeElement: forTyping = true
        case .focusElement, .pressElement: forTyping = node.isText || node.isSecure
        default: break
        }
        if forTyping, let why = fieldNotShown(node) { return fail(Self.fieldNotShownError, why) }
        if mode == .dryRun {
            return ExecOutcome(ok: true, via: "dry-run", postedAt: clock.now(), observed: node.summary, cursor: center)
        }
        if !held.isEmpty && lastPID != pid {
            releaseAll()
            return fail("target_changed")
        }
        lastPID = pid
        if notesTyping, case .typeElement = cmd { TypedFields.add(node) }
        defer { noteTyping(cmd) }
        let app = AXNode.application(pid: pid)
        let t = clock.now()

        func focus() -> Bool {
            guard node.set(kAXFocusedAttribute, kCFBooleanTrue) else { return false }
            lastFocused = node
            return true
        }
        // The pixel path at the element's centre, for elements without the AX action.
        func atCenter(_ c: Command) -> ExecOutcome {
            if axOnly { return Self.axFocusFailed }
            guard let p = center, let m = mapping, let shot = m.toShot(Double(p.x), Double(p.y)) else {
                return fail("no_frame_mapping")
            }
            switch c {
            case .click: return execute(.click(x: shot.x, y: shot.y, button: .left, count: 1), mapping: m)
            default: return execute(c, mapping: m)
            }
        }

        switch cmd {
        case .pressElement:
            if node.isText {
                if focus() { return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: node.summary, cursor: center) }
            } else if node.actions.contains(kAXPressAction), node.perform(kAXPressAction) {
                return ExecOutcome(ok: true, via: "ax-press", postedAt: t, observed: node.summary, cursor: center)
            }
            return atCenter(.click(x: 0, y: 0, button: .left, count: 1))
        case .focusElement:
            if focus() { return ExecOutcome(ok: true, via: "ax-focus", postedAt: t, observed: node.summary, cursor: center) }
            return atCenter(.click(x: 0, y: 0, button: .left, count: 1))
        case .typeElement(_, let text):
            if !confirmed, Self.mayBeSecure(node) { return Self.secureFieldRefusal }
            if let selection {
                var out = replaceSelection(selection, text: text, pid: pid, requested: node, planned: [])
                if out.ok { out.cursor = center }
                return out
            }
            var out = typeIntoElement(text, pid: pid, mapping: mapping, focus: focus, axOnly: axOnly,
                                      axInsert: { self.axType(text, app: app, planned: []) },
                                      clickCenter: { atCenter(.click(x: 0, y: 0, button: .left, count: 1)) })
            if out.ok { out.cursor = center }
            return out
        default:
            return fail("bad_command: not an element command")
        }
    }

    /// Act on a recognized-text row (`source: "text"`): `press #N` clicks the
    /// centre of its box in Drive mode and posts a per-process click in
    /// Background mode (never AX-first, because there is no AX element).
    /// `point #N` shows it in Guide; other element verbs are refused.
    public func executeTextElement(_ cmd: Command, target: TextTarget, expected: ElementSnapshot, mapping: Mapping?) -> ExecOutcome {
        func fail(_ why: String, _ detail: String? = nil) -> ExecOutcome {
            ExecOutcome(ok: false, error: why, via: "none", observed: detail.map { ["detail": $0] } ?? [:])
        }
        if mode == .guide && !cmd.isGuideSafe { return fail(Self.guideRefusal) }
        guard let name = targetApp, let pid = appPID(name) else { return fail("no_target_app") }
        guard expected.pid == pid else { return fail("off_target_element") }
        let g = expected.frame
        let center = expected.center.map { CGPoint(x: $0.x, y: $0.y) }
        if cmd.isShow {
            var out = ExecOutcome(ok: true, via: "overlay", postedAt: clock.now(), observed: ["source": "text"], cursor: center)
            if g.count == 4 { out.area = CGRect(x: g[0], y: g[1], width: g[2], height: g[3]) }
            return out
        }
        guard case .pressElement = cmd else { return fail("bad_command: text rows only support press #N") }
        guard let m = mapping else { return fail("no_frame_mapping") }
        let cx = min(max(target.x + target.w / 2, 0), max(0, m.shotW - 1))
        let cy = min(max(target.y + target.h / 2, 0), max(0, m.shotH - 1))
        // Background must bypass AX-first: a text row has no AX element.
        let saved = preferAX
        if mode == .background { preferAX = false }
        defer { preferAX = saved }
        var out = execute(.click(x: cx, y: cy, button: .left, count: 1), mapping: m)
        if let center { out.cursor = center }
        if out.ok { out.observed["source"] = "text" }
        return out
    }

    /// Typing, or Return or Space, into a password field without the user's
    /// yes on that line. Nothing is posted; the brain asks and sends the line
    /// again with `confirmed`.
    public static let secureFieldRefusal = ExecOutcome(ok: false, error: "secure_field", via: "none",
                                                       observed: ["detail": "the focused field is a password field or could not be read; nothing was posted"])

    /// Lines that put keys into the focused field: typing, Return with any
    /// modifiers (Cmd+Return can submit a form too), and Space with Shift at
    /// most, pressed or held (Space presses what has focus; Cmd+Space and
    /// Control+Space are system shortcuts, checked by the brain's gate).
    static func goesToFocusedField(_ cmd: Command) -> Bool {
        func name(_ key: String) -> String { Keys.normalize(key) ?? key }
        switch cmd {
        case .type: return true
        case .press(let keys):
            let names = keys.map(name)
            return names.contains("return") || (names.contains("space") && names.allSatisfy { $0 == "space" || $0 == "shift" })
        case .hold(let key): return ["return", "space"].contains(name(key))
        default: return false
        }
    }

    /// Whether those keys may land in a password field: the focused element
    /// of the app keys go to (the target app in Background, the frontmost
    /// app in Drive) is one or cannot be read, or the last background click
    /// focused one. Only the role is read, never a value.
    /// Replaceable in tests.
    public lazy var typesIntoSecureField: () -> Bool = { [unowned self] in self.focusIsSecure() }

    func focusIsSecure() -> Bool {
        let pid: pid_t? = mode == .drive ? (targetApp.flatMap { Apps.find($0)?.processIdentifier } ?? frontmostPID())
                                         : targetPID(at: nil)
        let lastSecure = pid.map { p in lastFocused.map { $0.pid == p && $0.isSecure } ?? false } ?? false
        return Self.secureOrUnread(pid: pid, lastSecure: lastSecure, read: { p in
            SecureFieldMask.enableManualAccessibility(pid: p)  // Electron apps list their fields only then
            return SecureFieldMask.focusedField(.app(p), Self.focusAX)
        }, pageClean: { SecureFieldMask.checkRememberedPage($0) == .clean })
    }

    /// The capture's AX reads with the executor's longer timeout (0.2 s):
    /// a read that times out refuses, so a slow app should get the time.
    static let focusAX: SecureFieldMask.AXOps<AXUIElement> = {
        var ax = SecureFieldMask.liveAX
        ax.setTimeout = { AXUIElementSetMessagingTimeout($0, 0.2) }
        return ax
    }()

    /// Fails closed (found in review): only a read that
    /// finds the focus on a field that is not a password field, or nothing
    /// focused, lets keys go without a yes. No app to read, an AX error or
    /// timeout, a page that does not say where its focus is, or a password
    /// field without bounds all count as a password field.
    ///
    /// A web page that does not say where its focus is counts as clean only
    /// when a check of that whole page finds no password field in it (the
    /// frame mask's own check, `SecureFieldMask.checkPage`). A review
    /// of this rule found Space and Return on a page body asking twice per
    /// message. A page whose content is hidden still refuses.
    static func secureOrUnread(pid: pid_t?, lastSecure: Bool,
                               read: (pid_t) -> SecureFieldMask.FocusedField,
                               pageClean: (Int) -> Bool = { _ in false }) -> Bool {
        guard let pid else { return true }
        if lastSecure { return true }
        switch read(pid) {
        case .none: return false
        case .webArea(let page): return !pageClean(page)
        default: return true
        }
    }

    /// A field that is not visibly shown (FieldVisibility, #96): typing into
    /// it, or focusing it for typing, is refused and nothing is posted.
    public static let fieldNotShownError = "field_not_shown"

    /// Why `node` may not be typed into, or nil. Replaceable in tests.
    public lazy var fieldNotShown: (AXNode) -> String? = { Self.liveFieldNotShown($0) }

    /// Why the focused field of the app keys go to may not be typed into, or
    /// nil (nothing focused, not a text field, or it cannot be read).
    /// Replaceable in tests.
    public lazy var typesIntoHiddenField: () -> String? = { [unowned self] in
        // Drive: the shared app, else the frontmost one, where the keys go.
        let pid: pid_t? = mode == .drive ? (targetApp == nil ? frontmostPID() : targetApp.flatMap { Apps.find($0)?.processIdentifier })
                                         : targetPID(at: nil)
        guard let pid, let f = AXNode.application(pid: pid).focused, f.isText || f.isSecure else { return nil }
        return self.fieldNotShown(f)
    }

    /// What the accessibility tree says of `node`'s visibility. A field whose
    /// frame cannot be read is not judged here (an element line on it is
    /// already stale).
    static func liveFieldNotShown(_ node: AXNode) -> String? {
        focusAX.setTimeout(node.element)
        guard let frame = node.frame else { return nil }
        var clips: [CGRect] = []
        var ancestors: [AXNode] = []
        var up = node.parent
        while let a = up, ancestors.count < 64, a.role != "AXWindow", a.role != "AXApplication" {
            ancestors.append(a)
            if ["AXScrollArea", "AXWebArea"].contains(a.role), let f = a.frame { clips.append(f) }
            up = a.parent
        }
        func same(_ a: AXNode, _ b: AXNode) -> Bool { CFEqual(a.element, b.element) }
        let app = AXNode.application(pid: node.pid)
        return FieldVisibility.problem(
            frame: frame, hidden: (node.attr("AXHidden") as? Bool) ?? false,
            window: node.node(kAXWindowAttribute)?.frame, displays: displayBounds, clips: clips,
            hit: { p in
                guard let h = app.element(at: p) else { return .unknown }
                var at: AXNode? = h
                for _ in 0..<8 {
                    guard let n = at else { break }
                    if same(n, node) { return .field }
                    at = n.parent
                }
                return ancestors.contains { same($0, h) } ? .unknown : .other
            })
    }

    /// The same for an element of the table (`type #N`): a password field,
    /// or one whose role cannot be read.
    static func mayBeSecure(_ node: AXNode) -> Bool {
        let ax = focusAX
        ax.setTimeout(node.element)
        return SecureFieldMask.classify(focus: .value(node.element), role: ax.role, subrole: ax.subrole,
                                        frame: ax.frame) != .none
    }

    /// `type #N`: focus the field (or click it), insert the text through AX,
    /// else fall back to key events. In drive mode key events go to the
    /// system, that is to the frontmost app, and AX focus does not bring the
    /// target forward, so the fallback runs only while the target is
    /// frontmost: if it is not, the element's centre is clicked (the pixel
    /// path, with its window checks) and the target must then be frontmost,
    /// otherwise nothing is typed (`off_target_element`). Background mode
    /// posts keys to the target's pid, so it needs no such check.
    /// `axOnly`: no click at the centre; a field that refuses AX focus, or a
    /// drive-mode target that is not frontmost, refuses with `ax_focus_failed`.
    static let axFocusFailed = ExecOutcome(ok: false, error: "ax_focus_failed", via: "none",
                                           observed: ["detail": "the field refused AX focus; nothing was clicked or typed"])

    func typeIntoElement(_ text: String, pid: pid_t, mapping: Mapping?, focus: () -> Bool, axOnly: Bool = false,
                         axInsert: () -> ExecOutcome?, clickCenter: () -> ExecOutcome) -> ExecOutcome {
        if hasNeverTouch && (targetIsNeverTouch() || pidIsNeverTouch(pid)) {
            return ExecOutcome(ok: false, error: "never_touch_app", via: "none")
        }
        var clicked = false
        if !focus() {
            if axOnly { return Self.axFocusFailed }
            let c = clickCenter()
            guard c.ok else { return c }
            clicked = true
        }
        if let out = axInsert() { return out }
        if mode == .drive && frontmostPID() != pid {
            if !clicked {
                if axOnly { return Self.axFocusFailed }
                let c = clickCenter()
                guard c.ok else { return c }
            }
            guard waitFrontmost(pid) else {
                return ExecOutcome(ok: false, error: "off_target_element", via: "none",
                                   observed: ["detail": "target app is not frontmost; keys would reach another app"])
            }
        }
        let prevPreferAX = preferAX
        preferAX = false
        defer { preferAX = prevPreferAX }
        return execute(.type(text: text), mapping: mapping)  // keys to the focused field
    }

    /// Private Drive: the first press on a window of an app that is not in
    /// front only brings the app forward; many apps (Chrome) drop the click
    /// itself, and it would still be reported as done. So the shared app comes
    /// to the front first. Returns the error when nothing may be pressed: it
    /// did not come, or another of its windows now lies under the point
    /// (`stale_target`: the brain looks again and retries).
    func frontBeforePress(_ press: OSEvent) -> String? {
        guard let target = keyTarget(), frontmostPID() != target.pid else { return nil }
        let pointer = pointerLocation()
        let at = CGPoint(x: press.x ?? pointer.x, y: press.y ?? pointer.y)
        let window = windowUnder(target.pid, at)
        guard comesToFront(target) else { return Self.pressOffTarget }
        guard windowUnder(target.pid, at) == window, let stack = windowStack(),
              CaptureSource.offTarget([press], stack: stack, pointer: pointer) == nil else { return "stale_target" }
        return nil
    }

    /// True once the bound process is the frontmost app, asking macOS to
    /// bring it there if it is not.
    func comesToFront(_ target: ProcessIdentity) -> Bool {
        guard targetAlive(target) else { return false }
        if frontmostPID() == target.pid { return true }
        bringForward(target.pid)
        return waitFrontmost(target.pid) && targetAlive(target)
    }

    func waitFrontmost(_ pid: pid_t) -> Bool {
        let deadline = Date().addingTimeInterval(frontmostWait)
        while true {
            if frontmostPID() == pid { return true }
            if !(Date() < deadline) { return false }  // `<` only: see #1167
            usleep(20_000)
        }
    }

    // MARK: - Stop

    /// Release every held key and button. Returns the names released
    /// (for `computer.input.nack.released`).
    @discardableResult
    public func releaseAll() -> [String] {
        selectedAll = nil
        let names = held.names
        guard !names.isEmpty else { return [] }
        // Esc twice, a takeover, a closed connection or a crash: the button
        // goes back to where it went down before it is let go.
        let evs = EventPlanner.releaseAll(&held, at: pressedAt.map { (x: Double($0.x), y: Double($0.y)) })
        pressedAt = nil
        switch mode {
        case .dryRun, .guide: break
        case .drive:
            // Private Drive posted keys to the shared app: release them there.
            let keys: PostTarget = keyPID.map { .process($0) } ?? .system
            for e in evs { try? poster.post(e, to: Self.isKey(e) ? keys : .system) }
        case .background:
            if let pid = lastPID { for e in evs { try? poster.post(e, to: .process(pid)) } }
        }
        return names
    }
}

/// The real WindowServer process, found once by its executable path
/// (proc_pidpath), never by the name a process gives itself.
enum WindowServerProcess {
    static let executable = "/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer"
    /// nil when it cannot be found: then no window is taken for the pointer.
    static let pid: pid_t? = find()

    static func find() -> pid_t? {
        guard let want = realPath(executable) else { return nil }
        let count = proc_listallpids(nil, 0)
        guard count > 0 else { return nil }
        var pids = [pid_t](repeating: 0, count: Int(count) + 64)
        let got = pids.withUnsafeMutableBytes { proc_listallpids($0.baseAddress, Int32($0.count)) }
        guard got > 0 else { return nil }
        var buf = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))  // PROC_PIDPATHINFO_MAXSIZE
        for p in pids.prefix(Int(got)) where p > 0 {
            if proc_pidpath(p, &buf, UInt32(buf.count)) > 0, realPath(String(cString: buf)) == want { return p }
        }
        return nil
    }

    private static func realPath(_ path: String) -> String? {
        guard let r = realpath(path, nil) else { return nil }
        defer { free(r) }
        return String(cString: r)
    }
}
