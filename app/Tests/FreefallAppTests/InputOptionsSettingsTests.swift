import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallCore

/// Issue #68: both input options are off until turned on, are kept, and the
/// settings carry the notice.
@MainActor
@Test func inputOptionsAreOffByDefaultAndPersist() {
    let suite = "ai.freefall.app.input-options-tests"
    guard let store = UserDefaults(suiteName: suite) else { return }
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    #expect(state.inputOptions == InputOptions())
    state.typePerKey = true
    state.keyIntervalMs = 50
    state.pointerPath = true
    state.pointerStepMs = 20
    state.humanLike = true
    state.humanKeyIntervalMs = 120
    let again = AppState(store: store)
    #expect(again.inputOptions == InputOptions(typePerKey: true, keyIntervalMs: 50, pointerPath: true, pointerStepMs: 20,
                                               humanLike: true, humanKeyIntervalMs: 120))
    for words in ["slower", "input methods", "tell automated input apart", "allows automated use", "your responsibility"] {
        #expect(SettingsView.inputNotice.contains(words), "\(words)")
    }
}
