import Foundation
import Testing
@testable import FreefallCore

/// Issue #35: a filled personal field is compared on this Mac, and only
/// "match", "mismatch", "empty" or "unverified" comes out. All values are made up.
@Suite struct FieldCheckTests {
    func same(_ kind: FieldKind, _ a: String, _ b: String) -> Bool {
        guard let x = FieldValue.normalize(kind, a), let y = FieldValue.normalize(kind, b) else { return false }
        return x == y
    }

    @Test(arguments: [
        (FieldKind.phone, "090-1111-2222", "０９０ー１１１１ー２２２２"), (.phone, "010-1111-2222", "+82 10 1111 2222"),
        (.phone, "09011112222", "+81 (0)90-1111-2222"), (.phone, "(212) 555-0142", "+1 212.555.0142"),
        (.postal, "〒100-0001", "１００ー０００１"), (.postal, "04524", "０４５２４"),
        (.email, "Hana@Example.com", " ｈａｎａ@example.com"),
        (.name, "佐藤 花子", "佐藤　花子"), (.name, "김하나", "김하나".decomposedStringWithCanonicalMapping), (.name, "Ann-Marie Lee", "ANN MARIE LEE"),
        (.kana, "サトウ ハナコ", "ｻﾄｳ ﾊﾅｺ"), (.kana, "さとう はなこ", "サトウ　ハナコ"),
        (.address, "東京都千代田区千代田1丁目2番3号 101号室", "東京都 千代田区 千代田１－２－３　101号室"),
        (.address, "서울특별시 중구 세종대로 110, 3층", "서울특별시 중구 세종대로 110 3층"),
        (.birth, "1990-01-31", "1990年1月31日"), (.birth, "1990.1.31", "19900131"), (.birth, "1990년 1월 31일", "31/01/1990"),
        (.birth, "1990-01-31", "Jan 31, 1990"), (.birth, "1990-01-31", "1990年(平成2年) 1月 31日"),
    ])
    func theSameValueWrittenDifferentlyIsTheSame(_ kind: FieldKind, _ a: String, _ b: String) {
        #expect(same(kind, a, b), "\(FieldValue.normalize(kind, a) ?? "nil") / \(FieldValue.normalize(kind, b) ?? "nil")")
    }

    @Test(arguments: [
        (FieldKind.address, "千代田1-23", "千代田12-3"), (.kana, "オーノ ハナ", "オノ ハナ"), (.email, "a-b@example.com", "ab@example.com"),
        (.phone, "+82 10 1111 2222", "010 1111 2223"), (.birth, "1990-01-11", "1990-11-01"),
    ])
    func differentValuesStayDifferent(_ kind: FieldKind, _ a: String, _ b: String) { #expect(!same(kind, a, b)) }

    @Test(arguments: [
        (FieldKind.birth, "03/04/1990"), (.birth, "90-01-31"), (.birth, "平成2年1月31日"), (.birth, "1990-02-31"), (.birth, "1990"),
        (.phone, "090"), (.phone, "1111-2222"), (.phone, "090-1111-2222 (home)"), (.postal, "100"), (.email, "hana"), (.name, "李"),
    ])
    func whatIsNotAWholeValueIsNotCompared(_ kind: FieldKind, _ value: String) { #expect(FieldValue.normalize(kind, value) == nil) }

    // MARK: forms

    /// A checker with answers in a file of its own.
    func checker(_ values: [(FieldKind, String, String)] = [
        (.name, "佐藤", "花子"), (.kana, "サトウ", "ハナコ"), (.phone, "090-1111-2222", ""), (.email, "hana@example.com", ""),
        (.postal, "100-0001", ""), (.address, "東京都千代田区千代田1-2-3", ""), (.birth, "1990-01-31", ""),
    ]) throws -> FieldChecker {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("answers-\(UUID().uuidString)/a.json")
        var a = FieldAnswers(rounds: 10)
        for (kind, value, given) in values {
            let ok = a.set(kind, value, given: given)
            #expect(ok)
        }
        try a.save(url)
        return FieldChecker(url: url)
    }

    /// Boxes side by side on one row, or each on its own.
    func box(_ name: String, _ value: String?, row: Int = 0, before: String = "", popup: Bool = false, typed: Bool = false) -> FieldBox {
        FieldBox(names: name.isEmpty ? [] : [name], labelled: !name.isEmpty, popup: popup, before: before,
                 frame: CGRect(x: 0, y: row * 40, width: 80, height: 20), value: value, typed: typed)
    }

    @Test func aJapaneseFormInParts() throws {
        let got = try checker().check([
            box("姓", "佐藤"), box("名", "花子"), box("セイ", "ｻﾄｳ"), box("メイ", "ﾊﾅｺ"),
            box("生年月日 年", "1990年", row: 1, popup: true), box("", "1月", row: 1, before: "年", popup: true), box("", "31日", row: 1, before: "月", popup: true),
            box("", "100", row: 2, before: "日 郵便番号 必須"), box("", "0001", row: 2, before: "-"),
            box("都道府県", "東京都", row: 3, popup: true), box("市区町村", "千代田区", row: 4), box("番地", "千代田１丁目２番３号", row: 5), box("建物名", "", row: 6),
            box("電話番号", "090", row: 7), box("", "1111", row: 7, before: "-"), box("", "2222", row: 7, before: "-"),
            box("メールアドレス", "hana@example.com", row: 8), box("メールアドレス（確認用）", "hana@example.com", row: 9),
        ], complete: true)
        #expect(got == Dictionary(uniqueKeysWithValues: FieldKind.allCases.map { ($0, FieldResult.match) }))
    }

    @Test func aKoreanForm() throws {
        let c = try checker([(.name, "김", "하나"), (.phone, "010-1111-2222", ""), (.email, "hana@example.com", ""), (.birth, "1990-01-31", "")])
        #expect(c.check([box("성", "김"), box("이름", "하나"), box("휴대폰 번호", "010-1111-2222"), box("비상 연락처", "010-3333-4444"),
                         box("이메일 주소", "hana"), box("", "example.com", before: "@", popup: true), box("생년월일", "1990.01.31")], complete: true)
            == [.name: .match, .phone: .match, .email: .match, .birth: .match])
        #expect(c.check([box("성명", "김하나"), box("전화번호", "010-1111-2229"), box("생년월일", "")], complete: true)
            == [.name: .match, .phone: .mismatch, .birth: .empty])
    }

    @Test func anEnglishFormInEitherNameOrder() throws {
        let c = try checker([(.name, "Lee", "Ann"), (.phone, "212-555-0142", "")])
        #expect(c.check([box("First name", "Ann"), box("Last name", "Lee"), box("Phone number", "+1 (212) 555-0142")], complete: true)
            == [.name: .match, .phone: .match])
        #expect(c.check([box("firstName", "Lee"), box("lastName", "Ann")], complete: true) == [.name: .mismatch])  // swapped
        #expect(c.check([box("Full name", "Ann Lee")], complete: true) == [.name: .match])
        #expect(c.check([box("Company name", "Ann Lee"), box("User name", "ann"), box("Search", "Ann")], complete: true) == [:])
    }

    @Test func whatIsNotCertainIsUnverified() throws {
        let c = try checker()
        func one(_ boxes: FieldBox..., complete: Bool = true) -> FieldResult? { c.check(boxes, complete: complete)[.phone] }
        #expect(one(box("電話番号", "090-1111-2222"), complete: false) == .unverified)
        #expect(one(box("電話番号", nil)) == .unverified)  // could not be read
        #expect(one(box("電話番号", "090"), box("", "1111", before: "-")) == .unverified)  // a part
        #expect(one(box("電話番号", "090"), box("", "", before: "-"), box("", "2222", before: "-")) == .unverified)
        #expect(one(box("電話番号", "090-1111-2222", typed: true)) == .unverified)
        #expect(one(box("電話番号", "090-1111-2222", before: "緊急連絡先")) == .unverified)
        #expect(one(box("電話番号", "090-1111-2222"), box("携帯電話", "080-3333-4444", row: 1)) == .unverified)  // which is meant?
        #expect(one(box("電話番号", "")) == .empty)
        #expect(FieldAnswers.load(c.url)?.misses(.phone) == 1)  // only the 080 number was compared
        // No answer, no usable file.
        #expect(try checker([(.name, "佐藤", "花子")]).check([box("電話番号", "090-1111-2222")], complete: true) == [.phone: .unverified])
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: c.url.path)
        #expect(one(box("電話番号", "090-1111-2222")) == .unverified)
    }

    // MARK: no way to search for a value

    @Test func aFewWrongValuesEndTheComparison() throws {
        let c = try checker()
        for i in 0..<FieldAnswers.maxMisses {
            for _ in 0..<(i + 1 < FieldAnswers.maxMisses ? 3 : 1) {  // reading the same value again costs nothing
                #expect(c.check([box("電話番号", "090-0000-000\(i)")], complete: true) == [.phone: .mismatch])
            }
        }
        #expect(c.check([box("電話番号", "090-1111-2222")], complete: true) == [.phone: .unverified])  // even the right one
        #expect(FieldChecker(url: c.url).check([box("電話番号", "090-1111-2222")], complete: true) == [.phone: .unverified])  // after a restart
        #expect(c.check([box("メール", "hana@example.com")], complete: true) == [.email: .match])  // the others go on
        var a = try #require(FieldAnswers.load(c.url))
        let again = a.set(.phone, "090-1111-2222")  // the user registers it again
        #expect(again)
        try a.save(c.url)
        #expect(c.check([box("電話番号", "090-1111-2222")], complete: true) == [.phone: .match])
    }

    @Test func manyGuessesOnOnePageAreCountedToo() throws {
        let c = try checker()
        let page = (0..<40).map { box("電話番号", "090-1111-22\($0 + 10)", row: $0) }
        #expect(c.check(page, complete: true) == [.phone: .unverified])
        #expect(FieldAnswers.load(c.url)?.misses(.phone) == FieldAnswers.maxMisses)
    }

    @Test func aWrongValueThatCannotBeCountedIsNotTold() throws {
        let c = try checker()
        let dir = c.url.deletingLastPathComponent().path
        try FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: dir)
        defer { try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir) }
        #expect(c.check([box("電話番号", "090-0000-0000")], complete: true) == [.phone: .unverified])
    }

    // MARK: what is kept and sent

    @Test func theFileHoldsNoValueAndIsOwnerOnly() throws {
        let c = try checker()
        let text = try String(contentsOf: c.url, encoding: .utf8)
        for value in ["佐藤", "花子", "サトウ", "1111", "2222", "hana", "1000001", "千代田", "1990", "0131"] { #expect(!text.contains(value)) }
        let mode = try FileManager.default.attributesOfItem(atPath: c.url.path)[.posixPermissions] as? Int
        #expect(mode == 0o600)
        #expect(try checker().check([box("電話番号", "090-1111-2222")], complete: true) == [.phone: .match])
        // The same value twice has two hashes.
        let other = try checker()
        #expect(FieldAnswers.load(c.url)?.answers["phone"]?.hash != FieldAnswers.load(other.url)?.answers["phone"]?.hash)
        #expect(FieldAnswers.rounds >= 200_000 && FieldAnswers().rounds == FieldAnswers.rounds)
    }

    @Test func onlyKindsAndResultsAreSent() throws {
        let found = try checker().check([box("氏名", "佐藤花子"), box("電話番号", "080-3333-4444")], complete: true)
        let wire = try JSONSerialization.jsonObject(with: JSONEncoder().encode(AXResult(queryID: "ax_1", fields: found))) as? NSDictionary
        #expect(wire == ["query_id": "ax_1", "elements": [Any](), "fields": ["name": "match", "phone": "mismatch"]])
    }
}
