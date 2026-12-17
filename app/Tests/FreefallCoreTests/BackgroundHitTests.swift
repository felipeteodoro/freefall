import Testing
@testable import FreefallCore

/// Background mode's check before a pid-posted pointer event: what is in
/// front at the point, for the app the event goes to. Fake window lists
/// only, front to back, as CGWindowListCopyWindowInfo returns them.
@Suite struct BackgroundHitTests {
    static let brave: Int32 = 500, claude: Int32 = 600, server: Int32 = 90, own: Int32 = 700

    /// Felipe's test: Brave fills the screen, the Claude window covers the
    /// middle (Excalidraw's toolbar included), the menu bar and Freefall's
    /// click-through overlay are on top.
    static let felipe = [
        ScreenWindow(pid: own, layer: 1000, x: 0, y: 0, w: 1000, h: 1000, owner: "Freefall"),
        ScreenWindow(pid: server, layer: 24, x: 0, y: 0, w: 1000, h: 25, owner: "Window Server"),
        ScreenWindow(pid: claude, x: 250, y: 50, w: 500, h: 700, owner: "Claude"),
        ScreenWindow(pid: brave, x: 0, y: 25, w: 1000, h: 975, owner: "Brave Browser"),
    ]

    func hit(_ windows: [ScreenWindow], _ x: Double, _ y: Double, target: Int32? = brave) -> PointHit {
        BackgroundHit.check(windows, x: x, y: y, target: target, own: Self.own)
    }

    @Test func aPointUnderAnotherAppsWindowIsCovered() {
        let claude = Self.felipe[2]
        #expect(hit(Self.felipe, 675.5, 77.5) == .covered(by: claude))  // the toolbar the model aimed at
        #expect(hit(Self.felipe, 384.5, 504.5) == .covered(by: claude))  // where it dragged
        // The visible parts of Brave pass; Freefall's overlay over everything is ignored.
        #expect(hit(Self.felipe, 100, 504) == .target)
        #expect(hit(Self.felipe, 900, 900) == .target)
        #expect(hit(Self.felipe, 500, 800) == .target)  // just below the Claude window
        // Claude is the target: its own window is in front there.
        #expect(hit(Self.felipe, 675.5, 77.5, target: Self.claude) == .target)
    }

    @Test func aPointWithoutTheTargetsWindowIsOffTarget() {
        let small = [ScreenWindow(pid: Self.claude, x: 250, y: 50, w: 500, h: 700, owner: "Claude"),
                     ScreenWindow(pid: Self.brave, x: 0, y: 25, w: 240, h: 975, owner: "Brave Browser")]
        #expect(hit(small, 500, 400) == .otherApp(small[0]))  // on Claude, Brave has no window there
        #expect(hit(small, 900, 900) == .noWindow)  // the desktop
        #expect(hit(Self.felipe, 500, 10) == .noWindow)  // the menu bar is no app's window
        #expect(hit([], 10, 10) == .noWindow)
        // Edges: a window covers [x, x + w).
        #expect(hit(small, 240, 100) == .noWindow && hit(small, 239.9, 100) == .target)
    }

    @Test func otherLayersOfOtherAppsAreSkippedButTheTargetsCount() {
        let base = ScreenWindow(pid: Self.brave, x: 0, y: 25, w: 1000, h: 975, owner: "Brave Browser")
        // Another app's status item, floating panel, Dock, banner or a shield over the target: skipped.
        for layer in [25, 3, 20, 23, 2_147_483_628] {
            #expect(hit([ScreenWindow(pid: Self.claude, layer: layer, x: 0, y: 0, w: 1000, h: 1000), base], 300, 300) == .target, "\(layer)")
        }
        // A transparent normal window of another app: skipped.
        #expect(hit([ScreenWindow(pid: Self.claude, x: 0, y: 0, w: 1000, h: 1000, alpha: 0), base], 300, 300) == .target)
        // The target's own popup menu hanging off its window, over another app's window.
        let menu = [ScreenWindow(pid: Self.brave, layer: 101, x: 700, y: 100, w: 200, h: 300),
                    ScreenWindow(pid: Self.claude, x: 600, y: 0, w: 400, h: 600),
                    ScreenWindow(pid: Self.brave, x: 0, y: 25, w: 650, h: 600)]
        #expect(hit(menu, 800, 200) == .target)
        #expect(hit(menu, 800, 450) == .otherApp(menu[1]))  // below the menu: Claude's window
        // Freefall's own normal window (the HUD) is skipped too.
        #expect(hit([ScreenWindow(pid: Self.own, x: 0, y: 0, w: 1000, h: 1000), base], 300, 300) == .target)
    }

    @Test func theFirstWindowInFrontIsTheOneNamed() {
        let windows = [ScreenWindow(pid: 601, x: 100, y: 100, w: 100, h: 100, owner: "Notes"),
                       ScreenWindow(pid: Self.claude, x: 50, y: 50, w: 400, h: 400, owner: "Claude"),
                       ScreenWindow(pid: Self.brave, x: 0, y: 0, w: 1000, h: 1000, owner: "Brave Browser")]
        #expect(hit(windows, 150, 150) == .covered(by: windows[0]))
        #expect(hit(windows, 300, 300) == .covered(by: windows[1]))
    }

    @Test func withoutATargetTheAppInFrontIsReturned() {
        #expect(hit(Self.felipe, 675.5, 77.5, target: nil) == .otherApp(Self.felipe[2]))
        #expect(hit(Self.felipe, 100, 504, target: nil) == .otherApp(Self.felipe[3]))
        #expect(hit(Self.felipe, 500, 10, target: nil) == .noWindow)  // only the overlay and the menu bar there
    }

    @Test func secondaryDisplaysUseTheSameGlobalPoints() {
        // A display left of the main one has negative Quartz x.
        let windows = [ScreenWindow(pid: Self.claude, x: -900, y: 100, w: 400, h: 400, owner: "Claude"),
                       ScreenWindow(pid: Self.brave, x: -1920, y: 0, w: 1920, h: 1080, owner: "Brave Browser")]
        #expect(hit(windows, -100, 300) == .target)
        #expect(hit(windows, -700, 300) == .covered(by: windows[0]))
        #expect(hit(windows, 100, 300) == .noWindow)  // on the main display, where Brave has no window
    }
}
