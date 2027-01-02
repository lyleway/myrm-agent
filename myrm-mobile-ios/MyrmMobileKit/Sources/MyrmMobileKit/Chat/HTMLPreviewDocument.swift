// [INPUT] Untrusted chat text or HTML preview content.
// [OUTPUT] Self-contained HTML documents with CSP and stripped active content.
// [POS] Pure preview document builder; App renders it in a non-persistent, script-disabled WKWebView.

import Foundation

public enum HTMLPreviewDocument {
    private static let blockedBlocks = [
        "<script\\b[^>]*>[\\s\\S]*?</script>",
        "<iframe\\b[^>]*>[\\s\\S]*?</iframe>",
        "<object\\b[^>]*>[\\s\\S]*?</object>",
        "<embed\\b[^>]*>",
        "<form\\b[^>]*>[\\s\\S]*?</form>",
        "<meta\\b[^>]*>",
        "<link\\b[^>]*>",
        "<base\\b[^>]*>",
    ]

    private static let eventAttribute = "\\s+on[a-zA-Z]+\\s*=\\s*(\"[^\"]*\"|'[^']*'|[^\\s>]+)"
    private static let javascriptScheme = "(?i)javascript:"

    public static func fromPlainText(title: String, text: String) -> String {
        buildDocument(
            title: title,
            body: "<div class=\"plain\">\(escape(text))</div>"
        )
    }

    public static func make(title: String, bodyHTML: String) -> String {
        buildDocument(title: title, body: sanitize(bodyHTML))
    }

    private static func buildDocument(title: String, body: String) -> String {
        let safeBody = body
        let safeTitle = escape(title)
        return """
        <!doctype html>
        <html lang="en">
        <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'">
        <style>
        :root { color-scheme: light dark; }
        body { margin: 0; padding: 16px; font: -apple-system-body; line-height: 1.45; word-break: break-word; }
        .plain { white-space: pre-wrap; }
        a { color: -apple-system-link; }
        pre, code { font-family: ui-monospace, Menlo, monospace; white-space: pre-wrap; }
        </style>
        <title>\(safeTitle)</title>
        </head>
        <body>\(safeBody)</body>
        </html>
        """
    }

    public static func escape(_ value: String) -> String {
        value
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
            .replacingOccurrences(of: "'", with: "&#39;")
    }

    public static func sanitize(_ html: String) -> String {
        var current = html
        for pattern in blockedBlocks {
            current = replace(pattern: pattern, in: current, with: "", options: [.caseInsensitive])
        }
        current = replace(pattern: eventAttribute, in: current, with: "", options: [.caseInsensitive])
        current = replace(pattern: javascriptScheme, in: current, with: "#", options: [.caseInsensitive])
        // Re-run block removal once in case stripping nested tags exposed another block.
        for pattern in blockedBlocks {
            current = replace(pattern: pattern, in: current, with: "", options: [.caseInsensitive])
        }
        return current
    }

    private static func replace(
        pattern: String,
        in text: String,
        with replacement: String,
        options: NSRegularExpression.Options
    ) -> String {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: options) else {
            return text
        }
        let range = NSRange(text.startIndex..<text.endIndex, in: text)
        return regex.stringByReplacingMatches(
            in: text,
            options: [],
            range: range,
            withTemplate: replacement
        )
    }
}
