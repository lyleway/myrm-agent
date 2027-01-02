// [INPUT] Raw markdown or streaming partial text from assistant responses.
// [OUTPUT] Structured block AST, streaming-safe code fences, HTML fragment detection and plain text extraction.
// [POS] Pure Foundation markdown parser in MyrmMobileKit so SwiftPM unit tests verify rendering rules directly.

import Foundation

public enum MarkdownBlock: Equatable, Sendable {
    case heading(level: Int, text: String)
    case paragraph(text: String)
    case codeBlock(language: String, code: String, isStreamingUnclosed: Bool)
    case quote(text: String)
    case list(items: [MarkdownListItem])
    case table(headers: [String], rows: [[String]])
    case rule
}

public struct MarkdownListItem: Equatable, Sendable {
    public let marker: String
    public let text: String

    public init(marker: String, text: String) {
        self.marker = marker
        self.text = text
    }
}

public enum MarkdownParser {
    private static let htmlTagRegex = try? NSRegularExpression(
        pattern: #"<\s*(?:!doctype|html|head|body|div|section|article|table|svg|style|iframe|p|h[1-6]|canvas|button|form)\b[^>]*>"#,
        options: [.caseInsensitive]
    )
    private static let fencedHTMLRegex = try? NSRegularExpression(
        pattern: #"```(?:html?|svg)\b"#,
        options: [.caseInsensitive]
    )
    private static let fencedHTMLExtractRegex = try? NSRegularExpression(
        pattern: #"```(?:html?|svg)\s*\n([\s\S]*?)```"#,
        options: [.caseInsensitive]
    )

    public static func parse(_ raw: String) -> [MarkdownBlock] {
        guard !raw.isEmpty else { return [] }
        let lines = raw.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .components(separatedBy: "\n")
        var blocks: [MarkdownBlock] = []
        var index = 0

        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.isEmpty {
                index += 1
                continue
            }

            // Fenced code block (``` or ~~~); unclosed fence stays smoothly open while streaming.
            if let (marker, length, lang) = parseFenceOpen(trimmed) {
                var codeLines: [String] = []
                index += 1
                var closed = false
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    if isFenceClose(candidate, marker: marker, minLength: length) {
                        closed = true
                        index += 1
                        break
                    }
                    codeLines.append(lines[index])
                    index += 1
                }
                blocks.append(.codeBlock(
                    language: lang,
                    code: codeLines.joined(separator: "\n"),
                    isStreamingUnclosed: !closed
                ))
                continue
            }

            // Thematic break
            if isHorizontalRule(trimmed) {
                blocks.append(.rule)
                index += 1
                continue
            }

            // ATX Heading (# .. ######)
            if let (level, text) = parseHeading(trimmed) {
                blocks.append(.heading(level: level, text: text))
                index += 1
                continue
            }

            // GFM Table
            if index + 1 < lines.count,
               line.contains("|"),
               isTableSeparator(lines[index + 1]) {
                let headers = splitTableRow(line)
                var rows: [[String]] = []
                index += 2
                while index < lines.count, lines[index].contains("|"), !lines[index].trimmingCharacters(in: .whitespaces).isEmpty {
                    rows.append(splitTableRow(lines[index]))
                    index += 1
                }
                blocks.append(.table(headers: headers, rows: rows))
                continue
            }

            // Blockquote
            if trimmed.hasPrefix(">") {
                var quoteLines: [String] = []
                while index < lines.count {
                    let qTrim = lines[index].trimmingCharacters(in: .whitespaces)
                    guard qTrim.hasPrefix(">") else { break }
                    let body = String(qTrim.dropFirst()).trimmingCharacters(in: .whitespaces)
                    quoteLines.append(body)
                    index += 1
                }
                blocks.append(.quote(text: quoteLines.joined(separator: "\n")))
                continue
            }

            // List (unordered or ordered)
            if parseListItem(line) != nil {
                var items: [MarkdownListItem] = []
                while index < lines.count, let parsed = parseListItem(lines[index]) {
                    items.append(parsed)
                    index += 1
                }
                blocks.append(.list(items: items))
                continue
            }

            // Paragraph
            var paraLines: [String] = [line]
            index += 1
            while index < lines.count {
                let next = lines[index]
                let nextTrim = next.trimmingCharacters(in: .whitespaces)
                if nextTrim.isEmpty
                    || parseFenceOpen(nextTrim) != nil
                    || parseHeading(nextTrim) != nil
                    || isHorizontalRule(nextTrim)
                    || nextTrim.hasPrefix(">")
                    || parseListItem(next) != nil
                    || (index + 1 < lines.count && next.contains("|") && isTableSeparator(lines[index + 1])) {
                    break
                }
                paraLines.append(next)
                index += 1
            }
            blocks.append(.paragraph(text: paraLines.joined(separator: "\n")))
        }
        return blocks
    }

    public static func looksLikeHTMLFragment(_ raw: String) -> Bool {
        guard raw.contains("<"), raw.contains(">") else { return false }
        let nsRange = NSRange(raw.startIndex..<raw.endIndex, in: raw)
        if fencedHTMLRegex?.firstMatch(in: raw, options: [], range: nsRange) != nil {
            return true
        }
        let stripped = stripFencedBlocks(raw)
        let strippedRange = NSRange(stripped.startIndex..<stripped.endIndex, in: stripped)
        return htmlTagRegex?.firstMatch(in: stripped, options: [], range: strippedRange) != nil
    }

    public static func extractHTMLPreviewSource(_ raw: String) -> String {
        let range = NSRange(raw.startIndex..<raw.endIndex, in: raw)
        if let match = fencedHTMLExtractRegex?.firstMatch(in: raw, options: [], range: range),
           let capture = Range(match.range(at: 1), in: raw) {
            return String(raw[capture])
        }
        return raw
    }

    public static func toPlainText(_ blocks: [MarkdownBlock]) -> String {
        blocks.map { block in
            switch block {
            case .heading(_, let text), .paragraph(let text), .quote(let text):
                return text
            case .codeBlock(_, let code, _):
                return code
            case .list(let items):
                return items.map { "\($0.marker) \($0.text)" }.joined(separator: "\n")
            case .table(let headers, let rows):
                let all = [headers] + rows
                return all.map { $0.joined(separator: " | ") }.joined(separator: "\n")
            case .rule:
                return "---"
            }
        }.joined(separator: "\n\n")
    }

    private static func parseFenceOpen(_ trimmed: String) -> (Character, Int, String)? {
        guard let first = trimmed.first, first == "`" || first == "~" else { return nil }
        let count = trimmed.prefix(while: { $0 == first }).count
        guard count >= 3 else { return nil }
        let info = String(trimmed.dropFirst(count)).trimmingCharacters(in: .whitespaces)
        let language = info.split(separator: " ").first.map(String.init) ?? ""
        return (first, count, language)
    }

    private static func isFenceClose(_ trimmed: String, marker: Character, minLength: Int) -> Bool {
        let count = trimmed.prefix(while: { $0 == marker }).count
        guard count >= minLength else { return false }
        return trimmed.dropFirst(count).trimmingCharacters(in: .whitespaces).isEmpty
    }

    private static func parseHeading(_ trimmed: String) -> (Int, String)? {
        let level = trimmed.prefix(while: { $0 == "#" }).count
        guard (1...6).contains(level) else { return nil }
        let rest = trimmed.dropFirst(level)
        guard rest.first == " " else { return nil }
        return (level, rest.trimmingCharacters(in: .whitespaces))
    }

    private static func isHorizontalRule(_ trimmed: String) -> Bool {
        let compact = trimmed.replacingOccurrences(of: " ", with: "")
        guard compact.count >= 3 else { return false }
        return compact.allSatisfy { $0 == "-" } || compact.allSatisfy { $0 == "*" } || compact.allSatisfy { $0 == "_" }
    }

    private static func parseListItem(_ line: String) -> MarkdownListItem? {
        let indentCount = line.prefix(while: { $0 == " " }).count
        let trimmed = String(line.dropFirst(indentCount))
        let prefixPad = indentCount >= 2 ? "  " : ""
        if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("+ ") {
            return MarkdownListItem(marker: "\(prefixPad)•", text: String(trimmed.dropFirst(2)))
        }
        let digits = trimmed.prefix(while: { $0.isNumber })
        if !digits.isEmpty {
            let afterDigits = trimmed.dropFirst(digits.count)
            if afterDigits.hasPrefix(". ") {
                return MarkdownListItem(
                    marker: "\(prefixPad)\(digits).",
                    text: String(afterDigits.dropFirst(2))
                )
            }
        }
        return nil
    }

    private static func isTableSeparator(_ line: String) -> Bool {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.contains("-") else { return false }
        let cells = splitTableRow(trimmed)
        guard !cells.isEmpty else { return false }
        return cells.allSatisfy { cell in
            let clean = cell.trimmingCharacters(in: CharacterSet(charactersIn: ": "))
            return clean.count >= 2 && clean.allSatisfy { $0 == "-" }
        }
    }

    private static func splitTableRow(_ line: String) -> [String] {
        var trimmed = line.trimmingCharacters(in: .whitespaces)
        if trimmed.hasPrefix("|") { trimmed.removeFirst() }
        if trimmed.hasSuffix("|") { trimmed.removeLast() }
        return trimmed.components(separatedBy: "|").map { $0.trimmingCharacters(in: .whitespaces) }
    }

    private static func stripFencedBlocks(_ raw: String) -> String {
        guard let regex = try? NSRegularExpression(pattern: #"```[\s\S]*?```|~~~[\s\S]*?~~~"#) else {
            return raw
        }
        let range = NSRange(raw.startIndex..<raw.endIndex, in: raw)
        return regex.stringByReplacingMatches(in: raw, options: [], range: range, withTemplate: "")
    }
}

/// Pure presentation helpers shared by the iOS shell and unit tests.
public enum ChatPresentationHelpers {
    public static func canSubmitNewChat(text: String, isSpawning: Bool, hasAgent: Bool) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !isSpawning && hasAgent
    }

    public static func sessionSubtitle(isRunning: Bool, awaitingApproval: Bool) -> String? {
        if awaitingApproval { return "drawer.status_waiting" }
        if isRunning { return "drawer.status_running" }
        return nil
    }

    public static func normalizeSpawnParams(agentID: String, projectID: String, message: String) -> (agentID: String, projectID: String?, message: String)? {
        let cleanMessage = message.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanAgent = agentID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanMessage.isEmpty, !cleanAgent.isEmpty else { return nil }
        let cleanProject = projectID.trimmingCharacters(in: .whitespacesAndNewlines)
        return (cleanAgent, cleanProject.isEmpty ? nil : cleanProject, cleanMessage)
    }

    public static func scrollTriggerKey(lastID: String?, lastLength: Int) -> String {
        guard let lastID, !lastID.isEmpty else { return "" }
        return "\(lastID):\(lastLength)"
    }
}
