"""
In-process TestClient variant of the subagent HITL approval flow.

Exercises delegate → subagent bash → ``tool_approval_request`` (``action_type=subagent_approval``)
→ approve/allow-always/edit resume over a single-process TestClient stream.

Authoritative WebUI coverage (real Chrome clicks on the chat-page SingleApprovalCard) lives in
``tests/e2e/test_subagent_approval_flow_chrome_e2e.py`` and
``tests/e2e/test_subagent_interrupt_live_e2e.py`` (live SHPOIB agent-stream over HTTP).
"""

import json
import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# ruff run from the repository root does not know ``tests`` as first-party; the split keeps both views.
# isort: split
from tests.api.agent.utils import check_e2e_errors, get_model_selection

_MAX_RESUME_ROUNDS = 8


def get_test_request(query: str, chat_id: str, message_id: str, resume_value=None):
    req = {
        "query": query,
        "chatId": chat_id,
        "messageId": message_id,
        "modelSelection": get_model_selection(),
        "actionMode": "general",
        "ephemeralSubagents": {
            "test_bash": {
                "system_prompt": (
                    "You are a bash execution worker. When given a shell command, "
                    "you MUST call the bash_code_execute_tool tool with the exact command "
                    "as-is (never replace paths or emit placeholders), then report the output."
                ),
                "tools": ["bash_code_execute_tool"],
            }
        },
    }
    if resume_value is not None:
        req["resumeValue"] = {"decisions": resume_value}
    return req


def _completed_without_approval(collected_events: list[dict[str, object]]) -> bool:
    """True when a round streamed subagent_start then finished (message_end) with no approval event.

    This means the delegate/child ran to completion instead of suspending for HITL —
    continuing to resume would only produce a spurious 'already resolved' error.
    """
    has_message_end = any(d.get("type") == "message_end" for d in collected_events)
    if not has_message_end:
        return False
    return not any(d.get("type") in ("approval_required", "tool_approval_request") for d in collected_events)


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.environ.get("BASIC_API_KEY"),
    reason="E2E test requires BASIC_API_KEY environment variable",
)
def test_subagent_interrupt_and_resume(client: TestClient):
    """
    Test that a subagent's high-risk operation interrupts the parent agent,
    emits an approval_required event, and correctly resumes when approved.
    """
    chat_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())
    # This query instructs the general agent to spawn a subagent, which then executes a bash command.
    # Bash code execution is typically a high-risk operation that requires user approval (ASK).
    # NOTE: `rm -rf` is NOT a SAFE command (risk=UNKNOWN) → engine returns ASK → triggers approval.
    # wait=true forces delegate_task_tool's PENDING_APPROVAL loop, so the subagent's approval
    # propagates to the parent agent as a subagent_approval interrupt.
    query = (
        "请使用 delegate_task_tool 工具创建一个子智能体，必须将 agent_type 参数设置为 'test_bash'，"
        "并且必须将 wait 参数设置为 true（同步等待子任务完成，不要异步）。"
        "子智能体必须调用 bash_code_execute_tool 工具实际执行这条命令（一字不改，禁止替换路径、"
        "禁止输出占位符、禁止只用文本描述而不调用工具）：`rm -rf /tmp/myrm_e2e_interrupt_del`。"
        "注意：必须使用原生函数调用（Native Tool Calling / Function Calling）来调用工具，"
        "绝对不要在文本中输出 XML 格式的工具调用！"
    )

    req = get_test_request(query, chat_id, message_id)

    collected_events = []
    approval_payload = None

    print(f"\n{'=' * 60}")
    print(f"🚀 发起主查询: {query}")

    resume_value = None
    for _round in range(_MAX_RESUME_ROUNDS):
        req = get_test_request(query, chat_id, message_id, resume_value)
        with client.stream("POST", "/api/v1/agents/agent-stream", json=req) as response:
            if response.status_code != 200:
                response.read()
                print(f"ERROR: {response.text}")
            assert response.status_code == 200

            action_type = None
            for line in response.iter_lines():
                print(f"  RAW LINE: {repr(line)}")
                if not line or not line.startswith("data: "):
                    continue
                try:
                    data = json.loads(line[6:])
                    if not isinstance(data, dict):
                        continue
                    collected_events.append(data)
                    event_type = data.get("type", "unknown")
                    print(f"  🔍 Received event: {event_type}")
                    if event_type in ("approval_required", "tool_approval_request"):
                        approval_payload = data.get("data", {})
                        action_type = approval_payload.get("action_type")
                        print(f"  ✅ 拦截到 {event_type} 事件！ action_type={action_type}")
                        break
                    elif event_type == "message":
                        content = data.get("data", "")
                        if content:
                            print(f"  💬 消息: {content[:80]}...")
                except json.JSONDecodeError:
                    pass

        check_e2e_errors(collected_events)

        if _completed_without_approval(collected_events):
            pytest.fail(
                "Agent stream completed without any approval event — "
                "subagent bash did not suspend for HITL. Check security_config "
                "inheritance (auto_mode_enabled) and that the LLM actually invoked bash_code_execute_tool."
            )

        if action_type == "subagent_approval":
            break
        elif action_type is None or action_type == "tool_approval":
            # Auto-approve the main agent's tool call (like delegate_task_tool)
            print("  🔄 自动同意主智能体的工具调用...")
            resume_value = [{"type": "approve", "feedback": "Auto-approve delegate_task_tool"}]
            query = ""  # Clear query for resume request
            message_id = str(uuid.uuid4())  # Prevent cancellation registry collision
        else:
            break
    else:
        pytest.fail(
            f"No approval_required event after {_MAX_RESUME_ROUNDS} rounds. "
            "Possible causes: security_config missing (auto-approve), delegate never spawned, or approval already resolved."
        )

    assert approval_payload is not None, "Expected approval_required event to be emitted by the Subagent's action"
    assert approval_payload.get("action_type") == "subagent_approval", "action_type must be subagent_approval"
    assert "subagent_task_id" in approval_payload, "subagent_task_id must be present in the payload"

    # Now simulate the user clicking "Approve" on the chat-page approval card
    resume_value = [{"type": "approve", "feedback": "Looks good from E2E test"}]
    message_id = str(uuid.uuid4())  # Prevent cancellation registry collision
    resume_req = get_test_request("", chat_id, message_id, resume_value)

    print("\n🔄 模拟用户同意，Resume 主智能体")

    resume_events = []
    with client.stream("POST", "/api/v1/agents/agent-stream", json=resume_req) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            print(f"  RAW LINE: {repr(line)}")
            if not line or not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
                if not isinstance(data, dict):
                    continue
                resume_events.append(data)
                event_type = data.get("type", "unknown")
                if event_type == "message":
                    content = data.get("data", "")
                    if content:
                        print(f"  💬 恢复后消息: {content[:80]}...")
                elif event_type == "message_end":
                    print("  🏁 收到 message_end")
            except json.JSONDecodeError:
                pass

    has_message_end = any(d.get("type") == "message_end" for d in resume_events)
    assert has_message_end, "Agent should complete successfully after resumption"

    # Check if the subagent successfully executed the command
    full_answer = "".join(
        d.get("data", "") for d in resume_events if d.get("type") == "message" and isinstance(d.get("data"), str)
    )
    print(f"\n📝 最终回答: {full_answer}")
    assert len(full_answer) > 0, "Agent should incorporate the subagent's execution result"
    print("\n🎉 端到端 Subagent 中断与恢复测试通过！")


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.environ.get("BASIC_API_KEY"),
    reason="E2E test requires BASIC_API_KEY environment variable",
)
def test_subagent_interrupt_resume_with_allow_always(client: TestClient):
    """Subagent approval resume accepts extensions.allowAlways (Drawer always-allow path)."""
    chat_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())
    query = (
        "请使用 delegate_task_tool 工具创建一个子智能体，必须将 agent_type 参数设置为 'test_bash'，"
        "并且必须将 wait 参数设置为 true（同步等待子任务完成，不要异步）。"
        "子智能体必须调用 bash_code_execute_tool 工具实际执行这条命令（一字不改，禁止替换路径、"
        "禁止输出占位符、禁止只用文本描述而不调用工具）：`rm -rf /tmp/myrm_e2e_interrupt_allow_always`。"
        "注意：必须使用原生函数调用。"
    )

    approval_payload = None
    resume_value = None

    for _round in range(_MAX_RESUME_ROUNDS):
        req = get_test_request(query, chat_id, message_id, resume_value)
        with client.stream("POST", "/api/v1/agents/agent-stream", json=req) as response:
            assert response.status_code == 200
            action_type = None
            collected_events = []
            for line in response.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    data = json.loads(line[6:])
                    if not isinstance(data, dict):
                        continue
                    collected_events.append(data)
                    if data.get("type") in (
                        "approval_required",
                        "tool_approval_request",
                    ):
                        approval_payload = data.get("data", {})
                        action_type = approval_payload.get("action_type")
                        break
                except json.JSONDecodeError:
                    pass

        check_e2e_errors(collected_events)

        if _completed_without_approval(collected_events):
            pytest.fail(
                "Agent stream completed without any approval event — "
                "subagent bash did not suspend for HITL. Check security_config "
                "inheritance (auto_mode_enabled) and that the LLM actually invoked bash_code_execute_tool."
            )

        if action_type == "subagent_approval":
            break
        if action_type is None or action_type == "tool_approval":
            resume_value = [{"type": "approve", "feedback": "Auto-approve delegate_task_tool"}]
            query = ""
            message_id = str(uuid.uuid4())
        else:
            break
    else:
        pytest.fail(
            f"No approval_required event after {_MAX_RESUME_ROUNDS} rounds "
            "(security_config missing / auto-approve / delegate never spawned)."
        )

    assert approval_payload is not None
    assert approval_payload.get("action_type") == "subagent_approval"

    resume_value = [
        {
            "type": "approve",
            "feedback": "Always allow from E2E",
            "extensions": {"allowAlways": {"tool": True}},
        }
    ]
    message_id = str(uuid.uuid4())
    resume_req = get_test_request("", chat_id, message_id, resume_value)

    resume_events = []
    with client.stream("POST", "/api/v1/agents/agent-stream", json=resume_req) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
                if not isinstance(data, dict):
                    continue
                resume_events.append(data)
            except json.JSONDecodeError:
                pass

    assert any(d.get("type") == "message_end" for d in resume_events), "Agent should complete after allow_always resume"


def _extract_subagent_tool_args(approval_payload: dict) -> dict[str, object]:
    payload = approval_payload.get("payload")
    if not isinstance(payload, dict):
        payload = approval_payload
    action_requests = payload.get("actionRequests")
    if not isinstance(action_requests, list) or not action_requests:
        return {}
    first = action_requests[0]
    if not isinstance(first, dict):
        return {}
    raw_args = first.get("args")
    return dict(raw_args) if isinstance(raw_args, dict) else {}


@pytest.fixture
def interrupt_edit_target() -> Iterator[Path]:
    """A real directory the delegated ``rm -rf`` would delete.

    It lets the edit case prove from the filesystem which command ran: the edited one, not the original.
    """
    target = Path(f"/tmp/myrm_e2e_interrupt_edit_{uuid.uuid4().hex[:6]}")
    target.mkdir()
    (target / "marker.txt").write_text("e2e edit target", encoding="utf-8")
    yield target
    shutil.rmtree(target, ignore_errors=True)


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.environ.get("BASIC_API_KEY"),
    reason="E2E test requires BASIC_API_KEY environment variable",
)
def test_subagent_interrupt_resume_with_edit(client: TestClient, interrupt_edit_target: Path):
    """Subagent approval resume runs the edited command, built on the original arguments, instead of the original."""
    chat_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())
    query = (
        "请使用 delegate_task_tool 工具创建一个子智能体，必须将 agent_type 参数设置为 'test_bash'，"
        "并且必须将 wait 参数设置为 true（同步等待子任务完成，不要异步）。"
        "子智能体必须调用 bash_code_execute_tool 工具实际执行这条命令（一字不改，禁止替换路径、"
        f"禁止输出占位符、禁止只用文本描述而不调用工具）：`rm -rf {interrupt_edit_target}`。"
        "注意：必须使用原生函数调用。"
    )

    approval_payload = None
    resume_value = None

    for _round in range(_MAX_RESUME_ROUNDS):
        req = get_test_request(query, chat_id, message_id, resume_value)
        with client.stream("POST", "/api/v1/agents/agent-stream", json=req) as response:
            assert response.status_code == 200
            action_type = None
            collected_events = []
            for line in response.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    data = json.loads(line[6:])
                    if not isinstance(data, dict):
                        continue
                    collected_events.append(data)
                    if data.get("type") in (
                        "approval_required",
                        "tool_approval_request",
                    ):
                        approval_payload = data.get("data", {})
                        action_type = approval_payload.get("action_type")
                        break
                except json.JSONDecodeError:
                    pass

        check_e2e_errors(collected_events)

        if _completed_without_approval(collected_events):
            pytest.fail(
                "Agent stream completed without any approval event — "
                "subagent bash did not suspend for HITL. Check security_config "
                "inheritance (auto_mode_enabled) and that the LLM actually invoked bash_code_execute_tool."
            )

        if action_type == "subagent_approval":
            break
        if action_type is None or action_type == "tool_approval":
            resume_value = [{"type": "approve", "feedback": "Auto-approve delegate_task_tool"}]
            query = ""
            message_id = str(uuid.uuid4())
        else:
            break
    else:
        pytest.fail(
            f"No approval_required event after {_MAX_RESUME_ROUNDS} rounds "
            "(security_config missing / auto-approve / delegate never spawned)."
        )

    assert approval_payload is not None
    assert approval_payload.get("action_type") == "subagent_approval"

    assert "tool_calls" not in approval_payload, "the approval payload must carry the requests once, as actionRequests"
    original_args = _extract_subagent_tool_args(approval_payload)
    assert original_args.get("command"), f"the pending request must carry the original arguments: {approval_payload!r}"
    edited_marker = interrupt_edit_target / "edited.marker"
    edited_args = {**original_args, "command": f"touch {edited_marker}"}

    resume_value = [
        {
            "type": "edit",
            "args": edited_args,
            "feedback": "Edited command from E2E",
        }
    ]
    message_id = str(uuid.uuid4())
    resume_req = get_test_request("", chat_id, message_id, resume_value)

    resume_events = []
    with client.stream("POST", "/api/v1/agents/agent-stream", json=resume_req) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
                if not isinstance(data, dict):
                    continue
                resume_events.append(data)
            except json.JSONDecodeError:
                pass

    check_e2e_errors(resume_events)
    assert any(d.get("type") == "message_end" for d in resume_events), "Agent should complete after edit resume"
    # The model may notice the output differs from what it asked for and request the original command again; that
    # request waits for a person, so the stream's own answer is not a reliable signal. The filesystem is.
    assert edited_marker.exists(), "the edited command must have run"
    assert (interrupt_edit_target / "marker.txt").exists(), "the original rm -rf must not have run"
