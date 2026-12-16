import Foundation
import FreefallCore
@testable import FreefallClient
import Testing
@testable import FreefallApp

/// When the microphone stops by itself (its input kept changing or did not
/// come back), the app ends the press or Live and says so, instead of
/// showing Listening with a dead microphone. No audio device is opened.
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
@Test func aMicrophoneThatStopsByItselfEndsThePress() {
    let state = onboardingState()
    let session = ClientSession(config: SessionConfig())  // never connected
    var sent: [String] = []
    session.connection.sentTap = { sent.append($0.type) }
    state.session = session
    state.listening = true
    state.overlay.model.set(state: .listening)
    state.mic.onError?(MicError.noInputFormat(sampleRate: 0, channels: 0))
    #expect(!state.listening)
    #expect(sent == [EventType.inputAudioEnd])  // what was heard so far is still used
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}
