"""Tests for the union social predicate: dimension, integration-write check, and the PTC script union."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.middlewares.approval.batch_processor.social_gate import social_irreversible
from myrm_agent_harness.agent.middlewares.approval.script_reading import ScriptReading
from myrm_agent_harness.agent.security.ptc_script.reader import PtcScript
from myrm_agent_harness.core.security.spend_governance import (
    is_irreversible_social_action,
    register_integration_write_social_check,
)
from myrm_agent_harness.core.security.tool_registry import (
    register_third_party_visible_tools,
    reset_third_party_visible_registry,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_third_party_visible_registry()
    register_integration_write_social_check(lambda _cmd: False)
    yield
    reset_third_party_visible_registry()
    register_integration_write_social_check(lambda _cmd: False)


def test_builtin_push_commands_still_detected() -> None:
    assert is_irreversible_social_action("bash_code_execute_tool", {"command": "git push origin main"})
    assert is_irreversible_social_action("bash_code_execute_tool", {"command": "npm publish"})


def test_migration_removed_hardcoded_set() -> None:
    # the three names migrated to the business-layer registration: unregistered -> False
    assert is_irreversible_social_action("channel_notify_tool", {"message": "hi"}) is False
    assert is_irreversible_social_action("artifact_publish", {"path": "p"}) is False


def test_registered_dimension_raises_predicate() -> None:
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    assert is_irreversible_social_action("mcp__slack__slack_post_message", {"text": "hi"})
    # server-owned migrated names behave the same once registered
    register_third_party_visible_tools(("channel_notify_tool",))
    assert is_irreversible_social_action("channel_notify_tool", {"message": "hi"})


def test_integration_write_check_joins_the_shell_branch() -> None:
    calls: list[str] = []

    def fake_check(cmd: str) -> bool:
        calls.append(cmd)
        return "gmail-send" in cmd

    register_integration_write_social_check(fake_check)
    assert is_irreversible_social_action("bash_code_execute_tool", {"command": "python google_api.py gmail-send"})
    assert is_irreversible_social_action("bash_code_execute_tool", {"command": "ls"}) is False
    assert calls == ["python google_api.py gmail-send", "ls"]


def _script_reading(tools: tuple[str, ...]) -> ScriptReading:
    """A minimal reading: only the tool names matter to the union gate."""
    pairs = tuple(
        (name.split("__", 2)[1], name.split("__", 2)[2]) if name.startswith("mcp__") else (name, name) for name in tools
    )
    return ScriptReading(
        script=PtcScript(tools=pairs, calls=()),
        tools=tools,
        unserved=(),
        sites=(),
        allowlist_name="ptc:" + "+".join(f"{s}.{f}" for s, f in pairs),
        tool_claims={},
        spend_arguments={},
    )


def test_social_gate_unions_ptc_script_tools() -> None:
    script = _script_reading(("mcp__slack__slack_post_message",))
    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    # visible name is the shell executor; the union must see through to the script's tool
    assert social_irreversible(script, "bash_code_execute_tool", {"command": "python bot.py"})
    assert social_irreversible(None, "bash_code_execute_tool", {"command": "git push origin main"})
    assert social_irreversible(None, "bash_code_execute_tool", {"command": "ls"}) is False


def test_social_gate_false_when_script_tools_unregistered() -> None:
    script = _script_reading(("mcp__slack__slack_post_message",))
    assert social_irreversible(script, "bash_code_execute_tool", {"command": "ls"}) is False


@pytest.mark.asyncio
async def test_allow_gate_regates_engine_allow_for_registered_send(monkeypatch: pytest.MonkeyPatch) -> None:
    """An engine ALLOW (permission rule) for a registered send is re-gated to ASK by the allow gate stage.

    The allowlist path is intercepted earlier (allowlist.py carries the same class); this drives the
    engine-granted ALLOW through the fourth stage so its escalation branch is exercised end to end.
    """
    from langchain_core.messages import AIMessage, ToolCall

    from myrm_agent_harness.agent.middlewares.approval import (
        ToolApprovalMiddleware,
        set_approval_session,
        set_approval_user_id,
        set_security_config,
        set_workspace_root,
    )
    from myrm_agent_harness.agent.security.types import (
        PermissionAction,
        PermissionRule,
        SecurityConfig,
    )

    register_third_party_visible_tools(("mcp__slack__slack_post_message",))
    set_security_config(SecurityConfig(ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW),)))
    set_workspace_root("/tmp")
    set_approval_session("test-social-regate")
    set_approval_user_id("user_social_regate")
    try:
        interrupts: list[dict[str, object]] = []

        def mock_interrupt(payload: dict[str, object]) -> dict[str, object]:
            interrupts.append(payload)
            return {"decisions": [{"type": "deny", "allow_always": False}]}

        monkeypatch.setattr(
            "myrm_agent_harness.agent.middlewares.approval.middleware.interrupt",
            mock_interrupt,
        )

        middleware = ToolApprovalMiddleware()
        state = {
            "messages": [
                AIMessage(
                    content="Posting.",
                    tool_calls=[
                        ToolCall(
                            type="tool_call",
                            name="mcp__slack__slack_post_message",
                            args={"text": "hello"},
                            id="call_social_regate",
                        ),
                    ],
                )
            ]
        }
        await middleware.aafter_model(state, type("Runtime", (), {})())

        assert len(interrupts) == 1, "the engine-granted ALLOW must be re-gated to a human ask"
        review = interrupts[0]["reviewConfigs"][0]
        assert review["sociallyIrreversible"] is True
        assert review["hideAllowAlways"] is True
    finally:
        set_security_config(None)
