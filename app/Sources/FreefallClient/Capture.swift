import AppKit
import CoreImage
import CoreMedia
import Foundation
import FreefallCore
import ImageIO
@preconcurrency import ScreenCaptureKit
import UniformTypeIdentifiers

/// One encoded screen frame, ready for the wire.
public struct CapturedFrame: Sendable {
    public var jpeg: Data
    public var seq: UInt32
    public var ts: Double
    public var width: Int
    public var height: Int
    /// The screen area this frame shows: the whole display, or (when cropped
    /// to the target app) the app's windows, as a display-like geometry so
    /// `Mapping` works unchanged.
    public var display: DisplayGeometry
    public var changedRect: [Int]?
    /// The separate areas inside `changedRect` that changed; stays on the client.
    public var changedRects: [[Int]]? = nil
    public var cropped = false
    /// Target-app capture: how many of the app's windows the frame shows.
    public var windows: Int?
    /// When ScreenCaptureKit captured the pixels (session clock, at most `ts`);
    /// nil when unknown, e.g. the gray placeholder frame.
    public var captured: Double?
    /// Blacked-out fields with nothing drawn under them (frame pixels, #96).
    public var undrawn: [[Int]]? = nil

    public var mapping: Mapping { Mapping(shotW: width, shotH: height, display: display) }
    public var meta: FrameMeta {
        FrameMeta(seq: seq, width: width, height: height, display: display.id, scale: display.scale, changedRect: changedRect,
                  region: cropped ? [display.x, display.y, display.widthPt, display.heightPt] : nil, windows: windows,
                  captured: captured.map { min($0, ts) }, undrawn: undrawn)
    }
}

public struct CaptureOptions: Sendable {
    public var maxFPS: Double = 4
    public var maxEdge: Int = 1280
    public var jpegQuality: Double = 0.7
    /// Send at least one frame this often even when nothing changed (s).
    public var heartbeat: Double = 1.0
    /// Let the model see Freefall's own windows (overlay, popover).
    public var includeOwnWindows = false
    /// Black out password manager windows (PasswordManagers) in every frame,
    /// on the whole screen and in Private mode. On unless Settings turns it off.
    public var hidePasswordManagers = true
    /// `screen`: the whole display, every window. `app` (Private mode): only
    /// `targetApp`'s windows, masked; nothing at all without a target app.
    public var mode: CaptureMode = .defaultMode
    /// The app input is aimed at (name, bundle id or pid). In `app` mode
    /// only its windows are captured, at their screen positions.
    public var targetApp: String?
    /// Bundle ids of apps the user chose to never touch: excluded from the
    /// ScreenCaptureKit filter when possible and blacked out per frame.
    public var neverTouchBundleIDs: Set<String> = []
    /// Private mode with a target app: mask, crop and bind to its process.
    public var guardsFrames: Bool { mode.guardsFrames(targetApp: targetApp) }
    /// How long a just-launched target app gets to appear on screen.
    public var targetWait: Double = 5
    /// With a target app, crop frames to the bounding box of its windows
    /// instead of sending the whole display with everything else black.
    /// Fewer pixels to encode and upload, fewer image tokens, and larger
    /// targets for the model to point at. The window mask still applies.
    public var cropToTarget = true
    public var displayID: CGDirectDisplayID = CGMainDisplayID()
    public init() {}
}

/// Whole-display ScreenCaptureKit filter composition. Pure, so exclusions are
/// testable without real windows: Freefall's own app is excluded by
/// application (not by a snapshot of its current windows), and running Never
/// touch apps are excluded by application as well.
public enum CaptureFilterComposition: Equatable, Sendable {
    case excludeApplications(pids: Set<pid_t>, exceptingWindowIDs: Set<UInt32>)
    case excludeWindows(Set<UInt32>)

    public var excludedApplicationPIDs: Set<pid_t> {
        switch self {
        case .excludeApplications(let pids, _): return pids
        case .excludeWindows: return []
        }
    }
}

/// Tracks which running never-touch apps the live SCStream filter was last
/// rebuilt for. Both the refresh check and the recorded set come from the
/// same NSWorkspace running-app source; ScreenCaptureKit's app list can omit
/// windowless helpers. A launch or a new pid (an app relaunched or a helper
/// opening) triggers a fresh SCContentFilter.
public struct NeverTouchFilterTracker: Equatable, Sendable {
    private let neverTouch: Set<String>
    private(set) var appliedPIDs: Set<pid_t>

    public init(neverTouch: Set<String>, apps: [(pid: pid_t, bundleID: String?)]) {
        self.neverTouch = NeverTouchApps.normalized(neverTouch)
        self.appliedPIDs = Self.matchingPIDs(apps: apps, ids: self.neverTouch)
    }

    public static func matchingPIDs(apps: [(pid: pid_t, bundleID: String?)], ids: Set<String>) -> Set<pid_t> {
        let active = NeverTouchApps.normalized(ids)
        guard !active.isEmpty else { return [] }
        return Set(apps.filter { NeverTouchApps.matches(bundleID: $0.bundleID, ids: active) }.map(\.pid))
    }

    public func needsRefresh(apps: [(pid: pid_t, bundleID: String?)]) -> Bool {
        Self.matchingPIDs(apps: apps, ids: neverTouch) != appliedPIDs
    }

    public mutating func markApplied(apps: [(pid: pid_t, bundleID: String?)]) {
        appliedPIDs = Self.matchingPIDs(apps: apps, ids: neverTouch)
    }
}

/// Continuous ScreenCaptureKit capture of one display, change-gated by
/// SCFrameStatus plus a cheap luma diff, downscaled, JPEG, session-clock
/// timestamped, with strictly increasing sequence numbers.
public final class ScreenCapturer: NSObject, SCStreamOutput, SCStreamDelegate {
    public let options: CaptureOptions
    let clock: SessionClock
    let onFrame: (CapturedFrame) -> Void
    public var onError: ((String) -> Void)?
    /// The stream stopped: the system stopped it (its display slept, was
    /// unplugged or replaced) or the user did (`stoppedByUser`). Not called
    /// for `stop()`.
    public var onStop: ((Error) -> Void)?
    /// Diagnostics (target window changes, region switches), logged only,
    /// never sent to the brain.
    public var onLog: ((LogLine) -> Void)?
    var stream: SCStream?
    let queue = DispatchQueue(label: "freefall.capture")
    var gate = FrameGate()
    // The sample grid advances before masking and encoding. If a changed
    // frame never reaches history, the next send must cover that gap.
    private var missedChange = false
    var seq: UInt32 = 0
    var lastSent: Double = -1
    /// Everything an encoded frame is made of. Two frames with equal inputs
    /// are the same picture.
    struct FrameInputs {
        let layout: FrameLayout
        /// Hash and packed 32-bit BGRA rows, for heartbeats only. `FrameGate`
        /// compares a coarse grid, so its "unchanged" can miss a small
        /// change; the heartbeat is what delivers it.
        var digest: Int
        var pixels: Data
    }

    /// The last encoded frame and what it was made of. A heartbeat with equal
    /// inputs sends it again, so a quiet screen costs no encode. Capture queue only.
    var lastEncoded: (inputs: FrameInputs, jpeg: Data, windows: Int?, undrawn: [[Int]])?
    /// Hash of a pixel buffer's active rows, checked before the byte-for-byte
    /// comparison. Replaceable in tests to exercise hash collisions.
    var pixelDigest: (CVPixelBuffer) -> Int? = { ScreenCapturer.digest($0) }
    let ci = CIContext(options: [.cacheIntermediates: false])
    var display: DisplayGeometry
    public private(set) var framesSeen = 0
    public private(set) var framesSent = 0

    public init(options: CaptureOptions, clock: SessionClock, onFrame: @escaping (CapturedFrame) -> Void) {
        self.options = options
        self.clock = clock
        self.onFrame = onFrame
        self.display = Displays.geometry(for: options.displayID)
        self.fullDisplay = display
    }

    public static var hasPermission: Bool { CGPreflightScreenCaptureAccess() }

    /// Error code for a Private-mode target on the Never touch list; the
    /// session maps it to an explicit user-facing message.
    public static let neverTouchErrorCode = 4

    static func neverTouchError(_ target: String) -> NSError {
        NSError(domain: "Freefall", code: neverTouchErrorCode, userInfo: [NSLocalizedDescriptionKey:
            "never_touch_app: target app '\(target)' is on the Never touch list; not capturing anything"])
    }

    /// The running process for `targetApp`: a pid, or the same lookup the
    /// executor uses (bundle id, then name), so capture and input agree on
    /// one process even when a second instance of the app is running.
    static func targetProcess(_ target: String) -> NSRunningApplication? {
        if let pid = Int32(target) { return NSRunningApplication(processIdentifier: pid) }
        return Apps.find(target)
    }

    /// The target's SCRunningApplication, matched by pid, when that process
    /// has a normal window on screen (all of its windows are searched).
    static func capturableApp(pid: pid_t, in content: SCShareableContent) -> SCRunningApplication? {
        let wins = content.windows.compactMap { w in
            w.owningApplication.map { CaptureSource.Window(pid: $0.processID, onScreen: w.isOnScreen, layer: w.windowLayer) }
        }
        guard CaptureSource.capturable(pid: pid, windows: wins) else { return nil }
        return content.applications.first { $0.processID == pid }
    }

    public func start() async throws {
        wireMaskLog()
        var content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        // A just-launched app can take a moment to appear in the shareable
        // content. Wait for it; never fall back to the whole display, or the
        // model would see everything else on screen.
        var targetApp: SCRunningApplication?
        var running: NSRunningApplication?
        if options.mode == .app, let target = options.targetApp {
            // A never-touch target is refused before the wait and before any
            // frame can leave; never fall back to the whole display.
            running = Self.targetProcess(target)
            if NeverTouchApps.blocksTarget(targetApp: target, bundleID: running?.bundleIdentifier,
                                           ids: options.neverTouchBundleIDs) {
                throw Self.neverTouchError(target)
            }
            let deadline = Date().addingTimeInterval(options.targetWait)
            while true {
                running = Self.targetProcess(target)
                if NeverTouchApps.blocksTarget(targetApp: target, bundleID: running?.bundleIdentifier,
                                               ids: options.neverTouchBundleIDs) {
                    throw Self.neverTouchError(target)
                }
                if let pid = running?.processIdentifier { targetApp = Self.capturableApp(pid: pid, in: content) }
                if targetApp != nil || !(Date() < deadline) { break }  // `<` only: see #1167
                try await Task.sleep(nanoseconds: 250_000_000)
                content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            }
        }
        if stopped { throw Self.stoppedError }  // stop() during the startup wait
        let plan = CaptureSource.choose(mode: options.mode, targetApp: options.targetApp, appCapturable: targetApp != nil,
                                        targetBundleID: running?.bundleIdentifier, neverTouch: options.neverTouchBundleIDs)
        if plan == .refuse {
            if NeverTouchApps.blocksTarget(targetApp: options.targetApp, bundleID: running?.bundleIdentifier,
                                           ids: options.neverTouchBundleIDs) {
                throw Self.neverTouchError(options.targetApp ?? "")
            }
            let why = options.targetApp.map { "target app '\($0)' has no capturable window; not capturing anything else" }
                ?? "Private mode needs an app to share; not capturing anything"
            throw NSError(domain: "Freefall", code: 2, userInfo: [NSLocalizedDescriptionKey: why])
        }
        // With a target app, capture the display that holds its first
        // on-screen window (it may live on a secondary display).
        var displayID = options.displayID
        if let app = targetApp, let w = content.windows.first(where: {
            $0.owningApplication?.processID == app.processID && $0.isOnScreen && $0.windowLayer == 0
        }), let d = content.displays.first(where: { $0.frame.contains(CGPoint(x: w.frame.midX, y: w.frame.midY)) }) {
            displayID = d.displayID
        }
        guard let scDisplay = content.displays.first(where: { $0.displayID == displayID }) ?? content.displays.first else {
            throw NSError(domain: "Freefall", code: 1, userInfo: [NSLocalizedDescriptionKey: "no display to capture"])
        }
        fullDisplay = Displays.geometry(for: scDisplay.displayID)
        display = fullDisplay
        let me = ProcessInfo.processInfo.processIdentifier
        let filter: SCContentFilter
        switch plan {
        case .targetApp:
            // Bind to this process instance (pid + start time) for the whole
            // capture; a later owner of the same pid is never captured.
            guard let app = targetApp, let id = ProcessIdentity.of(app.processID) else { throw Self.stoppedError }
            filter = Self.appFilter(scDisplay, app: app)
            bound = id
            // Crop only here, to the process matched and bound above.
            if options.cropToTarget {
                targetPID = id.pid
                if let r = Self.appRegion(pid: id.pid, in: fullDisplay) { display = r }
                onLog?("capture region \(public: Self.describe(display)); windows: \(public: Self.regionWindows(pid: id.pid))")
            }
        case .display:
            // Whole display: only in screen mode, never in Private mode.
            guard options.mode == .screen else { throw Self.stoppedError }
            filter = Self.displayFilter(scDisplay, content: content, includeOwn: options.includeOwnWindows, me: me,
                                        neverTouch: options.neverTouchBundleIDs)
            captureDisplay = scDisplay
            neverTouchTracker = NeverTouchFilterTracker(neverTouch: options.neverTouchBundleIDs,
                                                         apps: Self.neverTouchRunningApps())
            followDrawLayer(scDisplay)
            followNeverTouchApps()
        case .refuse:
            throw Self.stoppedError  // handled above; never capture on refuse
        }
        let s = SCStream(filter: filter, configuration: configuration(for: display), delegate: self)
        try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        if stopped { throw Self.stoppedError }
        try await s.startCapture()
        stream = s
        lastRegionCheck = clock.now()
        beginWatchdog(filter: filter)
        if stopped { stop() }  // stop() raced the asynchronous start
    }

    static let stoppedError = NSError(domain: "Freefall", code: 3, userInfo: [NSLocalizedDescriptionKey: "capture stopped"])

    /// Set once by stop() (or when the bound process goes away); no frame is
    /// emitted afterwards.
    private let stopLock = NSLock()
    private var _stopped = false
    // A system stop ends this stream, but the session still needs to see
    // stopped == false to schedule a new capturer.
    private var streamEnded = false
    private var canSendFrames: Bool {
        stopLock.lock(); defer { stopLock.unlock() }
        return !_stopped && !streamEnded
    }

    var stopped: Bool {
        stopLock.lock(); defer { stopLock.unlock() }
        return _stopped
    }

    var fullDisplay: DisplayGeometry
    var targetPID: pid_t?
    var lastRegionCheck: Double = 0

    /// `full`: the display the stream captures (default: the current one).
    func configuration(for area: DisplayGeometry, full: DisplayGeometry? = nil) -> SCStreamConfiguration {
        let full = full ?? fullDisplay
        let cfg = SCStreamConfiguration()
        let (w, h) = Mapping.frameSize(widthPt: area.widthPt, heightPt: area.heightPt, scale: area.scale, maxEdge: options.maxEdge)
        cfg.width = w
        cfg.height = h
        if area != full {
            cfg.sourceRect = CGRect(x: area.x - full.x, y: area.y - full.y, width: area.widthPt, height: area.heightPt)
        }
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(max(1, options.maxFPS.rounded())))
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.showsCursor = true
        cfg.queueDepth = 3
        return cfg
    }

    /// The crop for `pid`: the bounding box of exactly the windows the mask
    /// keeps (on-screen, layer 0; `windowBounds`), padded and clipped to the
    /// display. Nil when the app shows no such window there.
    ///
    /// It used to take every window of the process in any state and most
    /// layers, so a popup opened by typing, the capture indicator or a window
    /// on another Space could stretch the crop (872x776, 1280x439 seen live)
    /// while the mask still blacked those windows out.
    public static func appRegion(pid: pid_t, in display: DisplayGeometry, pad: Double = 8) -> DisplayGeometry? {
        CaptureSource.cropRegion(windows: windowBounds(pid: pid), display: display, pad: pad)
    }

    /// Private mode's filter: only the bound app's windows on `d`.
    static func appFilter(_ d: SCDisplay, app: SCRunningApplication) -> SCContentFilter {
        SCContentFilter(display: d, including: [app], exceptingWindows: [])
    }

    /// The display the shared app moved to, or nil. A move only when every
    /// normal window has left the original display and all of them fit on
    /// one other display: a hidden, straddling or split app is not a move.
    /// (From public #852 by jiangjiangshishi123.)
    static func movedDisplay(from original: UInt32, displays: [DisplayGeometry],
                             windows: [(x: Double, y: Double, w: Double, h: Double)]) -> UInt32? {
        let rects = windows.filter { $0.w >= 8 && $0.h >= 8 }.map { CGRect(x: $0.x, y: $0.y, width: $0.w, height: $0.h) }
        guard !rects.isEmpty else { return nil }
        var destination: UInt32?
        for display in displays {
            let area = CGRect(x: display.x, y: display.y, width: display.widthPt, height: display.heightPt)
            if display.id == original && rects.contains(where: { area.intersects($0) }) { return nil }
            if rects.allSatisfy({ area.contains($0) }) {
                guard destination == nil else { return nil }
                destination = display.id
            }
        }
        return destination
    }

    // MARK: Display moves (public #844)

    /// A finished move: the new display, the area frames show, and the filter now on the stream.
    struct DisplayMove {
        var full: DisplayGeometry
        var area: DisplayGeometry
        var filter: SCContentFilter?
    }

    /// The bound app's on-screen normal windows (Quartz points). Replaceable in tests.
    var appWindows: (pid_t) -> [(x: Double, y: Double, w: Double, h: Double)] = { ScreenCapturer.windowBounds(pid: $0) }
    /// Every connected display. Replaceable in tests.
    var displays: () -> [DisplayGeometry] = { Displays.all() }
    /// The display a move is waiting for; every frame is dropped meanwhile.
    var movingTo: UInt32?
    var moveFailReported: UInt32?
    /// Bumped whenever the filter changes: a snapshot asked for before is dropped.
    var filterGeneration = 0

    /// Point the running stream at display `dest` with the same Private-mode
    /// filter (only the bound process instance) and crop rule, then answer
    /// with the new geometry, or nil when it could not. Replaceable in tests.
    lazy var retarget: (UInt32, ProcessIdentity, @escaping (DisplayMove?) -> Void) -> Void = { [weak self] dest, id, done in
        guard let self, let s = self.stream else { return done(nil) }
        let crop = self.options.cropToTarget
        Task {
            guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false),
                  let d = content.displays.first(where: { $0.displayID == dest }),
                  ProcessIdentity.stillBound(id, current: ProcessIdentity.of(id.pid)),
                  let app = ScreenCapturer.capturableApp(pid: id.pid, in: content) else { return done(nil) }
            let full = Displays.geometry(for: dest)
            let area = crop ? (ScreenCapturer.appRegion(pid: id.pid, in: full) ?? full) : full
            let filter = ScreenCapturer.appFilter(d, app: app)
            do {
                try await s.updateContentFilter(filter)
                try await s.updateConfiguration(self.configuration(for: area, full: full))
            } catch {
                return done(nil)
            }
            done(DisplayMove(full: full, area: area, filter: filter))
        }
    }

    /// The shared app's windows all moved to another display: the stream's
    /// filter stays on the display capture started on, so frames there show
    /// no window and the view stalls. Move the filter to the new display.
    /// From the moment the move is seen until the new filter and
    /// configuration are live, every frame is dropped, so nothing of the old
    /// display (or mapped with its geometry) goes out after the move. A failed
    /// move keeps dropping and is tried again a second later.
    /// Returns true while a move is in progress. Runs on the capture queue.
    func followDisplay(_ id: ProcessIdentity) -> Bool {
        guard let dest = Self.movedDisplay(from: fullDisplay.id, displays: displays(), windows: appWindows(id.pid)) else {
            movingTo = nil  // back on (or partly on) the capture display, or hidden: no move
            return false
        }
        if movingTo != dest { onLog?("capture display \(public: fullDisplay.id) -> \(public: dest): the shared app moved") }
        movingTo = dest
        regionPending = true
        filterGeneration &+= 1
        retarget(dest, id) { [weak self] move in
            guard let self else { return }
            let applied = mach_absolute_time()
            self.queue.async {
                self.regionPending = false
                guard let move, !self.stopped, self.movingTo == dest else {
                    if move == nil, self.moveFailReported != dest {
                        self.moveFailReported = dest
                        self.onError?("capture could not follow the shared app to another display; retrying, reconnect if it stays blank")
                    }
                    return
                }
                self.fullDisplay = move.full
                self.display = move.area
                if let filter = move.filter { self.snapshotFilter = filter }
                self.filterGeneration &+= 1
                self.regionSince = applied
                self.gate.reset()
                self.movingTo = nil
                self.moveFailReported = nil
                self.onLog?("capture region \(public: Self.describe(move.area)) on display \(public: move.full.id)")
            }
        }
        return true
    }

    /// Follow the target app's windows (moved to another display, moved,
    /// resized, a dialog opened). Runs on the capture queue at most once a second.
    func refreshRegionIfDue() {
        guard let id = bound, !regionPending, clock.now() - lastRegionCheck >= 1 else { return }
        lastRegionCheck = clock.now()
        if followDisplay(id) { return }
        guard let pid = targetPID, let s = stream else { return }
        if let onLog {
            // Diagnostics: every change in the process's windows (any layer,
            // on screen or not), even when the crop does not move.
            let wins = Self.regionWindows(pid: pid)
            if wins != lastWindowsLogged {
                lastWindowsLogged = wins
                onLog("capture windows: \(public: wins)")
            }
        }
        // No window to crop to (closed, minimised, screen locked): keep the
        // current crop instead of widening to the whole display. The mask
        // drops frames that show no window anyway.
        guard let next = Self.appRegion(pid: pid, in: fullDisplay), next != display else { return }
        onLog?("capture region \(public: Self.describe(display)) -> \(public: Self.describe(next))")
        // Until the new configuration is live, frames are dropped; afterwards
        // only frames captured after the switch (and of the new size) are
        // used, so no frame is masked or mapped with the other geometry.
        regionPending = true
        s.updateConfiguration(configuration(for: next)) { [weak self] error in
            guard let self else { return }
            let applied = mach_absolute_time()
            self.queue.async {
                if error == nil {
                    self.display = next
                    self.regionSince = applied
                    self.gate.reset()
                }
                self.regionPending = false
            }
        }
    }

    static func describe(_ g: DisplayGeometry) -> String {
        "\(Int(g.x)),\(Int(g.y)) \(Int(g.widthPt))x\(Int(g.heightPt))pt"
    }

    var lastWindowsLogged = ""

    /// Diagnostics: every window of `pid` (any layer, on screen or not), with
    /// the fields that decide whether the mask and crop (windowBounds) count it.
    static func regionWindows(pid: pid_t) -> String {
        guard let list = CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        else { return "?" }
        return list.compactMap { w -> String? in
            guard (w[kCGWindowOwnerPID as String] as? Int).map(pid_t.init) == pid,
                  let b = w[kCGWindowBounds as String] as? NSDictionary,
                  let r = CGRect(dictionaryRepresentation: b as CFDictionary), r.width >= 8, r.height >= 8 else { return nil }
            let layer = w[kCGWindowLayer as String] as? Int ?? -1
            let on = w[kCGWindowIsOnscreen as String] as? Bool ?? false
            let alpha = w[kCGWindowAlpha as String] as? Double ?? 1
            return "[layer \(layer) onscreen \(on) alpha \(alpha) \(Int(r.minX)),\(Int(r.minY)) \(Int(r.width))x\(Int(r.height))]"
        }.joined(separator: " ")
    }

    /// Capture-queue state for region switches (see refreshRegionIfDue).
    var regionPending = false
    var regionSince: UInt64 = 0

    /// The geometry `pb` was captured with, or nil when the frame may belong
    /// to a configuration other than the current one.
    func geometry(of pb: CVPixelBuffer, displayTime: UInt64?) -> DisplayGeometry? {
        if regionPending || movingTo != nil { return nil }
        if let t = displayTime, t < regionSince { return nil }
        let (w, h) = Mapping.frameSize(widthPt: display.widthPt, heightPt: display.heightPt, scale: display.scale, maxEdge: options.maxEdge)
        guard CVPixelBufferGetWidth(pb) == w, CVPixelBufferGetHeight(pb) == h else { return nil }
        return display
    }

    /// The whole-display filter plan: own app (when not included) and running
    /// never-touch apps excluded by application, with the drawing layer
    /// excepted when visible.
    public static func filterComposition(includeOwn: Bool, drawVisible: Bool, drawWindows: [UInt32], me: pid_t,
                                         apps: [(pid: pid_t, bundleID: String?)],
                                         windows: [(id: UInt32, pid: pid_t)] = [],
                                         neverTouch: Set<String>) -> CaptureFilterComposition
    {
        let neverTouchPIDs = NeverTouchFilterTracker.matchingPIDs(apps: apps, ids: neverTouch)
        let draw = Set(drawWindows)
        if !includeOwn {
            // Exclude Freefall's whole application so pills/popovers created
            // after capture starts are still hidden; only visible drawings
            // (if any) are excepted.
            return .excludeApplications(pids: neverTouchPIDs.union([me]),
                                        exceptingWindowIDs: drawVisible ? draw : [])
        }
        if !drawVisible, !draw.isEmpty {
            if neverTouchPIDs.isEmpty { return .excludeWindows(draw) }
            let ownVisible = Set(windows.filter { $0.pid == me && !draw.contains($0.id) }.map(\.id))
            return .excludeApplications(pids: neverTouchPIDs.union([me]), exceptingWindowIDs: ownVisible)
        }
        if neverTouchPIDs.isEmpty { return .excludeWindows([]) }
        return .excludeApplications(pids: neverTouchPIDs, exceptingWindowIDs: [])
    }

    static func appSnapshots(_ apps: [SCRunningApplication]) -> [(pid: pid_t, bundleID: String?)] {
        apps.map { (pid: $0.processID, bundleID: $0.bundleIdentifier) }
    }

    /// Running apps as NSWorkspace reports them: the single source for both
    /// the Never touch refresh check and the set recorded as applied.
    /// ScreenCaptureKit's applications can omit windowless helpers, so mixing
    /// the two lists would keep needsRefresh true forever.
    static func neverTouchRunningApps() -> [(pid: pid_t, bundleID: String?)] {
        NSWorkspace.shared.runningApplications.map { (pid: $0.processIdentifier, bundleID: $0.bundleIdentifier) }
    }

    static func windowSnapshots(_ windows: [SCWindow]) -> [(id: UInt32, pid: pid_t)] {
        windows.compactMap { w in
            guard let pid = w.owningApplication?.processID else { return nil }
            return (id: w.windowID, pid: pid)
        }
    }

    /// Test seam: whether a launch/new pid of a listed app needs a fresh
    /// SCContentFilter. The live capturer calls this from its refresh path.
    func shouldRefreshNeverTouchFilter(apps: [(pid: pid_t, bundleID: String?)]) -> Bool {
        neverTouchTracker?.needsRefresh(apps: apps) ?? false
    }

    /// Test seam: record the running apps represented by the filter just applied.
    func markNeverTouchFilterApplied(apps: [(pid: pid_t, bundleID: String?)]) {
        neverTouchTracker?.markApplied(apps: apps)
    }

    /// The whole display, with Freefall's own windows left out except the
    /// drawing layer while the model may see its drawings (OwnWindowFilter),
    /// and with running never-touch apps excluded by application.
    static func displayFilter(_ d: SCDisplay, content: SCShareableContent, includeOwn: Bool, me: pid_t,
                              neverTouch: Set<String> = []) -> SCContentFilter {
        let layer = OwnWindows.drawLayer()
        let plan = filterComposition(includeOwn: includeOwn, drawVisible: layer.visible, drawWindows: layer.ids, me: me,
                                     apps: appSnapshots(content.applications), windows: windowSnapshots(content.windows),
                                     neverTouch: neverTouch)
        switch plan {
        case .excludeApplications(let pids, let excepting):
            let excluded = content.applications.filter { pids.contains($0.processID) }
            let keep = content.windows.filter { excepting.contains($0.windowID) }
            return SCContentFilter(display: d, excludingApplications: excluded, exceptingWindows: keep)
        case .excludeWindows(let ids):
            return SCContentFilter(display: d, excludingWindows: content.windows.filter { ids.contains($0.windowID) })
        }
    }

    var drawObserver: NSObjectProtocol?
    var neverTouchObserver: NSObjectProtocol?
    var captureDisplay: SCDisplay?
    var neverTouchTracker: NeverTouchFilterTracker?
    var neverTouchRefreshPending = false
    var lastNeverTouchCheck: Double = 0

    /// The drawing panels were rebuilt or the user hid or showed them to the
    /// model: rebuild the filter of a running full-display capture.
    func followDrawLayer(_ d: SCDisplay) {
        guard drawObserver == nil else { return }
        let includeOwn = options.includeOwnWindows
        let neverTouch = options.neverTouchBundleIDs
        drawObserver = NotificationCenter.default.addObserver(forName: DrawOverlayController.windowsChanged, object: nil,
                                                              queue: .main) { [weak self] _ in
            guard let self, let s = self.stream else { return }
            let requested = Self.neverTouchRunningApps()
            Task {
                guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
                else { return }
                let me = ProcessInfo.processInfo.processIdentifier
                let filter = Self.displayFilter(d, content: content, includeOwn: includeOwn, me: me, neverTouch: neverTouch)
                try? await s.updateContentFilter(filter)
                self.queue.async { [weak self] in
                    self?.snapshotFilter = filter  // quiet-stream snapshots see the same windows
                    self?.markNeverTouchFilterApplied(apps: requested)
                }
            }
        }
    }

    /// A listed never-touch app launched (or appeared): refresh the filter so
    /// its application is excluded at the window-server level too. The
    /// per-frame blackout mask stays active as defense in depth.
    func followNeverTouchApps() {
        guard neverTouchObserver == nil, NeverTouchApps.isActive(options.neverTouchBundleIDs) else { return }
        neverTouchObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didLaunchApplicationNotification, object: nil, queue: .main
        ) { [weak self] _ in
            guard let self else { return }
            self.queue.async { [weak self] in self?.refreshNeverTouchFilterIfDue(force: true) }
        }
    }

    /// Runs on the capture queue at most once a second (and immediately on a
    /// launch notification): detects a newly running listed app and rebuilds
    /// the SCContentFilter on a fresh SCShareableContent snapshot.
    func refreshNeverTouchFilterIfDue(force: Bool = false) {
        guard let tracker = neverTouchTracker, let s = stream, let d = captureDisplay,
              !neverTouchRefreshPending, !stopped else { return }
        if !force, clock.now() - lastNeverTouchCheck < 1 { return }
        lastNeverTouchCheck = clock.now()
        let running = Self.neverTouchRunningApps()
        guard tracker.needsRefresh(apps: running) else { return }
        neverTouchRefreshPending = true
        let includeOwn = options.includeOwnWindows
        let neverTouch = options.neverTouchBundleIDs
        let me = ProcessInfo.processInfo.processIdentifier
        Task { [weak self] in
            guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            else {
                self?.queue.async { [weak self] in self?.neverTouchRefreshPending = false }
                return
            }
            let filter = Self.displayFilter(d, content: content, includeOwn: includeOwn, me: me, neverTouch: neverTouch)
            try? await s.updateContentFilter(filter)
            self?.queue.async { [weak self] in
                guard let self else { return }
                self.snapshotFilter = filter  // quiet-stream snapshots see the same windows
                // Record the requested NSWorkspace running set (the source
                // needsRefresh checks), not content.applications (which can
                // omit windowless helpers and would loop every second).
                self.markNeverTouchFilterApplied(apps: running)
                self.neverTouchRefreshPending = false
            }
        }
    }

    public func stop() {
        if let o = drawObserver { NotificationCenter.default.removeObserver(o); drawObserver = nil }
        if let o = neverTouchObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(o)
            neverTouchObserver = nil
        }
        captureDisplay = nil
        stopLock.lock()
        _stopped = true
        stopLock.unlock()
        stopWatchdog()
        let s = stream
        stream = nil
        Task { try? await s?.stopCapture() }
    }

    /// The target process instance this capture is bound to (nil without a target app).
    var bound: ProcessIdentity?

    /// Password fields to black out of every frame (SecureFieldMask): the
    /// shared app's in Private mode, the whole screen's otherwise. A held
    /// verdict sends nothing. Replaceable in tests.
    var secureFields: (SecureFieldMask.Scope) -> SecureFieldMask.Verdict = { SecureFieldMask.shared.verdict($0) }
    /// The last reason frames were held, so the log says it once per change.
    var lastHold: SecureFieldMask.Hold?
    /// When the current hold began (session clock), and whether it was
    /// reported: after `holdReportAfter` s of holding, `onHold` tells the
    /// session (reason, since), and again with nil once frames flow.
    var holdSince: Double?
    var holdReported: SecureFieldMask.Hold?
    var holdReportAfter = 2.0
    public var onHold: ((SecureFieldMask.Hold?, Double) -> Void)?
    /// A hold the session lets through (`MailBodyFocus.shouldLift`): the
    /// fields to black out instead, or nil to hold. Asked for every held
    /// frame; password-manager windows are added after it as always.
    var liftHold: ((SecureFieldMask.Hold, SecureFieldMask.Scope) -> [CGRect]?)?
    /// Frames go out under a lifted hold (true), or not any more (false).
    var onLift: ((Bool) -> Void)?
    var lifted = false
    /// The mask's own log lines go to this capturer's log.
    func wireMaskLog() {
        SecureFieldMask.shared.onLog = { [weak self] in self?.onLog?($0) }
    }
    public static let needsAccessibility = accessibilityMessage(page: ControlPermission.page())

    /// Names the page that holds the switch on this macOS: Device Control and
    /// Data Access on 27.0 to 27.2, not Accessibility (public #1582, #1595).
    static func accessibilityMessage(page: String) -> String {
        "Freefall needs Accessibility access to hide password fields, so no screen is sent until it is allowed in System Settings > Privacy & Security > \(page)."
    }

    public static let accessibilityProbeFailed = "Capture paused: macOS shows Accessibility on, but Freefall could not verify password masking. Freefall has not sent this frame."

    /// On-screen windows now, as CGWindowListCopyWindowInfo reports them.
    /// Replaceable in tests.
    var windowList: () -> [[String: Any]] = {
        CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    }

    /// Password manager windows on screen now (Quartz points), blacked out
    /// with the password fields. In Private mode only the bound app's own
    /// windows can cover its vaults in the frame. Replaceable in tests.
    lazy var passwordManagerWindows: () -> [CGRect] = { [weak self] in
        guard let self else { return [] }
        let target = self.options.guardsFrames ? self.bound?.pid : nil
        return PasswordManagers.rects(self.windowList(), capturedPID: target) {
            NSRunningApplication(processIdentifier: $0)?.bundleIdentifier
        }
    }

    /// The list read for the previous frame: it was current before this
    /// frame's pixels were captured.
    var lastPasswordManagerWindows: [CGRect] = []

    /// The windows read before this frame was captured (the last read) and
    /// now, after it arrived: a vault that opened or closed in between is
    /// blacked out either way.
    func hiddenWindows() -> [CGRect] {
        guard options.hidePasswordManagers else { return [] }
        let now = passwordManagerWindows()
        defer { lastPasswordManagerWindows = now }
        return lastPasswordManagerWindows + now
    }

    /// A lifted hold ends: the page reads again, or the hold is back.
    func endLift() {
        guard lifted else { return }
        lifted = false
        onLift?(false)
    }

    /// The fields to mask, or nil when this frame is held.
    func maskFields(_ scope: SecureFieldMask.Scope) -> [CGRect]? {
        switch secureFields(scope) {
        case .mask(let fields):
            endLift()
            if lastHold != nil { onLog?("frames resumed: password fields can be hidden again") }
            lastHold = nil
            if holdReported != nil { onHold?(nil, holdSince ?? 0) }
            holdSince = nil
            holdReported = nil
            return fields
        case .hold(let why):
            if let fields = liftHold?(why, scope) {
                // Sent anyway: the brain sees frames flow, and is told why.
                if !lifted {
                    lifted = true
                    onLog?(MailBodyFocus.unreadableLog)
                    onLift?(true)
                }
                if holdReported != nil { onHold?(nil, holdSince ?? 0) }
                holdSince = nil
                holdReported = nil
                lastHold = nil
                return fields
            }
            endLift()
            let now = clock.now()
            let since = holdSince ?? now
            holdSince = since
            if now - since >= holdReportAfter, holdReported != why {
                holdReported = why
                onHold?(why, since)
            }
            if lastHold != why {
                lastHold = why
                onLog?("\(public: why.rawValue)")
                if why == .noAccess { onError?(Self.needsAccessibility) }
            }
            return nil
        }
    }

    public func stream(_ stream: SCStream, didStopWithError error: Error) { streamStopped(error) }

    /// The system stopped the stream. The session starts a new capture; until
    /// then the watchdog must not take the dead stream's silence for a quiet
    /// screen and send pictures of its old display.
    func streamStopped(_ error: Error) {
        stopLock.lock()
        streamEnded = true
        stopLock.unlock()
        stopWatchdog()
        onError?("capture stopped: \(error.localizedDescription)")
        onStop?(error)
    }

    public func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen else { return }
        lastCallback = clock.now()
        guard sb.isValid, let pb = sb.imageBuffer else { return }
        let info = (CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]])?.first
        let displayTime = (info?[.displayTime] as? NSNumber)?.uint64Value
        // When these pixels were on screen (an idle frame: nothing changed
        // since), so the brain can place the frame after an input it saw
        // posted even when the frame beats that input's acknowledgement.
        let captured = displayTime.flatMap { clock.at(hostTicks: $0) }
        let status = (info?[.status] as? Int).flatMap { SCFrameStatus(rawValue: $0) }
        process(pb, status: status, displayTime: displayTime, captured: captured)
    }

    // MARK: Quiet streams (public #1307)

    /// When the stream last called back (session clock).
    var lastCallback: Double = -1
    var snapshotPending = false
    var watchdog: DispatchSourceTimer?
    /// The stream's current content filter, for `snapshot`.
    var snapshotFilter: SCContentFilter?
    /// One fresh picture with the stream's own filter and `cfg`, or nil.
    /// Replaceable in tests.
    lazy var snapshot: (SCStreamConfiguration, @escaping (CVPixelBuffer?) -> Void) -> Void = { [weak self] cfg, done in
        guard let filter = self?.snapshotFilter else { return done(nil) }
        SCScreenshotManager.captureSampleBuffer(contentFilter: filter, configuration: cfg) { sb, _ in done(sb?.imageBuffer) }
    }

    /// ScreenCaptureKit can stop calling back on a quiet display (a still
    /// window on a 1x external display sent no idle frames for 8.9 s), and
    /// the heartbeat only runs inside a callback. When neither a callback nor
    /// a frame came for a whole heartbeat, ask once for a fresh screenshot
    /// with the same filter and configuration and handle it like a stream
    /// frame: same geometry check, Private-mode binding and password mask.
    /// New pixels, never an old frame with a new time. Runs on the capture queue.
    func quietTick() {
        guard canSendFrames, !snapshotPending, !regionPending else { return }
        let asked = clock.now()
        guard asked - lastCallback >= options.heartbeat, asked - lastSent >= options.heartbeat else { return }
        snapshotPending = true
        let generation = filterGeneration
        snapshot(configuration(for: display)) { [weak self] pb in
            guard let self else { return }
            self.queue.async {
                self.snapshotPending = false
                // A stream callback since speaks for the screen itself; a
                // filter change since (display move) makes the picture stale.
                guard let pb, self.canSendFrames, self.lastCallback < asked, self.filterGeneration == generation else { return }
                // The pixels were taken after `asked`: that is the earliest they can date from.
                self.process(pb, status: nil, displayTime: nil, captured: asked)
            }
        }
    }

    /// The next picture goes out even when nothing changed (`frameSoon`).
    var forceEmit = false

    /// One fresh picture now, sent even when it matches the last one (as a
    /// heartbeat): the element table read after the last frame changed, so
    /// the brain waits for a frame captured after that read. Dated when it
    /// was asked for, never earlier. Same filter, mask and holds as any
    /// frame; one request at a time, shared with the quiet-stream snapshot.
    public func frameSoon() {
        queue.async { [weak self] in
            guard let self, self.canSendFrames, !self.snapshotPending, !self.regionPending else { return }
            let asked = self.clock.now()
            self.snapshotPending = true
            let generation = self.filterGeneration
            self.snapshot(self.configuration(for: self.display)) { [weak self] pb in
                guard let self else { return }
                self.queue.async {
                    self.snapshotPending = false
                    guard let pb, self.canSendFrames, self.filterGeneration == generation else { return }
                    self.forceEmit = true
                    defer { self.forceEmit = false }
                    self.process(pb, status: nil, displayTime: nil, captured: asked)
                }
            }
        }
    }

    private func beginWatchdog(filter: SCContentFilter) {
        queue.async { [self] in
            snapshotFilter = filter
            lastCallback = clock.now()
            if canSendFrames { startWatchdog() }
        }
    }

    private func setSnapshotFilter(_ filter: SCContentFilter) {
        queue.async { self.snapshotFilter = filter }
    }

    func startWatchdog() {
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + options.heartbeat, repeating: max(0.1, options.heartbeat / 2))
        t.setEventHandler { [weak self] in self?.quietTick() }
        t.resume()
        watchdog = t
    }

    /// The user stopped sharing (the menu bar's screen sharing menu), not the
    /// system. ScreenCaptureKit's own code: never the localized text.
    static func stoppedByUser(_ error: Error) -> Bool {
        let e = error as NSError
        return e.domain == SCStreamError.errorDomain && e.code == SCStreamError.Code.userStopped.rawValue
    }

    func stopWatchdog() {
        queue.async { [self] in
            watchdog?.cancel()
            watchdog = nil
            lastEncoded = nil
        }
    }

    /// One picture from the stream or a quiet-stream snapshot. `status` nil:
    /// a complete frame.
    func process(_ pb: CVPixelBuffer, status: SCFrameStatus?, displayTime: UInt64?, captured: Double?) {
        refreshRegionIfDue()
        refreshNeverTouchFilterIfDue()
        // This frame's own geometry: masking and mapping never use another config's.
        guard let area = geometry(of: pb, displayTime: displayTime) else { return }
        // Only complete frames carry new pixels; idle/blank/suspended do not.
        if let status, status != .complete {
            if status != .idle { return }
            heartbeatIfDue(pb, area: area, captured: captured)
            return
        }
        framesSeen += 1
        let w = CVPixelBufferGetWidth(pb), h = CVPixelBufferGetHeight(pb)
        CVPixelBufferLockBaseAddress(pb, .readOnly)
        let grid = CVPixelBufferGetBaseAddress(pb).map {
            FrameGate.grid(bytes: $0, width: w, height: h, bytesPerRow: CVPixelBufferGetBytesPerRow(pb))
        }
        CVPixelBufferUnlockBaseAddress(pb, .readOnly)
        guard let grid else { return }
        let changed = gate.feed(grid, width: w, height: h)
        if changed != nil || forceEmit || clock.now() - lastSent >= options.heartbeat {
            // An empty rect marks a heartbeat: same picture, nothing to re-check.
            let before = framesSent
            emit(pb, width: w, height: h, changed: changed ?? [], area: area, captured: captured)
            if changed != nil && framesSent == before { missedChange = true }
        }
    }

    func heartbeatIfDue(_ pb: CVPixelBuffer, area: DisplayGeometry, captured: Double? = nil) {
        guard clock.now() - lastSent >= options.heartbeat else { return }
        emit(pb, width: CVPixelBufferGetWidth(pb), height: CVPixelBufferGetHeight(pb), changed: [], area: area, captured: captured)
    }

    func emit(_ pb: CVPixelBuffer, width: Int, height: Int, changed: [Int]?, area: DisplayGeometry, captured: Double? = nil) {
        guard canSendFrames else { return }
        // A hold, encoding failure or ordinary change drops the cached
        // picture. Only a successfully validated heartbeat can retain it.
        let previous = lastEncoded
        lastEncoded = nil
        // Read fresh for every frame, a heartbeat on an unchanged picture
        // included: a hold, an exited process or a password manager window
        // that just opened counts even when no pixel changed.
        let id: ProcessIdentity?
        let masked: [CGRect]  // the fields alone, for `undrawn`
        let fields: [CGRect]
        let shown: [(x: Double, y: Double, w: Double, h: Double)]?
        if options.guardsFrames {
            // Private mode: only while the bound process instance is
            // alive, and only the pixels inside its own window rectangles,
            // whatever the capture filter returned. No window here: send nothing.
            guard let b = bound, boundAlive(b), let f = maskFields(.app(b.pid)) else { return }
            id = b
            masked = f
            fields = f + hiddenWindows()
            shown = appWindows(b.pid)
        } else {
            guard let f = maskFields(.screen(front: Apps.frontmost?.processIdentifier)) else { return }
            id = nil
            masked = f
            fields = f + hiddenWindows()
            shown = nil
        }
        // Whole screen with Never touch on: the window list is read for every
        // frame, so the cached picture is never reused.
        let neverTouch = shown == nil && NeverTouchApps.isActive(options.neverTouchBundleIDs)
        let layout = FrameLayout(width: width, height: height, area: area, hidden: fields,
                                 shown: shown?.map { CGRect(x: $0.x, y: $0.y, width: $0.w, height: $0.h) })
        let heartbeatDigest = changed?.isEmpty == true && !neverTouch ? pixelDigest(pb) : nil
        let jpeg: Data
        var windows: Int?
        var undrawn: [[Int]] = []
        let savedPixels: Data?
        if let digest = heartbeatDigest,
           let last = previous,
           last.inputs.layout.sameCoverage(as: layout),
           last.inputs.digest == digest,
           Self.samePixels(pb, as: last.inputs.pixels) {
            // The same picture with the same masks and identical pixel bytes: nothing to encode.
            jpeg = last.jpeg
            windows = last.windows
            undrawn = last.undrawn
            savedPixels = last.inputs.pixels
        } else {
            savedPixels = heartbeatDigest != nil ? Self.pixelRows(pb) : nil
            undrawn = Self.undrawn(CIImage(cvPixelBuffer: pb), fields: masked, width: width, height: height, area: area, context: ci)
            let image = Self.redacted(CIImage(cvPixelBuffer: pb), fields: fields, width: width, height: height, area: area)
            if let shown {
                guard let out = Self.maskedJPEG(image, windows: shown, width: width, height: height, area: area,
                                                quality: options.jpegQuality, context: ci) else { return }
                jpeg = out.jpeg
                windows = out.windows
            } else if neverTouch {
                // Fail closed when the window list cannot be read: paint the
                // whole frame black rather than risk showing a never-touch app.
                let data: Data?
                if let wins = screenWindows() {
                    // Nothing of a never-touch window leaves this Mac, not even an empty field's box.
                    let black = CaptureSource.blackoutRects(windows: wins, mapping: Mapping(shotW: width, shotH: height, display: area),
                                                            neverTouch: options.neverTouchBundleIDs, mode: .screen)
                    undrawn.removeAll { u in
                        black.contains { b in u[0] < b[0] + b[2] && b[0] < u[0] + u[2] && u[1] < b[1] + b[3] && b[1] < u[1] + u[3] }
                    }
                    data = Self.screenJPEG(image, windows: wins,
                                           neverTouch: options.neverTouchBundleIDs, width: width, height: height,
                                           area: area, quality: options.jpegQuality, context: ci)
                } else {
                    undrawn = []
                    let black = CIImage(color: .black).cropped(to: CGRect(x: 0, y: 0, width: width, height: height))
                    data = Self.jpeg(black, quality: options.jpegQuality, context: ci)
                }
                guard let data else { return }
                jpeg = data
            } else {
                guard let data = Self.jpeg(image, quality: options.jpegQuality, context: ci) else { return }
                jpeg = data
            }
        }
        // The process may have exited while encoding: drop the frame.
        if let id, !boundAlive(id) { return }
        guard canSendFrames else { return }
        if let digest = heartbeatDigest, let savedPixels {
            lastEncoded = (FrameInputs(layout: layout, digest: digest, pixels: savedPixels), jpeg, windows, undrawn)
        }
        send(jpeg, layout: layout, changed: changed, windows: windows, captured: captured,
             undrawn: undrawn.isEmpty ? nil : undrawn)
    }

    /// A hash of every pixel in `pb` (32-bit BGRA), or nil when it cannot be read.
    static func digest(_ pb: CVPixelBuffer) -> Int? {
        withBGRARows(pb) { base, stride, row, height in
            var hasher = Hasher()
            if stride == row {
                hasher.combine(bytes: UnsafeRawBufferPointer(start: base, count: row * height))
            } else {
                for y in 0..<height {
                    hasher.combine(bytes: UnsafeRawBufferPointer(start: base.advanced(by: y * stride), count: row))
                }
            }
            return hasher.finalize()
        }
    }

    /// Every active pixel row in `pb` (32-bit BGRA, row padding stripped), or nil when it cannot be read.
    static func pixelRows(_ pb: CVPixelBuffer) -> Data? {
        withBGRARows(pb) { base, stride, row, height in
            if stride == row {
                return Data(bytes: base, count: row * height)
            }
            var copy = Data(capacity: row * height)
            for y in 0..<height {
                copy.append(base.advanced(by: y * stride).assumingMemoryBound(to: UInt8.self), count: row)
            }
            return copy
        }
    }

    /// True when `pb` is a readable 32-bit BGRA buffer whose active pixel rows match `saved` byte for byte.
    static func samePixels(_ pb: CVPixelBuffer, as saved: Data) -> Bool {
        withBGRARows(pb) { base, stride, row, height in
            guard saved.count == row * height else { return false }
            return saved.withUnsafeBytes { raw in
                guard let expected = raw.baseAddress else { return saved.isEmpty }
                if stride == row {
                    return memcmp(base, expected, saved.count) == 0
                }
                for y in 0..<height {
                    if memcmp(base.advanced(by: y * stride), expected.advanced(by: y * row), row) != 0 {
                        return false
                    }
                }
                return true
            }
        } ?? false
    }

    private static func withBGRARows<T>(_ pb: CVPixelBuffer,
                                        _ body: (UnsafeRawPointer, Int, Int, Int) -> T) -> T? {
        guard CVPixelBufferGetPixelFormatType(pb) == kCVPixelFormatType_32BGRA,
              CVPixelBufferLockBaseAddress(pb, .readOnly) == kCVReturnSuccess else { return nil }
        defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pb) else { return nil }
        let width = CVPixelBufferGetWidth(pb), height = CVPixelBufferGetHeight(pb)
        let stride = CVPixelBufferGetBytesPerRow(pb), row = width * 4
        guard width > 0, height > 0, stride >= row else { return nil }
        return body(UnsafeRawPointer(base), stride, row, height)
    }

    /// True while the bound process still runs under its pid. Once it exits
    /// (or the pid now belongs to another process) capture stops for good:
    /// a relaunch needs an explicit new session.
    func boundAlive(_ id: ProcessIdentity) -> Bool {
        if ProcessIdentity.stillBound(id, current: ProcessIdentity.of(id.pid)) { return true }
        stop()
        onError?("capture stopped: the target app exited")
        return false
    }

    /// On-screen normal windows of one process, Quartz global points.
    static func windowBounds(pid: pid_t) -> [(x: Double, y: Double, w: Double, h: Double)] {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        return info.compactMap { w in
            guard (w[kCGWindowOwnerPID as String] as? pid_t) == pid, (w[kCGWindowLayer as String] as? Int) == 0,
                  let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            return (Double(b["X"] ?? 0), Double(b["Y"] ?? 0), Double(b["Width"] ?? 0), Double(b["Height"] ?? 0))
        }
    }

    /// `onScreenWindows()`. Replaceable in tests.
    lazy var screenWindows: () -> [CaptureSource.Window]? = { Self.onScreenWindows() }

    /// Every on-screen window (any layer), with its owning app's bundle id
    /// when identifiable; nil when the window list itself cannot be read.
    static func onScreenWindows() -> [CaptureSource.Window]? {
        guard let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        else { return nil }
        return info.compactMap { w in
            guard let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
            if let a = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue, a <= 0 { return nil }
            let pid = (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? -1
            let on = (w[kCGWindowIsOnscreen as String] as? Bool) ?? true
            let layer = (w[kCGWindowLayer as String] as? Int) ?? 0
            let owner = w[kCGWindowOwnerName as String] as? String
            let bundleID = pid > 0 ? NSRunningApplication(processIdentifier: pid)?.bundleIdentifier : nil
            return CaptureSource.Window(pid: pid, onScreen: on, layer: layer,
                                        x: Double(b["X"] ?? 0), y: Double(b["Y"] ?? 0),
                                        w: Double(b["Width"] ?? 0), h: Double(b["Height"] ?? 0),
                                        bundleID: bundleID, owner: owner)
        }
    }

    /// The pure part of whole-screen emit for Never touch: paint every
    /// matching or unknown-owner window rectangle solid black in the frame
    /// pixels, then encode.
    static func screenJPEG(_ img: CIImage, windows: [CaptureSource.Window], neverTouch: Set<String>,
                           width: Int, height: Int, area: DisplayGeometry, quality: Double,
                           context: CIContext) -> Data? {
        let rects = CaptureSource.blackoutRects(
            windows: windows,
            mapping: Mapping(shotW: width, shotH: height, display: area),
            neverTouch: neverTouch, mode: .screen)
        return jpeg(rects.isEmpty ? img : blackedOut(img, rects: rects, height: height), quality: quality, context: context)
    }

    /// Paint solid black over `rects` (frame pixels, top-left origin) on an image.
    static func blackedOut(_ img: CIImage, rects: [[Int]], height: Int) -> CIImage {
        var out = img
        for r in rects {
            let ci = CGRect(x: r[0], y: height - r[1] - r[3], width: r[2], height: r[3])
            out = CIImage(color: .black).cropped(to: ci).composited(over: out)
        }
        return out
    }

    /// The pure part of emit() for target-app capture: black out everything
    /// outside the app's window rectangles (Quartz points) in a frame showing
    /// `area`, then encode. Nil when no window is in the frame (send nothing).
    static func maskedJPEG(_ img: CIImage, windows: [(x: Double, y: Double, w: Double, h: Double)], width: Int, height: Int,
                           area: DisplayGeometry, quality: Double, context: CIContext) -> (jpeg: Data, windows: Int)? {
        let rects = CaptureSource.maskRects(windows: windows, mapping: Mapping(shotW: width, shotH: height, display: area))
        guard !rects.isEmpty, let data = jpeg(masked(img, rects: rects, height: height), quality: quality, context: context) else {
            return nil
        }
        return (data, rects.count)
    }

    /// Convert global point rectangles to frame pixel rectangles (clamped).
    static func redactionRects(for globalRects: [CGRect], mapping m: Mapping) -> [CGRect] {
        let sx = CGFloat(m.shotW) / CGFloat(max(1, m.display.widthPt))
        let sy = CGFloat(m.shotH) / CGFloat(max(1, m.display.heightPt))
        return globalRects.compactMap { r in
            let x0 = max(0, min(CGFloat(m.shotW), (r.minX - m.display.x) * sx))
            let y0 = max(0, min(CGFloat(m.shotH), (r.minY - m.display.y) * sy))
            let x1 = max(0, min(CGFloat(m.shotW), (r.maxX - m.display.x) * sx))
            let y1 = max(0, min(CGFloat(m.shotH), (r.maxY - m.display.y) * sy))
            guard x1 - x0 >= 1, y1 - y0 >= 1 else { return nil }
            return CGRect(x: x0, y: y0, width: x1 - x0, height: y1 - y0)
        }
    }

    /// Re-encode a frame with black boxes over global rectangles (filled login
    /// fields), so their values never reach the model in a screenshot.
    static func redactedJPEG(_ jpeg: Data, globalRects: [CGRect], mapping: Mapping, quality: Double = 0.7) -> Data? {
        let rects = redactionRects(for: globalRects, mapping: mapping)
        if rects.isEmpty { return jpeg }  // the fields are not in this frame
        guard let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let cg = CGImageSourceCreateImageAtIndex(source, 0, nil) else { return nil }
        let img = CIImage(cgImage: cg)
        let ext = img.extent
        let black = CIImage(color: .black)
        var out = img
        for r in rects {
            // CoreImage is bottom-left origin.
            let box = CGRect(x: r.minX, y: ext.height - r.maxY, width: r.width, height: r.height)
            out = black.cropped(to: box).composited(over: out).cropped(to: ext)
        }
        guard let cgOut = CIContext(options: [:]).createCGImage(out, from: ext) else { return nil }
        return Self.jpeg(cgOut, quality: quality)
    }

    /// Black out `fields` (Quartz global points) in a frame showing `area`,
    /// rounded outward with a 2 px margin; fields off this frame are ignored.
    static func redacted(_ img: CIImage, fields: [CGRect], width: Int, height: Int, area: DisplayGeometry) -> CIImage {
        guard !fields.isEmpty, area.widthPt > 0, area.heightPt > 0 else { return img }
        var out = img
        for f in fields {
            if let r = maskBox(f, width: width, height: height, area: area, extent: img.extent) {
                out = CIImage(color: .black).cropped(to: r).composited(over: out)
            }
        }
        return out
    }

    /// The black box over `f` (Quartz global points) in a frame showing
    /// `area`: frame pixels, bottom-left origin as in CI, rounded outward with
    /// a 2 px margin. Nil when it is off the frame or not a real rectangle.
    static func maskBox(_ f: CGRect, width: Int, height: Int, area: DisplayGeometry, extent: CGRect) -> CGRect? {
        guard area.widthPt > 0, area.heightPt > 0,
              [f.origin.x, f.origin.y, f.size.width, f.size.height].allSatisfy(\.isFinite), f.size.width > 0, f.size.height > 0
        else { return nil }
        let sx = Double(width) / area.widthPt, sy = Double(height) / area.heightPt
        let top = (Double(f.minY) - area.y) * sy
        let px = CGRect(x: (Double(f.minX) - area.x) * sx, y: Double(height) - top - Double(f.height) * sy,
                        width: Double(f.width) * sx, height: Double(f.height) * sy)  // CI is bottom-left
        let r = px.insetBy(dx: -2, dy: -2).integral.intersection(extent)
        return r.isNull || r.isEmpty ? nil : r
    }

    /// Grey levels: the least spread under a black box that counts as drawn.
    static let undrawnRange = 12
    static let srgb = CGColorSpace(name: CGColorSpace.sRGB)

    /// The black boxes `redacted` paints over `fields` with nothing drawn
    /// under them (all of it one colour, as a field the page made
    /// transparent): `[x, y, w, h]` in frame pixels, top-left origin, at
    /// most 32. The brain asks before typing into one (#96). Only that a box
    /// was of one colour leaves this Mac, never the colour.
    static func undrawn(_ img: CIImage, fields: [CGRect], width: Int, height: Int, area: DisplayGeometry, context: CIContext) -> [[Int]] {
        var out: [[Int]] = []
        for f in fields where out.count < 32 {
            guard let r = maskBox(f, width: width, height: height, area: area, extent: img.extent),
                  let range = CIFilter(name: "CIAreaMinMax", parameters: [kCIInputImageKey: img, kCIInputExtentKey: CIVector(cgRect: r)])?
                    .outputImage
            else { continue }
            var px = [UInt8](repeating: 0, count: 8)  // the least, then the most of each channel
            context.render(range, toBitmap: &px, rowBytes: 8, bounds: CGRect(x: 0, y: 0, width: 2, height: 1), format: .RGBA8,
                           colorSpace: srgb)
            if (0..<3).allSatisfy({ Int(px[4 + $0]) - Int(px[$0]) < undrawnRange }) {
                out.append([Int(r.minX), height - Int(r.maxY), Int(r.width), Int(r.height)])
            }
        }
        return out
    }

    /// Black frame with only `rects` (frame pixels, top-left origin) copied in.
    static func masked(_ img: CIImage, rects: [[Int]], height: Int) -> CIImage {
        var out = CIImage(color: .black).cropped(to: img.extent)
        for r in rects {
            let ci = CGRect(x: r[0], y: height - r[1] - r[3], width: r[2], height: r[3])  // CI is bottom-left
            out = img.cropped(to: ci).composited(over: out)
        }
        return out
    }

    /// The grid sees unmasked pixels. Compare the geometry actually used
    /// for each send, including on heartbeats. A vault can occur in both
    /// window lists, so order and duplicate rectangles must not matter.
    struct FrameLayout: Equatable {
        let width: Int
        let height: Int
        let area: DisplayGeometry
        let hidden: [CGRect]
        let shown: [CGRect]?

        func sameCoverage(as other: FrameLayout) -> Bool {
            guard width == other.width, height == other.height, area == other.area else { return false }
            func sameRects(_ a: [CGRect]?, _ b: [CGRect]?) -> Bool {
                if a == b { return true }
                guard let a, let b else { return false }
                return a.allSatisfy(b.contains) && b.allSatisfy(a.contains)
            }
            return sameRects(hidden, other.hidden) && sameRects(shown, other.shown)
        }
    }
    private var lastSentLayout: FrameLayout?

    func send(_ jpeg: Data, layout: FrameLayout, changed: [Int]?, windows: Int?, captured: Double? = nil,
              undrawn: [[Int]]? = nil) {
        seq &+= 1
        let ts = clock.now()
        lastSent = ts
        framesSent += 1
        let layoutChanged = lastSentLayout.map { !$0.sameCoverage(as: layout) } ?? false
        lastSentLayout = layout
        // Regions describe only the current raw grid. They cannot explain
        // a dropped change, new masks or an idle callback with no new grid.
        let full = missedChange || layoutChanged
        missedChange = false
        let box = full ? [0, 0, layout.width, layout.height] : changed
        let rects = !full && changed?.isEmpty == false ? gate.changedRects : nil
        onFrame(CapturedFrame(jpeg: jpeg, seq: seq, ts: ts, width: layout.width, height: layout.height, display: layout.area,
                              changedRect: box, changedRects: rects, cropped: layout.area != fullDisplay,
                              windows: windows, captured: captured, undrawn: undrawn))
    }

    static func jpeg(_ pb: CVPixelBuffer, quality: Double, context: CIContext) -> Data? {
        jpeg(CIImage(cvPixelBuffer: pb), quality: quality, context: context)
    }

    static func jpeg(_ img: CIImage, quality: Double, context: CIContext) -> Data? {
        guard let cg = context.createCGImage(img, from: img.extent) else { return nil }
        return jpeg(cg, quality: quality)
    }

    static func jpeg(_ cg: CGImage, quality: Double) -> Data? {
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(dest, cg, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? data as Data : nil
    }
}
