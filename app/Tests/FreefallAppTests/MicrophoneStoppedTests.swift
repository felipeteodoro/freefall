import Foundation
import FreefallClient
import Testing
@testable import FreefallApp

/// When the microphone stops by itself (its input kept changing or did not
/// come back), the app ends the press or Live and says so, instead of
/// showing Listening with a dead microphone. No audio device is opened.
@MainActor
@Test func aMicrophoneThatStopsByItselfEndsLive() {
    let state = onboardingState()
    state.live = true
    state.overlay.model.set(state: .listening)
    state.mic.onError?(MicError.unstableInput)
    #expect(!state.live && state.liveDetail == nil)
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}

@MainActor
@Test func aMicrophoneThatStopsByItselfEndsThePress() {
    let state = onboardingState()
    state.listening = true
    state.overlay.model.set(state: .listening)
    state.mic.onError?(MicError.noInputFormat(sampleRate: 0, channels: 0))
    #expect(!state.listening)
    #expect(state.overlay.model.state == .error && state.overlay.model.labelText == "Microphone unavailable")
}
