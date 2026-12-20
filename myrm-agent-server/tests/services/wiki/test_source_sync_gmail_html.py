"""Tests for Gmail HTML → Markdown conversion in wiki source sync."""

from __future__ import annotations

from app.services.wiki.source_sync.gmail.html_body import html_body_to_markdown


def test_html_body_to_markdown_converts_and_leaves_images_out() -> None:
    html = '<h1>Title</h1><p>Body<img src="https://mail.test/logo.png" alt="logo"></p>'

    assert html_body_to_markdown(html) == "# Title\n\nBody"


def test_html_body_to_markdown_empty_input() -> None:
    assert html_body_to_markdown("") == ""
