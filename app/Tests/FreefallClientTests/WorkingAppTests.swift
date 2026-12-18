import Foundation
import Testing
@testable import FreefallClient

/// Background on the whole screen: which app the element table comes from.
@Suite struct WorkingAppTests {
    let me: pid_t = 1, editor: pid_t = 10, calculator: pid_t = 20, safari: pid_t = 30

    @Test func theAppWorkedInEvenWhenItIsBehind() {
        // Background opened Calculator behind the editor: keep reading Calculator.
        #expect(ClientSession.workingApp(working: calculator, front: editor, frontWhenChosen: editor, me: me) == calculator)
        // Or it came to the front.
        #expect(ClientSession.workingApp(working: calculator, front: calculator, frontWhenChosen: editor, me: me) == calculator)
    }

    @Test func followsTheUserToAnotherApp() {
        // The user brought Safari forward after Freefall chose Calculator.
        #expect(ClientSession.workingApp(working: calculator, front: safari, frontWhenChosen: editor, me: me) == nil)
    }

    @Test func freefallsOwnWindowDoesNotCountAsASwitch() {
        #expect(ClientSession.workingApp(working: calculator, front: me, frontWhenChosen: editor, me: me) == calculator)
        #expect(ClientSession.workingApp(working: me, front: editor, frontWhenChosen: editor, me: me) == nil)
    }

    @Test func noAppWorkedInReadsTheFrontmostApp() {
        #expect(ClientSession.workingApp(working: nil, front: editor, frontWhenChosen: editor, me: me) == nil)
    }

    @Test func onlyBackgroundWithoutATargetReadsTheAppWorkedIn() {
        // Drive acts on what is in front; a target app reads only the target.
        #expect(ClientSession.readsKeyTargetFocus(mode: .background, hasTarget: false))
        #expect(!ClientSession.readsKeyTargetFocus(mode: .drive, hasTarget: false))
        #expect(!ClientSession.readsKeyTargetFocus(mode: .background, hasTarget: true))
    }
}
