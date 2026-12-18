"""Helpers of the live API E2E tests that give a live model the browser tools and a local lab page.

[INPUT]
- tests.api.agent.skill_manage_api_helpers (POS: the isolated backend URL, the response envelope, the models a run used)
- tests.api.agent.utils (POS: the approval answer the UI sends, the classification of a stream's errors)
- tests.support.bash_compressor_e2e (POS: the isolated runtime's data directory, a model selection that works)

[OUTPUT]
- run_live_turn: one live turn of a browser-only custom agent, answered at every approval it stops at, whose record is
  settled the way the approval drawer settles it
- LiveTurn: what the turn left behind (stream events, the answer to the inspector's refresh, the tools the server persisted,
  what each tool returned to the model)
- approval_of, published_views, published_refs, screenshot_of: reading the stream's events and the pictures they carry

[POS]
Shared by ``test_browser_native_refs_live_api_e2e.py`` and ``test_browser_consent_live_api_e2e.py``. The page's own record
of what it was hit by stays with each test: it is what the tests trust instead of the model's account.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

import httpx

from tests.api.agent.skill_manage_api_helpers import data, isolated_backend_url, models_used
from tests.api.agent.utils import build_approval_resume_value, check_e2e_errors
from tests.support.bash_compressor_e2e import _backend_runtime_data_dir, resolve_working_base_selection

APPROVAL_EVENT_TYPES = ("approval_required", "tool_approval_request")
MAX_APPROVALS = 3
JPEG_SIGNATURE = b"\xff\xd8\xff"

_SYSTEM_PROMPT = (
    "You operate web pages with the browser tools: navigate, snapshot, interact. Act on an element by the ref the "
    "snapshot shows for it. When the user asks for a final line, reply with exactly that line."
)


@dataclass(frozen=True)
class RestSnapshot:
    """What the WebUI's ``GET /webui/browser/snapshot`` answered when the inspector's refresh was pressed."""

    status: int
    body: dict[str, object]


@dataclass(frozen=True)
class LiveTurn:
    """What one live task left behind: the stream events, the answer to the refresh, the tools the server persisted."""

    chat_id: str
    streams: list[list[dict[str, object]]]
    refresh: RestSnapshot | None
    persisted_tools: list[str]
    tool_results: dict[str, list[str]]

    @property
    def events(self) -> list[dict[str, object]]:
        return [event for stream in self.streams for event in stream]

    @property
    def answer(self) -> str:
        return "".join(str(e["data"]) for e in self.events if e.get("type") == "message" and isinstance(e.get("data"), str))


def create_browser_agent(client: httpx.Client, backend_url: str) -> str:
    """Custom agent with only the browser toolkit mounted; YOLO keeps the approval of ordinary steps out of the turn."""
    created = data(
        client.post(
            f"{backend_url}/api/v1/user-agents",
            json={
                "name": f"Browser Live API E2E {uuid.uuid4().hex[:6]}",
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


def _stream(
    client: httpx.Client, backend_url: str, request: dict[str, object], on_event: Callable[[dict[str, object]], None]
) -> list[dict[str, object]]:
    """Every event the stream delivered, in arrival order, until the server closes it; ``on_event`` sees each on arrival."""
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
                on_event(event)
    return events


def approval_of(events: list[dict[str, object]]) -> dict[str, object] | None:
    return next((event for event in events if event.get("type") in APPROVAL_EVENT_TYPES), None)


def _snapshot_of(client: httpx.Client, backend_url: str, chat_id: str) -> RestSnapshot:
    """The inspector snapshot the WebUI asks for when its refresh is pressed."""
    response = client.get(f"{backend_url}/webui/browser/snapshot", params={"chat_id": chat_id}, timeout=60.0)
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    return RestSnapshot(response.status_code, body if isinstance(body, dict) else {})


def _pending_approval_ids(client: httpx.Client, backend_url: str, chat_id: str) -> list[str]:
    """The records of the approvals the chat's turn is parked at."""
    records = data(client.get(f"{backend_url}/api/v1/approvals", params={"limit": 100}, timeout=30.0)).get("approvals")
    return (
        [str(r["id"]) for r in records if isinstance(r, dict) and r.get("chat_id") == chat_id]
        if isinstance(records, list)
        else []
    )


def _settle_approval_records(client: httpx.Client, backend_url: str, record_ids: list[str]) -> None:
    """Settle the records of the approvals a resume has just answered, as the approval drawer does after it resumed the stream.

    A stream resume answers the parked run only: its record would stay pending, and the WebUI of a runtime that lives on
    would offer it as a card to every test that runs there next.
    """
    for record_id in record_ids:
        client.post(
            f"{backend_url}/api/v1/approvals/{record_id}/resolve", json={"decision": "approve"}, timeout=30.0
        ).raise_for_status()


def _run_task(
    client: httpx.Client, backend_url: str, request: dict[str, object]
) -> tuple[list[list[dict[str, object]]], RestSnapshot | None]:
    """The events of the first turn, then of one resume per approval it stopped at (the UI's approve answer).

    The inspector's refresh is pressed once, as the first inspector view arrives: the route answers only while an agent
    execution is in flight, so a turn parked at an approval has no snapshot to give.
    """
    pressed: list[RestSnapshot] = []

    def press_refresh_on_first_view(event: dict[str, object]) -> None:
        if event.get("type") == "browser_view_update" and not pressed:
            pressed.append(_snapshot_of(client, backend_url, str(request["chatId"])))

    streams = [_stream(client, backend_url, request, press_refresh_on_first_view)]
    for _ in range(MAX_APPROVALS):
        if approval_of(streams[-1]) is None:
            break
        answered = _pending_approval_ids(client, backend_url, str(request["chatId"]))
        resume = {**request, "query": "", "resumeValue": build_approval_resume_value()}
        streams.append(_stream(client, backend_url, resume, press_refresh_on_first_view))
        _settle_approval_records(client, backend_url, answered)
    assert approval_of(streams[-1]) is None, f"the turn still waits for an approval after {MAX_APPROVALS} were answered"
    return streams, pressed[0] if pressed else None


def published_views(events: list[dict[str, object]]) -> list[dict[str, object]]:
    """Every inspector view the stream published (its screenshot and its ``refs``), in order."""
    views: list[dict[str, object]] = []
    for event in events:
        view = event.get("data") if event.get("type") == "browser_view_update" else None
        if isinstance(view, dict) and isinstance(view.get("refs"), dict):
            views.append(view)
    return views


def published_refs(events: list[dict[str, object]]) -> list[dict[str, dict[str, object]]]:
    """The ``refs`` of every inspector view the stream published, in order."""
    return [cast("dict[str, dict[str, object]]", view["refs"]) for view in published_views(events)]


def screenshot_of(view: dict[str, object]) -> bytes:
    """The picture of an inspector view or REST snapshot, which must be a JPEG: what the inspector shows as its frame."""
    picture = view.get("screenshot_base64")
    assert view.get("mime_type") == "image/jpeg" and isinstance(picture, str) and picture, f"no picture: {sorted(view)}"
    # Strict: a string the server cut a span out of must fail here, not decode into a broken picture.
    image = base64.b64decode(picture, validate=True)
    assert image.startswith(JPEG_SIGNATURE), "the picture is not a JPEG"
    return image


def _persisted_tool_names(client: httpx.Client, backend_url: str, chat_id: str) -> list[str]:
    """The tool steps the server persisted for the chat, as the chat view loads them."""
    messages = data(client.get(f"{backend_url}/api/v1/chats/{chat_id}/messages", timeout=30.0)).get("messages")
    names: list[str] = []
    for message in messages if isinstance(messages, list) else []:
        metadata = message.get("metadata") if isinstance(message, dict) else None
        steps = metadata.get("progressSteps") if isinstance(metadata, dict) else None
        names.extend(str(step["tool_name"]) for step in steps or [] if isinstance(step, dict) and step.get("tool_name"))
    return names


def _tool_results(backend_url: str, chat_id: str) -> dict[str, list[str]]:
    """What each tool returned to the model, per tool in call order, as the server's event log of the chat recorded it.

    The stream carries the tool calls but not their results, and the results are where the model is told what happened.
    """
    data_dir = _backend_runtime_data_dir(backend_url)
    assert data_dir is not None, f"{backend_url} is not an isolated runtime"
    results: dict[str, list[str]] = {}
    for line in (data_dir / "event_logs" / f"{chat_id}.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        detail = event.get("data")
        if event.get("type") == "tool_end" and isinstance(detail, dict) and detail.get("tool_name"):
            results.setdefault(str(detail["tool_name"]), []).append(str(detail.get("result")))
    return results


def run_live_turn(prompt: str) -> LiveTurn:
    """One live turn of a browser-only custom agent, answered at every approval it stops at."""
    backend_url = isolated_backend_url()
    chat_id = f"livebrowser{uuid.uuid4().hex[:10]}"
    request: dict[str, object] = {
        "messageId": f"live-browser-{uuid.uuid4().hex[:10]}",
        "chatId": chat_id,
        "query": prompt,
        "modelSelection": resolve_working_base_selection(backend_url=backend_url),
        "actionMode": "agent",
        "memoryRequireConfirmation": False,
        "enableMemoryAutoExtraction": False,
    }
    with httpx.Client() as client:
        request["agentId"] = create_browser_agent(client, backend_url)
        streams, refresh = _run_task(client, backend_url, request)
        turn = LiveTurn(
            chat_id=chat_id,
            streams=streams,
            refresh=refresh,
            persisted_tools=_persisted_tool_names(client, backend_url, chat_id),
            tool_results=_tool_results(backend_url, chat_id),
        )
    check_e2e_errors([event for event in turn.events if event.get("type") != "browser_view_update"])
    print(f"E2E_MODEL_USED: {', '.join(models_used(turn.events)) or 'unreported'} chat_id={chat_id}", flush=True)
    print(f"E2E_PERSISTED_TOOLS: {turn.persisted_tools}", flush=True)
    return turn
