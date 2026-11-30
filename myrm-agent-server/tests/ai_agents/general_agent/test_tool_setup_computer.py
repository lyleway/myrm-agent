"""Tests for the computer-use tool family: how its session is wired, and degrading instead of failing the agent build."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.computer_use.types import GPT4V_IMAGE_CONSTRAINTS, ComputerUseConfig, ExecutionMode

from app.ai_agents.general_agent.tool_setup.computer import ComputerToolsMixin

_LOGGER = "app.ai_agents.general_agent.tool_setup.computer"
_SESSION = "myrm_agent_harness.toolkits.computer_use.create_desktop_session"
_TOOLS = "myrm_agent_harness.toolkits.computer_use.create_desktop_tools"
_GATE = "app.ai_agents.desktop_control.gate.DesktopControlGate"
_CURTAIN = "app.services.locked_use.unattended.attach_desktop_session"


def _host(model: str = "gpt-4o", roots: tuple[str, ...] = ("/tmp/workspace",), **attrs: str | None) -> ComputerToolsMixin:
    host = ComputerToolsMixin.__new__(ComputerToolsMixin)
    host.model_cfg = MagicMock(model=model)
    host.declared_allowed_roots = roots
    for name, value in attrs.items():
        setattr(host, name, value)
    return host


@contextmanager
def _deployment(*, local: bool, sandbox: bool, deploy_supported: bool = False) -> Iterator[None]:
    with (
        patch("app.config.deploy_mode.is_local_mode", return_value=local),
        patch("app.config.deploy_mode.is_sandbox", return_value=sandbox),
        patch("app.config.computer_use_deploy.is_computer_use_deploy_supported", return_value=deploy_supported),
    ):
        yield


def _desktop_session() -> SimpleNamespace:
    return SimpleNamespace(_config=SimpleNamespace(image_constraints=SimpleNamespace(max_edge_px=2000)))


def test_setup_mounts_the_desktop_tools_and_keeps_the_session(caplog: pytest.LogCaptureFixture) -> None:
    host = _host(session_id=" sess-1 ")
    session = _desktop_session()
    tools: list[object] = []

    with (
        caplog.at_level(logging.INFO, logger=_LOGGER),
        _deployment(local=True, sandbox=False),
        patch(_GATE) as gate_cls,
        patch(_SESSION, return_value=session) as create_session,
        patch(_TOOLS, return_value=["screenshot-tool", "action-tool"]) as create_tools,
        patch(_CURTAIN, return_value=True),
    ):
        host._setup_computer_use_tools(tools)

    gate_cls.assert_called_once_with(workspace_root="/tmp/workspace", auto_grant=False, task_id="sess-1")
    config = create_session.call_args.kwargs["config"]
    assert config.execution_mode is ExecutionMode.background_strict
    assert config.image_constraints is GPT4V_IMAGE_CONSTRAINTS
    assert create_session.call_args.kwargs["permission_callback"] is gate_cls.return_value
    create_tools.assert_called_once_with(session)
    assert tools == ["screenshot-tool", "action-tool"]
    assert host._desktop_session is session
    assert "Desktop session attached to the privacy curtain" in caplog.text
    assert "Loaded 2 desktop control tools (model=gpt-4o, mode=background_strict, max_edge=2000px)" in caplog.text


def test_setup_stays_quiet_about_the_curtain_when_it_cannot_attach(caplog: pytest.LogCaptureFixture) -> None:
    host = _host(model="claude-sonnet-4")
    tools: list[object] = []

    with (
        caplog.at_level(logging.INFO, logger=_LOGGER),
        _deployment(local=True, sandbox=False),
        patch(_GATE),
        patch(_SESSION, return_value=_desktop_session()) as create_session,
        patch(_TOOLS, return_value=["screenshot-tool"]),
        patch(_CURTAIN, return_value=False),
    ):
        host._setup_computer_use_tools(tools)

    assert tools == ["screenshot-tool"]
    assert create_session.call_args.kwargs["config"].image_constraints == ComputerUseConfig().image_constraints
    assert "privacy curtain" not in caplog.text


@pytest.mark.parametrize(
    ("local", "sandbox", "deploy_supported", "auto_grant", "mode"),
    [
        pytest.param(True, False, False, False, ExecutionMode.background_strict, id="local-desktop"),
        pytest.param(True, True, True, False, ExecutionMode.background_strict, id="local-wins-over-sandbox"),
        pytest.param(False, True, True, True, ExecutionMode.background_best_effort, id="supported-sandbox"),
        pytest.param(False, True, False, False, ExecutionMode.background_best_effort, id="unsupported-sandbox"),
        pytest.param(False, False, True, False, ExecutionMode.background_best_effort, id="hosted-not-sandbox"),
    ],
)
def test_setup_grants_desktop_control_on_its_own_only_in_a_supported_sandbox(
    local: bool, sandbox: bool, deploy_supported: bool, auto_grant: bool, mode: ExecutionMode
) -> None:
    with (
        _deployment(local=local, sandbox=sandbox, deploy_supported=deploy_supported),
        patch(_GATE) as gate_cls,
        patch(_SESSION, return_value=_desktop_session()) as create_session,
        patch(_TOOLS, return_value=[]),
        patch(_CURTAIN, return_value=False),
    ):
        _host()._setup_computer_use_tools([])

    assert gate_cls.call_args.kwargs["auto_grant"] is auto_grant
    assert create_session.call_args.kwargs["config"].execution_mode is mode


@pytest.mark.parametrize(
    ("roots", "attrs", "workspace_root", "task_id"),
    [
        pytest.param((), {}, None, "", id="no-workspace-no-task"),
        pytest.param(("/tmp/a", "/tmp/b"), {"task_id": "task-9"}, "/tmp/a", "task-9", id="first-root-and-task-id"),
        pytest.param(("/tmp/a",), {"session_id": "sess-1", "task_id": "task-9"}, "/tmp/a", "sess-1", id="session-first"),
    ],
)
def test_setup_scopes_the_gate_to_the_first_workspace_root_and_the_running_task(
    roots: tuple[str, ...], attrs: dict[str, str], workspace_root: str | None, task_id: str
) -> None:
    with (
        _deployment(local=True, sandbox=False),
        patch(_GATE) as gate_cls,
        patch(_SESSION, return_value=_desktop_session()),
        patch(_TOOLS, return_value=[]),
        patch(_CURTAIN, return_value=False),
    ):
        _host(roots=roots, **attrs)._setup_computer_use_tools([])

    gate_cls.assert_called_once_with(workspace_root=workspace_root, auto_grant=False, task_id=task_id)


def test_setup_degrades_to_no_tools_when_the_desktop_session_cannot_start(caplog: pytest.LogCaptureFixture) -> None:
    tools: list[object] = []

    with (
        caplog.at_level(logging.WARNING, logger=_LOGGER),
        _deployment(local=True, sandbox=False),
        patch(_SESSION, side_effect=RuntimeError("no display")),
    ):
        _host(model="claude-sonnet-4")._setup_computer_use_tools(tools)

    assert tools == []
    assert "Computer use tools load failed (degraded): no display" in caplog.text
