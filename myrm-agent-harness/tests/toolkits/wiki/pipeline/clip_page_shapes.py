"""Hand-written HTML for the page shapes the clip fidelity thresholds were drawn from (no real site is fetched)."""

from __future__ import annotations

PAGE_URL = "https://example.test/page"


def _links(count: int, label: str, prefix: str) -> str:
    return "".join(f'<li><a href="{prefix}/{i}">{label} {i}</a></li>' for i in range(count))


def _paragraphs(count: int, sentence: str) -> str:
    return "".join(f"<p>{sentence.format(i=i)}</p>" for i in range(count))


def portal_html() -> str:
    """A news portal home: a channel menu and dated headline links, no prose; pruning leaves nothing."""
    headlines = "".join(
        f'<li><a href="/news/{i}">Headline {i}: the ministry announced a new round of measures this week</a>'
        f" <span>2026-12-{i + 1:02d}</span></li>"
        for i in range(8)
    )
    return (
        f"<html><body><div id='top'><ul>{_links(25, 'Channel', '/channel')}</ul></div>"
        f"<div id='focus'><ul>{headlines}</ul></div></body></html>"
    )


def function_manual_html() -> str:
    """A function manual: half the page is a related-functions list, the prose survives pruning."""
    prose = _paragraphs(
        15, "Parameter {i} controls how the function treats its input string and what it returns on failure, see notes."
    )
    return (
        f"<html><body><main><h1>strpos</h1>{prose}<h2>See also</h2>"
        f"<ul>{_links(27, 'related_function', '/manual')}</ul></main></body></html>"
    )


def docs_home_html() -> str:
    """A documentation home page: a few intro paragraphs above a long topic list, all inside main."""
    prose = _paragraphs(
        4, "Section {i} of the documentation explains the core concepts and how to get started quickly with examples."
    )
    return (
        f"<html><body><main><h1>Documentation</h1>{prose}<ul>{_links(24, 'Topic', '/docs')}</ul></main></body></html>"
    )


def link_directory_html() -> str:
    """A page that is only a list of named links: no body rows, so pruning cannot be compared with anything."""
    return f"<html><body><main><h1>Index</h1><ul>{_links(40, 'Entry', '/entry')}</ul></main></body></html>"


def shell_html() -> str:
    """A client-rendered shell that never rendered: nothing visible."""
    return "<html><body><div id='app'></div><script>window.boot()</script></body></html>"


def article_html() -> str:
    """An article with a menu and a footer around it; pruning drops both, the raw conversion keeps them."""
    prose = _paragraphs(
        10, "Paragraph {i} is plain prose that a reader came for, long enough to count as a body row of the page."
    )
    return (
        f"<html><body><nav><ul>{_links(10, 'Nav', '/n')}</ul></nav>"
        f"<article><h1>Title</h1>{prose}</article><footer>Footer text here</footer></body></html>"
    )
