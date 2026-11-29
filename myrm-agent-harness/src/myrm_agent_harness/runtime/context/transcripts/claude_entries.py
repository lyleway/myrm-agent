"""The lines of a Claude Code session file, read as the entries Claude Code writes.

[INPUT]
- standard library json, re, dataclasses, datetime

[OUTPUT]
- ClaudeMessage: one user or assistant entry of the main conversation, as plain text, thinking, tool uses and tool results
- ToolUse, ToolResult: the two halves of a tool call, matched by id
- read_entry: one line as an entry, or None for what is not one
- message_of: the conversation message an entry is, or None for the entries that are not part of it
- parse_timestamp: the ISO time of an entry as epoch seconds (0.0 when it has none)
- clean_prompt: a user's text without the notes Claude Code adds around it
- cwd_of: the working directory an entry says it ran in
- active_chain: the entries on the path from the last message back to the first

[POS]
runtime/context/transcripts/claude_entries.py
The shape of Claude Code's own session format (``~/.claude/projects/<folder>/<session>.jsonl``): one JSON object per line,
a ``message`` that holds the conversation, and ``uuid``/``parentUuid`` links that make the conversation a tree whose last
branch is the one a resumed session continues. Every field is read defensively: a version that drops or renames one
degrades to "nothing there" and never to an exception.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

_SYSTEM_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
_ABSOLUTE_PATH = re.compile(r"^(/|[A-Za-z]:[\\/])")
_IMAGE_MARK = "[image]"
# What a tool printed, kept up to this much while a session is read: the turn keeps far less, and a session of many
# large outputs must not be held whole in memory just to be shortened afterwards.
_MAX_OUTPUT_CHARS = 64 * 1024


@dataclass(frozen=True, slots=True)
class ToolUse:
    """A tool the assistant asked for."""

    call_id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a tool answered, addressed to the call that asked."""

    call_id: str
    output: str
    is_error: bool


@dataclass(frozen=True, slots=True)
class ClaudeMessage:
    """One entry of the main conversation."""

    uuid: str | None
    role: str
    timestamp: float
    is_meta: bool
    text: str
    thinking: str
    tool_uses: tuple[ToolUse, ...]
    tool_results: tuple[ToolResult, ...]


def read_entry(line: str) -> dict[str, object] | None:
    """The entry on ``line``, or None for a blank line, a half-written one and anything that is not an object."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        entry = json.loads(stripped)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def parse_timestamp(value: object) -> float:
    """Epoch seconds of an ISO-8601 time (Claude Code writes UTC with a ``Z``) or a number; 0.0 for anything else."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value:
        return 0.0
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return 0.0
    return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).timestamp()


def clean_prompt(text: str) -> str:
    """``text`` without the ``<system-reminder>`` notes Claude Code appends to what a person typed."""
    return _SYSTEM_REMINDER.sub("", text).strip()


def cwd_of(entry: dict[str, object]) -> str | None:
    """The absolute working directory ``entry`` says it ran in."""
    value = entry.get("cwd")
    return value if isinstance(value, str) and _ABSOLUTE_PATH.match(value) else None


def _blocks(content: object) -> list[dict[str, object]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def _text_of(content: object) -> str:
    """The words in a content value: text blocks joined, an image shown as a mark."""
    parts: list[str] = []
    for block in _blocks(content):
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            parts.append(str(block["text"]))
        elif kind == "image":
            parts.append(_IMAGE_MARK)
    return "\n\n".join(part for part in parts if part)


def _tool_use(block: dict[str, object], position: int) -> ToolUse:
    raw = block.get("input")
    arguments = raw if isinstance(raw, dict) else {}
    return ToolUse(str(block.get("id") or f"call_{position}"), str(block.get("name") or "tool"), arguments)


def message_of(entry: dict[str, object]) -> ClaudeMessage | None:
    """The message ``entry`` is, or None when it is not part of the main conversation.

    Entries that are not messages (queue operations, attachments, cost records) and the messages of a sub-agent's own
    conversation (``isSidechain``) are left out.
    """
    role = entry.get("type")
    body = entry.get("message")
    if role not in ("user", "assistant") or entry.get("isSidechain") is True or not isinstance(body, dict):
        return None
    blocks = _blocks(body.get("content"))
    uses = tuple(_tool_use(block, index) for index, block in enumerate(blocks) if block.get("type") == "tool_use")
    results = tuple(
        ToolResult(
            str(block.get("tool_use_id") or ""),
            _text_of(block.get("content"))[:_MAX_OUTPUT_CHARS],
            block.get("is_error") is True,
        )
        for block in blocks
        if block.get("type") == "tool_result"
    )
    thinking = "\n\n".join(
        str(block["thinking"])
        for block in blocks
        if block.get("type") == "thinking" and isinstance(block.get("thinking"), str)
    )
    uuid = entry.get("uuid")
    return ClaudeMessage(
        uuid=uuid if isinstance(uuid, str) else None,
        role=str(role),
        timestamp=parse_timestamp(entry.get("timestamp")),
        is_meta=entry.get("isMeta") is True,
        text=_text_of([block for block in blocks if block.get("type") in ("text", "image")]),
        thinking=thinking,
        tool_uses=uses,
        tool_results=results,
    )


def parent_of(entry: dict[str, object]) -> str | None:
    """The entry ``entry`` follows: its parent, or the entry a compaction boundary logically continues."""
    for key in ("parentUuid", "logicalParentUuid"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def active_chain(parents: dict[str, str | None], leaf: str | None) -> set[str] | None:
    """The uuids on the path from ``leaf`` back to the first entry, or None when the file has no links to follow.

    A conversation that was rewound or forked is a tree; the path from the last message is the branch a resumed
    session continues. The walk goes through every kind of entry (attachments sit between messages) and cannot loop.
    """
    if leaf is None or leaf not in parents:
        return None
    chain: set[str] = set()
    node: str | None = leaf
    while node is not None and node not in chain:
        chain.add(node)
        node = parents.get(node)
    return chain
