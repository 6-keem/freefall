import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #29: the brain ignores a focus report within 1.2 s of a line that
/// moved focus, so the same focus is reported once more after that.
@Suite struct SettledFocusTests {
    let app = ProcessIdentity(pid: 42, startSec: 1, startUsec: 0)

    @Test func anUnchangedFocusIsReportedOnceMoreAfterEachCommand() {
        var s = SettledFocus()
        func take() -> Bool { s.take(app: app) }
        s.read(began: 5, app: app)
        #expect(!take())  // no command ran
        for start in [10.0, 20.0] {
            s.ran(at: start)
            s.read(began: start + 1.1, app: app)  // too early, however late it ends
            #expect(!take())
            s.read(began: start + 1.3, app: app)
            #expect(take())
            s.read(began: start + 2, app: app)
            #expect(!take())
        }
    }

    @Test func onlyARealReadOfTheSameAppCounts() {
        var s = SettledFocus()
        func take(_ current: ProcessIdentity?) -> Bool { s.take(app: current) }
        s.ran(at: 1)
        s.read(began: 3, app: nil)  // nothing focused, or it could not be read
        #expect(!take(app))
        s.read(began: 4, app: app)
        #expect(!take(ProcessIdentity(pid: 42, startSec: 2, startUsec: 0)))  // the pid is another process now
        s.read(began: 5, app: app)
        #expect(!take(nil))
        s.read(began: 6, app: app)
        s.ran(at: 6.1)  // a command ran after the read
        #expect(!take(app))
        s.read(began: 6.2, app: app)  // began before this command settled
        #expect(!take(app))
        s.read(began: 7.4, app: app)
        #expect(take(app))
    }
}
