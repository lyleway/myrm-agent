package com.myrmagent.mobile.ui

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.myrmagent.mobile.session.TakeoverSnapshotUi

@Composable
fun TakeoverPreviewCard(viewModel: MyrmViewModel, chatId: String) {
    val state by viewModel.takeover.collectAsStateWithLifecycle()
    val snapshot = state.snapshot
    val context = LocalContext.current

    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text("Takeover preview", style = MaterialTheme.typography.titleMedium)
                OutlinedButton(
                    onClick = { viewModel.refreshTakeoverSnapshot(chatId) },
                    enabled = chatId.isNotBlank() && !state.loading,
                ) {
                    Text(if (state.loading) "Refreshing…" else "Refresh")
                }
            }
            when {
                state.loading && snapshot == null -> Text("Loading browser snapshot…", style = MaterialTheme.typography.bodySmall)
                state.unavailable && snapshot == null ->
                    Text(
                        "No active browser session for this chat. Preview is unavailable.",
                        style = MaterialTheme.typography.bodySmall,
                    )
                state.error != null && snapshot == null ->
                    Text(
                        state.error ?: "",
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                    )
                snapshot == null ->
                    Text(
                        "Load a read-only preview of the browser the agent is controlling.",
                        style = MaterialTheme.typography.bodySmall,
                    )
                else -> TakeoverSnapshotContent(snapshot)
            }
            if (state.error != null && snapshot != null) {
                Text(
                    state.error ?: "",
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (snapshot != null) {
                val decoded =
                    remember(snapshot.screenshotBase64) {
                        decodeScreenshot(snapshot.screenshotBase64)
                    }
                if (decoded != null) {
                    Image(
                        bitmap = decoded.asImageBitmap(),
                        contentDescription = "Browser takeover snapshot",
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxWidth().heightIn(max = 240.dp),
                    )
                } else if (snapshot.screenshotBase64.isBlank()) {
                    Text("No screenshot available.", style = MaterialTheme.typography.bodySmall)
                }
                if (snapshot.pageUrl.isNotBlank()) {
                    OutlinedButton(onClick = { openExternalUrl(context, snapshot.pageUrl) }) {
                        Text("Open in browser")
                    }
                }
            }
        }
    }
}

@Composable
private fun TakeoverSnapshotContent(snapshot: TakeoverSnapshotUi) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = snapshot.pageTitle.ifBlank { "Untitled page" },
            style = MaterialTheme.typography.titleSmall,
        )
        if (snapshot.pageUrl.isNotBlank()) {
            Text(snapshot.pageUrl, style = MaterialTheme.typography.bodySmall)
        }
        val viewport =
            if (snapshot.viewportWidth != null && snapshot.viewportHeight != null) {
                "${snapshot.viewportWidth} x ${snapshot.viewportHeight}"
            } else {
                "unknown"
            }
        Text(
            "Viewport: $viewport · Interactive refs: ${snapshot.refCount}",
            style = MaterialTheme.typography.bodySmall,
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
