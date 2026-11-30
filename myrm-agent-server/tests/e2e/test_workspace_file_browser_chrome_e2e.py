"""Chrome E2E: the Files tab of the workbench searches the whole workspace, keeps to the workspace, and keeps answering under load.

Real chain, no mock of product logic: the tab asks ``GET /api/v1/files/browse/files`` for its tree and
``GET /api/v1/files/browse/search`` for a name typed in its search box, and the server scans the chat workspace on a worker
thread, one scan at a time. One scenario per node:

- the search finds a file nested deeper than any tree the server answers with, leaves out the credentials file whose name
  matches as well, says so when no file matches, and opens the preview of a result;
- the tree lists the files of the workspace and none that a link leads to outside it, not even a folder whose name starts
  with the name of the workspace;
- while scans of every kind keep arriving, some of them refused, each one is answered as it should be and the search box
  still shows its results.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_workspace_file_browser_chrome_e2e.py
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import pytest
from myrm_agent_harness.core.security.path import is_sensitive_file

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    http_json_once,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_workspace_files import SeededChat, locale_labels, open_chat_page, seed_chat_with_files, type_into_js

_SEARCH_BOX = '[role="tabpanel"] input[type="search"]'
_PANEL = f"document.querySelector({json.dumps(_SEARCH_BOX)})?.closest('[role=\"tabpanel\"]')"

# The workbench is closed until the user opens it from the "More" menu of the nav rail. On a phone-width window the rail
# sits in a drawer that the "Show Sidebar" button opens first. Each step toggles something, so each is taken once, and the
# pointer events of a real press are replayed because Radix opens a menu on pointerdown, which a bare click() never sends.
_OPEN_FILES_TAB = """(() => {
  const labels = __LABELS__;
  const steps = (window.__e2eOpenFilesSteps = window.__e2eOpenFilesSteps ?? []);
  const isHydrated = (el) => Boolean(el) && Object.keys(el).some((key) => key.startsWith('__reactProps'));
  const shown = (el) => {
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && box.right > 0 && box.left < window.innerWidth;
  };
  const pressOnce = (step, el) => {
    if (!steps.includes(step)) {
      const opts = { bubbles: true, cancelable: true, composed: true, button: 0, detail: 1, view: window };
      steps.push(step);
      el.dispatchEvent(new PointerEvent('pointerdown', { ...opts, pointerId: 1, isPrimary: true }));
      el.dispatchEvent(new MouseEvent('mousedown', opts));
      el.dispatchEvent(new PointerEvent('pointerup', { ...opts, pointerId: 1, isPrimary: true }));
      el.dispatchEvent(new MouseEvent('mouseup', opts));
      el.dispatchEvent(new MouseEvent('click', opts));
    }
    return { ready: false, steps };
  };
  const tab = document.querySelector('[role="tab"][id$="-tab-files"]');
  if (tab) {
    tab.click();
    return { ready: Boolean(__PANEL__), steps };
  }
  const entry = Array.from(document.querySelectorAll('[data-testid="nav-more-menu"] [role^="menuitem"]')).find((el) =>
    labels.entry.includes(el.querySelector('span')?.textContent?.trim() ?? ''),
  );
  if (entry) return pressOnce('entry', entry);
  const more = document.querySelector('[data-testid="nav-more-trigger"]');
  if (isHydrated(more) && shown(more)) return pressOnce('more', more);
  const opener = Array.from(document.querySelectorAll('button')).find((el) =>
    labels.opener.includes(el.getAttribute('aria-label') ?? ''),
  );
  if (isHydrated(opener) && shown(opener)) return pressOnce('opener', opener);
  return { ready: false, steps, width: window.innerWidth };
})()"""

_NO_MATCH_JS = f"""(() => {{
  const text = {_PANEL}?.innerText ?? '';
  return {{ ready: /No matching files found|未找到匹配的文件/.test(text), text }};
}})()"""

_PREVIEW_TEXT_JS = """(() => {
  const block = document.querySelector('[data-testid="workspace-file-preview"]')?.querySelector('pre');
  return { ready: Boolean(block), text: block?.textContent || '' };
})()"""

_CLOSE_PREVIEW_JS = """(() => {
  const panel = document.querySelector('[data-testid="workspace-file-preview"]');
  const close = Array.from(panel?.querySelectorAll('button') ?? []).find((el) => /Close|关闭/i.test(el.title || ''));
  if (!close) return { ok: false };
  close.click();
  return { ok: true };
})()"""


def _tree_text_js(wanted: Sequence[str]) -> str:
    """The text of the Files tab once it shows every name in ``wanted``."""
    return f"""(() => {{
  const text = {_PANEL}?.innerText ?? '';
  return {{ ready: {json.dumps(list(wanted))}.every((name) => text.includes(name)), text }};
}})()"""


def _results_js(wanted: Sequence[str]) -> str:
    """The search results of a finished search once they hold every name in ``wanted``."""
    return f"""(() => {{
  const ul = {_PANEL}?.querySelector('ul[aria-busy="false"]');
  const rows = Array.from(ul?.querySelectorAll('li button') ?? []).map((el) => (el.textContent || '').trim());
  return {{ ready: {json.dumps(list(wanted))}.every((name) => rows.some((row) => row.includes(name))), rows }};
}})()"""


def _click_js(scope: str, name: str) -> str:
    """Click the first button holding ``name`` in the part of the page that ``scope`` (a script expression) selects."""
    return f"""(() => {{
  const button = Array.from(({scope})?.querySelectorAll('button') ?? []).find((el) => (el.textContent || '').includes({json.dumps(name)}));
  if (!button) return {{ ok: false, err: 'button-not-found' }};
  button.click();
  return {{ ok: true }};
}})()"""


def _files_tab_js() -> str:
    """The script that opens the Files tab; the control names come from the shipped locale files when a test runs."""
    labels = {"opener": locale_labels("layout", "showSidebar"), "entry": locale_labels("workbench", "hudTrigger")}
    return _OPEN_FILES_TAB.replace("__PANEL__", _PANEL).replace("__LABELS__", json.dumps(labels))


def _open_files_tab(client: ChromeMcpClient, page: McpPage) -> float:
    """Open the Files tab from the menu, as a user does; the seconds that each later wait on the page is given."""
    wait_sec = _warm_ui_parallel_wait_sec(90.0)
    opened = wait_for_state(client, page, _files_tab_js(), timeout_sec=wait_sec)
    assert "entry" in (opened.get("steps") or []), f"the Files tab did not come from the workbench entry of the menu: {opened}"
    return wait_sec


def _search(client: ChromeMcpClient, page: McpPage, query: str) -> None:
    typed = client.evaluate(page, type_into_js(_SEARCH_BOX, query), timeout_sec=10.0)
    assert isinstance(typed, dict) and typed.get("ok") is True, typed


def _data(payload: object) -> dict[str, object]:
    """The ``data`` of an API answer."""
    assert isinstance(payload, dict), payload
    data = payload.get("data")
    assert isinstance(data, dict), payload
    return data


def _entries(payload: object) -> list[dict[str, object]]:
    """The entries of a tree answer, nested ones included."""
    found: list[dict[str, object]] = []

    def walk(level: object) -> None:
        assert isinstance(level, list), level
        for entry in level:
            assert isinstance(entry, dict), entry
            found.append(entry)
            if entry.get("children"):
                walk(entry["children"])

    walk(_data(payload).get("entries"))
    return found


def _tree_answer(api_url: str, workspace: Path) -> list[dict[str, object]]:
    """The tree the server answers with for ``workspace`` at the deepest level it allows."""
    return _entries(http_json("GET", f"{api_url}/api/v1/files/browse/files?{urlencode({'path': workspace, 'depth': 3})}"))


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_search_box_finds_a_deeply_nested_file_and_never_lists_the_credentials_file() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    deep, listed, guarded = "needle-deep.txt", "needle-notes.txt", "needle-credentials.pem"
    chat = seed_chat_with_files(
        api_url,
        get_e2e_ui_url(),
        {
            f"a/b/c/d/e/{deep}": "the deep needle\n",
            f"notes/{listed}": "needle notes\n",
            guarded: "not a real key\n",
            "haystack.txt": "hay\n",
        },
    )
    assert is_sensitive_file(guarded), f"{guarded} must be a name the product treats as credentials"
    assert not is_sensitive_file(listed), f"{listed} must be a name the product does not treat as credentials"
    names = {str(entry["name"]) for entry in _tree_answer(api_url, chat.workspace)}
    assert deep not in names, f"the tree already reaches {deep}, so the search proves nothing about depth: {sorted(names)}"

    with open_chat_page(chat) as (client, page):
        wait_sec = _open_files_tab(client, page)
        wait_for_state(client, page, _tree_text_js(("haystack.txt",)), timeout_sec=wait_sec)

        _search(client, page, "needle")
        found = wait_for_state(client, page, _results_js((deep, listed)), timeout_sec=wait_sec)
        rows = found.get("rows")
        assert isinstance(rows, list), found
        assert not any(guarded in str(row) for row in rows), f"the search lists the credentials file: {rows}"

        clicked = client.evaluate(page, _click_js(_PANEL, deep), timeout_sec=15.0)
        assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked
        preview = wait_for_state(client, page, _PREVIEW_TEXT_JS, timeout_sec=wait_sec)
        assert "the deep needle" in str(preview["text"]), preview
        closed = client.evaluate(page, _CLOSE_PREVIEW_JS, timeout_sec=15.0)
        assert isinstance(closed, dict) and closed.get("ok") is True, closed

        _search(client, page, "zzqx-no-such-name")
        wait_for_state(client, page, _NO_MATCH_JS, timeout_sec=wait_sec)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_tree_lists_no_file_that_a_link_leads_to_outside_the_workspace() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(api_url, get_e2e_ui_url(), {"inside.txt": "inside\n", "docs/guide.txt": "guide\n"})
    workspace = chat.workspace
    # A folder whose name starts with the name of the workspace: a containment check that compares the paths as text
    # without a separator would take it for a part of the workspace.
    outside = Path(f"{workspace}-evil")
    assert not outside.exists(), outside
    outside.mkdir()
    try:
        (outside / "evil-note.txt").write_text("evil\n", encoding="utf-8")
        (workspace / "inside-link.txt").symlink_to("inside.txt")
        (workspace / "escape-dir").symlink_to(outside, target_is_directory=True)
        (workspace / "escape-file").symlink_to(outside / "evil-note.txt")
        (workspace / "docs" / "deeper-escape").symlink_to(outside, target_is_directory=True)

        answered = _tree_answer(api_url, workspace)
        names = {str(entry["name"]) for entry in answered}
        assert {"inside.txt", "inside-link.txt", "docs", "guide.txt"} <= names, sorted(names)
        led_out = {"escape-dir", "escape-file", "deeper-escape", "evil-note.txt"}
        assert not led_out & names, f"the tree lists what a link leads to outside the workspace: {sorted(led_out & names)}"
        root = os.path.realpath(workspace)
        stray = [str(entry["path"]) for entry in answered if not str(entry["path"]).startswith(root + os.sep)]
        assert not stray, f"the tree lists paths outside {root}: {stray}"

        with open_chat_page(chat) as (client, page):
            wait_sec = _open_files_tab(client, page)
            wait_for_state(client, page, _tree_text_js(("inside.txt", "docs")), timeout_sec=wait_sec)
            clicked = client.evaluate(page, _click_js(_PANEL, "docs"), timeout_sec=15.0)
            assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked
            shown = wait_for_state(client, page, _tree_text_js(("guide.txt",)), timeout_sec=wait_sec)
            shown_led_out = [name for name in led_out if name in str(shown["text"])]
            assert not shown_led_out, f"the Files tab shows what a link leads to outside the workspace: {shown_led_out}"
    finally:
        shutil.rmtree(outside, ignore_errors=True)


@dataclass(frozen=True)
class _Scan:
    kind: str
    path: str
    status: int


def _scans(chat: SeededChat) -> list[_Scan]:
    """One request per kind of workspace scan, two of them refused: the status the server must answer each with."""
    workspace = str(chat.workspace)
    base = "/api/v1/files"
    return [
        _Scan("tree", f"{base}/browse/files?{urlencode({'path': workspace, 'depth': 3})}", 200),
        _Scan("search", f"{base}/browse/search?{urlencode({'workspace': workspace, 'q': 'bulk-needle', 'limit': 50})}", 200),
        _Scan("suggest", f"{base}/suggest?{urlencode({'chat_id': chat.chat_id, 'q': 'bulk-needle', 'limit': 30})}", 200),
        _Scan("folders", f"{base}/browse?{urlencode({'path': workspace})}", 200),
        _Scan("refused-folder", f"{base}/browse?{urlencode({'path': '/etc'})}", 400),
        _Scan("refused-tree", f"{base}/browse/files?{urlencode({'path': f'{workspace}/bulk/bulk-needle-000.txt'})}", 400),
    ]


@contextmanager
def _scan_storm(api_url: str, scans: Sequence[_Scan], workers: int = 6) -> Iterator[list[tuple[_Scan, int, object]]]:
    """Keep every kind of scan in flight from several threads until the block ends; what each request was answered with."""
    answers: list[tuple[_Scan, int, object]] = []
    stop = threading.Event()

    def keep_asking(first: int) -> None:
        turn = first
        while not stop.is_set():
            scan = scans[turn % len(scans)]
            turn += 1
            try:
                status, body = http_json_once("GET", f"{api_url}{scan.path}", timeout_sec=120.0)
            except Exception as exc:  # noqa: BLE001 - a request that got no answer is a finding, reported with the others
                status, body = -1, repr(exc)
            answers.append((scan, status, body))

    threads = [threading.Thread(target=keep_asking, args=(first,), daemon=True) for first in range(workers)]
    for thread in threads:
        thread.start()
    try:
        yield answers
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=150.0)


def _assert_answered_as_it_should(answers: Sequence[tuple[_Scan, int, object]], scans: Sequence[_Scan]) -> None:
    wrong = [(scan.kind, status, str(body)[:200]) for scan, status, body in answers if status != scan.status]
    assert not wrong, f"scans answered with the wrong status: {wrong[:5]}"
    counts = Counter(scan.kind for scan, _status, _body in answers)
    assert all(counts[scan.kind] >= 3 for scan in scans), f"a kind of scan was hardly answered during the storm: {dict(counts)}"
    first_of = {scan.kind: body for scan, _status, body in reversed(answers)}
    assert "bulk" in {str(entry["name"]) for entry in _entries(first_of["tree"])}, first_of["tree"]
    for kind, bound in (("search", 50), ("suggest", 30)):
        results = _data(first_of[kind]).get("results")
        assert isinstance(results, list) and len(results) == bound, (kind, results)
    folders = _data(first_of["folders"]).get("entries")
    assert isinstance(folders, list), first_of["folders"]
    assert "bulk" in {str(entry["name"]) for entry in folders if isinstance(entry, dict)}, folders


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_search_box_still_answers_while_scans_of_every_kind_keep_arriving() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(
        api_url, get_e2e_ui_url(), {f"bulk/bulk-needle-{index:03d}.txt": f"{index}\n" for index in range(120)}
    )
    scans = _scans(chat)

    with _scan_storm(api_url, scans) as answers, open_chat_page(chat) as (client, page):
        wait_sec = _open_files_tab(client, page)
        _search(client, page, "bulk-needle-00")
        wait_for_state(client, page, _results_js(("bulk-needle-000.txt",)), timeout_sec=wait_sec)

    _assert_answered_as_it_should(answers, scans)
