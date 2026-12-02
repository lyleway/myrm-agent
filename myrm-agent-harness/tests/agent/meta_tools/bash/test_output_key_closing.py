"""A private key that a cut or an append leaves open takes nothing of the tool's own text with it.

Masking takes a key header with no end marker for a key that runs to the end of its text. Every stage that cuts a
command's output, and every stage that puts text behind it (the truncation note, the stderr section, the exit code,
the read-back footer of an evicted output), is followed by a masking pass, so a key left open at a cut would swallow
the notice, the tail, the footer and the exit code, and a command that failed would read as one that succeeded.
These tests run the stages in the order the tool does: the output buffer, the executor's masking, ``ExecutionResult``,
the eviction of a large output, the formatter.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.context_management.infra.evicted import EvictedPersistResult
from myrm_agent_harness.agent.meta_tools.bash import read_exit_code
from myrm_agent_harness.agent.meta_tools.bash._compression import output_eviction
from myrm_agent_harness.agent.meta_tools.bash._compression.output_eviction import (
    maybe_evict_large_output,
)
from myrm_agent_harness.agent.meta_tools.bash._tool.formatting import format_result
from myrm_agent_harness.core.security.redact import redact_sensitive_text
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionResult
from myrm_agent_harness.toolkits.code_execution.session.stream_buffer import ExecutionStreamBuffer
from myrm_agent_harness.utils.truncation_window import truncation_window
from tests.agent.meta_tools.bash.secret_shapes import key_block, key_body

_KINDS = ["RSA PRIVATE KEY", "OPENSSH PRIVATE KEY", "PGP PRIVATE KEY BLOCK"]
_REDACTED = "...redacted..."
_FOOTER = "Full content saved to sandbox storage"
_SAVED_AS = ".context/s/evicted/output.txt"
_NOTE = "\n\n[System Note: Output was truncated. The FULL original output was stream-saved to a file.]"
_EXIT_MARKER = "EXIT_MARKER"
_END_MARKER = "END_MARKER"
_CHUNK_BYTES = 8192


def _numbered(first: int, count: int) -> str:
    """``count`` lines of 100 characters numbered from ``first``, so the last line of an output can be told."""
    return "".join(f"{number:06d} " + "x" * 92 + "\n" for number in range(first, first + count))


def _leaked(shown: str, body: list[str]) -> list[str]:
    return [line for line in body if line[:24] in shown]


@dataclass(frozen=True)
class _Outline:
    total_lines: int
    estimated_tokens: int
    summary: str
    structure_overview: str


@pytest.fixture(autouse=True)
def _evicted_to_a_file_with_a_text_preview() -> Iterator[None]:
    """Persisting an evicted output needs a chat; the preview is the one a plain-text output gets."""
    saved = EvictedPersistResult(evicted_ref="output.txt", rel_path=_SAVED_AS, stored_chars=50_000)
    with (
        patch.object(output_eviction, "_save_to_file", AsyncMock(return_value=(_SAVED_AS, saved))),
        patch.object(output_eviction, "detect_content_type", return_value="text"),
    ):
        yield


async def _tool_text(stdout: str, *, stderr: str = "", exit_code: int = 1) -> str:
    """What the model reads for an executed command: the stages from ``ExecutionResult`` to the formatter."""
    result = ExecutionResult(success=exit_code == 0, stdout=stdout, stderr=stderr, exit_code=exit_code)
    stdout_eviction = await maybe_evict_large_output(result.stdout, AsyncMock())
    stderr_eviction = await maybe_evict_large_output(result.stderr, AsyncMock())
    text, _, _ = format_result(
        {"stdout": stdout_eviction.text, "stderr": stderr_eviction.text, "exit_code": str(exit_code)}
    )
    return text


async def _tool_text_of_a_session(program_output: str, *, exit_code: int = 1) -> str:
    """What the model reads for a command the persistent shell ran: the output buffer comes first."""
    buffer = ExecutionStreamBuffer()
    data = program_output.encode()
    for start in range(0, len(data), _CHUNK_BYTES):
        buffer.process_bytes(data[start : start + _CHUNK_BYTES], _EXIT_MARKER, _END_MARKER)
    stdout = buffer.get_final_output(reserve=len(_NOTE)).rstrip("\n")
    if buffer.truncated:
        stdout += _NOTE
    return await _tool_text(redact_sensitive_text(stdout), exit_code=exit_code)


class TestAnOutputCutByTheBuffer:
    @pytest.mark.parametrize("kind", _KINDS)
    async def test_a_head_cut_inside_a_key_keeps_the_tail_the_footer_and_the_exit_code(self, kind: str) -> None:
        body = key_body(30)
        # The key starts 1,000 characters before the 60,000 the buffer keeps of the head.
        output = _numbered(0, 590) + "\n".join(key_block(kind, body=body)) + "\n" + _numbered(590, 2_000)

        shown = await _tool_text_of_a_session(output)

        assert f"{2_589:06d} " in shown
        assert _FOOTER in shown
        assert read_exit_code(shown) == 1
        assert _leaked(shown, body) == []

    @pytest.mark.parametrize("kind", _KINDS)
    async def test_an_end_inside_a_key_keeps_the_truncation_note_and_the_exit_code(self, kind: str) -> None:
        body = key_body(30)
        output = _numbered(0, 2_500) + "\n".join(key_block(kind, body=body)[:6])

        shown = await _tool_text_of_a_session(output)

        assert "[System Note: Output was truncated" in shown
        assert _FOOTER in shown
        assert read_exit_code(shown) == 1
        assert _leaked(shown, body) == []


class TestAnOutputThatStopsInsideAKey:
    async def test_stdout_does_not_take_the_stderr_section_and_the_exit_code(self) -> None:
        body = key_body(30)
        stdout = "starting\n" + "\n".join(key_block("RSA PRIVATE KEY", body=body)[:4])

        shown = await _tool_text(stdout, stderr="boom", exit_code=2)

        assert "[stderr]\nboom" in shown
        assert read_exit_code(shown) == 2
        assert _leaked(shown, body) == []

    async def test_stderr_does_not_take_the_exit_code(self) -> None:
        body = key_body(30)
        stderr = "\n".join(key_block("RSA PRIVATE KEY", body=body)[:4])

        shown = await _tool_text("fine", stderr=stderr, exit_code=2)

        assert "fine\n[stderr]\n-----BEGIN RSA PRIVATE KEY-----\n" in shown
        assert "-----END RSA PRIVATE KEY-----\n[exit_code: 2]" in shown
        assert read_exit_code(shown) == 2
        assert _leaked(shown, body) == []


class TestAPreviewThatEndsItsHeadInsideAKey:
    _CHARS = 20_000

    def _contents_cut_inside_the_key(self, kind: str) -> list[str]:
        """Contents as the eviction receives them (the key masked to three lines), one for each line of the key that
        the preview head can end after: the header line and the mask line."""
        masked = f"-----BEGIN {kind}-----\n{_REDACTED}\n-----END {kind}-----\n"
        by_cut: dict[int, str] = {}
        for prefix_chars in range(1_500, 2_300):
            prefix = (_numbered(0, 30)[: prefix_chars - 1]) + "\n"
            content = prefix + masked + _numbered(0, self._CHARS // 100)[: self._CHARS - prefix_chars - len(masked)]
            window = truncation_window(content, output_eviction._PREVIEW_MAX_CHARS)
            assert window is not None
            if prefix_chars < window.head_end < prefix_chars + len(masked) - 1:
                by_cut.setdefault(window.head_end - prefix_chars, content)
        assert len(by_cut) == 2, "the scenario needs a head that ends after the header line and after the mask line"
        return list(by_cut.values())

    @pytest.mark.parametrize("kind", _KINDS)
    async def test_the_notice_the_tail_the_footer_and_the_exit_code_stay(self, kind: str) -> None:
        for content in self._contents_cut_inside_the_key(kind):
            shown = await _tool_text(content)

            assert "[Truncated:" in shown
            assert content[-100:] in shown
            assert _FOOTER in shown
            assert read_exit_code(shown) == 1

    async def test_the_footer_points_at_the_first_line_the_preview_omits(self) -> None:
        for content in self._contents_cut_inside_the_key("RSA PRIVATE KEY"):
            window = truncation_window(content, output_eviction._PREVIEW_MAX_CHARS)
            assert window is not None
            first_omitted_line = content[: window.head_end].count("\n") + 2

            shown = await _tool_text(content)

            assert f'{_SAVED_AS}:{first_omitted_line}-"' in shown


class TestAnOutlineThatEndsInsideAKey:
    async def test_the_footer_and_the_exit_code_stay(self) -> None:
        body = key_body(30)
        outline = _Outline(
            total_lines=400,
            estimated_tokens=9_000,
            summary="400 lines",
            structure_overview="\n".join(key_block("RSA PRIVATE KEY", body=body)[:5]),
        )
        with (
            patch.object(output_eviction, "detect_content_type", return_value="json"),
            patch.object(output_eviction._structural_filter, "filter", AsyncMock(return_value=outline)),
        ):
            shown = await _tool_text("x" * 20_000)

        assert _FOOTER in shown
        assert read_exit_code(shown) == 1
        assert _leaked(shown, body) == []
