"""``spawn_managed_process`` against real subprocesses: the lines a run's output arrives as, its stderr, and the idle
ticks of a silent CLI."""

from __future__ import annotations

import asyncio
import sys

import pytest

from myrm_agent_harness.toolkits.acp.runtime import process as process_module

from ._process_helpers import collect, spawn

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups and signals")


class TestLines:
    @pytest.mark.asyncio
    async def test_lines_arrive_without_blanks_and_the_exit_code_is_reported(self) -> None:
        async with spawn("print('one'); print(); print('  two  ')") as process:
            lines = await collect(process)
            code = await process.wait()

        assert lines == ["one", "two"]
        assert code == 0
        assert process.returncode == 0
        assert process.killed_by_us is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("size", [100_000, 3_000_000])
    async def test_a_single_line_far_beyond_the_default_stream_limit_arrives_intact(self, size: int) -> None:
        """A tool result can be a whole file on one NDJSON line, far beyond asyncio's 64 KiB default stream limit."""
        async with spawn(f"print('x' * {size})") as process:
            lines = await collect(process)

        assert [len(line) for line in lines] == [size]

    @pytest.mark.asyncio
    async def test_the_prompt_reaches_stdin(self) -> None:
        async with spawn("import sys; print(sys.stdin.read().strip())", stdin_text="hello prompt") as process:
            lines = await collect(process)

        assert lines == ["hello prompt"]

    @pytest.mark.asyncio
    async def test_a_process_that_leaves_before_reading_its_prompt_is_not_an_error(self) -> None:
        async with spawn("pass", stdin_text="x" * 2_000_000) as process:
            assert await collect(process) == []
            assert await process.wait() == 0

    @pytest.mark.asyncio
    async def test_undecodable_bytes_are_replaced(self) -> None:
        async with spawn("import sys; sys.stdout.buffer.write(b'bad \\xff byte\\n')") as process:
            lines = await collect(process)

        assert lines == ["bad \ufffd byte"]


class TestStderr:
    @pytest.mark.asyncio
    async def test_stderr_is_collected_for_the_verdict(self) -> None:
        async with spawn("import sys; sys.stderr.write('boom\\n'); sys.exit(2)") as process:
            await collect(process)
            code = await process.wait()

        assert code == 2
        assert process.stderr_text == "boom"

    @pytest.mark.asyncio
    async def test_only_the_tail_of_a_flood_is_kept(self) -> None:
        code = "import sys; sys.stderr.write('a' * 100000 + 'THE-END')"
        async with spawn(code) as process:
            await collect(process)
            await process.wait()

        assert len(process.stderr_text) <= 8 * 1024
        assert process.stderr_text.endswith("THE-END")

    @pytest.mark.asyncio
    async def test_a_grandchild_holding_stderr_open_does_not_hold_the_turn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(process_module, "_STDERR_DRAIN_SECONDS", 0.3)
        code = """
            import subprocess, sys
            subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL)
            print("parent done", flush=True)
        """
        async with spawn(code) as process:
            await collect(process)
            async with asyncio.timeout(5):
                assert await process.wait() == 0

    @pytest.mark.asyncio
    async def test_waiting_before_the_exit_is_not_held_by_a_grandchild_either(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``wait()`` is already pending while the CLI is alive: asyncio would keep it pending until the grandchild ends."""
        monkeypatch.setattr(process_module, "_STDERR_DRAIN_SECONDS", 0.3)
        code = """
            import subprocess, time
            subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL)
            time.sleep(0.5)
        """
        async with spawn(code) as process:
            async with asyncio.timeout(5):
                assert await process.wait() == 0


class TestIdleTicks:
    @pytest.mark.asyncio
    async def test_a_silent_cli_ticks_and_its_lines_arrive_in_order(self) -> None:
        code = """
            import sys, time
            print("first", flush=True)
            time.sleep(0.5)
            print("second", flush=True)
        """
        async with spawn(code) as process:
            items = [item async for item in process.lines(idle_tick=0.1)]

        assert [item for item in items if item is not None] == ["first", "second"]
        first, second = items.index("first"), items.index("second")
        assert items[first + 1 : second].count(None) >= 2

    @pytest.mark.asyncio
    async def test_a_tick_in_the_middle_of_a_line_does_not_split_it(self) -> None:
        code = """
            import sys, time
            sys.stdout.write("half of a ")
            sys.stdout.flush()
            time.sleep(0.5)
            sys.stdout.write("line\\n")
            sys.stdout.flush()
        """
        async with spawn(code) as process:
            items = [item async for item in process.lines(idle_tick=0.1)]

        assert [item for item in items if item is not None] == ["half of a line"]
        assert items.count(None) >= 2

    @pytest.mark.asyncio
    async def test_without_a_tick_a_silent_cli_just_takes_its_time(self) -> None:
        code = """
            import time
            time.sleep(0.3)
            print("late", flush=True)
        """
        async with spawn(code) as process:
            items = [item async for item in process.lines()]

        assert items == ["late"]
