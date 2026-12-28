"""Chrome E2E LIVE_AGENT: agent-stream spawns a background shell (API-only).

Panel running-row UX is covered by ``test_background_tasks_panel_chrome_e2e.py`` (seed + cancel).
Teardown cancels the spawned shell via ``POST /background-tasks/{task_id}/cancel`` (best-effort).

Formal run (``-m chrome_e2e``; WebUI ``defaultModelConfig``; no ``modelSelection`` in request)::

    MYRM_E2E_LANE=LIVE_AGENT ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_background_shell_live_agent_chrome_e2e.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import uuid
from pathlib import Path

import httpx
import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import (  # noqa: E402
    ensure_e2e_hitl_mode,  # noqa: E402
    get_e2e_api_url,
    wait_e2e_provider_ready,
)

from tests.support.chrome_mcp_e2e import guarded_httpx_request, http_json

_STREAM_TRANSPORT_ERRORS = (
    httpx.RemoteProtocolError,
    httpx.ConnectError,
    httpx.ReadError,
)
_BASH_TOOL_NAME = "bash_code_execute_tool"
_MAX_BASH_STREAM_ATTEMPTS = 5
_POST_STREAM_RUNNING_PROBE_SEC = 20.0
_MAX_CHAT_SPAWN_ATTEMPTS = 3
_RETRYABLE_SPAWN_ERRORS = (
    AssertionError,
    urllib.error.URLError,
    OSError,
    *_STREAM_TRANSPORT_ERRORS,
)

# Natural-language user turn (no E2E_* / MUST injection — mimo rejects those in user text).
_BG_SPAWN_PROMPT = (
    "Please run this command in the background using bash_code_execute_tool exactly once:\n"
    "- command: sleep 120\n"
    "- run_in_background: true\n"
    "- reason: live agent background shell e2e\n"
    "Then reply with ONLY the numeric pid from tool metadata."
)


def _create_background_agent(client: httpx.Client, api_base: str) -> str:
    payload = {
        "name": f"BG Shell Live {uuid.uuid4().hex[:6]}",
        "description": "Live background shell Chrome E2E",
        "system_prompt": (
            "You help users run shell commands via bash_code_execute_tool when asked. "
            "When the user requests a background shell command, call bash_code_execute_tool "
            "exactly once with run_in_background=true before replying."
        ),
        "skill_ids": [],
        "mcp_ids": [],
        "enabled_builtin_tools": ["code_execute"],
        "security_overrides": {
            "yoloModeEnabled": True,
            "yolo_mode_enabled_at": time.time(),
        },
    }
    resp = guarded_httpx_request(client, "POST", f"{api_base}/api/v1/user-agents", json=payload, timeout=60.0)
    resp.raise_for_status()
    body = resp.json()
    agent_id = body.get("data", {}).get("id") or body.get("id")
    assert isinstance(agent_id, str) and agent_id
    probe_resp = client.get(
        f"{api_base}/api/v1/security/allowlist/test/hitl-probe",
        params={"agent_id": agent_id},
        timeout=30.0,
    )
    probe_resp.raise_for_status()
    probe = probe_resp.json()
    if probe.get("yolo") is not True:
        raise AssertionError(f"hitl-probe expected yolo=true after agent create: {probe}")
    if probe.get("yolo_active") is not True:
        raise AssertionError(f"hitl-probe expected yolo_active=true after agent create: {probe}")
    return agent_id


def _tool_name_from_event(event: dict[str, object]) -> str | None:
    for key in ("tool_name", "name", "tool"):
        val = event.get(key)
        if isinstance(val, str) and val:
            return val
    data = event.get("data")
    if isinstance(data, dict):
        for key in ("tool_name", "name", "tool"):
            val = data.get(key)
            if isinstance(val, str) and val:
                return val
    return None


def _tool_names_from_event(event: dict[str, object]) -> list[str]:
    names: list[str] = []
    single = _tool_name_from_event(event)
    if single:
        names.append(single)
    data = event.get("data")
    if isinstance(data, dict):
        action_requests = data.get("actionRequests")
        if isinstance(action_requests, list):
            for req in action_requests:
                if not isinstance(req, dict):
                    continue
                action = req.get("action")
                if isinstance(action, str) and action:
                    names.append(action)
        action_type = data.get("action_type")
        if isinstance(action_type, str) and action_type:
            names.append(action_type)
    return names


def _bash_tool_invoked(tool_names: list[str]) -> bool:
    for name in tool_names:
        normalized = name.strip().lower()
        if normalized in {_BASH_TOOL_NAME, "bash", "execute_code"}:
            return True
        if "bash" in normalized and "tool" in normalized:
            return True
    return False


def _assistant_text_from_event(event: dict[str, object]) -> str:
    event_type = event.get("type")
    if event_type not in ("message", "reasoning"):
        return ""
    data = event.get("data")
    if isinstance(data, str) and data.strip():
        return data.strip()
    return ""


def _shell_task_id_from_row(row: dict[str, object]) -> str | None:
    task_id = row.get("task_id")
    if isinstance(task_id, str) and task_id.startswith("shell:"):
        return task_id
    job_id = row.get("job_id")
    if isinstance(job_id, str) and job_id:
        return f"shell:{job_id}"
    return None


def _cancel_background_task_best_effort(api_base: str, task_id: str) -> None:
    """Teardown helper: cancel a spawned shell without masking test failures."""
    try:
        http_json(
            "POST",
            f"{api_base}/api/v1/background-tasks/{task_id}/cancel",
            expected_statuses=frozenset({200, 201, 400}),
        )
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError):
        pass


def _cancel_running_shells_for_chat_best_effort(api_base: str, chat_id: str) -> None:
    """Cancel running shell tasks for one chat (failed-attempt cleanup before retry)."""
    try:
        payload = http_json("GET", f"{api_base}/api/v1/background-tasks")
        if not isinstance(payload, dict):
            return
        for row in payload.get("tasks", []):
            if not isinstance(row, dict):
                continue
            if row.get("kind") != "shell":
                continue
            if row.get("status") != "running":
                continue
            if row.get("chat_id") != chat_id:
                continue
            task_id = _shell_task_id_from_row(row)
            if task_id is not None:
                _cancel_background_task_best_effort(api_base, task_id)
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError):
        pass


def _stream_background_spawn(client: httpx.Client, api_base: str, agent_id: str, chat_id: str) -> None:
    request_data: dict[str, object] = {
        "messageId": f"bg-shell-{uuid.uuid4().hex[:10]}",
        "chatId": chat_id,
        "query": _BG_SPAWN_PROMPT,
        "actionMode": "agent",
        "agentId": agent_id,
        "agentConfig": {"enabledBuiltinTools": ["code_execute"]},
        "memoryRequireConfirmation": False,
        "enableMemoryAutoExtraction": False,
    }

    def _consume_stream(
        payload: dict[str, object],
    ) -> tuple[dict[str, object] | None, list[str], list[str], str]:
        resume_payload: dict[str, object] | None = None
        tool_names: list[str] = []
        errors: list[str] = []
        assistant_parts: list[str] = []
        with client.stream(
            "POST",
            f"{api_base}/api/v1/agents/agent-stream",
            json=payload,
            timeout=600.0,
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line == "data: [DONE]":
                    break
                if not line or not line.startswith("data: "):
                    continue
                try:
                    event = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                event_type = event.get("type")
                if event_type in (
                    "tool_start",
                    "tool_end",
                    "tool_result",
                    "tool_complete",
                    "tool_failure",
                    "tasks_steps",
                    "interrupt",
                    "tool_approval",
                    "tool_approval_request",
                    "approval",
                    "approval_required",
                ):
                    for name in _tool_names_from_event(event):
                        if name not in tool_names:
                            tool_names.append(name)
                    if event_type == "tasks_steps" and event.get("status") == "error":
                        err = event.get("error")
                        if err:
                            errors.append(str(err))
                snippet = _assistant_text_from_event(event)
                if snippet:
                    assistant_parts.append(snippet)
                if event_type == "error":
                    err = event.get("error") or event.get("data")
                    if err:
                        errors.append(str(err))
                if event_type in (
                    "interrupt",
                    "tool_approval",
                    "tool_approval_request",
                    "approval",
                    "approval_required",
                ):
                    data = event.get("data")
                    if isinstance(data, dict):
                        resume_payload = data
        assistant_text = "".join(assistant_parts)[-500:]
        return resume_payload, tool_names, errors, assistant_text

    def _run_stream_once(payload: dict[str, object]) -> None:
        resume_payload, tool_names, errors, assistant_text = _consume_stream(payload)
        if resume_payload is not None:
            raise AssertionError(
                "agent yoloModeEnabled=True but agent-stream emitted HITL interrupt; "
                f"payload_keys={sorted(resume_payload.keys())}; "
                "expected YOLO auto-approve (batch_processor.py YOLO path)",
            )

        if not _bash_tool_invoked(tool_names):
            detail = errors[0][:300] if errors else "no tool events in agent-stream"
            if assistant_text.strip():
                detail = f"{detail}; assistant={assistant_text.strip()!r}"
            raise AssertionError(
                f"agent-stream did not invoke {_BASH_TOOL_NAME}; tools={tool_names or ['<none>']}; detail={detail}",
            )

    last_bash_error: AssertionError | None = None
    for stream_attempt in range(_MAX_BASH_STREAM_ATTEMPTS):
        stream_payload = dict(request_data)
        if stream_attempt > 0:
            stream_payload["messageId"] = f"bg-shell-retry-{uuid.uuid4().hex[:10]}"
        try:
            _run_stream_once(stream_payload)
            return
        except AssertionError as exc:
            last_bash_error = exc
            if stream_attempt >= _MAX_BASH_STREAM_ATTEMPTS - 1:
                break
            continue
        except _STREAM_TRANSPORT_ERRORS:
            if stream_attempt >= _MAX_BASH_STREAM_ATTEMPTS - 1:
                raise
            try:
                _wait_for_running_shell(api_base, chat_id, timeout_sec=10.0)
                return
            except AssertionError:
                continue

    try:
        _wait_for_running_shell(api_base, chat_id, timeout_sec=_POST_STREAM_RUNNING_PROBE_SEC)
        return
    except AssertionError as exc:
        if last_bash_error is not None:
            raise last_bash_error from exc
        raise AssertionError(
            f"agent-stream finished without {_BASH_TOOL_NAME} and no running shell for chat_id={chat_id}",
        ) from exc


def _wait_for_running_shell(api_base: str, chat_id: str, timeout_sec: float = 180.0) -> str:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        payload = http_json("GET", f"{api_base}/api/v1/background-tasks")
        assert isinstance(payload, dict)
        for row in payload.get("tasks", []):
            if not isinstance(row, dict):
                continue
            if row.get("kind") != "shell":
                continue
            if row.get("status") != "running":
                continue
            if row.get("chat_id") != chat_id:
                continue
            task_id = _shell_task_id_from_row(row)
            if task_id is not None:
                return task_id
        time.sleep(1.0)
    raise AssertionError(f"No running shell task for chat_id={chat_id} within {timeout_sec}s")


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.timeout(600)
def test_live_agent_background_shell_spawn_via_agent_stream() -> None:
    if not wait_e2e_provider_ready():
        pytest.fail("Provider config not ready — configure default model in WebUI E2E profile")

    api_base = get_e2e_api_url()
    last_error = ""
    task_id: str | None = None

    try:
        for attempt in range(_MAX_CHAT_SPAWN_ATTEMPTS):
            chat_id = f"e2e-bgshell-{uuid.uuid4().hex[:10]}"
            try:
                with httpx.Client() as client:
                    chat_resp = guarded_httpx_request(
                        client,
                        "POST",
                        f"{api_base}/api/v1/chats/",
                        json={"chat_id": chat_id},
                        timeout=30.0,
                    )
                    chat_resp.raise_for_status()
                    agent_id = _create_background_agent(client, api_base)
                    ensure_e2e_hitl_mode(api_url=api_base)
                    reset_resp = guarded_httpx_request(
                        client,
                        "POST",
                        f"{api_base}/api/v1/security/allowlist/test/reset-hitl-runtime",
                        timeout=30.0,
                    )
                    reset_resp.raise_for_status()
                    _stream_background_spawn(client, api_base, agent_id, chat_id)
                task_id = _wait_for_running_shell(api_base, chat_id, timeout_sec=240.0)
                break
            except _RETRYABLE_SPAWN_ERRORS as exc:
                last_error = str(exc)
                _cancel_running_shells_for_chat_best_effort(api_base, chat_id)
                if attempt >= _MAX_CHAT_SPAWN_ATTEMPTS - 1:
                    raise AssertionError(last_error) from exc
                time.sleep(2.0)
        else:
            raise AssertionError(last_error or "background shell spawn failed")

        row = http_json("GET", f"{api_base}/api/v1/background-tasks/{task_id}")
        assert isinstance(row, dict)
        assert row.get("status") == "running"
        assert row.get("chat_id") == chat_id
    finally:
        if task_id is not None:
            _cancel_background_task_best_effort(api_base, task_id)
