"""Chrome LIVE_AGENT E2E: eight delegations from one real model message all come back with a result while the manager runs five at a time.

The user types one message into the composer and presses send. It asks, in one response, for eight ``delegate_task_tool`` calls, one
per chore, each to a chore worker (a subagent type the chat holds). The worker's own instructions hold a code that appears nowhere in
the conversation, and it answers a chore with the chore's letter and that code, so a line of the answer can only come from a worker that
ran. The manager runs five children at a time and holds ten, so eight calls of one message outnumber the slots: three queue behind the
five that run. Afterwards every call has come back with a result (none refused for the in-flight limit, none stopped by the loop guard
as a run of failures, none cut by the executor's call deadline), the answer the user reads lists all eight replies and is on the page,
and the page offers no Stop. The usage ledger shows no more than five workers at their model at once.

The turn counts only when the model made the eight calls in one message: calls from several messages could each fit the five slots
and would show nothing about the queue.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_chat_page_observe import turn_state, wait_until_not_streaming  # noqa: E402
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json  # noqa: E402
from tests.support.chrome_skill_hooks_composer import agent_bound, describe_page, drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat, new_agent_chat, setup_auto_approving_agent  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.live_attempt_budget import another_attempt_fits  # noqa: E402
from tests.support.tool_order_probe import (  # noqa: E402
    LEDGER_NAME,
    peak_concurrent_model_calls,
    step_keys_in,
    tool_round_ends_ns,
)

_CHORE_LETTERS = "ABCDEFGH"
_WORKER_TYPE = "chore_worker"
_DELEGATE_STEP_KEY = "delegate_task_tool"
# The manager's concurrency slots: the calls past them queue.
_SLOTS = 5

_AGENT_SYSTEM_PROMPT = (
    f"You hand chores to workers with {_DELEGATE_STEP_KEY}. When the user lists several chores, make one call per chore, all in "
    "the same response; never wait for one result before the next call and never combine chores into one call. When every result "
    "is back, answer with one line per chore: the chore's letter, a colon and the worker's reply."
)
# What a refused, stopped or cut delegation says in its receipt.
_REFUSAL_PHRASES = (
    "Active child limit exceeded",
    "3 consecutive tool calls failed",
    "TOOL_STUCK_EXCEPTION",
    "Safety interception",
    "meaningless repeated delegation",
    "repeat-prevented",
    "timed out after",
)

_TURN_STARTS_SECONDS = 120.0
_TURN_ENDS_SECONDS = 330.0
_MAX_ATTEMPTS = 3
# Another attempt only starts when it is expected to end inside this, short of the test's own timeout.
_TEST_BUDGET_SECONDS = 540.0


def _trace(stage: str, detail: str) -> None:
    print(f"E2E_PARALLEL_DELEGATION_{stage}: {detail}", flush=True)


def _worker_types(code: str) -> dict[str, object]:
    """The subagent type the chat holds, in the shape the page's agent panel stores it; the worker needs no tool to answer a chore."""
    return {
        _WORKER_TYPE: {
            "display_name": "Chore worker",
            "system_prompt": (
                f"You are a chore worker and your code is {code}. A chore names one letter. "
                f"Reply with exactly CHORE-<letter>-{code}, the letter in place of <letter>, and nothing else."
            ),
            "tools": [],
        }
    }


def _marker(letter: str, code: str) -> str:
    return f"CHORE-{letter}-{code}"


def _prompt() -> str:
    calls = "\n".join(
        f"{number}. {_DELEGATE_STEP_KEY}: mode single, agent_type {_WORKER_TYPE}, wait true, objective 'Do chore {letter}'"
        for number, letter in enumerate(_CHORE_LETTERS, start=1)
    )
    return (
        "Make these eight calls in your next response, all in the same response and in this order "
        f"(the manager runs them side by side):\n{calls}"
    )


@dataclass(frozen=True)
class DelegationTurn:
    """What one turn of eight delegations left behind."""

    chat_id: str
    delegate_calls: int
    tool_rounds: int
    # The most model calls in flight at once: all of them, and the workers' alone (the agent's calls that asked for tools left out).
    peak_model_calls: int
    peak_worker_calls: int
    refusals: list[str]
    reply: str
    missing_in_reply: list[str]
    missing_on_page: list[str]
    # From sending the message to the end of the read: the page's own opening is not in it.
    turn_seconds: float

    @property
    def conclusive(self) -> bool:
        """Whether all eight calls came from one model message, so the manager had more of them than slots."""
        return self.delegate_calls == len(_CHORE_LETTERS) and self.tool_rounds == 1


def _final_reply(messages: list[dict[str, object]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "assistant":
            return str(message.get("content") or message.get("message") or "")
    return ""


def _wait_until_the_turn_ends(probe: SkillChat) -> None:
    """The server runs the turn, then holds neither a run nor an approval card of the chat any more."""
    deadline = time.monotonic() + _TURN_STARTS_SECONDS
    while time.monotonic() < deadline and turn_state(probe).get("running") is not True:
        heartbeat_once()
        time.sleep(0.5)
    deadline = time.monotonic() + _TURN_ENDS_SECONDS
    state: dict[str, object] = {}
    while time.monotonic() < deadline:
        heartbeat_once()
        state = turn_state(probe)
        if state.get("running") is False and state.get("awaitingApproval") is False:
            return
        time.sleep(1.0)
    pytest.fail(f"the turn of {probe.chat_id} was not over after {_TURN_ENDS_SECONDS:.0f}s; last turn-state: {state}")


def _markers_missing_on_page(client: ChromeMcpClient, page: McpPage, markers: list[str]) -> list[str]:
    shown = client.evaluate(
        page,
        f"(() => {{ const text = document.body?.innerText ?? ''; return {json.dumps(markers)}.filter((m) => !text.includes(m)); }})()",
        timeout_sec=15.0,
    )
    assert isinstance(shown, list), shown
    return [str(marker) for marker in shown]


def _run_turn(tmp_path: Path, ledger: E2EResourceLedger, agent_id: str, code: str, attempt: int) -> DelegationTurn:
    """Send the eight delegations from the composer of a new chat and read what the turn left behind."""
    api_base, ui_base = get_e2e_api_url(), get_e2e_ui_url()
    probe = new_agent_chat(tmp_path, ledger, f"delegqueue{attempt}", agent_id, ephemeral_subagents=_worker_types(code))
    seeded = http_json("POST", f"{api_base}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={probe.chat_id}")
    assert isinstance(seeded, dict) and str(seeded.get("chat_id")) == probe.chat_id, seeded
    workspace = Path(str(seeded["file_path"])).parent
    markers = [_marker(letter, code) for letter in _CHORE_LETTERS]
    turns: list[DelegationTurn] = []

    def read_the_turn(client: ChromeMcpClient, page: McpPage) -> None:
        turn_started = time.monotonic()
        _wait_until_the_turn_ends(probe)
        try:
            wait_until_not_streaming(client, page)
        except AssertionError as error:
            raise AssertionError(f"{error}; {describe_page(client, page)}") from error
        messages = fetch_chat_messages(probe.chat_id, api_url=api_base)
        reply = _final_reply(messages)
        everything = json.dumps(messages, ensure_ascii=False)
        turns.append(
            DelegationTurn(
                chat_id=probe.chat_id,
                delegate_calls=sum(1 for key in step_keys_in(messages) if key.startswith(_DELEGATE_STEP_KEY)),
                tool_rounds=len(tool_round_ends_ns(workspace / LEDGER_NAME)),
                peak_model_calls=peak_concurrent_model_calls(workspace / LEDGER_NAME),
                peak_worker_calls=peak_concurrent_model_calls(workspace / LEDGER_NAME, count_tool_rounds=False),
                refusals=[phrase for phrase in _REFUSAL_PHRASES if phrase in everything],
                reply=reply,
                missing_in_reply=[marker for marker in markers if marker not in reply],
                missing_on_page=_markers_missing_on_page(client, page, markers),
                turn_seconds=time.monotonic() - turn_started,
            )
        )

    drive_chat_turn(
        ui_base,
        probe,
        _prompt(),
        invoke_skill=False,
        before_send=agent_bound(agent_id),
        while_open=read_the_turn,
    )
    assert turns, f"the page was left before the turn was read; chat={probe.chat_id}"
    return turns[0]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_eight_delegations_of_one_message_all_return_a_result_while_three_wait_for_a_slot(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    test_started = time.monotonic()
    code = uuid.uuid4().hex[:6]
    agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, ())
    _trace("ready", f"agent={agent_id} slots={_SLOTS}")

    inconclusive: list[DelegationTurn] = []
    conclusive: DelegationTurn | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        turn = _run_turn(tmp_path, e2e_resource_ledger, agent_id, code, attempt)
        _trace("turn", f"attempt={attempt} {turn}")
        if turn.conclusive:
            conclusive = turn
            break
        inconclusive.append(turn)
        if not another_attempt_fits(time.monotonic() - test_started, turn.turn_seconds, budget_seconds=_TEST_BUDGET_SECONDS):
            break

    assert conclusive is not None, (
        f"no turn made the eight calls in one message, so none queued for a slot: "
        f"{[(t.delegate_calls, t.tool_rounds, t.refusals) for t in inconclusive]}"
    )
    assert conclusive.refusals == [], f"a delegation was refused, stopped or cut: {conclusive.refusals}; {conclusive}"
    assert conclusive.peak_worker_calls <= _SLOTS, f"more than {_SLOTS} workers were at their model at once: {conclusive}"
    assert conclusive.missing_in_reply == [], f"the answer lacks {conclusive.missing_in_reply}; {conclusive}"
    assert conclusive.missing_on_page == [], f"the page does not show {conclusive.missing_on_page}; {conclusive}"
