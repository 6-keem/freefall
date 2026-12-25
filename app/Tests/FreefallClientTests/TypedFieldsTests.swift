import AppKit
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #35: a field Freefall typed into is never compared with the user's answers.
@Suite struct TypedFieldsTests {
    @Test func linesThatPutTextIntoAField() {
        func changes(_ keys: String..., held: [String] = []) -> Bool { TypedFields.changesText(.press(keys: keys), held: held) }
        #expect(TypedFields.changesText(.type(text: "x"), held: []) && TypedFields.changesText(.typeElement(n: 1, text: "x"), held: []))
        #expect(TypedFields.changesText(.hold(key: "7"), held: []))
        #expect(changes("a") && changes("shift", "a") && changes("alt", "a") && changes("ctrl", "y") && changes("down") && changes("delete"))
        #expect(changes("cmd", "v") && changes("command", "shift", "v") && changes("v", held: ["rightcmd"]) && changes("cmd", "z"))
        // An extension's own shortcut fills the fields: that is what is checked.
        #expect(!changes("cmd", "shift", "y") && !changes("ctrl", "shift", "y"))
        #expect(!changes("tab") && !changes("shift", "tab") && !changes("escape") && !changes("pagedown") && !changes("right"))
        #expect(!TypedFields.changesText(.click(x: 1, y: 1, button: .left, count: 1), held: []))
    }

    /// Made-up processes, so no other test's nodes are touched.
    func node(_ pid: pid_t) -> AXNode { AXNode.application(pid: pid) }

    @Test func theFieldsBeforeAndAfterTypingAreNoted() {
        let e = Executor(mode: .background, poster: RecordingPoster())
        e.notesTyping = true
        var focus: [AXNode?] = [node(990_001), node(990_002)]
        e.focusedForTyping = { (990_000, focus.removeFirst()) }
        e.noteTyping(.press(keys: ["cmd", "shift", "y"]))
        #expect(focus.count == 2)
        e.noteTyping(.type(text: "x"))
        e.noteTyping(.type(text: "x"))
        #expect(TypedFields.contains(node(990_001)) && TypedFields.contains(node(990_002)) && !TypedFields.contains(node(990_000)))
    }

    @Test func everyExecutedLineIsNoted() {
        let e = Executor(mode: .background, poster: RecordingPoster())
        e.notesTyping = true
        e.typesIntoSecureField = { true }  // refused, so nothing is posted anywhere
        e.focusedForTyping = { [self] in (990_030, node(990_031)) }
        #expect(!e.execute(.type(text: "x"), mapping: nil).ok)
        #expect(TypedFields.contains(node(990_031)))
    }

    @Test func typingNobodyCanFollowCountsForTheWholeApp() {
        for (pid, text, focused) in [(pid_t(990_010), "a\tb", node(990_011)), (990_020, "a", nil)] {
            let e = Executor(mode: .background, poster: RecordingPoster())
            e.focusedForTyping = { (pid, focused) }
            e.noteTyping(.type(text: text))
            #expect(!TypedFields.contains(node(pid)))  // no answers registered: nothing is noted
            e.notesTyping = true
            e.noteTyping(.type(text: text))
            #expect(TypedFields.contains(node(pid)))
        }
    }
}
