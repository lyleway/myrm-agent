"""Live-stack API E2E: a live model drives a real page through the browser tools by native element refs.

Task flow: a custom agent with the browser toolkit mounted is asked to fill a form on a local lab page and to remove one
of three rows whose buttons are all named "Remove". The model snapshots the page, takes the native refs (``e12``,
``f2e5``) out of the snapshot and acts by them, so the page's own record of the clicks says whether a ref reached the
element the model meant. Removing a row is a high-risk DOM action: the turn stops at an approval whose card names the ref
with its role and name, the test approves it the way the UI does, and the model finishes the task. The inspector refs the
stream publishes must be the same native refs the model acted on.

Run::

    ./myrm-dev test -m e2e myrm-agent/myrm-agent-server/tests/api/agent/test_browser_native_refs_live_api_e2e.py
"""

from __future__ import annotations

import json
import re
import time
import uuid

import httpx
import pytest

from tests.api.agent.skill_manage_api_helpers import data, isolated_backend_url, requires_live_model
from tests.api.agent.utils import build_approval_resume_value, check_e2e_errors
from tests.support.bash_compressor_e2e import resolve_working_base_selection
from tests.support.browser_ref_lab import ROW_NAMES, BrowserRefLab

NATIVE_REF = re.compile(r"(?:f\d+)?e\d+")
APPROVAL_EVENT_TYPES = ("approval_required", "tool_approval_request")
MAX_APPROVALS = 3
TARGET_ROW = "Beta"
REMAINING_ROWS = tuple(name for name in ROW_NAMES if name != TARGET_ROW)
VISITOR_NAME = "Ada"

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


def _published_refs(events: list[dict[str, object]]) -> list[dict[str, dict[str, object]]]:
    """The ``refs`` of every inspector view the stream published, in order."""
    published: list[dict[str, dict[str, object]]] = []
    for event in events:
        view = event.get("data") if event.get("type") == "browser_view_update" else None
        refs = view.get("refs") if isinstance(view, dict) else None
        if isinstance(refs, dict):
            published.append(refs)
    return published


def _persisted_tool_names(client: httpx.Client, backend_url: str, chat_id: str) -> list[str]:
    """The tool steps the server persisted for the chat, as the chat view loads them."""
    messages = data(client.get(f"{backend_url}/api/v1/chats/{chat_id}/messages", timeout=30.0)).get("messages")
    names: list[str] = []
    for message in messages if isinstance(messages, list) else []:
        metadata = message.get("metadata") if isinstance(message, dict) else None
        steps = metadata.get("progressSteps") if isinstance(metadata, dict) else None
        names.extend(str(step["tool_name"]) for step in steps or [] if isinstance(step, dict) and step.get("tool_name"))
    return names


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
    published_before = _published_refs(stopped[: stopped.index(approval)])
    assert published_before, "the inspector view was never published before the approval"
    assert published_before[-1].get(ref, {}).get("name") == "Remove", f"ref {ref} is not in the last published view"
    return ref


@pytest.mark.e2e
@pytest.mark.timeout(560)
@requires_live_model
def test_live_model_acts_on_a_page_by_native_refs_through_a_high_risk_approval() -> None:
    backend_url = isolated_backend_url()
    with BrowserRefLab() as lab, httpx.Client() as client:
        agent_id = _create_browser_agent(client, backend_url)
        chat_id = f"liverefs{uuid.uuid4().hex[:10]}"
        request: dict[str, object] = {
            "messageId": f"live-refs-{uuid.uuid4().hex[:10]}",
            "chatId": chat_id,
            "query": _task_prompt(lab.url),
            "modelSelection": resolve_working_base_selection(backend_url=backend_url),
            "actionMode": "agent",
            "agentId": agent_id,
            "memoryRequireConfirmation": False,
            "enableMemoryAutoExtraction": False,
        }
        streams = _run_task(client, backend_url, request)
        events = [event for stream in streams for event in stream]
        check_e2e_errors([event for event in events if event.get("type") != "browser_view_update"])

        ref = _assert_approval_card_names_native_ref(streams[0])
        print(f"E2E_APPROVAL_REF: ref={ref} streams={len(streams)} chat_id={chat_id}", flush=True)

        # The page's own record: what the browser really hit, not what the model says it did.
        removed = [event.get("row") for event in lab.events_of("remove")]
        saved = [event.get("name") for event in lab.events_of("save")]
        print(f"E2E_PAGE_RECORD: saved={saved} removed={removed}", flush=True)
        assert removed == [TARGET_ROW], f"the approved ref removed {removed}, wanted only {TARGET_ROW}"
        # How often the model presses Save is its own choice; that a batch around an approval never repeats a step is
        # pinned without a model by the harness test test_batch_approval_resume_integration.py.
        assert saved and set(saved) == {VISITOR_NAME}, f"the name field reached the page as {saved}"

        published = [ref_id for refs in _published_refs(events) for ref_id in refs]
        assert published and all(NATIVE_REF.fullmatch(ref_id) for ref_id in published), set(published)
        persisted = _persisted_tool_names(client, backend_url, chat_id)
        print(f"E2E_PERSISTED_TOOLS: {persisted}", flush=True)
        assert {"browser_navigate_tool", "browser_interact_tool"} <= set(persisted), persisted

        answer = "".join(str(e["data"]) for e in events if e.get("type") == "message" and isinstance(e.get("data"), str))
        listed = re.search(r"ROWS\s*=\s*([^;\n]+)", answer)
        assert listed, f"the final line has no ROWS=: {answer[-400:]}"
        assert [name.strip(" .\"'`") for name in listed.group(1).split(",")] == list(REMAINING_ROWS), answer[-400:]
        assert f"Hello, {VISITOR_NAME}" in answer, answer[-400:]
