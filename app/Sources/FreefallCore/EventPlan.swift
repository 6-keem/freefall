import Foundation

/// One OS input event. Pure value, so dry-run, tests and live backends see
/// exactly the same plan. Mirrors `act/events.py`.
public struct OSEvent: Equatable, Sendable {
    public enum Kind: String, Sendable {
        case mouseMove = "mouse_move", mouseDown = "mouse_down", mouseUp = "mouse_up", mouseDrag = "mouse_drag"
        case keyDown = "key_down", keyUp = "key_up", scroll, unicode, sleep
    }

    public var kind: Kind
    public var x: Double?
    public var y: Double?
    public var button: MouseButton = .left
    public var clickState: Int = 1
    public var keyCode: UInt16?
    public var key: String?
    public var flags: UInt64 = 0
    public var text: String?
    public var dx: Int = 0
    public var dy: Int = 0
    public var ms: Int = 0

    public init(_ kind: Kind, x: Double? = nil, y: Double? = nil, button: MouseButton = .left, clickState: Int = 1,
                key: String? = nil, flags: UInt64 = 0, text: String? = nil, dx: Int = 0, dy: Int = 0, ms: Int = 0)
    {
        self.kind = kind
        self.x = x
        self.y = y
        self.button = button
        self.clickState = clickState
        self.key = key
        self.keyCode = key.flatMap { Keys.codes[$0] }
        self.flags = flags
        self.text = text
        self.dx = dx
        self.dy = dy
        self.ms = ms
    }

    public var describe: String {
        let fl = flags != 0 ? " flags=0x\(String(flags, radix: 16))" : ""
        switch kind {
        case .mouseMove, .mouseDown, .mouseUp, .mouseDrag:
            let at = (x != nil && y != nil) ? String(format: "%.1f,%.1f", x!, y!) : "cursor"
            let btn = kind == .mouseMove ? "" : " \(button.rawValue)"
            let n = (kind == .mouseDown || kind == .mouseUp) && clickState > 1 ? " n=\(clickState)" : ""
            return "\(kind.rawValue)(\(at))\(btn)\(n)\(fl)"
        case .keyDown, .keyUp:
            return "\(kind.rawValue)(\(key ?? "?")=0x\(String(format: "%02x", keyCode ?? 0)))\(fl)"
        case .scroll:
            return String(format: "scroll(%.1f,%.1f dx=%d dy=%d)", x ?? 0, y ?? 0, dx, dy)
        case .unicode:
            let t = text ?? ""
            return "unicode(\"\(t.prefix(40))\(t.count > 40 ? "..." : "")\")"
        case .sleep:
            return "sleep(\(ms)ms)"
        }
    }
}

/// Keys and mouse button the agent is holding, in press order.
public struct HeldState: Equatable, Sendable {
    public var keys: [String] = []
    public var button: MouseButton?

    public init() {}

    public var modifiers: [String] { keys.filter(Keys.isModifier) }
    public var flags: UInt64 { Keys.flags(for: modifiers) }
    public var isEmpty: Bool { keys.isEmpty && button == nil }

    /// Names reported in `computer.input.nack.released`, e.g. ["shift", "mouse_left"].
    public var names: [String] { keys + (button.map { ["mouse_\($0.rawValue)"] } ?? []) }
}

/// Input options (Settings > Input), all off by default. The first two use
/// fixed intervals and straight lines; `humanLike` varies them.
///
/// * `typePerKey`: `type` sends one character per event, `keyIntervalMs`
///   apart, for pages that act on each key (suggestion lists, fields that
///   check each character). Text with a character that needs an input method
///   (Korean, Japanese, Chinese) is typed the usual way. One `type` pauses
///   `typeBudgetMs` at most in all (issue #103): past it the pauses get
///   shorter, so a long text is still acknowledged within the brain's wait.
/// * `pointerPath`: in Drive, before a press, drag or hover the pointer goes
///   to the point in a straight line, one step every `pointerStepMs`, at
///   most `maxMoveMs` per move, for menus that open while the pointer passes
///   over them.
/// * `humanLike` (issue #69): in Drive, input goes the way a person's does.
///   `type` goes one character at a time, each pause at random between
///   `humanKeyShare` of `humanKeyIntervalMs` (issue #103: the pace is set,
///   it varies around it; its own setting, since `keyIntervalMs`' 30 ms is
///   faster than a person types); text that needs an input method still goes
///   the usual way. Before a press, drag or hover the pointer goes along a
///   curved, slightly shaky way, `humanStepMs` a step at random, at most
///   `maxMoveMs` per move (instead of the straight way). Before a click it
///   sometimes stops `humanMissPoints` off the point, waits `humanCorrectMs`,
///   then moves onto the point and presses there. It takes the place of the
///   other two where it applies, so nothing is split or walked twice. A
///   drag's own stroke stays straight (the line is the action there), the
///   way and the miss stay `humanEdgePoints` inside the display, and one
///   `type` keeps to `typeBudgetMs` as above.
///   `seed` makes it repeatable (tests); nil draws a new one per command.
public struct InputOptions: Equatable, Sendable {
    public var typePerKey = false
    public var keyIntervalMs = 30
    public var pointerPath = false
    public var pointerStepMs = 15
    public var humanLike = false
    public var humanKeyIntervalMs = 85
    public var seed: UInt64?

    public static let keyIntervalRange = 10...200
    public static let pointerStepRange = 5...50
    public static let maxMoveMs = 300
    /// Points per step before the step count is capped by `maxMoveMs`.
    public static let pathStepPoints = 20.0
    /// The human-like pace: its range, and each pause as a share of it.
    public static let humanKeyIntervalRange = 30...200
    public static let humanKeyShare = 0.5...1.5
    public static let humanStepMs = 6...14
    public static let humanMissPoints = 2.0...5.0
    public static let humanCorrectMs = 40...120
    /// Share of clicks that stop off the point first.
    public static let humanMissChance = 0.3
    /// Sideways bow of the way, as a share of its length, and the shake of each step.
    static let humanBow = 0.08...0.22
    static let humanShakePoints = 1.5
    /// How far inside the display's edges the way and the miss stay.
    public static let humanEdgePoints = 2.0
    /// Most pause one `type` takes in all, one key at a time or human-like:
    /// the brain waits 30 s for a line.
    public static let typeBudgetMs = 15_000

    /// The pause range between keys for a text of `count` characters: the
    /// set interval (human-like: `humanKeyShare` of its own pace), scaled down so the
    /// pauses stay within `typeBudgetMs`. Never below 1 ms; the parser's
    /// 2,000-character limit keeps that within the budget.
    func keyPauses(count: Int) -> ClosedRange<Int> {
        let base = Double(humanLike ? humanKeyInterval : keyInterval)
        var lo = humanLike ? base * Self.humanKeyShare.lowerBound : base
        var hi = humanLike ? base * Self.humanKeyShare.upperBound : base
        if count > 1, hi * Double(count - 1) > Double(Self.typeBudgetMs) {
            let k = Double(Self.typeBudgetMs) / (hi * Double(count - 1))
            lo *= k
            hi *= k
        }
        let h = max(1, Int(hi.rounded(.down)))
        return min(max(1, Int(lo.rounded(.down))), h)...h
    }

    public init(typePerKey: Bool = false, keyIntervalMs: Int = 30, pointerPath: Bool = false, pointerStepMs: Int = 15,
                humanLike: Bool = false, humanKeyIntervalMs: Int = 85, seed: UInt64? = nil) {
        self.typePerKey = typePerKey
        self.keyIntervalMs = keyIntervalMs
        self.pointerPath = pointerPath
        self.pointerStepMs = pointerStepMs
        self.humanLike = humanLike
        self.humanKeyIntervalMs = humanKeyIntervalMs
        self.seed = seed
    }

    /// The pointer walks a way before it acts: straight or human-like.
    public var walksPointer: Bool { pointerPath || humanLike }

    var keyInterval: Int { min(max(keyIntervalMs, Self.keyIntervalRange.lowerBound), Self.keyIntervalRange.upperBound) }
    var humanKeyInterval: Int {
        min(max(humanKeyIntervalMs, Self.humanKeyIntervalRange.lowerBound), Self.humanKeyIntervalRange.upperBound)
    }
    var pointerStep: Int { min(max(pointerStepMs, Self.pointerStepRange.lowerBound), Self.pointerStepRange.upperBound) }
    /// Most steps one move may take.
    var maxSteps: Int { Self.maxMoveMs / pointerStep }

    /// Hangul, kana, CJK ideographs and Bopomofo: typed through an input
    /// method by a person, so a text with one keeps the usual way.
    public static func needsInputMethod(_ ch: Character) -> Bool {
        ch.unicodeScalars.contains { s in
            switch s.value {
            case 0x1100...0x11FF, 0x3130...0x318F, 0xA960...0xA97F, 0xAC00...0xD7FF,  // Hangul
                 0x3040...0x30FF, 0x31F0...0x31FF, 0xFF66...0xFF9F,  // kana
                 0x3100...0x312F, 0x31A0...0x31BF,  // Bopomofo
                 0x3400...0x4DBF, 0x4E00...0x9FFF, 0xF900...0xFAFF, 0x20000...0x3FFFF:  // ideographs
                return true
            default:
                return false
            }
        }
    }

    /// `type` with these options goes one character at a time.
    public func typesPerKey(_ text: String) -> Bool {
        (typePerKey || humanLike) && !text.contains(where: Self.needsInputMethod)
    }
}

/// SplitMix64: a small, seedable generator for the human-like option.
struct InputRandom: RandomNumberGenerator {
    var state: UInt64
    init(seed: UInt64?) { state = seed ?? UInt64.random(in: .min ... .max) }
    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
}

public enum EventPlanner {
    public static let scrollPxPerLine = 40
    public static let typeChunk = 20  // CGEventKeyboardSetUnicodeString takes up to 20 UTF-16 units

    /// Cmd+End and Cmd+Home as a Mac types them in text: Cmd+Down and Cmd+Up.
    /// In macOS text views Cmd+End does not move the caret, so `press cmd+end`
    /// before typing left it at the top of the note and the text landed
    /// above the title (case notes-003). Any other combination is unchanged.
    /// The executor applies it only while a text input has keyboard focus:
    /// in Finder and file lists Cmd+Down opens the selected item.
    public static func macDocumentEnds(_ keys: [String]) -> [String] {
        let names = keys.map { Keys.normalize($0) ?? $0 }
        guard names.count == 2, names.contains("cmd") else { return keys }
        if names.contains("end") { return names.map { $0 == "end" ? "down" : $0 } }
        if names.contains("home") { return names.map { $0 == "home" ? "up" : $0 } }
        return keys
    }

    public enum PlanError: Error, Equatable { case noMapping }

    /// The steps on the straight way from `a` to `b`, `b` itself left out:
    /// one `kind` event and one sleep per step, fixed in count and interval.
    static func path(from a: (x: Double, y: Double), to b: (Double, Double), kind: OSEvent.Kind, button: MouseButton = .left,
                     flags: UInt64, options: InputOptions) -> [OSEvent] {
        let d = hypot(b.0 - a.x, b.1 - a.y)
        guard d >= 1 else { return [] }
        let n = min(max(Int((d / InputOptions.pathStepPoints).rounded(.up)), 1), options.maxSteps)
        var evs: [OSEvent] = []
        for i in 1..<n {
            let t = Double(i) / Double(n)
            evs.append(OSEvent(kind, x: a.x + (b.0 - a.x) * t, y: a.y + (b.1 - a.y) * t, button: button, flags: flags))
            evs.append(OSEvent(.sleep, ms: options.pointerStep))
        }
        return evs
    }

    /// The human-like way from `a` to `b`, `b` itself left out: a curved,
    /// slightly shaky line, eased in and out, a random pause after each step,
    /// at most `maxMoveMs` in all.
    static func humanPath(from a: (x: Double, y: Double), to b: (Double, Double), kind: OSEvent.Kind, button: MouseButton = .left,
                          flags: UInt64, inside: DisplayGeometry, rng: inout InputRandom) -> [OSEvent] {
        let d = hypot(b.0 - a.x, b.1 - a.y)
        guard d >= 1 else { return [] }
        let most = InputOptions.maxMoveMs / InputOptions.humanStepMs.upperBound
        let n = min(max(Int((d / InputOptions.pathStepPoints).rounded(.up)), 2), most)
        let bow = Double.random(in: InputOptions.humanBow, using: &rng) * d * (Bool.random(using: &rng) ? 1 : -1)
        // The control point: the midpoint pushed sideways along the normal.
        let cx = (a.x + b.0) / 2 - (b.1 - a.y) / d * bow
        let cy = (a.y + b.1) / 2 + (b.0 - a.x) / d * bow
        let shake = InputOptions.humanShakePoints
        var evs: [OSEvent] = []
        for i in 1..<n {
            var t = Double(i) / Double(n)
            t = t * t * (3 - 2 * t)
            let x = (1 - t) * (1 - t) * a.x + 2 * (1 - t) * t * cx + t * t * b.0
            let y = (1 - t) * (1 - t) * a.y + 2 * (1 - t) * t * cy + t * t * b.1
            let p = keepInside(x + Double.random(in: -shake...shake, using: &rng),
                               y + Double.random(in: -shake...shake, using: &rng), inside)
            evs.append(OSEvent(kind, x: p.x, y: p.y, button: button, flags: flags))
            evs.append(OSEvent(.sleep, ms: Int.random(in: InputOptions.humanStepMs, using: &rng)))
        }
        return evs
    }

    /// `(x, y)` moved `humanEdgePoints` inside the display, off its edges and
    /// corners (the Dock, hot corners, the display next to it).
    static func keepInside(_ x: Double, _ y: Double, _ d: DisplayGeometry) -> (x: Double, y: Double) {
        let e = InputOptions.humanEdgePoints
        func clamp(_ v: Double, _ lo: Double, _ size: Double) -> Double {
            size > 2 * e ? min(max(v, lo + e), lo + size - e) : lo + size / 2
        }
        return (clamp(x, d.x, d.widthPt), clamp(y, d.y, d.heightPt))
    }

    /// Translate one command into OS events. Mutates `held` for hold/release.
    /// `options`: the input options that apply in this mode; `pointer`: where
    /// the real pointer is, the start of the way when `pointerPath` is on.
    public static func plan(_ cmd: Command, mapping: Mapping?, held: inout HeldState, options: InputOptions = InputOptions(),
                            pointer: (x: Double, y: Double)? = nil) throws -> [OSEvent] {
        let f = held.flags
        func g(_ x: Int, _ y: Int) throws -> (Double, Double) {
            guard let m = mapping else { throw PlanError.noMapping }
            let p = m.toGlobal(Double(x), Double(y))
            return (p.x, p.y)
        }
        func display() throws -> DisplayGeometry {
            guard let m = mapping else { throw PlanError.noMapping }
            return m.display
        }
        let from = options.walksPointer ? pointer : nil
        var rng = InputRandom(seed: options.seed)
        /// The way from `a` to `b`: human-like when that option is on, else
        /// straight. A stroke with a button down stays straight: it is the action.
        func way(_ a: (x: Double, y: Double), _ b: (Double, Double), _ kind: OSEvent.Kind, _ button: MouseButton = .left) -> [OSEvent] {
            if options.humanLike, kind == .mouseMove, let d = mapping?.display {
                return humanPath(from: a, to: b, kind: kind, button: button, flags: f, inside: d, rng: &rng)
            }
            return path(from: a, to: b, kind: kind, button: button, flags: f, options: options)
        }
        switch cmd {
        case .move(let x, let y):
            let (gx, gy) = try g(x, y)
            if let b = held.button {
                let w = from.map { way($0, (gx, gy), .mouseDrag, b) } ?? []
                return w + [OSEvent(.mouseDrag, x: gx, y: gy, button: b, flags: f)]
            }
            let w = from.map { way($0, (gx, gy), .mouseMove) } ?? []
            return w + [OSEvent(.mouseMove, x: gx, y: gy, flags: f)]
        case .click(let x, let y, let button, let count):
            let (gx, gy) = try g(x, y)
            var evs: [OSEvent] = []
            if let start = from {
                var to = (gx, gy)
                if options.humanLike && Double.random(in: 0..<1, using: &rng) < InputOptions.humanMissChance {
                    // A little off the point first, then onto it: the press is on the point.
                    let angle = Double.random(in: 0..<(2 * .pi), using: &rng)
                    let r = Double.random(in: InputOptions.humanMissPoints, using: &rng)
                    let miss = keepInside(gx + r * cos(angle), gy + r * sin(angle), try display())
                    to = (miss.x, miss.y)
                    evs = way(start, to, .mouseMove)
                    evs.append(OSEvent(.mouseMove, x: to.0, y: to.1, flags: f))
                    evs.append(OSEvent(.sleep, ms: Int.random(in: InputOptions.humanCorrectMs, using: &rng)))
                } else {
                    evs = way(start, to, .mouseMove)
                }
            }
            evs.append(OSEvent(.mouseMove, x: gx, y: gy, flags: f))
            for n in 1...count {
                evs.append(OSEvent(.mouseDown, x: gx, y: gy, button: button, clickState: n, flags: f))
                evs.append(OSEvent(.mouseUp, x: gx, y: gy, button: button, clickState: n, flags: f))
            }
            return evs
        case .double(let x, let y):
            return try plan(.click(x: x, y: y, button: .left, count: 2), mapping: mapping, held: &held, options: options, pointer: pointer)
        case .drag(let x1, let y1, let x2, let y2):
            let (ax, ay) = try g(x1, y1)
            let (bx, by) = try g(x2, y2)
            var evs = from.map { way($0, (ax, ay), .mouseMove) } ?? []
            evs += [OSEvent(.mouseMove, x: ax, y: ay, flags: f), OSEvent(.mouseDown, x: ax, y: ay, flags: f), OSEvent(.sleep, ms: 50)]
            if from != nil {
                evs += way((ax, ay), (bx, by), .mouseDrag)
                evs.append(OSEvent(.mouseDrag, x: bx, y: by, flags: f))
                evs.append(OSEvent(.sleep, ms: options.pointerStep))  // a beat at the drop point, as without the way
                evs.append(OSEvent(.mouseUp, x: bx, y: by, flags: f))
                return evs
            }
            let steps = 8
            for i in 1...steps {
                let t = Double(i) / Double(steps)
                evs.append(OSEvent(.mouseDrag, x: ax + (bx - ax) * t, y: ay + (by - ay) * t, flags: f))
                evs.append(OSEvent(.sleep, ms: 12))
            }
            evs.append(OSEvent(.mouseUp, x: bx, y: by, flags: f))
            return evs
        case .scroll(let x, let y, let dx, let dy):
            let (gx, gy) = try g(x, y)
            // DX and DY are frame pixels, like X and Y, and the frame is smaller
            // than the screen: scale them to points as Background mode does
            // (Executor's scaleDelta), or a page stops short (public #3418).
            let d = mapping?.scaleDelta(Double(dx), Double(dy)) ?? (Double(dx), Double(dy))
            func lines(_ d: Double) -> Int {
                guard d != 0 else { return 0 }
                let l = -Int((d / Double(scrollPxPerLine)).rounded(.toNearestOrEven))  // as the Python and Rust planners
                return l != 0 ? l : (d > 0 ? -1 : 1)
            }
            return [OSEvent(.mouseMove, x: gx, y: gy, flags: f), OSEvent(.scroll, x: gx, y: gy, flags: f, dx: lines(d.0), dy: lines(d.1))]
        case .type(let text) where options.typesPerKey(text):
            var evs: [OSEvent] = []
            let pauses = options.keyPauses(count: text.count)
            for ch in text {
                if !evs.isEmpty {
                    evs.append(OSEvent(.sleep, ms: pauses.count == 1 ? pauses.lowerBound : Int.random(in: pauses, using: &rng)))
                }
                // A line break is the Return key here too (see below).
                if ch == "\n" || ch == "\r" || ch == "\r\n" {
                    evs.append(OSEvent(.keyDown, key: "return", flags: f))
                    evs.append(OSEvent(.keyUp, key: "return", flags: f))
                    continue
                }
                evs.append(OSEvent(.unicode, flags: f, text: String(ch)))
            }
            return evs
        case .type(let text):
            var evs: [OSEvent] = []
            var chunk = ""
            var units = 0
            func flush() {
                if !chunk.isEmpty { evs.append(OSEvent(.unicode, flags: f, text: chunk)) }
                chunk = ""
                units = 0
            }
            for ch in text {
                // A line break goes out as the Return key, as a person types
                // it, never inside a text event: Notes took a text event that
                // held "\nbutter\n" as one Return and dropped the letters
                // (cases real-236, notes-003).
                if ch == "\n" || ch == "\r" || ch == "\r\n" {
                    flush()
                    evs.append(OSEvent(.keyDown, key: "return", flags: f))
                    evs.append(OSEvent(.keyUp, key: "return", flags: f))
                    continue
                }
                let u = ch.utf16.count
                if units + u > typeChunk { flush() }
                chunk.append(ch)
                units += u
            }
            flush()
            return evs
        case .press(let keys):
            let mods = keys.filter(Keys.isModifier)
            let mains = keys.filter { !Keys.isModifier($0) }
            let all = f | Keys.flags(for: mods)
            var evs: [OSEvent] = []
            var acc = f
            for m in mods {
                acc |= Keys.flags(for: [m])
                evs.append(OSEvent(.keyDown, key: m, flags: acc))
            }
            for k in mains {
                evs.append(OSEvent(.keyDown, key: k, flags: all))
                evs.append(OSEvent(.keyUp, key: k, flags: all))
            }
            for m in mods.reversed() {
                acc &= ~Keys.flags(for: [m]) | f
                evs.append(OSEvent(.keyUp, key: m, flags: acc))
            }
            return evs
        case .holdMouse(let button):
            if held.button != nil { return [] }
            held.button = button
            return [OSEvent(.mouseDown, button: button, flags: f)]
        case .releaseMouse:
            guard let b = held.button else { return [] }
            held.button = nil
            return [OSEvent(.mouseUp, button: b, flags: f)]
        case .hold(let k):
            if held.keys.contains(k) { return [] }
            held.keys.append(k)
            return [OSEvent(.keyDown, key: k, flags: held.flags)]
        case .release(let k):
            if k == "all" { return releaseAll(&held) }
            guard let i = held.keys.firstIndex(of: k) else { return [] }
            held.keys.remove(at: i)
            return [OSEvent(.keyUp, key: k, flags: held.flags)]
        case .wait(let ms):
            return [OSEvent(.sleep, ms: ms)]
        case .inspect, .say, .done, .note, .taskAdd, .taskActivate, .taskDone:
            return []
        case .pressElement, .typeElement, .focusElement:
            return []  // acted on through accessibility, not planned as OS events
        case .open:
            return []  // done through NSWorkspace, not OS input events
        case .copyRegion:
            return []  // writes the clipboard, not OS input events
        case .fillLogin:
            return []  // fills through Accessibility, not OS input events
        case .pointAt, .pointElement, .draw, .clearInk:
            return []  // drawn on the overlay only: never an OS event
        }
    }

    /// Release everything held: mouse button first, then keys in reverse press order.
    /// `at` (global points) is where the button went down: the button is
    /// dragged back there and let go there, since a button fires where it is
    /// released. Without it the button goes up wherever the pointer is.
    public static func releaseAll(_ held: inout HeldState, at: (x: Double, y: Double)? = nil) -> [OSEvent] {
        var evs: [OSEvent] = []
        if let b = held.button {
            if let p = at {
                evs.append(OSEvent(.mouseDrag, x: p.x, y: p.y, button: b, flags: held.flags))
                evs.append(OSEvent(.mouseUp, x: p.x, y: p.y, button: b, flags: held.flags))
            } else {
                evs.append(OSEvent(.mouseUp, button: b))
            }
            held.button = nil
        }
        while let k = held.keys.popLast() {
            evs.append(OSEvent(.keyUp, key: k, flags: held.flags))
        }
        return evs
    }
}
