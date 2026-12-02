"""What ExecutionStreamBuffer hands back: the whole output while it fits, head and tail with the middle counted beyond.

Covers:
- The exit code between the two markers is read; marker lines that came back as text, not as printed output, fail the boundary
- An output that fits ``max_chars`` comes back exactly: no notice splits it where the head ends, and ``truncated`` is False
- An output beyond it keeps its head and tail, and one notice counts exactly the characters dropped between them
- The result, notice included, fits ``max_chars``, so the cut that ``ExecutionResult`` makes of stdout leaves it alone
- ``reserve`` keeps room for text the caller appends to a cut output, and costs an output that fits nothing
- A head that ends inside a private key is closed, so the redaction after the cut leaves the notice and the tail;
  a tail that goes on inside the same key leaves the head to the redaction, which pairs it with the end marker
- A tail that ends inside a private key is closed within the room ``reserve`` keeps, so the text the caller appends
  to a cut output is not masked as the rest of that key
"""

from __future__ import annotations

import re

import pytest

from myrm_agent_harness.core.security.redact import redact_sensitive_text
from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import MAX_OUTPUT_CHARS
from myrm_agent_harness.toolkits.code_execution.session.stream_buffer import ExecutionStreamBuffer
from tests.support.fake_secrets import key_body_lines

_EXIT_MARKER = "EXIT_MARKER"
_END_MARKER = "END_MARKER"
_NOTICE = re.compile(
    r"\n\n\[System Warning: The middle (\d+) characters of output were truncated to prevent memory overflow\]\n\n"
)
_CHUNK_BYTES = 8192
_BEGIN = "-----BEGIN RSA PRIVATE KEY-----"
_END = "-----END RSA PRIVATE KEY-----"
_REDACTED = "...redacted..."
_BODY_LINE = key_body_lines(64, 64, seed=3)[0]


def _text(chars: int) -> str:
    """``chars`` characters in which every position reads differently, so a kept part can be placed in the whole."""
    return "".join(f"{index:07d}\n" for index in range(chars // 8 + 1))[:chars]


def _filled(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> ExecutionStreamBuffer:
    buffer = ExecutionStreamBuffer(max_chars=max_chars)
    data = text.encode("utf-8")
    for start in range(0, len(data), _CHUNK_BYTES):
        buffer.process_bytes(data[start : start + _CHUNK_BYTES], _EXIT_MARKER, _END_MARKER)
    return buffer


def _parts(output: str) -> tuple[str, int, str]:
    """The head, the dropped count the notice states, and the tail of a cut output."""
    notice = _NOTICE.search(output)
    assert notice is not None, "a cut output carries the notice"
    assert len(_NOTICE.findall(output)) == 1
    return output[: notice.start()], int(notice[1]), output[notice.end() :]


class TestOutputThatFits:
    def test_output_beyond_the_head_comes_back_exactly(self) -> None:
        text = _text(150_000)
        buffer = _filled(text)

        assert buffer.get_final_output() == text
        assert not buffer.truncated

    def test_output_of_exactly_max_chars_comes_back_exactly(self) -> None:
        text = _text(MAX_OUTPUT_CHARS)
        buffer = _filled(text)

        assert buffer.get_final_output() == text
        assert not buffer.truncated

    def test_output_within_the_head_comes_back_exactly(self) -> None:
        text = _text(1000)
        buffer = _filled(text)

        assert buffer.get_final_output() == text
        assert not buffer.truncated


class TestOutputBeyondMaxChars:
    def test_head_and_tail_are_kept_and_the_middle_is_counted_exactly(self) -> None:
        text = _text(500_000)
        buffer = _filled(text)

        output = buffer.get_final_output()
        head, dropped, tail = _parts(output)

        assert buffer.truncated
        assert head and tail
        assert text.startswith(head)
        assert text.endswith(tail)
        assert len(head) + dropped + len(tail) == len(text)

    @pytest.mark.parametrize(
        "chars",
        [MAX_OUTPUT_CHARS + 1, MAX_OUTPUT_CHARS + 9_890, 300_000, 1_100_000],
        ids=["one-beyond", "count-grows-a-digit", "six-digit-count", "seven-digit-count"],
    )
    def test_the_result_fits_max_chars_and_counts_exactly_at_every_size(self, chars: int) -> None:
        # The notice is a digit longer for a larger count: the room set aside for it must cover every size.
        text = _text(chars)
        buffer = _filled(text)

        output = buffer.get_final_output()
        head, dropped, tail = _parts(output)

        assert buffer.truncated
        assert len(output) <= MAX_OUTPUT_CHARS
        assert len(head) + dropped + len(tail) == len(text)


class TestReserve:
    def test_room_is_kept_for_what_the_caller_appends(self) -> None:
        text = _text(500_000)
        buffer = _filled(text)

        output = buffer.get_final_output(reserve=500)
        head, dropped, tail = _parts(output)

        assert len(output) + 500 <= MAX_OUTPUT_CHARS
        assert text.startswith(head)
        assert text.endswith(tail)
        assert len(head) + dropped + len(tail) == len(text)

    def test_an_output_that_fits_gives_nothing_up_for_it(self) -> None:
        # The caller appends its text to a cut output only, so an output that fits needs no room.
        text = _text(MAX_OUTPUT_CHARS - 100)
        buffer = _filled(text)

        assert buffer.get_final_output(reserve=500) == text
        assert not buffer.truncated


class TestCapTooSmallForTheNotice:
    def test_the_head_is_kept_and_every_character_is_still_counted(self) -> None:
        text = _text(1000)
        buffer = _filled(text, max_chars=100)

        head, dropped, tail = _parts(buffer.get_final_output())

        assert text.startswith(head)
        assert text.endswith(tail)
        assert len(head) + dropped + len(tail) == len(text)


class TestExitMarkers:
    def test_the_exit_code_between_the_markers_is_read(self) -> None:
        buffer = ExecutionStreamBuffer()

        text = buffer.process_bytes(f"out\n{_EXIT_MARKER}7\n{_END_MARKER}\n".encode(), _EXIT_MARKER, _END_MARKER)

        assert text == "out\n"
        assert buffer.done
        assert buffer.exit_code == 7
        assert not buffer.parse_failed

    def test_marker_lines_that_came_back_as_text_fail_the_boundary(self) -> None:
        # What a command that took the marker commands off the session's pipe would print back.
        echoed = f"echo '{_EXIT_MARKER}'\"$__myrm_rc__\"\necho '{_END_MARKER}'\n"
        buffer = ExecutionStreamBuffer()

        buffer.process_bytes(echoed.encode(), _EXIT_MARKER, _END_MARKER)

        assert buffer.done
        assert buffer.parse_failed
        assert buffer.exit_code == 1


class TestAKeyAtTheCutOfTheHead:
    _MAX_CHARS = 4_000
    _HEAD_CHARS = 1_200

    def _stream(self, key_lines: int, before: int = 1_000, after: int = 20_000) -> tuple[str, list[str]]:
        """A text with a key of ``key_lines`` lines that starts ``before`` characters in, and ``after`` characters behind it."""
        body = key_body_lines(key_lines * 64, 64, seed=key_lines)
        key = "\n".join([_BEGIN, *body, _END]) + "\n"
        return _text(before) + key + _text(after), body

    def test_a_head_that_ends_inside_the_key_is_closed_and_the_notice_and_tail_survive_the_redaction(self) -> None:
        text, body = self._stream(key_lines=30)
        buffer = _filled(text, self._MAX_CHARS)

        output = buffer.get_final_output()
        head, dropped, tail = _parts(output)

        assert head.endswith(f"{_BEGIN}\n{_REDACTED}\n{_END}")
        assert not any(line in output for line in body)
        assert text.endswith(tail)
        assert self._HEAD_CHARS + dropped + len(tail) == len(text)
        assert len(output) <= self._MAX_CHARS
        assert redact_sensitive_text(output) == output

    def test_the_room_the_closing_takes_is_kept_free_of_the_tail(self) -> None:
        # The head ends nine characters behind the header, so closing it makes the head longer.
        text, _ = self._stream(key_lines=30, before=self._HEAD_CHARS - len(_BEGIN) - 10)
        buffer = _filled(text, self._MAX_CHARS)

        output = buffer.get_final_output(reserve=500)
        head, _, _ = _parts(output)

        assert len(head) > self._HEAD_CHARS
        assert len(output) + 500 <= self._MAX_CHARS

    def test_a_tail_that_goes_on_inside_the_key_leaves_the_head_to_the_redaction(self) -> None:
        # The key reaches from before the head ends to behind where the tail starts, so one pairing masks all of it.
        text, body = self._stream(key_lines=40, after=600)
        buffer = _filled(text, self._MAX_CHARS)

        output = buffer.get_final_output()
        head, _, tail = _parts(output)

        assert _REDACTED not in head
        assert _END in tail
        assert any(line in output for line in body)

        shown = redact_sensitive_text(output)

        assert not any(line in shown for line in body)
        assert shown.endswith(text[-200:])

    def test_an_output_that_fits_comes_back_as_it_is_even_when_it_stops_inside_a_key(self) -> None:
        body = key_body_lines(5 * 64, 64, seed=5)
        text = "\n".join(["done", _BEGIN, *body])
        buffer = _filled(text, self._MAX_CHARS)

        assert buffer.get_final_output() == text


class TestAKeyAtTheEndOfTheTail:
    _MAX_CHARS = 4_000

    def _ends_inside_a_key(self, remainder: int) -> str:
        """A long output that stops ``remainder`` characters behind the header of a key."""
        return _text(20_000) + f"{_BEGIN}\n" + _BODY_LINE[:remainder]

    def test_the_tail_is_closed_so_what_the_caller_appends_is_not_masked_with_it(self) -> None:
        text = self._ends_inside_a_key(remainder=40)
        note = "\n\n[System Note: Output was truncated. The FULL original output was stream-saved to a file.]"
        buffer = _filled(text, self._MAX_CHARS)

        output = buffer.get_final_output(reserve=len(note))

        assert output.endswith(f"{_BEGIN}\n{_REDACTED}\n{_END}")
        assert _BODY_LINE[:24] not in output
        assert redact_sensitive_text(output + note) == output + note

    @pytest.mark.parametrize("remainder", [0, 5, 40, 64])
    def test_the_room_the_tail_closing_takes_is_kept_free_for_the_caller(self, remainder: int) -> None:
        # Behind a header with little after it the closing is longer than the text it replaces.
        text = self._ends_inside_a_key(remainder)
        buffer = _filled(text, self._MAX_CHARS)

        output = buffer.get_final_output(reserve=500)
        head, dropped, tail = _parts(output)
        kept_tail = tail[: tail.rindex(_BEGIN)] + _BEGIN + "\n" + _BODY_LINE[:remainder]

        assert len(output) + 500 <= self._MAX_CHARS
        assert tail.endswith(f"{_BEGIN}\n{_REDACTED}\n{_END}")
        assert text.endswith(kept_tail)
        assert len(head) + dropped + len(kept_tail) == len(text)

    def test_an_output_that_ends_outside_a_key_keeps_its_end_as_it_was(self) -> None:
        text = _text(20_000)
        buffer = _filled(text, self._MAX_CHARS)

        _, _, tail = _parts(buffer.get_final_output(reserve=500))

        assert text.endswith(tail)
