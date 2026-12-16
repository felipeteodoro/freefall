import AVFoundation
import Foundation
import FreefallCore
@testable import FreefallClient
import Testing
@testable import FreefallApp

/// When the microphone stops by itself (its input kept changing or did not
/// come back), or is released before it was ready, the app ends the press
/// or Live and says so, instead of showing Listening with a dead microphone.
/// input.audio.end goes to the brain only for a press that sent audio, or
/// one the brain should answer ("No audio" for a tap shorter than the
/// microphone's start). No audio device is opened.

/// An input that still reads 0 Hz, as while a headset switches profiles.
final class SettlingInput: MicInput {
    func inputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { AVAudioFormat() }
    func outputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { AVAudioFormat() }
    func installTap(onBus bus: AVAudioNodeBus, bufferSize: AVAudioFrameCount, format: AVAudioFormat?,
                    block tapBlock: @escaping AVAudioNodeTapBlock) {}
    func removeTap(onBus bus: AVAudioNodeBus) {}
}

final class SettlingEngine: MicEngine {
    let input = SettlingInput()
    var micInput: MicInput { input }
    var isRunning = false
    func useDevice(_ id: UInt32) {}
    func start() throws { isRunning = true }
    func stop() { isRunning = false }
}

/// Starts `state`'s microphone on an input that has not settled: it is
/// running and waits for the input (its checks never run here).
@MainActor
func startSettling(_ state: AppState) throws {
    state.mic.makeEngine = { SettlingEngine() }
    state.mic.toMain = { $0() }
    state.mic.later = { _, _ in }
    try state.mic.start()
}

/// A press in progress on a session that is never connected, recording
/// what it sends; `chunks` audio chunks already went out.
@MainActor
func pushToTalk(chunks: Int) -> (AppState, () -> [String]) {
    let state = onboardingState()
    let session = ClientSession(config: SessionConfig())
    var sent: [String] = []
    session.connection.sentTap = { sent.append($0.type) }
    state.session = session
    state.listening = true
    state.pressChunks = chunks
    state.overlay.model.set(state: .listening)
    return (state, { sent })
}

@MainActor
@Test func aMicrophoneThatStopsByItselfEndsLive() {
    let state = onboardingState()  // no session: stopping Live on one opens the voice player
    state.live = true
    state.overlay.model.set(state: .listening)
    state.mic.onError?(MicError.unstableInput)
    #expect(!state.live && state.liveDetail == nil)
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}

@MainActor
@Test func aMicrophoneThatStopsByItselfEndsThePressAndUsesWhatItHeard() {
    let (state, sent) = pushToTalk(chunks: 3)
    state.mic.onError?(MicError.unstableInput)
    #expect(!state.listening)
    #expect(sent() == [EventType.inputAudioEnd])
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}

@MainActor
@Test func theAudioAPressSendsIsCounted() {
    let (state, sent) = pushToTalk(chunks: 0)
    let frames = state.session!.connection.sentFrames
    state.sendPressAudio(Data(count: 4_800))
    #expect(state.pressChunks == 1 && state.session!.connection.sentFrames == frames + 1)
    state.mic.onError?(MicError.unstableInput)
    #expect(sent() == [EventType.inputAudioEnd])
}

@MainActor
@Test func aMicrophoneThatStopsByItselfBeforeAnyAudioSendsNothing() {
    let (state, sent) = pushToTalk(chunks: 0)
    state.mic.onError?(MicError.noInputFormat(sampleRate: 0, channels: 0))
    #expect(!state.listening)
    #expect(sent().isEmpty)  // the brain's "No audio" would replace the notice
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}

@MainActor
@Test func aReleaseWhileTheMicrophoneSettlesSendsNothing() throws {
    let (state, sent) = pushToTalk(chunks: 0)
    try startSettling(state)
    #expect(state.mic.running && state.mic.waitingForInput)
    state.stopListening()
    #expect(!state.listening && !state.mic.running)
    #expect(sent().isEmpty)
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone was not ready")
}

@MainActor
@Test(arguments: zip([2, 0, 2], [true, false, false]))
func aReleaseAfterAudioOrWithAReadyMicrophoneEndsTheAudio(chunks: Int, waiting: Bool) throws {
    // Audio went out, or the microphone was ready and the tap was just too
    // short (the brain answers "No audio: hold the talk keys").
    let (state, sent) = pushToTalk(chunks: chunks)
    if waiting { try startSettling(state) }
    state.stopListening()
    #expect(!state.listening)
    #expect(sent() == [EventType.inputAudioEnd])
    #expect(state.overlay.model.state == .thinking)
}
