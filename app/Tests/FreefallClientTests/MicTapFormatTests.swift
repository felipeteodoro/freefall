import AVFoundation
import Testing
@testable import FreefallClient

/// Public #1207: a 48 kHz USB mic with a 44.1 kHz output device. The tap was
/// installed with the node's output format (44.1 kHz), the hardware ran at
/// 48 kHz, and installTap raised "format mismatch". Synthetic formats only:
/// no audio device, tap or permission prompt.
@Suite struct MicTapFormatTests {
    /// An input node whose hardware side and output side disagree.
    final class Node: MicInput {
        let hardware: AVAudioFormat
        let node: AVAudioFormat
        init(hardware: AVAudioFormat, node: AVAudioFormat) {
            self.hardware = hardware
            self.node = node
        }
        func inputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { hardware }
        func outputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { node }
        func installTap(onBus bus: AVAudioNodeBus, bufferSize: AVAudioFrameCount, format: AVAudioFormat?,
                        block tapBlock: @escaping AVAudioNodeTapBlock) {}
        func removeTap(onBus bus: AVAudioNodeBus) {}
    }

    func format(_ rate: Double, _ channels: AVAudioChannelCount) throws -> AVAudioFormat {
        try #require(AVAudioFormat(standardFormatWithSampleRate: rate, channels: channels))
    }

    @Test func theTapUsesTheInputHardwareFormat() throws {
        let hardware = try format(48_000, 1)
        let node = try format(44_100, 1)  // the output device's rate
        let tap = try MicStreamer.tapFormat(for: Node(hardware: hardware, node: node))
        #expect(tap.sampleRate == 48_000)
        #expect(tap.channelCount == hardware.channelCount)
    }

    /// The node's format is never the fallback: with no hardware format the
    /// streamer waits for the input to settle (MicEngineTests) instead of
    /// tapping a format the hardware may not deliver.
    @Test func noHardwareFormatIsRefusedNotReplacedByTheNodeFormat() throws {
        let node = try format(44_100, 1)
        #expect(throws: MicError.self) { try MicStreamer.tapFormat(for: Node(hardware: AVAudioFormat(), node: node)) }
    }

    /// The chosen format feeds the converter: 48 kHz hardware PCM still
    /// comes out as 24 kHz mono PCM16.
    @Test(arguments: [44_100.0, 48_000.0, 96_000.0])
    func theConverterTakesTheHardwareRate(_ rate: Double) throws {
        let hardware = try format(rate, 1)
        let tap = try MicStreamer.tapFormat(for: Node(hardware: hardware, node: try format(44_100, 1)))
        let input = try #require(AVAudioPCMBuffer(pcmFormat: tap, frameCapacity: AVAudioFrameCount(rate / 10)))
        input.frameLength = input.frameCapacity
        let data = try #require(input.floatChannelData)
        for i in 0..<Int(input.frameLength) { data[0][i] = 0.25 * sin(2 * .pi * 440 * Float(i) / Float(rate)) }
        let samples = try #require(PCMConverter(from: tap)).convert(input)
        #expect(samples.count >= 960)  // at least one 40 ms packet at 24 kHz
        #expect(AudioLevel.rms(samples) > 0.1)
    }
}
