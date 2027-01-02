package com.myrmagent.mobile.ui.markdown

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens
import kotlinx.coroutines.delay

@Composable
fun MarkdownContent(
    markdown: String,
    modifier: Modifier = Modifier,
) {
    val blocks = remember(markdown) { MarkdownParser.parse(markdown) }
    Column(
        modifier = modifier,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        for (block in blocks) {
            RenderBlock(block)
        }
    }
}

@Composable
private fun RenderBlock(block: MarkdownBlock) {
    val palette = MyrmThemeTokens.colors
    when (block) {
        is MarkdownBlock.HeadingBlock -> {
            val (size, weight) =
                when (block.level) {
                    1 -> 20.sp to FontWeight.SemiBold
                    2 -> 18.sp to FontWeight.SemiBold
                    3 -> 16.sp to FontWeight.SemiBold
                    else -> 15.sp to FontWeight.Medium
                }
            Text(
                text = buildSpanText(block.spans),
                color = palette.foreground,
                fontSize = size,
                lineHeight = (size.value + 7).sp,
                fontWeight = weight,
            )
        }

        is MarkdownBlock.ParagraphBlock -> {
            Text(
                text = buildSpanText(block.spans),
                color = palette.foreground,
                fontSize = 15.sp,
                lineHeight = 23.sp,
            )
        }

        is MarkdownBlock.CodeBlock -> CodeBlockCard(block)

        is MarkdownBlock.BlockQuoteBlock -> {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(IntrinsicSize.Min),
            ) {
                Box(
                    modifier = Modifier
                        .width(3.dp)
                        .fillMaxHeight()
                        .background(palette.primary, RoundedCornerShape(2.dp)),
                )
                Spacer(Modifier.width(10.dp))
                Column(
                    modifier = Modifier.padding(vertical = 2.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for (inner in block.blocks) {
                        RenderBlock(inner)
                    }
                }
            }
        }

        is MarkdownBlock.ListBlock -> {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                for (item in block.items) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = item.marker,
                            color = palette.primary,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier.padding(top = 1.dp),
                        )
                        Text(
                            text = buildSpanText(item.children),
                            color = palette.foreground,
                            fontSize = 15.sp,
                            lineHeight = 22.sp,
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
            }
        }

        is MarkdownBlock.TableData -> MarkdownTable(block)

        MarkdownBlock.HorizontalRule -> {
            HorizontalDivider(color = palette.border, thickness = 1.dp)
        }
    }
}

@Composable
private fun CodeBlockCard(block: MarkdownBlock.CodeBlock) {
    val palette = MyrmThemeTokens.colors
    val clipboard = LocalClipboardManager.current
    var copied by remember(block.code) { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) {
            delay(1500)
            copied = false
        }
    }
    val shape = RoundedCornerShape(MyrmRadii.Md)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(palette.codeBg)
            .border(1.dp, palette.codeBorder, shape),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(palette.secondary)
                .padding(horizontal = 12.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = block.language.ifBlank { str("chat.code_block") },
                style = MaterialTheme.typography.labelSmall,
                color = palette.mutedForeground,
                fontFamily = FontFamily.Monospace,
            )
            TextButton(
                onClick = {
                    clipboard.setText(AnnotatedString(block.code))
                    copied = true
                },
                modifier = Modifier.height(30.dp),
            ) {
                Icon(
                    imageVector = if (copied) MyrmIcons.Check else MyrmIcons.Copy,
                    contentDescription = str("common.copy"),
                    tint = if (copied) palette.primary else palette.mutedForeground,
                    modifier = Modifier.size(14.dp),
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = if (copied) str("common.copied") else str("common.copy"),
                    style = MaterialTheme.typography.labelSmall,
                    color = if (copied) palette.primary else palette.mutedForeground,
                )
            }
        }
        SelectionContainer {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(12.dp),
            ) {
                Text(
                    text = block.code,
                    color = palette.foreground,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                    fontFamily = FontFamily.Monospace,
                )
            }
        }
    }
}

@Composable
private fun MarkdownTable(table: MarkdownBlock.TableData) {
    val palette = MyrmThemeTokens.colors
    val shape = RoundedCornerShape(MyrmRadii.Md)
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .border(1.dp, palette.border, shape)
            .horizontalScroll(rememberScrollState()),
    ) {
        Column {
            if (table.headers.isNotEmpty()) {
                Row(modifier = Modifier.background(palette.secondary)) {
                    for (cell in table.headers) {
                        Text(
                            text = buildSpanText(cell),
                            color = palette.foreground,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier
                                .widthIn(min = 96.dp, max = 220.dp)
                                .padding(horizontal = 12.dp, vertical = 8.dp),
                        )
                    }
                }
                HorizontalDivider(color = palette.border)
            }
            table.rows.forEachIndexed { rowIndex, row ->
                Row(modifier = Modifier.background(if (rowIndex % 2 == 1) palette.codeBg else palette.card)) {
                    for (cell in row) {
                        Text(
                            text = buildSpanText(cell),
                            color = palette.foreground,
                            fontSize = 13.sp,
                            lineHeight = 18.sp,
                            modifier = Modifier
                                .widthIn(min = 96.dp, max = 220.dp)
                                .padding(horizontal = 12.dp, vertical = 8.dp),
                        )
                    }
                }
                if (rowIndex < table.rows.lastIndex) {
                    HorizontalDivider(color = palette.border)
                }
            }
        }
    }
}

@Composable
private fun buildSpanText(spans: List<InlineSpan>): AnnotatedString {
    val palette = MyrmThemeTokens.colors
    return buildAnnotatedString {
        fun appendAll(list: List<InlineSpan>) {
            for (span in list) {
                when (span) {
                    is InlineSpan.Plain -> append(span.text)
                    is InlineSpan.Bold -> {
                        pushStyle(SpanStyle(fontWeight = FontWeight.SemiBold))
                        appendAll(span.children)
                        pop()
                    }
                    is InlineSpan.Italic -> {
                        pushStyle(SpanStyle(fontStyle = FontStyle.Italic))
                        appendAll(span.children)
                        pop()
                    }
                    is InlineSpan.InlineCode -> {
                        pushStyle(
                            SpanStyle(
                                fontFamily = FontFamily.Monospace,
                                fontSize = 13.sp,
                                background = palette.codeBg,
                                color = palette.primaryDark,
                            ),
                        )
                        append(" ${span.text} ")
                        pop()
                    }
                    is InlineSpan.LinkSpan -> {
                        pushStyle(
                            SpanStyle(
                                color = palette.primary,
                                textDecoration = TextDecoration.Underline,
                            ),
                        )
                        append(span.text)
                        pop()
                    }
                }
            }
        }
        appendAll(spans)
    }
}
