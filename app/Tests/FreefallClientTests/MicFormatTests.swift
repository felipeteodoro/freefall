import AudioToolbox
import AVFoundation
import Testing
@testable import FreefallClient

/// The microphone tap format follows the hardware, and every input rate comes
/// out as 24 kHz PCM16 chunks. Generated buffers only: no audio device, tap or
/// permission prompt.
@Suite struct MicFormatTests {
    /// `seconds` of a sine wave in `frames`-sized buffers, like the tap delivers.
    func sine(rate: Double, channels: AVAudioChannelCount = 1, seconds: Double, frames: Int = 1024) -> [AVAudioPCMBuffer] {
        let fmt = AVAudioFormat(standardFormatWithSampleRate: rate, channels: channels)!
        let total = Int(rate * seconds)
        var out: [AVAudioPCMBuffer] = []
        var i = 0
        while i < total {
            let n = min(frames, total - i)
            let b = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: AVAudioFrameCount(n))!
            b.frameLength = AVAudioFrameCount(n)
            for ch in 0..<Int(channels) {
                let p = b.floatChannelData![ch]
                for k in 0..<n { p[k] = 0.3 * Float(sin(2 * .pi * 220 * Double(i + k) / rate)) }
            }
            out.append(b)
            i += n
        }
        return out
    }

    // MARK: Tap format

    @Test(arguments: [16_000.0, 24_000.0, 44_100.0, 48_000.0])
    func tapFormatFollowsTheHardware(_ rate: Double) throws {
        for channels: AVAudioChannelCount in [1, 2] {
            let f = try MicStreamer.tapFormat(sampleRate: rate, channels: channels)
            #expect(f.sampleRate == rate && f.channelCount == channels)
            #expect(f.commonFormat == .pcmFormatFloat32 && !f.isInterleaved)
            #expect(PCMConverter(from: f) != nil)
        }
    }

    @Test func tapFormatRefusesAFormatNoDeviceDelivers() {
        // A Mac mini with no microphone connected reports 0 Hz, 0 channels.
        #expect(throws: MicError.noInputFormat(sampleRate: 0, channels: 0)) {
            try MicStreamer.tapFormat(sampleRate: 0, channels: 0)
        }
        #expect(throws: MicError.noInputFormat(sampleRate: 0, channels: 1)) {
            try MicStreamer.tapFormat(sampleRate: 0, channels: 1)
        }
        #expect(throws: MicError.noInputFormat(sampleRate: 24_000, channels: 0)) {
            try MicStreamer.tapFormat(sampleRate: 24_000, channels: 0)
        }
        #expect(throws: MicError.self) { try MicStreamer.tapFormat(sampleRate: -48_000, channels: 1) }
        #expect(throws: MicError.self) { try MicStreamer.tapFormat(sampleRate: .nan, channels: 1) }
        #expect(throws: MicError.self) { try MicStreamer.tapFormat(sampleRate: .infinity, channels: 1) }
    }

    @Test func tapFormatReadsTheHardwareFormat() throws {
        // The Bluetooth call profile: 24 kHz mono, whatever its sample type.
        let hw = try #require(AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true))
        let f = try MicStreamer.tapFormat(hardware: hw)
        #expect(f.sampleRate == 24_000 && f.channelCount == 1)
        #expect(f.commonFormat == .pcmFormatFloat32 && !f.isInterleaved)
    }

    @Test func tapFormatKeepsALayoutAndNumbersManyChannels() throws {
        let tag = kAudioChannelLayoutTag_DiscreteInOrder | 4
        // No layout reported: number the four channels in order.
        let numbered = try MicStreamer.tapFormat(sampleRate: 48_000, channels: 4)
        #expect(numbered.channelCount == 4 && numbered.channelLayout?.layoutTag == tag)
        // The hardware's layout is kept.
        let layout = try #require(AVAudioChannelLayout(layoutTag: tag))
        let kept = try MicStreamer.tapFormat(hardware: AVAudioFormat(standardFormatWithSampleRate: 44_100, channelLayout: layout))
        #expect(kept.sampleRate == 44_100 && kept.channelCount == 4 && kept.channelLayout?.layoutTag == tag)
        let conv = try #require(PCMConverter(from: kept))
        #expect(conv.converter.channelMap == [0])  // a discrete microphone keeps its first channel
    }

    @Test func anUnlabelledHardwareLayoutStillRecords() throws {
        // A 4-channel interface reporting Unknown|4 on its hardware side: the
        // tap keeps that label, and the first channel must still come through.
        let layout = try #require(AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_Unknown | 4))
        let tap = try MicStreamer.tapFormat(hardware: AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: layout))
        #expect(tap.channelCount == 4 && tap.channelLayout?.layoutTag == kAudioChannelLayoutTag_Unknown | 4)
        let b = try #require(AVAudioPCMBuffer(pcmFormat: tap, frameCapacity: 4_800))
        b.frameLength = 4_800
        for i in 0..<4_800 { b.floatChannelData![0][i] = 0.3 * Float(sin(2 * .pi * 220 * Double(i) / 48_000)) }
        let mic = MicStreamer()
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        mic.handle(b)
        #expect(mic.converter?.converter.channelMap == [0])
        #expect(chunks.count >= 2)
        let samples = chunks.flatMap { d in stride(from: 0, to: d.count, by: 2).map { Int16(bitPattern: UInt16(d[$0]) | UInt16(d[$0 + 1]) << 8) } }
        #expect(AudioLevel.rms(samples) > 0.1)
    }

    // MARK: Any rate in, 24 kHz chunks out

    @Test(arguments: [16_000.0, 24_000.0, 44_100.0, 48_000.0])
    func micStreamerResamplesEveryRateTo24k(_ rate: Double) {
        let mic = MicStreamer()
        var chunks: [Data] = []
        var level = 0.0
        mic.onChunk = { chunks.append($0) }
        mic.onLevel = { level = $0 }
        for b in sine(rate: rate, seconds: 1) { mic.handle(b) }
        #expect(chunks.allSatisfy { $0.count == 1_920 })  // 40 ms at 24 kHz, 2 bytes a sample
        // One second at 24 kHz; the resampler holds back a short tail (< 80 ms).
        let samples = chunks.count * 960 + mic.chunker.pending.count
        #expect(samples > 24_000 - 1_920 && samples <= 24_000)
        #expect(chunks.count >= 23 && chunks.count <= 25)
        #expect(level > 0.5)
        #expect(mic.converter?.inputFormat.sampleRate == rate)
        #expect(!mic.running)
    }

    @Test func micStreamerFollowsAFormatChangeMidRecording() {
        // AirPods switching to the call profile mid-press: 48 kHz stereo, then 24 kHz mono.
        let mic = MicStreamer()
        var chunks: [Data] = []
        mic.onChunk = { chunks.append($0) }
        for b in sine(rate: 48_000, channels: 2, seconds: 0.5) { mic.handle(b) }
        let before = chunks.count
        #expect(before >= 11 && before <= 13)
        for b in sine(rate: 24_000, seconds: 0.5) { mic.handle(b) }
        #expect(mic.converter?.inputFormat.sampleRate == 24_000)
        #expect(chunks.allSatisfy { $0.count == 1_920 })
        // The 24 kHz half is converted at its own rate, not read as 48 kHz.
        let samples = chunks.count * 960 + mic.chunker.pending.count
        #expect(samples > 24_000 - 2 * 1_920 && samples <= 24_000)
        #expect(chunks.count - before >= 11)
    }

    @Test func aLayoutAloneKeepsTheConverter() throws {
        // The same 48 kHz stereo stream under another layout label (AVAudioFormat
        // calls these unequal): a new converter per buffer would drop the
        // resampler's tail each time.
        let mic = MicStreamer()
        let plain = sine(rate: 48_000, channels: 2, seconds: 0.1)
        mic.handle(plain[0])
        let first = try #require(mic.converter)
        let headphones = try #require(AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_StereoHeadphones))
        let labelled = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: headphones)
        #expect(labelled != plain[0].format)
        let b = try #require(AVAudioPCMBuffer(pcmFormat: labelled, frameCapacity: 1024))
        b.frameLength = 1024
        mic.handle(b)
        #expect(mic.converter === first)
        // A different rate does need a new one.
        mic.handle(sine(rate: 24_000, seconds: 0.05)[0])
        #expect(mic.converter !== first && mic.converter?.inputFormat.sampleRate == 24_000)
    }

    @Test func aChangeOnAStoppedStreamerIsIgnored() {
        let mic = MicStreamer()
        mic.configurationChanged(AVAudioEngine())  // a late notification after stop
        #expect(!mic.running && mic.engine == nil && mic.rebuilds.isEmpty && mic.restarts.isEmpty)
        mic.stop()  // not running: nothing to flush, nothing sent
    }
}
