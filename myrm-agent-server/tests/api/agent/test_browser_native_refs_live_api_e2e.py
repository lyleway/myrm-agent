"""Live-stack API E2E: a live model drives a real page through the browser tools by native element refs.

Task flow: a custom agent with the browser toolkit mounted is asked to fill a form on a local lab page and to remove one
of three rows whose buttons are all named "Remove". The model snapshots the page, takes the native refs (``e12``,
``f2e5``) out of the snapshot and acts by them, so the page's own record of the clicks says whether a ref reached the
element the model meant. Removing a row is a high-risk DOM action: the turn stops at an approval whose card names the ref
with its role and name, the test approves it the way the UI does, and the model finishes the task. The inspector refs the
stream publishes must be the same native refs the model acted on.

A second task asks for the same three actions in one batch call, so the high-risk click follows two other steps: the
batch must not ask for it (resuming an approval runs the call again from its first step), the model must be told so
and ask in a call of its own, and every step must reach the page once.

Run::

    ./myrm-dev test -m e2e myrm-agent/myrm-agent-server/tests/api/agent/test_browser_native_refs_live_api_e2e.py
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

import httpx
import pytest

from tests.api.agent.skill_manage_api_helpers import data, isolated_backend_url, models_used, requires_live_model
from tests.api.agent.utils import build_approval_resume_value, check_e2e_errors
from tests.support.bash_compressor_e2e import _backend_runtime_data_dir, resolve_working_base_selection
from tests.support.browser_ref_lab import ROW_NAMES, BrowserRefLab

NATIVE_REF = re.compile(r"(?:f\d+)?e\d+")
APPROVAL_EVENT_TYPES = ("approval_required", "tool_approval_request")
MAX_APPROVALS = 3
TARGET_ROW = "Beta"
REMAINING_ROWS = tuple(name for name in ROW_NAMES if name != TARGET_ROW)
VISITOR_NAME = "Ada"
BATCH_NOTICE = "[APPROVAL_NEEDED]"

_SYSTEM_PROMPT = (
    "You operate web pages with the browser tools: navigate, snapshot, interact. Act on an element by the ref the "
    "snapshot shows for it. When the user asks for a final line, reply with exactly that line."
)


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


def _create_browser_agent(client: httpx.Client, backend_url: str) -> str:
    """Custom agent with only the browser toolkit mounted; YOLO keeps the approval of ordinary steps out of the turn."""
    created = data(
        client.post(
            f"{backend_url}/api/v1/user-agents",
            json={
                "name": f"Native Refs API E2E {uuid.uuid4().hex[:6]}",
                "description": "Live API E2E agent that drives a lab page through the browser tools",
                "system_prompt": _SYSTEM_PROMPT,
                "skill_ids": [],
                "mcp_ids": [],
                "enabled_builtin_tools": ["browser"],
                "security_overrides": {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()},
            },
            timeout=60.0,
        )
    )
    agent_id = created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def _stream(client: httpx.Client, backend_url: str, request: dict[str, object]) -> list[dict[str, object]]:
    """Every event the stream delivered, in arrival order, until the server closes it."""
    events: list[dict[str, object]] = []
    with client.stream("POST", f"{backend_url}/api/v1/agents/agent-stream", json=request, timeout=580.0) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            try:
                event = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict):
                events.append(event)
    return events


def _approval_of(events: list[dict[str, object]]) -> dict[str, object] | None:
    return next((event for event in events if event.get("type") in APPROVAL_EVENT_TYPES), None)


def _run_task(client: httpx.Client, backend_url: str, request: dict[str, object]) -> list[list[dict[str, object]]]:
    """The events of the first turn, then of one resume per approval the turn stopped at (the UI's approve answer)."""
    streams = [_stream(client, backend_url, request)]
    for _ in range(MAX_APPROVALS):
        if _approval_of(streams[-1]) is None:
            break
        streams.append(_stream(client, backend_url, {**request, "query": "", "resumeValue": build_approval_resume_value()}))
    assert _approval_of(streams[-1]) is None, f"the turn still waits for an approval after {MAX_APPROVALS} were answered"
    return streams


def _published_views(events: list[dict[str, object]]) -> list[dict[str, object]]:
    """Every inspector view the stream published (its screenshot and its ``refs``), in order."""
    views: list[dict[str, object]] = []
    for event in events:
        view = event.get("data") if event.get("type") == "browser_view_update" else None
        if isinstance(view, dict) and isinstance(view.get("refs"), dict):
            views.append(view)
    return views


def _published_refs(events: list[dict[str, object]]) -> list[dict[str, dict[str, object]]]:
    """The ``refs`` of every inspector view the stream published, in order."""
    return [cast("dict[str, dict[str, object]]", view["refs"]) for view in _published_views(events)]


def _persisted_tool_names(client: httpx.Client, backend_url: str, chat_id: str) -> list[str]:
    """The tool steps the server persisted for the chat, as the chat view loads them."""
    messages = data(client.get(f"{backend_url}/api/v1/chats/{chat_id}/messages", timeout=30.0)).get("messages")
    names: list[str] = []
    for message in messages if isinstance(messages, list) else []:
        metadata = message.get("metadata") if isinstance(message, dict) else None
        steps = metadata.get("progressSteps") if isinstance(metadata, dict) else None
        names.extend(str(step["tool_name"]) for step in steps or [] if isinstance(step, dict) and step.get("tool_name"))
    return names


def _interact_results(backend_url: str, chat_id: str) -> list[str]:
    """What the interact tool returned to the model, in call order, as the server's event log of the chat recorded it.

    The stream carries the tool calls but not their results, and the results are where the model is told a step was not run.
    """
    data_dir = _backend_runtime_data_dir(backend_url)
    assert data_dir is not None, f"{backend_url} is not an isolated runtime"
    results: list[str] = []
    for line in (data_dir / "event_logs" / f"{chat_id}.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        detail = event.get("data")
        if event.get("type") == "tool_end" and isinstance(detail, dict) and detail.get("tool_name") == "browser_interact_tool":
            results.append(str(detail.get("result")))
    return results


def _assert_approval_card_names_native_ref(stopped: list[dict[str, object]]) -> str:
    """The stopped turn's approval card names a native ref that the inspector published with the same role and name."""
    approval = _approval_of(stopped)
    assert approval is not None, f"the model never reached the high-risk click; events: {[e.get('type') for e in stopped]}"
    card = approval["data"]
    assert isinstance(card, dict), approval
    assert card.get("action_type") == "high_risk_dom_action", card
    tool_input = card.get("tool_input")
    ref = tool_input.get("ref") if isinstance(tool_input, dict) else None
    assert isinstance(ref, str) and NATIVE_REF.fullmatch(ref), f"the approval card carries no native ref: {card}"
    assert card.get("element") == {"role": "button", "name": "Remove", "ref": ref}, card
    published_before = _published_views(stopped[: stopped.index(approval)])
    assert published_before, "the inspector view was never published before the approval"
    last_view = published_before[-1]
    last_refs = cast("dict[str, dict[str, object]]", last_view["refs"])
    assert last_refs.get(ref, {}).get("name") == "Remove", f"ref {ref} is not in the last published view"
    # The view carries the JPEG the time-bounded screenshot exit took of the page; without it the inspector shows no frame.
    assert last_view.get("mime_type") == "image/jpeg" and last_view.get("screenshot_base64"), (
        f"the last published view carries no screenshot: {sorted(last_view)}"
    )
    return ref


@dataclass(frozen=True)
class LabRun:
    """What one live task left behind: the stream events, the page's own record and the tools the server persisted."""

    chat_id: str
    streams: list[list[dict[str, object]]]
    saved: list[object]
    removed: list[object]
    persisted_tools: list[str]
    interact_results: list[str]

    @property
    def events(self) -> list[dict[str, object]]:
        return [event for stream in self.streams for event in stream]

    @property
    def answer(self) -> str:
        return "".join(str(e["data"]) for e in self.events if e.get("type") == "message" and isinstance(e.get("data"), str))


def _run_lab_task(task_prompt: Callable[[str], str]) -> LabRun:
    """One live turn on a fresh lab page, answered at every approval it stops at."""
    backend_url = isolated_backend_url()
    with BrowserRefLab() as lab, httpx.Client() as client:
        agent_id = _create_browser_agent(client, backend_url)
        chat_id = f"liverefs{uuid.uuid4().hex[:10]}"
        request: dict[str, object] = {
            "messageId": f"live-refs-{uuid.uuid4().hex[:10]}",
            "chatId": chat_id,
            "query": task_prompt(lab.url),
            "modelSelection": resolve_working_base_selection(backend_url=backend_url),
            "actionMode": "agent",
            "agentId": agent_id,
            "memoryRequireConfirmation": False,
            "enableMemoryAutoExtraction": False,
        }
        streams = _run_task(client, backend_url, request)
        # The page's own record: what the browser really hit, not what the model says it did.
        run = LabRun(
            chat_id=chat_id,
            streams=streams,
            saved=[event.get("name") for event in lab.events_of("save")],
            removed=[event.get("row") for event in lab.events_of("remove")],
            persisted_tools=_persisted_tool_names(client, backend_url, chat_id),
            interact_results=_interact_results(backend_url, chat_id),
        )
    check_e2e_errors([event for event in run.events if event.get("type") != "browser_view_update"])
    print(f"E2E_MODEL_USED: {', '.join(models_used(run.events)) or 'unreported'} chat_id={chat_id}", flush=True)
    print(f"E2E_PAGE_RECORD: saved={run.saved} removed={run.removed} chat_id={chat_id}", flush=True)
    print(f"E2E_PERSISTED_TOOLS: {run.persisted_tools}", flush=True)
    return run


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
    print(f"E2E_APPROVAL_REF: ref={ref} streams={len(run.streams)} chat_id={run.chat_id}", flush=True)
    assert run.removed == [TARGET_ROW], f"the approved ref removed {run.removed}, wanted only {TARGET_ROW}"
    # How often the model presses Save is its own choice here; that a batch around an approval never repeats a step is
    # pinned by the batch test below and, without a model, by the harness test test_batch_approval_resume_integration.py.
    assert run.saved and set(run.saved) == {VISITOR_NAME}, f"the name field reached the page as {run.saved}"

    published = [ref_id for refs in _published_refs(run.events) for ref_id in refs]
    assert published and all(NATIVE_REF.fullmatch(ref_id) for ref_id in published), set(published)
    assert {"browser_navigate_tool", "browser_interact_tool"} <= set(run.persisted_tools), run.persisted_tools
    _assert_final_line(run.answer)


@pytest.mark.e2e
@pytest.mark.timeout(560)
@requires_live_model
def test_live_model_told_that_a_batch_step_needs_approval_asks_in_its_own_call_and_repeats_nothing() -> None:
    run = _run_lab_task(_batch_task_prompt)

    told = [result for result in run.interact_results if BATCH_NOTICE in result]
    print(f"E2E_BATCH_NOTICE: results={len(told)} streams={len(run.streams)} chat_id={run.chat_id}", flush=True)
    assert told, "the model never put the high-risk click behind other steps of one batch call"
    assert len(run.streams) == 2, f"the person was asked {len(run.streams) - 1} times, wanted once"
    ref = _assert_approval_card_names_native_ref(run.streams[0])
    print(f"E2E_APPROVAL_REF: ref={ref} chat_id={run.chat_id}", flush=True)
    assert run.removed == [TARGET_ROW], f"the approved ref removed {run.removed}, wanted only {TARGET_ROW}"
    assert run.saved == [VISITOR_NAME], f"a step before the refused one ran again: the page saw {run.saved}"
    _assert_final_line(run.answer)
