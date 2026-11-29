"""Chrome LIVE E2E: a local file the wiki ingest tool is asked to read is judged like any other file read.

Real business flow, no mocks and no API shortcut for the chat turns themselves:

    user asks the live model to add a file to the wiki -> the model calls the wiki ingest tool with the file's path
    -> a file outside the folders of the chat parks the run behind the approval card, and the card says it reaches outside them
       - Approve: the file reaches the wiki (its raw file count grows by one) and the model answers
       - Reject: nothing reaches the wiki and the model answers
    -> a file inside a system folder never reaches a card: the tool is refused and nothing reaches the wiki.

The raw file count of the chat's agent is the product's own account of what that agent's wiki took in
(``GET /api/v1/wiki/stats?agent_id=``: a wiki is kept per agent), read before the turn, while the card waits and after the
answer.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_ingest_path_approval_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json
from tests.support.chrome_skill_hooks_approval import (
    approve_cards_until_reply,
    reject_cards_until_reply,
    wait_for_approval_card,
    wait_for_reply_without_card,
)
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, SkillChat, setup_file_read_chat
from tests.support.chrome_skill_hooks_observe import (
    backend_log_since,
    completed_assistant_replies,
    stored_messages,
    transcript_text,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger

_INGEST_TOOL = "wiki_ingest_tool"
_SYSTEM_PROMPT = (
    f"You add files to the user's wiki with {_INGEST_TOOL} when asked. Call it once, with its source set to exactly the "
    "path the user gives, keeping every character of it. Whatever the tool answers, even a refusal, never call a tool "
    f"again: reply with the tool's answer word for word, then on a line of its own: {DONE_TOKEN}"
)
# The approval card's wording for a call that reaches outside the folders of the chat, in both UI languages.
_OUTSIDE_REASON = "outside the folders available to this chat|可用文件夹之外"
_PAGE_TEXT_JS = "(() => document.body?.innerText ?? '')()"
# A folder no approval can open: the permission engine refuses it outright, on a path no file is behind.
_FORBIDDEN_FOLDER = "/etc"


@pytest.fixture
def short_root() -> Iterator[Path]:
    """A short folder under ``/tmp``: the model copies the path into its tool call, and a long pytest temp path does not
    survive that copy on every model."""
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="wi", dir="/tmp")))
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _write_note(root: Path) -> Path:
    note = root / f"notes-{uuid.uuid4().hex[:8]}.md"
    note.write_text(f"# Launch notes\n\nThe launch review is on the third Thursday. Ref {uuid.uuid4().hex}.\n", encoding="utf-8")
    return note


def _raw_files(agent_id: str) -> int:
    stats = http_json("GET", f"{get_e2e_api_url()}/api/v1/wiki/stats?agent_id={agent_id}")
    assert isinstance(stats, dict), stats
    return int(stats["total_raw_files"])


def _why_nothing_was_ingested(probe: SkillChat) -> str:
    """Failure text for an approved ingestion that left the wiki unchanged.

    The chat does not store what a tool answered, so the model's relay of it (the prompt asks for one) is the only
    account of it; the raw files of every agent's wiki say where an ingested file went.
    """
    api_url = get_e2e_api_url()
    stats = http_json("GET", f"{api_url}/api/v1/wiki/stats?agent_id={probe.agent_id}")
    assert isinstance(stats, dict), stats
    wikis = Path(str(stats["wiki_path"])).parent
    held = sorted(str(path.relative_to(wikis)) for path in wikis.glob("*/raw/**/*") if path.is_file())
    log = backend_log_since(api_url, probe.log_offset, limit=400)
    errors = [line[:400] for line in log.splitlines() if re.search(r" - ERROR - |ingest|raw_gate|PATH_MOVED", line, re.I)]
    return (
        "the approved file did not reach the wiki\n"
        f"--- what the model relayed of the tool's answer ---\n{completed_assistant_replies(stored_messages(probe.chat_id, api_url))}\n"
        f"--- raw files of every agent's wiki under {wikis} ---\n{held[:80]}\n"
        f"--- backend log lines about it ---\n{errors[-20:]}"
    )


def _setup(tmp_path: Path, ledger: E2EResourceLedger) -> SkillChat:
    return setup_file_read_chat(tmp_path, ledger, "e2ewikiingest", _SYSTEM_PROMPT, tools=("wiki",))


def _ask_to_ingest(probe: SkillChat, path: str, while_open: Callable[[ChromeMcpClient, McpPage], None]) -> None:
    drive_chat_turn(
        get_e2e_ui_url(),
        probe,
        f"Add the file at this exact path to my wiki: `{path}`",
        invoke_skill=False,
        before_send=agent_bound(probe.agent_id),
        while_open=while_open,
    )


def _assert_card_names_the_file_as_outside(client: ChromeMcpClient, page: McpPage, note: Path) -> None:
    text = client.evaluate(page, _PAGE_TEXT_JS, timeout_sec=15.0)
    assert isinstance(text, str), text
    assert re.search(rf"(?:{_OUTSIDE_REASON})[\s\S]{{0,400}}{re.escape(note.name)}", text), (
        f"the approval card does not name {note.name} as outside the folders of the chat: {text[:1500]!r}"
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_outside_the_chat_folders_waits_for_approval_and_is_ingested_once_approved(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    note = _write_note(short_root)
    probe = _setup(tmp_path, e2e_resource_ledger)
    raw_before = _raw_files(probe.agent_id)

    def approve(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        _assert_card_names_the_file_as_outside(client, page, note)
        assert _raw_files(probe.agent_id) == raw_before, "the file reached the wiki while the card was still waiting for the user"
        approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    _ask_to_ingest(probe, str(note), approve)

    assert _raw_files(probe.agent_id) == raw_before + 1, _why_nothing_was_ingested(probe)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_outside_the_chat_folders_stays_out_of_the_wiki_when_rejected(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    note = _write_note(short_root)
    probe = _setup(tmp_path, e2e_resource_ledger)
    raw_before = _raw_files(probe.agent_id)

    def reject(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        _assert_card_names_the_file_as_outside(client, page, note)
        reject_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    _ask_to_ingest(probe, str(note), reject)

    assert _raw_files(probe.agent_id) == raw_before, "the rejected file reached the wiki"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_in_a_system_folder_is_refused_without_a_card(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    probe = _setup(tmp_path, e2e_resource_ledger)
    raw_before = _raw_files(probe.agent_id)
    path = f"{_FORBIDDEN_FOLDER}/e2e-wiki-probe-{uuid.uuid4().hex[:8]}.md"

    def wait_for_the_refusal(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_reply_without_card(client, page, probe, DONE_TOKEN)

    _ask_to_ingest(probe, path, wait_for_the_refusal)

    transcript = transcript_text(probe.chat_id, get_e2e_api_url())
    assert _INGEST_TOOL in transcript, "the model never called the ingest tool, so nothing was refused"
    assert "forbidden zone" in transcript, f"the refusal did not name the forbidden folder: {transcript[:1500]}"
    assert _raw_files(probe.agent_id) == raw_before, "a file in a system folder reached the wiki"
