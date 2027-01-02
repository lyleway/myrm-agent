// [INPUT] Decrypted SSE event blocks for tool lifecycle and status events.
// [OUTPUT] `TurnProgressState` compact progress summary for the chat surface.
// [POS] Pure presentation state machine; never includes tool arguments or secrets.

import Foundation

public struct TurnProgressState: Equatable, Sendable {
    public private(set) var activeTools: [String] = []
    public private(set) var lastToolName: String?
    public private(set) var lastStatusText: String?

    public init() {}

    public var summary: String? {
        if !activeTools.isEmpty {
            if activeTools.count == 1 {
                return "Running \(activeTools[0])…"
            }
            let shown = activeTools.prefix(3).joined(separator: ", ")
            return "Running \(activeTools.count) tools: \(shown)…"
        }
        if let lastStatusText, !lastStatusText.isEmpty {
            return lastStatusText
        }
        return nil
    }

    public mutating func reset() {
        activeTools = []
        lastToolName = nil
        lastStatusText = nil
    }

    /// Consumes one event block; returns true when the block affected progress state.
    @discardableResult
    public mutating func consume(eventBlock: String) -> Bool {
        guard let payload = Self.jsonObject(from: eventBlock) else { return false }
        let type = payload["type"]?.stringValue?.lowercased() ?? ""
        switch type {
        case "tool_start":
            let object = Self.eventObject(from: payload)
            if let name = Self.toolName(from: object, payload: payload) {
                activeTools.append(name)
                lastToolName = name
                lastStatusText = nil
            }
            return true
        case "tool_end", "tool_failure", "tool_cancelled":
            let object = Self.eventObject(from: payload)
            if let name = Self.toolName(from: object, payload: payload) {
                if let index = activeTools.firstIndex(of: name) {
                    activeTools.remove(at: index)
                } else if !activeTools.isEmpty {
                    activeTools.removeFirst()
                }
                lastToolName = name
            } else if !activeTools.isEmpty {
                activeTools.removeFirst()
            }
            return true
        case "status":
            lastStatusText = Self.statusSummary(from: payload)
            return true
        case "message_end", "cancelled", "agent_cancelled", "turn_complete", "done", "completed":
            reset()
            return true
        default:
            return false
        }
    }

    private static func eventObject(from payload: [String: JSONValue]) -> [String: JSONValue] {
        payload["data"]?.objectValue ?? payload
    }

    private static func toolName(
        from object: [String: JSONValue],
        payload: [String: JSONValue]
    ) -> String? {
        let candidates: [JSONValue?] = [
            payload["tool_name"],
            object["tool_name"],
            object["tool"],
            object["name"],
        ]
        for candidate in candidates {
            if let value = candidate?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
               !value.isEmpty {
                return String(value.prefix(60))
            }
        }
        return nil
    }

    private static func statusSummary(from payload: [String: JSONValue]) -> String? {
        if let text = payload["data"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
           !text.isEmpty {
            return String(text.prefix(120))
        }
        guard let data = payload["data"]?.objectValue else { return nil }
        let phase = data["phase"]?.stringValue?.lowercased()
        let status = data["status"]?.stringValue?.lowercased()
        if phase == "plan_confirm", status == "waiting" {
            return "Waiting for plan confirmation"
        }
        if phase == "human_gate", status == "waiting" {
            return "Waiting for confirmation"
        }
        let candidates: [JSONValue?] = [
            data["message"],
            data["text"],
            data["tool_name"],
            data["step_key"],
            data["status"],
        ]
        for candidate in candidates {
            guard let raw = candidate?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !raw.isEmpty else { continue }
            let readable = raw.replacingOccurrences(of: "_", with: " ")
            return String(readable.prefix(120))
        }
        return nil
    }

    private static func jsonObject(from block: String) -> [String: JSONValue]? {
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
