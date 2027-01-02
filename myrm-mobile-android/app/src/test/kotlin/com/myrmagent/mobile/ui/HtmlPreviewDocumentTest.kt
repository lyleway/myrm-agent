package com.myrmagent.mobile.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HtmlPreviewDocumentTest {
    @Test
    fun plainTextDocumentEscapesMarkupAndCarriesStrictCsp() {
        val html = HtmlPreviewDocument.fromPlainText("Title <b>", "<script>alert(1)</script>")
        assertTrue(html.contains("script-src 'none'"))
        assertTrue(html.contains("default-src 'none'"))
        assertTrue(html.contains("Title &lt;b&gt;"))
        assertTrue(html.contains("&lt;script&gt;alert(1)&lt;/script&gt;"))
        assertFalse(html.contains("<script>alert(1)</script>"))
    }

    @Test
    fun sanitizeStripsActiveContentAndEventHandlers() {
        val dirty =
            """
            <div onclick="steal()"><script>alert(1)</script><iframe src="https://example.com">x</iframe>
            <a href="javascript:alert(1)">link</a><b>ok</b><img src="data:image/png;base64,AA" onerror="x()"></div>
            """.trimIndent()
        val clean = HtmlPreviewDocument.sanitize(dirty)
        assertFalse(clean.contains("<script", ignoreCase = true))
        assertFalse(clean.contains("<iframe", ignoreCase = true))
        assertFalse(clean.contains("onclick", ignoreCase = true))
        assertFalse(clean.contains("onerror", ignoreCase = true))
        assertFalse(clean.contains("javascript:", ignoreCase = true))
        assertTrue(clean.contains("<b>ok</b>"))
        assertTrue(clean.contains("data:image/png;base64,AA"))
        val wrapped = HtmlPreviewDocument.make("Preview", dirty)
        assertTrue(wrapped.contains("script-src 'none'"))
        assertFalse(wrapped.contains("<script", ignoreCase = true))
    }
}
