"""Bash tool output formatting and truncation.

[INPUT]
- .exit_semantics::interpret_exit_code (POS: Exit-code semantic notes)
- .._compression.output_compressor::compress_output (POS: Command-aware semantic output compressor)
- .._compression.constants::BASH_OUTPUT_MAX_CHARS (POS: 压缩域字符截断阈值单一事实源)
- utils.context_format::wrap_with_tool_output_tag (POS: Tool output tag wrapping)
- core.security.redact::close_open_key (POS: Ends a private key that the 8k cut leaves open in the kept head)

[OUTPUT]
- truncate_bash_output, format_result, read_exit_code

[POS]
Formats BashExecutor results for LLM consumption with compression and redaction.
Both stdout and stderr run through truncate_bash_output; large streams are
already evicted upstream (see _compression/output_eviction) and arrive as compact previews
with a read-back footer, so the 8k hard-truncation only ever touches small streams.
read_exit_code is the reading half of what format_result writes: the exit code a finished result reports.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from myrm_agent_harness.agent.meta_tools.bash._compression.constants import (
    BASH_OUTPUT_MAX_CHARS,
)
from myrm_agent_harness.agent.meta_tools.bash._tool.exit_semantics import (
    interpret_exit_code,
)
from myrm_agent_harness.core.security.redact import close_open_key


def truncate_bash_output(output: str, max_chars: int = BASH_OUTPUT_MAX_CHARS) -> tuple[str, bool, dict[str, object]]:
    """Smart middle-truncation for bash output to preserve errors at the end.

    The redaction that follows masks a private key whose end marker the cut dropped up to the end of the text, so the
    head closes that key and the warning and the tail stay.
    """
    if len(output) <= max_chars:
        return output, False, {}
    half = max_chars // 2
    tail = output[-half:]
    head = close_open_key(output[:half], tail)
    skipped = len(output) - max_chars

    total_lines = output.count("\n") + 1
    total_mb = len(output.encode("utf-8", errors="ignore")) / (1024 * 1024)

    hint = f"[ SYSTEM WARNING: Output is extremely large ({total_mb:.2f}MB, {total_lines} lines). Middle truncated: {skipped} chars skipped. Redirect to a file with > file.txt, then use file_read_tool to read specific sections.]"

    meta = {
        "type": "bash",
        "total_lines": total_lines,
        "total_mb": round(total_mb, 2),
        "shown_chars": max_chars,
    }

    return f"{head}\n\n...{hint}...\n\n{tail}", True, meta


def format_result(result: Mapping[str, object], command: str = "") -> tuple[str, bool, dict[str, object]]:
    """Format execution result with exit code semantic annotations."""
    from myrm_agent_harness.utils.context_format import wrap_with_tool_output_tag

    stdout_raw = str(result.get("stdout", ""))
    exit_code = str(result.get("exit_code", "0"))

    if stdout_raw and command:
        from myrm_agent_harness.agent.meta_tools.bash._compression.output_compressor import (
            compress_output,
        )

        workspace_root = str(result.get("workspace_root") or "") or None
        stdout_raw = compress_output(
            command,
            stdout_raw,
            exit_code=exit_code,
            workspace_root=workspace_root,
        )

    stdout_str, stdout_trunc, stdout_meta = truncate_bash_output(stdout_raw)
    stderr_str, stderr_trunc, stderr_meta = truncate_bash_output(str(result.get("stderr", "")))

    output_parts: list[str] = []

    if stdout_str:
        output_parts.append(stdout_str)

    if stderr_str:
        output_parts.append(f"[stderr]\n{stderr_str}")

    from myrm_agent_harness.agent.meta_tools.bash._tool.terminal_hints import (
        annotate_failure,
        annotate_masked_success,
        annotate_skills_import_failure,
    )

    if exit_code != "0":
        try:
            code_int = int(exit_code)
        except ValueError:
            code_int = -1
        meaning = interpret_exit_code(command, code_int) if command else None
        if meaning:
            output_parts.append(f"[exit_code: {exit_code} — {meaning}]")
        else:
            output_parts.append(f"[exit_code: {exit_code}]")

        hint = annotate_failure(command, code_int, f"{stdout_str}\n{stderr_str}") if command else None
        if hint:
            output_parts.append(f"[Auto-Hint] {hint}")
    else:
        masked_note = annotate_masked_success(command, stdout_str) if command else None
        if masked_note:
            output_parts.append(masked_note)
        skills_hint = annotate_skills_import_failure(command, f"{stdout_str}\n{stderr_str}") if command else None
        if skills_hint:
            output_parts.append(f"[Auto-Hint] {skills_hint}")

    if not output_parts:
        return "(no output)", False, {}

    formatted = "\n".join(output_parts)

    from myrm_agent_harness.utils.text_utils import sanitize_binary_output, strip_ansi

    formatted = strip_ansi(formatted)
    formatted = sanitize_binary_output(formatted)

    from myrm_agent_harness.agent.security.redact import redact_sensitive_text

    formatted = redact_sensitive_text(formatted)

    is_truncated = stdout_trunc or stderr_trunc
    meta = stdout_meta if stdout_trunc else (stderr_meta if stderr_trunc else {})

    return wrap_with_tool_output_tag(formatted), is_truncated, meta


# The block ``wrap_with_tool_output_tag`` puts around a finished command's output. Its id is random per result, so
# the output cannot close the block it sits in.
_TOOL_OUTPUT_OPEN = re.compile(r'<<<TOOL_OUTPUT id="([^"]+)">>>\n')
# The line ``format_result`` appends when a command exits non-zero, with or without the meaning after the dash.
_EXIT_TRAILER = re.compile(r"\[exit_code: (\S+?)(?: — .*)?\]")
_AUTO_HINT_PREFIX = "[Auto-Hint] "
_NO_OUTPUT = "(no output)"
_FINISHED_IN_YIELD_WINDOW = "Command finished during auto-yield window"


def _as_int(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _result_content(tool_result: str) -> str | None:
    """The text of a bash tool result; None for a payload whose command has not ended or that is no payload."""
    try:
        payload = json.loads(tool_result)
    except ValueError:
        return tool_result
    if not isinstance(payload, dict):
        return None
    content = payload.get("content")
    metadata = payload.get("metadata")
    if not isinstance(content, str) or (isinstance(metadata, dict) and metadata.get("background") is True):
        return None
    return content


def _output_block_exit_code(block: str) -> int | None:
    """The exit code of a finished command's output block: 0 unless the tool's own trailer ends it.

    The tool appends its trailer after all output and, at most, an auto-hint after the trailer. A line spelled like a
    trailer that more output follows is the program's text.
    """
    lines = block.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        match = _EXIT_TRAILER.fullmatch(lines[index])
        if match is None:
            continue
        after = lines[index + 1 :]
        if after and not after[0].startswith(_AUTO_HINT_PREFIX):
            return 0
        return _as_int(match.group(1))
    return 0


def read_exit_code(tool_result: str) -> int | None:
    """The exit code a bash tool result reports, read back from what ``format_result`` wrote; None when it says none.

    ``tool_result`` is the tool's ``{"content", "metadata"}`` payload as JSON, or just its content. A finished
    command's output sits in a ``TOOL_OUTPUT`` block that ends with ``[exit_code: N]`` unless the command exited 0,
    so a block without that trailer, like the ``(no output)`` result, reports 0. A command that has not ended (a
    background start, a run still going after the yield window), an error text and any text that is not a bash
    result report None. The metadata is only used to see that a command is still running, never for the code, since
    what a program can influence is not an exit code.

    A program that exits 0 and ends its output with a line spelled like the trailer reads as that code: the text
    carries no other mark of which line the tool wrote.
    """
    content = _result_content(tool_result)
    if content is None:
        return None
    opened = _TOOL_OUTPUT_OPEN.search(content)
    if opened is not None:
        end = content.find(f'\n<<<END_TOOL_OUTPUT id="{opened.group(1)}">>>', opened.end())
        return None if end == -1 else _output_block_exit_code(content[opened.end() : end])
    if content.startswith(_NO_OUTPUT):
        return 0
    if content.startswith(_FINISHED_IN_YIELD_WINDOW):
        match = _EXIT_TRAILER.fullmatch(content.rstrip().rsplit("\n", 1)[-1])
        return _as_int(match.group(1)) if match else None
    return None
