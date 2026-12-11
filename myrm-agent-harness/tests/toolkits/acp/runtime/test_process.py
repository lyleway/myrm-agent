"""``spawn_managed_process`` against real subprocesses: the prompt it is given, interactive input, and every way a run
can stop its process."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime import process as process_module
from myrm_agent_harness.toolkits.acp.runtime.process import ManagedProcess, ProcessLaunchError, spawn_managed_process

from ._process_helpers import ENV, collect, python_argv, spawn

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups and signals")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def _until_gone(pid: int) -> bool:
    async with asyncio.timeout(10):
        while _alive(pid):
            await asyncio.sleep(0.05)
    return True


class TestPrompt:
    @pytest.mark.asyncio
    async def test_a_cli_that_has_not_read_its_prompt_does_not_hold_the_turn_or_its_stop(self) -> None:
        """A prompt of several MB sits in the pipe until the CLI reads stdin; the turn must not wait for that."""
        started = time.monotonic()
        async with asyncio.timeout(15):
            async with spawn("import time; time.sleep(60)", stdin_text="x" * 2_000_000) as process:
                entered = time.monotonic() - started
                pid = process._process.pid
            left = time.monotonic() - started

        assert entered < 2
        assert left < 8
        assert not _alive(pid)
        assert process._prompt_writer is not None and process._prompt_writer.done()

    @pytest.mark.asyncio
    async def test_leaving_ends_a_prompt_write_that_a_process_out_of_the_stops_reach_keeps_blocked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A process the stop does not list holds stdin open after the CLI left; the write must not outlive the turn."""
        monkeypatch.setattr(process_module, "_descendants", lambda pid: [])
        pid_file = tmp_path / "grandchild.pid"
        code = f"""
            import subprocess, time
            child = subprocess.Popen(["sleep", "60"], start_new_session=True)
            open({str(pid_file)!r}, "w").write(str(child.pid))
            time.sleep(60)
        """
        grandchild = 0
        try:
            async with asyncio.timeout(15):
                async with spawn(code, stdin_text="x" * 2_000_000) as process:
                    while not pid_file.exists() or not pid_file.read_text().strip():
                        await asyncio.sleep(0.05)
                    grandchild = int(pid_file.read_text())

            assert process._prompt_writer is not None and process._prompt_writer.cancelled()
        finally:
            if grandchild:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(grandchild, signal.SIGKILL)

    @pytest.mark.asyncio
    async def test_a_prompt_written_to_a_slow_reader_arrives_whole(self) -> None:
        code = """
            import sys, time
            time.sleep(0.5)
            print(len(sys.stdin.buffer.read()))
        """
        async with spawn(code, stdin_text="é" * 1_000_000) as process:
            lines = await collect(process)

        assert lines == ["2000001"]

    @pytest.mark.asyncio
    async def test_a_prompt_that_cannot_be_encoded_fails_the_caller_and_stops_the_process(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spawned: list[asyncio.subprocess.Process] = []
        create: Callable[..., Awaitable[asyncio.subprocess.Process]] = asyncio.create_subprocess_exec

        async def recording(*args: str, **kwargs: object) -> asyncio.subprocess.Process:
            process = await create(*args, **kwargs)
            spawned.append(process)
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)

        with pytest.raises(UnicodeEncodeError):
            async with spawn("import time; time.sleep(60)", stdin_text="lone surrogate \ud800"):
                pass

        assert len(spawned) == 1
        assert spawned[0].returncode is not None


class TestStopping:
    @pytest.mark.asyncio
    async def test_terminate_stops_a_running_process_and_says_who_did_it(self) -> None:
        async with spawn("import time; time.sleep(60)") as process:
            await process.terminate()

            assert process.returncode == -signal.SIGTERM
            assert process.killed_by_us is True

    @pytest.mark.asyncio
    async def test_terminate_is_idempotent_and_safe_after_exit(self) -> None:
        async with spawn("import time; time.sleep(60)") as process:
            await asyncio.gather(process.terminate(), process.terminate())
            await process.terminate()

        async with spawn("pass") as finished:
            await collect(finished)
            await finished.wait()
            await finished.terminate()
            assert finished.killed_by_us is False

    @pytest.mark.asyncio
    async def test_a_process_that_ignores_sigterm_is_killed_after_the_grace_period(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 0.3)
        code = """
            import signal, time
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            print("ready", flush=True)
            time.sleep(60)
        """
        async with spawn(code) as process:
            async for _ in process.lines():
                break
            await process.terminate()

            assert process.returncode == -signal.SIGKILL

    @pytest.mark.asyncio
    async def test_the_whole_process_group_goes_with_the_cli(self, tmp_path: Path) -> None:
        """A CLI's tool subprocesses must not outlive a stopped turn."""
        pid_file = tmp_path / "grandchild.pid"
        code = f"""
            import subprocess, time
            child = subprocess.Popen(["sleep", "60"])
            open({str(pid_file)!r}, "w").write(str(child.pid))
            print("spawned", flush=True)
            time.sleep(60)
        """
        async with spawn(code) as process:
            async for _ in process.lines():
                break
            grandchild = int(pid_file.read_text())
            assert _alive(grandchild)

            await process.terminate()

            assert await _until_gone(grandchild)

    @pytest.mark.asyncio
    async def test_leaving_the_context_stops_a_process_that_is_still_running(self) -> None:
        with pytest.raises(RuntimeError, match="consumer failed"):
            async with spawn("import time; time.sleep(60)") as process:
                pid = process._process.pid
                raise RuntimeError("consumer failed")

        assert process.returncode is not None
        assert process.killed_by_us is True
        assert not _alive(pid)

    @pytest.mark.asyncio
    async def test_a_cancelled_consumer_still_stops_its_process(self) -> None:
        """Stop pressed while the CLI is silent: the task awaiting its output is cancelled."""
        started = asyncio.Event()
        holder: list[ManagedProcess] = []

        async def consume() -> None:
            async with spawn("import time; time.sleep(60)") as process:
                holder.append(process)
                started.set()
                await collect(process)

        task = asyncio.create_task(consume())
        await started.wait()
        pid = holder[0]._process.pid
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert holder[0].returncode is not None
        assert holder[0].killed_by_us is True
        assert not _alive(pid)

    @pytest.mark.asyncio
    async def test_cancelling_again_during_the_stop_does_not_leave_it_half_done(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 0.5)
        code = """
            import signal, time
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            print("ready", flush=True)
            time.sleep(60)
        """
        holder: list[ManagedProcess] = []
        ready = asyncio.Event()

        async def consume() -> None:
            async with spawn(code) as process:
                holder.append(process)
                async for _ in process.lines():
                    ready.set()
                    await asyncio.sleep(60)

        task = asyncio.create_task(consume())
        await ready.wait()
        pid = holder[0]._process.pid
        task.cancel()
        await asyncio.sleep(0.1)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

        assert await _until_gone(pid)

    @pytest.mark.asyncio
    async def test_signal_errors_from_a_vanished_group_are_swallowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def gone(pid: int, sig: int) -> None:
            raise ProcessLookupError

        monkeypatch.setattr(process_module, "kill_process_group", gone)
        monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 0.2)
        async with spawn("import time; time.sleep(60)") as process:
            await process.terminate()
            assert process.killed_by_us is True
            process._process.kill()
            await process._process.wait()

    @pytest.mark.asyncio
    async def test_an_executable_that_does_not_exist_is_a_launch_error_naming_it(self) -> None:
        with pytest.raises(ProcessLaunchError, match="CLI executable not found: /nonexistent/agent"):
            async with spawn_managed_process(["/nonexistent/agent"], env=ENV, cwd=os.getcwd(), stdin_text=None):
                pass

    @pytest.mark.asyncio
    async def test_a_working_directory_that_does_not_exist_is_not_a_launch_error(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            async with spawn_managed_process(python_argv("pass"), env=ENV, cwd=str(tmp_path / "gone"), stdin_text=None):
                pass


_ECHO_UPPER = """
    import sys
    for line in sys.stdin:
        print(line.strip().upper(), flush=True)
"""


def _interactive(code: str) -> contextlib.AbstractAsyncContextManager[ManagedProcess]:
    return spawn_managed_process(python_argv(code), env=ENV, cwd=os.getcwd(), interactive=True)


class TestInteractiveInput:
    @pytest.mark.asyncio
    async def test_lines_sent_to_an_interactive_process_are_answered_in_order(self) -> None:
        async with _interactive(_ECHO_UPPER) as process:
            await process.send("one")
            await process.send("two")
            answers = []
            async for line in process.lines():
                answers.append(line)
                if len(answers) == 2:
                    break

        assert answers == ["ONE", "TWO"]

    @pytest.mark.asyncio
    async def test_closing_the_input_lets_the_process_finish_by_itself(self) -> None:
        async with _interactive(_ECHO_UPPER) as process:
            await process.send("last")
            process.close_stdin()
            process.close_stdin()
            remaining = await collect(process)
            code = await process.wait()

        assert remaining == ["LAST"]
        assert code == 0
        assert process.killed_by_us is False

    @pytest.mark.asyncio
    async def test_a_very_large_line_is_written_whole(self) -> None:
        async with _interactive(_ECHO_UPPER) as process:
            await process.send("a" * 3_000_000)
            process.close_stdin()
            lines = await collect(process)

        assert lines == ["A" * 3_000_000]

    @pytest.mark.asyncio
    async def test_lines_sent_from_concurrent_tasks_never_interleave(self) -> None:
        sizes = [200_000 + n for n in range(12)]
        async with _interactive(_ECHO_UPPER) as process:
            await asyncio.gather(*(process.send(chr(ord("a") + n) * size) for n, size in enumerate(sizes)))
            process.close_stdin()
            lines = await collect(process)

        assert sorted(len(line) for line in lines) == sizes
        assert all(len(set(line)) == 1 for line in lines)

    @pytest.mark.asyncio
    async def test_sending_to_a_process_that_left_is_an_os_error(self) -> None:
        async with _interactive("pass") as process:
            await process.wait()
            with pytest.raises(OSError):
                for _ in range(50):
                    await process.send("x" * 100_000)

    @pytest.mark.asyncio
    async def test_a_process_spawned_without_input_takes_none(self) -> None:
        async with spawn("pass") as process:
            with pytest.raises(BrokenPipeError):
                await process.send("x")

    @pytest.mark.asyncio
    async def test_an_interactive_process_is_stopped_with_its_group_on_leaving(self) -> None:
        async with _interactive(_ECHO_UPPER) as process:
            pid = process._process.pid
            await process.send("alive")

        assert process.returncode is not None
        assert process.killed_by_us is True
        assert not _alive(pid)

    @pytest.mark.asyncio
    async def test_initial_text_and_interactive_input_are_exclusive(self) -> None:
        with pytest.raises(ValueError, match="takes no initial stdin text"):
            async with spawn_managed_process(
                python_argv("pass"), env=ENV, cwd=os.getcwd(), stdin_text="x", interactive=True
            ):
                pass
