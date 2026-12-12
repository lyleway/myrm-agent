"""What a person who clips a page the server will not keep is told and can do next, with the real extension in a real browser.

[INPUT]
- conftest::stack (POS: the unpacked extension in a real Chromium profile, plus the site its tabs browse)
- tests.support.extension_clip_server::wiki_clip_server (POS: the production wiki clip routes over a temporary vault)
- tests.support.wiki_clip_e2e (POS: the page shapes the clip gate judges)

[OUTPUT]
- the guarantees about a refused clip: a page that drew nothing and a page that is only navigation are each refused with the
  extension's own copy, both in the popup's error line and in the notification, and nothing reaches the vault; selecting the
  headlines of that same page and clipping the selection, the way out the copy points to, is kept

[POS]
The content script captures what the browser really renders, the server judges it and the extension words the verdict, so
only the three together show what the person sees. The page is clipped by the function the context-menu entries call; the menu
itself is native browser UI that no test can click.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.extension_clip_server import WikiClipServer, wiki_clip_server
from tests.support.extension_real_browser import INTRANET_HOST, RealExtensionStack
from tests.support.wiki_clip_e2e import portal_html, shell_html

pytestmark = pytest.mark.e2e

# Runs on an extension page, where the browser grants every extension API the manifest names. The notification the clip raises
# is recorded as it is handed to the browser, since a headless browser shows no notification to read.
_CLIP_THE_TAB = """
async ({ serverUrl, tabUrl, mode }) => {
  const { state, whenRestored } = await import(chrome.runtime.getURL("src/background/state.js"));
  const { submitClipToWiki } = await import(chrome.runtime.getURL("src/background/clip.js"));
  await whenRestored();
  state.serverUrl = serverUrl;
  const raised = [];
  const create = chrome.notifications.create;
  chrome.notifications.create = (...args) => {
    raised.push(args[1]);
    return create.apply(chrome.notifications, args);
  };
  try {
    const tab = (await chrome.tabs.query({})).find((candidate) => candidate.url === tabUrl);
    await submitClipToWiki(tab, mode);
    for (let waited = 0; waited < 50 && raised.length === 0; waited += 1) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
  } finally {
    chrome.notifications.create = create;
  }
  return {
    lastError: state.lastError,
    errorKind: state.lastClipErrorKind,
    notifications: raised.map(({ title, message }) => ({ title, message })),
  };
}
"""

_SELECT_THE_HEADLINES = """
() => {
  const range = document.createRange();
  range.selectNodeContents(document.querySelector("#focus ul"));
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
}
"""


async def _copy(stack: RealExtensionStack, key: str) -> str:
    """The wording the browser resolves for ``key`` in its own UI language, so the check holds in every locale."""
    text = await stack.browser.evaluate("(key) => chrome.i18n.getMessage(key)", key)
    assert isinstance(text, str) and text, f"The extension has no copy named {key}"
    return text


async def _clip(stack: RealExtensionStack, server: WikiClipServer, tab_url: str, mode: str) -> dict[str, object]:
    outcome = await stack.browser.evaluate(_CLIP_THE_TAB, {"serverUrl": server.server_url, "tabUrl": tab_url, "mode": mode})
    assert isinstance(outcome, dict), f"The clip returned {outcome!r}"
    return outcome


async def _assert_refused_with(stack: RealExtensionStack, outcome: dict[str, object], key: str) -> None:
    copy = await _copy(stack, key)
    assert outcome["lastError"] == copy, outcome
    assert outcome["errorKind"] == "generic", outcome
    assert outcome["notifications"] == [{"title": await _copy(stack, "notifyClipErrorTitle"), "message": copy}], outcome


async def test_a_refused_clip_tells_the_person_to_clip_the_selection_and_the_selection_is_kept(
    stack: RealExtensionStack, tmp_path: Path
) -> None:
    async with wiki_clip_server(tmp_path / "vault") as server:
        tab = await stack.log_in(INTRANET_HOST)

        await tab.evaluate("(html) => { document.body.innerHTML = html; }", shell_html())
        await _assert_refused_with(stack, await _clip(stack, server, tab.url, "full_page"), "errClipEmptyBody")

        await tab.evaluate("(html) => { document.body.innerHTML = html; }", portal_html())
        await _assert_refused_with(stack, await _clip(stack, server, tab.url, "full_page"), "errClipNavigationOnly")
        assert server.raw_files() == [], "a refused clip left a file in the vault"

        # The same portal, the way out the copy points to: the headlines the person selects are kept.
        await tab.evaluate(_SELECT_THE_HEADLINES)
        kept = await _clip(stack, server, tab.url, "selection")
        assert kept["lastError"] == "", kept
        assert kept["notifications"] == [
            {"title": await _copy(stack, "notifyClipSuccessTitle"), "message": await _copy(stack, "clipSavedWithoutOrigin")}
        ], kept
        assert len(server.raw_files()) == 1
