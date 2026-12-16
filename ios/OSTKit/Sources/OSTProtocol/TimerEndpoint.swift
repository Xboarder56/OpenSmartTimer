import Foundation

/// The address of a timer on the local network.
///
/// Only host forms the timer itself accepts are allowed (docs/API.md:102;
/// `HttpRequestFields::localHost`, src/HttpRequestFields.cpp:229-268): an IP
/// address, a single-label name, or a name under a private suffix. Anything
/// else gets `403 host_rejected` from the timer, so the app refuses it before
/// sending. The app is stricter than the timer in three ways, all of which
/// only refuse more:
/// - IPv6 literals are refused: a V2 is IPv4-only (design spec 7.6);
/// - a name made only of digits and dots must be a valid dotted-quad IPv4
///   address (the timer accepts any such string);
/// - empty labels (`a..local`) and port 0 are refused;
/// - a single label that is all digits (`2130706433`) or starts with `0x`
///   (`0x7f000001`) is refused, because `getaddrinfo` reads it as an address
///   rather than a name; a dotted-quad part with a leading zero (`010`) is
///   refused because address parsers disagree on it (octal or decimal).
/// Only plain `http` is used: the timer has no TLS listener (docs/API.md:5).
public struct TimerEndpoint: Sendable, Equatable, Hashable, CustomStringConvertible {
    public enum Refusal: Error, Sendable, Equatable {
        case empty
        case tooLong
        case unsupportedScheme
        case unexpectedPath
        case invalidPort
        case ipv6NotSupported
        case invalidCharacter
        case invalidIPv4Address
        /// A dotted name outside the private suffixes, such as a public domain.
        case notALocalName
        /// A single label `getaddrinfo` would read as a number, not a name.
        case numericName
    }

    /// Suffixes the timer accepts for a dotted name (src/HttpRequestFields.cpp:263).
    public static let privateSuffixes = [".local", ".lan", ".home.arpa", ".internal", ".localdomain", ".home"]

    /// The host without a trailing dot, as entered (names compare case-insensitively).
    public let host: String
    public let port: Int?

    public var description: String { port.map { "\(host):\($0)" } ?? host }

    /// `http://host[:port]`.
    public var baseURL: URL {
        var components = URLComponents()
        components.scheme = "http"
        components.host = host
        components.port = port
        return components.url!
    }

    /// Parses what a person typed: `host`, `host:port`, or the same with an
    /// `http://` prefix and an optional trailing `/`.
    public static func parse(_ input: String) -> Result<TimerEndpoint, Refusal> {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        if let schemeEnd = text.range(of: "://") {
            guard text[..<schemeEnd.lowerBound].lowercased() == "http" else { return .failure(.unsupportedScheme) }
            text = String(text[schemeEnd.upperBound...])
            if text.hasSuffix("/") { text.removeLast() }
            if text.contains("/") || text.contains("?") || text.contains("#") { return .failure(.unexpectedPath) }
        }
        return validate(hostHeader: text)
    }

    /// Validates a `Host` value (`host` or `host:port`) as the timer does.
    public static func validate(hostHeader text: String) -> Result<TimerEndpoint, Refusal> {
        guard !text.isEmpty else { return .failure(.empty) }
        guard text.utf8.count <= 253 else { return .failure(.tooLong) }
        if text.hasPrefix("[") { return .failure(.ipv6NotSupported) }

        var name = Substring(text)
        var port: Int?
        if let colon = text.firstIndex(of: ":") {
            let digits = text[text.index(after: colon)...]
            guard !digits.isEmpty, digits.allSatisfy({ $0.isASCII && $0.isNumber }),
                  digits.count <= 5, let value = Int(digits), (1...65_535).contains(value) else {
                // A second colon means an unbracketed IPv6 literal.
                return .failure(digits.contains(":") ? .ipv6NotSupported : .invalidPort)
            }
            port = value
            name = text[..<colon]
        }
        if name.hasSuffix(".") { name = name.dropLast() }
        guard !name.isEmpty else { return .failure(.empty) }

        var hasDot = false
        var digitsAndDotsOnly = true
        for scalar in name.unicodeScalars {
            let c = scalar.value
            let letter = (0x61...0x7a).contains(c) || (0x41...0x5a).contains(c)
            let digit = (0x30...0x39).contains(c)
            if c == 0x2e { hasDot = true } else if !digit { digitsAndDotsOnly = false }
            guard letter || digit || c == 0x2d || c == 0x2e else { return .failure(.invalidCharacter) }
        }
        if name.split(separator: ".", omittingEmptySubsequences: false).contains(where: \.isEmpty) {
            return .failure(hasDot && digitsAndDotsOnly ? .invalidIPv4Address : .invalidCharacter)
        }
        let host = String(name)
        if !hasDot {
            let lower = host.lowercased()
            if digitsAndDotsOnly || lower.hasPrefix("0x") { return .failure(.numericName) }
            return .success(TimerEndpoint(host: host, port: port))
        }
        if digitsAndDotsOnly {
            return isDottedQuad(host) ? .success(TimerEndpoint(host: host, port: port)) : .failure(.invalidIPv4Address)
        }
        let lower = host.lowercased()
        guard privateSuffixes.contains(where: { lower.hasSuffix($0) }) else { return .failure(.notALocalName) }
        return .success(TimerEndpoint(host: host, port: port))
    }

    private static func isDottedQuad(_ host: String) -> Bool {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 4 && parts.allSatisfy { part in
            part.count <= 3 && UInt8(part) != nil && (part.count == 1 || !part.hasPrefix("0"))
        }
    }

    private init(host: String, port: Int?) {
        self.host = host
        self.port = port
    }
}
