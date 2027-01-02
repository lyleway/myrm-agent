// [INPUT] Desktop chat detail/messages/takeover snapshot HTTP responses.
// [OUTPUT] Typed chat history pagination and browser takeover snapshot DTOs.
// [POS] Pure decoding models for chat history pagination and read-only takeover preview.

import Foundation

public struct ChatDetailEnvelope: Decodable, Sendable, Equatable {
    public let data: ChatDetailData

    public init(data: ChatDetailData) {
        self.data = data
    }
}

public struct ChatDetailData: Decodable, Sendable, Equatable {
    public let chat: ChatDetailInfo

    public init(chat: ChatDetailInfo) {
        self.chat = chat
    }
}

public struct ChatDetailInfo: Decodable, Sendable, Equatable {
    public let id: String
    public let actionMode: String?
    public let agentId: String?

    public init(id: String, actionMode: String?, agentId: String?) {
        self.id = id
        self.actionMode = actionMode
        self.agentId = agentId
    }

    enum CodingKeys: String, CodingKey {
        case id
        case actionMode
        case agentId = "agent_id"
    }
}

public struct ChatMessagesEnvelope: Decodable, Sendable, Equatable {
    public let data: ChatMessagesPage

    public init(data: ChatMessagesPage) {
        self.data = data
    }
}

public struct ChatMessagesPage: Decodable, Sendable, Equatable {
    public let messages: [ChatMessageRecord]
    public let hasMore: Bool
    public let nextCursor: String?

    public init(messages: [ChatMessageRecord], hasMore: Bool, nextCursor: String?) {
        self.messages = messages
        self.hasMore = hasMore
        self.nextCursor = nextCursor
    }

    public var displayLines: [ChatMessageLine] {
        messages.compactMap { record in
            guard let content = record.content, !content.isEmpty else { return nil }
            if record.role == "user" {
                return ChatMessageLine(role: .user, text: content, messageId: record.messageId)
            }
            if record.role == "assistant" {
                return ChatMessageLine(role: .assistant, text: content, messageId: record.messageId)
            }
            return nil
        }
    }

    enum CodingKeys: String, CodingKey {
        case messages
        case hasMore = "has_more"
        case nextCursor = "next_cursor"
    }
}

public struct ChatMessageRecord: Decodable, Sendable, Equatable {
    public let messageId: String?
    public let role: String
    public let content: String?

    public init(messageId: String?, role: String, content: String?) {
        self.messageId = messageId
        self.role = role
        self.content = content
    }
}

public struct ChatMessageLine: Equatable, Sendable {
    public enum Role: Equatable, Sendable {
        case user
        case assistant
    }

    public let role: Role
    public let text: String
    public let messageId: String?

    public init(role: Role, text: String, messageId: String?) {
        self.role = role
        self.text = text
        self.messageId = messageId
    }
}

public struct TakeoverSnapshotEnvelope: Decodable, Sendable, Equatable {
    public let data: TakeoverSnapshot

    public init(data: TakeoverSnapshot) {
        self.data = data
    }
}

public struct TakeoverSnapshot: Decodable, Sendable, Equatable {
    public let screenshotBase64: String?
    public let mimeType: String?
    public let pageURL: String?
    public let pageTitle: String?
    public let viewportWidth: Int?
    public let viewportHeight: Int?

    public init(
        screenshotBase64: String?,
        mimeType: String?,
        pageURL: String?,
        pageTitle: String?,
        viewportWidth: Int?,
        viewportHeight: Int?
    ) {
        self.screenshotBase64 = screenshotBase64
        self.mimeType = mimeType
        self.pageURL = pageURL
        self.pageTitle = pageTitle
        self.viewportWidth = viewportWidth
        self.viewportHeight = viewportHeight
    }

    public var imageData: Data? {
        guard let screenshotBase64, !screenshotBase64.isEmpty else { return nil }
        guard let data = Data(base64Encoded: screenshotBase64), !data.isEmpty else { return nil }
        return data
    }

    enum CodingKeys: String, CodingKey {
        case screenshotBase64 = "screenshot_base64"
        case mimeType = "mime_type"
        case pageURL = "page_url"
        case pageTitle = "page_title"
        case viewportWidth = "viewport_width"
        case viewportHeight = "viewport_height"
    }
}
