"""The manager keeps each user's terminals apart, within limits, and does not keep one nobody can use any more."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path

import pytest
from myrm_agent_harness.api.terminal import TerminalSize, TerminalUnavailableError

from app.services.terminal import manager as manager_module
from app.services.terminal.errors import (
    LaunchFailure,
    TerminalLaunchError,
    TerminalLimitError,
    TerminalNotFoundError,
)
from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager, close_all_terminals, terminal_manager
from app.services.terminal.session import SessionKind, TerminalSession
from tests.support.fake_terminal import FakeTerminal, settle, wait_until

SIZE = TerminalSize(columns=100, rows=30)
LAUNCH = Launch(argv=("/bin/zsh", "-l"), cwd=Path("/tmp"), env={"TERM": "xterm-256color"})


class _Opener:
    """Starts a ``FakeTerminal`` for every launch and remembers what it was asked."""

    def __init__(self, *, delay: float = 0.0, error: Exception | None = None) -> None:
        self.terminals: list[FakeTerminal] = []
        self.calls: list[tuple[tuple[str, ...], Path, Mapping[str, str], TerminalSize]] = []
        self._delay = delay
        self._error = error

    async def __call__(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize) -> FakeTerminal:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        self.calls.append((tuple(argv), cwd, env, size))
        terminal = FakeTerminal()
        self.terminals.append(terminal)
        return terminal


class _StuckTerminal(FakeTerminal):
    async def close(self, *, grace_seconds: float = 1.0) -> int:
        raise RuntimeError("the process cannot be stopped")


class _SlowTerminal(FakeTerminal):
    """A process that takes a moment to stop."""

    def __init__(self) -> None:
        super().__init__()
        self.stopped = False

    async def close(self, *, grace_seconds: float = 1.0) -> int:
        await asyncio.sleep(0.2)
        self.stopped = True
        return await super().close(grace_seconds=grace_seconds)


def _watch_expiries(keeper: TerminalManager, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids of the terminals whose time ran out; a terminal that is already gone must never be among them."""
    expired: list[str] = []
    monkeypatch.setattr(keeper, "_expire", lambda session: expired.append(session.id))
    return expired


@pytest.fixture
async def opener() -> _Opener:
    return _Opener()


@pytest.fixture
async def manager(opener: _Opener) -> AsyncIterator[TerminalManager]:
    terminals = TerminalManager(opener=opener, max_running_per_user=2, max_terminals=3)
    yield terminals
    await terminals.close_all()


async def _open(manager: TerminalManager, user_id: str = "alice", *, chat_id: str | None = None) -> TerminalSession:
    return await manager.create(user_id, LAUNCH, kind=SessionKind.SHELL, size=SIZE, chat_id=chat_id)


async def test_a_terminal_is_opened_with_what_the_launch_says(manager: TerminalManager, opener: _Opener) -> None:
    session = await manager.create(
        "alice", LAUNCH, kind=SessionKind.LOGIN, size=SIZE, chat_id="c1", backend="claude", account="work"
    )

    assert opener.calls == [(("/bin/zsh", "-l"), Path("/tmp"), {"TERM": "xterm-256color"}, SIZE)]
    info = session.info()
    assert (info.kind, info.program, info.chat_id, info.backend, info.account) == (
        SessionKind.LOGIN,
        "zsh",
        "c1",
        "claude",
        "work",
    )
    assert manager.get("alice", session.id) is session


async def test_a_terminal_belongs_to_the_user_who_opened_it(manager: TerminalManager) -> None:
    session = await _open(manager, "alice")

    with pytest.raises(TerminalNotFoundError):
        manager.get("bob", session.id)
    with pytest.raises(TerminalNotFoundError):
        await manager.kill("bob", session.id)
    assert manager.sessions_of("bob") == []
    assert manager.get("alice", session.id) is session


async def test_an_unknown_id_is_not_found(manager: TerminalManager) -> None:
    with pytest.raises(TerminalNotFoundError):
        manager.get("alice", "nope")


async def test_terminals_are_listed_oldest_first_and_can_be_narrowed_to_a_chat(manager: TerminalManager) -> None:
    first = await _open(manager, chat_id="a")
    second = await _open(manager, chat_id="b")

    assert [info.id for info in manager.sessions_of("alice")] == [first.id, second.id]
    assert [info.id for info in manager.sessions_of("alice", chat_id="b")] == [second.id]
    assert manager.sessions_of("alice", chat_id="zzz") == []


async def test_a_user_has_a_limited_number_of_running_terminals_and_ended_ones_do_not_count(
    manager: TerminalManager, opener: _Opener
) -> None:
    await _open(manager)
    await _open(manager)
    with pytest.raises(TerminalLimitError):
        await _open(manager)

    opener.terminals[0].exit(0)
    await settle()

    await _open(manager)


async def test_the_limit_is_per_user(manager: TerminalManager) -> None:
    await _open(manager, "alice")
    await _open(manager, "alice")

    await _open(manager, "bob")


async def test_the_server_has_a_limit_that_counts_ended_terminals_until_they_are_forgotten(
    manager: TerminalManager, opener: _Opener
) -> None:
    await _open(manager, "alice")
    await _open(manager, "bob")
    await _open(manager, "carol")
    opener.terminals[0].exit(0)
    await settle()

    with pytest.raises(TerminalLimitError):
        await _open(manager, "dave")


@pytest.mark.parametrize("error", [FileNotFoundError("no such file"), PermissionError("not executable")])
async def test_a_program_that_cannot_be_started_is_a_launch_failure_and_nothing_is_kept(error: OSError) -> None:
    failing = TerminalManager(opener=_Opener(error=error))

    with pytest.raises(TerminalLaunchError) as raised:
        await failing.create("alice", LAUNCH, kind=SessionKind.SHELL, size=SIZE)

    assert raised.value.reason is LaunchFailure.UNUSABLE
    assert str(error) in str(raised.value)
    assert failing.sessions_of("alice") == []


async def test_a_host_that_cannot_make_terminals_says_so() -> None:
    failing = TerminalManager(opener=_Opener(error=TerminalUnavailableError("no pty")))

    with pytest.raises(TerminalUnavailableError):
        await failing.create("alice", LAUNCH, kind=SessionKind.SHELL, size=SIZE)


async def test_opens_that_race_cannot_exceed_the_limit() -> None:
    racing = TerminalManager(opener=_Opener(delay=0.02), max_running_per_user=1)

    results = await asyncio.gather(
        racing.create("alice", LAUNCH, kind=SessionKind.SHELL, size=SIZE),
        racing.create("alice", LAUNCH, kind=SessionKind.SHELL, size=SIZE),
        return_exceptions=True,
    )

    assert sum(isinstance(result, TerminalLimitError) for result in results) == 1
    assert len(racing.sessions_of("alice")) == 1
    await racing.close_all()


async def test_killing_a_terminal_ends_the_process_and_forgets_it(manager: TerminalManager, opener: _Opener) -> None:
    session = await _open(manager)

    await manager.kill("alice", session.id)

    assert opener.terminals[0].close_calls == 1
    with pytest.raises(TerminalNotFoundError):
        manager.get("alice", session.id)
    with pytest.raises(TerminalNotFoundError):
        await manager.kill("alice", session.id)


async def test_a_terminal_nobody_attaches_to_is_ended_when_its_time_is_up(opener: _Opener) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.05)
    session = await _open(keeper)

    await wait_until(lambda: not keeper.sessions_of("alice"))

    assert opener.terminals[0].close_calls == 1
    with pytest.raises(TerminalNotFoundError):
        keeper.get("alice", session.id)


async def test_a_terminal_somebody_watches_is_kept_and_its_clock_starts_when_the_last_one_leaves(
    opener: _Opener,
) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.15)
    session = await _open(keeper)
    attachment = session.attach()

    await asyncio.sleep(0.4)
    assert keeper.sessions_of("alice")

    session.detach(attachment)
    await wait_until(lambda: not keeper.sessions_of("alice"))
    assert opener.terminals[0].close_calls == 1


async def test_attaching_again_before_the_time_is_up_keeps_the_terminal(opener: _Opener) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.3)
    session = await _open(keeper)

    await asyncio.sleep(0.15)
    session.attach()
    await asyncio.sleep(0.4)

    assert keeper.sessions_of("alice")
    await keeper.close_all()


async def test_an_ended_terminal_stays_readable_for_a_while_and_is_then_forgotten(opener: _Opener) -> None:
    keeper = TerminalManager(opener=opener, exited_retention_seconds=0.3)
    session = await _open(keeper)
    session.attach()
    opener.terminals[0].emit(b"last words")
    opener.terminals[0].exit(2)
    await settle()

    assert keeper.get("alice", session.id).attach().replay == b"last words"
    assert keeper.sessions_of("alice")[0].exit_code == 2

    await wait_until(lambda: not keeper.sessions_of("alice"))


async def test_closing_all_ends_every_terminal_and_leaves_no_timer_to_fire(
    opener: _Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.05)
    expired = _watch_expiries(keeper, monkeypatch)
    await _open(keeper, "alice")
    await _open(keeper, "bob")

    await keeper.close_all()
    await asyncio.sleep(0.15)

    assert [terminal.close_calls for terminal in opener.terminals] == [1, 1]
    assert keeper.sessions_of("alice") == [] == keeper.sessions_of("bob")
    assert expired == []


async def test_closing_all_leaves_no_timer_for_a_terminal_that_had_already_ended(
    opener: _Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = TerminalManager(opener=opener, exited_retention_seconds=0.05)
    expired = _watch_expiries(keeper, monkeypatch)
    session = await _open(keeper)
    session.attach()
    opener.terminals[0].exit(0)
    await settle()

    await keeper.close_all()
    await asyncio.sleep(0.15)

    assert expired == []


async def test_closing_all_waits_for_a_terminal_whose_time_ran_out_and_is_being_ended() -> None:
    slow = _SlowTerminal()

    async def opener(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize) -> FakeTerminal:
        return slow

    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.02)
    await _open(keeper)
    await wait_until(lambda: not keeper.sessions_of("alice"))
    assert not slow.stopped

    await keeper.close_all()

    assert slow.stopped


async def test_a_terminal_that_was_killed_leaves_no_timer_behind(opener: _Opener, monkeypatch: pytest.MonkeyPatch) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.05, exited_retention_seconds=0.05)
    expired = _watch_expiries(keeper, monkeypatch)
    session = await _open(keeper)

    await keeper.kill("alice", session.id)
    await asyncio.sleep(0.15)

    assert expired == []


async def test_ending_a_terminal_that_had_already_exited_leaves_no_timer_behind(
    opener: _Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = TerminalManager(opener=opener, detached_ttl_seconds=0.05, exited_retention_seconds=0.05)
    expired = _watch_expiries(keeper, monkeypatch)
    session = await _open(keeper)
    session.attach()
    opener.terminals[0].exit(0)
    await settle()

    await keeper.kill("alice", session.id)
    await asyncio.sleep(0.15)

    assert expired == []


async def test_a_terminal_that_cannot_be_closed_does_not_stop_the_others_from_closing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stuck, fine = _StuckTerminal(), FakeTerminal()
    queue = [stuck, fine]

    async def opener(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize) -> FakeTerminal:
        return queue.pop(0)

    keeper = TerminalManager(opener=opener)
    await _open(keeper)
    await _open(keeper)

    with caplog.at_level(logging.WARNING, logger=manager_module.logger.name):
        await keeper.close_all()

    assert fine.close_calls == 1
    assert "did not close cleanly" in caplog.text


async def test_the_server_has_one_manager_and_closing_without_one_creates_none() -> None:
    terminal_manager.cache_clear()
    try:
        await close_all_terminals()
        assert terminal_manager.cache_info().currsize == 0

        assert terminal_manager() is terminal_manager()
    finally:
        terminal_manager.cache_clear()
