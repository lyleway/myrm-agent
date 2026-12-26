"""Chrome E2E: the wiki concept search on the real server, and a page renamed in the wiki settings tree.

The concept search reads an index keyed by page name and answers the best matches, at most ``limit`` of them, without paging. The settings
tree renames a single page by moving its file, and the index has to follow the move. Nothing between the page and the index is stubbed:
the real settings page sends the move, the real server moves the file and re-keys the index, and the searches are the request the
research panel's concept picker sends. No model is involved.

Contract asserted:

* a search answers its best matches, at most ``limit`` of them, with ``has_more`` set when the answer was cut at the limit. The answer is hybrid
  (the word's matches with the nearest vectors beside them), so the pages seeded here are checked for presence, not as the whole answer;
  an explicit ``offset=0`` changes nothing;
* a search takes no offset: ``offset=1`` is refused with 400 and a negative offset with 422, and a refusal leaves the answer as it was;
* a page renamed through the tree's rename dialog is found, by a word only its body holds, under its new name and no longer under the
  old one.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_concept_search_chrome_e2e.py
"""

from __future__ import annotations

import json
import time
import urllib.parse
import uuid
from collections.abc import Callable

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    dismiss_blocking_modals,
    ensure_desktop_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    http_json_once,
    open_wiki_settings_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)

_UI_WAIT_SEC = 60.0
_INDEX_WAIT_SEC = 30.0

# Both locales of the page: the test does not pin one.
_RENAME_LABELS = ("重命名", "Rename")
_CONFIRM_LABELS = ("确认", "Confirm")

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

# Opens the Concepts tab with the whole pointer sequence Radix Tabs needs under real-browser hydration; ready once the tree has rows.
_CONCEPTS_TAB_JS = """(() => {
  const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
  const tab = shell && [...shell.querySelectorAll('[role="tab"]')].find((el) => /词条管理|Concepts/.test((el.textContent || '').trim()));
  if (!tab) return { ready: false, err: 'no-tab' };
  if (tab.getAttribute('data-state') !== 'active') {
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      tab.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
    }
    return { ready: false, clicked: true };
  }
  return { ready: document.querySelectorAll('[role="treeitem"]').length > 0 };
})()"""

# Ready once the tree lists the page and no dialog is open: before the rename for the old name, after it for the new one.
_TREE_STATE_JS = """((name) => {
  const names = [...document.querySelectorAll('[role="treeitem"] span.font-medium')].map((s) => (s.textContent || '').trim());
  const dialogOpen = Boolean(document.querySelector('[role="dialog"]'));
  return { names, dialogOpen, ready: names.includes(name) && !dialogOpen };
})"""

_CLICK_RENAME_JS = """((args) => {
  const row = [...document.querySelectorAll('[role="treeitem"]')]
    .find((r) => (r.querySelector('span.font-medium')?.textContent || '').trim() === args.name);
  const button = row && [...row.querySelectorAll('button[aria-label]')].find((b) => args.labels.includes(b.getAttribute('aria-label')));
  if (!button) return { ok: false, err: row ? 'rename-button-missing' : 'row-missing' };
  button.click();
  return { ok: true };
})"""

# The dialog opens with the page's current name. The input is a controlled React field, so the new name goes in through the native
# setter; the poll that finds it in the field presses confirm.
_FILL_NAME_JS = """((args) => {
  const dialog = document.querySelector('[role="dialog"]');
  const input = dialog && dialog.querySelector('input');
  if (!input) return { ready: false };
  if (input.value !== args.name) {
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    input.focus();
    setValue.call(input, args.name);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return { ready: false, filled: true };
  }
  const confirm = [...dialog.querySelectorAll('button')].find((b) => args.labels.includes((b.textContent || '').trim()));
  if (!confirm || confirm.disabled) return { ready: false, err: 'confirm-missing' };
  confirm.click();
  return { ready: true };
})"""


def _call(expression: str, argument: object) -> str:
    return f"({expression})({json.dumps(argument, ensure_ascii=False)})"


def _as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), value
    return value


def _concepts_url(api_url: str, word: str, **params: int) -> str:
    return f"{api_url}/api/v1/wiki/concepts?{urllib.parse.urlencode({'query': word, **params})}"


def _seed_page(api_url: str, name: str, word: str) -> None:
    """Publish one page through the real apply route, the one the settings page writes through."""
    body: dict[str, object] = {
        "op": "create_note",
        "concept_name": name,
        "body": f"This ledger entry holds the word {word}.",
        "page_type": "entity",
    }
    applied = _as_dict(http_json("POST", f"{api_url}/api/v1/wiki/apply?caller=settings", body=body))
    assert applied.get("success") is True, f"{name} was not written: {applied}"
    assert applied.get("staged_for_review") is False, f"{name} waits for a review, so no search can find it: {applied}"


def _matches(api_url: str, word: str) -> list[str]:
    """The page names the concept search answers for the word, the request the research panel's concept picker sends."""
    concepts = _as_dict(http_json("GET", _concepts_url(api_url, word, limit=20, offset=0))).get("concepts")
    assert isinstance(concepts, list), concepts
    return [str(name) for name in concepts]


def _wait_for_matches(api_url: str, word: str, settled: Callable[[list[str]], bool], what: str) -> None:
    """The index follows a write at once, yet the search is polled so a slower flush is not read as a failure."""
    deadline = time.monotonic() + _INDEX_WAIT_SEC
    found = _matches(api_url, word)
    while not settled(found) and time.monotonic() < deadline:
        time.sleep(1.0)
        found = _matches(api_url, word)
    assert settled(found), f"the search for {word} answered {found}, which does not {what}"


def _delete_pages(api_url: str, names: list[str]) -> None:
    for name in names:
        http_json(
            "DELETE",
            f"{api_url}/api/v1/wiki/concepts/{urllib.parse.quote(name, safe='/')}",
            expected_statuses=frozenset({200, 204, 404}),
        )


def _rename_in_tree(client: ChromeMcpClient, page: McpPage, old_name: str, new_name: str) -> None:
    """Rename the page the way a user does: its row's rename button, the new name in the dialog, confirm."""
    wait_for_state(client, page, _CONCEPTS_TAB_JS, timeout_sec=_UI_WAIT_SEC)
    wait_for_state(client, page, _call(_TREE_STATE_JS, old_name), timeout_sec=_UI_WAIT_SEC)
    clicked = _as_dict(
        client.evaluate(page, _call(_CLICK_RENAME_JS, {"name": old_name, "labels": list(_RENAME_LABELS)}), timeout_sec=15.0)
    )
    assert clicked.get("ok") is True, f"the tree row of {old_name} has no rename button: {clicked}"
    wait_for_state(
        client, page, _call(_FILL_NAME_JS, {"name": new_name, "labels": list(_CONFIRM_LABELS)}), timeout_sec=_UI_WAIT_SEC
    )
    tree = wait_for_state(client, page, _call(_TREE_STATE_JS, new_name), timeout_sec=_UI_WAIT_SEC)
    print(f"E2E_WIKI_TREE_AFTER_RENAME: {json.dumps(tree, ensure_ascii=False)}", flush=True)
    names = tree["names"]
    assert isinstance(names, list) and old_name not in names, f"the tree still lists {old_name} after the rename: {tree}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_page_renamed_in_the_wiki_tree_is_found_under_its_new_name_only() -> None:
    """One page, renamed from the settings tree: the search by a word of its body answers the new name and no longer the old."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)

    suffix = uuid.uuid4().hex[:8]
    old_name, new_name, word = f"ledger{suffix}", f"archive{suffix}", f"renameword{suffix}"
    _seed_page(api_url, old_name, word)
    try:
        _wait_for_matches(api_url, word, lambda found: old_name in found, "find the page under the name it was written with")
        warm_ui_route("/settings/wiki")
        wiki_page_url = f"{ui_url.rstrip('/')}/settings/wiki"
        with open_wiki_settings_mcp_page(wiki_page_url, timeout_ms=120_000, request_timeout_sec=180.0) as (client, page):
            client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
            dismiss_blocking_modals(client, page, recover_url=wiki_page_url)
            ensure_desktop_viewport(client, page)
            _rename_in_tree(client, page, old_name, new_name)
        _wait_for_matches(
            api_url,
            word,
            lambda found: new_name in found and old_name not in found,
            "find the page under its new name and not under the old one",
        )
    finally:
        _delete_pages(api_url, [old_name, new_name])


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_a_concept_search_returns_its_best_matches_and_takes_no_offset() -> None:
    """Three pages hold one word: a search caps at its limit, an offset is refused, and the refusal changes nothing."""
    api_url = get_e2e_api_url()
    suffix = uuid.uuid4().hex[:8]
    word = f"searchword{suffix}"
    names = [f"entry{number}{suffix}" for number in (1, 2, 3)]
    for name in names:
        _seed_page(api_url, name, word)
    try:
        _wait_for_matches(api_url, word, lambda found: set(names) <= set(found), "hold the three pages")

        capped = _as_dict(http_json("GET", _concepts_url(api_url, word, limit=2)))
        assert isinstance(capped["concepts"], list) and len(capped["concepts"]) == 2, capped
        assert capped["has_more"] is True, capped
        explicit = _as_dict(http_json("GET", _concepts_url(api_url, word, limit=5, offset=0)))
        omitted = _as_dict(http_json("GET", _concepts_url(api_url, word, limit=5)))
        assert explicit == omitted, f"an explicit offset=0 answered {explicit}, not {omitted}"
        assert isinstance(explicit["concepts"], list) and set(names) <= set(explicit["concepts"]), explicit

        status, refusal = http_json_once("GET", _concepts_url(api_url, word, limit=2, offset=1))
        assert status == 400, f"a search with offset=1 was answered {status}: {refusal}"
        assert "does not page" in str(_as_dict(refusal).get("detail")), refusal
        status, refusal = http_json_once("GET", _concepts_url(api_url, word, limit=2, offset=-1))
        assert status == 422, f"a search with a negative offset was answered {status}: {refusal}"

        after_refusal = _as_dict(http_json("GET", _concepts_url(api_url, word, limit=5, offset=0)))
        assert after_refusal == explicit, f"the refused offset changed the answer from {explicit} to {after_refusal}"
    finally:
        _delete_pages(api_url, names)
