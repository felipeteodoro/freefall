import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Felipe's Excalidraw tests after a permission reset: Accessibility was off
/// for Freefall, macOS dropped every posted click, key and drag without an
/// error, and each line still came back ok ("Dragged") while only Freefall's
/// overlay pointer moved. Now a line that would post input is refused with
/// `no_input_permission` and posts nothing; lines that post nothing still run.
@Suite struct InputPermissionTests {
    static let brave: pid_t = 990_101
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    /// Every line that plans input events.
    static let inputLines: [Command] = [
        .click(x: 100, y: 100, button: .left, count: 1), .double(x: 100, y: 100), .drag(x1: 100, y1: 100, x2: 400, y2: 300),
        .scroll(x: 100, y: 100, dx: 0, dy: 120), .move(x: 200, y: 200), .press(keys: ["r"]), .type(text: "hi"),
        .hold(key: "shift"), .holdMouse(button: .left),
    ]

    /// Background with Brave as the fixed target, filling the screen; AX finds nothing and counts its calls.
    func background(_ poster: RecordingPoster, asked: @escaping () -> Void = {}) -> Executor {
        let e = Executor(mode: .background, targetApp: "Brave Browser", poster: poster)
        e.isRegularApp = { _ in true }
        e.appPID = { $0 == "Brave Browser" ? Self.brave : nil }
        e.screenWindows = { [own = e.ownPID] in
            [ScreenWindow(pid: own, layer: 1000, x: 0, y: 0, w: 1000, h: 1000, owner: "Freefall"),
             ScreenWindow(pid: Self.brave, x: 0, y: 0, w: 1000, h: 1000, owner: "Brave Browser")]
        }
        e.axElementAt = { _, _ in asked(); return nil }
        return e
    }

    @Test func aRecordingPosterCanAlwaysPost() {
        for mode: InputMode in [.drive, .background, .dryRun, .guide] {
            #expect(Executor(mode: mode, poster: RecordingPoster()).canPostInput(), "\(mode)")
        }
    }

    /// The shipped app's executors get a real poster, and with it the real check
    /// (the macOS answer on this machine, whatever it is). Nothing is posted.
    @Test func theRealPosterAsksMacOS() {
        for mode: InputMode in [.drive, .background] {
            let e = Executor(mode: mode)
            #expect(e.poster is CGEventPoster && e.canPostInput() == CGEventPoster.canPost, "\(mode)")
        }
        for mode: InputMode in [.dryRun, .guide] {
            #expect(Executor(mode: mode).poster is RecordingPoster, "\(mode)")
        }
    }

    @Test func driveRefusesInputMacOSWouldDrop() {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, poster: poster)
        e.canPostInput = { false }
        for cmd in Self.inputLines {
            let out = e.execute(cmd, mapping: m)
            #expect(!out.ok && out.via == "none" && out.error == Executor.noInputPermission, "\(cmd)")
        }
        #expect(Executor.noInputPermission.hasPrefix("no_input_permission: "))
        #expect(poster.log.isEmpty && e.postedCount == 0 && e.held.isEmpty)
        // Lines that post nothing still run.
        for cmd: Command in [.wait(ms: 0), .say(text: "hi"), .done(text: "ok")] {
            #expect(e.execute(cmd, mapping: m).ok, "\(cmd)")
        }
    }

    @Test func backgroundRefusesBeforeAX() {
        let poster = RecordingPoster()
        var axCalls = 0
        let e = background(poster) { axCalls += 1 }
        e.canPostInput = { false }
        for cmd in Self.inputLines {
            let out = e.execute(cmd, mapping: m)
            #expect(!out.ok && out.via == "none" && out.error == Executor.noInputPermission, "\(cmd)")
        }
        #expect(poster.log.isEmpty && e.postedCount == 0 && e.held.isEmpty && axCalls == 0)
        #expect(e.lastPID == nil)  // no app was chosen for keys
        for cmd: Command in [.wait(ms: 0), .say(text: "hi"), .done(text: "ok")] {
            #expect(e.execute(cmd, mapping: m).ok, "\(cmd)")
        }
    }

    /// The permission is said first: with it off, a missing or covered target
    /// would only send the model around another refusal.
    @Test func backgroundSaysThePermissionBeforeAnyTargetCheck() {
        let poster = RecordingPoster()
        let missing = Executor(mode: .background, targetApp: "Not Running", poster: poster)
        missing.appPID = { _ in nil }
        missing.canPostInput = { false }
        #expect(missing.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m).error == Executor.noInputPermission)
        #expect(missing.execute(.press(keys: ["r"]), mapping: m).error == Executor.noInputPermission)
        missing.canPostInput = { true }
        #expect(missing.execute(.press(keys: ["r"]), mapping: m).error == "no_target_app")

        let covered = background(poster)
        covered.screenWindows = { [own = covered.ownPID] in
            [ScreenWindow(pid: own, layer: 1000, x: 0, y: 0, w: 1000, h: 1000, owner: "Freefall"),
             ScreenWindow(pid: 990_102, x: 0, y: 0, w: 1000, h: 1000, owner: "Claude"),
             ScreenWindow(pid: Self.brave, x: 0, y: 0, w: 1000, h: 1000, owner: "Brave Browser")]
        }
        covered.canPostInput = { false }
        #expect(covered.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m).error == Executor.noInputPermission)
        covered.canPostInput = { true }
        #expect(covered.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m).error?
            .hasPrefix("off_target_point") == true)
        #expect(poster.log.isEmpty)
    }

    @Test func withThePermissionTheSameLinesPost() {
        let poster = RecordingPoster()
        let e = background(poster)
        e.canPostInput = { true }
        let click = e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m)
        #expect(click.ok && click.via == "pid-events" && !poster.log.isEmpty)
        let d = Executor(mode: .drive, poster: RecordingPoster())
        let drag = d.execute(.drag(x1: 100, y1: 100, x2: 400, y2: 300), mapping: m)
        #expect(drag.ok && drag.via == "hid-events")
    }

    /// Checked on every line, not once: the user can switch Accessibility on mid-session.
    @Test func thePermissionIsReadOnEveryLine() {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, poster: poster)
        var allowed = false
        e.canPostInput = { allowed }
        #expect(e.execute(.press(keys: ["r"]), mapping: m).error == Executor.noInputPermission)
        allowed = true
        #expect(e.execute(.press(keys: ["r"]), mapping: m).ok && !poster.log.isEmpty)
    }
}
