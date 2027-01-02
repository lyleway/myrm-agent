// [INPUT] Incoming pairing link URL strings and shared Rust `parsePairingLink`.
// [OUTPUT] `PairingLinkPreview` safe confirmation metadata (origin, channel, fingerprint).
// [POS] In-memory preview only; never persists the raw pairing link or pair token.

import Foundation

public struct PairingLinkPreview: Equatable, Sendable, Identifiable {
    public let id: String
    public let displayName: String
    public let origin: String
    public let channelCode: String
    public let publicKeyFingerprint: String

    public init(
        id: String,
        displayName: String,
        origin: String,
        channelCode: String,
        publicKeyFingerprint: String
    ) {
        self.id = id
        self.displayName = displayName
        self.origin = origin
        self.channelCode = channelCode
        self.publicKeyFingerprint = publicKeyFingerprint
    }

    public var channelLabel: String {
        switch channelCode {
        case "lan":
            return "Local network"
        case "tailscale":
            return "Tailscale"
        case "selfHostedRelay":
            return "Self-hosted relay"
        default:
            return "Public tunnel"
        }
    }

    /// Parses a pairing link without writing credentials or host records.
    public static func parse(link: String) throws -> PairingLinkPreview {
        let trimmed = link.trimmingCharacters(in: .whitespacesAndNewlines)
        let info: PairingLinkInfo
        do {
            info = try parsePairingLink(link: trimmed)
        } catch let error as CoreError {
            throw PairingLinkPreviewError.invalidLink(error.errorDescription ?? "invalid pairing link")
        }
        guard let desktopKey = info.desktopPublicKeyB64, !desktopKey.isEmpty else {
            throw PairingLinkPreviewError.missingDesktopKey
        }
        guard let fingerprint = HostIdentity.publicKeyFingerprint(publicKeyB64: desktopKey) else {
            throw PairingLinkPreviewError.invalidPublicKey
        }
        return PairingLinkPreview(
            id: HostIdentity.profileID(for: info),
            displayName: HostIdentity.displayName(for: info),
            origin: info.origin,
            channelCode: HostIdentity.channelCode(info.channel),
            publicKeyFingerprint: fingerprint
        )
    }
}

public enum PairingLinkPreviewError: Error, LocalizedError, Equatable {
    case invalidLink(String)
    case missingDesktopKey
    case invalidPublicKey

    public var errorDescription: String? {
        switch self {
        case .invalidLink(let detail):
            return "Invalid pairing link: \(detail)"
        case .missingDesktopKey:
            return "The pairing link has no desktop E2EE public key."
        case .invalidPublicKey:
            return "The desktop public key in the link is invalid."
        }
    }
}
