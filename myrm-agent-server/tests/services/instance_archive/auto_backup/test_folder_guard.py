"""A folder that stops answering costs one private thread and a bounded wait, never the app's shared pool."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest

from app.services.instance_archive.auto_backup import folder_guard
from app.services.instance_archive.auto_backup.folder_guard import FolderGuard, FolderUnresponsive, Pulse

# Well above the scheduling latency of a loaded host: a poll that a busy host delays past half a timeout reads as a frozen
# waiter, and a frozen-looking waiter pushes back the give-up that these tests wait for.
TIMEOUT = 1.0
SYNC_SECONDS = 10.0  # how long a test waits for a thread to reach a state it is known to reach
WORKER = "auto-backup-folder"


class Stuck:
    """A call that blocks until released, standing in for a share whose server stopped answering."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self) -> str:
        self.started.set()
        self.release.wait()
        return "late"


@pytest.fixture
def stuck() -> Iterator[Stuck]:
    call = Stuck()
    yield call
    call.release.set()  # a test never leaves a thread blocked behind it


@pytest.fixture
def guard_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The clock the guard reads. It moves only when a test advances it, so no stall of the test thread can move a bound."""
    now = [1000.0]
    monkeypatch.setattr(folder_guard, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _workers() -> int:
    return sum(1 for thread in threading.enumerate() if thread.name == WORKER)


def _wait_until(condition: Callable[[], bool], seconds: float = SYNC_SECONDS) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def _no_worker_left_over() -> None:
    """The workers of earlier tests are released at their teardown; counting starts once they have left."""
    assert _wait_until(lambda: _workers() == 0)


def _give_up_on(guard: FolderGuard, call: Callable[[], object]) -> None:
    try:
        guard.call(call)
    except FolderUnresponsive:
        pass


def test_it_returns_what_the_call_returns() -> None:
    assert FolderGuard(TIMEOUT).call(lambda: 42) == 42


def test_an_error_of_the_call_reaches_the_caller_unchanged() -> None:
    def refuse() -> None:
        raise PermissionError("denied")

    with pytest.raises(PermissionError, match="denied"):
        FolderGuard(TIMEOUT).call(refuse)


def test_a_folder_that_does_not_answer_is_an_os_error_the_caller_gives_up_on_at_the_timeout(stuck: Stuck) -> None:
    started = time.monotonic()
    with pytest.raises(FolderUnresponsive) as refused:
        FolderGuard(TIMEOUT).call(stuck)

    assert isinstance(refused.value, OSError)
    assert time.monotonic() - started >= TIMEOUT * 0.9  # the exact wait is pinned in the test below


def test_a_call_waits_for_exactly_one_timeout_on_a_folder_that_does_not_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pinned on the argument of the wait, so a host that stalls the test thread cannot move the check."""
    waits: list[float | None] = []

    class Unanswered(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            waits.append(timeout)
            return False

    class UnansweredJob(folder_guard._Job):
        def __init__(self, operation: Callable[[Pulse], object], alive_at: float) -> None:
            super().__init__(operation, alive_at)
            self.done = Unanswered()

    monkeypatch.setattr(folder_guard, "_Job", UnansweredJob)

    with pytest.raises(FolderUnresponsive):
        FolderGuard(TIMEOUT).call(lambda: "never answered")

    assert waits == [TIMEOUT]


def test_a_call_made_while_the_running_one_is_silent_for_a_timeout_is_refused_without_waiting(
    guard_clock: list[float],
) -> None:
    guard = FolderGuard(TIMEOUT)
    guard._running = folder_guard._Job(lambda _: None, alive_at=guard_clock[0])
    guard_clock[0] += TIMEOUT + 0.01

    with pytest.raises(FolderUnresponsive):
        guard.call(lambda: "never runs")

    assert guard._worker is None and not guard._queue  # refused before anything was queued or a thread started


def test_once_the_running_call_is_stuck_later_calls_are_refused_and_start_no_thread(stuck: Stuck) -> None:
    guard = FolderGuard(TIMEOUT)
    threading.Thread(target=_give_up_on, args=(guard, stuck), daemon=True).start()
    assert stuck.started.wait(SYNC_SECONDS)

    # A call made before the running one has been silent for a timeout waits out one timeout of its own; after that
    # every later call is refused, and none of them starts a thread.
    for _ in range(50):
        with pytest.raises(FolderUnresponsive):
            guard.call(lambda: "never runs")

    assert _workers() == 1


def test_a_call_that_gave_up_while_waiting_its_turn_never_runs(stuck: Stuck) -> None:
    guard = FolderGuard(TIMEOUT)
    threading.Thread(target=_give_up_on, args=(guard, stuck), daemon=True).start()
    assert stuck.started.wait(SYNC_SECONDS)

    ran: list[str] = []
    with pytest.raises(FolderUnresponsive):
        guard.call(lambda: ran.append("queued"))  # behind a call that is not yet known to be stuck
    stuck.release.set()

    assert _wait_until(lambda: _workers() == 0)
    assert ran == []


def test_the_guard_answers_again_once_the_folder_does(stuck: Stuck) -> None:
    guard = FolderGuard(TIMEOUT)
    with pytest.raises(FolderUnresponsive):
        guard.call(stuck)
    stuck.release.set()

    def answers() -> bool:
        try:
            return guard.call(lambda: "ok") == "ok"
        except FolderUnresponsive:
            return False

    assert _wait_until(answers)


def test_healthy_calls_at_the_same_time_all_succeed() -> None:
    # Healthy calls finish in milliseconds; a generous timeout keeps a slow host from failing them.
    guard = FolderGuard(SYNC_SECONDS)
    results: list[int] = []
    lock = threading.Lock()

    def one(index: int) -> None:
        def answer() -> int:
            time.sleep(0.01)
            return index

        value = guard.call(answer)
        with lock:
            results.append(value)

    threads = [threading.Thread(target=one, args=(index,)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(SYNC_SECONDS)

    assert sorted(results) == list(range(20))


def test_the_worker_is_a_daemon_so_a_stuck_folder_cannot_keep_the_process_from_closing(stuck: Stuck) -> None:
    guard = FolderGuard(TIMEOUT)
    with pytest.raises(FolderUnresponsive):
        guard.call(stuck)

    workers = [thread for thread in threading.enumerate() if thread.name == WORKER]
    assert workers
    assert all(thread.daemon for thread in workers)


def test_the_worker_leaves_when_there_is_nothing_left_to_run() -> None:
    guard = FolderGuard(TIMEOUT)
    assert guard.call(lambda: "done") == "done"

    assert _wait_until(lambda: _workers() == 0)


def _stalls_after(sign_of_life: int, release: threading.Event, last: list[float]) -> Callable[[Pulse], None]:
    """An operation that reports progress ``sign_of_life`` times, then blocks until released. ``last`` collects the moment
    each sign of life is sent, which is never later than the guard's record of it."""

    def operation(pulse: Pulse) -> None:
        for _ in range(sign_of_life):
            time.sleep(TIMEOUT / 3)
            last.append(time.monotonic())
            pulse.progress()
        release.wait()

    return operation


def test_a_call_that_keeps_reporting_progress_is_waited_for_past_the_timeout() -> None:
    def slow_but_alive(pulse: Pulse) -> str:
        for _ in range(8):
            time.sleep(TIMEOUT / 3)
            pulse.progress()
        return "done"

    started = time.monotonic()

    assert FolderGuard(TIMEOUT).call_progressing(slow_but_alive) == "done"
    assert time.monotonic() - started > TIMEOUT * 2


def test_the_waiter_keeps_waiting_past_the_timeout_while_the_job_reports_progress(guard_clock: list[float]) -> None:
    start = guard_clock[0]

    class Progressing(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            guard_clock[0] += timeout or 0.0
            job.alive_at = guard_clock[0]  # a sign of life on every poll
            return guard_clock[0] - start >= 2 * TIMEOUT

    job = folder_guard._Job(lambda _: None, alive_at=start, done=Progressing())

    assert FolderGuard(TIMEOUT)._wait_while_alive(job) is True


def test_a_call_that_stops_reporting_is_given_up_on_a_timeout_after_its_last_sign_of_life() -> None:
    release, last = threading.Event(), []
    try:
        with pytest.raises(FolderUnresponsive) as refused:
            FolderGuard(TIMEOUT).call_progressing(_stalls_after(3, release, last))
        gave_up = time.monotonic()
    finally:
        release.set()

    assert isinstance(refused.value, OSError)
    assert gave_up - last[-1] >= TIMEOUT  # given up on no earlier than a timeout after the last sign of life was sent


def test_the_give_up_point_is_one_timeout_after_the_last_sign_of_life(guard_clock: list[float]) -> None:
    """Read off the guard's clock, which moves here only when the guard waits, so no stall of the test thread can move
    the give-up point."""

    class Unfinished(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            guard_clock[0] += timeout or 0.0
            return False

    job = folder_guard._Job(lambda _: None, alive_at=guard_clock[0], done=Unfinished())

    assert FolderGuard(TIMEOUT)._wait_while_alive(job) is False
    # The give-up comes on the first poll that finds the silence longer than a timeout, so at most one poll step late.
    assert TIMEOUT < guard_clock[0] - job.alive_at <= TIMEOUT + TIMEOUT / 10 + 1e-9


def test_a_call_given_up_on_is_told_so_at_its_next_report() -> None:
    release, told = threading.Event(), []

    def operation(pulse: Pulse) -> None:
        pulse.progress()
        release.wait()
        try:
            pulse.progress()
        except FolderUnresponsive:
            told.append("given up on")

    try:
        with pytest.raises(FolderUnresponsive):
            FolderGuard(TIMEOUT).call_progressing(operation)
    finally:
        release.set()

    assert _wait_until(lambda: told == ["given up on"])


def test_once_a_progressing_call_stopped_reporting_later_calls_of_either_kind_fail_at_once() -> None:
    guard, release = FolderGuard(TIMEOUT), threading.Event()
    try:
        with pytest.raises(FolderUnresponsive):
            guard.call_progressing(_stalls_after(0, release, []))

        for _ in range(20):
            with pytest.raises(FolderUnresponsive):
                guard.call(lambda: "never runs")
            with pytest.raises(FolderUnresponsive):
                guard.call_progressing(lambda _: "never runs")

        assert _workers() == 1
    finally:
        release.set()


def test_an_error_of_a_progressing_call_reaches_the_caller_unchanged() -> None:
    def refuse(_: Pulse) -> None:
        raise PermissionError("denied")

    with pytest.raises(PermissionError, match="denied"):
        FolderGuard(TIMEOUT).call_progressing(refuse)


def test_a_pause_of_the_waiting_thread_itself_is_not_taken_for_a_stall(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine that sleeps stops every thread at once; where the clock counts that time, the folder looks silent."""
    skew = [0.0]
    monkeypatch.setattr(folder_guard, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + skew[0]))
    release, begun, outcome = threading.Event(), threading.Event(), []

    def operation(pulse: Pulse) -> str:
        begun.set()
        release.wait()
        pulse.progress()
        return "done"

    def caller() -> None:
        try:
            outcome.append(FolderGuard(TIMEOUT).call_progressing(operation))
        except FolderUnresponsive:
            outcome.append("given up")

    thread = threading.Thread(target=caller)
    thread.start()
    assert begun.wait(SYNC_SECONDS)
    skew[0] += 3600  # the machine slept for an hour
    time.sleep(TIMEOUT / 3)
    release.set()
    thread.join(SYNC_SECONDS)

    assert outcome == ["done"]
