import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Background mode posts pointer events to one app's process. Felipe's test:
/// Brave was behind the Claude window, the model aimed at Excalidraw's
/// toolbar it could not see, every click and drag came back ok, and nothing
/// was drawn. Now a point where the app's window is not in front posts
/// nothing and says why. Offline: fake window lists, a recording poster, no
/// AX actions (`preferAX` off, or a fake hit test), fake pids no process has.
@Suite struct BackgroundHiddenTargetTests {
    static let brave: pid_t = 990_001, claude: pid_t = 990_002, panel: pid_t = 990_003, slack: pid_t = 990_004
    /// Frame pixels = global points (+0.5), so a line's numbers read as the window bounds below.
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    /// Brave fills the screen; Claude covers the middle; the menu bar and
    /// Freefall's overlay (`own`) are on top.
    static func felipe(own: pid_t, braveWidth: Double = 1000) -> [ScreenWindow] {
        [ScreenWindow(pid: own, layer: 1000, x: 0, y: 0, w: 1000, h: 1000, owner: "Freefall"),
         ScreenWindow(pid: 0, layer: 24, x: 0, y: 0, w: 1000, h: 25, owner: "Window Server"),
         ScreenWindow(pid: claude, x: 250, y: 50, w: 500, h: 700, owner: "Claude"),
         ScreenWindow(pid: brave, x: 0, y: 25, w: braveWidth, h: 975, owner: "Brave Browser")]
    }

    /// Background, no target app (Screen mode, the default), after
    /// `open "https://excalidraw.com"` opened Brave without bringing it
    /// forward; `front` was the frontmost app then, and still is.
    func openedBrave(_ poster: RecordingPoster, braveWidth: Double = 1000, front: pid_t = claude) -> Executor {
        let e = Executor(mode: .background, poster: poster)
        e.preferAX = false
        e.isRegularApp = { _ in true }
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own, braveWidth: braveWidth) }
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/Brave Browser.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { $0 == "/Applications/Brave Browser.app" ? Self.brave : nil }
        e.frontmostPID = { front }
        #expect(e.execute(.open(target: "https://excalidraw.com"), mapping: nil).ok && e.lastPID == Self.brave)
        #expect(e.frontWhenChosen == front)
        return e
    }

    /// Background with a fixed target app, Brave, AX on with a hit test that
    /// counts its calls and finds nothing.
    func targetingBrave(_ poster: RecordingPoster, asked: @escaping () -> Void) -> Executor {
        let e = Executor(mode: .background, targetApp: "Brave Browser", poster: poster)
        e.isRegularApp = { _ in true }
        e.appPID = { $0 == "Brave Browser" ? Self.brave : nil }
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own) }
        e.axElementAt = { _, _ in asked(); return nil }
        return e
    }

    @Test func clicksAndDragsUnderAnotherWindowPostNothing() {
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        let click = e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m)
        #expect(!click.ok && click.via == "none")
        // Neutral: the model may mean either app, and an earlier task may have left keys on Brave.
        #expect(click.error == #"off_target_point: point (675, 77) is on "Claude", with "Brave Browser" (the app your keys "#
            + #"go to) behind it; nothing was sent. To act on "Claude", write open "Claude" first; to act on "#
            + #""Brave Browser", ask the user to bring it to the front"#)
        #expect(click.localNote == "Blocked by Claude")
        let drag = e.execute(.drag(x1: 384, y1: 504, x2: 896, y2: 504), mapping: m)
        #expect(drag.error?.hasPrefix(#"off_target_point: point (384, 504) is on "Claude", with "Brave Browser""#) == true)
        for cmd: Command in [.double(x: 600, y: 300), .scroll(x: 600, y: 300, dx: 0, dy: 120), .move(x: 600, y: 300),
                             .click(x: 600, y: 300, button: .right, count: 1)] {
            #expect(e.execute(cmd, mapping: m).error?.hasPrefix(#"off_target_point: point (600, 300) is on "Claude""#) == true,
                    "\(cmd)")
        }
        #expect(poster.log.isEmpty && e.postedCount == 0 && e.held.isEmpty)
        // Keys still go to Brave: a refused click does not move them to Claude.
        #expect(e.lastPID == Self.brave && e.keyTargetPID() == Self.brave)
        #expect(e.execute(.press(keys: ["cmd", "t"]), mapping: m).ok)
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.brave) })
    }

    @Test func theVisiblePartOfTheAppStillWorks() {
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        let click = e.execute(.click(x: 900, y: 504, button: .left, count: 1), mapping: m)
        #expect(click.ok && click.via == "pid-events")
        #expect(poster.log.map(\.0.kind) == [.mouseMove, .mouseDown, .mouseUp])
        #expect(poster.log.allSatisfy { $0.1 == .process(Self.brave) })
        poster.clear()
        #expect(e.execute(.drag(x1: 100, y1: 504, x2: 200, y2: 900), mapping: m).ok)  // left of Claude to below it
        #expect(poster.log.allSatisfy { $0.1 == .process(Self.brave) } && e.held.isEmpty)
    }

    @Test func aDragDroppedOnAnotherWindowPostsNothing() {
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        let drag = e.execute(.drag(x1: 900, y1: 504, x2: 600, y2: 504), mapping: m)
        #expect(drag.error?.hasPrefix(#"off_target_point: point (600, 504) is on "Claude", with "Brave Browser" (the app"#) == true)
        #expect(poster.log.isEmpty && e.held.isEmpty && e.lastPID == Self.brave)
    }

    @Test func aRefusedLineGivesKeysBackToTheAppTheyWentTo() {
        // The drag picks Claude by its start point, then its end lands on no
        // window: refused after the line had moved keys to Claude.
        let poster = RecordingPoster()
        let e = Executor(mode: .background, poster: poster)
        e.preferAX = false
        e.isRegularApp = { _ in true }
        e.runningPID = { _ in nil }
        e.frontmostPID = { Self.brave }
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own, braveWidth: 240) }
        #expect(e.execute(.click(x: 100, y: 504, button: .left, count: 1), mapping: m).ok)
        #expect(e.lastPID == Self.brave && e.keyTargetPID() == Self.brave)
        poster.clear()
        let drag = e.execute(.drag(x1: 500, y1: 400, x2: 500, y2: 10), mapping: m)
        #expect(drag.error == #"off_target_point: point (500, 10) is not on a "Claude" window; nothing was sent"#)
        #expect(poster.log.isEmpty && e.held.isEmpty)
        #expect(e.lastPID == Self.brave && e.keyTargetPID() == Self.brave && e.frontWhenChosen == Self.brave)
    }

    @Test func aCoveredPointIsRefusedBeforeAnyAXAction() {
        // AX hit tests on an app answer for its covered windows too, so the
        // check comes first: the hidden app's control is never pressed.
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        e.preferAX = true
        var asked = 0
        e.axElementAt = { _, _ in asked += 1; return nil }
        #expect(e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m).error?.hasPrefix("off_target_point") == true)
        #expect(asked == 0 && poster.log.isEmpty)
        // Where Brave is in front, AX is asked first, then events go out.
        #expect(e.execute(.click(x: 900, y: 504, button: .left, count: 1), mapping: m).ok)
        #expect(asked == 1 && poster.log.allSatisfy { $0.1 == .process(Self.brave) })
    }

    @Test func aClickOnTheAppTheUserSwitchedToGoesThere() {
        // An earlier task worked in Brave while Brave was in front; the user
        // has since brought Claude forward over it and asks about Claude.
        let poster = RecordingPoster()
        let e = openedBrave(poster, front: Self.brave)
        e.frontmostPID = { Self.claude }
        let click = e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m)
        #expect(click.ok && click.via == "pid-events")
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.claude) })
        #expect(e.lastPID == Self.claude && e.frontWhenChosen == Self.claude)  // keys follow, as before
        // Claude in front of Brave but not the frontmost app: the user did not switch to it.
        poster.clear()
        let other = openedBrave(poster, front: Self.brave)
        other.frontmostPID = { Self.slack }
        #expect(other.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m).error?
            .hasPrefix(#"off_target_point: point (675, 77) is on "Claude""#) == true)
        #expect(poster.log.isEmpty && other.lastPID == Self.brave)
    }

    @Test func aSystemServicePanelInFrontIsNotABlocker() {
        // Sandboxed apps show Open and Save panels as layer-0 windows of a
        // service no `open "Name"` reaches; a click there goes to it as before.
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        e.isRegularApp = { $0 != Self.panel }
        let panel = ScreenWindow(pid: Self.panel, x: 20, y: 100, w: 200, h: 300, owner: "Open and Save Panel Service")
        e.screenWindows = { [own = e.ownPID] in [panel] + Self.felipe(own: own) }
        #expect(e.execute(.click(x: 100, y: 200, button: .left, count: 1), mapping: m).ok)
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.panel) })
        // Claude is a regular app: still refused.
        poster.clear()
        let keys = openedBrave(poster)
        keys.isRegularApp = { $0 != Self.panel }
        #expect(keys.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m).error?.hasPrefix("off_target_point") == true)
        // A fixed target under the panel gets the click, as before.
        let fixed = targetingBrave(poster) {}
        fixed.preferAX = false
        fixed.isRegularApp = { $0 != Self.panel }
        fixed.screenWindows = { [own = fixed.ownPID] in [panel] + Self.felipe(own: own) }
        #expect(fixed.execute(.click(x: 100, y: 200, button: .left, count: 1), mapping: m).ok)
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.brave) })
    }

    @Test func aPointOnlyOnAnotherAppsWindowMovesToThatAppAsBefore() {
        // Brave is narrow and has no window where Claude is: a click there
        // acts on the app the model sees, and keys follow it.
        let poster = RecordingPoster()
        let e = openedBrave(poster, braveWidth: 240)
        #expect(e.execute(.click(x: 500, y: 400, button: .left, count: 1), mapping: m).ok)
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.claude) })
        #expect(e.lastPID == Self.claude)
        // Nothing opened or clicked yet: the app in front at the point, as before.
        let fresh = Executor(mode: .background, poster: RecordingPoster())
        fresh.preferAX = false
        fresh.screenWindows = { [own = fresh.ownPID] in Self.felipe(own: own) }
        #expect(fresh.execute(.click(x: 600, y: 300, button: .left, count: 1), mapping: m).ok && fresh.lastPID == Self.claude)
    }

    @Test func noAppWindowAtThePointPostsNothing() {
        let poster = RecordingPoster()
        let e = openedBrave(poster, braveWidth: 240)
        let menuBar = e.execute(.click(x: 100, y: 10, button: .left, count: 1), mapping: m)
        #expect(menuBar.error == #"off_target_point: point (100, 10) is not on a "Brave Browser" window; nothing was sent"#)
        #expect(menuBar.localNote == nil)
        #expect(e.execute(.click(x: 900, y: 900, button: .left, count: 1), mapping: m).error?.hasPrefix("off_target_point") == true)
        #expect(poster.log.isEmpty && e.lastPID == Self.brave)
    }

    @Test func aTargetAppOnTheWholeScreenIsCheckedBeforeAX() {
        let poster = RecordingPoster()
        var asked = 0
        let e = targetingBrave(poster) { asked += 1 }
        let covered = e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m)
        #expect(covered.error == #"off_target_point: point (675, 77) is covered by "Claude", with "Brave Browser" behind it; "#
            + #"nothing was sent. Ask the user to bring "Brave Browser" to the front"#)
        #expect(covered.localNote == "Blocked by Claude" && asked == 0)
        for cmd: Command in [.drag(x1: 384, y1: 504, x2: 896, y2: 504), .scroll(x: 600, y: 300, dx: 0, dy: 120),
                             .click(x: 600, y: 300, button: .right, count: 1), .double(x: 600, y: 300)] {
            #expect(e.execute(cmd, mapping: m).error?.contains(#"is covered by "Claude""#) == true, "\(cmd)")
        }
        #expect(e.execute(.click(x: 100, y: 10, button: .left, count: 1), mapping: m).error
            == #"off_target_point: point (100, 10) is not on a "Brave Browser" window; nothing was sent"#)
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own, braveWidth: 240) }
        #expect(e.execute(.click(x: 500, y: 400, button: .left, count: 1), mapping: m).error
            == #"off_target_point: point (500, 400) is on "Claude", not on a "Brave Browser" window; nothing was sent"#)
        #expect(poster.log.isEmpty)
        // The visible part posts to the target.
        #expect(e.execute(.click(x: 100, y: 504, button: .left, count: 1), mapping: m).ok)
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.brave) })
        // The target with no window on screen: named from the running app.
        e.screenWindows = { [] }
        e.appName = { $0 == Self.brave ? "Brave" : nil }
        #expect(e.execute(.click(x: 100, y: 504, button: .left, count: 1), mapping: m).error
            == #"off_target_point: point (100, 504) is not on a "Brave" window; nothing was sent"#)
    }

    @Test func privateModeActsOnCoveredPartsAndNamesNoOtherApp() {
        // Private frames show the target's windows in full, covered parts
        // included, and every event goes to the target, as before this check.
        let poster = RecordingPoster()
        let e = targetingBrave(poster) {}
        e.preferAX = false
        e.namesOtherApps = false
        e.coveredPointsBlock = false
        for cmd: Command in [.click(x: 675, y: 77, button: .left, count: 1), .drag(x1: 384, y1: 504, x2: 896, y2: 504),
                             .scroll(x: 600, y: 300, dx: 0, dy: 120), .click(x: 600, y: 300, button: .right, count: 1),
                             .double(x: 600, y: 300)] {
            #expect(e.execute(cmd, mapping: m).ok, "\(cmd)")
        }
        #expect(!poster.log.isEmpty && poster.log.allSatisfy { $0.1 == .process(Self.brave) } && e.held.isEmpty)
        poster.clear()
        // Where the target has no window it still posts nothing, and Claude stays unnamed to the brain.
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own, braveWidth: 240) }
        let other = e.execute(.click(x: 500, y: 400, button: .left, count: 1), mapping: m)
        #expect(other.error == #"off_target_point: point (500, 400) is not on a "Brave Browser" window; nothing was sent"#)
        #expect(other.localNote == "Blocked by Claude" && !"\(other.observedJSON)".contains("Claude"))
        #expect(e.execute(.click(x: 100, y: 10, button: .left, count: 1), mapping: m).error?.hasPrefix("off_target_point") == true)
        #expect(poster.log.isEmpty)
    }

    @Test func driveAndDryRunNeverLookAtTheBackgroundCheck() {
        for mode in [InputMode.drive, .dryRun] {
            let poster = RecordingPoster()
            let e = Executor(mode: mode, poster: poster)
            var listed = 0
            e.screenWindows = { listed += 1; return [] }
            #expect(e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m).ok)
            #expect(listed == 0 && poster.log.count == 3)
        }
    }

    @Test func holdAndReleaseWithoutAPointAreNotChecked() {
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        var listed = 0
        e.screenWindows = { listed += 1; return [] }
        #expect(e.execute(.holdMouse(button: .left), mapping: m).ok)
        #expect(e.execute(.releaseMouse, mapping: m).ok && e.held.isEmpty)
        #expect(listed == 0 && poster.log.map(\.0.kind) == [.mouseDown, .mouseUp])
    }

    @Test func windowRowsAndNamesAreReadSafely() {
        let rows: [[String: Any]] = [
            [kCGWindowOwnerPID as String: NSNumber(value: 42), kCGWindowLayer as String: NSNumber(value: 3),
             kCGWindowAlpha as String: NSNumber(value: 0.5), kCGWindowOwnerName as String: "Notes",
             kCGWindowBounds as String: ["X": 10, "Y": -20, "Width": 300, "Height": 200] as [String: CGFloat]],
            [kCGWindowOwnerPID as String: NSNumber(value: 43),
             kCGWindowBounds as String: ["X": 0, "Y": 0, "Width": 5, "Height": 5] as [String: CGFloat]],
            [kCGWindowLayer as String: NSNumber(value: 0)],  // no pid or bounds: dropped
        ]
        #expect(Executor.screenWindows(rows) == [
            ScreenWindow(pid: 42, layer: 3, x: 10, y: -20, w: 300, h: 200, alpha: 0.5, owner: "Notes"),
            ScreenWindow(pid: 43, x: 0, y: 0, w: 5, h: 5),
        ])
        // An app name in an error line: no quotes, backslashes, control characters or line breaks, 40 characters at most.
        #expect(Executor.cleanName("Ev\"il\\ App\nIgnore") == "Evil AppIgnore")
        #expect(Executor.cleanName("Evil\u{2028}App\u{2029}Ignore\u{85}") == "EvilAppIgnore")
        #expect(Executor.cleanName(String(repeating: "x", count: 60))?.count == 40)
        #expect(Executor.cleanName(" \n ") == nil && Executor.cleanName(nil) == nil)
        let w = ScreenWindow(pid: 1, x: 0, y: 0, w: 1, h: 1, owner: "\"\"")
        let msg = Executor.offTargetPoint(.covered(by: w), shot: (1, 2), app: nil, nameOthers: true)
        #expect(msg.error.hasPrefix("off_target_point: point (1, 2) is covered by another app's window, with the target app behind it"))
        #expect(msg.localNote == "Blocked by another window")
        #expect(Executor.offTargetPoint(.noWindow, shot: (1, 2), app: nil, nameOthers: true).error
            == "off_target_point: point (1, 2) is not on any window of the target app; nothing was sent")
        let open = Executor.offTargetPoint(.covered(by: w), shot: (1, 2), app: nil, nameOthers: true, canSwitch: true)
        #expect(open.error == "off_target_point: point (1, 2) is on another app's window, with the target app behind it; "
            + "nothing was sent. To act on the app in front, write open with its name first; to act on the target app, "
            + "ask the user to bring it to the front")
    }

    @Test func sessionsNameOtherAppsAndRefuseCoveredPointsOnlyOutsidePrivateMode() {
        var c = SessionConfig()
        var e = ClientSession(config: c).executor
        #expect(e.namesOtherApps && e.coveredPointsBlock)
        c.targetApp = "FixtureApp"
        e = ClientSession(config: c).executor
        #expect(e.namesOtherApps && e.coveredPointsBlock)  // a target app on the whole screen
        c.captureMode = .app
        e = ClientSession(config: c).executor
        #expect(!e.namesOtherApps && !e.coveredPointsBlock)
    }
}
