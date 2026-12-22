"""What the PTY stdin writer remembers about the line being typed, and what ``close`` sends because of it.

A terminal in canonical mode hands a reader an unfinished line on the first end-of-input and ends the input only on a
second one met at the start of a line. The writer therefore has to know whether the last thing written finished its
line. These tests pin that record against a stand-in for ``os``, where the writes it makes can be counted exactly.
"""

from __future__ import annotations

import errno

import pytest

from myrm_agent_harness.toolkits.code_execution.executors.local import _background_pty_spawn as pty_spawn
from myrm_agent_harness.toolkits.code_execution.executors.local._background_pty_spawn import _PtyStdinWriter

_EOT = b"\x04"


class _SpyOs:
    """Stands in for ``os`` inside the PTY spawn module: records what the master takes, and can refuse or cut a write."""

    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.refuse_next_write = False
        self.take_at_most: int | None = None

    def write(self, fd: int, data: bytes) -> int:
        if self.refuse_next_write:
            self.refuse_next_write = False
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        taken = data if self.take_at_most is None else data[: self.take_at_most]
        self.writes.append(taken)
        return len(taken)


@pytest.fixture
def master_writes(monkeypatch: pytest.MonkeyPatch) -> _SpyOs:
    spy = _SpyOs()
    monkeypatch.setattr(pty_spawn, "os", spy)
    return spy


@pytest.mark.parametrize(
    ("written", "eots"),
    [
        ([], 1),
        ([b"hello"], 2),
        ([b"hello\n"], 1),
        ([b"hello\r"], 1),
        ([b"a\n", b"b"], 2),
        ([b"ab", b"cd\n"], 1),
        ([b"ab\n", b""], 1),
        ([b"ab", b""], 2),
    ],
    ids=[
        "nothing-written",
        "half-line",
        "newline-ended",
        "return-ended",
        "half-line-after-a-line",
        "line-finished-by-a-later-write",
        "empty-write-after-a-line",
        "empty-write-after-a-half-line",
    ],
)
def test_pty_stdin_writer_close_sends_both_eots_in_one_write_only_after_an_unfinished_line(
    master_writes: _SpyOs, written: list[bytes], eots: int
) -> None:
    """A terminal in canonical mode delivers an unfinished line on the first EOT and ends the input on the second."""
    writer = _PtyStdinWriter(7)
    for data in written:
        writer.write(data)

    writer.close()

    assert master_writes.writes == [*written, _EOT * eots]


@pytest.mark.parametrize(
    ("written", "unfinished"),
    [
        ([], b""),
        ([b"hello"], b"hello"),
        ([b"hello\n"], b""),
        ([b"hello\r"], b""),
        ([b"a\nb"], b"b"),
        ([b"ab", b"cd"], b"abcd"),
        ([b"ab", b"cd\r\n"], b""),
        ([b"ab\r\ncd", b""], b"cd"),
        ([b"x" * 5000], b"x" * 4096),
    ],
    ids=[
        "nothing-written",
        "half-line",
        "newline-ended",
        "return-ended",
        "half-line-after-a-line",
        "half-line-in-two-writes",
        "line-finished-by-a-later-write",
        "empty-write-after-a-half-line",
        "only-the-end-of-a-long-line",
    ],
)
def test_pty_stdin_writer_keeps_the_end_of_the_unfinished_line_it_was_sent(
    master_writes: _SpyOs, written: list[bytes], unfinished: bytes
) -> None:
    writer = _PtyStdinWriter(7)
    for data in written:
        writer.write(data)

    assert writer.unfinished_line() == unfinished


def test_pty_stdin_writer_counts_only_what_the_terminal_took_as_the_unfinished_line(master_writes: _SpyOs) -> None:
    writer = _PtyStdinWriter(7)
    master_writes.take_at_most = 3

    writer.write(b"abcdef")

    assert writer.unfinished_line() == b"abc"


def test_pty_stdin_writer_does_not_count_a_refused_write_as_an_unfinished_line(master_writes: _SpyOs) -> None:
    writer = _PtyStdinWriter(7)
    master_writes.refuse_next_write = True

    with pytest.raises(BlockingIOError):
        writer.write(b"half")
    writer.close()

    assert master_writes.writes == [_EOT]
