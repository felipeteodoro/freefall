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

    init(_ format: AVAudioFormat) { self.format = format }

    func make() -> MicEngine {
        let e = FakeEngine(self)
        engines.append(e)
        return e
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
        if block != nil { doubleTaps += 1 }
        taps.append(format ?? outputFormat(forBus: bus))
        block = tapBlock
    }

    func removeTap(onBus bus: AVAudioNodeBus) { block = nil }

    /// A buffer handed to the tap, as the engine does while running.
    func deliver(_ b: AVAudioPCMBuffer) { block?(b, AVAudioTime(hostTime: 0)) }
}

final class FakeEngine: MicEngine {
    let hardware: FakeHardware
    lazy var input = FakeInput(self)
    var micInput: MicInput { input }
    var isRunning = false
    var device: UInt32?
    var starts = 0

    init(_ hardware: FakeHardware) { self.hardware = hardware }

    func useDevice(_ id: UInt32) { device = id }

    func start() throws {
        starts += 1
        if !hardware.startFailures.isEmpty {
            let error = hardware.startFailures.removeFirst()
            hardware.whenStartFails?()
            throw error
        }
        isRunning = true
    }

    func stop() { isRunning = false }
}

/// MicStreamer's engine handling, with fake engines: no audio device, tap or
/// permission prompt.
@Suite struct MicEngineTests {
    struct Failed: Error {}

    /// AirPods as a headset (A2DP) and in the call profile (HFP).
    static let a2dp = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2)!
    static let hfp = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!

    func streamer(_ hw: FakeHardware) -> MicStreamer {
        let mic = MicStreamer()
        mic.makeEngine = hw.make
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

    // MARK: start

    @Test func startTapsTheHardwareSideNotTheNodesOwnOutput() throws {
        // AirPods in the call profile: the hardware records 24 kHz mono while
        // the input node still reports the 48 kHz it saw before.
        let hw = FakeHardware(Self.hfp)
        hw.staleClient = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)
        let mic = streamer(hw)
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        try mic.start()
        let engine = try #require(hw.engines.first)
        #expect(engine.input.taps.map(\.sampleRate) == [24_000])
        #expect(engine.input.taps.map(\.channelCount) == [1])
        #expect(engine.isRunning && mic.running)
        for b in sine(Self.hfp, seconds: 1) { engine.input.deliver(b) }
        #expect(chunks.count >= 23 && chunks.allSatisfy { $0.count == 1_920 })
        mic.stop()
        #expect(engine.input.block == nil && !engine.isRunning && mic.engine == nil && mic.observer == nil)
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

    @Test func everyStartOpensANewEngine() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        mic.stop()
        hw.format = Self.hfp
        try mic.start()
        #expect(hw.engines.count == 2 && mic.engine === hw.engines[1])
        #expect(hw.engines[1].input.taps.map(\.sampleRate) == [24_000])
        #expect(!hw.engines[0].isRunning && hw.engines[0].input.block == nil)
    }

    @Test func startTriesAgainWhenTheHeadsetSwitchesProfileWhileStarting() throws {
        // The first press after a pause: starting moves AirPods from A2DP to
        // the call profile, and that start fails.
        let hw = FakeHardware(Self.a2dp)
        hw.startFailures = [Failed()]
        hw.whenStartFails = { [unowned hw] in hw.format = Self.hfp }
        let mic = streamer(hw)
        try mic.start()
        let engine = try #require(hw.engines.first)
        #expect(hw.engines.count == 1 && engine.starts == 2 && engine.isRunning && mic.running)
        #expect(engine.input.taps.map(\.sampleRate) == [48_000, 24_000] && engine.input.doubleTaps == 0)
        #expect(mic.tapped?.sampleRate == 24_000 && mic.converter?.inputFormat.sampleRate == 24_000)
    }

    @Test func startGivesUpAfterTheSecondFailure() throws {
        let hw = FakeHardware(Self.hfp)
        hw.startFailures = [Failed(), Failed()]
        let mic = streamer(hw)
        #expect(throws: Failed.self) { try mic.start() }
        let engine = try #require(hw.engines.first)
        #expect(engine.starts == 2 && engine.input.block == nil && engine.input.doubleTaps == 0)
        #expect(!mic.running && mic.engine == nil && mic.observer == nil)
        // The next press opens cleanly.
        try mic.start()
        #expect(mic.running && hw.engines.count == 2)
    }

    // MARK: Input changes while recording

    @Test func aNoticeThatChangesNothingIsNotARebuild() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        try mic.start()
        let engine = try #require(hw.engines.first)
        for _ in 0..<10 {
            engine.isRunning = false  // a change notice stops the engine
            mic.configurationChanged(engine)
            #expect(engine.isRunning)
        }
        #expect(mic.running && mic.rebuilds.isEmpty && hw.engines.count == 1)
        #expect(engine.input.taps.count == 1)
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
        hw.format = Self.hfp
        first.isRunning = false
        mic.configurationChanged(first)
        try #require(hw.engines.count == 2)
        let second = hw.engines[1]
        #expect(mic.engine === second && mic.running && mic.rebuilds.count == 1)
        #expect(second.isRunning && second.input.taps.map(\.sampleRate) == [24_000])
        #expect(first.input.block == nil && !first.isRunning)  // the old engine is closed
        #expect(mic.observer != nil && mic.observer !== firstObserver)
        #expect(mic.chunker.pending == pending)
        // A late notice from the old engine changes nothing.
        mic.configurationChanged(first)
        #expect(hw.engines.count == 2 && mic.engine === second)
        // The new engine's buffers keep coming out as 40 ms chunks.
        let before = chunks.count
        for b in sine(Self.hfp, seconds: 0.5) { second.input.deliver(b) }
        #expect(chunks.count - before >= 12 && chunks.allSatisfy { $0.count == 1_920 })
    }

    @Test func aMomentaryZeroFormatWaitsForTheNextNotice() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        try mic.start()
        let first = try #require(hw.engines.first)
        let observer = try #require(mic.observer)
        // Mid-switch the input reads 0 Hz, 0 ch.
        hw.format = AVAudioFormat()
        first.isRunning = false
        mic.configurationChanged(first)
        #expect(mic.running && mic.engine === first && mic.observer === observer)
        // It settles in the call profile and posts again.
        hw.format = Self.hfp
        mic.configurationChanged(first)
        let last = try #require(hw.engines.last)
        #expect(mic.running && mic.engine === last && last !== first)
        #expect(last.isRunning && last.input.taps.map(\.sampleRate) == [24_000])
        #expect(first.input.block == nil && mic.observer !== observer)
        #expect(mic.rebuilds.count == 2)  // the wait counts toward the limit
    }

    @Test func aDeviceBackInTheSameFormatRestartsTheEngine() throws {
        let hw = FakeHardware(Self.hfp)
        let mic = streamer(hw)
        try mic.start()
        let engine = try #require(hw.engines.first)
        hw.format = AVAudioFormat()
        engine.isRunning = false
        mic.configurationChanged(engine)
        hw.format = Self.hfp
        mic.configurationChanged(engine)
        #expect(mic.running && mic.engine === engine && engine.isRunning && engine.input.taps.count == 1)
        #expect(mic.rebuilds.count == 1)
    }

    @Test func rebuildsAreLimitedPerTimeWindow() throws {
        let hw = FakeHardware(Self.a2dp)
        let mic = streamer(hw)
        var t = 100.0
        mic.now = { t }
        var tail = 0
        mic.onChunk = { _ in tail += 1 }
        try mic.start()
        func change() throws {
            hw.format = hw.format.sampleRate == 48_000 ? Self.hfp : Self.a2dp
            let engine = try #require(mic.engine as? FakeEngine)
            engine.isRunning = false
            mic.configurationChanged(engine)
        }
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
    }
}
