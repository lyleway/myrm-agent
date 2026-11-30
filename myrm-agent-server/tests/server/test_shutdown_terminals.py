"""Shutdown ends every interactive terminal, and a failing close never holds up the rest of the shutdown.

A shell left behind would outlive the server its user's tab was attached to, with whatever jobs it had started.
"""

from __future__ import annotations

import ast
import inspect
import logging
from pathlib import Path

import pytest
from myrm_agent_harness.api.terminal import TerminalSize

from app.server import shutdown as shutdown_helpers
from app.server.lifespan.shutdown import _shutdown
from app.services import terminal as terminal_service
from app.services.terminal import manager as manager_module
from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager, terminal_manager
from app.services.terminal.session import SessionKind
from tests.support.fake_terminal import FakeTerminal


def _gathered_calls() -> set[str]:
    """The names of the functions ``_shutdown`` calls inside ``asyncio.gather``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(_shutdown))):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "gather":
            names |= {arg.func.id for arg in node.args if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)}
    return names


def test_the_terminals_are_closed_together_with_the_other_components() -> None:
    assert "safe_close_terminals" in _gathered_calls()


async def test_every_terminal_the_server_has_open_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[FakeTerminal] = []

    async def opener(*args: object, **kwargs: object) -> FakeTerminal:
        opened.append(FakeTerminal())
        return opened[-1]

    monkeypatch.setattr(manager_module, "TerminalManager", lambda: TerminalManager(opener=opener))
    terminal_manager.cache_clear()
    try:
        launch = Launch(argv=("/bin/sh",), cwd=Path("/tmp"), env={})
        for user in ("alice", "bob"):
            await terminal_manager().create(user, launch, kind=SessionKind.SHELL, size=TerminalSize())

        await shutdown_helpers.safe_close_terminals()
    finally:
        terminal_manager.cache_clear()

    assert [terminal.close_calls for terminal in opened] == [1, 1]


async def test_the_helper_awaits_the_service_that_ends_the_terminals(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    async def close_all() -> None:
        closed.append(True)

    monkeypatch.setattr(terminal_service, "close_all_terminals", close_all)

    await shutdown_helpers.safe_close_terminals()

    assert closed == [True]


async def test_a_failing_close_is_logged_and_does_not_stop_the_shutdown(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def failing() -> None:
        raise RuntimeError("the shell cannot be stopped")

    monkeypatch.setattr(terminal_service, "close_all_terminals", failing)

    with caplog.at_level(logging.WARNING, logger=shutdown_helpers.logger.name):
        await shutdown_helpers.safe_close_terminals()

    assert "Terminal close failed: the shell cannot be stopped" in caplog.text
