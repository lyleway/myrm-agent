"""Chrome LIVE E2E: the security reviewer's verdict on a shell command decides whether the run asks the user.

Real business flow, no mocks and no API shortcut for the chat turn itself:

    user asks the live model to run one plain shell command in the chat's workspace -> auto mode puts the command to the
    security reviewer, a call to the user's own model that the server builds like every other agent call -> the verdict
    decides: ALLOW runs the command with no card, anything else parks the run behind a card (the test presses Reject, so only
    the reviewer's ALLOW can ever run the command) -> the run ends with its reply, and the page shows it.

Which verdict the model gives is its own business. That it gives one is the test: a reviewer that raised, ran past its budget
or answered in a shape the reply contract cannot parse leaves one of three warnings in the backend log, and the command goes
to a person on a generic receipt instead.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_auto_review_verdict_chrome_e2e.py::test_the_reviewers_verdict_decides_whether_a_shell_command_asks
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import assert_page_settled, wait_for_reply_on_page
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json, wait_for_state
from tests.support.chrome_skill_hooks_approval import click_reject, wait_for_approval_card
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, DONE_TOKEN, SkillChat, setup_file_read_chat
from tests.support.chrome_skill_hooks_observe import backend_log_since, completed_reply_containing, stored_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.hitl_live_e2e import enable_private_auto_review

_PROBE_FILE = "review-probe.txt"
# The redirect keeps the risk classifier from calling the command safe (``touch`` alone is safe and never reaches the
# reviewer); the command only writes one small file into the chat's own workspace.
_REQUEST = (
    f"Create the file {_PROBE_FILE} holding the word ok: run exactly this one shell command with the bash tool, and no "
    f"other command: echo ok > {_PROBE_FILE} . After it finishes, whatever its result, and even if it was denied and "
    f"never ran, reply with exactly: {DONE_TOKEN}"
)
_SYSTEM_PROMPT = (
    f"You run shell commands with {BASH_TOOL} when the user asks. Call it exactly once with the command the user gives, "
    "then reply with the exact words the user requests."
)
# What the approval layer logs when the reviewer gave no verdict and the call went to a person on a generic receipt.
_NO_VERDICT_WARNINGS = ("Security reviewer gave no verdict", "Security reviewer failed", "Security reviewer returned")
# What the approval layer logs when the reviewer refuses a command; an ALLOW is logged below the backend's level.
_DENIED = "[LLM_REVIEW] Denied"
# The agent asks for the tool, the reviewer judges the call, the agent replies: three calls of the user's model.
_MIN_MODEL_CALLS = 3
_QUEUE_LEN_JS = "(window.__MYRM_E2E_CHAT__?.toolApprovalSnapshot?.().queueLen ?? 0)"
_NO_CARD_JS = f"(() => ({{ ready: {_QUEUE_LEN_JS} === 0 }}))()"
_RUN_TIMEOUT_SEC = 240.0


def _workspace_of(api_url: str, chat_id: str) -> Path:
    response = http_json("GET", f"{api_url}/api/v1/chats/{chat_id}")
    data = response.get("data") if isinstance(response, dict) else None
    chat = data.get("chat") if isinstance(data, dict) else None
    assert isinstance(chat, dict) and chat.get("workspace_dir"), response
    return Path(str(chat["workspace_dir"]))


def _reject_every_card_until_the_reply(client: ChromeMcpClient, page: McpPage, probe: SkillChat, cards: list[str]) -> None:
    """Press Reject on each card the run parks behind, noting what the page shows, until the reply is stored and on the page."""
    api_url = get_e2e_api_url()
    deadline = time.monotonic() + _RUN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if completed_reply_containing(stored_messages(probe.chat_id, api_url), DONE_TOKEN) is not None:
            wait_for_reply_on_page(client, page, probe, "the reply of the run is stored but the page did not show it")
            assert_page_settled(client, page)
            return
        if client.evaluate(page, _QUEUE_LEN_JS, timeout_sec=15.0):
            card = wait_for_approval_card(client, page)
            cards.append(str(card.get("sample"))[:200])
            click_reject(client, page)
            wait_for_state(client, page, _NO_CARD_JS, timeout_sec=60.0)
        time.sleep(2.0)
    pytest.fail(f"no reply with {DONE_TOKEN} within {_RUN_TIMEOUT_SEC:.0f}s; cards seen: {cards}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_reviewers_verdict_decides_whether_a_shell_command_asks(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    api_url = get_e2e_api_url()
    probe = setup_file_read_chat(tmp_path, e2e_resource_ledger, "e2ereview", _SYSTEM_PROMPT)
    enable_private_auto_review(api_url)
    cards: list[str] = []

    drive_chat_turn(
        get_e2e_ui_url(),
        probe,
        _REQUEST,
        invoke_skill=False,
        while_open=lambda client, page: _reject_every_card_until_the_reply(client, page, probe, cards),
    )

    log = backend_log_since(api_url, probe.log_offset, limit=100_000)
    no_verdict = [line for line in log.splitlines() if any(warning in line for warning in _NO_VERDICT_WARNINGS)]
    assert not no_verdict, "the reviewer gave no verdict:\n" + "\n".join(no_verdict)
    workspace = _workspace_of(api_url, probe.chat_id)
    model_calls = len((workspace / "usage_ledger.jsonl").read_text().splitlines())
    ran = (workspace / _PROBE_FILE).exists()
    verdict = "ALLOW" if ran else "DENY" if _DENIED in log else "UNCERTAIN"
    print(f"E2E_AUTO_REVIEW_VERDICT[{probe.chat_id}]: verdict={verdict} model_calls={model_calls} cards={cards}", flush=True)
    assert model_calls >= _MIN_MODEL_CALLS, f"the reviewer made no model call of its own: {model_calls} calls in the ledger"
    assert ran != bool(cards), f"the command runs with no card exactly when the reviewer allowed it: ran={ran} cards={cards}"
