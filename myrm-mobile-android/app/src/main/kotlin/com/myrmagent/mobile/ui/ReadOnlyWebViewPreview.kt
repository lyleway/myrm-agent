package com.myrmagent.mobile.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.webkit.SslErrorHandler
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView

/**
 * Zero-privilege read-only HTML preview: no file/content access, no scripts, no JavaScript bridge; every link
 * navigation is cancelled and http/https/mailto targets are handed to the system browser via ACTION_VIEW.
 */
@Composable
fun ReadOnlyWebViewPreview(html: String, modifier: Modifier = Modifier) {
    val holder = remember { WebViewHolder() }
    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            val view =
                WebView(ctx).apply {
                    settings.allowFileAccess = false
                    settings.allowContentAccess = false
                    settings.javaScriptEnabled = false
                    settings.domStorageEnabled = false
                    settings.databaseEnabled = false
                    settings.javaScriptCanOpenWindowsAutomatically = false
                    settings.setSupportMultipleWindows(false)
                    settings.setGeolocationEnabled(false)
                    settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                    settings.mediaPlaybackRequiresUserGesture = true
                    webViewClient =
                        object : WebViewClient() {
                            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                                val target = request?.url?.toString() ?: return true
                                if (!target.startsWith("about:blank")) openExternalUrl(ctx, target)
                                return true
                            }

                            override fun onReceivedSslError(
                                view: WebView?,
                                handler: SslErrorHandler?,
                                error: android.net.http.SslError?,
                            ) {
                                handler?.cancel()
                            }
                        }
                    setDownloadListener { _, _, _, _, _ -> }
                    loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
                }
            holder.view = view
            holder.html = html
            view
        },
        update = { view ->
            if (holder.html != html) {
                holder.html = html
                view.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
            }
        },
    )
    DisposableEffect(Unit) {
        onDispose {
            holder.view?.stopLoading()
            holder.view?.destroy()
            holder.view = null
        }
    }
}

private class WebViewHolder {
    var view: WebView? = null
    var html: String? = null
}

internal fun openExternalUrl(context: Context, url: String): Boolean {
    val uri = runCatching { Uri.parse(url) }.getOrNull() ?: return false
    val scheme = uri.scheme?.lowercase() ?: return false
    if (scheme != "http" && scheme != "https" && scheme != "mailto") return false
    val intent = Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    return runCatching {
        context.startActivity(intent)
        true
    }.getOrDefault(false)
}
