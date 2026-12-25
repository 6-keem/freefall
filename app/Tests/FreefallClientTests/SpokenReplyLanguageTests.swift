import AVFoundation
import Testing
@testable import FreefallClient

/// Korean, Japanese and English replies with the Default voice, short ones and
/// ones that mix scripts: each is read by a voice that can read it.
@Suite struct SpokenReplyLanguageTests {
    @Test(arguments: [
        "네.", "완료", "Mail을 열었어요.", "Safari를 열고 GitHub Pull Requests 페이지로 이동했어요.",
        "Google Chrome OK 네", "Opened Naver Map and searched for 서울역.",
    ])
    func koreanIsReadByAKoreanVoice(_ line: String) {
        #expect(SystemSpeech.language(for: line, system: "en-US") == "ko")
        #expect(SystemSpeech.language(for: line, system: "ja-JP") == "ko")
        #expect(SystemSpeech.language(for: line, system: "ko-KR") == nil)
    }

    @Test(arguments: ["はい。", "完了しました。", "SafariでGoogle Mapsを開きました。", "Slack にログイン"])
    func japaneseIsReadByAJapaneseVoice(_ line: String) {
        #expect(SystemSpeech.language(for: line, system: "en-US") == "ja")
        #expect(SystemSpeech.language(for: line, system: "ko-KR") == "ja")
        #expect(SystemSpeech.language(for: line, system: "ja-JP") == nil)
    }

    @Test(arguments: ["完了", "保存完了"])
    func kanjiAloneKeepsAJapaneseSystemVoice(_ line: String) {
        #expect(SystemSpeech.language(for: line, system: "ja-JP") == nil)
    }

    @Test func englishIsReadByAnEnglishVoice() {
        for system in ["ko-KR", "ja-JP"] {
            #expect(SystemSpeech.language(for: "I opened Mail and wrote a draft to Sam.", system: system) == "en")
        }
        // Too short to tell: the Korean and Japanese voices read Latin letters too.
        for line in ["OK", "Done.", "Sent.", "123"] {
            for system in ["en-US", "ko-KR", "ja-JP"] {
                #expect(SystemSpeech.language(for: line, system: system) == nil)
            }
        }
    }

    @Test(.enabled(if: SystemSpeech.installedVoice(language: "ko") != nil && SystemSpeech.installedVoice(language: "ja") != nil))
    func theVoiceSpeaksTheReplysLanguage() {
        #expect(SystemSpeech.voice(for: "Mail을 열었어요.", system: "en-US")?.language == "ko-KR")
        #expect(SystemSpeech.voice(for: "Mailを開きました。", system: "ko-KR")?.language == "ja-JP")
    }
}
