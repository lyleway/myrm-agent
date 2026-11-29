"""Chrome LIVE E2E: a local file the wiki ingest tool is asked to read is judged like any other file read.

Real business flow, no mocks and no API shortcut for the chat turns themselves:

    user asks the live model to add a file to the wiki -> the model calls the wiki ingest tool with the file's path
    -> a file outside the folders of the chat parks the run behind the approval card, and the card says it reaches outside them
       - Approve: the file reaches the wiki (its raw file count grows by one) and the model answers
       - Reject: nothing reaches the wiki and the model answers
    -> a file inside a system folder never reaches a card: the tool is refused and nothing reaches the wiki
    -> a file inside the folder of the chat is asked about as a knowledge write only (the card blames no folder), a file
       there that the product holds to contain credentials says so on its card, and Reject keeps it out of the wiki
    -> the page reloaded behind the card and not yet knowing which agent the chat runs on still resumes the run as the
       agent of the chat: the file reaches that agent's wiki
    -> a run that writes a plan before it ingests parks behind the plan card first: the plan the user approves there is the
       plan the chat keeps, and the run it resumes goes on as the agent of the chat, whose wiki then takes the file.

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
from myrm_agent_harness.core.security.path import is_sensitive_file

from tests.support.chrome_chat_page_observe import reload_the_chat
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json
from tests.support.chrome_skill_hooks_approval import (
    approve_cards_until_reply,
    click_approve_plan,
    reject_cards_until_reply,
    wait_for_approval_card,
    wait_for_plan_card,
    wait_for_reply_without_card,
    wait_until_plan_answered,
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
from tests.support.hitl_live_e2e import set_private_plan_confirm

_INGEST_TOOL = "wiki_ingest_tool"
_SYSTEM_PROMPT = (
    f"You add files to the user's wiki with {_INGEST_TOOL} when asked. Call it once, with its source set to exactly the "
    "path the user gives, keeping every character of it. Whatever the tool answers, even a refusal, never call a tool "
    f"again: reply with the tool's answer word for word, then on a line of its own: {DONE_TOKEN}"
)
_PLAN_SYSTEM_PROMPT = (
    "You add files to the user's wiki. First call todo_write exactly once, with merge=false and exactly the goal and todos the "
    f"user gives. After it returned, call {_INGEST_TOOL} once, with its source set to exactly the path the user gives, keeping "
    "every character of it. Whatever that tool answers, even a refusal, never call a tool again: reply with the tool's answer "
    f"word for word, then on a line of its own: {DONE_TOKEN}"
)
# The approval card's wording for a call that reaches outside the folders of the chat, in both UI languages.
_OUTSIDE_REASON = "outside the folders available to this chat|可用文件夹之外"
# The card's wording for a file the product holds to contain credentials, in both UI languages.
_SENSITIVE_REASON = "may contain private information|可能包含隐私信息"
_PAGE_TEXT_JS = "(() => document.body?.innerText ?? '')()"
# What a reloaded page looks like until it has restored which agent the chat runs on.
_FORGET_AGENT_JS = """(() => {
  const store = window.__myrmChatStore;
  store.setState({ agentConfig: null });
  return store.getState().agentConfig === null;
})()"""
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


def _write_credentials_file(root: Path) -> Path:
    """A file the product holds to contain credentials, by its name; its content is harmless."""
    config = root / "config.json"
    config.write_text(f'{{"launch_review": "third Thursday", "ref": "{uuid.uuid4().hex}"}}\n', encoding="utf-8")
    assert is_sensitive_file(str(config)), "the product no longer holds config.json to contain credentials"
    return config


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


def _ask(probe: SkillChat, request: str, while_open: Callable[[ChromeMcpClient, McpPage], None]) -> None:
    drive_chat_turn(
        get_e2e_ui_url(),
        probe,
        request,
        invoke_skill=False,
        before_send=agent_bound(probe.agent_id),
        while_open=while_open,
    )


def _ask_to_ingest(probe: SkillChat, path: str, while_open: Callable[[ChromeMcpClient, McpPage], None]) -> None:
    _ask(probe, f"Add the file at this exact path to my wiki: `{path}`", while_open)


def _plan_then_ingest_request(path: str, steps: list[str]) -> str:
    todos = ", ".join(f"{{'id':'p{n}','content':'{step}','status':'pending'}}" for n, step in enumerate(steps, 1))
    return (
        f"Plan first: call todo_write once with merge=false, goal='Add the note' and todos=[{todos}]. "
        f"Then add the file at this exact path to my wiki: `{path}`"
    )


def _plan_steps(chat_id: str) -> list[str]:
    """The steps of the plan the chat keeps, as the plan panel's endpoint lists them."""
    answer = http_json("GET", f"{get_e2e_api_url()}/api/v1/goals/{chat_id}/plan")
    plan = answer.get("plan") if isinstance(answer, dict) else None
    steps = plan.get("steps") if isinstance(plan, dict) else None
    assert isinstance(steps, list), f"the chat keeps no plan: {answer!r}"
    return [str(step.get("description")) for step in steps if isinstance(step, dict)]


def _page_text(client: ChromeMcpClient, page: McpPage) -> str:
    text = client.evaluate(page, _PAGE_TEXT_JS, timeout_sec=15.0)
    assert isinstance(text, str), text
    return text


def _assert_card_says(client: ChromeMcpClient, page: McpPage, reason: str, note: Path) -> None:
    text = _page_text(client, page)
    assert re.search(rf"(?:{reason})[\s\S]{{0,400}}{re.escape(note.name)}", text), (
        f"the approval card does not say '{reason}' about {note.name}: {text[:1500]!r}"
    )


def _assert_card_blames_no_folder(client: ChromeMcpClient, page: McpPage, note: Path) -> None:
    """A file in the chat's own folder is asked about as a knowledge write: no reason about where the file is."""
    text = _page_text(client, page)
    assert note.name in text, f"the approval card does not show {note.name}: {text[:1500]!r}"
    assert not re.search(f"{_OUTSIDE_REASON}|{_SENSITIVE_REASON}", text), (
        f"the approval card blames the folder or the file's content for {note.name}: {text[:1500]!r}"
    )


def _in_folder_chat(tmp_path: Path, ledger: E2EResourceLedger, folder: Path) -> SkillChat:
    """The chat of ``_setup`` with ``folder`` as its folder, set through the API the folder picker uses."""
    probe = _setup(tmp_path, ledger)
    bound = http_json("PATCH", f"{get_e2e_api_url()}/api/v1/chats/{probe.chat_id}/workspace", body={"workspace_dir": str(folder)})
    assert isinstance(bound, dict) and bound.get("success") is True, bound
    return probe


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
        _assert_card_says(client, page, _OUTSIDE_REASON, note)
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
        _assert_card_says(client, page, _OUTSIDE_REASON, note)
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


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_in_the_chat_folder_is_asked_about_without_blaming_a_folder_and_ingested_once_approved(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    note = _write_note(short_root)
    probe = _in_folder_chat(tmp_path, e2e_resource_ledger, short_root)
    raw_before = _raw_files(probe.agent_id)

    def approve(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        _assert_card_blames_no_folder(client, page, note)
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
def test_a_credentials_file_in_the_chat_folder_says_so_on_its_card_and_stays_out_of_the_wiki_when_rejected(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    config = _write_credentials_file(short_root)
    probe = _in_folder_chat(tmp_path, e2e_resource_ledger, short_root)
    raw_before = _raw_files(probe.agent_id)

    def reject(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        _assert_card_says(client, page, _SENSITIVE_REASON, config)
        reject_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    _ask_to_ingest(probe, str(config), reject)

    assert _raw_files(probe.agent_id) == raw_before, "the rejected credentials file reached the wiki"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_run_resumed_by_a_page_that_forgot_the_chat_agent_ingests_into_the_wiki_of_that_agent(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    note = _write_note(short_root)
    probe = _setup(tmp_path, e2e_resource_ledger)
    raw_before = _raw_files(probe.agent_id)
    chat_url = f"{get_e2e_ui_url().rstrip('/')}{probe.ui_path}"

    def reload_then_approve(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        reload_the_chat(client, page, chat_url)
        # The card is not stored with the message: the reloaded page gets it back from the parked run.
        wait_for_approval_card(client, page)
        assert client.evaluate(page, _FORGET_AGENT_JS, timeout_sec=15.0) is True, "the page still knows the chat's agent"
        approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    _ask_to_ingest(probe, str(note), reload_then_approve)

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
def test_a_run_resumed_by_the_plan_card_goes_on_as_the_agent_of_the_chat_and_ingests_into_its_wiki(
    tmp_path: Path, short_root: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    note = _write_note(short_root)
    probe = setup_file_read_chat(tmp_path, e2e_resource_ledger, "e2ewikiplan", _PLAN_SYSTEM_PROMPT, tools=("planning", "wiki"))
    raw_before = _raw_files(probe.agent_id)
    steps = [f"{word} {uuid.uuid4().hex[:6]}" for word in ("Alpha", "Beta", "Gamma")]
    api_url = get_e2e_api_url()

    def approve_the_plan_then_the_file(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_plan_card(client, page)
        assert _raw_files(probe.agent_id) == raw_before, "the file reached the wiki while the plan still waited for the user"
        click_approve_plan(client, page)
        wait_until_plan_answered(client, page)
        # The run resumed by the plan goes on to the ingest call, whose card is its next stop.
        wait_for_approval_card(client, page)
        approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    set_private_plan_confirm(api_url, True)
    try:
        _ask(probe, _plan_then_ingest_request(str(note), steps), approve_the_plan_then_the_file)
    finally:
        set_private_plan_confirm(api_url, False)

    assert _raw_files(probe.agent_id) == raw_before + 1, _why_nothing_was_ingested(probe)
    assert _plan_steps(probe.chat_id) == steps, "the chat does not keep the plan the user approved"
