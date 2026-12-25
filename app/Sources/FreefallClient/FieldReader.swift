import AppKit
import ApplicationServices
import FreefallCore

/// Fields Freefall typed into. `FieldChecker` never compares them: a model
/// that types a guess and reads the result would learn the value. Kept while
/// the app runs. A page that builds its field anew is a new field, and a
/// guess can get in by paste from a menu; `FieldAnswers.maxMisses` bounds those.
enum TypedFields {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var nodes: [AXNode] = []
    nonisolated(unsafe) private static var pids: Set<pid_t> = []

    static func add(_ n: AXNode) {
        lock.withLock { if !nodes.contains(where: { CFEqual($0.element, n.element) }) { nodes.append(n) } }
    }

    /// Something was typed in this app, and where is not known.
    static func add(pid: pid_t) { _ = lock.withLock { pids.insert(pid) } }

    static func contains(_ n: AXNode) -> Bool {
        lock.withLock { pids.contains(n.pid) || nodes.contains { CFEqual($0.element, n.element) } }
    }

    /// Lines that can put a text of the model's choice into the focused
    /// field. Not Tab, Escape or scrolling keys, nor a Command shortcut other
    /// than paste, cut and undo: an extension's own shortcut fills the fields.
    static func changesText(_ cmd: Command, held: [String]) -> Bool {
        let keys: [String]
        switch cmd {
        case .type, .typeElement: return true
        case .press(let k): keys = held + k
        case .hold(let k): keys = held + [k]
        default: return false
        }
        let names = Set(keys.map { (Keys.normalize($0) ?? $0).replacingOccurrences(of: "right", with: "") })  // rightcmd is cmd
        if names.contains("cmd") { return !names.isDisjoint(with: ["v", "x", "z"]) }
        if names.isSuperset(of: ["control", "shift"]) { return false }
        return !names.isSubset(of: ["", "shift", "control", "option", "fn", "tab", "escape", "pageup", "pagedown", "home", "end", "left"])
    }
}

/// Reads the form fields of the app's front window for `FieldChecker`.
/// Password fields, search fields and saved logins are not read. What it
/// returns stays in this process.
enum FieldReader {
    static let roles: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXPopUpButton", "AXDateField", "AXDateTimeArea"]

    static func boxes(of app: NSRunningApplication, maxNodes: Int = 6000) -> (boxes: [FieldBox], complete: Bool) {
        let root = AXNode.application(pid: app.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.5)
        guard let window = root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute) else { return ([], false) }
        let reads = AXNode.Reads()
        let read = AXNode.$reads.withValue(reads) {
            boxes(in: window, maxNodes: maxNodes, saved: FilledLoginFields.contains, typed: TypedFields.contains)
        }
        return (read.boxes, read.complete && !reads.incomplete)
    }

    static func boxes<N: FieldNode>(in window: N, maxNodes: Int = 6000, saved: (N) -> Bool, typed: (N) -> Bool) -> (boxes: [FieldBox], complete: Bool) {
        var out: [FieldBox] = []
        var texts: [FieldBox.Text] = []
        var lost = false
        let area = window.frame
        var walk = BoundedWalk([(node: window, groups: [String]())], maxNodes: maxNodes)
        while let (n, groups) = walk.next() {
            let role = n.role, subrole = n.subrole
            if role.isEmpty { lost = true }  // the page took it away while it was read
            if role == "AXStaticText" {
                texts.append(.init(n.value ?? n.title))
                continue
            }
            if role == "AXHeading", let text = heading(n) {
                texts.append(.init(text, level: n.value.flatMap { Int($0) } ?? 9))
                continue
            }
            if AXSearch.isSecure(role: role, subrole: subrole) || subrole == "AXSearchField" || saved(n) {
                // Not read. It still parts what is before it from what is after.
                out.append(FieldBox(names: [], texts: texts, value: nil))
                texts = []
                continue
            }
            if roles.contains(role) {
                let title = n.title, label = n.label
                let names = [title, label, n.placeholder, n.identifier, n.help]
                // No value at all is an empty field only when the app says so.
                let value = n.value ?? (n.isTextEmpty ? "" : nil)
                let frame = n.frame
                let visible = frame.map { f in
                    f.width > 2 && f.height > 2 && area.map { f.maxX > $0.minX && f.minX < $0.maxX } ?? false
                } ?? false
                out.append(FieldBox(names: names.filter { !$0.isEmpty }, labelled: !(title.isEmpty && label.isEmpty),
                                    popup: role == "AXPopUpButton", texts: texts,
                                    groups: groups, frame: frame ?? .zero, value: value, typed: typed(n), visible: visible))
                texts = []
                continue
            }
            let own = role == "AXGroup" ? [n.title, n.label].first { !$0.isEmpty } : nil
            let inside = own.map { groups + [String($0.prefix(80))] } ?? groups
            walk.stack.append(contentsOf: n.children.reversed().map { ($0, inside) })
        }
        return (out, !walk.unfinished && !lost)
    }

    /// The text of a heading; nil when it holds a field, or too much, and is walked.
    private static func heading<N: FieldNode>(_ n: N) -> String? {
        var texts: [String] = []
        var walk = BoundedWalk(n.children.reversed(), maxNodes: 50)
        while let c = walk.next() {
            if roles.contains(c.role) { return nil }
            if c.role == "AXStaticText" { texts.append(c.value ?? c.title) }
            walk.stack.append(contentsOf: c.children.reversed())
        }
        if walk.unfinished { return nil }
        return texts.isEmpty ? [n.title, n.label].first { !$0.isEmpty } ?? "" : texts.joined(separator: " ")
    }
}

/// What `FieldReader` reads of an element. Tests give it a page of their own.
protocol FieldNode: ContextNode {
    var frame: CGRect? { get }
    var placeholder: String { get }
    var help: String { get }
    var isTextEmpty: Bool { get }
}

extension AXNode: FieldNode {
    var placeholder: String { string("AXPlaceholderValue") ?? "" }
    var help: String { string(kAXHelpAttribute) ?? "" }
    /// The field reports zero characters.
    var isTextEmpty: Bool { (attr(kAXNumberOfCharactersAttribute) as? NSNumber)?.intValue == 0 }
}

/// `Freefall answers`: registers the user's own values as hashes. They are
/// typed at a prompt on the terminal, not shown, and never an argument, so
/// they are in no file and no shell history.
public enum AnswersCommand {
    public static func run(_ args: [String]) -> Int32 {
        let url = FieldAnswers.url
        if args == ["--clear"] {
            try? FileManager.default.removeItem(at: url)
            guard (try? FileManager.default.attributesOfItem(atPath: url.path)) == nil else {
                print("Could not remove \(url.path).")
                return 1
            }
            print("Removed the registered answers.")
            return 0
        }
        guard args.isEmpty else {
            print("usage: answers [--clear]\nValues are asked for, never given as arguments.")
            return 2
        }
        var answers = FieldAnswers.load(url) ?? FieldAnswers()
        let have = answers.kinds.map { "\($0.rawValue) (\(answers.misses($0)) of \(FieldAnswers.maxMisses) wrong values seen)" }
        print("""
        Freefall can check whether a form field holds your own value. Type each value
        as you would in a form. It is not shown, and only a salted hash is kept, in
        \(url.path) (only you can read it). Someone who gets
        that file can still find a phone number, a postal code or a date by trying them all.
        Press Return alone to leave one as it is.
        Registered: \(have.isEmpty ? "nothing" : have.joined(separator: ", "))
        """)
        var changed: [FieldKind] = []
        for kind in FieldKind.allCases {
            let two = kind == .name || kind == .kana
            guard let value = ask(two ? "\(label(kind)), family name" : label(kind)) else {
                print("This needs a terminal.")
                return 1
            }
            if value.isEmpty { continue }
            guard let given = two ? ask("\(label(kind)), given name") : "" else { return 1 }
            let ok = answers.set(kind, value, given: given)
            if ok { changed.append(kind) }
            print(ok ? "  read" : "  not registered: this does not read as a whole \(kind.rawValue)")
        }
        guard !changed.isEmpty else { return 0 }
        guard answers.save(only: changed, url) else {
            print("Could not write \(url.path).")
            return 1
        }
        print("Saved. A running Freefall uses it from its next session.")
        return 0
    }

    static func label(_ kind: FieldKind) -> String {
        switch kind {
        case .name: "Name (氏名, 성명)"
        case .kana: "Name in kana (フリガナ)"
        case .phone: "Phone (電話, 전화)"
        case .email: "Email"
        case .postal: "Postal code (郵便番号, 우편번호)"
        case .address: "Address on one line, without the postal code (住所, 주소)"
        case .birth: "Date of birth, as 1990-01-31 (生年月日, 생년월일)"
        }
    }

    /// One line from the terminal itself, not shown: never from a pipe.
    static func ask(_ prompt: String) -> String? {
        var buffer = [CChar](repeating: 0, count: 1024)
        defer { for i in buffer.indices { buffer[i] = 0 } }
        guard readpassphrase(prompt + ": ", &buffer, buffer.count, RPP_REQUIRE_TTY) != nil else { return nil }
        return String(cString: buffer).trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
