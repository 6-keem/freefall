import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Issue #96: the client refuses to type into a field that is not visibly shown.
@Suite struct FieldNotShownTests {
    @Test func typingIntoAHiddenFocusedFieldIsRefused() {
        for mode in [InputMode.background, .drive] {
            let poster = RecordingPoster()
            let e = Executor(mode: mode, targetApp: nil, poster: poster)
            e.preferAX = false  // never AX-type into a real app here
            e.typesIntoSecureField = { false }
            e.typesIntoHiddenField = { "the field is too small to be seen" }
            for confirmed in [false, true] {  // a yes for a password field does not make a field visible
                let out = e.execute(.type(text: "Sam Sample"), mapping: nil, confirmed: confirmed)
                #expect(!out.ok && out.error == "field_not_shown")
                #expect(out.observed["detail"] == "the field is too small to be seen")
            }
            #expect(poster.log.isEmpty && e.postedCount == 0)
            e.typesIntoHiddenField = { nil }
            #expect(e.execute(.type(text: "Sam Sample"), mapping: nil).error != "field_not_shown")
        }
        let dry = Executor(mode: .dryRun, targetApp: nil, poster: RecordingPoster())
        dry.typesIntoHiddenField = { Issue.record("no AX read in dry-run"); return "x" }
        #expect(dry.execute(.type(text: "x"), mapping: nil).ok)
    }

    @Test func otherKeysAreNotChecked() {
        let e = Executor(mode: .background, targetApp: nil, poster: RecordingPoster())
        e.typesIntoSecureField = { false }
        e.typesIntoHiddenField = { Issue.record("only typing is checked"); return "x" }
        _ = e.execute(.press(keys: ["tab"]), mapping: nil)
    }
}
