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
        // A discrete microphone layout has no speaker positions for a mono
        // downmix. Core Audio may return full buffers of zeros in that case.
        // Take the first input channel, leaving standard layouts unchanged.
        if input.channelCount > 1,
           input.channelLayout?.layoutTag == (kAudioChannelLayoutTag_DiscreteInOrder | input.channelCount) {
            c.channelMap = [0]
        }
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

/// Microphone -> 24 kHz mono PCM16 chunks. Starting it opens the mic (and may
/// prompt for permission); nothing starts it until the user holds the talk key.
/// Call `start` and `stop` on the main thread.
public final class MicStreamer {
    /// A new engine for every start. A reused engine keeps the input format it
    /// saw first; after a Bluetooth headset switches to its call profile
    /// (AirPods: 24 kHz) a tap in that old format raises an Objective-C
    /// exception, which Swift cannot catch, and no audio is recorded.
    var engine: AVAudioEngine?
    var observer: NSObjectProtocol?
    var converter: PCMConverter?
    var chunker = PCMChunker()
    /// Taps rebuilt after input format changes during this recording.
    var rebuilds = 0
    /// More changes than this in one recording: stop instead of looping.
    static let maxRebuilds = 4
    public var onChunk: ((Data) -> Void)?
    public var onLevel: ((Double) -> Void)?
    public private(set) var running = false
    /// Core Audio device to open; nil = the system default input.
    public var deviceID: UInt32?

    public init() {}

    deinit {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
    }

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    /// The format to tap the input with: the hardware's own sample rate and
    /// channels, as deinterleaved Float32 (the engine's standard format). The
    /// input node does not resample, and a tap at another rate raises an
    /// exception Swift cannot catch, so a format no device delivers (0 Hz, 0
    /// channels) throws here instead. PCMConverter resamples any rate to 24 kHz.
    public static func tapFormat(sampleRate: Double, channels: AVAudioChannelCount,
                                 layout: AVAudioChannelLayout? = nil) throws -> AVAudioFormat {
        guard sampleRate.isFinite, sampleRate > 0, channels > 0 else {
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

    /// `tapFormat` for the format the input hardware reports.
    public static func tapFormat(hardware: AVAudioFormat) throws -> AVAudioFormat {
        try tapFormat(sampleRate: hardware.sampleRate, channels: hardware.channelCount, layout: hardware.channelLayout)
    }

    static func describe(_ f: AVAudioFormat) -> String { "\(Int(f.sampleRate)) Hz \(f.channelCount) ch" }

    public func start() throws {
        guard !running else { return }
        let engine = AVAudioEngine()
        let input = engine.inputNode
        if var id = deviceID, let unit = input.audioUnit {
            // A device that vanished since Settings listed it: keep the default.
            _ = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                     &id, UInt32(MemoryLayout<UInt32>.size))
        }
        // Read the format after choosing the device, from the hardware side:
        // the node's output format can still be an earlier device's.
        let hardware = input.inputFormat(forBus: 0)
        let format = try Self.tapFormat(hardware: hardware)
        guard let conv = PCMConverter(from: format) else { throw MicError.unsupportedFormat(Self.describe(format)) }
        converter = conv
        let client = input.outputFormat(forBus: 0)
        NSLog("Freefall: microphone tap %@%@", Self.describe(format),
              client.sampleRate == format.sampleRate && client.channelCount == format.channelCount
                ? "" : " (the input node still reported \(Self.describe(client)))")
        install(on: input, format: format)
        // The engine's own queue posts this; tearing the engine down from that
        // queue can deadlock, so the rebuild runs on the main thread.
        let observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine,
                                                              queue: nil) { [weak self, weak engine] _ in
            DispatchQueue.main.async {
                guard let self, let engine else { return }
                self.configurationChanged(engine)
            }
        }
        do {
            try engine.start()
        } catch {
            // Take the tap and the observer off the failed engine before it
            // goes; a tap left on bus 0 makes a second install raise.
            NotificationCenter.default.removeObserver(observer)
            input.removeTap(onBus: 0)
            throw error
        }
        self.engine = engine
        self.observer = observer
        rebuilds = 0
        running = true
    }

    public func stop() {
        guard running else { return }
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
        running = false
        if let tail = chunker.flush() { onChunk?(tail) }
    }

    func install(on input: AVAudioInputNode, format: AVAudioFormat) {
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buf, _ in self?.handle(buf) }
    }

    /// The input changed under a running engine (a Bluetooth headset moving
    /// to its call profile mid-press, a device unplugged). The engine has
    /// stopped itself: tap again at the new hardware format and carry on, or
    /// end the recording cleanly (the audio so far is still sent).
    func configurationChanged(_ changed: AVAudioEngine) {
        guard running, changed === engine else { return }  // stopped, or an earlier engine
        rebuilds += 1
        let input = changed.inputNode
        input.removeTap(onBus: 0)
        do {
            guard rebuilds <= Self.maxRebuilds else { throw MicError.unstableInput }
            let format = try Self.tapFormat(hardware: input.inputFormat(forBus: 0))
            install(on: input, format: format)
            try changed.start()
            NSLog("Freefall: microphone input changed, tap %@", Self.describe(format))
        } catch {
            NSLog("Freefall: microphone stopped after an input change: %@", "\(error)")
            stop()
        }
    }

    /// Public so tests can feed generated buffers without a microphone.
    public func handle(_ buf: AVAudioPCMBuffer) {
        // After an input change the buffers arrive in the new format: convert
        // them with a matching converter. Output stays 24 kHz, so the chunker
        // carries on with what it holds.
        if converter?.reads(buf.format) != true { converter = PCMConverter(from: buf.format) }
        guard let samples = converter?.convert(buf), !samples.isEmpty else { return }
        onLevel?(AudioLevel.level(samples))
        for c in chunker.push(samples) { onChunk?(c) }
    }
}
