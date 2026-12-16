import Foundation

// JSON types of the local HTTP API `/api/v1` (docs/API.md and
// docs/schemas/local/). Decoding is lenient in the same way as the Bluetooth
// frames: unknown fields are ignored, unknown enumeration strings decode to
// `unknown(raw)`, and fields added in 1.1.0 are optional with the defaults
// older firmware implies. A missing identity field (`state`, `remaining_ms`,
// `boot_id`) or a value of the wrong JSON type is malformed and throws.

/// A string enumeration that keeps values it does not know.
public protocol LenientStringEnum: Decodable, Sendable, Hashable {
    init(rawString: String)
}

extension LenientStringEnum {
    public init(from decoder: any Decoder) throws {
        self.init(rawString: try decoder.singleValueContainer().decode(String.self))
    }
}

public enum LocalTimerState: LenientStringEnum {
    case open, running, paused, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "open": self = .open
        case "running": self = .running
        case "paused": self = .paused
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalReleaseReason: LenientStringEnum {
    case boot, expired, user, emergency, adjustedToZero, shareLinkExpired, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "boot": self = .boot
        case "expired": self = .expired
        case "user": self = .user
        case "emergency": self = .emergency
        case "adjusted_to_zero": self = .adjustedToZero
        case "share_link_expired": self = .shareLinkExpired
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalWiFiState: LenientStringEnum {
    case standalone, connecting, connected, failed, disconnected
    /// V2 Bluetooth-only mode.
    case disabled
    case unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "standalone": self = .standalone
        case "connecting": self = .connecting
        case "connected": self = .connected
        case "failed": self = .failed
        case "disconnected": self = .disconnected
        case "disabled": self = .disabled
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalNetworkMode: LenientStringEnum {
    case wifi, accessPoint, bluetooth, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "wifi": self = .wifi
        case "ap": self = .accessPoint
        case "bluetooth": self = .bluetooth
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalAccessPointRole: LenientStringEnum {
    case primary, recovery, off, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "primary": self = .primary
        case "recovery": self = .recovery
        case "off": self = .off
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalAccessPointSecurity: LenientStringEnum {
    case open, wpa2, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "open": self = .open
        case "wpa2": self = .wpa2
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalUpdateDownloadState: LenientStringEnum {
    case idle, checking, downloading, installing, failed, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "idle": self = .idle
        case "checking": self = .checking
        case "downloading": self = .downloading
        case "installing": self = .installing
        case "failed": self = .failed
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalMutationAction: LenientStringEnum {
    case start, release, stop, pause, resume, adjust, lockControls, seal, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "start": self = .start
        case "release": self = .release
        case "stop": self = .stop
        case "pause": self = .pause
        case "resume": self = .resume
        case "adjust": self = .adjust
        case "lock_controls": self = .lockControls
        case "seal": self = .seal
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalWiFiScanState: LenientStringEnum {
    case idle, scanning, ready, failed, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "idle": self = .idle
        case "scanning": self = .scanning
        case "ready": self = .ready
        case "failed": self = .failed
        default: self = .unknown(rawString)
        }
    }
}

public enum LocalPairingState: LenientStringEnum {
    case idle, waitingForConnection, securingConnection, waitingForButton, secretReady
    case waitingForCommit, committing, complete, failed, unknown(String)
    public init(rawString: String) {
        switch rawString {
        case "idle": self = .idle
        case "waiting_for_connection": self = .waitingForConnection
        case "securing_connection": self = .securingConnection
        case "waiting_for_button": self = .waitingForButton
        case "secret_ready": self = .secretReady
        case "waiting_for_commit": self = .waitingForCommit
        case "committing": self = .committing
        case "complete": self = .complete
        case "failed": self = .failed
        default: self = .unknown(rawString)
        }
    }
}

extension TimerEventKind: Decodable {
    public init(from decoder: any Decoder) throws {
        self.init(name: try decoder.singleValueContainer().decode(String.self))
    }
}

/// The 24-hour ceiling, and the maximum firmware before 1.1.0 always had.
public let localDefaultMaximumDurationMS = 86_400_000

/// `GET /api/v1/status` and each SSE `status` event (docs/API.md:184-287).
public struct LocalStatus: Decodable, Sendable, Equatable {
    public let state: LocalTimerState
    public let remainingMS: Int
    public let sessionDurationMS: Int?
    public let sealed: Bool
    public let emergencyInputActive: Bool
    /// 1.1.0; `true` when absent (older firmware has no switch).
    public let pauseAllowed: Bool
    /// 1.1.0; `true` when absent.
    public let controlLockAllowed: Bool
    /// 1.1.0; 24 hours when absent.
    public let maxDurationMS: Int
    public let lastReleaseReason: LocalReleaseReason?
    public let shareLinkLimitMS: Int?
    public let shareLinksActive: Int?
    public let apiVersion: String?
    public let version: String?
    public let deviceID: String?
    public let hardwareModel: String?
    public let chipFamily: String?
    public let buildID: String?
    public let bootID: String
    /// `nil` before the first session of a boot.
    public let sessionID: String?
    public let stateRevision: Int?
    public let latestEventID: Int?
    public let deviceName: String?
    public let hostname: String?
    public let uptimeMS: Int?
    public let serverTimeMS: Int?
    public let networkMode: LocalNetworkMode?
    public let wifiState: LocalWiFiState?
    public let stationConnected: Bool?
    public let stationIP: String?
    public let otaArmed: Bool?
    public let otaWithoutPress: Bool?
    public let otaDownload: LocalUpdateDownload?
    public let identifying: Bool?

    enum CodingKeys: String, CodingKey {
        case state, remainingMS = "remaining_ms", sessionDurationMS = "session_duration_ms", sealed
        case emergencyInputActive = "emergency_input_active", pauseAllowed = "pause_allowed"
        case controlLockAllowed = "control_lock_allowed", maxDurationMS = "max_duration_ms"
        case lastReleaseReason = "last_release_reason", shareLinkLimitMS = "share_link_limit_ms"
        case shareLinksActive = "share_links_active", apiVersion = "api_version", version
        case deviceID = "device_id", hardwareModel = "hardware_model", chipFamily = "chip_family"
        case buildID = "build_id", bootID = "boot_id", sessionID = "session_id"
        case stateRevision = "state_revision", latestEventID = "latest_event_id"
        case deviceName = "device_name", hostname, uptimeMS = "uptime_ms", serverTimeMS = "server_time_ms"
        case networkMode = "network_mode", wifiState = "wifi_state", stationConnected = "station_connected"
        case stationIP = "station_ip", otaArmed = "ota_armed", otaWithoutPress = "ota_without_press"
        case otaDownload = "ota_download", identifying
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(LocalTimerState.self, forKey: .state)
        remainingMS = try c.decode(Int.self, forKey: .remainingMS)
        bootID = try c.decode(String.self, forKey: .bootID)
        sessionDurationMS = try c.decodeIfPresent(Int.self, forKey: .sessionDurationMS)
        sealed = try c.decodeIfPresent(Bool.self, forKey: .sealed) ?? false
        emergencyInputActive = try c.decodeIfPresent(Bool.self, forKey: .emergencyInputActive) ?? false
        pauseAllowed = try c.decodeIfPresent(Bool.self, forKey: .pauseAllowed) ?? true
        controlLockAllowed = try c.decodeIfPresent(Bool.self, forKey: .controlLockAllowed) ?? true
        maxDurationMS = try c.decodeIfPresent(Int.self, forKey: .maxDurationMS) ?? localDefaultMaximumDurationMS
        lastReleaseReason = try c.decodeIfPresent(LocalReleaseReason.self, forKey: .lastReleaseReason)
        shareLinkLimitMS = try c.decodeIfPresent(Int.self, forKey: .shareLinkLimitMS)
        shareLinksActive = try c.decodeIfPresent(Int.self, forKey: .shareLinksActive)
        apiVersion = try c.decodeIfPresent(String.self, forKey: .apiVersion)
        version = try c.decodeIfPresent(String.self, forKey: .version)
        deviceID = try c.decodeIfPresent(String.self, forKey: .deviceID)
        hardwareModel = try c.decodeIfPresent(String.self, forKey: .hardwareModel)
        chipFamily = try c.decodeIfPresent(String.self, forKey: .chipFamily)
        buildID = try c.decodeIfPresent(String.self, forKey: .buildID)
        sessionID = try c.decodeIfPresent(String.self, forKey: .sessionID)
        stateRevision = try c.decodeIfPresent(Int.self, forKey: .stateRevision)
        latestEventID = try c.decodeIfPresent(Int.self, forKey: .latestEventID)
        deviceName = try c.decodeIfPresent(String.self, forKey: .deviceName)
        hostname = try c.decodeIfPresent(String.self, forKey: .hostname)
        uptimeMS = try c.decodeIfPresent(Int.self, forKey: .uptimeMS)
        serverTimeMS = try c.decodeIfPresent(Int.self, forKey: .serverTimeMS)
        networkMode = try c.decodeIfPresent(LocalNetworkMode.self, forKey: .networkMode)
        wifiState = try c.decodeIfPresent(LocalWiFiState.self, forKey: .wifiState)
        stationConnected = try c.decodeIfPresent(Bool.self, forKey: .stationConnected)
        stationIP = try c.decodeIfPresent(String.self, forKey: .stationIP)
        otaArmed = try c.decodeIfPresent(Bool.self, forKey: .otaArmed)
        otaWithoutPress = try c.decodeIfPresent(Bool.self, forKey: .otaWithoutPress)
        otaDownload = try c.decodeIfPresent(LocalUpdateDownload.self, forKey: .otaDownload)
        identifying = try c.decodeIfPresent(Bool.self, forKey: .identifying)
    }
}

/// `ota_download` in the status (V2).
public struct LocalUpdateDownload: Decodable, Sendable, Equatable {
    public let state: LocalUpdateDownloadState
    public let receivedBytes: Int?
    public let totalBytes: Int?
    public let version: String?
    public let error: String?

    enum CodingKeys: String, CodingKey {
        case state, receivedBytes = "received_bytes", totalBytes = "total_bytes", version, error
    }
}

/// The `mutation` object of a successful timer mutation.
public struct LocalMutation: Decodable, Sendable, Equatable {
    public let action: LocalMutationAction
    public let changed: Bool
    /// The result is a replay of an earlier application, not a new one.
    public let duplicate: Bool
    public let operationID: String?

    enum CodingKeys: String, CodingKey {
        case action, changed, duplicate, operationID = "operation_id"
    }
}

/// A successful `/api/v1/timer/*` response: the full status plus `mutation`
/// (docs/API.md:316-334).
public struct LocalMutationResponse: Decodable, Sendable, Equatable {
    public let status: LocalStatus
    public let mutation: LocalMutation

    enum CodingKeys: String, CodingKey { case mutation }

    public init(from decoder: any Decoder) throws {
        status = try LocalStatus(from: decoder)
        mutation = try decoder.container(keyedBy: CodingKeys.self).decode(LocalMutation.self, forKey: .mutation)
    }
}

/// The error object (docs/API.md:68-84). `code` is an extensible string.
public struct LocalErrorResponse: Decodable, Sendable, Equatable {
    public let error: String
    public let code: String
    public let state: LocalTimerState?
    /// Present with `max_duration_changed`: the timer's current maximum.
    public let maxDurationMS: Int?

    enum CodingKeys: String, CodingKey {
        case error, code, state, maxDurationMS = "max_duration_ms"
    }
}

/// `GET /api/v1/events` (docs/API.md:930-989).
public struct LocalEventList: Decodable, Sendable, Equatable {
    public let bootID: String
    public let oldestEventID: Int?
    public let latestEventID: Int
    public let nextAfter: Int
    public let cursorReset: Bool
    public let truncated: Bool
    public let events: [LocalEvent]

    enum CodingKeys: String, CodingKey {
        case bootID = "boot_id", oldestEventID = "oldest_event_id", latestEventID = "latest_event_id"
        case nextAfter = "next_after", cursorReset = "cursor_reset", truncated, events
    }
}

public struct LocalEvent: Decodable, Sendable, Equatable {
    public let id: Int
    public let kind: TimerEventKind
    public let atMS: Int
    public let valueMS: Int
    public let state: LocalTimerState
    public let sealed: Bool
    public let emergencyInputActive: Bool
    public let sessionSequence: Int
    /// V2: the approved Bluetooth app that caused it; 0 or absent otherwise.
    public let bluetoothAppID: Int?
    public let viaShareLink: Bool?
    /// The name a local client reported in `X-OST-Client`. Display-only.
    public let client: String?

    enum CodingKeys: String, CodingKey {
        case id, kind = "type", atMS = "at_ms", valueMS = "value_ms", state, sealed
        case emergencyInputActive = "emergency_input_active", sessionSequence = "session_sequence"
        case bluetoothAppID = "bluetooth_app_id", viaShareLink = "via_share_link", client
    }
}

/// `GET`/`POST /api/v1/timer/limits` (docs/API.md:496-549).
public struct LocalTimerLimits: Decodable, Sendable, Equatable {
    public let maxDurationMS: Int
    public let minLimitMS: Int
    public let ceilingMS: Int
    public let recovered: Bool

    enum CodingKeys: String, CodingKey {
        case maxDurationMS = "max_duration_ms", minLimitMS = "min_limit_ms", ceilingMS = "ceiling_ms", recovered
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        maxDurationMS = try c.decode(Int.self, forKey: .maxDurationMS)
        minLimitMS = try c.decodeIfPresent(Int.self, forKey: .minLimitMS) ?? 60_000
        ceilingMS = try c.decodeIfPresent(Int.self, forKey: .ceilingMS) ?? localDefaultMaximumDurationMS
        recovered = try c.decodeIfPresent(Bool.self, forKey: .recovered) ?? false
    }
}

/// `GET`/`POST /api/v1/timer/controls` (docs/API.md:463-494).
public struct LocalTimerControls: Decodable, Sendable, Equatable {
    public let allowPause: Bool
    public let allowControlLock: Bool
    public let recovered: Bool

    enum CodingKeys: String, CodingKey {
        case allowPause = "allow_pause", allowControlLock = "allow_control_lock", recovered
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        allowPause = try c.decode(Bool.self, forKey: .allowPause)
        allowControlLock = try c.decode(Bool.self, forKey: .allowControlLock)
        recovered = try c.decodeIfPresent(Bool.self, forKey: .recovered) ?? false
    }
}

/// `GET /api/v1/capabilities` (docs/API.md:991-1126).
public struct LocalCapabilities: Decodable, Sendable, Equatable {
    public let apiVersion: String?
    public let maxDurationMS: Int
    public let hardwareModel: String?
    public let chipFamily: String?
    public let buildID: String?
    /// Feature flags; a flag this app does not know is kept and ignored.
    public let features: [String: Bool]
    public let sseClientLimit: Int?
    public let bluetoothProtocol: String?

    enum CodingKeys: String, CodingKey {
        case apiVersion = "api_version", maxDurationMS = "max_duration_ms", hardwareModel = "hardware_model"
        case chipFamily = "chip_family", buildID = "build_id", features, limits, bluetooth
    }

    struct Limits: Decodable { let sse_clients: Int? }
    struct Bluetooth: Decodable { let `protocol`: String? }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        apiVersion = try c.decodeIfPresent(String.self, forKey: .apiVersion)
        maxDurationMS = try c.decodeIfPresent(Int.self, forKey: .maxDurationMS) ?? localDefaultMaximumDurationMS
        hardwareModel = try c.decodeIfPresent(String.self, forKey: .hardwareModel)
        chipFamily = try c.decodeIfPresent(String.self, forKey: .chipFamily)
        buildID = try c.decodeIfPresent(String.self, forKey: .buildID)
        features = try c.decodeIfPresent([String: Bool].self, forKey: .features) ?? [:]
        sseClientLimit = try c.decodeIfPresent(Limits.self, forKey: .limits)?.sse_clients
        bluetoothProtocol = try c.decodeIfPresent(Bluetooth.self, forKey: .bluetooth)?.protocol
    }

    /// A documented feature flag; `false` when the timer does not report it.
    public func supports(_ feature: String) -> Bool { features[feature] ?? false }
}

/// `GET /api/v1/bluetooth` and `/bluetooth/apps` and the pairing management
/// replies (docs/API.md:1128-1331), V2 only. Only the fields the app uses.
public struct LocalBluetoothStatus: Decodable, Sendable, Equatable {
    /// Absent in the abbreviated pairing replies of docs/API.md.
    public let supported: Bool?
    public let configuredEnabled: Bool?
    public let enabled: Bool?
    public let advertisedName: String?
    public let connected: Bool?
    public let paired: Bool?
    public let pairingState: LocalPairingState?
    public let pairingActive: Bool?
    public let pairingRemainingMS: Int?
    public let approvedAppLimit: Int?
    public let approvedAppCount: Int?
    /// 0 when no app is authenticated.
    public let activeAppID: Int?
    public let approvedApps: [LocalApprovedApp]

    enum CodingKeys: String, CodingKey {
        case supported, configuredEnabled = "configured_enabled", enabled, advertisedName = "advertised_name"
        case connected, paired, pairingState = "pairing_state", pairingActive = "pairing_active"
        case pairingRemainingMS = "pairing_remaining_ms", approvedAppLimit = "approved_app_limit"
        case approvedAppCount = "approved_app_count", activeAppID = "active_app_id", approvedApps = "approved_apps"
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        supported = try c.decodeIfPresent(Bool.self, forKey: .supported)
        configuredEnabled = try c.decodeIfPresent(Bool.self, forKey: .configuredEnabled)
        enabled = try c.decodeIfPresent(Bool.self, forKey: .enabled)
        advertisedName = try c.decodeIfPresent(String.self, forKey: .advertisedName)
        connected = try c.decodeIfPresent(Bool.self, forKey: .connected)
        paired = try c.decodeIfPresent(Bool.self, forKey: .paired)
        pairingState = try c.decodeIfPresent(LocalPairingState.self, forKey: .pairingState)
        pairingActive = try c.decodeIfPresent(Bool.self, forKey: .pairingActive)
        pairingRemainingMS = try c.decodeIfPresent(Int.self, forKey: .pairingRemainingMS)
        approvedAppLimit = try c.decodeIfPresent(Int.self, forKey: .approvedAppLimit)
        approvedAppCount = try c.decodeIfPresent(Int.self, forKey: .approvedAppCount)
        activeAppID = try c.decodeIfPresent(Int.self, forKey: .activeAppID)
        approvedApps = try c.decodeIfPresent([LocalApprovedApp].self, forKey: .approvedApps) ?? []
    }
}

public struct LocalApprovedApp: Decodable, Sendable, Equatable {
    public let appID: Int
    public let label: String
    public let connected: Bool
    /// Uptime in the current boot, not a calendar time; `nil` if not seen.
    public let lastSeenAtMS: Int?

    enum CodingKeys: String, CodingKey {
        case appID = "app_id", label, connected, lastSeenAtMS = "last_seen_at_ms"
    }
}

/// The receipt when an app removes its own approval, or all approvals
/// (docs/BLUETOOTH_MANAGEMENT.md:244-266).
public struct LocalApprovalRemovedReceipt: Decodable, Sendable, Equatable {
    public let approvalRemoved: Bool
    public let disconnecting: Bool

    enum CodingKeys: String, CodingKey {
        case approvalRemoved = "approval_removed", disconnecting
    }
}

/// `GET /api/v1/wifi/status` and management `0x40` (docs/API.md:588-637).
public struct LocalWiFiStatus: Decodable, Sendable, Equatable {
    public let state: LocalWiFiState
    public let networkMode: LocalNetworkMode
    /// V2: Bluetooth-only mode may be offered only when this is `true`.
    public let wifiSuspendSupported: Bool
    public let wifiDisconnectRestoreSupported: Bool
    public let savedSSID: String?
    public let connectedSSID: String?
    public let targetSSID: String?
    public let lastAttemptedSSID: String?
    public let rssiDBM: Int?
    public let stationIP: String?
    public let stationMAC: String?
    public let lastError: String?
    public let retryInMS: Int?
    public let stationRetryPaused: Bool?
    public let accessPointRunning: Bool?
    public let accessPointRole: LocalAccessPointRole?
    public let accessPointSSID: String?
    public let accessPointClients: Int?
    public let accessPointSecurity: LocalAccessPointSecurity?
    public let accessPointPasswordSet: Bool?
    public let accessPointUsesDeviceName: Bool?

    enum CodingKeys: String, CodingKey {
        case state, networkMode = "network_mode", wifiSuspendSupported = "wifi_suspend_supported"
        case wifiDisconnectRestoreSupported = "wifi_disconnect_restore_supported"
        case savedSSID = "saved_ssid", connectedSSID = "connected_ssid", targetSSID = "target_ssid"
        case lastAttemptedSSID = "last_attempted_ssid", rssiDBM = "rssi_dbm", stationIP = "station_ip"
        case stationMAC = "station_mac", lastError = "last_error", retryInMS = "retry_in_ms"
        case stationRetryPaused = "station_retry_paused", accessPointRunning = "ap_running"
        case accessPointRole = "ap_role", accessPointSSID = "ap_ssid", accessPointClients = "ap_clients"
        case accessPointSecurity = "ap_security", accessPointPasswordSet = "ap_password_set"
        case accessPointUsesDeviceName = "ap_uses_device_name"
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(LocalWiFiState.self, forKey: .state)
        networkMode = try c.decode(LocalNetworkMode.self, forKey: .networkMode)
        wifiSuspendSupported = try c.decodeIfPresent(Bool.self, forKey: .wifiSuspendSupported) ?? false
        wifiDisconnectRestoreSupported = try c.decodeIfPresent(Bool.self, forKey: .wifiDisconnectRestoreSupported) ?? false
        savedSSID = try c.decodeIfPresent(String.self, forKey: .savedSSID)
        connectedSSID = try c.decodeIfPresent(String.self, forKey: .connectedSSID)
        targetSSID = try c.decodeIfPresent(String.self, forKey: .targetSSID)
        lastAttemptedSSID = try c.decodeIfPresent(String.self, forKey: .lastAttemptedSSID)
        rssiDBM = try c.decodeIfPresent(Int.self, forKey: .rssiDBM)
        stationIP = try c.decodeIfPresent(String.self, forKey: .stationIP)
        stationMAC = try c.decodeIfPresent(String.self, forKey: .stationMAC)
        lastError = try c.decodeIfPresent(String.self, forKey: .lastError)
        retryInMS = try c.decodeIfPresent(Int.self, forKey: .retryInMS)
        stationRetryPaused = try c.decodeIfPresent(Bool.self, forKey: .stationRetryPaused)
        accessPointRunning = try c.decodeIfPresent(Bool.self, forKey: .accessPointRunning)
        accessPointRole = try c.decodeIfPresent(LocalAccessPointRole.self, forKey: .accessPointRole)
        accessPointSSID = try c.decodeIfPresent(String.self, forKey: .accessPointSSID)
        accessPointClients = try c.decodeIfPresent(Int.self, forKey: .accessPointClients)
        accessPointSecurity = try c.decodeIfPresent(LocalAccessPointSecurity.self, forKey: .accessPointSecurity)
        accessPointPasswordSet = try c.decodeIfPresent(Bool.self, forKey: .accessPointPasswordSet)
        accessPointUsesDeviceName = try c.decodeIfPresent(Bool.self, forKey: .accessPointUsesDeviceName)
    }
}

/// `POST`/`GET /api/v1/wifi/scan` and management `0x60`/`0x61` (docs/API.md:555-586).
public struct LocalWiFiScan: Decodable, Sendable, Equatable {
    public struct Network: Decodable, Sendable, Equatable {
        public let ssid: String
        public let rssi: Int
        public let secure: Bool
    }

    public let state: LocalWiFiScanState
    public let retryInMS: Int
    public let networks: [Network]

    enum CodingKeys: String, CodingKey { case state, retryInMS = "retry_in_ms", networks }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(LocalWiFiScanState.self, forKey: .state)
        retryInMS = try c.decodeIfPresent(Int.self, forKey: .retryInMS) ?? 0
        networks = try c.decodeIfPresent([Network].self, forKey: .networks) ?? []
    }
}

public enum LocalAPI {
    /// Decodes a local API JSON body, reporting any failure as `ProtocolError`.
    public static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        do {
            return try JSONDecoder().decode(type, from: data)
        } catch {
            throw ProtocolError(.malformed, "\(T.self) did not decode")
        }
    }
}
