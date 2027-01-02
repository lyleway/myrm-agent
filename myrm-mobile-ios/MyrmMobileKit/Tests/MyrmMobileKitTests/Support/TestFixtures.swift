// [INPUT] Shared test constants and synthetic wire payloads.
// [OUTPUT] `TestFixtures` helpers for pairing links, pair tokens and tool approval events.
// [POS] Test-only fixture factory; hosts use only `.example` / `.local` names.

import Foundation
@testable import MyrmMobileKit

enum TestFixtures {
    static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    static func fakeDesktopKey(seed: UInt8 = 0xAB) -> String {
        base64URL(Data(repeating: seed, count: 32))
    }

    static func pairToken(
        chatID: String = "chat-live",
        purpose: String = "mobile_hub",
        jti: String = "fixture-jti",
        exp: Int64 = 1_900_000_000
    ) -> String {
        let payload: JSONValue = .object([
            "chat_id": .string(chatID),
            "purpose": .string(purpose),
            "exp": .integer(exp),
            "iat": .integer(1_799_996_400),
            "jti": .string(jti),
        ])
        let data = (try? JSONEncoder().encode(payload)) ?? Data("{}".utf8)
        return base64URL(data) + ".signature"
    }

    static func pairingLink(
        origin: String = "https://phone.example",
        key: String = fakeDesktopKey(),
        token: String = pairToken()
    ) -> String {
        "\(origin)/mobile#e2ee=\(key)&pair=\(token)"
    }

    static func hostProfile(
        profileID: String = "host-test",
        baseURL: String = "https://phone.example",
        channel: MobileChannel = .publicTunnel
    ) -> HostProfile {
        HostProfile(
            profileId: profileID,
            baseUrl: baseURL,
            channel: channel,
            relayDeviceId: nil,
            registeredProjects: []
        )
    }

    static func approvalEventBlock() -> String {
        let payload: JSONValue = .object([
            "type": .string("tool_approval_request"),
            "messageId": .string("msg-1"),
            "chatId": .string("chat-1"),
            "interruptId": .string("int-1"),
            "data": .object([
                "actionRequests": .array([
                    .object([
                        "action": .string("files_write"),
                        "args": .object([
                            "path": .string("/tmp/a"),
                            "count": .integer(2),
                            "dry_run": .bool(false),
                        ]),
                        "description": .string("Write a file"),
                        "domains": .array([.string("filesystem")]),
                        "reasonCode": .string("write"),
                        "reasonSubject": .string("notes.txt"),
                    ]),
                    .object([
                        "action": .string("shell_exec"),
                        "args": .object([
                            "cmd": .string("echo hi"),
                        ]),
                        "description": .string("Run shell command"),
                    ]),
                ]),
                "reviewConfigs": .array([
                    .object([
                        "allowedDecisions": .array([.string("approve"), .string("deny")]),
                        "actionDigest": .string("digest-0"),
                        "isSpend": .bool(true),
                        "spendAmount": .number(12),
                        "spendCurrency": .string("USD"),
                        "irreversibleDestructive": .bool(true),
                        "heldForPerson": .bool(true),
                    ]),
                    .object([
                        "allowedDecisions": .array([.string("deny")]),
                        "smartDenied": .bool(true),
                        "requiresDualInsurance": .bool(true),
                        "domainApproval": .bool(true),
                        "sociallyIrreversible": .bool(true),
                    ]),
                ]),
                "extensions": .object([
                    "timeout": .object([
                        "seconds": .integer(60),
                        "behavior": .string("deny"),
                        "expiresAt": .integer(1_900_000_000),
                    ]),
                    "displayMode": .string("approval"),
                    "approval": .object([
                        "requestId": .string("req-1"),
                        "batchSize": .integer(2),
                    ]),
                ]),
            ]),
        ])
        let data = (try? JSONEncoder().encode(payload)) ?? Data("{}".utf8)
        return "data: \(String(decoding: data, as: UTF8.self))\n\n"
    }
}
