"""The workspace-file read is bounded by the per-file inline budget, whatever the file's size or line length.

[INPUT]
- app.services.agent.params.mention (POS: mention handlers and budget constants)

[OUTPUT]
- Differential checks of the bounded line reader against the whole-file reference, the budget boundaries of the
  workspace-file fragment, and the proof that the read runs off the event loop thread

[POS]
A workspace file has no size limit of its own, so the reader stops one character past the budget. These tests pin that
the stop never changes what a fitting selection reads, that the boundary falls where the byte budget does, and that
memory stays flat for a huge file and for a single huge line.
"""

from __future__ import annotations

import random
import threading
import tracemalloc
from pathlib import Path

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention import MentionContext
from app.services.agent.params.mention.references import workspace_file as mention_workspace_file
from app.services.agent.params.models import MentionReferenceRequest

_BUDGET = mention._MENTION_MAX_INLINE_BYTES
# The files below are 4 MB and more; a read that holds them whole peaks at their size, a bounded one at a few pieces.
_FLAT_PEAK_BYTES = 1024 * 1024
_PIECES = ["a", "bc", "é", "中", "😀", "\n", "\n", "\r\n", "\r", " ", "\u2028", "x" * 9, "\ufeff"]
_LIMITS = [0, 1, 2, 5, 7, 64]
# One-character pieces put a boundary between any two characters; the larger sizes put it in the middle of a line.
_PIECE_SIZES = [1, 2, 3, 7, 64, mention_workspace_file._READ_PIECE_CHARS]


@pytest.fixture(params=_PIECE_SIZES, ids=lambda size: f"piece-{size}")
def piece_chars(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> int:
    size: int = request.param
    monkeypatch.setattr(mention_workspace_file, "_READ_PIECE_CHARS", size)
    return size


def _whole_file_read(path: Path, start_line: int | None, end_line: int | None) -> str:
    """The unbounded reader: read everything, then slice."""
    with open(path, encoding="utf-8", errors="replace") as f:
        if start_line is None:
            return f.read()
        lines = f.readlines()
        end = min(len(lines), end_line) if end_line else len(lines)
        return "".join(lines[max(0, start_line - 1) : end])


def _random_file(rng: random.Random, path: Path) -> int:
    """Write a file of mixed line endings, multi-byte characters and invalid bytes; return its line count bound."""
    chunks: list[bytes] = []
    for _ in range(rng.randint(0, 60)):
        piece = rng.choice(_PIECES)
        chunks.append(piece.encode("utf-8"))
        if rng.random() < 0.05:
            chunks.append(b"\xff")
    path.write_bytes(b"".join(chunks))
    return len(chunks)


def _random_query(rng: random.Random, line_bound: int) -> tuple[int | None, int | None]:
    start = rng.choice([None, 0, 1, rng.randint(1, line_bound + 2)])
    end = rng.choice([None, 0, 1, rng.randint(1, line_bound + 3)])
    return start, end


def test_a_bounded_read_is_the_prefix_the_whole_file_read_would_give(tmp_path: Path, piece_chars: int) -> None:
    rng = random.Random(20261220 + piece_chars)
    path = tmp_path / "sample.txt"
    for case in range(120):
        line_bound = _random_file(rng, path)
        for _ in range(10):
            start, end = _random_query(rng, line_bound)
            expected = _whole_file_read(path, start, end)
            where = f"case {case}, lines {start}-{end}"
            assert mention._read_file_lines(str(path), start, end) == expected, where
            for limit in _LIMITS:
                assert mention._read_file_lines(str(path), start, end, limit) == expected[: limit + 1], f"{where}, limit {limit}"


@pytest.mark.parametrize(
    ("text", "start", "end", "expected"),
    [
        ("", None, None, ""),
        ("", 1, 3, ""),
        ("only", 1, 1, "only"),
        ("a\nb\nc", 2, 2, "b\n"),
        ("a\nb\nc", 3, None, "c"),
        ("a\nb\nc", 2, 0, "b\nc"),
        ("a\nb\nc", 9, 12, ""),
        ("a\nb\nc", 3, 2, ""),
        ("a\r\nb\r\nc", 2, 2, "b\n"),
        ("a\rb\rc", 2, 3, "b\nc"),
    ],
)
def test_the_selected_lines_are_what_the_whole_file_reader_selects(
    tmp_path: Path, piece_chars: int, text: str, start: int, end: int | None, expected: str
) -> None:
    path = tmp_path / "lines.txt"
    path.write_bytes(text.encode("utf-8"))

    assert mention._read_file_lines(str(path), start, end) == expected
    assert mention._read_file_lines(str(path), start, end, 1) == expected[:2]


def test_a_line_ending_that_straddles_a_piece_boundary_changes_neither_lines_nor_content(
    tmp_path: Path, piece_chars: int
) -> None:
    path = tmp_path / "crlf.txt"
    path.write_bytes(b"ab\r\ncd\r\nef\rgh\n")

    for start in range(1, 6):
        for end in range(start, 6):
            expected = _whole_file_read(path, start, end)
            assert mention._read_file_lines(str(path), start, end) == expected
            assert mention._read_file_lines(str(path), start, end, 3) == expected[:4]


@pytest.mark.parametrize(("start", "end"), [(None, None), (1, 1), (1, None)])
def test_a_selection_of_exactly_the_limit_fits_and_one_more_character_does_not(
    tmp_path: Path, start: int | None, end: int | None
) -> None:
    path = tmp_path / "edge.txt"
    path.write_text("x" * 11, encoding="utf-8")

    fits = mention._read_file_lines(str(path), start, end, 11)
    overflows = mention._read_file_lines(str(path), start, end, 10)

    assert (len(fits), len(overflows)) == (11, 11)
    assert len(fits) <= 11
    assert len(overflows) > 10


def test_a_single_huge_line_is_never_held_whole(tmp_path: Path) -> None:
    path = tmp_path / "one_line.txt"
    path.write_text("x" * 4_000_000 + "\ntail", encoding="utf-8")

    tracemalloc.start()
    try:
        head = mention._read_file_lines(str(path), 1, 1, 1000)
        after_it = mention._read_file_lines(str(path), 2, 2, 1000)
        whole = mention._read_file_lines(str(path), None, None, 1000)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert (len(head), after_it, len(whole)) == (1001, "tail", 1001)
    assert peak < _FLAT_PEAK_BYTES


def test_a_range_deep_in_a_huge_file_costs_the_range_not_the_file(tmp_path: Path) -> None:
    path = tmp_path / "many_lines.txt"
    path.write_text("".join(f"line {i}\n" for i in range(200_000)), encoding="utf-8")

    tracemalloc.start()
    try:
        selected = mention._read_file_lines(str(path), 150_001, 150_002, _BUDGET)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert selected == "line 150000\nline 150001\n"
    assert peak < _FLAT_PEAK_BYTES


def test_a_file_at_the_budget_is_inlined(tmp_path: Path) -> None:
    path = tmp_path / "exact.txt"
    path.write_text("x" * _BUDGET, encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "exact.txt", None, None, 0)

    assert consumed == _BUDGET
    assert 'type="text"' in part


def test_a_file_one_character_past_the_budget_is_named_over_it(tmp_path: Path) -> None:
    path = tmp_path / "big.txt"
    path.write_text("x" * (_BUDGET + 1), encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "big.txt", None, None, 0)

    assert "Content too large to inline (over 100.0KB)" in part
    assert consumed == 0


def test_multibyte_text_under_the_character_budget_but_over_the_byte_budget_keeps_its_real_size(tmp_path: Path) -> None:
    path = tmp_path / "cjk.txt"
    path.write_text("中" * 40_000, encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "cjk.txt", None, None, 0)

    assert "Content too large to inline (117.2KB)" in part
    assert consumed == 0


def test_a_small_range_of_a_file_far_over_the_budget_is_inlined(tmp_path: Path) -> None:
    path = tmp_path / "log.txt"
    path.write_text("".join(f"row {i:06d}\n" for i in range(100_000)), encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "log.txt", 10, 11, 0)

    assert 'type="text lines 10-11"' in part
    assert "row 000009\nrow 000010\n" in part
    assert consumed == len("row 000009\nrow 000010\n")


def test_a_range_longer_than_the_budget_is_named_over_it(tmp_path: Path) -> None:
    path = tmp_path / "log.txt"
    path.write_text("".join(f"row {i:06d}\n" for i in range(100_000)), encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "log.txt", 5, None, 0)

    assert "Content too large to inline (over 100.0KB)" in part
    assert consumed == 0


def test_a_fitting_file_past_the_total_budget_keeps_its_real_size(tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("x" * 2048, encoding="utf-8")

    part, consumed = mention._workspace_file_part(str(path), "note.txt", None, None, mention._MENTION_MAX_TOTAL_BYTES)

    assert "Content too large to inline (2.0KB)" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_the_file_fragment_is_built_off_the_event_loop_thread(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    threads: list[int] = []

    def _record(*args: object) -> tuple[str, int]:
        threads.append(threading.get_ident())
        return "<part/>", 7

    monkeypatch.setattr(mention_workspace_file, "_workspace_file_part", _record)
    context = MentionContext(workspace_real=str(tmp_path))

    await mention_workspace_file.workspace_file_part(
        MentionReferenceRequest(type="workspace_file", path="a.txt", label="@a.txt"), context
    )

    assert threads
    assert threads[0] != threading.get_ident()
    assert context.parts == ["<part/>"]
    assert context.total_bytes == 7
