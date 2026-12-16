import Foundation

/// GATT identifiers of `ost-ble/1` (docs/BLUETOOTH.md, "GATT characteristics";
/// docs/BLUETOOTH_MANAGEMENT.md, "Discovery").
public enum BLEUUID {
    public static let service = UUID(uuidString: "70ba26f4-2f3d-44df-9b73-bfb3d3625961")!
    public static let protocolInformation = UUID(uuidString: "8d826f5b-7282-499f-bbde-fe361c19a8ed")!
    public static let capabilities = UUID(uuidString: "6fb27438-e619-4291-ae73-448a1e973c5a")!
    public static let systemInformation = UUID(uuidString: "f00df299-464f-4921-9285-7749593b1144")!
    public static let liveStatus = UUID(uuidString: "d1a93d5e-d4fe-434e-acc6-42d86d79ab63")!
    public static let eventDetail = UUID(uuidString: "917421bb-67a0-4b34-92a5-5219427a670c")!
    public static let controlChallenge = UUID(uuidString: "eab30710-b1bb-42eb-ba07-115d18d91f64")!
    public static let controlCommand = UUID(uuidString: "1fa0980f-7224-4d51-a315-c84fde9cbdc5")!
    public static let controlResult = UUID(uuidString: "2df3b9a1-f2ad-4660-97f5-14325d9eb6db")!
    public static let pairingSecret = UUID(uuidString: "546d8ce1-3570-4f2b-a1d8-c5632cb4f091")!
    public static let pairingNickname = UUID(uuidString: "63af724d-0379-4191-b785-4e6baa457612")!
    public static let managementRequest = UUID(uuidString: "4b546245-44a0-4cd0-9eed-8be6c51195ba")!
    public static let managementResponse = UUID(uuidString: "93b52e61-25f4-46a6-a597-5724013f60f9")!
}

/// A timer state byte (status byte 1, result byte 6, event byte 2).
public enum BLETimerState: Sendable, Equatable, Hashable {
    case open, running, paused
    /// A value this app does not know. Shown as UNKNOWN, never as open (S10).
    case unknown(UInt8)

    public init(byte: UInt8) {
        switch byte {
        case 0: self = .open
        case 1: self = .running
        case 2: self = .paused
        default: self = .unknown(byte)
        }
    }
}

/// Why the timer last opened (status byte 3, result byte 7).
/// Order from `bluetooth-app/app.js` `RELEASE_REASONS`.
public enum BLEReleaseReason: Sendable, Equatable, Hashable {
    case boot, expired, user, emergency, adjustedToZero, shareLinkExpired
    case unknown(UInt8)

    public init(byte: UInt8) {
        switch byte {
        case 0: self = .boot
        case 1: self = .expired
        case 2: self = .user
        case 3: self = .emergency
        case 4: self = .adjustedToZero
        case 5: self = .shareLinkExpired
        default: self = .unknown(byte)
        }
    }
}

/// Control result codes (docs/BLUETOOTH.md:450-455).
public enum BLEResultCode: Sendable, Equatable, Hashable {
    case applied, invalidFrame, unauthorized, staleBoot, staleSession, invalidState
    case invalidDuration, emergencyInputActive, controlsLocked, maximumDurationReached
    case unsupportedOpcode, operationConflict, systemTransition, controlDisabled
    /// A code newer than this app. A known refusal, not an unknown outcome.
    case unknown(UInt8)

    public init(byte: UInt8) {
        switch byte {
        case 0: self = .applied
        case 1: self = .invalidFrame
        case 2: self = .unauthorized
        case 3: self = .staleBoot
        case 4: self = .staleSession
        case 5: self = .invalidState
        case 6: self = .invalidDuration
        case 7: self = .emergencyInputActive
        case 8: self = .controlsLocked
        case 9: self = .maximumDurationReached
        case 10: self = .unsupportedOpcode
        case 11: self = .operationConflict
        case 12: self = .systemTransition
        case 13: self = .controlDisabled
        default: self = .unknown(byte)
        }
    }

    public var byte: UInt8 {
        switch self {
        case .applied: 0
        case .invalidFrame: 1
        case .unauthorized: 2
        case .staleBoot: 3
        case .staleSession: 4
        case .invalidState: 5
        case .invalidDuration: 6
        case .emergencyInputActive: 7
        case .controlsLocked: 8
        case .maximumDurationReached: 9
        case .unsupportedOpcode: 10
        case .operationConflict: 11
        case .systemTransition: 12
        case .controlDisabled: 13
        case .unknown(let raw): raw
        }
    }
}

/// Timer event types shared by the Bluetooth event frame (numeric,
/// docs/BLUETOOTH.md:515-526) and the local API's event list (names,
/// `docs/schemas/local/common.schema.json` `EventType`).
public enum TimerEventKind: Sendable, Equatable, Hashable {
    case boot, started, remainingSet, paused, resumed, adjusted, controlsLocked, expired
    case openedByUser, emergencyRelease, emergencyInputActivated, emergencyInputCleared
    case adjustedToZero, wifiConnecting, wifiConnected, wifiFailed, standaloneMode
    case wifiDisconnected, dhcpTimeout, otaStarted, otaSucceeded, otaFailed
    case restartRequested, deviceRenamed, identifyStarted, accessPointConfigured
    case bluetoothPairingStarted, bluetoothPairingCompleted, bluetoothPairingRevoked
    case shareLinkExpired, otaWithoutPressChanged, maxDurationChanged
    /// A Bluetooth event code newer than this app; ignored rather than shown
    /// as another event (docs/BLUETOOTH.md:525-526).
    case unknownCode(UInt8)
    /// A local API event name newer than this app.
    case unknownName(String)

    /// In code order: index `n` is Bluetooth event code `n`; the string is the
    /// local API name.
    static let table: [(TimerEventKind, String)] = [
        (.boot, "boot"), (.started, "started"), (.remainingSet, "remaining_set"),
        (.paused, "paused"), (.resumed, "resumed"), (.adjusted, "adjusted"),
        (.controlsLocked, "controls_locked"), (.expired, "expired"),
        (.openedByUser, "opened_by_user"), (.emergencyRelease, "emergency_release"),
        (.emergencyInputActivated, "emergency_input_activated"),
        (.emergencyInputCleared, "emergency_input_cleared"), (.adjustedToZero, "adjusted_to_zero"),
        (.wifiConnecting, "wifi_connecting"), (.wifiConnected, "wifi_connected"),
        (.wifiFailed, "wifi_failed"), (.standaloneMode, "wifi_standalone"),
        (.wifiDisconnected, "wifi_disconnected"), (.dhcpTimeout, "wifi_dhcp_timeout"),
        (.otaStarted, "ota_started"), (.otaSucceeded, "ota_succeeded"), (.otaFailed, "ota_failed"),
        (.restartRequested, "restart_requested"), (.deviceRenamed, "device_renamed"),
        (.identifyStarted, "identify_started"), (.accessPointConfigured, "access_point_configured"),
        (.bluetoothPairingStarted, "bluetooth_pairing_started"),
        (.bluetoothPairingCompleted, "bluetooth_pairing_completed"),
        (.bluetoothPairingRevoked, "bluetooth_pairing_revoked"),
        (.shareLinkExpired, "share_link_expired"),
        (.otaWithoutPressChanged, "ota_without_press_changed"),
        (.maxDurationChanged, "max_duration_changed"),
    ]

    public init(code: UInt8) {
        let index = Int(code)
        self = index < Self.table.count ? Self.table[index].0 : .unknownCode(code)
    }

    public init(name: String) {
        self = Self.table.first(where: { $0.1 == name })?.0 ?? .unknownName(name)
    }

    /// True for a value this app does not recognise.
    public var isUnknown: Bool {
        switch self {
        case .unknownCode, .unknownName: true
        default: false
        }
    }
}
