import Testing
@testable import OSTCore

/// Phase 0: code inside OSTKit can create a confirmed snapshot (S1). The
/// other half, that OSTAppUI cannot, is check_policy.py --negative-compile.
/// Phase 1 adds the real OSTCore tests.
@Test func snapshotIsCreatableInsideOSTKit() {
    let snapshot = TimerSnapshot(
        state: .running, remaining: .seconds(60), sessionDuration: .seconds(600), controlsLocked: false,
        emergencyActive: false, pauseAllowed: true, controlLockAllowed: true, lastReleaseReason: nil,
        maximum: .seconds(86_400), identity: SessionIdentity(.bluetooth(bootID: 1, session: 2)),
        receivedAt: ContinuousClock.now)
    #expect(snapshot.state == .running)
    #expect(snapshot.identity.token == .bluetooth(bootID: 1, session: 2))
}
