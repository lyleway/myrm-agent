"""A failed tool call whose text holds a private key cut by the scrub window shows no line of that key."""

from __future__ import annotations

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.streaming.tool_error_events import _SCRUB_WINDOW_CHARS, tool_error_events
from tests.support.fake_secrets import key_body_lines

# (marker kind, body characters, line width): the keys whose end marker lies beyond the scrub window, the three
# shapes that left six whole body lines in the error box.
_KEYS = [
    pytest.param("RSA PRIVATE KEY", 2_360, 64, id="rsa-3072"),
    pytest.param("RSA PRIVATE KEY", 3_130, 64, id="rsa-4096"),
    pytest.param("OPENSSH PRIVATE KEY", 2_520, 70, id="openssh-rsa-3072"),
]


@pytest.mark.parametrize(("kind", "chars", "width"), _KEYS)
def test_the_error_box_shows_no_line_of_a_key_cut_by_the_window(kind: str, chars: int, width: int) -> None:
    header, footer = f"-----BEGIN {kind}-----", f"-----END {kind}-----"
    lines = key_body_lines(chars, width, seed=chars)
    content = "\n".join(["Error: command failed with exit code 1", "stdout:", header, *lines, footer])
    assert content.index(footer) > _SCRUB_WINDOW_CHARS

    step, *_ = tool_error_events(ToolMessage(content=content, tool_call_id="call_1", status="error"), "bash", "msg_1")

    shown = str(step["error"])
    assert header in shown
    assert "...redacted..." in shown
    assert not any(line[:30] in shown for line in lines)
