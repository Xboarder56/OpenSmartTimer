import Foundation

// Phase 0 provides only the S1 boundary: a confirmed timer status that code
// outside OSTKit cannot create. Phase 1 completes the core types of the
// design (section 6.3), including the share-link status the relay adds.

/// One confirmed status, decoded from what the timer said (S1).
///
/// The initializer is `package`, so only OSTKit (the two decoders and the
/// simulated timer) can create one. OSTAppUI is another package and cannot:
/// `ios/Scripts/check_policy.py --negative-compile` proves that a file in
/// OSTAppUI calling this initializer does not compile.
public struct TimerSnapshot: Sendable, Equatable {
    public enum State: Sendable, Equatable {
        case open, running, paused
        /// A state value this app does not know: shown as UNKNOWN (S10).
        case unknown(UInt8)
    }

    public let state: State
    public let remaining: Duration
    public let sessionDuration: Duration
    public let controlsLocked: Bool
    public let emergencyActive: Bool
    /// True when the timer does not say otherwise.
    public let pauseAllowed: Bool
    public let controlLockAllowed: Bool
    public let lastReleaseReason: ReleaseReason?
    /// The owner's Maximum timer length.
    public let maximum: Duration
    public let identity: SessionIdentity
    public let receivedAt: ContinuousClock.Instant

    package init(state: State, remaining: Duration, sessionDuration: Duration, controlsLocked: Bool,
                 emergencyActive: Bool, pauseAllowed: Bool, controlLockAllowed: Bool,
                 lastReleaseReason: ReleaseReason?, maximum: Duration, identity: SessionIdentity,
                 receivedAt: ContinuousClock.Instant) {
        self.state = state
        self.remaining = remaining
        self.sessionDuration = sessionDuration
        self.controlsLocked = controlsLocked
        self.emergencyActive = emergencyActive
        self.pauseAllowed = pauseAllowed
        self.controlLockAllowed = controlLockAllowed
        self.lastReleaseReason = lastReleaseReason
        self.maximum = maximum
        self.identity = identity
        self.receivedAt = receivedAt
    }
}

/// Why the timer last opened.
public enum ReleaseReason: Sendable, Equatable {
    case boot, expired, user, emergency, adjustedToZero, shareLinkExpired, unknown
}

/// Opaque boot and session tokens, carried back to the transport that
/// produced them and never translated between transports.
public struct SessionIdentity: Sendable, Equatable {
    package enum Token: Sendable, Equatable {
        /// Bluetooth: boot ID and session sequence.
        case bluetooth(bootID: UInt32, session: UInt32)
        /// Local HTTP: `boot_id` and `session_id`.
        case http(bootID: String, sessionID: String?)
    }

    package let token: Token

    package init(_ token: Token) { self.token = token }
}
