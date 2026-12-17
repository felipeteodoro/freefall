import AudioToolbox
import AVFoundation
import Combine
import Foundation

/// Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples.
public final class PCMConverter {
    public static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!
    let converter: AVAudioConverter
    /// The format this converter reads.
    var inputFormat: AVAudioFormat { converter.inputFormat }

    /// Whether this converter reads `format`: the same rate, channel count and
    /// sample layout. A different channel layout object alone needs no new
    /// converter (a new one would drop the resampler's held-back samples).
    func reads(_ format: AVAudioFormat) -> Bool {
        let f = converter.inputFormat
        return f.sampleRate == format.sampleRate && f.channelCount == format.channelCount
            && f.commonFormat == format.commonFormat && f.isInterleaved == format.isInterleaved
    }

    public init?(from input: AVAudioFormat) {
        guard let c = AVAudioConverter(from: input, to: Self.outputFormat) else { return nil }
        // Mono from more than one channel: take the first input channel. The
        // converter does that by itself only for plain stereo (the output is
        // the same sample for sample). For a discrete or unlabelled layout
        // (DiscreteInOrder|N, Unknown|N), headphones, or more than two
        // channels with or without speaker positions, it returns full
        // buffers of zeros instead.
        if input.channelCount > 1 { c.channelMap = [0] }
        converter = c
    }

    public func convert(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return [] }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard err == nil, let p = out.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(out.frameLength)))
    }
}

/// Collects samples and emits fixed-size chunks (default 40 ms at 24 kHz).
public struct PCMChunker {
    public let samplesPerChunk: Int
    var pending: [Int16] = []

    public init(chunkMs: Int = 40, sampleRate: Int = 24_000) {
        precondition((20...40).contains(chunkMs), "chunks are 20-40 ms")
        samplesPerChunk = sampleRate * chunkMs / 1000
    }

    /// Little-endian PCM16 chunks ready to send.
    public mutating func push(_ samples: [Int16]) -> [Data] {
        pending += samples
        var out: [Data] = []
        while pending.count >= samplesPerChunk {
            let chunk = pending.prefix(samplesPerChunk)
            pending.removeFirst(samplesPerChunk)
            out.append(Self.littleEndian(Array(chunk)))
        }
        return out
    }

    public mutating func flush() -> Data? {
        guard !pending.isEmpty else { return nil }
        defer { pending.removeAll() }
        return Self.littleEndian(pending)
    }

    public static func littleEndian(_ s: [Int16]) -> Data {
        var d = Data(capacity: s.count * 2)
        for v in s {
            let u = UInt16(bitPattern: v)
            d.append(UInt8(u & 0xFF))
            d.append(UInt8(u >> 8))
        }
        return d
    }
}

/// RMS level in 0...1 (dBFS -50...0 mapped linearly), drives the listening rings.
public enum AudioLevel {
    public static func rms(_ s: [Int16]) -> Double {
        guard !s.isEmpty else { return 0 }
        var sum = 0.0
        for v in s { let f = Double(v) / 32768; sum += f * f }
        return (sum / Double(s.count)).squareRoot()
    }

    public static func level(_ s: [Int16]) -> Double {
        let r = rms(s)
        guard r > 0 else { return 0 }
        let db = 20 * log10(r)
        return min(1, max(0, (db + 50) / 50))
    }
}

/// Request access without opening an audio stream.
@MainActor
public final class MicrophonePermission: ObservableObject {
    @Published public private(set) var status: AVAuthorizationStatus
    @Published public private(set) var requesting = false
    private let readStatus: () -> AVAuthorizationStatus
    private let request: () async -> Bool

    public convenience init() {
        self.init(readStatus: { MicStreamer.permission },
                  request: { await AVCaptureDevice.requestAccess(for: .audio) })
    }

    init(readStatus: @escaping () -> AVAuthorizationStatus, request: @escaping () async -> Bool) {
        self.readStatus = readStatus
        self.request = request
        status = readStatus()
    }

    public func refresh() {
        let current = readStatus()
        if current != status { status = current }
    }

    public func resolve(openSettings: () -> Void) async {
        guard !requesting else { return }
        refresh()
        guard status == .notDetermined else {
            openSettings()
            return
        }
        requesting = true
        defer { requesting = false }
        _ = await request()
        refresh()
    }
}

/// Why the microphone did not open, or stopped.
public enum MicError: Error, Equatable, CustomStringConvertible {
    /// The input reports no usable format (0 Hz or 0 channels): no input
    /// device at all, or one that vanished or is still switching profiles.
    case noInputFormat(sampleRate: Double, channels: UInt32)
    /// No converter to 24 kHz PCM16 exists for this input format.
    case unsupportedFormat(String)
    /// The input kept changing format while recording.
    case unstableInput

    public var description: String {
        switch self {
        case let .noInputFormat(rate, channels): return "no usable input format (\(rate) Hz, \(channels) ch)"
        case let .unsupportedFormat(f): return "cannot convert \(f) to 24 kHz PCM16"
        case .unstableInput: return "the input kept changing format"
        }
    }
}

/// The parts of an `AVAudioInputNode` that MicStreamer uses. Tests use a fake
/// whose hardware side and node side disagree, as they do after a Bluetooth
/// headset switches to its call profile.
protocol MicInput: AnyObject {
    func inputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat
    func outputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat
    func installTap(onBus bus: AVAudioNodeBus, bufferSize: AVAudioFrameCount, format: AVAudioFormat?,
                    block tapBlock: @escaping AVAudioNodeTapBlock)
    func removeTap(onBus bus: AVAudioNodeBus)
}

extension AVAudioInputNode: MicInput {}

/// The parts of an `AVAudioEngine` that MicStreamer uses.
protocol MicEngine: AnyObject {
    var micInput: MicInput { get }
    var isRunning: Bool { get }
    /// Record from this Core Audio device instead of the system default.
    func useDevice(_ id: UInt32)
    func start() throws
    func stop()
}

/// The microphone stream `AppState` drives. `MicStreamer` is the real one;
/// tests substitute a fake that records calls and feeds synthetic PCM.
public protocol MicrophoneStreaming: AnyObject {
    var onChunk: ((Data) -> Void)? { get set }
    var onLevel: ((Double) -> Void)? { get set }
    var deviceID: UInt32? { get set }
    /// Called on the main thread when the stream stops by itself while
    /// recording (not for `stop()`). A stream that never does keeps the default.
    var onError: ((Error) -> Void)? { get set }
    /// True while the input is still settling and no audio can come yet
    /// (a headset switching profiles); `stop()` ends the wait.
    var waitingForInput: Bool { get }
    func start() throws
    func stop()
}

/// Defaults for a stream that never stops by itself and never waits for
/// its input (the tests' fakes).
extension MicrophoneStreaming {
    public var onError: ((Error) -> Void)? {
        get { nil }
        set {}  // nothing would call it
    }
    public var waitingForInput: Bool { false }
}

extension AVAudioEngine: MicEngine {
    var micInput: MicInput { inputNode }

    func useDevice(_ id: UInt32) {
        guard let unit = inputNode.audioUnit else { return }
        var id = id
        // A device that vanished since Settings listed it: keep the default.
        _ = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                 &id, UInt32(MemoryLayout<UInt32>.size))
    }
}

/// Microphone -> 24 kHz mono PCM16 chunks. Starting it opens the mic (and may
/// prompt for permission); nothing starts it until the user holds the talk key.
/// Call `start` and `stop` on the main thread.
public final class MicStreamer: MicrophoneStreaming {
    /// A new engine for every start and every rebuild. A reused engine keeps
    /// the input format it saw first; after a Bluetooth headset switches to
    /// its call profile (AirPods: 24 kHz) a tap in that old format raises an
    /// Objective-C exception, which Swift cannot catch, and no audio is recorded.
    var engine: MicEngine?
    var observer: NSObjectProtocol?
    /// The format the tap on `engine` records in.
    var tapped: AVAudioFormat?
    /// `converter` and `chunker` are shared by the tap's thread (`handle`)
    /// and the main thread (start, rebuild, stop): only touch them under `lock`.
    var converter: PCMConverter?
    var chunker = PCMChunker()
    let lock = NSLock()
    /// Under `lock`: changes when a tap is closed (stop, rebuild). Each tap
    /// hands its own over with every buffer, and a buffer from a closed tap
    /// is dropped instead of landing after the tail or in the next recording.
    var generation = 0
    /// When this recording's recent rebuilds (new engines) and restarts
    /// (same engine, same format) happened, in `now()` seconds.
    var rebuilds: [TimeInterval] = []
    var restarts: [TimeInterval] = []
    /// More rebuilds or restarts than these within `rebuildWindow` end the
    /// recording instead of looping. A window, so a long Live session does
    /// not run out; cleared on each start, so earlier presses do not count.
    static let maxRebuilds = 4
    static let maxRestarts = 20
    static let rebuildWindow: TimeInterval = 10
    /// While the input reads 0 Hz: when that began. It is checked again every
    /// `recheckEvery` until it has a format, or `waitLimit` has passed:
    /// `rebuildWindow` while recording, `startWait` when it read 0 Hz at start.
    var waitingSince: TimeInterval?
    var waitLimit: TimeInterval = 0
    /// Changes whenever a wait begins or ends, so an old wait's checks stop.
    var waitID = 0
    static let recheckEvery: TimeInterval = 0.25
    static let startWait: TimeInterval = 3
    /// Makes each engine (a fake in tests).
    var makeEngine: () -> MicEngine = { AVAudioEngine() }
    /// A monotonic clock in seconds (set by tests).
    var now: () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }
    /// Moves a change notice to the main thread (tests run it in place).
    var toMain: (@escaping () -> Void) -> Void = MicStreamer.onMainRunLoop
    /// Runs a check on the main thread after a delay (tests run it by hand).
    var later: (TimeInterval, @escaping () -> Void) -> Void = MicStreamer.onMainRunLoop(after:_:)
    public var onChunk: ((Data) -> Void)?
    public var onLevel: ((Double) -> Void)?
    /// Called on the main thread when the streamer stops by itself while
    /// recording (the input kept changing, did not come back, or could not
    /// be opened again), after the audio so far was sent. Not called for `stop()`.
    public var onError: ((Error) -> Void)?
    public private(set) var running = false
    /// True while the input reads 0 Hz and the streamer waits for it to
    /// settle (no audio comes meanwhile).
    public var waitingForInput: Bool { waitingSince != nil }
    /// Core Audio device to open; nil = the system default input.
    public var deviceID: UInt32?

    public init() {}

    deinit { close(engine, observer) }

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    /// The format to tap the input with: the hardware's own sample rate and
    /// channels, as deinterleaved Float32 (the engine's standard format). The
    /// input node does not resample, and a tap at another rate raises an
    /// exception Swift cannot catch, so a format no device delivers (0 Hz, 0
    /// channels) throws here instead. PCMConverter resamples any rate to 24 kHz.
    public static func tapFormat(sampleRate: Double, channels: AVAudioChannelCount,
                                 layout: AVAudioChannelLayout? = nil) throws -> AVAudioFormat {
        guard usable(sampleRate: sampleRate, channels: channels) else {
            throw MicError.noInputFormat(sampleRate: sampleRate, channels: channels)
        }
        if let layout, layout.channelCount == channels {
            return AVAudioFormat(standardFormatWithSampleRate: sampleRate, channelLayout: layout)
        }
        if channels <= 2, let f = AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: channels) { return f }
        // More than two channels need a layout: number them in order (PCMConverter keeps the first).
        guard let discrete = AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_DiscreteInOrder | channels) else {
            throw MicError.unsupportedFormat("\(channels) channels")
        }
        return AVAudioFormat(standardFormatWithSampleRate: sampleRate, channelLayout: discrete)
    }

    /// Whether a device can deliver this: not 0 Hz or 0 channels.
    static func usable(sampleRate: Double, channels: AVAudioChannelCount) -> Bool {
        sampleRate.isFinite && sampleRate > 0 && channels > 0
    }

    /// `tapFormat` for the format the input hardware reports.
    public static func tapFormat(hardware: AVAudioFormat) throws -> AVAudioFormat {
        try tapFormat(sampleRate: hardware.sampleRate, channels: hardware.channelCount, layout: hardware.channelLayout)
    }

    /// `tapFormat` for an input node, read from its hardware side
    /// (`inputFormat`). The node's own output side can still describe an
    /// earlier device or profile (48 kHz while AirPods record at 24 kHz), and
    /// a tap in that format records nothing.
    static func tapFormat(for input: MicInput) throws -> AVAudioFormat {
        try tapFormat(hardware: input.inputFormat(forBus: 0))
    }

    /// Whether a tap in `tap` still fits `hardware`: the same rate and channels.
    static func fits(_ tap: AVAudioFormat, _ hardware: AVAudioFormat) -> Bool {
        tap.sampleRate == hardware.sampleRate && tap.channelCount == hardware.channelCount
    }

    static func describe(_ f: AVAudioFormat) -> String { "\(Int(f.sampleRate)) Hz \(f.channelCount) ch" }

    public func start() throws {
        guard !running else { return }
        // Each press gets the whole budget: AirPods switch profile at the
        // start of a press, and earlier presses must not end this one.
        rebuilds.removeAll()
        restarts.removeAll()
        locked { chunker = PCMChunker() }  // nothing carried over from an earlier press
        let engine = prepare()
        do {
            let format = try Self.tapFormat(for: engine.micInput)
            try launch(engine, format, newConverter: true, orWait: Self.startWait)
        } catch MicError.noInputFormat(let rate, let channels) {
            // Pressed again while a headset still switches profiles: the
            // input reads 0 Hz for a moment. Wait for it without blocking
            // this thread; `onError` if it does not settle within `startWait`.
            NSLog("Freefall: microphone input reads %@ Hz %@ ch at start; waiting for it to settle", "\(rate)", "\(channels)")
            park(engine, for: Self.startWait)
        }
        running = true
    }

    public func stop() {
        guard running else { return }
        endWait()
        close(engine, observer)
        engine = nil
        observer = nil
        tapped = nil
        running = false
        // From here on a buffer the closed tap still hands over is dropped.
        let tail = locked { () -> Data? in
            generation &+= 1
            return chunker.flush()
        }
        if let tail { onChunk?(tail) }
    }

    /// Ends a recording the streamer cannot keep going (the audio so far is
    /// still sent) and tells the app through `onError`.
    func fail(_ error: Error) {
        NSLog("Freefall: microphone stopped after an input change: %@", "\(error)")
        stop()
        onError?(error)
    }

    /// An engine that would not start; it is already closed.
    struct StartFailed: Error { let error: Error }

    /// A new engine on the chosen device. The device is chosen first: the
    /// format read from the engine afterwards must be that device's own.
    func prepare() -> MicEngine {
        let engine = makeEngine()
        if let deviceID { engine.useDevice(deviceID) }
        return engine
    }

    /// Taps `engine` in `format` and starts it; `start` and every rebuild
    /// come through here. If it does not start (a Bluetooth headset can move
    /// from A2DP to its call profile meanwhile), it is closed and one more
    /// new engine is opened at the format the hardware reports then; if that
    /// reads 0 Hz, it waits up to `limit` for it. On success the engine, its
    /// observer and tap format are the current ones.
    func launch(_ engine: MicEngine, _ format: AVAudioFormat, newConverter: Bool, orWait limit: TimeInterval) throws {
        do {
            try run(engine, format, newConverter: newConverter)
        } catch let failed as StartFailed {
            NSLog("Freefall: microphone did not start (%@), trying a new engine", "\(failed.error)")
            let again = prepare()
            let format: AVAudioFormat
            do {
                format = try Self.tapFormat(for: again.micInput)
            } catch MicError.noInputFormat {
                park(again, for: limit)
                return
            }
            do {
                try run(again, format, newConverter: newConverter)
            } catch let failed as StartFailed {
                throw failed.error
            }
        }
    }

    /// Taps `engine` in `format`, watches it and starts it; closes it if it
    /// does not start. A new recording gets a new converter; a rebuild keeps
    /// the one it has when it still reads the format (and so keeps the
    /// resampler's held-back samples).
    func run(_ engine: MicEngine, _ format: AVAudioFormat, newConverter: Bool) throws {
        let input = engine.micInput
        if newConverter || locked({ converter?.reads(format) != true }) {
            guard let conv = PCMConverter(from: format) else { throw MicError.unsupportedFormat(Self.describe(format)) }
            locked { converter = conv }
        }
        let client = input.outputFormat(forBus: 0)
        NSLog("Freefall: microphone tap %@%@", Self.describe(format),
              Self.fits(format, client) ? "" : " (the input node still reported \(Self.describe(client)))")
        let generation = locked { self.generation }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buf, _ in
            self?.handle(buf, generation: generation)
        }
        let observer = observe(engine)
        do {
            try engine.start()
        } catch {
            // Take the tap and the observer off the failed engine before it
            // goes; a tap left on bus 0 makes a second install raise.
            close(engine, observer)
            throw StartFailed(error: error)
        }
        self.engine = engine
        self.observer = observer
        tapped = format
    }

    /// Keeps `engine` as the current one, watched but not tapped, while its
    /// input reads 0 Hz, and waits up to `limit` for a format. The wait then
    /// taps a new engine (`tapped` is nil, so with a new converter).
    func park(_ engine: MicEngine, for limit: TimeInterval) {
        self.engine = engine
        observer = observe(engine)
        tapped = nil
        wait(on: engine, for: limit)
    }

    /// Watches `engine` for input changes. The engine's own queue posts them;
    /// tearing the engine down from that queue can deadlock, so they are
    /// handled on the main thread.
    func observe(_ engine: MicEngine) -> NSObjectProtocol {
        let toMain = self.toMain
        return NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine as AnyObject, queue: nil
        ) { [weak self, weak engine] _ in
            toMain {
                guard let self, let engine else { return }
                self.configurationChanged(engine)
            }
        }
    }

    /// Takes the tap and the observer off an engine and stops it.
    func close(_ engine: MicEngine?, _ observer: NSObjectProtocol?) {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        engine?.micInput.removeTap(onBus: 0)
        engine?.stop()
    }

    /// Never call into an engine inside `body`: AVAudioEngine may wait for a
    /// tap block that is itself waiting for the lock.
    func locked<T>(_ body: () throws -> T) rethrows -> T {
        lock.lock()
        defer { lock.unlock() }
        return try body()
    }

    /// Runs `work` from the main run loop rather than the main dispatch
    /// queue. If installTap raises an Objective-C exception there (the
    /// hardware changing again mid-rebuild), libdispatch would end the app;
    /// AppKit's event loop logs it and carries on, as when start() runs from
    /// the hotkey handler. That only keeps the app alive. The exception
    /// skips the rest of the rebuild and Swift's cleanup (releases, `defer`):
    /// the old engine is already closed, the new one has no observer, and
    /// `running` stays true with nothing recording until the next stop()
    /// and start().
    static func onMainRunLoop(_ work: @escaping () -> Void) {
        let main = CFRunLoopGetMain()
        CFRunLoopPerformBlock(main, CFRunLoopMode.commonModes.rawValue, work)
        CFRunLoopWakeUp(main)
    }

    /// Runs `work` from the main run loop after `delay` seconds.
    static func onMainRunLoop(after delay: TimeInterval, _ work: @escaping () -> Void) {
        let timer = CFRunLoopTimerCreateWithHandler(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + delay, 0, 0, 0) { _ in work() }
        CFRunLoopAddTimer(CFRunLoopGetMain(), timer, .commonModes)
    }

    /// Records one more rebuild or restart at `now()`, unless `limit` of them
    /// already happened within `rebuildWindow`.
    func spend(_ times: inout [TimeInterval], limit: Int) -> Bool {
        let t = now()
        times.removeAll { t - $0 >= Self.rebuildWindow }
        guard times.count < limit else { return false }
        times.append(t)
        return true
    }

    /// The input changed under the current engine (a Bluetooth headset moving
    /// to its call profile mid-press, a device unplugged), which stops it.
    /// While the input reads 0 Hz, wait for it. When the tap still fits,
    /// restart the engine. Otherwise make a new engine and read its format;
    /// at 0 Hz keep the old engine and wait, else close the old engine and
    /// tap and start the new one, keeping the chunker and converter. Too many
    /// restarts or rebuilds in a short time, or a rebuild that fails, end
    /// the recording.
    func configurationChanged(_ changed: MicEngine) {
        guard running, changed === engine else { return }  // stopped, or an earlier engine
        // Nothing tapped yet: `changed` is parked and was never started, and
        // an engine keeps the input format it saw first. Read the input
        // through a new engine instead: it is the one tapped if it reads a
        // format, and is dropped (never tapped or started) if not.
        let probe = tapped == nil ? prepare() : nil
        let format: AVAudioFormat
        do {
            format = try Self.tapFormat(for: (probe ?? changed).micInput)
        } catch MicError.noInputFormat(let rate, let channels) {
            if waitingSince == nil {
                NSLog("Freefall: microphone input reads %@ Hz %@ ch; waiting for it to settle", "\(rate)", "\(channels)")
            }
            wait(on: changed, for: Self.rebuildWindow)
            return
        } catch {
            fail(error)
            return
        }
        if let tapped, Self.fits(tapped, format) {
            if changed.isRunning { endWait(); return }  // nothing to do
            guard spend(&restarts, limit: Self.maxRestarts) else { fail(MicError.unstableInput); return }
            if (try? changed.start()) != nil { endWait(); return }
        }
        guard spend(&rebuilds, limit: Self.maxRebuilds) else { fail(MicError.unstableInput); return }
        let fresh: MicEngine
        let next: AVAudioFormat
        if let probe {
            fresh = probe
            next = format
        } else {
            fresh = prepare()
            do {
                next = try Self.tapFormat(for: fresh.micInput)
            } catch MicError.noInputFormat {
                // The headset moved again: nothing was rebuilt. Keep the old
                // engine and its observer, and wait.
                rebuilds.removeLast()
                wait(on: changed, for: Self.rebuildWindow)
                return
            } catch {
                fail(error)
                return
            }
        }
        // Close the old engine, and drop what its tap still hands over,
        // before the new one taps and starts. Nothing tapped yet (a start at
        // 0 Hz): this is the recording's first tap, with a new converter.
        let newConverter = tapped == nil
        close(changed, observer)
        locked { generation &+= 1 }
        engine = nil
        observer = nil
        tapped = nil
        endWait()
        do {
            try launch(fresh, next, newConverter: newConverter, orWait: Self.rebuildWindow)
            NSLog("Freefall: microphone input changed, tap %@", tapped.map(Self.describe) ?? "none yet (waiting)")
        } catch {
            fail(error)
        }
    }

    /// The input reads 0 Hz (a headset switching profiles, a device
    /// reconnecting): keep the engine and its observer, and look at the
    /// input again every `recheckEvery` until it has a format (or a notice
    /// comes first). After `limit` without one, end the recording. Waiting
    /// spends none of the rebuild budget.
    func wait(on changed: MicEngine, for limit: TimeInterval) {
        guard waitingSince == nil else { return }  // already looking: one check is pending
        waitingSince = now()
        waitLimit = limit
        waitID += 1
        recheck(changed, id: waitID)
    }

    /// One look at a waiting input. While the same wait goes on, exactly one
    /// more look is scheduled, whatever this one found.
    func recheck(_ waiting: MicEngine, id: Int) {
        later(Self.recheckEvery) { [weak self, weak waiting] in
            guard let self, let waiting, self.waitID == id, self.waitingSince != nil else { return }
            if self.tapped == nil {
                self.configurationChanged(waiting)  // parked: it reads through a new engine
            } else {
                let hardware = waiting.micInput.inputFormat(forBus: 0)
                if Self.usable(sampleRate: hardware.sampleRate, channels: hardware.channelCount) {
                    self.configurationChanged(waiting)
                }
            }
            guard self.waitID == id, let since = self.waitingSince else { return }  // the wait ended
            if self.now() - since >= self.waitLimit {
                self.fail(MicError.noInputFormat(sampleRate: 0, channels: 0))
            } else {
                self.recheck(waiting, id: id)
            }
        }
    }

    func endWait() {
        guard waitingSince != nil else { return }
        waitingSince = nil
        waitID += 1
    }

    /// Public so tests can feed generated buffers without a microphone.
    public func handle(_ buf: AVAudioPCMBuffer) { handle(buf, generation: nil) }

    /// A buffer from the tap opened at `tapGeneration` (nil: always taken).
    func handle(_ buf: AVAudioPCMBuffer, generation tapGeneration: Int?) {
        // After an input change the buffers arrive in the new format: convert
        // them with a matching converter. Output stays 24 kHz, so the chunker
        // carries on with what it holds.
        let (samples, chunks): ([Int16], [Data]) = locked {
            if let tapGeneration, tapGeneration != generation { return ([], []) }  // its tap was closed
            if converter?.reads(buf.format) != true { converter = PCMConverter(from: buf.format) }
            guard let samples = converter?.convert(buf), !samples.isEmpty else { return ([], []) }
            return (samples, chunker.push(samples))
        }
        guard !samples.isEmpty else { return }
        onLevel?(AudioLevel.level(samples))
        for c in chunks { onChunk?(c) }
    }
}

/// Watches whether PCM is still arriving while capture is active. Pure and
/// clock-injected so tests can drive stalls and recoveries without waiting.
/// Any PCM counts, including silence: only missing callbacks are a stall.
public struct MicrophoneAudioWatch: Equatable, Sendable {
    public static let defaultTimeout: TimeInterval = 2.0
    public let timeout: TimeInterval
    private var startedAt: TimeInterval?
    private var lastPCM: TimeInterval?
    private var warned = false

    public init(timeout: TimeInterval = Self.defaultTimeout) { self.timeout = timeout }

    public var isActive: Bool { startedAt != nil }

    public mutating func start(now: TimeInterval) {
        startedAt = now
        lastPCM = nil
        warned = false
    }

    public mutating func stop() {
        startedAt = nil
        lastPCM = nil
        warned = false
    }

    /// A PCM callback arrived. Returns true when this ends a stall that was
    /// already warned about, so the caller can clear the warning once.
    @discardableResult
    public mutating func pcm(now: TimeInterval) -> Bool {
        guard startedAt != nil else { return false }
        lastPCM = now
        let recovered = warned
        warned = false
        return recovered
    }

    /// While a warned stall goes on: seconds since the last PCM (or since
    /// capture started). nil when there is no warned stall.
    public func stalledFor(now: TimeInterval) -> TimeInterval? {
        guard let start = startedAt, warned else { return nil }
        return now - (lastPCM ?? start)
    }

    /// True once per stall, when no PCM arrived for `timeout` seconds since
    /// capture started or the last callback.
    public mutating func check(now: TimeInterval) -> Bool {
        guard let start = startedAt, !warned else { return false }
        guard now - (lastPCM ?? start) >= timeout else { return false }
        warned = true
        return true
    }
}
