"""Parser for Claude Code session transcripts (JSONL under ``~/.claude/projects``): the conversation as canonical turns.

[INPUT]
- .claude_entries::ClaudeMessage, ToolResult, ToolUse, active_chain, clean_prompt, cwd_of, message_of, parent_of, read_entry
- .sessions::title_of
- .path_remapper::SandboxPathRemapper
- .tool_compactor::compact_tool_output
- .types::CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole, TranscriptParseResult

[OUTPUT]
- ClaudeTranscriptParser: reads one session file (or stream) into the turns of the branch a resumed session continues

[POS]
runtime/context/transcripts/claude_parser.py
Folds Claude Code's per-block entries into the turns a person sees: one user turn per prompt, then one assistant turn
for everything the agent did until the next prompt (its replies, its thinking, its tool calls with their results).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from .claude_entries import (
    ClaudeMessage,
    ToolResult,
    ToolUse,
    active_chain,
    clean_prompt,
    cwd_of,
    message_of,
    parent_of,
    read_entry,
)
from .path_remapper import SandboxPathRemapper
from .sessions import title_of
from .tool_compactor import compact_tool_output
from .types import (
    CanonicalToolCall,
    CanonicalTranscriptTurn,
    CanonicalTurnRole,
    TranscriptParseResult,
)


@dataclass(slots=True)
class _AgentWork:
    """What the agent did since the last prompt, collected until the next prompt closes it."""

    timestamp: float
    texts: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    uses: dict[str, ToolUse] = field(default_factory=dict)
    results: dict[str, ToolResult] = field(default_factory=dict)


class ClaudeTranscriptParser:
    """Reads Claude Code session files into canonical turns.

    ``sandbox_root``: the folder host paths under the session's working directory are rewritten to (the session moves
    into a sandbox); ``None`` keeps the paths as they were written.
    """

    def __init__(self, sandbox_root: str | None = "/workspace", host_root_hint: str | None = None) -> None:
        self._sandbox_root = sandbox_root
        self._host_root_hint = host_root_hint

    def parse_file(self, file_path: Path) -> TranscriptParseResult:
        """Parse a Claude Code session file; its name (without the extension) is the session id."""
        with open(file_path, encoding="utf-8", errors="replace") as stream:
            return self.parse_stream(stream, default_session_id=file_path.stem)

    def parse_stream(self, stream: TextIO, default_session_id: str = "claude-session") -> TranscriptParseResult:
        """Parse the lines of one session."""
        parents: dict[str, str | None] = {}
        messages: list[ClaudeMessage] = []
        cwd = self._host_root_hint
        for line in stream:
            entry = read_entry(line)
            if entry is None:
                continue
            uuid = entry.get("uuid")
            if isinstance(uuid, str):
                parents[uuid] = parent_of(entry)
            cwd = cwd or cwd_of(entry)
            if (message := message_of(entry)) is not None:
                messages.append(message)

        chain = active_chain(parents, messages[-1].uuid if messages else None)
        branch = [message for message in messages if chain is None or message.uuid in chain]
        remapper = SandboxPathRemapper(
            host_root=cwd if self._sandbox_root is not None else None, sandbox_root=self._sandbox_root or "/workspace"
        )
        turns = _fold(branch, remapper)
        stamps = [message.timestamp for message in branch if message.timestamp > 0]
        first_user = next((turn for turn in turns if turn.role is CanonicalTurnRole.USER), None)
        return TranscriptParseResult(
            session_id=default_session_id,
            title=title_of(first_user.content) if first_user is not None else "",
            turns=turns,
            source_platform="claude_code",
            created_at=min(stamps, default=0.0),
            updated_at=max(stamps, default=0.0),
            detected_workspace_hint=cwd,
            total_tool_calls=sum(len(turn.tool_calls) for turn in turns),
        )


def _fold(messages: list[ClaudeMessage], remapper: SandboxPathRemapper) -> list[CanonicalTranscriptTurn]:
    turns: list[CanonicalTranscriptTurn] = []
    work: _AgentWork | None = None

    def close() -> None:
        nonlocal work
        if work is not None and (turn := _agent_turn(work, len(turns), remapper)) is not None:
            turns.append(turn)
        work = None

    for message in messages:
        if message.role == "assistant":
            work = work or _AgentWork(message.timestamp)
            _collect(work, message)
            continue
        if work is not None:
            work.results.update({result.call_id: result for result in message.tool_results})
        prompt = clean_prompt(message.text)
        if prompt and not message.is_meta:
            close()
            turns.append(
                CanonicalTranscriptTurn(
                    turn_id=f"claude_u_{len(turns)}",
                    role=CanonicalTurnRole.USER,
                    content=prompt,
                    timestamp=message.timestamp,
                    source_event_type="user",
                )
            )
    close()
    return turns


def _collect(work: _AgentWork, message: ClaudeMessage) -> None:
    if message.text:
        work.texts.append(message.text)
    if message.thinking:
        work.thinking.append(message.thinking)
    work.uses.update({use.call_id: use for use in message.tool_uses})


def _agent_turn(work: _AgentWork, position: int, remapper: SandboxPathRemapper) -> CanonicalTranscriptTurn | None:
    if not (work.texts or work.thinking or work.uses):
        return None
    calls: list[CanonicalToolCall] = []
    for use in work.uses.values():
        result = work.results.get(use.call_id)
        calls.append(
            compact_tool_output(
                CanonicalToolCall(
                    call_id=use.call_id,
                    tool_name=use.name,
                    arguments=remapper.remap_arguments(use.arguments),
                    output=remapper.remap_text(result.output) if result is not None else None,
                    is_error=result.is_error if result is not None else False,
                )
            )
        )
    return CanonicalTranscriptTurn(
        turn_id=f"claude_a_{position}",
        role=CanonicalTurnRole.ASSISTANT,
        content="\n\n".join(work.texts),
        thinking_trace="\n\n".join(work.thinking) or None,
        tool_calls=calls,
        timestamp=work.timestamp,
        source_event_type="assistant",
    )
