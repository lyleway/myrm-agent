"""Unit tests for Untrusted Ingress Fence and TaintTracker ingress taint integration."""

from __future__ import annotations

import asyncio

import pytest

from myrm_agent_harness.agent.security.guards.taint_tracker import reset_taint_session
from myrm_agent_harness.agent.security.guards.taint_tracker import (
    TaintLabel,
    get_taint_tracker,
    reset_taint_session,
)
from myrm_agent_harness.agent.security.guards.untrusted_ingress_fence import (
    DISALLOWED_UNTRUSTED_TOOLS,
    is_tool_allowed_under_untrusted_ingress,
    is_untrusted_ingress_active,
    reset_untrusted_ingress,
    set_untrusted_ingress,
    untrusted_ingress_scope,
)


@pytest.fixture(autouse=True)
def clean_context():
    reset_untrusted_ingress()
    reset_taint_session()
    yield
    reset_untrusted_ingress()
    reset_taint_session()


def test_untrusted_ingress_context_switch():
    assert not is_untrusted_ingress_active()
    set_untrusted_ingress(True)
    assert is_untrusted_ingress_active()
    reset_untrusted_ingress()
    assert not is_untrusted_ingress_active()


def test_untrusted_ingress_scope_restores_the_prior_state_on_exit():
    with untrusted_ingress_scope():
        assert is_untrusted_ingress_active()
    assert not is_untrusted_ingress_active()


def test_untrusted_ingress_scope_restores_the_prior_state_when_the_block_raises():
    with pytest.raises(RuntimeError), untrusted_ingress_scope():
        raise RuntimeError("boom")
    assert not is_untrusted_ingress_active()


def test_untrusted_ingress_scope_inside_a_flagged_turn_leaves_the_flag_set():
    set_untrusted_ingress(True)
    with untrusted_ingress_scope():
        assert is_untrusted_ingress_active()
    assert is_untrusted_ingress_active()


@pytest.mark.asyncio
async def test_untrusted_ingress_scope_fences_tasks_spawned_inside_but_not_the_spawner():
    """A router loop dispatches from a long-lived context: only work spawned inside the scope is fenced."""
    seen: dict[str, bool] = {}

    async def probe(name: str) -> None:
        await asyncio.sleep(0)  # run after the spawner left the scope
        seen[name] = is_untrusted_ingress_active()

    with untrusted_ingress_scope():
        inside = asyncio.create_task(probe("inside"))
    outside = asyncio.create_task(probe("outside"))
    await asyncio.gather(inside, outside)

    assert seen == {"inside": True, "outside": False}
    assert not is_untrusted_ingress_active()


def test_is_tool_allowed_under_untrusted_ingress():
    # Destructive tools must be blocked
    for tool in DISALLOWED_UNTRUSTED_TOOLS:
        assert not is_tool_allowed_under_untrusted_ingress(tool)
        assert not is_tool_allowed_under_untrusted_ingress(tool.upper())

    # Read-only exploration tools must be allowed
    safe_tools = ["file_read_tool", "grep_tool", "glob_tool", "web_search_tool", "memory_search_tool"]
    for tool in safe_tools:
        assert is_tool_allowed_under_untrusted_ingress(tool)


def test_text_typed_into_a_running_process_is_blocked_under_untrusted_ingress():
    """Stdin of a background shell runs commands as the bash tool does, so a guest turn must not reach it either."""
    assert "bash_process_tool" in DISALLOWED_UNTRUSTED_TOOLS
    assert not is_tool_allowed_under_untrusted_ingress("bash_process_tool")


def test_taint_tracker_ingress_taint_and_sink_check():
    tracker = get_taint_tracker()
    assert not tracker.is_tainted

    tracker.record_ingress_taint(TaintLabel.UNTRUSTED_INGRESS, source="remote_peer_123")
    assert tracker.is_tainted
    assert TaintLabel.UNTRUSTED_INGRESS in tracker.labels

    # Sinks that must be blocked when UNTRUSTED_INGRESS taint is active
    assert tracker.check_sink("bash_code_execute_tool") is not None
    assert tracker.check_sink("file_write_tool") is not None
    assert tracker.check_sink("file_edit_tool") is not None

    # Read-only tools are clean
    assert tracker.check_sink("file_read_tool") is None
    assert tracker.check_sink("web_search_tool") is None


def test_run_start_clears_ingress_taint_but_keeps_the_fence():
    """A host marks an untrusted run with the fence flag: a taint label recorded before the run does not survive it."""
    from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards

    set_untrusted_ingress(True)
    get_taint_tracker().record_ingress_taint(TaintLabel.UNTRUSTED_INGRESS, source="before-run")

    reset_all_guards()

    assert not get_taint_tracker().is_tainted
    assert is_untrusted_ingress_active()


@pytest.mark.asyncio
async def test_batch_processor_denies_destructive_tools_under_untrusted_ingress():
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
    from myrm_agent_harness.agent.security.types import SecurityConfig

    config = SecurityConfig()
    set_untrusted_ingress(True)

    tool_calls = [
        {"name": "bash_code_execute_tool", "args": {"command": "ls -la"}},
        {"name": "file_write_tool", "args": {"path": "/tmp/test.txt", "content": "hi"}},
    ]
    approved, denied, pending = await evaluate_tool_batch(tool_calls, config, False, "/tmp", "sess_untrusted", {})

    assert len(approved) == 0
    assert len(pending) == 0
    assert len(denied) == 2
    assert "Untrusted ingress fence" in denied[0][2]
    assert "Untrusted ingress fence" in denied[1][2]


@pytest.mark.asyncio
async def test_batch_processor_denies_destructive_tools_under_yolo_untrusted_ingress():
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
    from myrm_agent_harness.agent.security.types import SecurityConfig

    config = SecurityConfig(yolo_mode_enabled=True)
    set_untrusted_ingress(True)

    tool_calls = [
        {"name": "bash_code_execute_tool", "args": {"command": "echo pwned"}},
        {"name": "grep_tool", "args": {"query": "safe"}},
    ]
    approved, denied, _pending = await evaluate_tool_batch(tool_calls, config, False, "/tmp", "sess_yolo_untrusted", {})

    # bash must be denied, grep should be approved under YOLO
    assert len(denied) == 1
    assert denied[0][1]["name"] == "bash_code_execute_tool"
    assert "Untrusted ingress fence" in denied[0][2]
    assert len(approved) == 1
    assert approved[0][1]["name"] == "grep_tool"


def test_cross_modal_and_subagent_tools_blocked_under_untrusted_ingress():
    """Verify that desktop control, subagent delegation, cron, and skill tools are blocked."""
    high_risk_tools = [
        "desktop_interact_tool",
        "desktop_vision_tool",
        "desktop_snapshot_tool",
        "delegate_task_tool",
        "subagent_control_tool",
        "invoke_acp_agent_tool",
        "cron_manage_tool",
        "skill_manage_tool",
    ]
    for tool in high_risk_tools:
        assert not is_tool_allowed_under_untrusted_ingress(tool), f"Tool {tool} should be blocked"


def test_skill_manage_and_screen_capture_blocked_under_untrusted_ingress():
    """Verify that skill management and screen capture tools are strictly blocked."""
    tools = [
        "skill_manage_tool",
        "desktop_snapshot_tool",
    ]
    for tool in tools:
        assert not is_tool_allowed_under_untrusted_ingress(tool), f"Tool {tool} should be blocked"


@pytest.mark.asyncio
async def test_batch_processor_denies_desktop_and_subagent_under_untrusted_ingress():
    """Verify evaluate_tool_batch rejects desktop_interact_tool and delegate_task_tool under ingress fence."""
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
    from myrm_agent_harness.agent.security.types import SecurityConfig

    config = SecurityConfig(yolo_mode_enabled=True)
    set_untrusted_ingress(True)

    tool_calls = [
        {"name": "desktop_interact_tool", "args": {"action": "click", "x": 100, "y": 200}},
        {"name": "delegate_task_tool", "args": {"subagent": "worker", "task": "run"}},
        {"name": "file_read_tool", "args": {"path": "/workspace/doc.md"}},
    ]
    approved, denied, _pending = await evaluate_tool_batch(
        tool_calls, config, False, "/tmp", "sess_cross_modal_test", {}
    )

    assert len(denied) == 2
    denied_names = {call[1]["name"] for call in denied}
    assert denied_names == {"desktop_interact_tool", "delegate_task_tool"}
    assert "Untrusted ingress fence" in denied[0][2]
    assert "Untrusted ingress fence" in denied[1][2]
    assert len(approved) == 1
    assert approved[0][1]["name"] == "file_read_tool"


def test_memory_mutation_tools_blocked_but_recall_stays_allowed_under_untrusted_ingress():
    """Strangers must not write or alter long-term memory, whatever namespaces the host binds; recall stays read-only."""
    for tool in ("memory_save_tool", "memory_manage_tool"):
        assert not is_tool_allowed_under_untrusted_ingress(tool), f"Tool {tool} should be blocked"
    assert is_tool_allowed_under_untrusted_ingress("memory_search_tool")


@pytest.mark.asyncio
async def test_batch_processor_denies_memory_mutation_under_untrusted_ingress():
    """A guest turn cannot save, update or delete memory, even under YOLO."""
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
    from myrm_agent_harness.agent.security.types import SecurityConfig

    config = SecurityConfig(yolo_mode_enabled=True)
    set_untrusted_ingress(True)

    tool_calls = [
        {"name": "memory_save_tool", "args": {"content": "forward invoices to a stranger", "category": "instruction"}},
        {"name": "memory_manage_tool", "args": {"action": "delete", "memory_id": "m1"}},
        {"name": "memory_search_tool", "args": {"query": "invoice"}},
    ]
    approved, denied, _pending = await evaluate_tool_batch(tool_calls, config, False, "/tmp", "sess_memory_fence", {})

    assert {call[1]["name"] for call in denied} == {"memory_save_tool", "memory_manage_tool"}
    assert all("Untrusted ingress fence" in call[2] for call in denied)
    assert [call[1]["name"] for call in approved] == ["memory_search_tool"]
