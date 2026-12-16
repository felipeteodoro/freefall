import AudioToolbox
import AVFoundation
import Testing
@testable import FreefallClient

/// Synthetic microphone data. No audio device, tap or permission prompt.
@Suite struct DiscreteMicrophoneTests {
    @Test(arguments: [3, 9])
    func discreteMicKeepsTheFirstInputChannel(_ channels: Int) throws {
        let tag = kAudioChannelLayoutTag_DiscreteInOrder | UInt32(channels)
        let layout = try #require(AVAudioChannelLayout(layoutTag: tag))
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: layout)
        let input = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4_800))
        input.frameLength = input.frameCapacity
        let data = try #require(input.floatChannelData)
        for ch in 0..<channels {
            for i in 0..<Int(input.frameLength) {
                data[ch][i] = ch == 0 ? 0.25 * sin(2 * .pi * 440 * Float(i) / 48_000) : 0
            }
        }
        let converter = try #require(PCMConverter(from: format))
        let samples = converter.convert(input)
        #expect(samples.count >= 960)  // at least one 40 ms packet at 24 kHz
        #expect(AudioLevel.rms(samples) > 0.1)

        // The other channels do not contribute to a mono capture.
        for ch in 0..<channels {
            for i in 0..<Int(input.frameLength) { data[ch][i] = ch == 0 ? 0 : 0.25 }
        }
        let silent = try #require(PCMConverter(from: format)).convert(input)
        #expect(!silent.isEmpty && AudioLevel.rms(silent) < 0.001)
    }

    /// 0.1 s of a sine on channel `live` only, the other channels silent.
    func buffer(_ format: AVAudioFormat, live: Int) throws -> AVAudioPCMBuffer {
        let b = try #require(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4_800))
        b.frameLength = b.frameCapacity
        let data = try #require(b.floatChannelData)
        for ch in 0..<Int(format.channelCount) {
            for i in 0..<4_800 { data[ch][i] = ch == live ? 0.25 * sin(2 * .pi * 440 * Float(i) / 48_000) : 0 }
        }
        return b
    }

    /// Layouts a mono downmix turns into full buffers of zeros: no speaker
    /// positions (Unknown, discrete), more than two channels, headphones.
    @Test(arguments: [kAudioChannelLayoutTag_Unknown | 2, kAudioChannelLayoutTag_Unknown | 4,
                      kAudioChannelLayoutTag_Unknown | 8, kAudioChannelLayoutTag_DiscreteInOrder | 2,
                      kAudioChannelLayoutTag_Quadraphonic, kAudioChannelLayoutTag_StereoHeadphones])
    func everyMultichannelLayoutKeepsTheFirstChannel(_ tag: AudioChannelLayoutTag) throws {
        let layout = try #require(AVAudioChannelLayout(layoutTag: tag))
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: layout)
        let converter = try #require(PCMConverter(from: format))
        #expect(converter.converter.channelMap == [0])
        #expect(AudioLevel.rms(converter.convert(try buffer(format, live: 0))) > 0.1)
        #expect(AudioLevel.rms(try #require(PCMConverter(from: format)).convert(try buffer(format, live: 1))) < 0.001)
    }

    @Test func channelsDescribedOneByOneKeepTheFirstChannel() throws {
        // Four channels labelled one by one, none with a speaker position.
        let count = 4
        let size = MemoryLayout<AudioChannelLayout>.size + (count - 1) * MemoryLayout<AudioChannelDescription>.stride
        let raw = UnsafeMutableRawPointer.allocate(byteCount: size, alignment: MemoryLayout<AudioChannelLayout>.alignment)
        defer { raw.deallocate() }
        raw.initializeMemory(as: UInt8.self, repeating: 0, count: size)
        let acl = raw.assumingMemoryBound(to: AudioChannelLayout.self)
        acl.pointee.mChannelLayoutTag = kAudioChannelLayoutTag_UseChannelDescriptions
        acl.pointee.mNumberChannelDescriptions = UInt32(count)
        let offset = try #require(MemoryLayout<AudioChannelLayout>.offset(of: \AudioChannelLayout.mChannelDescriptions))
        let descriptions = (raw + offset).assumingMemoryBound(to: AudioChannelDescription.self)
        for i in 0..<count {
            descriptions[i] = AudioChannelDescription(mChannelLabel: kAudioChannelLabel_Unknown, mChannelFlags: [], mCoordinates: (0, 0, 0))
        }
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channelLayout: AVAudioChannelLayout(layout: acl))
        #expect(format.channelCount == 4)
        let samples = try #require(PCMConverter(from: format)).convert(try buffer(format, live: 0))
        #expect(AudioLevel.rms(samples) > 0.1)
    }

    @Test func plainStereoComesOutAsBefore() throws {
        // The converter already takes the left channel of plain stereo: the
        // channel map changes no sample.
        let format = try #require(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2))
        let b = try buffer(format, live: 0)
        for i in 0..<4_800 { b.floatChannelData![1][i] = 0.2 * cos(2 * .pi * 130 * Float(i) / 48_000) }
        let plain = try #require(AVAudioConverter(from: format, to: PCMConverter.outputFormat))
        let out = try #require(AVAudioPCMBuffer(pcmFormat: PCMConverter.outputFormat, frameCapacity: 4_000))
        var fed = false
        var err: NSError?
        plain.convert(to: out, error: &err) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true
            status.pointee = .haveData
            return b
        }
        let before = Array(UnsafeBufferPointer(start: out.int16ChannelData![0], count: Int(out.frameLength)))
        let after = try #require(PCMConverter(from: format)).convert(b)
        #expect(!after.isEmpty && after == before)
    }
}
