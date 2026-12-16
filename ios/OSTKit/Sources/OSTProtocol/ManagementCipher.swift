import CommonCrypto
import Foundation

// The only file in OSTKit that imports CommonCrypto (enforced by
// ios/Scripts/check_policy.py). CryptoKit has no AES-CTR, and the management
// extension encrypts secrets with AES-128-CTR
// (docs/BLUETOOTH_MANAGEMENT.md:117-130). This calls the system's AES-CTR; it
// implements no cryptography of its own.

enum ManagementCipher {
    /// AES-128-CTR with a big-endian 128-bit counter block. Encryption and
    /// decryption are the same operation.
    static func aes128CTR(key: Data, iv: Data, input: Data) throws -> Data {
        guard key.count == kCCKeySizeAES128, iv.count == kCCBlockSizeAES128 else {
            throw ProtocolError(.invalidArgument, "AES-128-CTR needs a 16-byte key and IV")
        }
        if input.isEmpty { return Data() }
        let keyBytes = [UInt8](key)
        let ivBytes = [UInt8](iv)
        let inBytes = [UInt8](input)
        var cryptor: CCCryptorRef?
        let created = CCCryptorCreateWithMode(
            CCOperation(kCCEncrypt), CCMode(kCCModeCTR), CCAlgorithm(kCCAlgorithmAES),
            CCPadding(ccNoPadding), ivBytes, keyBytes, keyBytes.count,
            nil, 0, 0, CCModeOptions(kCCModeOptionCTR_BE), &cryptor)
        guard created == CCCryptorStatus(kCCSuccess), let cryptor else {
            throw ProtocolError(.invalidArgument, "AES-128-CTR could not be set up (\(created))")
        }
        defer { CCCryptorRelease(cryptor) }
        var output = [UInt8](repeating: 0, count: inBytes.count)
        var moved = 0
        let status = CCCryptorUpdate(cryptor, inBytes, inBytes.count, &output, output.count, &moved)
        guard status == CCCryptorStatus(kCCSuccess), moved == inBytes.count else {
            throw ProtocolError(.invalidArgument, "AES-128-CTR failed (\(status))")
        }
        return Data(output)
    }
}
