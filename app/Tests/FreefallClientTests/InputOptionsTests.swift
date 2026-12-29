import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #68 through the executor: one key at a time in Background and
/// Drive, the pointer through the way in Drive only. Recording posters:
/// nothing reaches this Mac's screen.
@Suite struct InputOptionsTests {
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    /// Stops the run once `after` events went out, like a Stop or the person's input would.
    final class StoppingPoster: EventPoster {
        var log: [(OSEvent, PostTarget)] = []
        var after: Int
        init(after: Int) { self.after = after }
        var stopped: Bool { log.filter { $0.0.kind != .sleep }.count >= after }
        func post(_ e: OSEvent, to target: PostTarget) throws { log.append((e, target)) }
    }

    func background(_ poster: EventPoster, options: InputOptions) -> Executor {
        let e = Executor(mode: .background, targetApp: "FixtureApp", poster: poster)
        e.appPID = { _ in 4343 }
        e.typesIntoSecureField = { false }
        e.readFocusedValue = { nil }
        e.axTypeSettleTimeout = 0
        e.inputOptions = options
        return e
    }

    func drive(_ poster: EventPoster, options: InputOptions) -> Executor {
        let e = Executor(mode: .drive, poster: poster)
        e.frontmostPID = { 4343 }
        // Drive types only into a verified text field.
        e.readFocus = { _ in .element(FocusedInput(role: "AXTextField", editable: true, name: "Search")) }
        e.typesIntoSecureField = { false }
        e.readFocusedValue = { nil }
        e.axTypeSettleTimeout = 0
        e.pointerLocation = { (0.5, 0.5) }  // frame pixel 0
        e.inputOptions = options
        return e
    }

    @Test func defaultsAreOffEverywhere() {
        #expect(SessionConfig().inputOptions == InputOptions())
        var config = SessionConfig()
        config.inputTap = false
        #expect(ClientSession(config: config).executor.inputOptions == InputOptions())
        let e = Executor(mode: .drive, poster: RecordingPoster())
        #expect(!e.planOptions.typePerKey && !e.planOptions.pointerPath && !e.planOptions.humanLike)
    }

    @Test func humanLikeAppliesInDriveOnly() {
        for mode in InputMode.allCases {
            let e = Executor(mode: mode, poster: RecordingPoster())
            e.inputOptions = InputOptions(humanLike: true)
            #expect(e.planOptions.humanLike == (mode == .drive), "\(mode)")
        }
    }

    @Test func backgroundTypesOneKeyAtATimeToTheTargetOnly() {
        let poster = RecordingPoster()
        let e = background(poster, options: InputOptions(typePerKey: true))
        let out = e.execute(.type(text: "Jev"), mapping: nil)
        #expect(out.ok && out.via == "pid-events" && out.observed["typing"] == "per_key")
        #expect(poster.log.allSatisfy { $0.1 == .process(4343) })
        #expect(poster.log.filter { $0.0.kind == .unicode }.compactMap(\.0.text) == ["J", "e", "v"])
        #expect(poster.log.filter { $0.0.kind == .sleep }.map(\.0.ms) == [30, 30])

        // Off: one chunk, and the result says nothing about typing.
        let before = RecordingPoster()
        let off = background(before, options: InputOptions())
        off.preferAX = false
        let plain = off.execute(.type(text: "Jev"), mapping: nil)
        #expect(plain.ok && plain.observed["typing"] == nil)
        #expect(before.log.filter { $0.0.kind == .unicode }.compactMap(\.0.text) == ["Jev"])
    }

    @Test func perKeySkipsTheWholeTextInsert() {
        let e = background(RecordingPoster(), options: InputOptions(typePerKey: true))
        var writes = 0
        let field = Executor.AXTextField(readValue: { "" }, isSettable: { _ in true }, set: { _, _ in writes += 1; return true })
        #expect(e.axType("Jev", field: field, planned: []) == nil && writes == 0)
        // Korean keeps the insert, like Japanese and Chinese.
        _ = e.axType("서울", field: field, planned: [])
        #expect(writes > 0)
    }

    @Test func inputMethodTextIsTypedTheUsualWayAndSaysSo() {
        let poster = RecordingPoster()
        let e = background(poster, options: InputOptions(typePerKey: true))
        e.preferAX = false
        let out = e.execute(.type(text: "東京"), mapping: nil)
        #expect(out.ok && out.observed["typing"] == "input_method")
        #expect(poster.log.filter { $0.0.kind == .unicode }.compactMap(\.0.text) == ["東京"])
    }

    @Test func passwordFieldsAreRefusedAsBefore() {
        for mode in [InputMode.background, .drive] {
            let poster = RecordingPoster()
            let e = mode == .drive ? drive(poster, options: InputOptions(typePerKey: true))
                : background(poster, options: InputOptions(typePerKey: true))
            e.typesIntoSecureField = { true }
            let out = e.execute(.type(text: "hunter2"), mapping: nil)
            #expect(!out.ok && out.error == "secure_field" && poster.log.isEmpty)
        }
    }

    @Test func textWhileCmdIsHeldIsStillRefused() {
        let poster = RecordingPoster()
        let e = drive(poster, options: InputOptions(typePerKey: true))
        #expect(e.execute(.hold(key: "cmd"), mapping: nil).ok)
        let out = e.execute(.type(text: "q"), mapping: nil)
        #expect(!out.ok && out.error == Executor.modifiedTypeRefused)
        #expect(!poster.log.contains { $0.0.kind == .unicode })
        _ = e.releaseAll()
    }

    @Test func readbackIsStillChecked() {
        for (value, want) in [("Jev", "match"), ("Je", "mismatch")] {
            let e = drive(RecordingPoster(), options: InputOptions(typePerKey: true))
            e.readFocusedValue = { value }
            let out = e.execute(.type(text: "Jev"), mapping: nil)
            #expect(out.ok && out.via == "hid-events" && out.observed["typing"] == "per_key")
            #expect(out.observed["typed_match"] == want)
        }
    }

    @Test func privateDriveSendsEachKeyToTheSharedAppWhileItStaysInFront() {
        var checks = 0
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, targetApp: "FixtureApp", poster: poster)
        e.frontmostPID = { checks += 1; return checks <= 3 ? 42 : 999 }
        e.frontmostWait = 0
        e.readFocus = { _ in .element(FocusedInput(role: "AXTextField", editable: true, name: "Search")) }
        e.boundTarget = { ProcessIdentity(pid: 42, startSec: 1, startUsec: 0) }
        e.targetAlive = { _ in true }
        e.bringForward = { _ in }
        e.typesIntoSecureField = { false }
        e.readFocusedValue = { nil }
        e.inputOptions = InputOptions(typePerKey: true)
        let out = e.execute(.type(text: "abcdef"), mapping: nil)
        #expect(!out.ok && out.error == Executor.targetChanged)
        #expect(poster.log.filter { $0.0.kind != .sleep }.allSatisfy { $0.1 == .process(42) })
        #expect(poster.log.filter { $0.0.kind == .unicode }.count == 2)  // the first check brought it forward
    }

    @Test func aStopEndsTypingAtOnceAndReleasesHeldKeys() {
        let poster = StoppingPoster(after: 3)  // shift down, then two letters
        let e = drive(poster, options: InputOptions(typePerKey: true))
        e.isCancelled = { poster.stopped }
        #expect(e.execute(.hold(key: "shift"), mapping: nil).ok)
        let out = e.execute(.type(text: "abcdefgh"), mapping: nil)
        #expect(!out.ok && out.error == "stopped")
        #expect(poster.log.filter { $0.0.kind == .unicode }.count == 2)
        #expect(e.held.isEmpty)
        #expect(poster.log.last?.0.kind == .keyUp && poster.log.last?.0.key == "shift")
    }

    @Test func driveMovesThePointerThroughTheWay() {
        let poster = RecordingPoster()
        let e = drive(poster, options: InputOptions(pointerPath: true))
        let out = e.execute(.click(x: 100, y: 0, button: .left, count: 1), mapping: m)
        #expect(out.ok && out.via == "hid-events")
        let kinds = poster.log.map(\.0.kind).filter { $0 != .sleep }
        #expect(kinds == [.mouseMove, .mouseMove, .mouseMove, .mouseMove, .mouseMove, .mouseDown, .mouseUp])
        #expect(poster.log.allSatisfy { $0.1 == .system })
    }

    @Test func aStopEndsTheMoveBeforeThePress() {
        let poster = StoppingPoster(after: 2)
        let e = drive(poster, options: InputOptions(pointerPath: true))
        e.isCancelled = { poster.stopped }
        let out = e.execute(.click(x: 400, y: 0, button: .left, count: 1), mapping: m)
        #expect(!out.ok && out.error == "stopped")
        #expect(!poster.log.contains { $0.0.kind == .mouseDown })
        #expect(poster.log.filter { $0.0.kind == .mouseMove }.count == 2)
    }

    @Test func aStopDuringAHeldDragLetsTheButtonGo() {
        let poster = StoppingPoster(after: 3)  // the press, then two steps
        let e = drive(poster, options: InputOptions(pointerPath: true))
        e.isCancelled = { poster.stopped }
        #expect(e.execute(.holdMouse(button: .left), mapping: m).ok)
        let out = e.execute(.move(x: 400, y: 0), mapping: m)
        #expect(!out.ok && out.error == "stopped")
        #expect(e.held.isEmpty)
        #expect(poster.log.last?.0.kind == .mouseUp)
    }

    @Test func backgroundNeverMovesThePointer() {
        let poster = RecordingPoster()
        let e = background(poster, options: InputOptions(typePerKey: true, pointerPath: true))
        e.preferAX = false
        e.pointerLocation = { Issue.record("Background does not read the pointer for a way"); return (0, 0) }
        let out = e.execute(.click(x: 400, y: 0, button: .left, count: 1), mapping: m)
        #expect(out.ok && out.via == "pid-events")
        #expect(poster.log.map(\.0.kind) == [.mouseMove, .mouseDown, .mouseUp])
    }

    @Test func dryRunPlansAsBefore() {
        let e = Executor(mode: .dryRun)
        e.inputOptions = InputOptions(typePerKey: true, pointerPath: true)
        e.pointerLocation = { (0, 0) }
        #expect(e.execute(.type(text: "Jev"), mapping: nil).planned.map(\.describe) == ["unicode(\"Jev\")"])
        #expect(e.execute(.click(x: 400, y: 0, button: .left, count: 1), mapping: m).planned.count == 3)
    }
}
