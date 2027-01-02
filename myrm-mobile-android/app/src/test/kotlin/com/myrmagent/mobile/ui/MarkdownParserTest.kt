package com.myrmagent.mobile.ui

import com.myrmagent.mobile.ui.markdown.InlineSpan
import com.myrmagent.mobile.ui.markdown.MarkdownBlock
import com.myrmagent.mobile.ui.markdown.MarkdownParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MarkdownParserTest {
    @Test
    fun parsesHeadingListQuoteAndGfmTable() {
        val sample =
            """
            # Title

            > Quoted **line**

            - first
            - second

            | Key | Value |
            | --- | --- |
            | mode | warm |
            """.trimIndent()
        val blocks = MarkdownParser.parse(sample)
        assertEquals(4, blocks.size)
        val heading = blocks[0] as MarkdownBlock.HeadingBlock
        assertEquals(1, heading.level)
        assertEquals("Title", MarkdownParser.spansToPlain(heading.spans))
        assertTrue(blocks[1] is MarkdownBlock.BlockQuoteBlock)
        val list = blocks[2] as MarkdownBlock.ListBlock
        assertEquals(2, list.items.size)
        val table = blocks[3] as MarkdownBlock.TableData
        assertEquals(listOf("Key", "Value"), table.headers.map { MarkdownParser.spansToPlain(it) })
        assertEquals(listOf("mode", "warm"), table.rows.first().map { MarkdownParser.spansToPlain(it) })
    }

    @Test
    fun closesUnclosedStreamingCodeFenceSmoothly() {
        val streaming = "Working:\n```kotlin\nval x = 1\nval y = 2"
        val blocks = MarkdownParser.parse(streaming)
        assertEquals(2, blocks.size)
        val code = blocks[1] as MarkdownBlock.CodeBlock
        assertEquals("kotlin", code.language)
        assertTrue(code.isStreamingUnclosed)
        assertEquals("val x = 1\nval y = 2", code.code)
        assertEquals("Working:\n\nval x = 1\nval y = 2", MarkdownParser.toPlainText(blocks))
    }

    @Test
    fun preservesChinesePunctuationAndInlineCode() {
        val text = "请检查 `config.json` ，确认是否包含 **暖纸白**。"
        val blocks = MarkdownParser.parse(text)
        val paragraph = blocks.single() as MarkdownBlock.ParagraphBlock
        assertTrue(paragraph.spans.any { it is InlineSpan.InlineCode && it.text == "config.json" })
        assertTrue(paragraph.spans.any { it is InlineSpan.Bold })
        assertEquals("请检查 config.json ，确认是否包含 暖纸白。", MarkdownParser.toPlainText(blocks))
    }

    @Test
    fun detectsHtmlFragmentsWithoutFlaggingLongPlainText() {
        val longProse = "这是一段非常长的普通说明文字。".repeat(80)
        assertFalse(MarkdownParser.looksLikeHtmlFragment(longProse))
        assertFalse(MarkdownParser.looksLikeHtmlFragment("Use a < b and c > d when comparing."))
        assertTrue(MarkdownParser.looksLikeHtmlFragment("<div class=\"card\"><h3>Hello</h3></div>"))
        assertTrue(MarkdownParser.looksLikeHtmlFragment("Here:\n```html\n<p>Preview</p>\n```"))
        assertEquals(
            "<p>Preview</p>\n",
            MarkdownParser.extractHtmlPreviewSource("Here:\n```html\n<p>Preview</p>\n```"),
        )
    }
}
