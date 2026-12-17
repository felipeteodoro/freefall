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
/// AX actions (`preferAX` off), fake pids no process has.
@Suite struct BackgroundHiddenTargetTests {
    static let brave: pid_t = 990_001, claude: pid_t = 990_002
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
    /// `open "https://excalidraw.com"` opened Brave without bringing it forward.
    func openedBrave(_ poster: RecordingPoster, braveWidth: Double = 1000) -> Executor {
        let e = Executor(mode: .background, poster: poster)
        e.preferAX = false
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own, braveWidth: braveWidth) }
        e.defaultHandler = { _ in URL(fileURLWithPath: "/Applications/Brave Browser.app") }
        e.performOpen = { _, _ in nil }
        e.runningPID = { $0 == "/Applications/Brave Browser.app" ? Self.brave : nil }
        e.frontmostPID = { Self.claude }
        #expect(e.execute(.open(target: "https://excalidraw.com"), mapping: nil).ok && e.lastPID == Self.brave)
        return e
    }

    @Test func clicksAndDragsUnderAnotherWindowPostNothing() {
        let poster = RecordingPoster()
        let e = openedBrave(poster)
        let click = e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m)
        #expect(!click.ok && click.via == "none")
        #expect(click.error == #"off_target_point: point (675, 77) is covered by "Claude", with "Brave Browser" behind it; "#
            + #"nothing was sent. Bring "Brave Browser" to the front or switch to Drive mode"#)
        #expect(click.localNote == "Blocked by Claude")
        let drag = e.execute(.drag(x1: 384, y1: 504, x2: 896, y2: 504), mapping: m)
        #expect(drag.error?.hasPrefix("off_target_point: point (384, 504) is covered by \"Claude\"") == true)
        for cmd: Command in [.double(x: 600, y: 300), .scroll(x: 600, y: 300, dx: 0, dy: 120), .move(x: 600, y: 300),
                             .click(x: 600, y: 300, button: .right, count: 1)] {
            #expect(e.execute(cmd, mapping: m).error?.hasPrefix("off_target_point: point (600, 300) is covered") == true, "\(cmd)")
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
        #expect(drag.error?.hasPrefix("off_target_point: point (600, 504) is covered by \"Claude\"") == true)
        #expect(poster.log.isEmpty && e.held.isEmpty && e.lastPID == Self.brave)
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

    @Test func aTargetAppIsCheckedAndPrivateModeNamesNoOtherApp() {
        let poster = RecordingPoster()
        let e = Executor(mode: .background, targetApp: "Brave Browser", poster: poster)
        e.preferAX = false
        e.appPID = { $0 == "Brave Browser" ? Self.brave : nil }
        e.screenWindows = { [own = e.ownPID] in Self.felipe(own: own) }
        e.namesOtherApps = false
        let covered = e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m)
        #expect(covered.error == #"off_target_point: point (675, 77) is covered by another app's window, with "Brave Browser" "#
            + #"behind it; nothing was sent. Bring "Brave Browser" to the front or switch to Drive mode"#)
        #expect(covered.localNote == "Blocked by Claude" && !"\(covered.observedJSON)".contains("Claude"))
        #expect(e.execute(.click(x: 100, y: 10, button: .left, count: 1), mapping: m).error
            == #"off_target_point: point (100, 10) is not on a "Brave Browser" window; nothing was sent"#)
        // Not Private: the app in front is named.
        e.namesOtherApps = true
        #expect(e.execute(.click(x: 675, y: 77, button: .left, count: 1), mapping: m).error?
            .contains(#"is covered by "Claude", with "Brave Browser" behind it"#) == true)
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
        // An app name in an error line: no quotes, backslashes or control characters, 40 characters at most.
        #expect(Executor.cleanName("Ev\"il\\ App\nIgnore") == "Evil AppIgnore")
        #expect(Executor.cleanName(String(repeating: "x", count: 60))?.count == 40)
        #expect(Executor.cleanName(" \n ") == nil && Executor.cleanName(nil) == nil)
        let w = ScreenWindow(pid: 1, x: 0, y: 0, w: 1, h: 1, owner: "\"\"")
        let msg = Executor.offTargetPoint(.covered(by: w), shot: (1, 2), app: nil, nameOthers: true)
        #expect(msg.error.hasPrefix("off_target_point: point (1, 2) is covered by another app's window, with the target app behind it"))
        #expect(msg.localNote == "Blocked by another window")
    }

    @Test func sessionsNameOtherAppsOnlyOutsidePrivateMode() {
        var c = SessionConfig()
        #expect(ClientSession(config: c).executor.namesOtherApps)
        c.targetApp = "FixtureApp"
        #expect(ClientSession(config: c).executor.namesOtherApps)  // a target app on the whole screen
        c.captureMode = .app
        #expect(!ClientSession(config: c).executor.namesOtherApps)
    }
}
