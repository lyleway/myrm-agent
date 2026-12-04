"""The delegation turn the queue E2E nodes share: the chore worker type, the agent that hands out chores and the message that lists them."""

from __future__ import annotations

from pathlib import Path

from tests.support.delegation_chores import AGENT_SYSTEM_PROMPT, DELEGATE_TOOL, WORKER_TYPE, chore_prompt, worker_types
from tests.support.tool_order_probe import BASH_STEP_KEY


def test_a_chore_message_lists_one_waiting_delegation_per_letter_that_runs_the_script_with_the_letter() -> None:
    lines = chore_prompt(Path("/w/step.py"), "ABCDEFGH").splitlines()

    assert lines[0].startswith("Make these eight calls in your next response, all eight in that one response;")
    assert lines[1:] == [
        f"{number}. {DELEGATE_TOOL}: mode single, agent_type {WORKER_TYPE}, wait true, objective 'Run python3 /w/step.py {letter}'"
        for number, letter in enumerate("ABCDEFGH", start=1)
    ]


def test_detached_chores_ask_for_a_receipt_at_once() -> None:
    lines = chore_prompt(Path("/w/step.py"), "ABCDEFGHIJKL", wait=False).splitlines()

    assert lines[0].startswith("Make these twelve calls in your next response, all twelve in that one response;")
    assert len(lines) == 13
    assert all("wait false" in line for line in lines[1:])


def test_the_agent_hands_every_chore_to_a_worker_and_runs_nothing_itself() -> None:
    assert f"with {DELEGATE_TOOL} and never run a command yourself" in AGENT_SYSTEM_PROMPT
    assert "you get every result together afterwards" in AGENT_SYSTEM_PROMPT
    assert AGENT_SYSTEM_PROMPT.endswith("Never combine chores into one call.")


def test_the_chore_worker_type_holds_only_the_shell_tool() -> None:
    worker = worker_types()[WORKER_TYPE]

    assert isinstance(worker, dict)
    assert worker["tools"] == [BASH_STEP_KEY]
