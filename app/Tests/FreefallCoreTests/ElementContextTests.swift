import Foundation
import Testing
@testable import FreefallCore

/// What the client tells the brain's safety gate about an element besides
/// its name (tests/test_gate_bypasses.py replays the brain side).
@Suite struct ElementContextTests {
    @Test func sheetsDialogsAndAlertsAreDialogsButTitledGroupsAreNot() {
        #expect(ElementContext.isDialog(role: "AXSheet", subrole: "", title: ""))
        #expect(ElementContext.isDialog(role: "AXWindow", subrole: "AXDialog", title: ""))
        #expect(ElementContext.isDialog(role: "AXWindow", subrole: "AXSystemDialog", title: ""))
        #expect(!ElementContext.isDialog(role: "AXGroup", subrole: "", title: "Delete account"))
        #expect(!ElementContext.isDialog(role: "AXGroup", subrole: "", title: ""))
        #expect(ElementContext.isDialog(role: "AXGroup", subrole: "AXApplicationDialog", title: ""))
        #expect(ElementContext.isDialog(role: "AXGroup", subrole: "AXApplicationAlertDialog", title: ""))
        #expect(!ElementContext.isDialog(role: "AXWindow", subrole: "AXStandardWindow", title: "Delete files"))
    }

    @Test func dialogTextIsTitleThenTextsOnOneCappedLine() {
        let t = ElementContext.dialogText(title: "", texts: ["Delete “Report 12”?", "This  cannot\nbe undone.", "Delete “Report 12”?"])
        #expect(t == "Delete “Report 12”? This cannot be undone.")
        #expect(ElementContext.dialogText(title: "Warning", texts: [String(repeating: "x", count: 500)]).count == ElementContext.dialogLimit)
    }

    @Test func nameFallsBackToHelp() {
        #expect(ElementContext.name(title: "", label: "", placeholder: "", help: "Move to Trash") == "Move to Trash")
        #expect(ElementContext.name(title: "Send", label: "x", placeholder: "", help: "y") == "Send")
        #expect(ElementContext.name(title: " ", label: "", placeholder: "", help: "") == "")
    }

    @Test func unnamedElementsInheritTheNearestNamedAncestorButNotAWindowTitle() {
        #expect(ElementContext.ancestor(role: "AXGroup", ownName: "Message actions", inherited: "Toolbar") == "Message actions")
        #expect(ElementContext.ancestor(role: "AXGroup", ownName: "", inherited: "Toolbar") == "Toolbar")
        #expect(ElementContext.ancestor(role: "AXWindow", ownName: "Blog post draft", inherited: "") == "")
        #expect(ElementContext.listsUnnamed(pressable: true, help: "Delete", ancestor: ""))
        #expect(ElementContext.listsUnnamed(pressable: true, help: "", ancestor: "Message actions"))
        #expect(!ElementContext.listsUnnamed(pressable: true, help: "", ancestor: ""))
        #expect(!ElementContext.listsUnnamed(pressable: false, help: "Delete", ancestor: "x"))
    }

    /// Case notes-002: a new, empty note's body has no title, label, value or
    /// placeholder. With no row for it the planner had nothing to type into.
    /// Text inputs are listed named or not; other unnamed elements as before.
    @Test func anUnnamedEmptyTextInputIsListed() {
        #expect(ElementContext.listsUnnamed(pressable: false, help: "", ancestor: "", textInput: true))
        #expect(ElementContext.listsUnnamed(pressable: false, help: "", ancestor: "Note", textInput: true))
        #expect(!ElementContext.listsUnnamed(pressable: false, help: "", ancestor: "", textInput: false))
        #expect(!ElementContext.listsUnnamed(pressable: true, help: "", ancestor: ""))
    }

    @Test func clientStateCarriesTheFocusAndItsDialog() throws {
        let s = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXButton", title: "OK"),
                            focusContext: "Delete “Report 12”? This cannot be undone.")
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(s)) as? [String: Any]
        let focus = json?["ax_focus"] as? [String: String]
        #expect(focus == ["role": "AXButton", "title": "OK", "context": "Delete “Report 12”? This cannot be undone."])
        let bare = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXButton", title: "OK"), focusContext: " ")
        #expect(bare.ax_focus?.context == nil)
    }
    @Test func personalInformationFieldsByTheirNames() {
        let was = ElementContext.maskPersonalFields
        defer { ElementContext.maskPersonalFields = was }
        ElementContext.maskPersonalFields = true
        for name in ["氏名", "フリガナ（姓）", "郵便番号", "携帯電話番号", "メールアドレス", "生年月日", "大学名",
                     "Email address", "user_phone", "Date of birth", "ZIP", "이름", "생년월일"] {
            #expect(ElementContext.isPersonal(role: "AXTextField", subrole: "", names: [name]), "\(name)")
        }
        for name in ["주민등록번호", "휴대폰", "성", "계좌번호", "학번", "マイナンバー", "フリガナ（セイ）", "名", "口座番号",
                     "緊急連絡先", "DOB", "City", "SSN", "Passport number", "Driver's license"] {
            #expect(ElementContext.isPersonal(role: "AXTextField", subrole: "", names: [name]), "\(name)")
        }
        for name in ["Adobe ID", "Capacity", "Statement", "완성도", "メインテーマ", "会社名"] {
            #expect(!ElementContext.isPersonal(role: "AXTextField", subrole: "", names: [name]), "\(name)")
        }
        #expect(ElementContext.isPersonal(role: "AXTextArea", subrole: "", names: ["", "", "住所"]))
        #expect(!ElementContext.isPersonal(role: "AXTextField", subrole: "", names: ["Subject", "志望動機"]))
        #expect(!ElementContext.isPersonal(role: "AXButton", subrole: "", names: ["Email"]))
        #expect(!ElementContext.isPersonal(role: "AXTextField", subrole: "AXSearchField", names: ["Search by name"]))
        #expect(!ElementContext.isPersonal(role: "AXTextField", subrole: "", names: []))
        ElementContext.maskPersonalFields = false
        #expect(!ElementContext.isPersonal(role: "AXTextField", subrole: "", names: ["氏名"]))
    }
}
