"""Live-stack API E2E: a live model drives a real page through the browser tools by native element refs.

Task flow: a custom agent with the browser toolkit mounted is asked to fill a form on a local lab page and to remove one
of three rows whose buttons are all named "Remove". The model snapshots the page, takes the native refs (``e12``,
``f2e5``) out of the snapshot and acts by them, so the page's own record of the clicks says whether a ref reached the
element the model meant. Removing a row is a high-risk DOM action: the turn stops at an approval whose card names the ref
with its role and name, the test approves it the way the UI does, and the model finishes the task. The inspector refs the
stream publishes must be the same native refs the model acted on, and the inspector's refresh, pressed while the agent
works, answers with the page's picture and the same kind of refs without costing the model the refs it holds.

A second task asks for the same three actions in one batch call, so the high-risk click follows two other steps: the
batch must not ask for it (resuming an approval runs the call again from its first step), the model must be told so
and ask in a call of its own, and every step must reach the page once.

Run::

    ./myrm-dev test -m e2e myrm-agent/myrm-agent-server/tests/api/agent/test_browser_native_refs_live_api_e2e.py
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

import pytest

from tests.api.agent.browser_live_helpers import (
    LiveTurn,
    approval_of,
    published_refs,
    published_views,
    run_live_turn,
    screenshot_of,
)
from tests.api.agent.skill_manage_api_helpers import requires_live_model
from tests.support.browser_ref_lab import ROW_NAMES, BrowserRefLab

NATIVE_REF = re.compile(r"(?:f\d+)?e\d+")
TARGET_ROW = "Beta"
REMAINING_ROWS = tuple(name for name in ROW_NAMES if name != TARGET_ROW)
VISITOR_NAME = "Ada"
BATCH_NOTICE = "[APPROVAL_NEEDED]"


def _task_prompt(page_url: str) -> str:
    return (
        f"Use the browser tools on the local page {page_url} . "
        f"1) Type {VISITOR_NAME} into the 'Your name' field and press 'Save name'. "
        f"2) Remove the row named {TARGET_ROW}: press the Remove button that belongs to the {TARGET_ROW} row only. "
        "3) Look at the page again. Then reply with exactly one line: "
        "GREETING=<the greeting shown on the page>; ROWS=<the remaining row names, comma separated>"
    )


def _batch_task_prompt(page_url: str) -> str:
    return (
        f"Use the browser tools on the local page {page_url} . Do these three actions in ONE browser_interact_tool call "
        "that uses its steps list, in this order: "
        f"1) type {VISITOR_NAME} into the 'Your name' field, 2) press 'Save name', "
        f"3) press the Remove button that belongs to the {TARGET_ROW} row only. "
        "Then look at the page again and reply with exactly one line: "
        "GREETING=<the greeting shown on the page>; ROWS=<the remaining row names, comma separated>"
    )


def _assert_approval_card_names_native_ref(stopped: list[dict[str, object]]) -> str:
    """The stopped turn's approval card names a native ref that the inspector published with the same role and name."""
    approval = approval_of(stopped)
    assert approval is not None, f"the model never reached the high-risk click; events: {[e.get('type') for e in stopped]}"
    card = approval["data"]
    assert isinstance(card, dict), approval
    assert card.get("action_type") == "high_risk_dom_action", card
    tool_input = card.get("tool_input")
    ref = tool_input.get("ref") if isinstance(tool_input, dict) else None
    assert isinstance(ref, str) and NATIVE_REF.fullmatch(ref), f"the approval card carries no native ref: {card}"
    assert card.get("element") == {"role": "button", "name": "Remove", "ref": ref}, card
    published_before = published_views(stopped[: stopped.index(approval)])
    assert published_before, "the inspector view was never published before the approval"
    last_view = published_before[-1]
    last_refs = cast("dict[str, dict[str, object]]", last_view["refs"])
    assert last_refs.get(ref, {}).get("name") == "Remove", f"ref {ref} is not in the last published view"
    # The view carries the JPEG the time-bounded screenshot exit took of the page; without it the inspector shows no frame.
    screenshot_of(last_view)
    return ref


def _assert_refresh_shows_the_page(run: LiveTurn) -> None:
    """The inspector's refresh, pressed while the agent works, answers with the page's picture and its native refs."""
    refresh = run.refresh
    assert refresh is not None, "the turn published no inspector view, so the refresh was never pressed"
    assert refresh.status == 200, f"the snapshot route answered {refresh.status}: {refresh.body}"
    screenshot_of(refresh.body)
    refs = cast("dict[str, dict[str, object]]", refresh.body["refs"])
    assert all(NATIVE_REF.fullmatch(ref_id) for ref_id in refs), sorted(refs)
    assert "Save name" in {info.get("name") for info in refs.values()}, f"the page's button is not in the snapshot: {refs}"


@dataclass(frozen=True)
class LabRun(LiveTurn):
    """A live turn on the lab page, with the page's own record of what it was hit by."""

    saved: list[object]
    removed: list[object]


def _run_lab_task(task_prompt: Callable[[str], str]) -> LabRun:
    """One live turn on a fresh lab page, answered at every approval it stops at."""
    with BrowserRefLab() as lab:
        turn = run_live_turn(task_prompt(lab.url))
        # The page's own record: what the browser really hit, not what the model says it did.
        saved = [event.get("name") for event in lab.events_of("save")]
        removed = [event.get("row") for event in lab.events_of("remove")]
    print(f"E2E_PAGE_RECORD: saved={saved} removed={removed} chat_id={turn.chat_id}", flush=True)
    return LabRun(**vars(turn), saved=saved, removed=removed)


def _assert_final_line(answer: str) -> None:
    """The model's last ``ROWS=`` is its report; the chat text before it may quote the template of the task."""
    listed = re.findall(r"ROWS\s*=\s*([^;\n]+)", answer)
    assert listed, f"the final line has no ROWS=: {answer[-400:]}"
    assert [name.strip(" .\"'`") for name in listed[-1].split(",")] == list(REMAINING_ROWS), answer[-400:]
    assert f"Hello, {VISITOR_NAME}" in answer, answer[-400:]


@pytest.mark.e2e
@pytest.mark.timeout(560)
@requires_live_model
def test_live_model_acts_on_a_page_by_native_refs_through_a_high_risk_approval() -> None:
    run = _run_lab_task(_task_prompt)

    ref = _assert_approval_card_names_native_ref(run.streams[0])
    _assert_refresh_shows_the_page(run)
    print(f"E2E_APPROVAL_REF: ref={ref} streams={len(run.streams)} chat_id={run.chat_id}", flush=True)
    assert run.removed == [TARGET_ROW], f"the approved ref removed {run.removed}, wanted only {TARGET_ROW}"
    # How often the model presses Save is its own choice here; that a batch around an approval never repeats a step is
    # pinned by the batch test below and, without a model, by the harness test test_batch_approval_resume_integration.py.
    assert run.saved and set(run.saved) == {VISITOR_NAME}, f"the name field reached the page as {run.saved}"

    published = [ref_id for refs in published_refs(run.events) for ref_id in refs]
    assert published and all(NATIVE_REF.fullmatch(ref_id) for ref_id in published), set(published)
    assert {"browser_navigate_tool", "browser_interact_tool"} <= set(run.persisted_tools), run.persisted_tools
    _assert_final_line(run.answer)


@pytest.mark.e2e
@pytest.mark.timeout(560)
@requires_live_model
def test_live_model_told_that_a_batch_step_needs_approval_asks_in_its_own_call_and_repeats_nothing() -> None:
    run = _run_lab_task(_batch_task_prompt)

    told = [result for result in run.tool_results.get("browser_interact_tool", []) if BATCH_NOTICE in result]
    print(f"E2E_BATCH_NOTICE: results={len(told)} streams={len(run.streams)} chat_id={run.chat_id}", flush=True)
    assert told, "the model never put the high-risk click behind other steps of one batch call"
    assert len(run.streams) == 2, f"the person was asked {len(run.streams) - 1} times, wanted once"
    ref = _assert_approval_card_names_native_ref(run.streams[0])
    print(f"E2E_APPROVAL_REF: ref={ref} chat_id={run.chat_id}", flush=True)
    assert run.removed == [TARGET_ROW], f"the approved ref removed {run.removed}, wanted only {TARGET_ROW}"
    assert run.saved == [VISITOR_NAME], f"a step before the refused one ran again: the page saw {run.saved}"
    _assert_final_line(run.answer)
