"""A session keeps reading its terminal whoever watches, and shows each client the whole of it exactly once."""

from __future__ import annotations

import asyncio
import logging

import pytest
from myrm_agent_harness.api.terminal import TerminalSize

from app.services.terminal import session as session_module
from app.services.terminal.attachment import Attachment
from app.services.terminal.session import SessionKind, TerminalSession
from tests.support.fake_terminal import FakeTerminal, settle


class _Changes:
    """Records which sessions were reported as changed."""

    def __init__(self) -> None:
        self.reported: list[int | None] = []

    def __call__(self, session: TerminalSession) -> None:
        self.reported.append(session.exit_code)


def _session(terminal: FakeTerminal, changes: _Changes | None = None) -> TerminalSession:
    return TerminalSession(
        terminal,
        session_id="s1",
        user_id="alice",
        kind=SessionKind.SHELL,
        program="zsh",
        size=TerminalSize(columns=100, rows=30),
        chat_id="chat-1",
        backend=None,
        account=None,
        on_change=changes or _Changes(),
    )


async def _drain(attachment: Attachment) -> list[bytes]:
    """What the client receives until its stream ends. A stream that never ends fails here and does not hang the run."""

    async def collect() -> list[bytes]:
        return [chunk async for chunk in attachment]

    return await asyncio.wait_for(collect(), timeout=2)


async def test_a_client_that_attaches_later_is_shown_what_it_missed_and_then_the_rest_once() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    terminal.emit(b"hello ")
    await settle()

    late = session.attach()
    terminal.emit(b"world")
    await settle()
    terminal.exit(0)

    assert late.replay == b"hello "
    assert await _drain(late) == [b"world"]
    assert late.exit_code == 0


async def test_output_goes_to_every_attached_client() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    first, second = session.attach(), session.attach()

    terminal.emit(b"x")
    await settle()
    terminal.exit(0)

    assert await _drain(first) == [b"x"]
    assert await _drain(second) == [b"x"]
    assert session.attached == 0


async def test_the_terminal_is_read_even_when_no_client_is_attached() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    terminal.emit(b"a")
    terminal.emit(b"b")
    await settle()

    assert session.attach().replay == b"ab"


async def test_detaching_leaves_the_process_running_and_the_output_flowing() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    gone = session.attach()

    session.detach(gone)
    terminal.emit(b"later")
    await settle()

    assert session.attached == 0
    assert terminal.close_calls == 0
    assert session.exit_code is None
    assert session.attach().replay == b"later"


async def test_the_exit_ends_every_client_with_the_code_and_is_recorded() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    clients = [session.attach(), session.attach()]
    terminal.emit(b"bye")
    await settle()

    terminal.exit(3)
    await settle()

    assert [await _drain(client) for client in clients] == [[b"bye"], [b"bye"]]
    assert [client.exit_code for client in clients] == [3, 3]
    assert session.exit_code == 3
    assert session.info().exit_code == 3
    assert session.attached == 0


async def test_a_session_that_has_ended_can_still_be_attached_and_says_how_it_ended() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    terminal.emit(b"last words")
    terminal.exit(5)
    await settle()

    attachment = session.attach()

    assert attachment.replay == b"last words"
    assert await _drain(attachment) == []
    assert attachment.exit_code == 5
    assert session.attached == 0


async def test_a_client_that_falls_behind_is_dropped_and_the_others_are_not(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "_ATTACHMENT_BACKLOG_BYTES", 8)
    terminal = FakeTerminal()
    session = _session(terminal)
    slow, quick = session.attach(), session.attach()

    for chunk in (b"1234", b"5678", b"9012"):
        terminal.emit(chunk)
        await settle()
        await anext(quick)

    assert slow.dropped
    assert not quick.dropped
    assert session.attached == 1
    assert session.attach().replay == b"123456789012"


async def test_input_and_resizes_reach_the_terminal_and_the_new_size_is_reported() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)

    await session.write(b"ls\n")
    session.resize(TerminalSize(columns=120, rows=40))

    assert terminal.written == [b"ls\n"]
    assert terminal.sizes == [TerminalSize(columns=120, rows=40)]
    info = session.info()
    assert (info.columns, info.rows) == (120, 40)


async def test_typing_into_a_terminal_whose_process_has_ended_raises_broken_pipe() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    terminal.exit(0)
    await settle()

    with pytest.raises(BrokenPipeError):
        await session.write(b"x")


async def test_info_says_what_the_session_is() -> None:
    session = _session(FakeTerminal())

    info = session.info()

    assert (info.id, info.kind, info.program, info.chat_id) == ("s1", SessionKind.SHELL, "zsh", "chat-1")
    assert (info.backend, info.account, info.columns, info.rows, info.exit_code) == (None, None, 100, 30, None)
    assert info.created_at > 0


async def test_close_ends_the_process_waits_for_its_output_and_may_be_repeated() -> None:
    terminal = FakeTerminal()
    session = _session(terminal)
    client = session.attach()

    await session.close()
    await session.close()

    assert terminal.close_calls == 1
    assert session.exit_code == -1
    assert await _drain(client) == []
    assert client.exit_code == -1


async def test_every_change_of_who_watches_or_whether_it_runs_is_reported() -> None:
    terminal = FakeTerminal()
    changes = _Changes()
    session = _session(terminal, changes)

    attachment = session.attach()
    session.detach(attachment)
    terminal.exit(0)
    await settle()

    assert changes.reported == [None, None, 0]


async def test_a_terminal_that_fails_while_being_read_ends_the_session_and_is_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    terminal = FakeTerminal()
    terminal.fail_reads_with = OSError("pty gone")

    with caplog.at_level(logging.ERROR, logger=session_module.logger.name):
        session = _session(terminal)
        client = session.attach()
        await _drain(client)

    assert terminal.close_calls == 1
    assert session.exit_code == -1
    assert client.exit_code == -1
    assert "failed while reading its output" in caplog.text
