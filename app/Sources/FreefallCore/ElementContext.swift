import Foundation

/// What the brain's safety gate reads around an element besides its own
/// name: the dialog it sits in and, for an element with no name, its nearest
/// named ancestor. Pure rules, so they are testable without the
/// Accessibility API.
public enum ElementContext {
    public static let dialogLimit = 200
    public static let nameLimit = 120

    /// A container whose title and text make the context of the buttons in
    /// it: a sheet, a dialog or alert window, or a web page's dialog (a group
    /// with subrole AXApplicationDialog or AXApplicationAlertDialog, from
    /// role="dialog" and role="alertdialog"). An OK button under "Delete
    /// “Report 12”? This cannot be undone." is a delete. Titled groups are
    /// not: a settings pane titled "Notifications for sent mail" would make
    /// every switch in it ask.
    public static func isDialog(role: String, subrole: String, title: String) -> Bool {
        role == "AXSheet" || role == "AXDialog" || subrole == "AXDialog" || subrole == "AXSystemDialog"
            || subrole == "AXApplicationDialog" || subrole == "AXApplicationAlertDialog"
    }

    /// Containers that open on top of an app for a moment: an open menu, a
    /// popover, a sheet, a dialog or alert window. What sits in one is what
    /// the user is looking at, and controls behind it are often covered, so
    /// the element table lists it first (`layer`).
    public static func layer(role: String, subrole: String) -> String? {
        switch role {
        case "AXMenu": return "menu"
        case "AXPopover": return "popover"
        case "AXSheet": return "sheet"
        case "AXDialog": return "dialog"
        default:
            return subrole == "AXDialog" || subrole == "AXSystemDialog" || subrole == "AXApplicationDialog"
                || subrole == "AXApplicationAlertDialog" ? "dialog" : nil
        }
    }

    /// The dialog's title, then its texts, on one line and capped.
    public static func dialogText(title: String, texts: [String], limit: Int = dialogLimit) -> String {
        let parts = ([title] + texts).map { $0.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
            .filter { !$0.isEmpty }
        var seen = Set<String>()
        let unique = parts.filter { seen.insert($0).inserted }
        return String(unique.joined(separator: " ").prefix(limit))
    }

    /// The name an element is reported by: title, description, placeholder,
    /// then help (tooltip). Empty when it has none of them.
    public static func name(title: String, label: String, placeholder: String, help: String) -> String {
        let n = [title, label, placeholder, help].first { !$0.trimmingCharacters(in: .whitespaces).isEmpty } ?? ""
        return String(n.prefix(nameLimit))
    }

    /// The name an unnamed element inherits for its children: its own title
    /// or description, else the one it inherited. Windows pass theirs on
    /// to nobody: a document title ("Blog post draft") says nothing about
    /// the buttons in it.
    public static func ancestor(role: String, ownName: String, inherited: String) -> String {
        if role == "AXWindow" { return "" }
        return ownName.isEmpty ? inherited : String(ownName.prefix(nameLimit))
    }

    /// An unnamed control is listed when it has a tooltip or a named
    /// ancestor, so a pixel click on it can still be named for the gate.
    /// A text input is always listed, named or not: the body of a new, empty
    /// note has no title, label, value or placeholder, and with no row for
    /// it the planner pressed the disabled New Note button for ten turns
    /// (case notes-002) while keyboard focus sat in that body.
    public static func listsUnnamed(pressable: Bool, help: String, ancestor: String, textInput: Bool = false) -> Bool {
        textInput || (pressable && !(help.isEmpty && ancestor.isEmpty))
    }

    /// Words in a text field's name (title, description, placeholder,
    /// identifier, help) that mark it as personal information: the field is
    /// blacked out of frames and its value is never reported, like a
    /// password field. Japanese, English and Korean. Matched as substrings,
    /// case-insensitive, so "Email address" and "user_phone" count. The same
    /// list as personal_fields.PERSONAL_WORDS in the brain.
    public static let personalWords: [String] = [
        "氏名", "名前", "フリガナ", "ふりがな", "姓", "住所", "帰省先", "郵便番号", "電話", "携帯", "連絡先", "メール",
        "生年月日", "性別", "国籍", "学校", "大学", "学籍番号", "マイナンバー", "個人番号", "運転免許", "パスポート", "旅券",
        "口座",
        "name", "address", "street", "phone", "mobile", "email", "e-mail", "birth", "gender", "nationality", "zip",
        "postal", "postcode", "post code", "social security", "passport", "driver", "account number", "account no",
        "student", "school", "university",
        "성명", "성함", "이름", "생년월일", "생일", "성별", "주소", "우편번호", "전화", "휴대폰", "핸드폰", "연락처", "이메일",
        "주민등록", "외국인등록", "여권", "운전면허", "계좌", "학교", "학번", "국적",
    ]

    /// Words too short to match inside others ("dob" in "adobe", "city" in
    /// "capacity", 성 in 완성, 名 in 会社名, メイ in メイン): whole words only,
    /// with no letter right before or after them. personal_fields.PERSONAL_TERMS.
    public static let personalTerms: [String] = ["dob", "sex", "city", "state", "cell", "ssn", "acct", "성", "名", "セイ", "メイ"]

    static func hasTerm(_ text: String) -> Bool {
        personalTerms.contains { term in
            var from = text.startIndex
            while let r = text.range(of: term, options: .literal, range: from..<text.endIndex) {
                let before = r.lowerBound > text.startIndex && text[text.index(before: r.lowerBound)].isLetter
                let after = r.upperBound < text.endIndex && text[r.upperBound].isLetter
                if !before && !after { return true }
                from = text.index(after: r.lowerBound)
            }
            return false
        }
    }

    /// Roles whose value is typed text.
    public static let personalRoles: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox"]

    /// `mask_personal_fields`: on unless the app's defaults
    /// (`defaults write <bundle id> MaskPersonalFields -bool NO`) or
    /// FREEFALL_MASK_PERSONAL_FIELDS=0 turn it off.
    nonisolated(unsafe) public static var maskPersonalFields: Bool = {
        if let v = UserDefaults.standard.object(forKey: "MaskPersonalFields") as? Bool { return v }
        let env = ProcessInfo.processInfo.environment["FREEFALL_MASK_PERSONAL_FIELDS"]?.lowercased()
        return !["0", "off", "false", "no"].contains(env ?? "")
    }()

    /// A text field for personal information (`personalWords` or
    /// `personalTerms` in its names).
    /// A search field never is: what is searched for is not stored data.
    public static func isPersonal(role: String, subrole: String, names: [String]) -> Bool {
        guard maskPersonalFields, personalRoles.contains(role), subrole != "AXSearchField" else { return false }
        let text = names.joined(separator: " ").lowercased()
        return !text.isEmpty && (personalWords.contains { text.contains($0) } || hasTerm(text))
    }

    /// A password field: never read, and nothing under it either.
    public static func isSecure(role: String, subrole: String) -> Bool {
        role == "AXSecureTextField" || subrole == "AXSecureTextField"
    }

    /// A password field's row as it may leave this Mac: role, frame, table
    /// number, enabled and layer only. No title, label, placeholder, id,
    /// value, help, ancestor or dialog text, whatever the reader filled in.
    public static func textFree(_ info: AXElementInfo) -> AXElementInfo {
        AXElementInfo(role: "AXSecureTextField", x: info.x, y: info.y, w: info.w, h: info.h, n: info.n,
                      enabled: info.enabled, layer: info.layer)
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    public static func dialogText<N: ContextNode>(of d: N, title: String, maxNodes: Int = 80) -> String {
        var texts: [String] = []
        var stack = Array(d.children.reversed())
        var seen = 0
        while let n = stack.popLast(), seen < maxNodes {
            seen += 1
            let role = n.role
            if isSecure(role: role, subrole: n.subrole) { continue }
            if role == "AXStaticText", let v = n.value, !v.isEmpty { texts.append(v) }
            stack.append(contentsOf: n.children.reversed())
        }
        return dialogText(title: title, texts: texts)
    }

    /// The dialog text an open container inherits when the walk starts at
    /// the container itself rather than at its window: that of its nearest
    /// dialog ancestor, up to and including its window. A popover in a
    /// "Delete account? This cannot be undone." dialog keeps that text for
    /// the gate. "" when no ancestor up to the window is a dialog.
    public static func inheritedDialogText<N: ContextNode>(_ n: N, maxDepth: Int = 32) -> String {
        inheritedDialog(n, maxDepth: maxDepth)?.text ?? ""
    }

    /// That dialog itself, with its text.
    public static func inheritedDialog<N: ContextNode>(_ n: N, maxDepth: Int = 32) -> (node: N, text: String)? {
        var p = n.parent
        var depth = 0
        while let a = p, depth < maxDepth {
            depth += 1
            let own = a.title.isEmpty ? a.label : a.title
            if isDialog(role: a.role, subrole: a.subrole, title: own) { return (a, dialogText(of: a, title: own)) }
            if a.role == "AXWindow" || a.role == "AXApplication" { return nil }
            p = a.parent
        }
        return nil
    }

    /// Which item a list row shows: its identifier and its first text (never
    /// under a password field). Kept on this Mac, for the check before a
    /// numbered control in the row is used; never sent.
    public static func rowText<N: ContextNode>(of row: N, maxNodes: Int = 30) -> String {
        var stack = [row]
        var seen = 0
        while let n = stack.popLast(), seen < maxNodes {
            seen += 1
            let role = n.role
            if isSecure(role: role, subrole: n.subrole) { continue }
            if role == "AXStaticText", let v = n.value, !v.isEmpty {
                return row.identifier + "\u{1F}" + String(v.prefix(nameLimit))
            }
            stack.append(contentsOf: n.children.reversed())
        }
        return row.identifier + "\u{1F}"
    }

    static let secondsLeft = try! NSRegularExpression(
        pattern: #"(?<![\d:.,])(?:(\d{1,2}):([0-5]\d)|(\d{1,4})\s?(?:seconds?|secs?|s|초|秒钟|秒鐘|秒)(?![a-z]))(?![\d:])"#,
        options: .caseInsensitive)

    /// The same text, or one that only counted down: every number that
    /// changed is a count of seconds ("in 59 seconds", "0:59", "59초") that
    /// went down by the time that passed. Any other number is another
    /// question ("Delete 3 files?").
    public static func sameText(_ then: String, _ now: String, elapsed: Double) -> Bool {
        if then == now { return true }
        func split(_ s: String) -> (rest: String, seconds: [Double]) {
            let ns = s as NSString
            var rest = "", seconds: [Double] = [], end = 0
            for m in secondsLeft.matches(in: s, range: NSRange(location: 0, length: ns.length)) {
                func part(_ i: Int) -> Double { m.range(at: i).location == NSNotFound ? 0 : Double(ns.substring(with: m.range(at: i))) ?? 0 }
                rest += ns.substring(with: NSRange(location: end, length: m.range.location - end)) + "\u{0}"
                seconds.append(part(1) * 60 + part(2) + part(3))
                end = m.range.location + m.range.length
            }
            return (rest + ns.substring(from: end), seconds)
        }
        let a = split(then), b = split(now)
        guard !a.seconds.isEmpty, a.seconds.count == b.seconds.count else { return false }
        // Fewer digits let one more letter in under the dialog text's cap.
        let capped = then.count >= dialogLimit || now.count >= dialogLimit
        guard a.rest == b.rest || (capped && (a.rest.hasPrefix(b.rest) || b.rest.hasPrefix(a.rest))) else { return false }
        return zip(a.seconds, b.seconds).allSatisfy { $0 == $1 || ($0 > $1 && abs($0 - $1 - elapsed) <= 3) }
    }
}

/// A node of the accessibility tree as the context rules read it: AXNode
/// in the client, a small fake tree in tests.
public protocol ContextNode {
    var role: String { get }
    var subrole: String { get }
    var title: String { get }
    var label: String { get }
    var identifier: String { get }
    var value: String? { get }
    var children: [Self] { get }
    var parent: Self? { get }
}

extension ContextNode {
    public var identifier: String { "" }
}

/// The dialog and the list row a listed control sits in, as they read when
/// it was listed. A button can keep its name and place while the question
/// above it, or the item in its row, becomes another one.
public struct ElementSurroundings<N: ContextNode> {
    public var dialog: (node: N, text: String)?
    public var row: (node: N, text: String)?
    public var readAt: Double

    public init(dialog: (node: N, text: String)?, row: (node: N, text: String)?, readAt: Double) {
        self.dialog = dialog
        self.row = row
        self.readAt = readAt
    }

    /// nil when both still read the same; otherwise what changed (reported
    /// as `stale_target`, never with the text). `answers`: the line answers
    /// the dialog. Filling a field in it does not, and a form's own hints
    /// change while it is filled.
    public func changed(answers: Bool, now: Double) -> String? {
        if answers, let (node, text) = dialog {
            let title = node.title
            let current = ElementContext.dialogText(of: node, title: title.isEmpty ? node.label : title)
            if !ElementContext.sameText(text, current, elapsed: now - readAt) { return "dialog changed" }
        }
        if let (node, text) = row, !ElementContext.sameText(text, ElementContext.rowText(of: node), elapsed: now - readAt) {
            return "row changed"
        }
        return nil
    }
}
