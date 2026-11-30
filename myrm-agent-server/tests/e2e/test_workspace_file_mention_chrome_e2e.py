"""Chrome E2E: typing ``@`` in the composer lists what the chat's workspace and wiki hold, and leaves out what the product guards.

Real chain, no mock of product logic: the composer asks ``GET /api/v1/files/suggest``, the server scans the chat workspace
or reads the knowledge base of the chat's agent, ranks the names and judges the best ones for safety, and the popover shows
what comes back. One scenario per kind of mention:

- ``@preview`` lists files. The workspace holds a credentials file whose name matches the query as well, next to a plain
  file named in the same shape: only the credentials file must stay out. Picking an entry stores a workspace-file reference.
- ``@folder:sr`` lists folders only: a file named alike must stay out. Picking a folder stores a folder reference.
- ``@wiki:gap-...`` lists a concept of the knowledge base of the agent of the chat. Picking it stores a wiki reference.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_workspace_file_mention_chrome_e2e.py
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from myrm_agent_harness.core.security.path import is_sensitive_file

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_workspace_files import open_chat_page, seed_chat_with_files, type_into_js

_COMPOSER = "[data-chat-input]"
# The rich-media fixture files that match ``@preview``, plus the files written by ``test_the_at_popover_lists_...``.
_LISTED = ("preview.png", "preview.pdf", "preview.svg", "preview_large.svg", "previewPanel.tsx", "preview-notes.txt")
# Named like ``_PLAIN`` and matching the query too, but the product holds it to contain credentials, by its name.
_GUARDED = "preview-credentials.pem"
_PLAIN = "preview-notes.txt"

_COMPOSER_READY_JS = """(() => ({
  ready: !!document.querySelector('[data-chat-input]') && !!window.__MYRM_E2E_CHAT__,
}))()"""


def _listed_js(names: Sequence[str]) -> str:
    return f"""(() => {{
  const labels = Array.from(document.querySelectorAll('[data-mention-item]')).map((item) => (item.textContent || '').trim());
  const wanted = {json.dumps(list(names))};
  return {{ ready: wanted.every((name) => labels.some((label) => label.includes(name))), labels }};
}})()"""


def _pick_js(name: str) -> str:
    return f"""(() => {{
  const item = Array.from(document.querySelectorAll('[data-mention-item]')).find(
    (el) => (el.textContent || '').includes({json.dumps(name)}),
  );
  if (!item) return {{ ok: false, err: 'item-not-found' }};
  item.click();
  return {{ ok: true }};
}})()"""


def _picked_js(reference_type: str, field: str, value: str) -> str:
    """The store holds a reference of ``reference_type`` whose ``field`` is ``value``."""
    return f"""(() => {{
  const store = window.__myrmChatStore?.getState?.();
  const mentions = Array.isArray(store?.mentionReferences) ? store.mentionReferences : [];
  const picked = mentions.find(
    (m) => m?.type === {json.dumps(reference_type)} && m?.[{json.dumps(field)}] === {json.dumps(value)},
  );
  return {{
    ready: Boolean(picked),
    mentions: mentions.map((m) => [m?.type, m?.path, m?.conceptName]),
    input: document.querySelector('[data-chat-input]')?.value ?? null,
  }};
}})()"""


def _type_and_list(client: ChromeMcpClient, page: McpPage, text: str, wanted: Sequence[str]) -> list[str]:
    """Type ``text`` in the composer; the labels of the popover once it lists every name in ``wanted``."""
    wait_sec = _warm_ui_parallel_wait_sec(90.0)
    wait_for_state(client, page, _COMPOSER_READY_JS, timeout_sec=wait_sec)
    typed = client.evaluate(page, type_into_js(_COMPOSER, text), timeout_sec=10.0)
    assert isinstance(typed, dict) and typed.get("ok") is True, typed
    # wait_for_state raises when the popover never lists every wanted name.
    listed = wait_for_state(client, page, _listed_js(wanted), timeout_sec=wait_sec)
    labels = listed.get("labels")
    assert isinstance(labels, list), listed
    return [str(label) for label in labels]


def _pick(client: ChromeMcpClient, page: McpPage, name: str, reference_type: str, field: str, value: str) -> dict[str, object]:
    """Click the popover entry holding ``name``; the page state once the store holds the reference it makes."""
    picked = client.evaluate(page, _pick_js(name), timeout_sec=15.0)
    assert isinstance(picked, dict) and picked.get("ok") is True, picked
    return wait_for_state(client, page, _picked_js(reference_type, field, value), timeout_sec=30.0)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_at_popover_lists_the_workspace_files_and_leaves_out_the_credentials_file() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(
        api_url,
        get_e2e_ui_url(),
        {"src/previewPanel.tsx": "export default null\n", _PLAIN: "meeting notes\n", _GUARDED: "not a real key\n"},
    )
    assert is_sensitive_file(_GUARDED), f"{_GUARDED} must be a name the product treats as credentials"
    assert not is_sensitive_file(_PLAIN), f"{_PLAIN} must be a name the product does not treat as credentials"

    with open_chat_page(chat) as (client, page):
        labels = _type_and_list(client, page, "@preview", _LISTED)
        assert not any(_GUARDED in label for label in labels), f"the popover lists the credentials file: {labels}"

        stored = _pick(client, page, "preview.png", "workspace_file", "path", "preview.png")
        assert "@preview.png" in str(stored.get("input")), stored


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_at_folder_popover_lists_folders_only_and_stores_a_folder_reference() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    # ``src-notes.txt`` starts with the typed letters like the folder ``src`` does, but it is a file.
    chat = seed_chat_with_files(
        api_url,
        get_e2e_ui_url(),
        {"src/previewPanel.tsx": "export default null\n", "src-notes.txt": "meeting notes\n"},
    )

    with open_chat_page(chat) as (client, page):
        labels = _type_and_list(client, page, "@folder:sr", ("src",))
        assert not any("src-notes.txt" in label for label in labels), f"the folder popover lists a file: {labels}"

        stored = _pick(client, page, "src", "workspace_folder", "path", "src")
        assert "@folder:src" in str(stored.get("input")), stored


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_at_wiki_popover_lists_a_concept_of_the_chat_agent_and_stores_a_wiki_reference() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_files(api_url, get_e2e_ui_url(), {})
    # The product's own seed route writes a concept page into the knowledge base of the agent the chat runs on.
    concept = http_json("POST", f"{api_url}/api/v1/chats/test/seed-wiki-provenance-gap-fixture?agent_id={chat.agent_id}")
    assert isinstance(concept, dict), concept
    concept_name = Path(str(concept.get("concept_relative_path") or "")).with_suffix("").as_posix()
    assert concept_name.startswith("e2e-provenance/gap-"), concept
    # The popover names a concept by the last part of its path; the reference keeps the whole path.
    shown_name = concept_name.rsplit("/", maxsplit=1)[-1]

    with open_chat_page(chat) as (client, page):
        _type_and_list(client, page, f"@wiki:{shown_name}", (shown_name,))

        stored = _pick(client, page, shown_name, "wiki_concept", "conceptName", concept_name)
        assert f"@wiki:{concept_name}" in str(stored.get("input")), stored
