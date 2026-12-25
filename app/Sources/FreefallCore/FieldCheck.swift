import CommonCrypto
import Foundation
import Security

/// Issue #35: whether a filled personal field holds what the user registered,
/// decided on this Mac. Personal fields are masked from every model; this
/// says only "match", "mismatch", "empty" or "unverified" per kind of field.
/// The values and the hashes never leave this process: not to the brain, a
/// model, a log or a receipt. A result allows nothing: the safety gate and
/// the confirmations do not read it.
///
/// A model must not be able to find a value by trying ("is it 1990-01-02?"):
/// - a field Freefall itself typed into is "unverified" (`TypedFields`);
/// - each kind has `FieldAnswers.maxMisses` wrong values in all, kept in the
///   answers file, then it is "unverified" until the user registers again;
/// - only whole values count: a field in several boxes gives one result, and
///   a part of a value (three digits of a phone number) none.
public enum FieldKind: String, CaseIterable, Codable, Sendable {
    case name, kana, phone, email, postal, address, birth
}

public enum FieldResult: String, Codable, Sendable {
    case match, mismatch, empty, unverified
}

// MARK: - The same value written differently

public enum FieldValue {
    /// `value` in the one form the kind is compared in, or nil when it is not
    /// a whole value of that kind for certain (part of a phone number, a date
    /// that could be read two ways): then nothing is compared.
    public static func normalize(_ kind: FieldKind, _ value: String) -> String? {
        // An invisible character is part of what the form would send.
        guard !value.unicodeScalars.contains(where: { $0.properties.generalCategory == .format }) else { return nil }
        let s = fold(value)
        switch kind {
        case .name, .kana:
            let t = s.filter { !$0.isWhitespace && !"-・·".contains($0) }
            return t.count >= 2 ? t : nil
        case .email:
            let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
            let at = t.split(separator: "@", omittingEmptySubsequences: false)
            return !t.contains(where: \.isWhitespace) && at.count == 2 && !at[0].isEmpty && at[1].contains(".") && at[1].last != "." ? t : nil
        case .phone:
            guard s.allSatisfy({ digits.contains($0) || $0.isWhitespace || "+-().".contains($0) }) else { return nil }
            let d = s.filter(digits.contains)
            guard (9...15).contains(d.count) else { return nil }
            guard s.contains("+") else { return d }
            // A national number does not say its country, so only one that
            // exists in that country alone is taken for the one with +81 or +82.
            let national = "0" + d.dropFirst(2).drop { $0 == "0" }
            if d.hasPrefix("81") { return matches(national, "0[5789]0[0-9]{8}") ? national : nil }
            if d.hasPrefix("82") { return matches(national, "01[016-9][0-9]{7,8}") ? national : nil }
            if d.hasPrefix("1") { return d.count == 11 ? String(d.dropFirst()) : nil }
            return "+" + d
        case .postal:
            let t = s.filter { !$0.isWhitespace && !"-〒".contains($0) }
            return (5...10).contains(t.count) && t.contains(where: digits.contains)
                && t.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) } ? t : nil
        case .address:
            // 1丁目2番3号 is 1-2-3, but 1-23 is never 12-3: what stands
            // between two numbers stays as one hyphen.
            var t = replace("[,、]", in: s, " ")
            t = replace(#"(?<=\d)\s*(?:丁目|番地の?|番|号)(?!\s*(?:室|棟|館))\s*-?\s*"#, in: t, "-")
            t = replace(#"(?<=\d)[\s-]+(?=\d)"#, in: t, "-")
            t = replace(#"-(?=$|[^\d-])"#, in: t, "").filter { !$0.isWhitespace }
            return t.count >= 4 ? t : nil
        case .birth:
            return date(s)
        }
    }

    /// A name in two boxes, with the place it is divided at; nil when one is empty.
    static func parts(_ kind: FieldKind, _ family: String, _ given: String) -> String? {
        guard normalize(kind, family + given) != nil else { return nil }
        let both = [family, given].map { fold($0).filter { !$0.isWhitespace && !"-・·".contains($0) } }
        return both.contains("") ? nil : both.joined(separator: "/")
    }

    static func matches(_ s: String, _ pattern: String) -> Bool {
        s.range(of: "^(?:\(pattern))$", options: .regularExpression) != nil
    }

    /// Full width, half width, composed and decomposed forms, case, hiragana
    /// and katakana, and every hyphen become one. The long vowel mark is a
    /// letter in a name (オオノ, オーノ) and a hyphen only between digits.
    static func fold(_ value: String) -> String {
        let s = value.precomposedStringWithCompatibilityMapping.lowercased()
        var out = String.UnicodeScalarView()
        for u in s.unicodeScalars where u.properties.generalCategory != .format {
            switch u.value {
            case 0..<0x20: out.append(" ")  // a line break in an address
            case 0x3041...0x3096: out.append(Unicode.Scalar(u.value + 0x60)!)
            case 0x2010...0x2015, 0x2212: out.append("-")
            default: out.append(u)
            }
        }
        return replace(#"(?<=\d)\s*ー\s*(?=\d)"#, in: String(out).trimmingCharacters(in: .whitespaces), "-")
    }

    static let digits = Set("0123456789")

    static func replace(_ pattern: String, in s: String, _ with: String) -> String {
        s.replacingOccurrences(of: pattern, with: with, options: .regularExpression)
    }

    private static let months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

    /// yyyymmdd; nil for 03/04/1990 (March or April), a two-digit year, an
    /// era year, or a day that does not exist.
    private static func date(_ folded: String) -> String? {
        let s = replace(#"\([^)]*\)"#, in: folded, " ")  // 1990年(平成2年)
        var n = s.split { !digits.contains($0) }.map(String.init)
        let words = s.split { !$0.isLetter }.map(String.init).filter { !["年", "月", "日", "년", "월", "일", "st", "nd", "rd", "th"].contains($0) }
        if n.count == 1, n[0].count == 8, words.isEmpty {
            n = [String(n[0].prefix(4)), String(n[0].dropFirst(4).prefix(2)), String(n[0].suffix(2))]
        }
        if words.count == 1, n.count == 2, let m = months.firstIndex(where: { words[0].hasPrefix($0) }) {
            guard let year = n.first(where: { $0.count == 4 }), let day = n.first(where: { $0.count <= 2 }) else { return nil }
            n = [year, String(m + 1), day]
        } else if !words.isEmpty {
            return nil
        }
        guard n.count == 3 else { return nil }
        if n[2].count == 4, n[0].count <= 2, n[1].count <= 2, let a = Int(n[0]), let b = Int(n[1]) {
            if a > 12 { n = [n[2], n[1], n[0]] } else if b > 12 || a == b { n = [n[2], n[0], n[1]] } else { return nil }
        }
        guard n[0].count == 4, n[1].count <= 2, n[2].count <= 2,
              let y = Int(n[0]), let m = Int(n[1]), let d = Int(n[2]), (1900...2100).contains(y) else { return nil }
        let day = DateComponents(calendar: Calendar(identifier: .gregorian), year: y, month: m, day: d)
        return day.isValidDate ? String(format: "%04d%02d%02d", y, m, d) : nil
    }
}

// MARK: - The registered answers

/// The answers file: a random salt and slow hashes (PBKDF2) per kind, never a
/// value, and how many wrong values were compared so far. Owner-only. A phone
/// number or a date can still be found from its hash by someone who gets the
/// file and tries them all; the slow hash only makes that costly.
public struct FieldAnswers: Codable, Equatable, Sendable {
    public struct Answer: Codable, Equatable, Sendable {
        var salt: Data
        var hash: Data
        /// A name in Latin letters, given name first, for a single box only.
        var givenFirst: Data?
        /// The name as family and given name, for two boxes.
        var parts: Data?
        var misses = 0
    }

    public static let maxMisses = 5
    static let rounds: UInt32 = 200_000
    /// Tests make theirs with fewer.
    var rounds = FieldAnswers.rounds
    var answers: [String: Answer] = [:]

    public init() {}
    init(rounds: UInt32) { self.rounds = rounds }

    public var kinds: [FieldKind] { FieldKind.allCases.filter { answers[$0.rawValue] != nil } }
    public func misses(_ kind: FieldKind) -> Int { answers[kind.rawValue]?.misses ?? 0 }

    /// Registers `value` (for a name, `given` apart). False when it is not a
    /// whole value of that kind. Starts the count of wrong values again.
    public mutating func set(_ kind: FieldKind, _ value: String, given: String = "") -> Bool {
        guard let whole = FieldValue.normalize(kind, value + given) else { return false }
        var salt = Data(count: 16)
        guard salt.withUnsafeMutableBytes({ SecRandomCopyBytes(kSecRandomDefault, 16, $0.baseAddress!) }) == errSecSuccess else { return false }
        var a = Answer(salt: salt, hash: hash(kind, whole, salt))
        if kind == .name, !given.isEmpty, whole.allSatisfy(\.isASCII), let turned = FieldValue.normalize(kind, given + value) {
            a.givenFirst = hash(kind, turned, salt)
        }
        if kind == .name || kind == .kana { a.parts = FieldValue.parts(kind, value, given).map { hash(kind, $0, salt) } }
        answers[kind.rawValue] = a
        return true
    }

    func hash(_ kind: FieldKind, _ normalized: String, _ salt: Data) -> Data {
        let text = Array((kind.rawValue + "\u{0}" + normalized).utf8).map { CChar(bitPattern: $0) }
        var out = [UInt8](repeating: 0, count: 32)
        let status = salt.withUnsafeBytes {
            CCKeyDerivationPBKDF(CCPBKDFAlgorithm(kCCPBKDF2), text, text.count, $0.bindMemory(to: UInt8.self).baseAddress, salt.count,
                                 CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256), rounds, &out, out.count)
        }
        precondition(status == kCCSuccess)
        return Data(out)
    }

    // MARK: file

    public static var url: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/freefall/field-answers.json")
    }

    /// nil when there is no file, or when it is not a plain file only the
    /// user can read and write.
    public static func load(_ url: URL = url) -> FieldAnswers? {
        var st = stat()
        guard lstat(url.path, &st) == 0, st.st_mode & S_IFMT == S_IFREG, st.st_uid == getuid(), st.st_mode & 0o077 == 0,
              let data = try? Data(contentsOf: url), let a = try? JSONDecoder().decode(FieldAnswers.self, from: data),
              a.rounds >= 1, !a.answers.isEmpty else { return nil }
        return a
    }

    /// Changes the file as it is now, one process at a time: the app counts
    /// wrong values while the user registers in a terminal. `change` says
    /// whether to save; false also when the file could not be written.
    static func update(_ url: URL, _ change: (inout FieldAnswers) -> Bool) -> Bool {
        let dir = url.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let fd = open(dir.appendingPathComponent(".field-answers.lock").path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        guard flock(fd, LOCK_EX) == 0 else { return false }
        var a = load(url) ?? FieldAnswers()
        return change(&a) && (try? a.save(url)) != nil
    }

    /// Writes these kinds only; the others keep what the file has now.
    public func save(only kinds: [FieldKind], _ url: URL = url) -> Bool {
        Self.update(url) { file in
            file.rounds = rounds
            for k in kinds { file.answers[k.rawValue] = answers[k.rawValue] }
            return true
        }
    }

    /// Counts one wrong value against the answer with this salt.
    static func miss(_ kind: FieldKind, salt: Data, _ url: URL) -> Bool {
        update(url) { file in
            guard let a = file.answers[kind.rawValue], a.salt == salt, a.misses < maxMisses else { return false }
            file.answers[kind.rawValue]?.misses += 1
            return true
        }
    }

    public func save(_ url: URL = url) throws {
        let dir = url.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let tmp = dir.appendingPathComponent(".field-answers-\(UUID().uuidString)")
        guard FileManager.default.createFile(atPath: tmp.path, contents: try JSONEncoder().encode(self), attributes: [.posixPermissions: 0o600]),
              rename(tmp.path, url.path) == 0 else {
            try? FileManager.default.removeItem(at: tmp)
            throw CocoaError(.fileWriteUnknown)
        }
    }
}

// MARK: - The fields on screen

/// One box of a form, as the client reads it. Never encoded, never logged.
public struct FieldBox {
    /// Its own names: title, description, placeholder, identifier, help.
    public var names: [String]
    /// It has a title or description, so the text before it does not name it.
    public var labelled: Bool
    public var popup: Bool
    /// The texts on the page between the box before it and this one, in order.
    public var texts: [Text]
    /// The names of the groups it sits in.
    public var groups: [String]
    public var frame: CGRect
    /// nil when it could not be read.
    public var value: String?
    public var typed: Bool
    /// It has a size and is not beside the window.
    public var visible: Bool

    public struct Text {
        public var text: String
        /// The level of a heading; nil for any other text.
        public var level: Int?
        public init(_ text: String, level: Int? = nil) { (self.text, self.level) = (text, level) }
    }

    public init(names: [String], labelled: Bool = true, popup: Bool = false, before: String = "", texts: [Text]? = nil, groups: [String] = [], frame: CGRect = .zero, value: String?, typed: Bool = false,
                visible: Bool = true) {
        self.names = names
        self.labelled = labelled
        self.popup = popup
        self.texts = texts ?? [Text(before)]
        self.groups = groups
        self.frame = frame
        self.value = value
        self.typed = typed
        self.visible = visible
    }

    var before: String { String(texts.map(\.text).joined(separator: " ").suffix(300)) }

    /// The box to type the same value into again.
    var again: Bool {
        names.contains { FieldValue.fold($0).range(of: "確認|再入力|확인|재입력|confirm|again|repeat|verify|re-?enter|re-?type", options: .regularExpression) != nil }
    }

    /// The country code it holds (+81, Japan (+81)), as a box of a phone number.
    var countryCode: FieldBox? {
        let named = names.contains { FieldValue.fold($0).range(of: "国番号|국가 ?번호|country ?code|dial", options: .regularExpression) != nil }
        guard let r = FieldValue.fold(text).range(of: named ? "[0-9]{1,4}" : #"\+ ?[0-9]{1,4}"#, options: .regularExpression) else { return nil }
        var box = self
        box.value = "+" + FieldValue.fold(text)[r].filter(FieldValue.digits.contains)
        return box
    }

    /// `texts` without the box's own label.
    var around: [Text] {
        var rest = texts, name = ""
        if labelled {
            while let last = rest.last {
                let t = FieldValue.fold(last.text)
                if name.isEmpty { name = names.map(FieldValue.fold).filter { $0.contains(t) }.max { $0.count < $1.count } ?? "" }
                if let r = name.range(of: t) {
                    name.replaceSubrange(r, with: " ")
                } else if !t.isEmpty, !["必須", "任意", "*", "필수", "선택", "required", "optional"].contains(t) {
                    break
                }
                rest.removeLast()
            }
        } else if let i = rest.lastIndex(where: { $0.level == nil && FieldForm.speaksOfOthers($0) }),
                  FieldValue.replace(#"[\s*＊:：]|必須|任意|필수"#, in: FieldValue.fold(rest[i].text), "").range(of: "(名|명|name)$", options: .regularExpression) != nil {
            rest.remove(at: i)  // 会社名 names a field, 勤務先 a section
        }
        return rest
    }

    var text: String { (value ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }

    /// Nothing filled in yet: no text, its own placeholder, or a pop-up's "Select...".
    var blank: Bool {
        guard value != nil else { return false }
        if text.isEmpty || names.contains(where: { $0.trimmingCharacters(in: .whitespacesAndNewlines) == text }) { return true }
        let t = text.lowercased()
        return popup && (t.allSatisfy { "-–—ー ".contains($0) } || ["選択", "선택", "select", "choose"].contains(where: t.contains)
            || ["年", "月", "日", "년", "월", "일", "year", "month", "day", "yyyy", "mm", "dd"].contains(t))
    }
}

public enum FieldForm {
    enum Part { case whole, family, given }
    enum Meaning: Equatable {
        case kind(FieldKind, Part)
        case other  // someone else's, or not one of the kinds after all
    }

    /// Words for someone else, or for the user's other places: such a field is
    /// not compared, nor what follows such a heading.
    static let otherPeople = [
        "緊急", "保護者", "帰省", "実家", "保証人", "配偶者", "家族", "紹介者", "名義", "受取", "送付先", "届け", "送り先", "配送", "請求先", "依頼主", "友",
        "代理", "代表者", "担当", "同行", "同伴", "相続", "後見", "世帯主", "本籍", "父親", "母親", "両親", "父氏名", "母氏名", "お子", "子供", "児童",
        "비상", "긴급", "보호자", "배우자", "가족", "추천인", "예금주", "받는", "받으", "수령", "수신", "친구",
        "배송", "대리인", "대표자", "담당자", "동반", "동행", "부모", "아버지", "어머니", "자녀", "세대주", "상속", "후견",
        "emergency", "guardian", "parent", "mother", "father", "child", "next of kin", "relative", "spouse", "partner", "refer", "billing", "shipping",
        "delivery", "recipient", "receiver", "friend", "companion", "passenger", "traveler", "traveller", "guest", "beneficiary", "witness",
        "representative", "landlord", "alternat", "secondary",
    ].map(FieldValue.fold)
    static let otherPlaces = [
        "勤務", "会社", "企業", "法人", "職場", "学校", "大学", "高校", "회사", "직장", "학교", "대학", "고등", "기업", "법인", "업체", "기관", "단체",
        "company", "employer", "work", "office", "business", "school", "university", "college",
    ].map(FieldValue.fold)
    /// Words that make a field another value than the user's own main one.
    static let otherWords = otherPeople + otherPlaces + [
        "ローマ字", "英", "旧姓", "前住所", "ファイル", "商品", "サイト", "認証",
        "로마자", "영문", "영어", "한자", "파일", "상품", "제품", "계정", "아이디", "닉네임", "홈페이지", "사이트", "인증",
        "english", "roman", "maiden", "former", "previous", "website", "web address", "ip address", "mac address", "verification",
    ].map(FieldValue.fold)
    static let otherPhones = ["自宅", "固定", "ファックス", "内線", "자택", "집전화", "팩스", "내선", "home", "fax", "extension"].map(FieldValue.fold)
    static let kinds: [(FieldKind, [String])] = kindWords.map { ($0.0, $0.1.map(FieldValue.fold)) }
    private static let kindWords: [(FieldKind, [String])] = [
        (.email, ["メール", "이메일", "email", "e-mail", "e mail"]),
        (.postal, ["郵便番号", "우편번호", "〒", "zip", "postal", "postcode", "post code"]),
        (.phone, ["電話", "携帯", "전화", "휴대폰", "핸드폰", "연락처", "phone", "mobile"]),
        (.birth, ["生年月日", "誕生日", "생년월일", "생일", "date of birth", "birth date", "birthdate", "birthday"]),
        (.kana, ["フリガナ", "カナ", "ヨミ", "読ミ", "仮名", "furigana", "katakana"]),
        (.address, ["住所", "都道府県", "市区町村", "番地", "建物名", "マンション名", "部屋番号", "호수", "주소", "시 도", "시도", "시 군 구", "시군구", "address", "street", "prefecture"]),
        (.name, ["氏名", "名前", "성명", "성함", "이름"]),
    ]
    static let latinNames: [String: Part] = [
        "name": .whole, "your name": .whole, "full name": .whole, "first name": .given, "given name": .given,
        "middle name": .whole, "middle initial": .whole,  // not registered apart, so never a match
        "last name": .family, "family name": .family, "surname": .family,
    ]

    /// What one name of a box says it is for; nil when it says nothing known.
    static func meaning(_ raw: String) -> Meaning? {
        // firstName, user_phone and tel-1 read like words.
        let split = FieldValue.replace(#"(?<=[a-z])(?=[A-Z])|[_*:/.\-]|(?<=[A-Za-z])(?=\d)"#, in: raw, " ")
        let t = FieldValue.replace(#"\s+"#, in: FieldValue.fold(split), " ")
        guard !t.isEmpty else { return nil }
        if otherWords.contains(where: t.contains) { return .other }
        func term(_ words: String) -> Bool { t.range(of: #"(?<!\p{L})(?:\#(words))(?!\p{L})"#, options: .regularExpression) != nil }
        let part: Part = term("姓|성|セイ|苗字|last name|family name|surname") ? .family
            : term("名|メイ|first name|given name") ? .given : .whole
        for (kind, words) in kinds where words.contains(where: t.contains) {
            if kind == .phone, otherPhones.contains(where: t.contains) { return .other }
            return .kind(kind, kind == .name || kind == .kana ? part : .whole)
        }
        if term("セイ|メイ") { return .kind(.kana, part) }
        if term("tel") { return otherPhones.contains(where: t.contains) ? .other : .kind(.phone, .whole) }
        if term("dob") { return .kind(.birth, .whole) }
        if term("kana") { return .kind(.kana, part) }
        if term("city|state|apt|apartment|suite") { return .kind(.address, .whole) }
        if term("姓|성|苗字|名") { return .kind(.name, part) }
        let plain = FieldValue.replace(#"\s*(?:\d+|\((?:required|optional)\)|required)$"#, in: t, "").trimmingCharacters(in: .whitespaces)
        return latinNames[plain].map { .kind(.name, $0) }
    }

    /// What the text right before a box with no name says; nil when it speaks
    /// of two kinds.
    static func nearest(_ before: String) -> Meaning? {
        let text = String(before.suffix(60)), t = FieldValue.fold(text)
        var found = kinds.filter { $0.1.contains(where: t.contains) }.map(\.0)
        if found.contains(.email) { found.removeAll { $0 == .address } }  // email address
        return found.count > 1 ? nil : meaning(text)
    }

    /// A heading, or a text short enough to be one, about someone else. A
    /// company or school in a page's title is not: it is whose page it is.
    static func speaksOfOthers(_ t: FieldBox.Text) -> Bool {
        guard t.text.count <= 60 else { return false }
        let s = FieldValue.replace("株式会社|有限会社|合同会社|주식회사", in: FieldValue.fold(t.text), " ")
        return otherPeople.contains(where: s.contains) || t.level != 1 && otherPlaces.contains(where: s.contains)
    }

    /// Follows the headings from box to box.
    struct Section {
        private var level: Int?  // of the last heading
        private var ends: Int?  // someone else's section goes on until a heading of this level

        /// Whether what comes after `texts` may be someone else's.
        mutating func reads(_ texts: [FieldBox.Text]) -> Bool {
            for t in texts {
                // A heading such as "Phone" is the question itself, not a new section.
                if let l = t.level, let e = ends, l <= e, l == 1 || FieldForm.meaning(t.text) == nil || FieldForm.speaksOfOthers(t) { ends = nil }
                if ends == nil, FieldForm.speaksOfOthers(t) { ends = t.level ?? level.map { $0 + 1 } ?? .max }
                if let l = t.level { level = l }
            }
            return ends != nil
        }
    }

    struct Group {
        var kind: FieldKind
        var boxes: [(box: FieldBox, part: Part)]
        /// It may belong to someone else (a heading says so).
        var unsure = false

        /// The value of all boxes together, nil when a box is blank or could
        /// not be read, or only half a name is there.
        var value: String? {
            guard dividedRight, boxes.allSatisfy({ !$0.box.blank && $0.box.value != nil }) else { return kind == .address ? join() : nil }
            return join()
        }

        /// False when the boxes hold the parts otherwise than a form asks for
        /// them: 1000-001, 0901-1112-222, or year, day, month.
        private var dividedRight: Bool {
            let n = boxes.map { FieldValue.fold($0.box.text).filter(FieldValue.digits.contains).count }
            switch kind {
            case .postal: return n.count != 2 || n.reduce(0, +) != 7 || n == [3, 4]
            case .phone: return n.count != 3 || n.reduce(0, +) != 11 || n == [3, 4, 4]
            case .birth:
                func says(_ i: Int, _ words: String) -> Bool {
                    boxes[i].box.names.contains { $0.range(of: "(?:^|[\\s_.-]|(?<=[a-z])(?=[A-Z]))(?:\(words))$", options: [.regularExpression, .caseInsensitive]) != nil }
                }
                return n.count != 3 || n[0] != 4 || !says(1, "day|dd|日|일") && !says(2, "month|mm|月|월")
            default: return true
            }
        }

        /// Family and given name, when they are in a box each.
        var parts: String? {
            guard boxes.count == 2, value != nil, let f = boxes.first(where: { $0.part == .family }), let g = boxes.first(where: { $0.part == .given })
            else { return nil }
            return FieldValue.parts(kind, f.box.text, g.box.text)
        }

        var split: Bool { boxes.contains { $0.part != .whole } }

        private func join() -> String? {
            var texts = boxes.filter { $0.box.value != nil && !$0.box.blank }.map(\.box.text)
            guard boxes.allSatisfy({ $0.box.value != nil }) else { return nil }
            switch kind {
            case .name, .kana:
                guard split else { return boxes.count == 1 ? texts.first : nil }
                guard boxes.count == 2, let f = boxes.first(where: { $0.part == .family }), let g = boxes.first(where: { $0.part == .given })
                else { return nil }
                texts = [f.box.text, g.box.text]
                return texts.joined()
            case .email:
                if texts.count == 1 { return texts[0] }
                guard texts.count == 2, !texts[0].contains("@") else { return nil }
                return texts[0] + (texts[1].hasPrefix("@") ? "" : "@") + texts[1]
            case .phone, .postal: return texts.joined(separator: "-")
            case .birth, .address: return texts.joined(separator: " ")
            }
        }

        var whole: Bool { value.flatMap { FieldValue.normalize(kind, $0) } != nil }

        /// Whether `next` goes on with this field: the second box of a phone
        /// number, the given name after the family name.
        func takes(_ next: FieldBox, _ meaning: (FieldKind, Part)?) -> Bool {
            guard let last = boxes.last?.box else { return false }
            if let (k, part) = meaning {
                guard k == kind, next.again == last.again else { return false }
                switch kind {
                case .name, .kana: return boxes.count == 1 && boxes[0].part != .whole && part != .whole && part != boxes[0].part
                case .address: return true
                default: return !whole && !boxes.allSatisfy(\.box.blank) || boxes.allSatisfy(\.box.blank) && next.blank
                }
            }
            // No name of its own: only right beside it, with no more than a
            // hyphen, an @ or 年 between them. Also when the field is whole
            // already: what stands there is sent too.
            if kind == .email, whole, !next.text.contains(".") || next.text == last.text { return false }
            return !next.labelled && kind != .address
                && next.before.trimmingCharacters(in: .whitespacesAndNewlines).count <= 2
                && next.frame.minY < last.frame.maxY && last.frame.minY < next.frame.maxY
        }
    }

    static func groups(_ boxes: [FieldBox]) -> [Group] {
        var out: [Group] = []
        var open = false  // the last group may still go on
        var section = Section()
        var code: FieldBox?  // of the box just before, which nothing named
        for box in boxes {
            let before = code
            code = nil
            var own = box.names.compactMap(meaning)
            if own.isEmpty, !box.labelled, let near = nearest(box.before) { own = [near] }
            let elsewhere = section.reads(box.around)
            if own.contains(.other) {
                open = false
                continue
            }
            let says = own.compactMap { m -> (FieldKind, Part)? in if case .kind(let k, let p) = m { return (k, p) } else { return nil } }
            var named: (FieldKind, Part)?
            if let k = says.first?.0 {
                var part = says.first { $0.0 == k && $0.1 != .whole }?.1 ?? .whole
                // 이름 alone is the whole name, but next to 성 the given one.
                if k == .name, part == .whole, let last = out.last, open, last.kind == .name, last.boxes.count == 1, last.boxes[0].part == .family {
                    part = .given
                }
                named = (k, part)
            }
            // Its names do not agree, or a heading says whose it is.
            let unsure = elsewhere || !box.visible || says.contains { $0.0 != says[0].0 } || (box.groups + [box.before]).contains { meaning($0) == .other }
            if open, let last = out.last, last.takes(box, named) {
                out[out.count - 1].boxes.append((box, named?.1 ?? .whole))
                if unsure { out[out.count - 1].unsure = true }
            } else if let (kind, part) = named {
                out.append(Group(kind: kind, boxes: [(box, part)], unsure: unsure))
                if kind == .phone, let before { out[out.count - 1].boxes.insert((before, .whole), at: 0) }
                open = true
            } else {
                open = false
                code = box.countryCode
            }
        }
        return out
    }
}

// MARK: - The check

public final class FieldChecker: @unchecked Sendable {
    let url: URL
    private let lock = NSLock()
    /// Wrong values already counted, as hashes: reading one again costs nothing.
    private var counted: Set<Data> = []

    public init(url: URL = FieldAnswers.url) { self.url = url }

    /// One result per kind found among `boxes`. `complete`: the window was
    /// read in full; if not, every kind is "unverified".
    public func check(_ boxes: [FieldBox], complete: Bool) -> [FieldKind: FieldResult] {
        lock.lock()
        defer { lock.unlock() }
        let complete = complete && boxes.count <= 300
        var all: [FieldKind: [FieldResult]] = [:]
        var answers = FieldAnswers.load(url)
        for g in FieldForm.groups(boxes) {
            all[g.kind, default: []].append(complete ? result(g, &answers) : .unverified)
        }
        // Two fields of a kind that do not agree: which one is the user's is not known.
        return all.mapValues { r in r.allSatisfy { $0 == r[0] } ? r[0] : .unverified }
    }

    private func result(_ g: FieldForm.Group, _ answers: inout FieldAnswers?) -> FieldResult {
        guard !g.unsure, g.boxes.allSatisfy({ !$0.box.typed && $0.box.value != nil }) else { return .unverified }
        if g.boxes.allSatisfy(\.box.blank) { return .empty }
        guard let a = answers?.answers[g.kind.rawValue], a.misses < FieldAnswers.maxMisses, let own = g.split ? a.parts : a.hash,
              let normalized = g.split ? g.parts : g.value.flatMap({ FieldValue.normalize(g.kind, $0) }),
              let hash = answers?.hash(g.kind, normalized, a.salt)
        else { return .unverified }
        if hash == own || (!g.split && hash == a.givenFirst) { return .match }
        if !counted.contains(hash) {
            // Counted before it is told, and not told when it cannot be.
            guard FieldAnswers.miss(g.kind, salt: a.salt, url) else { return .unverified }
            answers?.answers[g.kind.rawValue]?.misses += 1
            counted.insert(hash)
        }
        return .mismatch
    }
}
