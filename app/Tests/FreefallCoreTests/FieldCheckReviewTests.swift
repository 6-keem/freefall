import Foundation
import Testing
@testable import FreefallCore

/// Issue #35, from the review: what read as "match" and must not. Made-up values.
@Suite struct FieldCheckReviewTests {
    func checker(_ name: (String, String) = ("佐藤", "花子")) throws -> FieldChecker {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("answers-\(UUID().uuidString)/a.json")
        var a = FieldAnswers(rounds: 10)
        for (kind, value, given) in [(FieldKind.name, name.0, name.1), (.kana, "サトウ", "ハナコ"), (.phone, phone, ""), (.email, "hana@example.com", ""),
                                     (.postal, "100-0001", ""), (.address, "東京都千代田区千代田1-2-3", ""), (.birth, "1990-11-01", "")] {
            let ok = a.set(kind, value, given: given)
            #expect(ok)
        }
        try a.save(url)
        return FieldChecker(url: url)
    }

    let phone = "090-1111-2222"

    func box(_ name: String, _ value: String, row: Int = 0, _ texts: [FieldBox.Text] = [], popup: Bool = false, visible: Bool = true) -> FieldBox {
        FieldBox(names: name.isEmpty ? [] : [name], labelled: !name.isEmpty, popup: popup, texts: texts,
                 frame: CGRect(x: 0, y: row * 40, width: 80, height: 20), value: value, visible: visible)
    }

    func text(_ s: String, _ level: Int? = nil) -> FieldBox.Text { .init(s, level: level) }

    // MARK: values

    @Test func aNumberOfAnotherCountryIsNotTheOneWithoutACode() {
        for v in ["+82 90-1111-2222", "+1 090-1111-2222", "+81 10-1111-2222", "+81 3-1111-2222"] { #expect(FieldValue.normalize(.phone, v) == nil) }
        #expect(FieldValue.normalize(.phone, "+81 (0)90-1111-2222") == "09011112222")
        #expect(FieldValue.normalize(.phone, "+82 10 1111 2222") == "01011112222")
        #expect(FieldValue.normalize(.phone, "+1 212 555 0142") == "2125550142")
    }

    @Test func charactersNobodySeesAndSpacesInAnAddressAreNotIgnored() {
        for v in ["ha na@example.com", "hana@exam\u{200B}ple.com", "hana@\nexample.com"] { #expect(FieldValue.normalize(.email, v) == nil) }
        #expect(FieldValue.normalize(.phone, "\u{202D}090-1111-2222\u{202C}") == nil)
        #expect(FieldValue.normalize(.email, " hana@example.com ") != nil)
    }

    // MARK: boxes

    @Test func aValueDividedInTheWrongPlaceIsNoMatch() throws {
        let c = try checker()
        func of(_ kind: FieldKind, _ boxes: FieldBox...) -> FieldResult? { c.check(boxes, complete: true)[kind] }
        #expect(of(.name, box("姓", "佐"), box("名", "藤花子")) == .mismatch)
        #expect(of(.kana, box("セイ", "サトウハ"), box("メイ", "ナコ")) == .mismatch)
        #expect(of(.name, box("姓", "佐藤"), box("名", "花子")) == .match)
        #expect(of(.postal, box("郵便番号", "1000"), box("", "001", [text("-")])) == .unverified)
        #expect(of(.phone, box("電話番号", "0901"), box("", "1112", [text("-")]), box("", "222", [text("-")])) == .unverified)
        #expect(of(.birth, box("生年月日 年", "1990"), box("生年月日 日", "11"), box("生年月日 月", "1")) == .unverified)
        #expect(of(.birth, box("生年月日 年", "1990"), box("生年月日 月", "11"), box("生年月日 日", "1")) == .match)
    }

    @Test func whatStandsBesideAWholeValueIsNotIgnored() throws {
        let c = try checker()
        func of(_ kind: FieldKind, _ boxes: FieldBox...) -> FieldResult? { c.check(boxes, complete: true)[kind] }
        #expect(of(.postal, box("郵便番号", "1000001"), box("", "9999", [text("-")])) == .unverified)
        #expect(of(.phone, box("電話番号", phone), box("", "3333", [text("-")])) != .match)
        #expect(of(.name, box("", "佐藤花子", [text("氏名")]), box("", "太郎")) == .unverified)
        #expect(of(.address, box("住所", "東京都千代田区千代田1-2-3"), box("部屋番号", "999", row: 1)) != .match)
        // A domain typed, and another one chosen beside it.
        #expect(of(.email, box("이메일", "hana"), box("", "example.com", [text("@")]), box("", "example.org", popup: true)) == .unverified)
        #expect(of(.email, box("이메일", "hana"), box("", "example.com", [text("@")]), box("", "직접입력", popup: true)) == .match)
        #expect(try checker(("Lee", "Ann")).check([box("First name", "Ann"), box("Last name", "Lee"), box("Middle name", "Zed")], complete: true)
            == [.name: .unverified])
    }

    @Test func theCountryCodeBesideAPhoneNumberCounts() throws {
        func of(_ code: FieldBox) throws -> FieldResult? { try checker().check([code, box("Phone", phone)], complete: true)[.phone] }
        #expect(try of(box("Country code", "+82", popup: true)) == .unverified && of(box("", "대한민국 (+82)", popup: true)) == .unverified)
        #expect(try of(box("国番号", "82")) == .unverified)
        #expect(try of(box("Country code", "Japan (+81)", popup: true)) == .match)
        #expect(try of(box("Company", "+82")) == .match)  // another field
    }

    @Test func theBoxToRepeatAnAddressIsNotItsSecondHalf() throws {
        #expect(try checker().check([box("メール", "hana"), box("メール（確認）", "example.com", row: 1)], complete: true) == [.email: .unverified])
    }

    @Test func aFieldNobodySeesIsNoMatch() throws {
        #expect(try checker().check([box("電話番号", phone, visible: false)], complete: true) == [.phone: .unverified])
    }

    // MARK: someone else's section

    @Test func theSectionGoesOnAfterItsFirstField() throws {
        func phoneAfter(_ first: String, _ texts: [FieldBox.Text], _ own: [FieldBox.Text]) throws -> FieldResult? {
            try checker().check([box(first, "x", texts), box("Phone", phone, row: 1, own + [text("Phone")])], complete: true)[.phone]
        }
        #expect(try phoneAfter("氏名", [text("緊急連絡先"), text("氏名")], []) == .unverified)
        #expect(try phoneAfter("会社名", [text("勤務先"), text("会社名")], []) == .unverified)
        #expect(try phoneAfter("", [text("勤務先"), text("会社名"), text("必須")], []) == .unverified)
        #expect(try phoneAfter("Name", [text("Emergency contact", 2), text("Name", 3)], [text("Phone", 2)]) == .unverified)  // a heading per question
        #expect(try phoneAfter("Name", [text("Emergency contact form", 1), text("Name")], []) == .unverified)
        #expect(try phoneAfter("Emergency contact name", [text("Emergency contact"), text("Emergency contact name")], []) == .unverified)
        // The name of one field is no section, and a section ends with the next heading.
        #expect(try phoneAfter("会社名", [text("会社名"), text("必須")], []) == .match)
        #expect(try phoneAfter("", [text("会社名"), text("必須")], []) == .match)
        #expect(try phoneAfter("氏名", [text("緊急連絡先", 2), text("氏名")], [text("ご本人の情報", 2)]) == .match)
        #expect(try phoneAfter("", [text("企業情報"), text("株式会社ミナト エントリーフォーム", 1), text("氏名")], []) == .match)
    }

    @Test(arguments: ["同行者氏名", "代理人の氏名", "Mother's phone", "Passenger phone", "자녀 이름", "本籍住所", "Office phone"])
    func anotherPersonsFieldIsLeftOut(_ label: String) { #expect(FieldForm.meaning(label) == .other) }

    // MARK: the file

    @Test func registeringDoesNotUndoCountedValues() throws {
        let c = try checker()
        var open = try #require(FieldAnswers.load(c.url))  // `Freefall answers` is waiting at its prompt
        #expect(c.check([box("電話番号", "090-0000-0000")], complete: true) == [.phone: .mismatch])
        let ok = open.set(.email, "new@example.com")
        #expect(ok && open.save(only: [.email], c.url))
        #expect(FieldAnswers.load(c.url)?.misses(.phone) == 1)
        #expect(c.check([box("メール", "new@example.com"), box("電話番号", phone, row: 1)], complete: true) == [.email: .match, .phone: .match])
    }

    @Test func twoAppsCountTogether() throws {
        let c = try checker()
        let url = c.url
        DispatchQueue.concurrentPerform(iterations: 8) { i in
            _ = FieldChecker(url: url).check([box("電話番号", "090-0000-000\(i)")], complete: true)
        }
        #expect(FieldAnswers.load(url)?.misses(.phone) == FieldAnswers.maxMisses)
    }
}
