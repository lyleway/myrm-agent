"""A private key that straddles a cut of ``ExecutionResult`` output shows no body line to the model, and the cut stays.

Output longer than ``MAX_OUTPUT_CHARS`` keeps its head and its tail and drops the middle, and the kept text is scrubbed
afterwards. A key whose header sits in the dropped middle leaves a body slice and its end marker in the tail; a key cut
off before its end marker leaves its header in the head, and the head closes it so the scrub does not take the notice
and the tail for the rest of the key. Neither shape may show a line of the key body, and both keep the notice and the
tail. An output that itself stops inside a key ends with that key closed, so what is put behind the output stays too.
"""

from __future__ import annotations

import base64
import random

import pytest

from myrm_agent_harness.core.security.redact import redact_sensitive_text
from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import (
    MAX_OUTPUT_CHARS,
    truncate_output,
)
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionResult

_BEGIN = "-----BEGIN RSA PRIVATE KEY-----"
_END = "-----END RSA PRIVATE KEY-----"
_REDACTED = "...redacted..."
_LINE = "x" * 49 + "\n"
_TOTAL = MAX_OUTPUT_CHARS + 12_036
_NOTICE_START = "\n\n[Truncated:"
_NOTICE_END = "]\n\n"


def _filler() -> str:
    return (_LINE * (_TOTAL // len(_LINE) + 1))[:_TOTAL]


def _body() -> list[str]:
    """Thirty 64-character base64 lines, the shape of an RSA key body."""
    return [base64.b64encode(random.Random(line).randbytes(48)).decode() for line in range(30)]


def _cuts() -> tuple[int, int]:
    """Where the kept head ends and where the kept tail starts, in the coordinates of the untruncated text."""
    cut = truncate_output(_filler())
    head_end = cut.index(_NOTICE_START)
    tail_length = len(cut) - cut.index(_NOTICE_END, head_end) - len(_NOTICE_END)
    return head_end, _TOTAL - tail_length


def _visible_body_lines(shown: str, body: list[str]) -> list[str]:
    return [line for line in body if line in shown]


def _shown(stream: str, text: str) -> str:
    """The text of one stream after ``ExecutionResult`` has cut and scrubbed it."""
    if stream == "stdout":
        return ExecutionResult(success=True, stdout=text).stdout
    return ExecutionResult(success=True, stderr=text).stderr


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
@pytest.mark.parametrize("distance", [300, 800, 1_500])
def test_a_key_whose_header_is_cut_away_shows_no_body_line_in_the_tail(stream: str, distance: int) -> None:
    body = _body()
    key = "\n".join([_BEGIN, *body, _END]) + "\n"
    _, tail_start = _cuts()
    start = tail_start - distance
    text = (_filler()[:start] + key + _filler())[:_TOTAL]

    shown = _shown(stream, text)

    assert _visible_body_lines(shown, body) == []
    assert _END in shown
    assert _BEGIN not in shown
    assert _NOTICE_START in shown


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
@pytest.mark.parametrize("distance", [300, 800, 1_500])
def test_a_key_cut_off_before_its_end_marker_is_closed_in_the_head_and_the_notice_and_tail_stay(
    stream: str, distance: int
) -> None:
    body = _body()
    key = "\n".join([_BEGIN, *body, _END]) + "\n"
    head_end, _ = _cuts()
    start = head_end - distance
    text = _filler()[:start] + key + _filler()[start + len(key) :]

    shown = _shown(stream, text)

    assert _visible_body_lines(shown, body) == []
    assert f"{_BEGIN}\n{_REDACTED}\n{_END}{_NOTICE_START}" in shown
    assert shown.endswith(text[-200:])


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_output_that_stops_inside_a_key_ends_with_the_key_closed(stream: str) -> None:
    body = _body()
    text = "building\n" + "\n".join([_BEGIN, *body[:10]])

    shown = _shown(stream, text)

    assert shown == f"building\n{_BEGIN}\n{_REDACTED}\n{_END}"
    # What the tool puts behind the output (the exit code, an evicted file's read-back footer) is no part of the key.
    assert redact_sensitive_text(f"{shown}\n[exit_code: 1]") == f"{shown}\n[exit_code: 1]"


def test_output_that_stops_inside_a_key_is_closed_after_its_head_was_cut_too() -> None:
    body = _body()
    text = _filler()[:_TOTAL] + "\n" + "\n".join([_BEGIN, *body[:10]])

    shown = ExecutionResult(success=True, stdout=text).stdout

    assert _NOTICE_START in shown
    assert shown.endswith(f"{_BEGIN}\n{_REDACTED}\n{_END}")
    assert _visible_body_lines(shown, body) == []
