package com.myrmagent.mobile.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.myrmagent.mobile.session.ChatLine
import com.myrmagent.mobile.session.ChatRole
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.markdown.MarkdownContent
import com.myrmagent.mobile.ui.markdown.MarkdownParser
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

@Composable
internal fun EmptyChatCanvas(
    agents: List<Pair<String, String>>,
    projects: List<Pair<String, String>>,
    selectedAgentId: String,
    selectedProjectId: String?,
    onSelectAgent: (String) -> Unit,
    onSelectProject: (String?) -> Unit,
) {
    val palette = MyrmThemeTokens.colors
    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.Start,
    ) {
        Text(
            text = str("chat.empty_title"),
            color = palette.foreground,
            fontSize = 26.sp,
            fontWeight = FontWeight.SemiBold,
        )
        Spacer(Modifier.height(8.dp))
        Text(
            text = str("chat.empty_subtitle"),
            color = palette.mutedForeground,
            fontSize = 15.sp,
            lineHeight = 22.sp,
        )
        if (agents.isNotEmpty()) {
            Spacer(Modifier.height(22.dp))
            Text(str("chat.pick_agent"), color = palette.mutedForeground, fontSize = 12.sp, fontWeight = FontWeight.Medium)
            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                for ((id, name) in agents) {
                    ChoiceChip(label = name, selected = id == selectedAgentId, onClick = { onSelectAgent(id) })
                }
            }
        }
        Spacer(Modifier.height(16.dp))
        Text(str("chat.pick_project"), color = palette.mutedForeground, fontSize = 12.sp, fontWeight = FontWeight.Medium)
        Spacer(Modifier.height(8.dp))
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            ChoiceChip(
                label = str("chat.project_none"),
                selected = selectedProjectId.isNullOrBlank(),
                onClick = { onSelectProject(null) },
            )
            for ((id, name) in projects) {
                ChoiceChip(label = name, selected = id == selectedProjectId, onClick = { onSelectProject(id) })
            }
        }
    }
}

@Composable
private fun ChoiceChip(label: String, selected: Boolean, onClick: () -> Unit) {
    val palette = MyrmThemeTokens.colors
    val shape = RoundedCornerShape(MyrmRadii.Xl)
    Box(
        modifier = Modifier
            .clip(shape)
            .background(if (selected) palette.primary else palette.card)
            .border(1.dp, if (selected) palette.primary else palette.border, shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 8.dp),
    ) {
        Text(
            text = label,
            color = if (selected) palette.primaryForeground else palette.foreground,
            fontSize = 13.sp,
            fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
        )
    }
}

@Composable
internal fun MessageRow(line: ChatLine, onPreviewHtml: (String) -> Unit) {
    val palette = MyrmThemeTokens.colors
    if (line.role == ChatRole.USER) {
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            Box(
                modifier = Modifier
                    .widthIn(max = 290.dp)
                    .clip(RoundedCornerShape(MyrmRadii.Lg))
                    .background(palette.secondary)
                    .border(1.dp, palette.border, RoundedCornerShape(MyrmRadii.Lg))
                    .padding(horizontal = 14.dp, vertical = 10.dp),
            ) {
                Text(line.text, color = palette.foreground, fontSize = 15.sp, lineHeight = 22.sp)
            }
        }
    } else {
        // Frameless editorial assistant stream with HTML-only preview trigger.
        Column(modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            MarkdownContent(markdown = line.text, modifier = Modifier.fillMaxWidth())
            if (!line.streaming && MarkdownParser.looksLikeHtmlFragment(line.text)) {
                TextButton(
                    onClick = { onPreviewHtml(MarkdownParser.extractHtmlPreviewSource(line.text)) },
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                ) {
                    Icon(MyrmIcons.Eye, contentDescription = null, tint = palette.primary, modifier = Modifier.size(15.dp))
                    Text("  " + str("chat.html_preview"), color = palette.primary, fontSize = 12.sp)
                }
            }
        }
    }
}
