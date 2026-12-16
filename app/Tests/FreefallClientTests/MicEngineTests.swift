import AVFoundation
import Testing
@testable import FreefallClient

/// The microphone hardware that fake engines read: what the default input and
/// each chosen device report, and how the next engine starts go.
final class FakeHardware {
    /// The default input's format.
    var format: AVAudioFormat
    var devices: [UInt32: AVAudioFormat] = [:]
    /// What every input node reports on its own output side, when that is
    /// stale (as after a Bluetooth profile switch); nil: the hardware format.
    var staleClient: AVAudioFormat?
    /// Errors for the next engine starts, in order. `whenStartFails` runs
    /// before each is thrown.
    var startFailures: [Error] = []
    var whenStartFails: (() -> Void)?
    private(set) var engines: [FakeEngine] = []
    /// What every engine did, in order ("tap 1", "start 2", "removeTap 1", "stop 1").
    var log: [String] = []
    /// Checks MicStreamer scheduled with `later`, not yet run.
    var checks: [() -> Void] = []

    init(_ format: AVAudioFormat) { self.format = format }

    func make() -> MicEngine {
        let e = FakeEngine(self, number: engines.count + 1)
        engines.append(e)
        return e
    }

    /// Runs the checks scheduled so far (they may schedule more).
    func runChecks() {
        let now = checks
        checks.removeAll()
        for c in now { c() }
    }

    func format(for device: UInt32?) -> AVAudioFormat { device.flatMap { devices[$0] } ?? format }
}

final class FakeInput: MicInput {
    unowned let engine: FakeEngine
    /// Every tap format installed, in order.
    var taps: [AVAudioFormat] = []
    var block: AVAudioNodeTapBlock?
    /// Installs on a bus that already had a tap (AVAudioEngine raises there).
    var doubleTaps = 0

    init(_ engine: FakeEngine) { self.engine = engine }

    func inputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { engine.hardware.format(for: engine.device) }
    func outputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { engine.hardware.staleClient ?? inputFormat(forBus: bus) }

    func installTap(onBus bus: AVAudioNodeBus, bufferSize: AVAudioFrameCount, format: AVAudioFormat?,
                    block tapBlock: @escaping AVAudioNodeTapBlock) {
        engine.hardware.log.append("tap \(engine.number)")
        if block != nil { doubleTaps += 1 }
        taps.append(format ?? outputFormat(forBus: bus))
        block = tapBlock
    }

    func removeTap(onBus bus: AVAudioNodeBus) {
        engine.hardware.log.append("removeTap \(engine.number)")
        block = nil
    }

    /// A buffer handed to the tap, as the engine does while running.
    func deliver(_ b: AVAudioPCMBuffer) { block?(b, AVAudioTime(hostTime: 0)) }
}

final class FakeEngine: MicEngine {
    let hardware: FakeHardware
    let number: Int
    lazy var input = FakeInput(self)
    var micInput: MicInput { input }
    var isRunning = false
    var device: UInt32?
    var starts = 0

    init(_ hardware: FakeHardware, number: Int = 0) {
        self.hardware = hardware
        self.number = number
    }

    func useDevice(_ id: UInt32) { device = id }

    func start() throws {
        starts += 1
        hardware.log.append("start \(number)")
        if !hardware.startFailures.isEmpty {
            let error = hardware.startFailures.removeFirst()
            hardware.whenStartFails?()
            throw error
        }
        isRunning = true
    }

    func stop() {
        hardware.log.append("stop \(number)")
        isRunning = false
    }
}

/// MicStreamer's engine handling, with fake engines: no audio device, tap or
/// permission prompt.
@Suite struct MicEngineTests {
    struct Failed: Error {}

    /// AirPods as a headset (A2DP) and in the call profile (HFP); an input
    /// mid-switch (0 Hz, 0 ch).
    static let a2dp = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2)!
    static let hfp = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!
    static let zero = AVAudioFormat()

    /// A streamer on fake engines: notices are handled at once, delayed
    /// checks wait in `hw.checks`, and nothing sleeps.
    func streamer(_ hw: FakeHardware) -> MicStreamer {
        let mic = MicStreamer()
        mic.makeEngine = hw.make
        mic.toMain = { $0() }
        mic.later = { [unowned hw] _, check in hw.checks.append(check) }
        mic.pause = { _ in }
        return mic
    }

    func sine(_ format: AVAudioFormat, seconds: Double) -> [AVAudioPCMBuffer] {
        let total = Int(format.sampleRate * seconds)
        var out: [AVAudioPCMBuffer] = []
        var i = 0
        while i < total {
            let n = min(1024, total - i)
            let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(n))!
            b.frameLength = AVAudioFrameCount(n)
            for ch in 0..<Int(format.channelCount) {
                for k in 0..<n { b.floatChannelData![ch][k] = 0.3 * Float(sin(2 * .pi * 220 * Double(i + k) / format.sampleRate)) }
            }
            out.append(b)
            i += n
        }
        return out
    }

    /// A change notice from the current engine, which the change stopped.
    @discardableResult
    func notice(_ mic: MicStreamer, _ hw: FakeHardware, to format: AVAudioFormat? = nil) throws -> FakeEngine {
        if let format { hw.format = format }
        let e = try #require(mic.engine as? FakeEngine)
        e.isRunning = false
        mic.configurationChanged(e)
        return e
    }

    func post(_ engine: FakeEngine) {
        NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: engine)
    }

    // MARK: start

    @Test func startTapsTheHardwareSideNotTheNodesOwnOutput() throws {
        // AirPods in the call profile: the hardware records 24 kHz mono while
        // the input node still reports the 48 kHz it saw before.
        let hw = FakeHardware(Self.hfp)
        hw.staleClient = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)
        let mic = streamer(hw)
        var chunks: [Data] = []
        var errors = 0
        mic.onChunk = { chunks.append($0) }
        mic.onError = { _ in errors += 1 }
        try mic.start()
        let engine = try #require(hw.engines.first)
        #expect(engine.input.taps.map(\.sampleRate) == [24_000])
        #expect(engine.input.taps.map(\.channelCount) == [1])
        #expect(engine.isRunning && mic.running)
        for b in sine(Self.hfp, seconds: 1) { engine.input.deliver(b) }
        #expect(chunks.count >= 23 && chunks.allSatisfy { $0.count == 1_920 })
        mic.stop()
        #expect(engine.input.block == nil && !engine.isRunning && mic.engine == nil && mic.observer == nil)
        #expect(errors == 0)  // stop() is not a failure
    }

    @Test func theChosenDeviceIsSetBeforeItsFormatIsRead() throws {
        let hw = FakeHardware(Self.a2dp)  // the default input
        hw.devices[7] = Self.hfp
        let mic = streamer(hw)
        mic.deviceID = 7
        try mic.start()
        let engine = try #require(hw.engines.first)
        #expect(engine.device == 7)
        #expect(engine.input.taps.map(\.sampleRate) == [24_000])
    }

    @Test func everyStartOpensANewEngineAndConverter() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        let firstConverter = try #require(mic.converter)
        mic.stop()
        try mic.start()  // the same format
        #expect(mic.converter !== firstConverter)
        mic.stop()
        hw.format = Self.hfp
        try mic.start()
        #expect(hw.engines.count == 3 && mic.engine === hw.engines[2])
        #expect(hw.engines[2].input.taps.map(\.sampleRate) == [24_000])
        #expect(!hw.engines[0].isRunning && hw.engines[0].input.block == nil)
    }

    @Test func startTriesANewEngineWhenTheHeadsetSwitchesProfileWhileStarting() throws {
        // The first press after a pause: starting moves AirPods from A2DP to
        // the call profile, and that start fails.
        let hw = FakeHardware(Self.a2dp)
        hw.startFailures = [Failed()]
        hw.whenStartFails = { [unowned hw] in hw.format = Self.hfp }
        let mic = streamer(hw)
        var notices = 0
        mic.toMain = { notices += 1; $0() }
        try mic.start()
        try #require(hw.engines.count == 2)
        let (first, second) = (hw.engines[0], hw.engines[1])
        #expect(first.starts == 1 && !first.isRunning && first.input.block == nil)  // closed
        #expect(first.input.taps.map(\.sampleRate) == [48_000])
        #expect(second.input.taps.map(\.sampleRate) == [24_000] && second.isRunning && mic.engine === second)
        #expect(mic.running && mic.tapped?.sampleRate == 24_000 && mic.converter?.inputFormat.sampleRate == 24_000)
        // Only the open engine is watched.
        post(first)
        #expect(notices == 0)
        post(second)
        #expect(notices == 1 && mic.running && mic.engine === second)
    }

    @Test func startGivesUpAfterTheSecondFailure() throws {
        let hw = FakeHardware(Self.hfp)
        hw.startFailures = [Failed(), Failed()]
        let mic = streamer(hw)
        var notices = 0
        mic.toMain = { notices += 1; $0() }
        #expect(throws: Failed.self) { try mic.start() }
        try #require(hw.engines.count == 2)
        for e in hw.engines {
            #expect(e.starts == 1 && e.input.block == nil && !e.isRunning && e.input.doubleTaps == 0)
            post(e)  // no observer is left behind
        }
        #expect(notices == 0)
        #expect(!mic.running && mic.engine == nil && mic.observer == nil)
        // The next press opens cleanly.
        try mic.start()
        #expect(mic.running && hw.engines.count == 3)
    }

    @Test func startLooksOnceMoreAfterAMomentAtZeroHz() throws {
        // Pressed again right after a release: the headset still switches back.
        let hw = FakeHardware(Self.zero)
        let mic = streamer(hw)
        var pauses = 0
        mic.pause = { [unowned hw] _ in pauses += 1; hw.format = Self.hfp }
        try mic.start()
        #expect(pauses == 1 && mic.running && mic.tapped?.sampleRate == 24_000)
        // An input that stays at 0 Hz still fails, after one look.
        mic.stop()
        hw.format = Self.zero
        mic.pause = { _ in pauses += 1 }
        #expect(throws: MicError.noInputFormat(sampleRate: 0, channels: 0)) { try mic.start() }
        #expect(pauses == 2 && !mic.running)
    }

    // MARK: Input changes while recording

    @Test func aNoticeThatChangesNothingIsNotARebuild() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        try mic.start()
        let engine = try #require(hw.engines.first)
        mic.configurationChanged(engine)  // still running: nothing to do
        #expect(engine.starts == 1 && mic.restarts.isEmpty)
        for _ in 0..<10 {
            engine.isRunning = false  // a change notice stops the engine
            mic.configurationChanged(engine)
            #expect(engine.isRunning)
        }
        #expect(mic.running && mic.rebuilds.isEmpty && mic.restarts.count == 10 && hw.engines.count == 1)
        #expect(engine.input.taps.count == 1)
    }

    @Test func sameFormatRestartsAreLimitedPerTimeWindow() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        var t = 0.0
        mic.now = { t }
        var errors: [MicError] = []
        mic.onError = { errors.append($0 as! MicError) }
        try mic.start()
        let engine = try #require(hw.engines.first)
        // One a second goes on for ever.
        for _ in 0..<100 {
            t += 1
            try notice(mic, hw)
        }
        #expect(mic.running && engine.isRunning && errors.isEmpty)
        // A burst of them ends the recording.
        t += 20
        for _ in 0..<MicStreamer.maxRestarts { try notice(mic, hw) }
        #expect(mic.running)
        try notice(mic, hw)
        #expect(!mic.running && !engine.isRunning && engine.input.block == nil)
        #expect(errors == [.unstableInput])
    }

    @Test func aNewFormatOpensAFreshEngineAndKeepsTheChunker() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        try mic.start()
        let first = try #require(hw.engines.first)
        let firstObserver = try #require(mic.observer)
        for b in sine(Self.a2dp, seconds: 0.25) { first.input.deliver(b) }
        let pending = mic.chunker.pending
        #expect(!pending.isEmpty)
        // The headset moves to its call profile mid-press.
        try notice(mic, hw, to: Self.hfp)
        try #require(hw.engines.count == 2)
        let second = hw.engines[1]
        #expect(mic.engine === second && mic.running && mic.rebuilds.count == 1)
        #expect(second.isRunning && second.input.taps.map(\.sampleRate) == [24_000])
        #expect(first.input.block == nil && !first.isRunning)  // the old engine is closed
        #expect(mic.observer != nil && mic.observer !== firstObserver)
        #expect(mic.chunker.pending == pending)
        // A late notice from the old engine changes nothing: it stays stopped.
        mic.configurationChanged(first)
        #expect(hw.engines.count == 2 && mic.engine === second && !first.isRunning && first.starts == 1)
        // The new engine's buffers keep coming out as 40 ms chunks.
        let before = chunks.count
        for b in sine(Self.hfp, seconds: 0.5) { second.input.deliver(b) }
        #expect(chunks.count - before >= 12 && chunks.allSatisfy { $0.count == 1_920 })
    }

    @Test func theOldEngineIsClosedBeforeTheNewOneTapsAndStarts() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        hw.log.removeAll()
        try notice(mic, hw, to: Self.hfp)
        #expect(hw.log == ["removeTap 1", "stop 1", "tap 2", "start 2"])
    }

    @Test func aRebuildInTheSameFormatKeepsTheConverter() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        let conv = try #require(mic.converter)
        hw.startFailures = [Failed()]  // restarting the stopped engine fails
        try notice(mic, hw)
        #expect(mic.running && hw.engines.count == 2 && mic.engine === hw.engines[1])
        #expect(mic.converter === conv && mic.rebuilds.count == 1)
    }

    @Test func aChannelCountChangeAloneIsARebuild() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        try mic.start()
        try notice(mic, hw, to: AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 2)!)
        #expect(hw.engines.count == 2 && hw.engines[1].input.taps.map(\.channelCount) == [2])
    }

    @Test func aMomentaryZeroFormatWaitsForTheNextNotice() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        let first = try #require(hw.engines.first)
        let observer = try #require(mic.observer)
        // Mid-switch the input reads 0 Hz, 0 ch: no new engine, nothing spent.
        try notice(mic, hw, to: Self.zero)
        #expect(mic.running && mic.engine === first && mic.observer === observer)
        #expect(hw.engines.count == 1 && mic.rebuilds.isEmpty && mic.waitingSince != nil)
        // It settles in the call profile and posts again.
        try notice(mic, hw, to: Self.hfp)
        let last = try #require(hw.engines.last)
        #expect(mic.running && mic.engine === last && last !== first && hw.engines.count == 2)
        #expect(last.isRunning && last.input.taps.map(\.sampleRate) == [24_000])
        #expect(first.input.block == nil && mic.observer !== observer)
        #expect(mic.rebuilds.count == 1 && mic.waitingSince == nil)
        // The wait's pending check finds nothing left to do.
        hw.runChecks()
        #expect(hw.engines.count == 2 && hw.checks.isEmpty)
    }

    @Test func aZeroFormatIsCheckedAgainWithoutANotice() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        try notice(mic, hw, to: Self.zero)
        try notice(mic, hw)  // another 0 Hz notice: still one check
        #expect(hw.checks.count == 1)
        hw.runChecks()  // still 0 Hz: look again later
        #expect(hw.checks.count == 1 && mic.running && hw.engines.count == 1)
        hw.format = Self.hfp  // settled, and no notice says so
        hw.runChecks()
        #expect(mic.running && hw.engines.count == 2 && mic.tapped?.sampleRate == 24_000)
        #expect(hw.checks.isEmpty && mic.waitingSince == nil)
    }

    @Test func anInputThatDoesNotComeBackEndsTheRecordingAndSaysSo() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var t = 0.0
        mic.now = { t }
        var tail = 0
        var errors: [MicError] = []
        mic.onChunk = { _ in tail += 1 }
        mic.onError = { errors.append($0 as! MicError) }
        try mic.start()
        let engine = try #require(hw.engines.first)
        engine.input.deliver(sine(Self.a2dp, seconds: 0.01)[0])
        try notice(mic, hw, to: Self.zero)
        var looks = 0
        while !hw.checks.isEmpty && looks < 100 {
            t += MicStreamer.recheckEvery
            hw.runChecks()
            looks += 1
        }
        #expect(looks == Int(MicStreamer.rebuildWindow / MicStreamer.recheckEvery))
        #expect(!mic.running && mic.engine == nil && engine.input.block == nil)
        #expect(errors == [.noInputFormat(sampleRate: 0, channels: 0)])
        #expect(tail == 1)  // the 10 ms held back was sent
    }

    @Test func aDeviceBackInTheSameFormatRestartsTheEngine() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        try mic.start()
        let engine = try #require(hw.engines.first)
        try notice(mic, hw, to: Self.zero)
        try notice(mic, hw, to: Self.hfp)
        #expect(mic.running && mic.engine === engine && engine.isRunning && engine.input.taps.count == 1)
        #expect(mic.rebuilds.isEmpty && mic.restarts.count == 1)
    }

    @Test func rebuildsAreLimitedPerTimeWindow() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var t = 100.0
        mic.now = { t }
        var tail = 0
        var errors: [MicError] = []
        mic.onChunk = { _ in tail += 1 }
        mic.onError = { errors.append($0 as! MicError) }
        try mic.start()
        func change() throws { try notice(mic, hw, to: hw.format.sampleRate == 48_000 ? Self.hfp : Self.a2dp) }
        // A long Live session: a change every 3 s never runs out of rebuilds.
        for _ in 0..<12 {
            t += 3
            try change()
            #expect(mic.running)
        }
        #expect(hw.engines.count == 13)
        // A device flapping within a second: four rebuilds, then the
        // recording ends cleanly with the audio so far sent.
        t += 20
        for _ in 0..<MicStreamer.maxRebuilds {
            t += 0.2
            try change()
            #expect(mic.running)
        }
        let current = try #require(mic.engine as? FakeEngine)
        current.input.deliver(sine(current.input.taps[0], seconds: 0.01)[0])
        t += 0.2
        try change()
        #expect(!mic.running && mic.engine == nil && !current.isRunning && current.input.block == nil)
        #expect(tail == 1)  // the 10 ms held back was flushed
        #expect(errors == [.unstableInput])
    }

    @Test(arguments: [true, false])
    func aFreshPressIsNotEndedByEarlierPresses(_ zeroFirst: Bool) throws {
        // AirPods switch to the call profile at the start of every press, and
        // back after the release. Earlier presses' rebuilds must not count.
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var t = 0.0
        mic.now = { t }
        for _ in 0..<(zeroFirst ? 2 : 4) {
            try mic.start()
            t += 0.5
            if zeroFirst { try notice(mic, hw, to: Self.zero) }
            try notice(mic, hw, to: Self.hfp)
            #expect(mic.running)
            t += 0.5
            mic.stop()
            hw.format = Self.a2dp
            t += 1
        }
        // One more press, well within 10 s of the first.
        try mic.start()
        t += 0.5
        try notice(mic, hw, to: Self.hfp)
        #expect(mic.running && mic.rebuilds.count == 1)
    }

    @Test func aRebuildThatCannotStartClosesEveryEngineAndSaysSo() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var tail = 0
        var errors = 0
        mic.onChunk = { _ in tail += 1 }
        mic.onError = { _ in errors += 1 }
        try mic.start()
        let first = try #require(hw.engines.first)
        first.input.deliver(sine(Self.a2dp, seconds: 0.01)[0])
        hw.startFailures = [Failed(), Failed()]
        try notice(mic, hw, to: Self.hfp)
        #expect(!mic.running && mic.engine == nil && mic.observer == nil)
        #expect(hw.engines.count == 3)
        for e in hw.engines { #expect(e.input.block == nil && !e.isRunning && e.input.doubleTaps == 0) }
        #expect(tail == 1 && errors == 1)
    }

    @Test func aStreamerDroppedWhileRecordingIsFreedAndClosesItsEngine() throws {
        let hw = FakeHardware(Self.hfp)
        weak var weakMic: MicStreamer?
        do {
            let mic = streamer(hw)
            try mic.start()
            weakMic = mic
        }
        #expect(weakMic == nil)
        #expect(hw.engines[0].input.block == nil && !hw.engines[0].isRunning)
    }

    @Test func chunksStayContinuousAcrossAMidPressRebuild() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        try mic.start()
        let first = try #require(hw.engines.first)
        for b in sine(Self.a2dp, seconds: 0.5) { first.input.deliver(b) }
        try notice(mic, hw, to: Self.zero)
        try notice(mic, hw, to: Self.hfp)
        let second = try #require(mic.engine as? FakeEngine)
        #expect(second !== first)
        for b in sine(Self.hfp, seconds: 0.5) { second.input.deliver(b) }
        mic.stop()
        #expect(chunks.dropLast().allSatisfy { $0.count == 1_920 })
        let samples = chunks.reduce(0) { $0 + $1.count } / 2
        #expect(samples > 24_000 - 1_920 && samples <= 24_000)  // ~1 s at 24 kHz
    }

    // MARK: Threads

    final class Box: @unchecked Sendable {
        let lock = NSLock()
        var count = 0
        var ran = false
        var stack: [String] = []
        func add() { lock.lock(); count += 1; lock.unlock() }
        var value: Int { lock.lock(); defer { lock.unlock() }; return count }
    }

    @Test func aBufferWaitsWhileTheMainThreadHoldsTheConverter() throws {
        // handle() runs on the tap's thread; a rebuild or stop() on the main
        // thread swaps the converter and flushes the chunker under the lock.
        nonisolated(unsafe) let mic = MicStreamer()
        let box = Box()
        mic.onChunk = { _ in box.add() }
        nonisolated(unsafe) let buffers = sine(Self.a2dp, seconds: 0.1)
        let done = DispatchSemaphore(value: 0)
        mic.lock.lock()
        DispatchQueue.global().async {
            for b in buffers { mic.handle(b) }
            done.signal()
        }
        Thread.sleep(forTimeInterval: 0.1)
        #expect(box.value == 0)
        mic.lock.unlock()
        done.wait()
        #expect(box.value >= 2)
    }

    @MainActor @Test func noticesRunFromTheRunLoopNotADispatchBlock() async throws {
        // libdispatch ends the app on an Objective-C exception in its blocks;
        // AppKit's run loop catches it.
        let box = Box()
        DispatchQueue.global().async {
            MicStreamer.onMainRunLoop {
                box.stack = Thread.callStackSymbols
                box.ran = true
            }
        }
        var waited = 0
        while !box.ran && waited < 200 {
            try await Task.sleep(nanoseconds: 10_000_000)
            waited += 1
        }
        try #require(box.ran)
        #expect(box.stack.contains { $0.contains("__CFRUNLOOP_IS_CALLING_OUT_TO_A_BLOCK__") })
        #expect(!box.stack.contains { $0.contains("_dispatch_client_callout") })
    }

    @MainActor @Test func aPostedNoticeReachesTheStreamerOnTheMainRunLoop() async throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        mic.toMain = MicStreamer.onMainRunLoop  // the app's path
        try mic.start()
        let first = try #require(hw.engines.first)
        hw.format = Self.hfp
        first.isRunning = false
        nonisolated(unsafe) let obj: AnyObject = first
        DispatchQueue.global().async { NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: obj) }
        var waited = 0
        while hw.engines.count < 2 && waited < 200 {
            try await Task.sleep(nanoseconds: 10_000_000)
            waited += 1
        }
        #expect(hw.engines.count == 2 && mic.engine === hw.engines[1] && first.input.block == nil)
        // Neither an unrelated engine's notice nor the old engine's does anything.
        NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: FakeEngine(hw))
        hw.format = Self.a2dp
        post(first)
        try await Task.sleep(nanoseconds: 100_000_000)
        #expect(hw.engines.count == 2 && mic.engine === hw.engines[1] && mic.rebuilds.count == 1)
        mic.stop()
    }
}
