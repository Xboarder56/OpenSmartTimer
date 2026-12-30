import Testing
@testable import OSTProtocol

/// Every host form of docs/API.md:102, as `HttpRequestFields::localHost`
/// (src/HttpRequestFields.cpp:229-268) decides them, plus the forms where the
/// app is deliberately stricter than the timer.
@Suite struct TimerEndpointTests {
    @Test(arguments: [
        // An IP address.
        "192.168.1.42", "10.0.0.7", "192.168.1.42:80", "192.168.1.42.", "10.0.0.0",
        // Digits inside a name, or a label starting 0 but not 0x.
        "timer2", "2timer", "0timer", "x0x7f",
        // A single-label name.
        "smarttimer", "SmartTimer", "smart-timer", "smarttimer:8080", "smarttimer.",
        // Each private suffix, in any case, with a trailing dot or a port.
        "smarttimer.local", "smarttimer.lan", "smarttimer.home.arpa", "smarttimer.internal",
        "smarttimer.localdomain", "smarttimer.home", "SMARTTIMER.LOCAL", "smarttimer.local.",
        "smarttimer.local:80", "kitchen.timers.lan",
        // A bare suffix word is a single label.
        "local", "home",
    ])
    func acceptedHost(host: String) {
        #expect((try? TimerEndpoint.validate(hostHeader: host).get()) != nil, "\(host)")
    }

    @Test(arguments: [
        ("", TimerEndpoint.Refusal.empty),
        (".", .empty),
        (":80", .empty),
        // A name under a public domain, including one that only contains a suffix.
        ("timer.example.com", .notALocalName),
        ("x.local.example.com", .notALocalName),
        ("smarttimer.localhost", .notALocalName),
        ("evil.homes", .notALocalName),
        // Characters the timer refuses.
        ("smart_timer", .invalidCharacter),
        ("smart timer", .invalidCharacter),
        ("smärttimer.local", .invalidCharacter),
        ("a..local", .invalidCharacter),
        // Ports.
        ("smarttimer:", .invalidPort),
        ("smarttimer:http", .invalidPort),
        ("smarttimer:0", .invalidPort),
        ("smarttimer:65536", .invalidPort),
        // IPv6: the timer accepts a bracketed literal; a V2 is IPv4-only, so the app refuses it.
        ("[fe80::1]", .ipv6NotSupported),
        ("[fe80::1]:80", .ipv6NotSupported),
        ("fe80::1", .ipv6NotSupported),
        // Digits and dots that are not an IPv4 address (the timer accepts these).
        ("1.2.3", .invalidIPv4Address),
        ("256.1.1.1", .invalidIPv4Address),
        ("1.2.3.4.5", .invalidIPv4Address),
        ("1..2.3", .invalidIPv4Address),
        // A leading zero is ambiguous: inet_aton reads 010 as octal (8), while
        // getaddrinfo on macOS returns 10.0.0.1. The parsers disagree, so refuse it.
        ("010.0.0.1", .invalidIPv4Address),
        ("192.168.001.042", .invalidIPv4Address),
        // A single label getaddrinfo reads as 127.0.0.1.
        ("2130706433", .numericName),
        ("2130706433:80", .numericName),
        ("2130706433.", .numericName),
        ("0", .numericName),
        ("0x7f000001", .numericName),
        ("0X7F000001", .numericName),
        ("0x7f000001:8080", .numericName),
        ("0xtimer", .numericName),
    ] as [(String, TimerEndpoint.Refusal)])
    func refusedHost(host: String, refusal: TimerEndpoint.Refusal) {
        #expect(TimerEndpoint.validate(hostHeader: host) == .failure(refusal), "\(host)")
    }

    @Test func longestNameIsBounded() {
        let label = String(repeating: "a", count: 63)
        let long = [label, label, label, label].joined(separator: ".") + ".lan"
        #expect(long.utf8.count > 253)
        #expect(TimerEndpoint.validate(hostHeader: long) == .failure(.tooLong))
    }

    @Test func typedAddresses() throws {
        let typed = try TimerEndpoint.parse("  http://SmartTimer.local:8080/ ").get()
        #expect(typed.host == "SmartTimer.local" && typed.port == 8080)
        #expect(typed.baseURL.absoluteString == "http://SmartTimer.local:8080")
        #expect(try TimerEndpoint.parse("192.168.1.42").get().baseURL.absoluteString == "http://192.168.1.42")
        #expect(TimerEndpoint.parse("https://smarttimer.local") == .failure(.unsupportedScheme))
        #expect(TimerEndpoint.parse("ftp://smarttimer.local") == .failure(.unsupportedScheme))
        #expect(TimerEndpoint.parse("http://smarttimer.local/api/v1/status") == .failure(.unexpectedPath))
        #expect(TimerEndpoint.parse("http://user@smarttimer.local") == .failure(.invalidCharacter))
        #expect(TimerEndpoint.parse("http://timer.example.com") == .failure(.notALocalName))
    }
}
