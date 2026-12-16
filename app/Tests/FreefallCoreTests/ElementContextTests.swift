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

    @Test func clientStateCarriesTheFocusAndItsDialog() throws {
        let s = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXButton", title: "OK"),
                            focusContext: "Delete “Report 12”? This cannot be undone.")
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(s)) as? [String: Any]
        let focus = json?["ax_focus"] as? [String: String]
        #expect(focus == ["role": "AXButton", "title": "OK", "context": "Delete “Report 12”? This cannot be undone."])
        let bare = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXButton", title: "OK"), focusContext: " ")
        #expect(bare.ax_focus?.context == nil)
    }

    @Test func aSettledFocusReadSaysSoAndChangesTheState() throws {
        func state(_ settled: Bool?) -> ClientState {
            ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXTextField", title: "Address and search bar"),
                        focusAfterCmd: "c_000000000003", focusSettled: settled)
        }
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(state(true))) as? [String: Any]
        #expect((json?["ax_focus"] as? [String: Any])?["settled"] as? Bool == true)
        // The client sends a state only on change: the same focus, now settled, is a new state.
        #expect(state(false) != state(true))
        let old = try JSONSerialization.jsonObject(with: JSONEncoder().encode(state(nil))) as? [String: Any]
        #expect((old?["ax_focus"] as? [String: Any])?["settled"] == nil)
    }

    @Test func theFocusSaysWhetherItIsInWebContent() throws {
        // A page sets its controls' roles and names: Return in a page's
        // "text field" may send. The address bar is outside every web area.
        #expect(ElementContext.inWebContent(role: "AXTextField", ancestors: ["AXGroup", "AXWebArea", "AXScrollArea", "AXWindow"],
                                            reachedTop: true) == true)
        #expect(ElementContext.inWebContent(role: "AXWebArea", ancestors: [], reachedTop: false) == true)
        #expect(ElementContext.inWebContent(role: "AXComboBox", ancestors: ["AXGroup", "AXToolbar", "AXWindow"], reachedTop: true) == false)
        // The walk stopped early (a deep page, no answer): unknown, never "not web".
        #expect(ElementContext.inWebContent(role: "AXTextField", ancestors: ["AXGroup", "AXGroup"], reachedTop: false) == nil)
        let s = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXComboBox", title: "Address and search bar"),
                            focusSettled: true, focusWeb: false)
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(s)) as? [String: Any]
        #expect((json?["ax_focus"] as? [String: Any])?["web"] as? Bool == false)
        let unknown = ClientState(held: [], frontmostApp: nil, pointerX: 1, pointerY: 2, axFocus: (role: "AXTextField", title: "Search"))
        let bare = try JSONSerialization.jsonObject(with: JSONEncoder().encode(unknown)) as? [String: Any]
        #expect((bare?["ax_focus"] as? [String: Any])?["web"] == nil)
    }

    @Test func aTimedOutConfirmationIsStillANo() throws {
        let timedOut = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ConfirmReply(confirmID: "k", approved: false, timedOut: true)))
        #expect((timedOut as? [String: Any])?["timed_out"] as? Bool == true)
        #expect((timedOut as? [String: Any])?["approved"] as? Bool == false)
        // An approval never carries timed_out.
        let yes = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ConfirmReply(confirmID: "k", approved: true, timedOut: true)))
        #expect((yes as? [String: Any])?["timed_out"] == nil)
        let plain = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ConfirmReply(confirmID: "k", approved: false)))
        #expect((plain as? [String: Any])?["timed_out"] == nil)
    }
}
