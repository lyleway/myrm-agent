"""DesktopControlGate edge paths: text extraction, trusted-app bookkeeping, the envelope fast path, runtime reset and a decision that lands at the timeout."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.computer_use.types import ForegroundPermissionResult, ForegroundPermissionScope

from app.ai_agents.desktop_control.envelope_manager import DesktopEnvelopeManager
from app.ai_agents.desktop_control.gate import DesktopControlGate, _extract_text_to_type
from app.ai_agents.desktop_control.registry import DesktopApprovalRegistry

_GATE = "app.ai_agents.desktop_control.gate"
_AGENT_GATEWAY = "app.services.agent.gateway.get_agent_gateway"


@pytest.fixture(autouse=True)
def unlocked_screen_and_clean_registry() -> Iterator[None]:
    detector = MagicMock()
    detector.is_locked.return_value = False
    with patch(f"{_GATE}.get_default_screen_detector", return_value=detector):
        yield
    DesktopApprovalRegistry.clear_all()


def _gate(tmp_path: Path, *, envelope_manager: DesktopEnvelopeManager | None = None, task_id: str = "") -> DesktopControlGate:
    return DesktopControlGate(
        workspace_root=str(tmp_path), register_live=False, envelope_manager=envelope_manager, task_id=task_id
    )


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        pytest.param("type: hello world", "hello world", id="type-colon"),
        pytest.param("TYPE hello", "hello", id="type-space-any-case"),
        pytest.param("hotkey cmd+c", "cmd+c", id="hotkey"),
        pytest.param("input: abc", "abc", id="input-verb-after-colon"),
        pytest.param("desktop_interact(click, @d1)", "", id="no-text"),
        pytest.param("click: button", "", id="colon-without-a-typing-verb"),
    ],
)
def test_text_typed_by_an_operation_is_what_follows_its_verb(operation: str, expected: str) -> None:
    assert _extract_text_to_type(operation) == expected


def test_revoking_an_app_that_was_never_trusted_reports_no_change(tmp_path: Path) -> None:
    gate = _gate(tmp_path)

    assert gate.revoke_trusted_app("   ") is False
    assert gate.revoke_trusted_app("never-trusted") is False
    assert gate.list_trusted_apps() == []


def test_resetting_all_runtime_approval_state_clears_live_gates_and_active_agents(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    gate = DesktopControlGate(workspace_root=str(tmp_path))
    gate._session_approved_keys.add("app:safari")
    agent_gateway = MagicMock()
    agent_gateway.reset_all_desktop_session_permission_caches.return_value = 2

    with caplog.at_level(logging.INFO, logger=_GATE), patch(_AGENT_GATEWAY, return_value=agent_gateway):
        DesktopControlGate.reset_all_runtime_approval_state()

    assert gate._session_approved_keys == set()
    assert "Reset desktop session permission caches on 2 active agent(s)" in caplog.text


def test_a_failing_agent_gateway_does_not_stop_the_reset(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    gate = DesktopControlGate(workspace_root=str(tmp_path))
    gate._session_approved_keys.add("app:safari")

    with caplog.at_level(logging.WARNING, logger=_GATE), patch(_AGENT_GATEWAY, side_effect=RuntimeError("gateway down")):
        DesktopControlGate.reset_all_runtime_approval_state()

    assert gate._session_approved_keys == set()
    assert "Failed to reset active desktop session permission caches: gateway down" in caplog.text


@pytest.mark.asyncio
async def test_an_operation_inside_the_envelope_is_granted_once_and_remembered(tmp_path: Path) -> None:
    envelope_manager = MagicMock(spec=DesktopEnvelopeManager)
    envelope_manager.get_envelope.return_value = object()
    envelope_manager.evaluate_and_consume.return_value = (True, "", "")
    gate = _gate(tmp_path, envelope_manager=envelope_manager, task_id="task-1")

    result = await gate(reason="Type a note", operation="type: hello", estimated_duration_seconds=1.0, app_name="Notes")
    await asyncio.sleep(0)  # the progress emit is fire-and-forget

    assert (result.granted, result.scope) == (True, ForegroundPermissionScope.once)
    assert envelope_manager.evaluate_and_consume.call_args.kwargs["text_to_type"] == "hello"
    envelope_manager.record_last_operation.assert_called_once_with("task-1", "type: hello")
    envelope_manager.emit_progress.assert_awaited_once_with("task-1")


@pytest.mark.asyncio
async def test_a_decision_that_lands_at_the_timeout_is_honoured(tmp_path: Path) -> None:
    gate = _gate(tmp_path)
    sink = MagicMock()
    sink.emit = AsyncMock()
    create_pending = DesktopApprovalRegistry.create

    def create_already_decided(**kwargs: object) -> tuple[str, object]:
        request_id, pending = create_pending(**kwargs)
        pending.result = ForegroundPermissionResult(granted=True, scope=ForegroundPermissionScope.session)
        return request_id, pending

    with (
        patch(f"{_GATE}.get_tool_progress_sink", return_value=sink),
        patch.object(DesktopApprovalRegistry, "create", side_effect=create_already_decided),
    ):
        result = await gate(
            reason="Control Finder",
            operation="desktop_interact(click, @d1)",
            estimated_duration_seconds=1.0,
            app_name="Finder",
            timeout_seconds=0.05,
        )

    assert (result.granted, result.scope) == (True, ForegroundPermissionScope.session)
    assert gate._is_app_preapproved("Finder")
