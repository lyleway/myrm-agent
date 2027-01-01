// [INPUT] REST envelopes from the desktop mobile routes and SSE chat stream events.
// [OUTPUT] Decodable API models, `ChatLine` and `SSEEventParser`.
// [POS] App-facing typed payloads; no secret fields and only registered project ids/names are rendered.

import Foundation
import MyrmMobileKit

struct SpawnOptionsEnvelope: Decodable, Sendable {
    let data: SpawnOptions
}

struct SpawnOptions: Decodable, Sendable, Equatable {
    struct Agent: Decodable, Sendable, Equatable, Identifiable {
        let id: String
        let name: String
        let avatar: String?
    }

    struct Project: Decodable, Sendable, Equatable, Identifiable {
        let id: String
        let name: String
        let color: String?
    }

    let agents: [Agent]
    let projects: [Project]
    let defaultAgentId: String?
}

struct ChatDetailEnvelope: Decodable, Sendable {
    let data: ChatDetailData
}

struct ChatDetailData: Decodable, Sendable {
    let chat: ChatDetailInfo
}

struct ChatDetailInfo: Decodable, Sendable {
    let id: String
    let actionMode: String?
    let agentId: String?

    enum CodingKeys: String, CodingKey {
        case id
        case actionMode
        case agentId = "agent_id"
    }
}

struct ChatMessagesEnvelope: Decodable, Sendable {
    let data: ChatMessagesPage
}

struct ChatMessagesPage: Decodable, Sendable {
    let messages: [ChatMessageRecord]
}

struct ChatMessageRecord: Decodable, Sendable {
    let messageId: String?
    let role: String
    let content: String?
}

struct TaskListResponse: Decodable, Sendable {
    let tasks: [TaskRecord]
    let total: Int?
}

struct TaskRecord: Decodable, Sendable, Equatable, Identifiable {
    let taskID: String
    let taskType: String
    let status: String
    let progress: Double?
    let createdAt: String
    let updatedAt: String

    var id: String { taskID }

    enum CodingKeys: String, CodingKey {
        case taskID = "task_id"
        case taskType = "task_type"
        case status
        case progress
        case createdAt = "created_at"
        case updatedAt = "updated_at"
    }
}

struct CronJobsResponse: Decodable, Sendable {
    let items: [CronJobRecord]
    let total: Int?
}

struct CronJobRecord: Decodable, Sendable, Equatable, Identifiable {
    let id: String
    let name: String
    let status: String
    let jobType: String?
    let schedule: CronScheduleRecord

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case status
        case jobType = "job_type"
        case schedule
    }
}

struct CronScheduleRecord: Decodable, Sendable, Equatable {
    let kind: String
    let expr: String?
    let tz: String?
    let intervalMS: Int64?
    let runAt: String?

    var summary: String {
        if let expr, !expr.isEmpty {
            if let tz, !tz.isEmpty { return "\(expr) (\(tz))" }
            return expr
        }
        if let intervalMS {
            return "every \(intervalMS / 1000)s"
        }
        if let runAt {
            return "at \(runAt)"
        }
        return kind
    }

    enum CodingKeys: String, CodingKey {
        case kind
        case expr
        case tz
        case intervalMS = "interval_ms"
        case runAt = "run_at"
    }
}

struct ChatLine: Identifiable, Equatable, Sendable {
    enum Role: Equatable, Sendable {
        case user
        case assistant
        case error
    }

    let id: UUID
    let role: Role
    var text: String
    var streaming: Bool

    init(id: UUID = UUID(), role: Role, text: String, streaming: Bool = false) {
        self.id = id
        self.role = role
        self.text = text
        self.streaming = streaming
    }
}

enum SSEEventParser {
    static func jsonObject(from block: String) -> [String: JSONValue]? {
        var dataLines: [String] = []
        for rawLine in block.split(separator: "\n", omittingEmptySubsequences: false) {
            var line = String(rawLine)
            if line.hasSuffix("\r") {
                line.removeLast()
            }
            guard line.hasPrefix("data:") else { continue }
            var rest = String(line.dropFirst("data:".count))
            if rest.hasPrefix(" ") {
                rest.removeFirst()
            }
            dataLines.append(rest)
        }
        guard !dataLines.isEmpty else { return nil }
        let joined = dataLines.joined(separator: "\n")
        guard let value = try? JSONDecoder().decode(JSONValue.self, from: Data(joined.utf8)) else {
            return nil
        }
        return value.objectValue
    }
}

extension JSONValue {
    var boolValue: Bool? {
        if case .bool(let value) = self { return value }
        return nil
    }
}
