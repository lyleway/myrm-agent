package com.myrmagent.mobile.ui.markdown

import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TableBody
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TableHead
import org.commonmark.ext.gfm.tables.TableRow
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.node.BlockQuote
import org.commonmark.node.BulletList
import org.commonmark.node.Code
import org.commonmark.node.Emphasis
import org.commonmark.node.FencedCodeBlock
import org.commonmark.node.HardLineBreak
import org.commonmark.node.Heading
import org.commonmark.node.HtmlBlock
import org.commonmark.node.IndentedCodeBlock
import org.commonmark.node.Link
import org.commonmark.node.ListItem
import org.commonmark.node.Node
import org.commonmark.node.OrderedList
import org.commonmark.node.Paragraph
import org.commonmark.node.SoftLineBreak
import org.commonmark.node.StrongEmphasis
import org.commonmark.node.Text
import org.commonmark.node.ThematicBreak
import org.commonmark.parser.Parser

sealed interface InlineSpan {
    data class Plain(val text: String) : InlineSpan
    data class Bold(val children: List<InlineSpan>) : InlineSpan
    data class Italic(val children: List<InlineSpan>) : InlineSpan
    data class InlineCode(val text: String) : InlineSpan
    data class LinkSpan(val text: String, val destination: String) : InlineSpan
}

data class ListItemBlock(
    val marker: String,
    val children: List<InlineSpan>,
)

sealed interface MarkdownBlock {
    data class HeadingBlock(val level: Int, val spans: List<InlineSpan>) : MarkdownBlock
    data class ParagraphBlock(val spans: List<InlineSpan>) : MarkdownBlock
    data class CodeBlock(val language: String, val code: String, val isStreamingUnclosed: Boolean) : MarkdownBlock
    data class BlockQuoteBlock(val blocks: List<MarkdownBlock>) : MarkdownBlock
    data class ListBlock(val items: List<ListItemBlock>) : MarkdownBlock
    data class TableData(val headers: List<List<InlineSpan>>, val rows: List<List<List<InlineSpan>>>) : MarkdownBlock
    data object HorizontalRule : MarkdownBlock
}

object MarkdownParser {
    private val parser: Parser =
        Parser.builder()
            .extensions(listOf(TablesExtension.create()))
            .build()

    private val htmlTagPattern =
        Regex(
            """<\s*(?:!doctype|html|head|body|div|section|article|table|svg|style|iframe|p|h[1-6]|canvas|button|form)\b[^>]*>""",
            RegexOption.IGNORE_CASE,
        )

    private val fenceLinePattern = Regex("""^ {0,3}(`{3,}|~{3,})([^\n]*)$""")

    fun parse(raw: String): List<MarkdownBlock> {
        if (raw.isEmpty()) return emptyList()
        val (normalized, unclosed) = closeTrailingFence(raw)
        val doc = parser.parse(normalized)
        val blocks = collectBlocks(doc)
        if (unclosed && blocks.isNotEmpty()) {
            val last = blocks.last()
            if (last is MarkdownBlock.CodeBlock) {
                return blocks.dropLast(1) + last.copy(isStreamingUnclosed = true)
            }
        }
        return blocks
    }

    /** Closes an unclosed fenced code block during streaming so partial output never flickers. */
    internal fun closeTrailingFence(raw: String): Pair<String, Boolean> {
        var openMarker: Char? = null
        var openLength = 0
        for (line in raw.lines()) {
            val match = fenceLinePattern.matchEntire(line.trimEnd('\r')) ?: continue
            val fence = match.groupValues[1]
            val rest = match.groupValues[2]
            if (openMarker == null) {
                openMarker = fence[0]
                openLength = fence.length
            } else if (fence[0] == openMarker && fence.length >= openLength && rest.isBlank()) {
                openMarker = null
                openLength = 0
            }
        }
        if (openMarker == null) return raw to false
        val closing = openMarker.toString().repeat(openLength)
        val separator = if (raw.endsWith("\n")) "" else "\n"
        return "$raw$separator$closing" to true
    }

    /** Detects real HTML fragments so read-only WebView preview is only offered when useful. */
    fun looksLikeHtmlFragment(raw: String): Boolean {
        if (!raw.contains('<') || !raw.contains('>')) return false
        val withoutFences = stripFencedCodeBlocks(raw)
        if (htmlTagPattern.containsMatchIn(withoutFences)) return true
        // Also recognize fenced html blocks explicitly tagged as html/htm/svg.
        return Regex("""```(?:html?|svg)\b""", RegexOption.IGNORE_CASE).containsMatchIn(raw)
    }

    fun extractHtmlPreviewSource(raw: String): String {
        val fenced =
            Regex("""```(?:html?|svg)\s*\n([\s\S]*?)```""", RegexOption.IGNORE_CASE)
                .find(raw)
                ?.groupValues
                ?.getOrNull(1)
        return fenced ?: raw
    }

    fun toPlainText(blocks: List<MarkdownBlock>): String =
        blocks.joinToString("\n\n") { block ->
            when (block) {
                is MarkdownBlock.HeadingBlock -> spansToPlain(block.spans)
                is MarkdownBlock.ParagraphBlock -> spansToPlain(block.spans)
                is MarkdownBlock.CodeBlock -> block.code
                is MarkdownBlock.BlockQuoteBlock -> toPlainText(block.blocks)
                is MarkdownBlock.ListBlock -> block.items.joinToString("\n") { "${it.marker} ${spansToPlain(it.children)}" }
                is MarkdownBlock.TableData -> {
                    val header = block.headers.joinToString(" | ") { spansToPlain(it) }
                    val rows = block.rows.map { row -> row.joinToString(" | ") { spansToPlain(it) } }
                    (listOf(header) + rows).joinToString("\n")
                }
                MarkdownBlock.HorizontalRule -> "---"
            }
        }

    fun spansToPlain(spans: List<InlineSpan>): String =
        buildString {
            for (span in spans) {
                when (span) {
                    is InlineSpan.Plain -> append(span.text)
                    is InlineSpan.Bold -> append(spansToPlain(span.children))
                    is InlineSpan.Italic -> append(spansToPlain(span.children))
                    is InlineSpan.InlineCode -> append(span.text)
                    is InlineSpan.LinkSpan -> append(span.text)
                }
            }
        }

    private fun stripFencedCodeBlocks(raw: String): String =
        raw.replace(Regex("""```[\s\S]*?```|~~~[\s\S]*?~~~"""), "")

    private fun collectBlocks(parent: Node): List<MarkdownBlock> {
        val result = mutableListOf<MarkdownBlock>()
        var child = parent.firstChild
        while (child != null) {
            when (child) {
                is Heading -> result.add(MarkdownBlock.HeadingBlock(child.level, collectInlines(child)))
                is Paragraph -> result.add(MarkdownBlock.ParagraphBlock(collectInlines(child)))
                is FencedCodeBlock -> {
                    val lang = child.info.trim().substringBefore(' ')
                    result.add(MarkdownBlock.CodeBlock(lang, child.literal.trimEnd('\n'), isStreamingUnclosed = false))
                }
                is IndentedCodeBlock -> {
                    result.add(MarkdownBlock.CodeBlock("", child.literal.trimEnd('\n'), isStreamingUnclosed = false))
                }
                is BlockQuote -> result.add(MarkdownBlock.BlockQuoteBlock(collectBlocks(child)))
                is BulletList -> result.add(collectList(child, ordered = false, startNumber = 1))
                is OrderedList -> result.add(collectList(child, ordered = true, startNumber = child.markerStartNumber ?: 1))
                is TableBlock -> result.add(collectTable(child))
                is ThematicBreak -> result.add(MarkdownBlock.HorizontalRule)
                is HtmlBlock -> {
                    val literal = child.literal.trimEnd('\n')
                    if (literal.isNotBlank()) {
                        result.add(MarkdownBlock.CodeBlock("html", literal, isStreamingUnclosed = false))
                    }
                }
            }
            child = child.next
        }
        return result
    }

    private fun collectList(node: Node, ordered: Boolean, startNumber: Int): MarkdownBlock.ListBlock {
        val items = mutableListOf<ListItemBlock>()
        var index = startNumber
        var child = node.firstChild
        while (child != null) {
            if (child is ListItem) {
                val spans = mutableListOf<InlineSpan>()
                var inner = child.firstChild
                while (inner != null) {
                    if (spans.isNotEmpty() && (inner is Paragraph || inner is BulletList || inner is OrderedList)) {
                        spans.add(InlineSpan.Plain("\n"))
                    }
                    when (inner) {
                        is Paragraph -> spans.addAll(collectInlines(inner))
                        is BulletList -> {
                            val nested = collectList(inner, ordered = false, startNumber = 1)
                            nested.items.forEachIndexed { i, it ->
                                if (i > 0) spans.add(InlineSpan.Plain("\n"))
                                spans.add(InlineSpan.Plain("  ${it.marker} "))
                                spans.addAll(it.children)
                            }
                        }
                        is OrderedList -> {
                            val nested = collectList(inner, ordered = true, startNumber = inner.markerStartNumber ?: 1)
                            nested.items.forEachIndexed { i, it ->
                                if (i > 0) spans.add(InlineSpan.Plain("\n"))
                                spans.add(InlineSpan.Plain("  ${it.marker} "))
                                spans.addAll(it.children)
                            }
                        }
                        else -> spans.addAll(collectInlines(inner))
                    }
                    inner = inner.next
                }
                val marker = if (ordered) "${index++}." else "•"
                items.add(ListItemBlock(marker, spans))
            }
            child = child.next
        }
        return MarkdownBlock.ListBlock(items)
    }

    private fun collectTable(table: TableBlock): MarkdownBlock.TableData {
        val headers = mutableListOf<List<InlineSpan>>()
        val rows = mutableListOf<List<List<InlineSpan>>>()
        var section = table.firstChild
        while (section != null) {
            when (section) {
                is TableHead -> {
                    val row = section.firstChild as? TableRow
                    if (row != null) headers.addAll(collectTableCells(row))
                }
                is TableBody -> {
                    var row = section.firstChild
                    while (row != null) {
                        if (row is TableRow) rows.add(collectTableCells(row))
                        row = row.next
                    }
                }
            }
            section = section.next
        }
        return MarkdownBlock.TableData(headers, rows)
    }

    private fun collectTableCells(row: TableRow): List<List<InlineSpan>> {
        val cells = mutableListOf<List<InlineSpan>>()
        var cell = row.firstChild
        while (cell != null) {
            if (cell is TableCell) cells.add(collectInlines(cell))
            cell = cell.next
        }
        return cells
    }

    private fun collectInlines(parent: Node): List<InlineSpan> {
        val result = mutableListOf<InlineSpan>()
        var child = parent.firstChild
        while (child != null) {
            when (child) {
                is Text -> result.add(InlineSpan.Plain(child.literal))
                is StrongEmphasis -> result.add(InlineSpan.Bold(collectInlines(child)))
                is Emphasis -> result.add(InlineSpan.Italic(collectInlines(child)))
                is Code -> result.add(InlineSpan.InlineCode(child.literal))
                is Link -> result.add(InlineSpan.LinkSpan(spansToPlain(collectInlines(child)).ifEmpty { child.destination }, child.destination))
                is SoftLineBreak -> result.add(InlineSpan.Plain("\n"))
                is HardLineBreak -> result.add(InlineSpan.Plain("\n"))
                else -> result.addAll(collectInlines(child))
            }
            child = child.next
        }
        return result
    }
}
