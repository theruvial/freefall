import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Audit F-19: Private mode with no app picked must not connect, answer AX
/// queries or publish state — without a target each of those would read the
/// frontmost app, which the user never chose to share.
@MainActor
@Suite struct PrivateNoAppTests {
    func config(_ mode: CaptureMode, _ app: String?) -> SessionConfig {
        var c = SessionConfig()
        c.captureMode = mode
        c.targetApp = app
        return c
    }

    @Test func onlyPrivateModeWithoutAnAppIsRefused() {
        #expect(config(.app, nil).privateWithoutApp)
        #expect(config(.app, "").privateWithoutApp)
        #expect(!config(.app, "Safari").privateWithoutApp)
        #expect(!config(.screen, nil).privateWithoutApp)
        #expect(!config(.screen, "Safari").privateWithoutApp)
    }

    @Test func startRefusesAndNeverConnects() {
        let session = ClientSession(config: config(.app, nil))
        var refused: [String] = []
        session.events.disconnected = { refused.append($0) }
        session.start()
        #expect(refused == [ClientSession.privateNeedsApp])
        #expect(!session.connection.isOpen && session.connection.sentEvents == 0)
    }

    @Test func anAXQueryGetsAnEmptyAnswer() throws {
        let session = ClientSession(config: config(.app, nil))
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }
        var answered = 0
        session.events.axQuery = { _, _, _ in answered += 1 }
        session.answerAX(AXQuery(query_id: "q1", app: nil))
        #expect(sent.count == 1 && sent[0].type == EventType.axResult)
        let result = try sent[0].payload(AXResult.self)
        #expect(result.query_id == "q1" && result.app == nil && result.elements.isEmpty)
        #expect(answered == 0)
    }

    @Test func stateIsNotPublished() {
        let session = ClientSession(config: config(.app, nil))
        session.publishState(force: true)
        #expect(session.connection.sentEvents == 0)
    }
}

/// Audit F-41: a failed input tap used to be only logged outside Drive, so
/// Background mode acted while Esc twice — the stop Settings calls "always
/// on" — did nothing.
@Suite struct InputTapRefusalTests {
    @Test func actingModesRefuseWithoutTheTap() {
        #expect(ClientSession.tapRefusal(mode: .drive) == "Drive requires Input Monitoring")
        #expect(ClientSession.tapRefusal(mode: .background)
            == "Background mode requires Input Monitoring, so Esc twice can stop it")
        // Guide never acts and Dry-run posts nothing: the log line is enough.
        #expect(ClientSession.tapRefusal(mode: .guide) == nil)
        #expect(ClientSession.tapRefusal(mode: .dryRun) == nil)
    }
}
