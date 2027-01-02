package com.myrmagent.mobile.ui

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.session.TakeoverSnapshotUi
import com.myrmagent.mobile.ui.i18n.str
import com.myrmagent.mobile.ui.theme.MyrmIcons
import com.myrmagent.mobile.ui.theme.MyrmRadii
import com.myrmagent.mobile.ui.theme.MyrmThemeTokens

@Composable
fun TakeoverPreviewCard(viewModel: MyrmViewModel, chatId: String) {
    val state by viewModel.takeover.collectAsStateWithLifecycle()
    val snapshot = state.snapshot
    val context = LocalContext.current
    val palette = MyrmThemeTokens.colors
    val shape = RoundedCornerShape(MyrmRadii.Lg)

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(palette.card)
            .border(1.dp, palette.border, shape)
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = str("chat.takeover_title"),
                style = MaterialTheme.typography.titleMedium,
                color = palette.foreground,
            )
            OutlinedButton(
                onClick = { viewModel.refreshTakeoverSnapshot(chatId) },
                enabled = chatId.isNotBlank() && !state.loading,
            ) {
                Text(if (state.loading) str("common.loading") else str("common.refresh"))
            }
        }
        when {
            state.loading && snapshot == null ->
                Text(str("common.loading"), style = MaterialTheme.typography.bodySmall, color = palette.mutedForeground)
            state.unavailable && snapshot == null ->
                Text(str("chat.takeover_empty"), style = MaterialTheme.typography.bodySmall, color = palette.mutedForeground)
            state.error != null && snapshot == null ->
                Text(str("chat.error_banner"), color = palette.destructiveText, style = MaterialTheme.typography.bodySmall)
            snapshot == null ->
                Text(str("chat.takeover_empty"), style = MaterialTheme.typography.bodySmall, color = palette.mutedForeground)
            else -> TakeoverSnapshotContent(snapshot)
        }
        if (snapshot != null) {
            val decoded = remember(snapshot.screenshotBase64) { decodeScreenshot(snapshot.screenshotBase64) }
            if (decoded != null) {
                Image(
                    bitmap = decoded.asImageBitmap(),
                    contentDescription = str("chat.takeover_title"),
                    contentScale = ContentScale.Fit,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 260.dp)
                        .clip(RoundedCornerShape(MyrmRadii.Md)),
                )
            }
            if (snapshot.pageUrl.isNotBlank()) {
                OutlinedButton(onClick = { openExternalUrl(context, snapshot.pageUrl) }) {
                    Icon(MyrmIcons.ExternalLink, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text("  " + str("chat.open_browser"))
                }
            }
        }
    }
}

@Composable
private fun TakeoverSnapshotContent(snapshot: TakeoverSnapshotUi) {
    val palette = MyrmThemeTokens.colors
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = snapshot.pageTitle.ifBlank { str("chat.takeover_title") },
            style = MaterialTheme.typography.titleSmall,
            color = palette.foreground,
        )
        if (snapshot.pageUrl.isNotBlank()) {
            Text(snapshot.pageUrl, style = MaterialTheme.typography.bodySmall, color = palette.mutedForeground)
        }
        Text(
            "${str("chat.takeover_refs")}: ${snapshot.refCount}",
            style = MaterialTheme.typography.bodySmall,
            color = palette.mutedForeground,
        )
    }
}

private fun decodeScreenshot(base64: String): android.graphics.Bitmap? {
    if (base64.isBlank() || base64.length > MAX_SCREENSHOT_BASE64_CHARS) return null
    return runCatching {
        val bytes = Base64.decode(base64, Base64.DEFAULT)
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
    }.getOrNull()
}

private const val MAX_SCREENSHOT_BASE64_CHARS = 2_000_000
