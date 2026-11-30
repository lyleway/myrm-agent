"""A private key that straddles a cut of ``ExecutionResult`` output shows no body line to the model.

Output longer than ``MAX_OUTPUT_CHARS`` keeps its head and its tail and drops the middle, and the kept text is scrubbed
afterwards. A key whose header sits in the dropped middle leaves a body slice and its end marker in the tail; a key cut
off before its end marker leaves its header in the head. Neither shape may show a line of the key body.
"""

from __future__ import annotations

import base64
import random

import pytest

from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import (
    MAX_OUTPUT_CHARS,
    truncate_output,
)
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionResult

_BEGIN = "-----BEGIN RSA PRIVATE KEY-----"
_END = "-----END RSA PRIVATE KEY-----"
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


@pytest.mark.parametrize("distance", [300, 800, 1_500])
def test_a_key_cut_off_before_its_end_marker_shows_no_body_line_in_the_head(distance: int) -> None:
    body = _body()
    key = "\n".join([_BEGIN, *body, _END]) + "\n"
    head_end, _ = _cuts()
    start = head_end - distance
    text = _filler()[:start] + key + _filler()[start + len(key) :]

    shown = ExecutionResult(success=True, stdout=text).stdout

    assert _visible_body_lines(shown, body) == []
    assert _BEGIN in shown
    assert _END not in shown
