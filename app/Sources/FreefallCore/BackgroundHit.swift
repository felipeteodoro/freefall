import Foundation

/// One on-screen window as CGWindowListCopyWindowInfo lists it (front to
/// back, every layer), in Quartz global points.
public struct ScreenWindow: Equatable, Sendable {
    public var pid: Int32
    /// kCGWindowLayer: 0 for normal app windows; the menu bar, status items,
    /// the Dock, banners, popup menus and shields sit on other layers.
    public var layer: Int
    public var x, y, w, h: Double
    public var alpha: Double
    /// kCGWindowOwnerName, when known.
    public var owner: String?

    public init(pid: Int32, layer: Int = 0, x: Double, y: Double, w: Double, h: Double, alpha: Double = 1,
                owner: String? = nil) {
        self.pid = pid
        self.layer = layer
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.alpha = alpha
        self.owner = owner
    }

    public func contains(_ px: Double, _ py: Double) -> Bool { px >= x && px < x + w && py >= y && py < y + h }
}

/// What is at one global point, as seen by one app.
public enum PointHit: Equatable, Sendable {
    /// The app's window is the one in front there.
    case target
    /// The app has a window there, but another app's window is in front of it.
    case covered(by: ScreenWindow)
    /// Another app's window is there, and none of the app's.
    case otherApp(ScreenWindow)
    /// No app window is there: the desktop, the menu bar, the Dock, a gap.
    case noWindow
}

/// Background mode posts pointer events straight to one app's process
/// (CGEventPostToPid) and the call succeeds whatever is on screen there,
/// but a click, drag or scroll only reliably acts where that app's window
/// is the one in front. In Felipe's test Brave sat behind the Claude
/// window; the model aimed at Excalidraw's toolbar, which the screenshot
/// did not show, every click and drag reported ok, and nothing was drawn.
/// Pure, so the decision is testable with fake window lists; the executor
/// feeds it CGWindowListCopyWindowInfo.
public enum BackgroundHit {
    /// What a pointer event for `target` at (x, y) would reach. `windows`
    /// front to back. Skipped: Freefall's own windows (`own`: the overlay,
    /// the pill, the pointer), transparent ones, and other apps' windows
    /// on any layer but 0 (the menu bar, status items, the Dock, banners,
    /// shields). The target's own windows count on every layer, so its open
    /// menu or popover passes. `target` nil: the app in front at the point
    /// (`.otherApp`), or `.noWindow`.
    ///
    /// Known gap, as before this check: another app's window on a layer
    /// other than 0 (a floating panel, picture in picture, Spotlight, a
    /// privacy prompt) is skipped, so a point under one still counts as the
    /// target's and the event goes out to a spot the user cannot see.
    public static func check(_ windows: [ScreenWindow], x: Double, y: Double, target: Int32?, own: Int32) -> PointHit {
        var front: ScreenWindow?
        for w in windows where w.pid != own && w.alpha > 0 && w.contains(x, y) {
            if let target, w.pid == target { return front.map { .covered(by: $0) } ?? .target }
            if w.layer == 0 && front == nil { front = w }
        }
        return front.map { .otherApp($0) } ?? .noWindow
    }
}
