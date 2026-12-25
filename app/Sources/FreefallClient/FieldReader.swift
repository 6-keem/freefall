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
        return AXNode.$reads.withValue(reads) {
            var out: [FieldBox] = []
            var before = ""
            var walk = BoundedWalk([(node: window, groups: [String]())], maxNodes: maxNodes)
            while let (n, groups) = walk.next() {
                let role = n.role, subrole = n.subrole
                if role == "AXStaticText" {
                    before = String((before + " " + (n.value ?? n.title)).suffix(300))
                    continue
                }
                if AXSearch.isSecure(role: role, subrole: subrole) || subrole == "AXSearchField" || FilledLoginFields.contains(n) {
                    before = ""
                    continue
                }
                if roles.contains(role) {
                    let title = n.title, label = n.label
                    let names = [title, label, n.string("AXPlaceholderValue") ?? "", n.identifier, n.string(kAXHelpAttribute) ?? ""]
                    // No value at all is an empty field only when the app says so.
                    let value = n.value ?? (n.isTextEmpty ? "" : nil)
                    out.append(FieldBox(names: names.filter { !$0.isEmpty }, labelled: !(title.isEmpty && label.isEmpty),
                                        popup: role == "AXPopUpButton", before: before.trimmingCharacters(in: .whitespaces),
                                        groups: groups, frame: n.frame ?? .zero, value: value, typed: TypedFields.contains(n)))
                    before = ""
                    continue
                }
                let own = role == "AXGroup" ? [n.title, n.label].first { !$0.isEmpty } : nil
                let inside = own.map { groups + [String($0.prefix(80))] } ?? groups
                walk.stack.append(contentsOf: n.children.reversed().map { ($0, inside) })
            }
            return (out, !walk.unfinished && !reads.incomplete)
        }
    }
}

extension AXNode {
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
        for kind in FieldKind.allCases {
            let two = kind == .name || kind == .kana
            guard let value = ask(two ? "\(label(kind)), family name" : label(kind)) else {
                print("This needs a terminal.")
                return 1
            }
            if value.isEmpty { continue }
            guard let given = two ? ask("\(label(kind)), given name") : "" else { return 1 }
            let ok = answers.set(kind, value, given: given)
            print(ok ? "  registered (\((value + given).count) characters)" : "  not registered: this does not read as a whole \(kind.rawValue)")
        }
        guard !answers.kinds.isEmpty else { return 0 }
        do { try answers.save(url) } catch {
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
