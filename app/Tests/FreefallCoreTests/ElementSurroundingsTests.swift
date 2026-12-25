import Foundation
import Testing
@testable import FreefallCore

/// Issue #29: a numbered button is not pressed once its dialog asks another
/// question or its list row shows another item.
@Suite struct ElementSurroundingsTests {
    final class Node: ContextNode {
        var role: String, subrole = "", title: String, label = "", identifier: String, value: String?
        var children: [Node] = []
        weak var parent: Node?

        init(_ role: String, title: String = "", id: String = "", value: String? = nil, _ children: [Node] = []) {
            (self.role, self.title, self.identifier, self.value, self.children) = (role, title, id, value, children)
            for c in children { c.parent = self }
        }
    }

    func around(dialog: Node? = nil, row: Node? = nil) -> ElementSurroundings<Node> {
        ElementSurroundings(dialog: dialog.map { ($0, ElementContext.dialogText(of: $0, title: $0.title)) },
                            row: row.map { ($0, ElementContext.rowText(of: $0)) }, readAt: 100)
    }

    @Test func anotherQuestionInTheSameDialogIsStale() {
        let question = Node("AXStaticText", value: "Open file A?")
        let sheet = Node("AXSheet", [question, Node("AXButton", title: "OK")])
        let s = around(dialog: sheet)
        #expect(s.changed(answers: true, now: 101) == nil)
        question.value = "Open file B?"
        #expect(s.changed(answers: true, now: 101) == "dialog changed")
        // Filling the next field of a form does not answer the dialog.
        #expect(s.changed(answers: false, now: 101) == nil)
        sheet.children = []  // the dialog went away
        #expect(s.changed(answers: true, now: 101) == "dialog changed")
    }

    @Test func aDialogThatWasEmptyWhenListedIsReadToo() {
        let sheet = Node("AXSheet", [Node("AXButton", title: "OK")])
        let s = around(dialog: sheet)
        #expect(s.changed(answers: true, now: 100) == nil)
        sheet.children.append(Node("AXStaticText", value: "Delete everything?"))
        #expect(s.changed(answers: true, now: 100) == "dialog changed")
    }

    @Test func anotherItemInTheSameRowIsStaleForEveryLine() {
        let name = Node("AXStaticText", value: "Item A")
        let row = Node("AXRow", [Node("AXCell", [name]), Node("AXCell", [Node("AXButton", title: "Remove")])])
        let s = around(row: row)
        #expect(s.changed(answers: true, now: 100) == nil)
        name.value = "Item B"
        #expect(s.changed(answers: true, now: 100) == "row changed")
        #expect(s.changed(answers: false, now: 100) == "row changed")
        name.value = "Item A"
        row.identifier = "row-2"
        #expect(s.changed(answers: true, now: 100) == "row changed")
    }

    @Test func aRowNeverReadsUnderAPasswordField() {
        let secure = Node("AXSecureTextField", [Node("AXStaticText", value: "hunter2")])
        #expect(!ElementContext.rowText(of: Node("AXRow", [secure])).contains("hunter2"))
    }

    @Test(arguments: [
        ("Restarting in 59 seconds.", "Restarting in 49 seconds."),
        ("Log out? 10 seconds left", "Log out? 1 second left"),
        ("0:59 남음", "0:49 남음"), ("1:05 left", "0:55 left"),
        ("30초 후에 종료됩니다", "20초 후에 종료됩니다"), ("残り30秒", "残り20秒"),
        ("Ends in 40s. Keep 3 files?", "Ends in 30s. Keep 3 files?"),
    ])
    func aCountdownIsTheSameDialog(_ then: String, _ now: String) {
        #expect(ElementContext.sameText(then, now, elapsed: then.hasPrefix("Log") ? 9 : 10))
        // Not by the time that passed: another question with a number in it.
        #expect(!ElementContext.sameText(then, now, elapsed: 60))
        #expect(!ElementContext.sameText(now, then, elapsed: 10))
    }

    @Test(arguments: [
        ("Delete 12 files?", "Delete 2 files?"),
        ("Pay $30?", "Pay $20?"),
        ("Pay 30 US dollars?", "Pay 20 US dollars?"),
        ("Restart in 30 seconds? Keep 3 files", "Restart in 20 seconds? Keep 2 files"),
        ("Restart in 30 seconds", "Shut down in 20 seconds"),
        ("Wait 10.30 seconds", "Wait 10.20 seconds"),
    ])
    func otherNumbersAreAnotherQuestion(_ then: String, _ now: String) {
        #expect(!ElementContext.sameText(then, now, elapsed: 10))
    }

    @Test func aCountdownInAFullLengthDialogTextStillMatches() {
        let tail = String(repeating: "x", count: 300)
        let then = ElementContext.dialogText(title: "Closing in 10 seconds", texts: [tail])
        let now = ElementContext.dialogText(title: "Closing in 9 seconds", texts: [tail])
        #expect(then.count == now.count)
        #expect(ElementContext.sameText(then, now, elapsed: 1))
    }

    @Test func aNewRowMakesANewTableAndIsNeverSent() throws {
        func entry(_ row: String?) -> ElementEntry<Int> {
            let info = AXElementInfo(role: "AXButton", title: "Remove", x: 1, y: 2, w: 3, h: 4)
            var e = ElementEntry(info: info, actionable: true,
                                 snapshot: ElementSnapshot(role: "AXButton", name: "Remove", frame: [1, 2, 3, 4], enabled: true, pid: 1), ref: 0)
            e.row = row
            return e
        }
        #expect(ElementOrdering.sameTable([entry("a")], [entry("a")]))
        #expect(!ElementOrdering.sameTable([entry("a")], [entry("b")]))
        #expect(!String(decoding: try JSONEncoder().encode(entry("fixture-row").info), as: UTF8.self).contains("fixture-row"))
    }
}
