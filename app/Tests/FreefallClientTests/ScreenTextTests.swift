import AppKit
import CoreGraphics
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// `ax.read` reads nothing from an app it must not (no real window needed).
@Suite struct ScreenTextTests {
    let m = Mapping(shotW: 1000, shotH: 1000,
                    display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func noAppNoFrameOrANeverTouchAppReadsAsBlocked() {
        let app = NSRunningApplication.current
        let blocked = ScreenText.Read(blocked: true)
        #expect(ScreenText.read(of: nil, mapping: m) == blocked)
        #expect(ScreenText.read(of: app, mapping: nil) == blocked)
        guard let id = app.bundleIdentifier else { return }
        #expect(ScreenText.read(of: app, mapping: m, neverTouchBundleIDs: [id]) == blocked)
    }
}

/// Issue #55: the walk over made-up pages. The Accessibility calls under it
/// need a permission the tests do not have.
@Suite struct ScreenTextWalkTests {
    final class Node: ScreenNode {
        var role: String, subrole = "", title: String, label = "", value: String?, children: [Node]
        var parent: Node? { nil }
        var frame: CGRect? = CGRect(x: 10, y: 10, width: 100, height: 20)
        var attributes: [String: String] = [:]
        var hosts: [String?] = [nil]  // one per read; the last one stays
        var pageHost: String? { hosts.count > 1 ? hosts.removeFirst() : hosts[0] }
        func string(_ name: String) -> String? { name == "AXTitle" ? title : attributes[name] }
        init(_ role: String, _ value: String? = nil, title: String = "", _ attributes: [String: String] = [:], of children: [Node] = []) {
            (self.role, self.value, self.title, self.attributes, self.children) = (role, value, title, attributes, children)
        }
    }

    func text(_ s: String) -> Node { Node("AXStaticText", s) }

    func page(_ hosts: String?..., of children: [Node]) -> Node {
        let n = Node("AXWebArea", of: children)
        n.hosts = hosts
        return n
    }

    func read(_ nodes: [Node]) -> [AXText.Item] { whole(nodes).texts }

    func whole(_ nodes: [Node], maxNodes: Int = 1000, maxChars: Int = 1000, maxSearched: Int = 1000) -> ScreenText.Read {
        let m = Mapping(shotW: 1000, shotH: 1000,
                        display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
        var (out, held, _, _) = ScreenText.walk([Node("AXWindow", of: nodes)], mapping: m, until: .distantFuture, maxNodes: maxNodes,
                                                maxChars: maxChars, maxSearched: maxSearched, saved: { $0.title == "saved" })
        out.leaveOut(held, maxChars: maxChars)
        return out
    }

    @Test func nothingUnderAPersonalOrFilledLoginFieldIsRead() {
        for title in ["Email", "saved"] {
            let field = Node("AXTextField", title: title, of: [Node("AXGroup", title: "mina@example.com", of: [text("mina@example.com")])])
            #expect(read([field, text("Notice")]).map(\.text) == [title, "Notice"])
            field.value = "mina@example.com"
            #expect(read([field, text("Notice")]).map(\.text) == [title, "Notice"])
        }
        let notes = Node("AXTextArea", "all of it", title: "Notes", of: [text("a line")])
        #expect(read([notes]).map(\.text) == ["Notes", "all of it", "a line"])  // any other field as before
    }

    @Test func theHelpAndTheDOMIdentifierNameAField() {
        for name in ["AXHelp", "AXDOMIdentifier"] {
            #expect(read([Node("AXTextField", "555 0100", [name: "phone"])]).isEmpty)
            #expect(read([Node("AXTextField", "555 0100", [name: "notes"])]).map(\.text) == ["555 0100"])
        }
    }

    @Test func textThatShowsAPersonalFieldAgainIsLeftOut() {
        let field = Node("AXTextField", "Ann", title: "Name")
        let row = Node("AXRow", title: "NameAnnSave", of: [text("Name"), field, text("Save")])
        #expect(read([text("Hello, Ann!"), text("Annual report"), row, text("Ann")]).map(\.text)
            == ["Annual report", "Name", "Name", "Save"])
        field.frame = CGRect(x: 10, y: 5000, width: 100, height: 20)  // scrolled away
        #expect(read([text("Ann"), field]).isEmpty)
        #expect(read([Node("AXTextArea", "1 Pine Road\nSpringfield", title: "Address"), text("Springfield")]).map(\.text) == ["Address"])
        // An empty field's placeholder is not what it holds.
        let empty = Node("AXTextField", nil, ["AXPlaceholderValue": "Name"], of: [text("Name")])
        #expect(read([text("Name"), empty]).map(\.text) == ["Name"])
    }

    @Test func aFieldPastALimitStillCounts() {
        let nodes = [text("Notice"), text("To mina@example.com"), text("one"), Node("AXTextField", "mina@example.com", title: "Email")]
        // The window is the first element, the field the fifth.
        let cut = [whole(nodes, maxNodes: 4), whole(nodes, maxChars: 27)]
        for read in cut { #expect(read.texts.map(\.text) == ["Notice", "one"] && read.truncated) }
        // The limit falls inside the copy: no part of it either.
        #expect(whole(nodes, maxChars: 15).texts.map(\.text) == ["Notice"])
        // The field was never reached: nothing at all.
        #expect(whole(nodes, maxNodes: 3, maxSearched: 4) == ScreenText.Read(truncated: true))
        let long = whole([text("abcdef")], maxChars: 4)
        #expect(long.texts.map(\.text) == ["abcd"] && long.truncated)
        #expect(!whole(nodes).truncated)
    }

    @Test func aLongTextLosesOnlyTheLinesThatShowThePersonalValue() {
        let field = Node("AXTextField", "Mina Kim", title: "Name")
        #expect(read([Node("AXTextArea", "first\nfrom MINA KIM\nlast", title: "Notes"), field]).map(\.text) == ["Notes", "first\nlast", "Name"])
    }

    @Test func theAddressBarDoesNotEmptyThePage() {
        let bar = Node("AXTextField", "example.com", title: "Address and search bar")
        let site = page("www.example.com", of: [text("Write to help@example.com")])
        #expect(read([bar, site]).map(\.text) == ["Address and search bar", "Write to help@example.com"])
        bar.value = "mina@example.com"  // not a page's address
        #expect(read([bar, site, text("mina@example.com")]).map(\.text) == ["Address and search bar", "Write to help@example.com"])
    }

    @Test func whereALeftOutFieldIsIsKnownForThePicture() {
        let m = Mapping(shotW: 1000, shotH: 1000,
                        display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))
        let field = Node("AXTextField", "555 0100", title: "Phone")
        let got = ScreenText.walk([Node("AXWindow", of: [text("a"), field])], mapping: m, until: .distantFuture, saved: { _ in false })
        #expect(got.fields == [field.frame])
    }

    @Test func eachTextSaysThePagesItIsIn() {
        let got = read([
            text("Other tab"),
            page("a.example", of: [text("one"), page("b.example", of: [text("two")]), page(nil, of: [text("three")])]),
            page("a.example", "b.example", of: [text("four")]),  // went to another site while it was read
        ])
        #expect(got.map(\.text) == ["Other tab", "one", "two", "three", "four"])
        #expect(got.map(\.hosts) == [nil, ["a.example"], ["a.example", "b.example"], [], []])
    }
}
