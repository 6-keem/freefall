import AppKit
import Foundation
import FreefallCore

/// The target app's code-signing identity, display name and (for browsers)
/// the host of the page it shows (AXURL of the web area).
public struct SavedLoginContext: Equatable, Sendable {
    public var identity: AppIdentity
    public var appName: String
    /// The real page host for a browser; nil for a native app.
    public var host: String?
    public var pid: pid_t

    public init(identity: AppIdentity, appName: String, host: String? = nil, pid: pid_t) {
        self.identity = identity
        self.appName = appName
        self.host = host
        self.pid = pid
    }

    /// The context for `pid`, or the frontmost app when nil.
    public static func current(pid: pid_t? = nil) -> SavedLoginContext? {
        let app: NSRunningApplication?
        if let pid {
            app = NSRunningApplication(processIdentifier: pid)
        } else {
            app = Apps.frontmost
        }
        guard let app, let identity = AppSigning.identity(pid: app.processIdentifier) else { return nil }
        let name = app.localizedName ?? app.bundleIdentifier ?? identity.bundleID
        let host = SavedLoginFill.browserBundleIDs.contains(identity.bundleID)
            ? SavedLoginFill.pageHost(pid: app.processIdentifier)
            : nil
        return SavedLoginContext(identity: identity, appName: name, host: host, pid: app.processIdentifier)
    }
}

/// A node of the accessibility tree used to find one login form. Snapshotting
/// never reads a value; a secure field's subtree is not walked.
struct LoginFieldNode {
    var role: String
    var pid: pid_t
    var enabled: Bool
    var frame: CGRect?
    var isSecure: Bool
    var settable: Bool
    var name: String
    var children: [LoginFieldNode]
    var setValue: (String) -> Bool
    /// A web area's page host, read each time it is asked.
    var pageHost: () -> String? = { nil }
    var node: AXNode?
}

/// Pure login-form locator over a field tree. The username field must be in
/// the nearest form-like container that also holds the secure field; a whole
/// window/webpage is never searched for "some other" text field.
enum LoginFieldLocator {
    static func snapshot(_ n: AXNode, pid: pid_t, depth: Int = 0, budget: inout Int) -> LoginFieldNode? {
        guard depth < 32, budget > 0 else { return nil }
        budget -= 1
        let role = n.role
        let secure = n.isSecure
        let samePID = n.pid == pid
        let settable = samePID && n.isSettable(kAXValueAttribute)
        let name = [n.title, n.label, n.string("AXPlaceholderValue") ?? "", n.identifier]
            .filter { !$0.isEmpty }.joined(separator: " ")
        let frame = samePID ? n.frame : nil
        var children: [LoginFieldNode] = []
        if !secure, !AXNode.textRoles.contains(role) {
            for c in n.children {
                if let s = snapshot(c, pid: pid, depth: depth + 1, budget: &budget) { children.append(s) }
            }
        }
        return LoginFieldNode(
            role: role, pid: n.pid, enabled: n.enabled, frame: frame, isSecure: secure,
            settable: settable, name: name, children: children,
            setValue: { value in n.pid == pid && n.set(kAXValueAttribute, value as CFString) },
            pageHost: { SavedLoginFill.host(of: n) }, node: n
        )
    }

    /// Every settable, enabled, non-secure text field under `node`.
    static func textFields(in node: LoginFieldNode, pid: pid_t) -> [LoginFieldNode] {
        if node.isSecure { return [] }
        if AXNode.textRoles.contains(node.role) {
            guard node.pid == pid, node.enabled, node.frame != nil, node.settable else { return [] }
            return [node]
        }
        return node.children.flatMap { textFields(in: $0, pid: pid) }
    }

    /// Secure settable fields with their ancestor chain (nearest parent last).
    static func secureFields(in node: LoginFieldNode, pid: pid_t, ancestors: [LoginFieldNode] = [])
        -> [(LoginFieldNode, [LoginFieldNode])]
    {
        if node.isSecure {
            guard node.pid == pid, node.enabled, node.frame != nil, node.settable else { return [] }
            return [(node, ancestors)]
        }
        var out: [(LoginFieldNode, [LoginFieldNode])] = []
        let path = ancestors + [node]
        for c in node.children { out += secureFields(in: c, pid: pid, ancestors: path) }
        return out
    }

    static func username(for pass: LoginFieldNode, ancestors: [LoginFieldNode], pid: pid_t) -> LoginFieldNode? {
        guard let pf = pass.frame else { return nil }
        let pcenter = CGPoint(x: pf.midX, y: pf.midY)
        for ancestor in ancestors.reversed() {
            if ancestor.role == "AXApplication" { return nil }
            let fields = textFields(in: ancestor, pid: pid)
            // Never past the page: the browser's own fields are not the form's.
            if fields.isEmpty, ancestor.role == "AXWebArea" { return nil }
            guard !fields.isEmpty else { continue }
            if ["AXWindow", "AXSheet", "AXDialog", "AXWebArea"].contains(ancestor.role) {
                // A window- or page-wide fallback is only safe when it has a single text field.
                return fields.count == 1 ? fields[0] : nil
            }
            // Prefer a field above the password in the same container (the usual
            // username position), then the nearest to it.
            let above = fields.filter { ($0.frame?.midY ?? .infinity) <= pcenter.y }
            let candidates = above.isEmpty ? fields : above
            return candidates.min { a, b in
                let fa = a.frame ?? .null, fb = b.frame ?? .null
                let da = hypot(fa.midX - pcenter.x, fa.midY - pcenter.y)
                let db = hypot(fb.midX - pcenter.x, fb.midY - pcenter.y)
                return da < db
            }
        }
        return nil
    }

    static func form(in root: LoginFieldNode, pid: pid_t) -> LoginFillForm? {
        for (pass, ancestors) in secureFields(in: root, pid: pid) {
            guard let user = username(for: pass, ancestors: ancestors, pid: pid),
                  let uf = user.frame, let pf = pass.frame else { continue }
            let page = ancestors.last { $0.role == "AXWebArea" }
            return LoginFillForm(
                fillUsername: { v in user.pid == pid && user.setValue(v) },
                fillPassword: { v in pass.pid == pid && pass.setValue(v) },
                frames: [uf, pf], nodes: [user.node, pass.node],
                isOn: { host in page?.pageHost() == host }
            )
        }
        return nil
    }
}

/// Fillable username and password fields of one form.
public struct LoginFillForm {
    public var fillUsername: (String) -> Bool
    public var fillPassword: (String) -> Bool
    /// Global field rectangles that must be redacted from frames sent to the model.
    public var frames: [CGRect]
    /// The same fields, so the redaction can follow them.
    var nodes: [AXNode?]
    /// Whether the fields are (still) on a page of this host; nil = no page.
    var isOn: (String?) -> Bool

    init(fillUsername: @escaping (String) -> Bool, fillPassword: @escaping (String) -> Bool, frames: [CGRect] = [],
         nodes: [AXNode?] = [], isOn: @escaping (String?) -> Bool = { _ in true }) {
        self.fillUsername = fillUsername
        self.fillPassword = fillPassword
        self.frames = frames
        self.nodes = nodes
        self.isOn = isOn
    }

    /// Find one form's secure field and its username field. Never reads either
    /// field's value; a secure field's subtree is never listed or read.
    public static func live(pid: pid_t) -> LoginFillForm? {
        var budget = 3000
        guard let root = LoginFieldLocator.snapshot(AXNode.application(pid: pid), pid: pid, budget: &budget) else { return nil }
        return LoginFieldLocator.form(in: root, pid: pid)
    }
}

/// Fields a saved login was filled into. Their text never leaves the Mac.
enum FilledLoginFields {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var nodes: [AXNode] = []

    static func add(_ n: AXNode) {
        lock.lock()
        defer { lock.unlock() }
        nodes = Array(nodes.suffix(19)) + [n]
    }

    static func contains(_ n: AXNode) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return nodes.contains { CFEqual($0.element, n.element) }
    }
}

/// One filled field to black out in frames. It follows the field; a field that
/// no longer exists is dropped, one that does not answer keeps its last place.
struct FilledField {
    var frame: CGRect
    var node: AXNode?

    /// False when the field is gone.
    mutating func refresh() -> Bool {
        guard let node else { return true }
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(node.element, kAXPositionAttribute as CFString, &value)
        if err == .invalidUIElement || (err != .success && kill(node.pid, 0) != 0) { return false }
        if let f = node.frame { frame = f }
        return true
    }
}

public enum SavedLoginFill {
    /// Browser bundle IDs, whose logins belong to a site.
    public static let browserBundleIDs: Set<String> = [
        "com.apple.Safari", "com.apple.SafariTechnologyPreview",
        "com.google.Chrome", "com.google.Chrome.canary", "com.google.Chrome.beta",
        "com.microsoft.edgemac", "com.brave.Browser", "company.thebrowser.Browser",
        "org.mozilla.firefox", "com.vivaldi.Vivaldi", "com.operasoftware.Opera",
    ]

    /// The site host of a page address (`https://a/b` or `a/b`).
    public static func host(fromAddress raw: String?) -> String? {
        guard let text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        let candidate = text.contains("://") ? text : "https://\(text)"
        guard let comps = URLComponents(string: candidate),
              let scheme = comps.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = comps.host?.lowercased(), !host.isEmpty,
              SavedLogin.normalizeHost(host) == host else { return nil }
        return host
    }

    /// The host of the page in the browser's front window, from the web area's
    /// own URL. Not the address field: it holds whatever was typed there last,
    /// also when that page was never opened.
    public static func pageHost(pid: pid_t) -> String? {
        let root = AXNode.application(pid: pid)
        guard let window = root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute) ?? root.windows.first
        else { return nil }
        var stack = [window]
        var seen = 0
        while let n = stack.popLast(), seen < 2500 {
            seen += 1
            if n.role == "AXWebArea" {
                if let host = host(of: n) { return host }
                continue
            }
            stack.append(contentsOf: n.children.reversed())
        }
        return nil
    }

    /// The host of a web area's page (http and https only).
    static func host(of webArea: AXNode) -> String? {
        guard let url = webArea.attr("AXURL") as? URL, url.scheme != nil else { return nil }
        return host(fromAddress: url.absoluteString)
    }

    /// Enrich the fill confirmation with the local target app and real page
    /// host, without sending either to the brain or model. Nil for other lines.
    public static func confirmationSummary(_ summary: String, context: SavedLoginContext?) -> String? {
        guard let context, let parsed = CommandParser.parse(summary), case .fillLogin = parsed.command else { return nil }
        let site = context.host?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let app = context.appName.trimmingCharacters(in: .whitespacesAndNewlines)
        let where_ = site.isEmpty ? app : "\(app) on \(site)"
        return where_.isEmpty ? summary : "\(summary) in \(where_)"
    }
}
