import AppKit
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

@Suite struct AXSearchTests {
    /// Case real-046: the Sound pane's Output volume slider had no row, only
    /// its Decrease and Increase buttons. A slider is listed, and its value
    /// (a number) is shown as text.
    @Test func aSliderIsListedWithItsValue() {
        #expect(AXSearch.roles.contains("AXSlider"))
        #expect(AXNode.text(NSNumber(value: 0.5)) == "0.5")
        #expect(AXNode.text(NSNumber(value: 1)) == "1")
    }

    @Test func targetSetButNotFoundReadsNoApp() {
        // Whatever app is frontmost, a missing target never falls back to it.
        let missing = "freefall-no-such-app-\(UUID().uuidString)"
        #expect(AXSearch.app(target: missing) == nil)
        let m = Mapping(shotW: 1280, shotH: 831, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 2))
        let (name, els) = AXSearch.elements(of: AXSearch.app(target: missing), mapping: m)
        #expect(name == nil && els.isEmpty)
        #expect(AXSearch.windowRects(of: AXSearch.app(target: missing), mapping: m).isEmpty)
    }

    @Test func boundTargetThatExitedReadsNoApp() throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sleep")
        p.arguments = ["5"]
        try p.run()
        let id = try #require(ProcessIdentity.of(p.processIdentifier))
        // A command-line process is no NSRunningApplication, so nil is fine
        // here; it must never be some other process.
        let alive = AXSearch.app(target: "sleep", bound: id)
        #expect(alive == nil || alive?.processIdentifier == p.processIdentifier)
        p.terminate()
        p.waitUntilExit()
        #expect(AXSearch.app(target: "sleep", bound: id) == nil)  // never another process, never the frontmost app
    }

    @Test func boundTargetWinsOverName() throws {
        let me = ProcessInfo.processInfo.processIdentifier
        let id = try #require(ProcessIdentity.of(me))
        // The name points at Finder; only the bound instance (or nothing, as
        // the test runner is no GUI app) may be read, never Finder.
        let a = AXSearch.app(target: "Finder", bound: id)
        #expect(a == nil || a?.processIdentifier == me)
        #expect(a?.bundleIdentifier != "com.apple.finder")
    }

    @Test func stateReportsNoOtherFrontmostAppWhileATargetIsSet() {
        #expect(ClientSession.reportedFrontmost(name: "Mail", pid: 10, hasTarget: true, targetPID: 20) == nil)
        #expect(ClientSession.reportedFrontmost(name: "Mail", pid: 10, hasTarget: true, targetPID: nil) == nil)
        #expect(ClientSession.reportedFrontmost(name: "FixtureApp", pid: 20, hasTarget: true, targetPID: 20) == "FixtureApp")
        #expect(ClientSession.reportedFrontmost(name: "Mail", pid: 10, hasTarget: false, targetPID: nil) == "Mail")
    }

    /// In Background mode keys go to the app last acted on.
    /// The bundle id is sent only while that app is the one in front.
    @Test func theBundleIdIsSentOnlyWhileKeysGoToTheAppInFront() {
        let notes = "com.apple.Notes"
        #expect(ClientSession.reportedBundle(notes, frontPID: 10, keysPID: 10) == notes)
        #expect(ClientSession.reportedBundle(notes, frontPID: 10, keysPID: 20) == nil)  // keys go to a chat app behind
        #expect(ClientSession.reportedBundle(notes, frontPID: 10, keysPID: nil) == nil)
        #expect(ClientSession.reportedBundle(notes, frontPID: nil, keysPID: 10) == nil)
        #expect(ClientSession.reportedBundle(nil, frontPID: 10, keysPID: 10) == nil)
        #expect(ClientSession.reportedBundle(String(repeating: "a", count: 256), frontPID: 10, keysPID: 10) == nil)
        #expect(ClientSession.reportedBundle(String(repeating: "a", count: 255), frontPID: 10, keysPID: 10) != nil)
    }

    @Test func aSearchFieldIsReportedByItsSubroleNeverByItsLabel() {
        #expect(AXSearch.reportedRole(role: "AXTextField", subrole: "AXSearchField") == "AXSearchField")
        #expect(AXSearch.reportedRole(role: "AXTextField", subrole: "") == "AXTextField")
        #expect(AXSearch.reportedRole(role: "AXTextArea", subrole: "AXSearchField") == "AXTextArea")
        #expect(AXSearch.reportedRole(role: "AXButton", subrole: "AXSearchField") == "AXButton")
    }

    @Test func secureFieldsAreNeverListed() {
        #expect(AXSearch.isSecure(role: "AXTextField", subrole: "AXSecureTextField"))
        #expect(AXSearch.isSecure(role: "AXSecureTextField", subrole: ""))
        #expect(!AXSearch.isSecure(role: "AXTextField", subrole: ""))
    }

    @Test func aWalkThatStopsAtItsCapIsUnfinished() {
        func walk(_ count: Int, maxNodes: Int) -> (visited: Int, unfinished: Bool) {
            var w = BoundedWalk([1], maxNodes: maxNodes)
            var visited = 0
            while let n = w.next() {
                visited += 1
                if n < count { w.stack.append(n + 1) }
            }
            return (visited, w.unfinished)
        }
        #expect(walk(10, maxNodes: 10) == (10, false))
        #expect(walk(11, maxNodes: 10) == (10, true))
    }

    @Test func aReadWithoutAnAnswerIsIncomplete() {
        for (err, incomplete) in [(AXError.cannotComplete, true), (.apiDisabled, true), (.noValue, false),
                                  (.attributeUnsupported, false), (.invalidUIElement, false)] {
            let reads = AXNode.Reads()
            reads.note(err)
            #expect(reads.incomplete == incomplete)
        }
    }

    @Test func anUnchangedTableOfNewElementsResolvesToTheNewOnes() {
        // A page that draws the same list again: the brain gets "unchanged", and a press must reach the new element.
        let s = ClientSession(config: SessionConfig())
        func entries(_ x: Int) -> [ElementEntry<ElementTarget>] {
            let info = AXElementInfo(role: "AXButton", title: "Open", x: 1, y: 2, w: 3, h: 4, n: 1)
            let snap = ElementSnapshot(role: "AXButton", name: "Open", frame: [1, 2, 3, 4], enabled: true, pid: 42)
            return [ElementEntry(info: info, actionable: true, snapshot: snap, ref: .text(TextTarget(x: x, y: 0, w: 1, h: 1)))]
        }
        let first = s.tableMessage(seq: 1, size: [100, 100], entries: entries(1), truncated: false)
        let again = s.tableMessage(seq: 2, size: [100, 100], entries: entries(2), truncated: false)
        #expect(again.unchanged == true && again.table == first.table)
        guard case .text(let t)? = s.tables.lookup(table: first.table, n: 1)?.ref else {
            Issue.record("no entry")
            return
        }
        #expect(t.x == 2)
    }

    @Test func aTableThatIsNowCutIsNotSentAsUnchanged() {
        let s = ClientSession(config: SessionConfig())
        func send(_ seq: UInt32, _ truncated: Bool) -> AXElements {
            s.tableMessage(seq: seq, size: [100, 100], entries: [], truncated: truncated)
        }
        #expect(send(1, false).unchanged == nil)
        #expect(send(2, false).unchanged == true)
        let cut = send(3, true)
        #expect(cut.truncated == true && cut.unchanged == nil && cut.elements != nil)
        #expect(send(4, true).unchanged == true)
        let whole = send(5, false)
        #expect(whole.truncated == nil && whole.unchanged == nil)
    }
}
