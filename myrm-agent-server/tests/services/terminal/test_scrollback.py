"""The scrollback keeps the latest output and never replays half a line or half a character."""

from __future__ import annotations

from app.services.terminal.scrollback import Scrollback


def test_output_below_the_limit_is_kept_whole() -> None:
    scrollback = Scrollback(100)
    scrollback.append(b"one\n")
    scrollback.append(b"two\n")

    assert scrollback.snapshot() == b"one\ntwo\n"


def test_nothing_is_replayed_before_any_output() -> None:
    assert Scrollback(100).snapshot() == b""


def test_the_oldest_output_is_dropped_and_the_replay_starts_at_a_line() -> None:
    scrollback = Scrollback(20)
    for line in (b"first\n", b"second\n", b"third\n", b"fourth\n"):
        scrollback.append(line)

    # "first\n" went. What is held may begin inside a line the dropped output started, so the replay begins after the
    # first line break: "second\n" is skipped even though it is whole.
    assert scrollback.snapshot() == b"third\nfourth\n"


def test_a_replay_that_starts_inside_a_line_is_cut_to_the_next_line() -> None:
    scrollback = Scrollback(10)
    scrollback.append(b"abcdef")
    scrollback.append(b"ghi\nxyz\n")

    assert scrollback.snapshot() == b"xyz\n"


def test_a_cut_replay_with_no_line_break_does_not_start_inside_a_character() -> None:
    scrollback = Scrollback(5)
    scrollback.append("你好".encode())  # six bytes: the cut falls inside the first character

    snapshot = scrollback.snapshot()

    assert snapshot == "好".encode()
    snapshot.decode("utf-8")


def test_one_chunk_larger_than_the_limit_keeps_its_tail() -> None:
    scrollback = Scrollback(8)
    scrollback.append(b"x" * 100 + b"\nlast\n")

    assert scrollback.snapshot() == b"last\n"


def test_a_chunk_that_fills_the_limit_exactly_is_not_a_cut() -> None:
    scrollback = Scrollback(6)
    scrollback.append(b"abc\nde")

    assert scrollback.snapshot() == b"abc\nde"


def test_a_chunk_that_fills_the_limit_after_other_output_drops_that_output() -> None:
    scrollback = Scrollback(6)
    scrollback.append(b"zz")
    scrollback.append(b"abc\nde")

    assert scrollback.snapshot() == b"de"


def test_the_held_bytes_stay_within_the_limit_over_a_long_run() -> None:
    scrollback = Scrollback(64)
    for index in range(1000):
        scrollback.append(f"line {index}\n".encode())

    snapshot = scrollback.snapshot()

    assert len(snapshot) <= 64
    assert snapshot.endswith(b"line 999\n")
    assert snapshot.startswith(b"line ")
