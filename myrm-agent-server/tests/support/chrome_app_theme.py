"""The app's theme as its switch stores it in the browser profile, for Chrome E2E checks that look at both themes.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the page handles and the page-side script runner)

[OUTPUT]
- stored_theme: the theme the profile has stored, or ``None`` while the app runs in its default
- store_theme: store a theme (``None`` removes the choice); it takes effect when the page next loads
- theme_applied_js: the page script that is ready once the page runs in a theme

[POS]
The app keeps the choice in ``localStorage`` under ``theme`` and puts ``dark`` on the document root while it is dark. A test
that checks both themes stores the one it wants, reloads, reads, and finally hands the profile back as it found it, because
the browser is shared with the tests that follow.
"""

from __future__ import annotations

import json

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage


def stored_theme(client: ChromeMcpClient, page: McpPage) -> str | None:
    """The theme the browser profile has stored, or ``None`` when the app runs in its default."""
    state = client.evaluate(page, "(() => ({ value: localStorage.getItem('theme') }))()", timeout_sec=15.0)
    assert isinstance(state, dict), state
    value = state.get("value")
    return value if isinstance(value, str) else None


def store_theme(client: ChromeMcpClient, page: McpPage, theme: str | None) -> None:
    """Store ``theme`` as the theme switch does; ``None`` removes the choice. The page applies it when it next loads."""
    script = "localStorage.removeItem('theme')" if theme is None else f"localStorage.setItem('theme', {json.dumps(theme)})"
    client.evaluate(page, f"(() => {{ {script}; return {{ ok: true }}; }})()", timeout_sec=15.0)


def theme_applied_js(theme: str) -> str:
    """A page script that is ready once the document runs in ``theme`` (``light`` or ``dark``)."""
    return f"(() => ({{ ready: document.documentElement.classList.contains('dark') === {str(theme == 'dark').lower()} }}))()"
