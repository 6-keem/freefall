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

/// Two input options (Settings > Input), both off by default. Intervals are
/// fixed: nothing here varies from one run to the next.
///
/// * `typePerKey`: `type` sends one character per event, `keyIntervalMs`
///   apart, for pages that act on each key (suggestion lists, fields that
///   check each character). Text with a character that needs an input method
///   (Korean, Japanese, Chinese) is typed the usual way.
/// * `pointerPath`: in Drive, before a press, drag or hover the pointer goes
///   to the point in a straight line, one step every `pointerStepMs`, at
///   most `maxMoveMs` per move, for menus that open while the pointer passes
///   over them.
public struct InputOptions: Equatable, Sendable {
    public var typePerKey = false
    public var keyIntervalMs = 30
    public var pointerPath = false
    public var pointerStepMs = 15

    public static let keyIntervalRange = 10...200
    public static let pointerStepRange = 5...50
    public static let maxMoveMs = 300
    /// Points per step before the step count is capped by `maxMoveMs`.
    public static let pathStepPoints = 20.0

    public init(typePerKey: Bool = false, keyIntervalMs: Int = 30, pointerPath: Bool = false, pointerStepMs: Int = 15) {
        self.typePerKey = typePerKey
        self.keyIntervalMs = keyIntervalMs
        self.pointerPath = pointerPath
        self.pointerStepMs = pointerStepMs
    }

    var keyInterval: Int { min(max(keyIntervalMs, Self.keyIntervalRange.lowerBound), Self.keyIntervalRange.upperBound) }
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
        typePerKey && !text.contains(where: Self.needsInputMethod)
    }
}

public enum EventPlanner {
    public static let scrollPxPerLine = 40
    public static let typeChunk = 20  // CGEventKeyboardSetUnicodeString takes up to 20 UTF-16 units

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
        let from = options.pointerPath ? pointer : nil
        switch cmd {
        case .move(let x, let y):
            let (gx, gy) = try g(x, y)
            if let b = held.button {
                let way = from.map { path(from: $0, to: (gx, gy), kind: .mouseDrag, button: b, flags: f, options: options) } ?? []
                return way + [OSEvent(.mouseDrag, x: gx, y: gy, button: b, flags: f)]
            }
            let way = from.map { path(from: $0, to: (gx, gy), kind: .mouseMove, flags: f, options: options) } ?? []
            return way + [OSEvent(.mouseMove, x: gx, y: gy, flags: f)]
        case .click(let x, let y, let button, let count):
            let (gx, gy) = try g(x, y)
            var evs = from.map { path(from: $0, to: (gx, gy), kind: .mouseMove, flags: f, options: options) } ?? []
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
            var evs = from.map { path(from: $0, to: (ax, ay), kind: .mouseMove, flags: f, options: options) } ?? []
            evs += [OSEvent(.mouseMove, x: ax, y: ay, flags: f), OSEvent(.mouseDown, x: ax, y: ay, flags: f), OSEvent(.sleep, ms: 50)]
            if from != nil {
                evs += path(from: (ax, ay), to: (bx, by), kind: .mouseDrag, flags: f, options: options)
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
            func lines(_ d: Int) -> Int {
                guard d != 0 else { return 0 }
                let l = -Int((Double(d) / Double(scrollPxPerLine)).rounded())
                return l != 0 ? l : (d > 0 ? -1 : 1)
            }
            return [OSEvent(.mouseMove, x: gx, y: gy, flags: f), OSEvent(.scroll, x: gx, y: gy, flags: f, dx: lines(dx), dy: lines(dy))]
        case .type(let text) where options.typesPerKey(text):
            var evs: [OSEvent] = []
            for ch in text {
                if !evs.isEmpty { evs.append(OSEvent(.sleep, ms: options.keyInterval)) }
                evs.append(OSEvent(.unicode, flags: f, text: String(ch)))
            }
            return evs
        case .type(let text):
            var evs: [OSEvent] = []
            var chunk = ""
            var units = 0
            for ch in text {
                let u = ch.utf16.count
                if units + u > typeChunk {
                    evs.append(OSEvent(.unicode, flags: f, text: chunk))
                    chunk = ""
                    units = 0
                }
                chunk.append(ch)
                units += u
            }
            if !chunk.isEmpty { evs.append(OSEvent(.unicode, flags: f, text: chunk)) }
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
