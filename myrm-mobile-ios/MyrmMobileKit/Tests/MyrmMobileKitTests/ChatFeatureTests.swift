// [INPUT] `ChatModels`, `TurnProgressState` and `HTMLPreviewDocument`.
// [OUTPUT] XCTest coverage for history pagination, takeover snapshot decoding, progress folding and preview sanitizing.
// [POS] Pure unit tests for Phase 2A chat and preview helpers; no network or WebKit required.

import Foundation
import XCTest
@testable import MyrmMobileKit

final class ChatFeatureTests: XCTestCase {
    func testMessagesPageDecodesCursorFieldsAndDisplayLines() throws {
        let json = """
        {"data":{"messages":[
          {"messageId":"m1","role":"user","content":"hello"},
          {"messageId":"m2","role":"system","content":"hidden"},
          {"messageId":"m3","role":"assistant","content":"world"},
          {"messageId":"m4","role":"assistant","content":""}
        ],"has_more":true,"next_cursor":"m1"}}
        """
        let envelope = try JSONDecoder().decode(ChatMessagesEnvelope.self, from: Data(json.utf8))
        XCTAssertTrue(envelope.data.hasMore)
        XCTAssertEqual(envelope.data.nextCursor, "m1")
        let lines = envelope.data.displayLines
        XCTAssertEqual(lines.count, 2)
        XCTAssertEqual(lines[0], ChatMessageLine(role: .user, text: "hello", messageId: "m1"))
        XCTAssertEqual(lines[1], ChatMessageLine(role: .assistant, text: "world", messageId: "m3"))
    }

    func testChatDetailDecodesActionModeAndAgentID() throws {
        let json = """
        {"data":{"chat":{"id":"chat-1","actionMode":"fast","agent_id":"agent-9"}}}
        """
        let envelope = try JSONDecoder().decode(ChatDetailEnvelope.self, from: Data(json.utf8))
        XCTAssertEqual(envelope.data.chat.id, "chat-1")
        XCTAssertEqual(envelope.data.chat.actionMode, "fast")
        XCTAssertEqual(envelope.data.chat.agentId, "agent-9")
    }

    func testTakeoverSnapshotDecodesImageAndMetadata() throws {
        let json = """
        {"data":{"screenshot_base64":"aGVsbG8=","mime_type":"image/jpeg","refs":{},"page_url":"https://example.com/login","page_title":"Sign in","viewport_width":390,"viewport_height":844}}
        """
        let envelope = try JSONDecoder().decode(TakeoverSnapshotEnvelope.self, from: Data(json.utf8))
        let snapshot = envelope.data
        XCTAssertEqual(snapshot.pageURL, "https://example.com/login")
        XCTAssertEqual(snapshot.pageTitle, "Sign in")
        XCTAssertEqual(snapshot.viewportWidth, 390)
        XCTAssertEqual(snapshot.viewportHeight, 844)
        XCTAssertEqual(snapshot.imageData, Data("hello".utf8))

        let empty = TakeoverSnapshot(
            screenshotBase64: "",
            mimeType: "",
            pageURL: nil,
            pageTitle: nil,
            viewportWidth: nil,
            viewportHeight: nil
        )
        XCTAssertNil(empty.imageData)
        let invalid = TakeoverSnapshot(
            screenshotBase64: "%%%not-base64%%%",
            mimeType: nil,
            pageURL: nil,
            pageTitle: nil,
            viewportWidth: nil,
            viewportHeight: nil
        )
        XCTAssertNil(invalid.imageData)
    }

    func testTurnProgressFoldsToolAndStatusEvents() {
        var state = TurnProgressState()
        XCTAssertNil(state.summary)

        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"tool_start\",\"tool_name\":\"browser_navigate\",\"tool_call_id\":\"t1\"}\n\n"
        ))
        XCTAssertEqual(state.activeTools, ["browser_navigate"])
        XCTAssertEqual(state.summary, "Running browser_navigate…")

        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"status\",\"data\":{\"phase\":\"plan_confirm\",\"status\":\"waiting\"}}\n\n"
        ))
        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"tool_start\",\"tool_name\":\"shell\",\"tool_call_id\":\"t2\"}\n\n"
        ))
        XCTAssertEqual(state.summary, "Running 2 tools: browser_navigate, shell…")

        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"tool_end\",\"tool_name\":\"browser_navigate\",\"tool_call_id\":\"t1\"}\n\n"
        ))
        XCTAssertEqual(state.activeTools, ["shell"])
        XCTAssertEqual(state.summary, "Running shell…")

        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"tool_end\",\"tool_name\":\"shell\",\"tool_call_id\":\"t2\"}\n\n"
        ))
        XCTAssertNil(state.summary)

        XCTAssertTrue(state.consume(
            eventBlock: "data: {\"type\":\"status\",\"data\":{\"phase\":\"human_gate\",\"status\":\"waiting\"}}\n\n"
        ))
        XCTAssertEqual(state.summary, "Waiting for confirmation")
        XCTAssertTrue(state.consume(eventBlock: "data: {\"type\":\"message_end\"}\n\n"))
        XCTAssertNil(state.summary)
        XCTAssertTrue(state.activeTools.isEmpty)
        XCTAssertFalse(state.consume(eventBlock: "data: {\"type\":\"message\",\"data\":\"hi\"}\n\n"))
    }

    func testHTMLPreviewDocumentEscapesPlainTextAndStripsActiveContent() {
        let plain = HTMLPreviewDocument.fromPlainText(
            title: "Title <x>",
            text: "<script>alert(\"x\")</script> & <b>hi</b>"
        )
        XCTAssertTrue(plain.contains("&lt;script&gt;"))
        XCTAssertFalse(plain.contains("<script>alert"))
        XCTAssertTrue(plain.contains("&amp; &lt;b&gt;hi&lt;/b&gt;"))
        XCTAssertTrue(plain.contains("default-src 'none'"))
        XCTAssertTrue(plain.contains("script-src 'none'"))
        XCTAssertTrue(plain.contains("name=\"viewport\""))

        let html = HTMLPreviewDocument.make(
            title: "T",
            bodyHTML: "<p onclick=\"steal()\">Hi</p><script>bad()</script><iframe src=\"https://x.example\"></iframe><a href=\"javascript:alert(1)\">go</a>"
        )
        XCTAssertFalse(html.contains("<script"))
        XCTAssertFalse(html.contains("<iframe"))
        XCTAssertFalse(html.contains("onclick"))
        XCTAssertFalse(html.contains("javascript:"))
        XCTAssertTrue(html.contains("<p>Hi</p>"))
    }

    func testMarkdownParserHandlesBlocksStreamingFenceChineseAndHTML() {
        let doc = """
        # 标题

        > 引用一段 **暖纸白**。

        - 项目一
        - 项目二

        | 键 | 值 |
        | --- | --- |
        | 主题 | 青橙 |
        """
        let blocks = MarkdownParser.parse(doc)
        XCTAssertEqual(blocks.count, 4)
        XCTAssertEqual(blocks[0], .heading(level: 1, text: "标题"))
        XCTAssertEqual(blocks[1], .quote(text: "引用一段 **暖纸白**。"))
        if case .table(let headers, let rows) = blocks[3] {
            XCTAssertEqual(headers, ["键", "值"])
            XCTAssertEqual(rows, [["主题", "青橙"]])
        } else {
            XCTFail("Expected table block")
        }

        let streaming = "提示\n```swift\nlet a = 1\nlet b = 2"
        let streamBlocks = MarkdownParser.parse(streaming)
        XCTAssertEqual(streamBlocks.count, 2)
        XCTAssertEqual(
            streamBlocks[1],
            .codeBlock(language: "swift", code: "let a = 1\nlet b = 2", isStreamingUnclosed: true)
        )
        XCTAssertEqual(MarkdownParser.toPlainText(streamBlocks), "提示\n\nlet a = 1\nlet b = 2")

        let longProse = String(repeating: "普通说明文字，没有标签。", count: 80)
        XCTAssertFalse(MarkdownParser.looksLikeHTMLFragment(longProse))
        XCTAssertFalse(MarkdownParser.looksLikeHTMLFragment("比较 a < b 与 c > d"))
        XCTAssertTrue(MarkdownParser.looksLikeHTMLFragment("<div class=\"card\"><p>Hi</p></div>"))
        XCTAssertTrue(MarkdownParser.looksLikeHTMLFragment("```html\n<h1>Demo</h1>\n```"))
        XCTAssertEqual(MarkdownParser.extractHTMLPreviewSource("```html\n<h1>Demo</h1>\n```"), "<h1>Demo</h1>\n")
    }

    func testChatPresentationHelpersGuardSpawnAndSubtitles() {
        XCTAssertFalse(ChatPresentationHelpers.canSubmitNewChat(text: "   ", isSpawning: false, hasAgent: true))
        XCTAssertFalse(ChatPresentationHelpers.canSubmitNewChat(text: "Hi", isSpawning: true, hasAgent: true))
        XCTAssertFalse(ChatPresentationHelpers.canSubmitNewChat(text: "Hi", isSpawning: false, hasAgent: false))
        XCTAssertTrue(ChatPresentationHelpers.canSubmitNewChat(text: "Hi", isSpawning: false, hasAgent: true))

        XCTAssertNil(ChatPresentationHelpers.sessionSubtitle(isRunning: false, awaitingApproval: false))
        XCTAssertEqual(ChatPresentationHelpers.sessionSubtitle(isRunning: true, awaitingApproval: false), "drawer.status_running")
        XCTAssertEqual(ChatPresentationHelpers.sessionSubtitle(isRunning: true, awaitingApproval: true), "drawer.status_waiting")

        let normalized = ChatPresentationHelpers.normalizeSpawnParams(agentID: " default ", projectID: "  ", message: " Hello ")
        XCTAssertEqual(normalized?.agentID, "default")
        XCTAssertNil(normalized?.projectID)
        XCTAssertEqual(normalized?.message, "Hello")
        XCTAssertNil(ChatPresentationHelpers.normalizeSpawnParams(agentID: "", projectID: "p1", message: "Hi"))

        let key1 = ChatPresentationHelpers.scrollTriggerKey(lastID: "m2", lastLength: 5)
        let key2 = ChatPresentationHelpers.scrollTriggerKey(lastID: "m2", lastLength: 19)
        let keyAfterPrepend = ChatPresentationHelpers.scrollTriggerKey(lastID: "m2", lastLength: 19)
        let keyNewLine = ChatPresentationHelpers.scrollTriggerKey(lastID: "m3", lastLength: 1)
        XCTAssertNotEqual(key1, key2)
        XCTAssertEqual(key2, keyAfterPrepend)
        XCTAssertNotEqual(key2, keyNewLine)
        XCTAssertEqual(ChatPresentationHelpers.scrollTriggerKey(lastID: nil, lastLength: 0), "")
    }
}
