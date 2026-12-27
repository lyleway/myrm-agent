"""The line a terminal echoes of text the model typed without finishing it ends before the job's own output.

The terminal echoes typed text at once, so the next thing the job prints would continue that line, and a digest the job
prints would read as one long token that credential redaction hides. The reader that carries the job's output ends the
echoed line first, and only when the open end of the output is exactly what was typed.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.code_execution.executors.local._background_pty_spawn import (
    _EOT_ECHO,
    _LINE_END_BYTES,
    _EchoSeparatedReader,
    _PtyProcessWrapper,
    try_spawn_background_pty,
)
from myrm_agent_harness.utils import os_compat

_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pseudo-terminals")
_TWO_EOT_ECHOES = _EOT_ECHO * 2
_STREAM_LIMIT = 1024 * 1024
_NOTHING_MORE_S = 0.01
_WAIT_S = 10

# What the reader hands out when the model typed ``typed`` and the terminal and the job then wrote ``reads`` one after another.
_LINE_ENDED = {
    "the job's output follows the echo": (b"HALF", [b"HALF", b"DIGEST_1\r\n"], b"HALF\nDIGEST_1\r\n"),
    "the echo follows a prompt": (b"print(1)", [b">>> ", b"print(1)", b"1\r\n"], b">>> print(1)\n1\r\n"),
    "the echo arrives in two reads": (b"HALF_xyz", [b"HALF_", b"xyz", b"DIGEST\r\n"], b"HALF_xyz\nDIGEST\r\n"),
    "the echo of the EOTs came in a read of its own": (
        b"HALF",
        [b"HALF", _TWO_EOT_ECHOES, b"DIGEST_1\r\n"],
        b"HALF" + _TWO_EOT_ECHOES + b"\nDIGEST_1\r\n",
    ),
    "the echo of the EOTs leads the read of the output": (
        b"HALF",
        [b"HALF", _TWO_EOT_ECHOES + b"DIGEST_1\r\n"],
        b"HALF" + _TWO_EOT_ECHOES + b"\nDIGEST_1\r\n",
    ),
    "the output arrives in pieces": (b"HALF", [b"HALF", b"DIG", b"EST\r\n"], b"HALF\nDIGEST\r\n"),
    "a long line comes before the echo": (
        b"HALF",
        [b"z" * 10000, b"HALF", b"DIGEST\r\n"],
        b"z" * 10000 + b"HALF\nDIGEST\r\n",
    ),
    "the echo is longer than the end that is kept": (
        b"a" * _LINE_END_BYTES,
        [b"a" * (_LINE_END_BYTES + 900), b"DIGEST\r\n"],
        b"a" * (_LINE_END_BYTES + 900) + b"\nDIGEST\r\n",
    ),
    "the line is long and ended before the echo": (
        b"HALF",
        [b"z" * 10000 + b"\r\n" + b"HALF", b"DIGEST\r\n"],
        b"z" * 10000 + b"\r\nHALF\nDIGEST\r\n",
    ),
}
_LEFT_ALONE = {
    "nothing was typed": (b"", [b"abc", b"def\r\n"]),
    "the typed line was finished": (b"", [b"hello\r\n", b"DIGEST\r\n"]),
    "a return follows, as a progress line redraws itself": (b"HALF", [b"HALF", b"\rDIGEST\r\n"]),
    "a line end follows": (b"HALF", [b"HALF", b"\r\nDIGEST\r\n"]),
    "an escape sequence follows": (b"HALF", [b"HALF", b"\x1b[KDIGEST\r\n"]),
    "only the echo of the EOTs follows": (b"HALF", [b"HALF", _TWO_EOT_ECHOES]),
    "the job did not echo": (b"secret", [b"Password: ", b"ok\r\n"]),
    "the terminal showed the text another way": (b"a\x03b", [b"a^Cb", b"DIGEST\r\n"]),
    "the open line is not what was typed": (b"HALF", [b"OTHER", b"DIGEST\r\n"]),
    "the echo and the output came in one read": (b"HALF", [b"HALFDIGEST\r\n"]),
}


async def _handed_out(typed: bytes, reads: list[bytes]) -> bytes:
    """Everything ``read`` returns for ``reads``, each one written to the stream after the one before it was read."""
    reader = _EchoSeparatedReader(limit=_STREAM_LIMIT)
    reader.follow_typing(lambda: typed)
    handed_out = b""
    for data in reads:
        reader.feed_data(data)
        handed_out += await reader.read(65536)
        # A line end that went out ahead of the output leaves the output itself for the next read; with none, nothing is left.
        with suppress(TimeoutError):
            handed_out += await asyncio.wait_for(reader.read(65536), timeout=_NOTHING_MORE_S)
    return handed_out


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(_LINE_ENDED))
async def test_the_line_the_terminal_echoed_ends_before_the_output_of_the_job(case: str) -> None:
    typed, reads, expected = _LINE_ENDED[case]

    assert await _handed_out(typed, reads) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("case", list(_LEFT_ALONE))
async def test_output_that_is_not_the_job_continuing_the_echo_is_left_as_it_was(case: str) -> None:
    typed, reads = _LEFT_ALONE[case]

    assert await _handed_out(typed, reads) == b"".join(reads)


@pytest.mark.asyncio
async def test_a_read_never_hands_out_more_than_it_was_asked_for() -> None:
    reader = _EchoSeparatedReader(limit=_STREAM_LIMIT)
    reader.follow_typing(lambda: b"HALF")
    reader.feed_data(b"HALF")
    assert await reader.read(4) == b"HALF"
    reader.feed_data(b"DIGEST_1\r\n")

    pieces: list[bytes] = []
    while len(b"".join(pieces)) < len(b"\nDIGEST_1\r\n"):
        pieces.append(await reader.read(3))

    assert max(len(piece) for piece in pieces) <= 3
    assert b"".join(pieces) == b"\nDIGEST_1\r\n"


@asynccontextmanager
async def _running(command: list[str]) -> AsyncIterator[_PtyProcessWrapper]:
    """A job on a pseudo-terminal, stopped when the block ends however it ends."""
    process = await try_spawn_background_pty(
        full_cmd_array=command,
        effective_cwd=None,
        env={"PATH": os.environ.get("PATH", os.defpath)},
        preexec_fn=None,
        process_group_kwargs=os_compat.get_process_group_kwargs(),
    )
    assert isinstance(process, _PtyProcessWrapper)
    try:
        yield process
    finally:
        with suppress(OSError):
            process.kill()


def _waits_for(flag: Path) -> str:
    return f"until [ -e {shlex.quote(str(flag))} ]; do sleep 0.02; done"


async def _printed_until(process: _PtyProcessWrapper, text: bytes) -> bytes:
    """What the job printed up to the read that held ``text``: the echo of the typing has been read when this returns."""
    printed = b""
    while text not in printed:
        chunk = await asyncio.wait_for(process.stdout.read(65536), timeout=_WAIT_S)
        assert chunk, f"the output ended before {text!r} was printed: {printed!r}"
        printed += chunk
    return printed


async def _printed_to_the_end(process: _PtyProcessWrapper, printed: bytes) -> bytes:
    """``printed`` and the rest of the job's output as one text, the terminal's returns and the echo of the EOTs removed."""
    while chunk := await asyncio.wait_for(process.stdout.read(65536), timeout=_WAIT_S):
        printed += chunk
    return printed.replace(_EOT_ECHO, b"").replace(b"\r\n", b"\n")


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_job_that_prints_after_a_half_line_was_typed_starts_its_output_on_a_line_of_its_own(
    tmp_path: Path,
) -> None:
    go = tmp_path / "go"
    async with _running(["/bin/sh", "-c", f"{_waits_for(go)}; echo DIGEST_ab12"]) as process:
        process.stdin.write(b"HALF_ab")
        echoed = await _printed_until(process, b"HALF_ab")
        go.touch()

        assert await _printed_to_the_end(process, echoed) == b"HALF_ab\nDIGEST_ab12\n"


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_job_that_reads_its_input_to_the_end_reports_on_its_own_line_after_a_half_line_and_a_close() -> None:
    reads_to_the_end = "import sys; print('DIGEST_' + str(len(sys.stdin.buffer.read())))"
    async with _running([sys.executable, "-c", reads_to_the_end]) as process:
        process.stdin.write(b"HALF_ab")
        echoed = await _printed_until(process, b"HALF_ab")
        process.stdin.close()

        assert await _printed_to_the_end(process, echoed) == b"HALF_ab\nDIGEST_7\n"


@_POSIX_ONLY
@pytest.mark.asyncio
async def test_a_job_that_turned_the_echo_off_gets_no_line_end(tmp_path: Path) -> None:
    go = tmp_path / "go"
    async with _running(["/bin/sh", "-c", f"stty -echo; echo ready; {_waits_for(go)}; echo DIGEST_ab12"]) as process:
        assert (await asyncio.wait_for(process.stdout.readline(), timeout=_WAIT_S)).strip() == b"ready"
        process.stdin.write(b"HALF_ab")
        go.touch()

        assert await _printed_to_the_end(process, b"") == b"DIGEST_ab12\n"
