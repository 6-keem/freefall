import CoreGraphics
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #35: the walk of `FieldReader` over made-up pages. The Accessibility
/// calls under it need a permission the tests do not have.
@Suite struct FieldReaderTests {
    final class Node: FieldNode {
        var role: String, subrole = "", title = "", label = "", identifier = "", value: String?, children: [Node] = []
        var parent: Node? { nil }
        var frame: CGRect? = CGRect(x: 10, y: 10, width: 100, height: 20), placeholder = "", help = "", isTextEmpty = false
        init(_ role: String, _ value: String? = nil, title: String = "", subrole: String = "", of children: [Node] = []) {
            (self.role, self.value, self.title, self.subrole, self.children) = (role, value, title, subrole, children)
        }
    }

    func text(_ s: String) -> Node { Node("AXStaticText", s) }

    func read(_ nodes: [Node], maxNodes: Int = 6000) -> (boxes: [FieldBox], complete: Bool) {
        let window = Node("AXWindow", of: nodes)
        window.frame = CGRect(x: 0, y: 0, width: 800, height: 600)
        return FieldReader.boxes(in: window, maxNodes: maxNodes, saved: { $0.title == "saved" }, typed: { $0.title == "typed" })
    }

    @Test func labelsHeadingsAndGroupsAreKept() throws {
        let group = Node("AXGroup", title: "保護者", of: [text("電話番号"), Node("AXTextField", "090-1111-2222")])
        let got = read([Node("AXHeading", "2", of: [text("Emergency"), text("contact")]), text("Name"), Node("AXTextField", "x", title: "Name"), group])
        #expect(got.complete && got.boxes.count == 2)
        #expect(got.boxes[0].texts.map(\.text) == ["Emergency contact", "Name"] && got.boxes[0].texts.map(\.level) == [2, nil])
        #expect(got.boxes[0].labelled && !got.boxes[1].labelled && got.boxes[1].groups == ["保護者"] && got.boxes[1].value == "090-1111-2222")
    }

    @Test func passwordsSearchFieldsAndSavedLoginsAreNotRead() {
        let got = read([
            text("緊急連絡先"), Node("AXTextField", "secret", title: "Password", subrole: "AXSecureTextField"),
            Node("AXTextField", "secret", title: "Search", subrole: "AXSearchField"), Node("AXTextField", "secret", title: "saved"),
            Node("AXTextField", "x", title: "typed"),
        ])
        #expect(got.boxes.map(\.value) == [nil, nil, nil, "x"] && got.boxes.map(\.typed) == [false, false, false, true])
        #expect(got.boxes.prefix(3).allSatisfy { $0.names.isEmpty })
        #expect(got.boxes[0].texts.map(\.text) == ["緊急連絡先"])  // the section is not forgotten
    }

    @Test func aFieldWithNoSizeOrBesideTheWindowIsNotSeen() {
        let fields = [CGRect(x: -9999, y: 10, width: 100, height: 20), CGRect(x: 10, y: 10, width: 1, height: 1), nil,
                      CGRect(x: 10, y: 3000, width: 100, height: 20)].map { f in
            let n = Node("AXTextField", "x", title: "Phone")
            n.frame = f
            return n
        }
        #expect(read(fields).boxes.map(\.visible) == [false, false, false, true])  // the last is only scrolled away
    }

    @Test func whatCouldNotBeReadIsNotCalledRead() {
        #expect(!read([text("a"), Node("")]).complete)  // taken away by the page while it was read
        #expect(!read([text("a"), text("b"), text("c")], maxNodes: 2).complete)
        let unread = Node("AXTextField", title: "Phone"), empty = Node("AXTextField", title: "Phone")
        empty.isTextEmpty = true
        #expect(read([unread, empty]).boxes.map(\.value) == [nil, ""])
    }

    @Test func aHeadingWithAFieldInItIsWalked() {
        #expect(read([Node("AXHeading", "3", of: [text("Phone"), Node("AXTextField", "1")])]).boxes.count == 1)
    }
}
