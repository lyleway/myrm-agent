package com.myrmagent.mobile.ui

/** Builds self-contained preview HTML with CSP and stripped active content for the zero-privilege WebView. */
object HtmlPreviewDocument {
    private val blockedBlocks =
        listOf(
            Regex("<script\\b[^>]*>[\\s\\S]*?</script>", RegexOption.IGNORE_CASE),
            Regex("<iframe\\b[^>]*>[\\s\\S]*?</iframe>", RegexOption.IGNORE_CASE),
            Regex("<object\\b[^>]*>[\\s\\S]*?</object>", RegexOption.IGNORE_CASE),
            Regex("<embed\\b[^>]*>", RegexOption.IGNORE_CASE),
            Regex("<form\\b[^>]*>[\\s\\S]*?</form>", RegexOption.IGNORE_CASE),
            Regex("<meta\\b[^>]*>", RegexOption.IGNORE_CASE),
            Regex("<link\\b[^>]*>", RegexOption.IGNORE_CASE),
            Regex("<base\\b[^>]*>", RegexOption.IGNORE_CASE),
        )
    private val eventAttribute =
        Regex("\\s+on[a-zA-Z]+\\s*=\\s*(\"[^\"]*\"|'[^']*'|[^\\s>]+)", RegexOption.IGNORE_CASE)
    private val javascriptScheme = Regex("javascript:", RegexOption.IGNORE_CASE)

    fun fromPlainText(title: String, text: String): String =
        buildDocument(title, "<div class=\"plain\">${escape(text)}</div>")

    fun make(title: String, bodyHtml: String): String = buildDocument(title, sanitize(bodyHtml))

    fun escape(value: String): String =
        value
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\"", "&quot;")
            .replace("'", "&#39;")

    fun sanitize(html: String): String {
        var current = html
        for (pattern in blockedBlocks) {
            current = pattern.replace(current, "")
        }
        current = eventAttribute.replace(current, "")
        current = javascriptScheme.replace(current, "#")
        for (pattern in blockedBlocks) {
            current = pattern.replace(current, "")
        }
        return current
    }

    private fun buildDocument(title: String, body: String): String =
        """
        <!doctype html>
        <html lang="en">
        <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'">
        <style>
        body { margin: 0; padding: 16px; font-family: sans-serif; line-height: 1.45; word-break: break-word; }
        .plain { white-space: pre-wrap; }
        pre, code { font-family: monospace; white-space: pre-wrap; }
        </style>
        <title>${escape(title)}</title>
        </head>
        <body>$body</body>
        </html>
        """.trimIndent()
}
