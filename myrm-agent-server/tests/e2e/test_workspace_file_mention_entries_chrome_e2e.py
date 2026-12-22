"""Chrome E2E: a workspace file or folder is referenced from the Files tab, by its path inside the workspace.

Real chain, no mock of product logic: the Files tab lists the chat workspace, and its right-click menu and the header of its file
preview add a reference to the composer. The reference names the entry by the path the server resolves, not by its bare name, so
two files called ``utils.py`` in different folders are two different references. One scenario per entry point:

- the right-click menu references a file, a second file of the same name in another folder, and a folder
- the header of the file preview references the open file, and referencing it again changes nothing

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_workspace_file_mention_entries_chrome_e2e.py
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_workbench_tabs import open_workbench_tab
from tests.support.chrome_workspace_files import SeededChat, locale_labels, open_chat_page, seed_chat_with_files

_PANEL = 'document.querySelector(\'[role="tabpanel"] input[type="search"]\')?.closest(\'[role="tabpanel"]\')'
_FILES = {
    "a/utils.py": "def first():\n    return 1\n",
    "b/utils.py": "def second():\n    return 2\n",
    "src/index.ts": "export {}\n",
}

_MENTION_FILE = locale_labels("workspace", "mentionFile")
_MENTION_FOLDER = locale_labels("workspace", "mentionFolder")

# The row of the ``index``-th entry called ``name`` in the open tab, in the order the tree lists them.
_ROW = (
    f"Array.from(({_PANEL})?.querySelectorAll('span[title]') ?? [])"
    ".filter((el) => el.getAttribute('title') === __NAME__)[__INDEX__]?.closest('div.group')"
)


def _row(name: str, index: int = 0) -> str:
    return _ROW.replace("__NAME__", json.dumps(name)).replace("__INDEX__", str(index))


def _rows_js(name: str, count: int) -> str:
    return f"(() => {{ const rows = Array.from(({_PANEL})?.querySelectorAll('span[title]') ?? []).filter((el) => el.getAttribute('title') === {json.dumps(name)}); return {{ ready: rows.length === {count}, count: rows.length }}; }})()"


def _open_row_js(name: str, index: int = 0) -> str:
    """Click the row's name, which opens a folder and previews a file."""
    return f"""(() => {{
  const button = ({_row(name, index)})?.querySelector('button');
  if (!button) return {{ ok: false, err: 'row-not-found' }};
  button.click();
  return {{ ok: true }};
}})()"""


def _right_click_js(name: str, index: int = 0) -> str:
    return f"""(() => {{
  const row = {_row(name, index)};
  if (!row) return {{ ok: false, err: 'row-not-found' }};
  const box = row.getBoundingClientRect();
  row.dispatchEvent(new MouseEvent('contextmenu', {{
    bubbles: true, cancelable: true, button: 2, view: window, clientX: box.left + box.width / 2, clientY: box.top + box.height / 2,
  }}));
  return {{ ok: true }};
}})()"""


def _pick_menu_item_js(labels: Sequence[str]) -> str:
    return f"""(() => {{
  const item = Array.from(document.querySelectorAll('div.fixed button')).find((el) => {json.dumps(list(labels))}.includes((el.textContent || '').trim()));
  if (!item) return {{ ok: false, err: 'menu-item-not-found' }};
  item.click();
  return {{ ok: true }};
}})()"""


def _press_preview_header_js(labels: Sequence[str]) -> str:
    return f"""(() => {{
  const button = Array.from(document.querySelectorAll('[data-testid="workspace-file-preview"] button')).find((el) =>
    {json.dumps(list(labels))}.includes(el.getAttribute('aria-label') ?? ''),
  );
  if (!button) return {{ ok: false, err: 'header-button-not-found' }};
  button.click();
  return {{ ok: true }};
}})()"""


_STATE_JS = """(() => {
  const state = window.__myrmChatStore?.getState?.();
  const references = Array.isArray(state?.mentionReferences) ? state.mentionReferences : [];
  const strip = document.querySelector('[data-testid="composer-context-chip-strip"]');
  return {
    references: references.map((ref) => ({ type: ref.type, path: ref.path ?? null, label: ref.label ?? null })),
    chips: strip ? strip.innerText : '',
  };
})()"""


def _references_are(count: int) -> str:
    return f"(() => {{ const state = {_STATE_JS}; return {{ ready: state.references.length === {count}, ...state }}; }})()"


def _do(client: ChromeMcpClient, page: McpPage, script: str) -> None:
    done = client.evaluate(page, script, timeout_sec=15.0)
    assert isinstance(done, dict) and done.get("ok") is True, done


def _open_files_tab(client: ChromeMcpClient, page: McpPage, wanted: Sequence[str]) -> float:
    """Open the Files tab as a user does and wait until it lists ``wanted``; the seconds each later wait on the page is given."""
    wait_sec = open_workbench_tab(client, page, "files", _PANEL)
    for name in wanted:
        wait_for_state(client, page, _rows_js(name, 1), timeout_sec=wait_sec)
    return wait_sec


def _seed() -> SeededChat:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    return seed_chat_with_files(api_url, get_e2e_ui_url(), _FILES)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_right_click_menu_references_files_and_folders_by_their_path_in_the_workspace() -> None:
    chat = _seed()
    with open_chat_page(chat) as (client, page):
        wait_sec = _open_files_tab(client, page, ("a", "b", "src"))
        # Both folders open: two rows called utils.py, the first in ``a`` and the second in ``b``.
        _do(client, page, _open_row_js("a"))
        _do(client, page, _open_row_js("b"))
        wait_for_state(client, page, _rows_js("utils.py", 2), timeout_sec=wait_sec)

        _do(client, page, _right_click_js("utils.py", 0))
        _do(client, page, _pick_menu_item_js(_MENTION_FILE))
        wait_for_state(client, page, _references_are(1), timeout_sec=wait_sec)
        _do(client, page, _right_click_js("utils.py", 1))
        _do(client, page, _pick_menu_item_js(_MENTION_FILE))
        wait_for_state(client, page, _references_are(2), timeout_sec=wait_sec)
        _do(client, page, _right_click_js("src"))
        _do(client, page, _pick_menu_item_js(_MENTION_FOLDER))
        state = wait_for_state(client, page, _references_are(3), timeout_sec=wait_sec)

        # The model is told the path inside the workspace: the two files of one name are two references.
        assert state["references"] == [
            {"type": "workspace_file", "path": "a/utils.py", "label": "@utils.py"},
            {"type": "workspace_file", "path": "b/utils.py", "label": "@utils.py"},
            {"type": "workspace_folder", "path": "src", "label": "@src"},
        ], state
        assert "utils.py" in str(state["chips"]) and "src" in str(state["chips"]), state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_header_of_the_file_preview_references_the_open_file_once() -> None:
    chat = _seed()
    with open_chat_page(chat) as (client, page):
        wait_sec = _open_files_tab(client, page, ("a", "b", "src"))
        _do(client, page, _open_row_js("b"))
        wait_for_state(client, page, _rows_js("utils.py", 1), timeout_sec=wait_sec)
        _do(client, page, _open_row_js("utils.py"))
        wait_for_state(
            client,
            page,
            "(() => ({ ready: Boolean(document.querySelector('[data-testid=\"workspace-file-preview\"]')) }))()",
            timeout_sec=wait_sec,
        )

        _do(client, page, _press_preview_header_js(_MENTION_FILE))
        state = wait_for_state(client, page, _references_are(1), timeout_sec=wait_sec)
        assert state["references"] == [{"type": "workspace_file", "path": "b/utils.py", "label": "@utils.py"}], state

        # The same file again adds nothing: the store keeps one reference per entry.
        _do(client, page, _press_preview_header_js(_MENTION_FILE))
        again = client.evaluate(page, _STATE_JS, timeout_sec=15.0)
        assert isinstance(again, dict) and again["references"] == state["references"], again
