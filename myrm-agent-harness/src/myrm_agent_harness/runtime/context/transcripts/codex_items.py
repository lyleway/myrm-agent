"""The turns Codex's app server returns for a thread, as canonical turns.

[INPUT]
- toolkits.acp.runtime.codex.wire::Json, as_int, as_list, as_obj, as_str, mcp_tool_name (POS: Typed reads of the decoded JSON that Codex's app server sends)
- .sessions::title_of
- .tool_compactor::compact_tool_output
- .types::CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole, arguments_of

[OUTPUT]
- canonical_turns: the turns of a thread (``thread/turns/list`` with every item) as the prompts and answers a person had
- title_of_thread: the name of a thread, or the first line of what was asked in it

[POS]
runtime/context/transcripts/codex_items.py
Pure mapping, no I/O. What the server sends is untrusted shape (a field may be missing or another type after an upgrade
of the CLI), so every read degrades to "nothing there"; an item kind this does not know is left out, never an error.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from myrm_agent_harness.toolkits.acp.runtime.codex.wire import Json, as_int, as_list, as_obj, as_str, mcp_tool_name

from .sessions import title_of
from .tool_compactor import compact_tool_output
from .types import CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole, arguments_of

_IMAGE_MARK = "[image]"
_AUDIO_MARK = "[audio]"
# A command or a patch that did not run to the end: the agent was refused, or it failed.
_UNFINISHED = frozenset({"failed", "declined"})


@dataclass(slots=True)
class _Work:
    """What the agent did since the last prompt, collected until the next prompt (or the end of the turn) closes it."""

    timestamp: float = 0.0
    texts: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    calls: list[CanonicalToolCall] = field(default_factory=list)


def canonical_turns(codex_turns: Sequence[Json]) -> list[CanonicalTranscriptTurn]:
    """The conversation of ``codex_turns``: a user turn per prompt, an assistant turn per run of the agent between prompts."""
    turns: list[CanonicalTranscriptTurn] = []
    for codex_turn in codex_turns:
        started = float(as_int(codex_turn.get("startedAt")))
        work = _Work()
        for raw in as_list(codex_turn.get("items")):
            item = as_obj(raw)
            stamp = _seconds(item.get("startedAtMs")) or started
            if as_str(item.get("type")) == "userMessage":
                _close(work, turns)
                work = _Work()
                if prompt := _prompt(item):
                    turns.append(
                        CanonicalTranscriptTurn(
                            turn_id=f"codex_u_{len(turns)}",
                            role=CanonicalTurnRole.USER,
                            content=prompt,
                            timestamp=stamp,
                            source_event_type="userMessage",
                        )
                    )
            else:
                work.timestamp = work.timestamp or stamp
                _collect(work, item)
        _close(work, turns)
    return turns


def title_of_thread(thread: Json, turns: Sequence[CanonicalTranscriptTurn]) -> str:
    """The name the user gave the thread, else the first line of the first prompt; empty when it has neither."""
    named = title_of(as_str(thread.get("name")))
    if named:
        return named
    first = next((turn for turn in turns if turn.role is CanonicalTurnRole.USER), None)
    return title_of(first.content) if first is not None else title_of(as_str(thread.get("preview")))


def _seconds(milliseconds: object) -> float:
    return as_int(milliseconds) / 1000


def _prompt(item: Json) -> str:
    """The words of a user's message; an image or a recording stands in as a mark, so the prompt still reads as asked."""
    parts: list[str] = []
    for raw in as_list(item.get("content")):
        part = as_obj(raw)
        match as_str(part.get("type")):
            case "text":
                parts.append(as_str(part.get("text")))
            case "image" | "localImage":
                parts.append(_IMAGE_MARK)
            case "audio" | "localAudio":
                parts.append(_AUDIO_MARK)
    return "\n".join(part for part in parts if part).strip()


def _close(work: _Work, turns: list[CanonicalTranscriptTurn]) -> None:
    if not (work.texts or work.thinking or work.calls):
        return
    turns.append(
        CanonicalTranscriptTurn(
            turn_id=f"codex_a_{len(turns)}",
            role=CanonicalTurnRole.ASSISTANT,
            content="\n\n".join(work.texts),
            thinking_trace="\n\n".join(work.thinking) or None,
            tool_calls=work.calls,
            timestamp=work.timestamp,
            source_event_type="agent",
        )
    )


def _collect(work: _Work, item: Json) -> None:
    match as_str(item.get("type")):
        case "agentMessage" | "plan":
            if text := as_str(item.get("text")):
                work.texts.append(text)
        case "reasoning":
            # The summary is what the agent chose to say of its thinking; the raw content is only a fallback.
            if text := "\n".join(_strings(item.get("summary"))) or "\n".join(_strings(item.get("content"))):
                work.thinking.append(text)
        case "commandExecution":
            work.calls.append(_command(item))
        case "fileChange":
            work.calls.append(_file_change(item))
        case "mcpToolCall":
            work.calls.append(_mcp_call(item))
        case "dynamicToolCall":
            work.calls.append(_dynamic_call(item))
        case "webSearch":
            work.calls.append(
                CanonicalToolCall(as_str(item.get("id")), "web_search", {"query": as_str(item.get("query"))})
            )


def _strings(value: object) -> list[str]:
    return [text for raw in as_list(value) if (text := as_str(raw))]


def _command(item: Json) -> CanonicalToolCall:
    exit_code = as_int(item.get("exitCode"))
    return compact_tool_output(
        CanonicalToolCall(
            call_id=as_str(item.get("id")),
            tool_name="exec_command",
            arguments={"command": as_str(item.get("command")), "cwd": as_str(item.get("cwd"))},
            output=as_str(item.get("aggregatedOutput")),
            exit_code=exit_code,
            is_error=as_str(item.get("status")) in _UNFINISHED or exit_code != 0,
        )
    )


def _file_change(item: Json) -> CanonicalToolCall:
    changes = [as_obj(raw) for raw in as_list(item.get("changes"))]
    return compact_tool_output(
        CanonicalToolCall(
            call_id=as_str(item.get("id")),
            tool_name="apply_patch",
            arguments={
                "changes": [
                    {"path": as_str(change.get("path")), "kind": as_str(as_obj(change.get("kind")).get("type"))}
                    for change in changes
                ]
            },
            output="\n".join(diff for change in changes if (diff := as_str(change.get("diff")))),
            is_error=as_str(item.get("status")) in _UNFINISHED,
        )
    )


def _mcp_call(item: Json) -> CanonicalToolCall:
    error = as_str(as_obj(item.get("error")).get("message"))
    return compact_tool_output(
        CanonicalToolCall(
            call_id=as_str(item.get("id")),
            tool_name=mcp_tool_name(item),
            arguments=arguments_of(item.get("arguments")),
            output=error or _mcp_result(as_obj(item.get("result"))),
            is_error=bool(error) or as_str(item.get("status")) in _UNFINISHED,
        )
    )


def _mcp_result(result: Json) -> str:
    """What a tool of an MCP server answered: its text, else its structured content as JSON."""
    texts = [as_str(as_obj(raw).get("text")) for raw in as_list(result.get("content"))]
    joined = "\n".join(text for text in texts if text)
    if joined or result.get("structuredContent") is None:
        return joined
    return json.dumps(result["structuredContent"], ensure_ascii=False)


def _dynamic_call(item: Json) -> CanonicalToolCall:
    namespace = as_str(item.get("namespace"))
    tool = as_str(item.get("tool"))
    texts = [as_str(as_obj(raw).get("text")) for raw in as_list(item.get("contentItems"))]
    return compact_tool_output(
        CanonicalToolCall(
            call_id=as_str(item.get("id")),
            tool_name=f"{namespace}.{tool}" if namespace else tool,
            arguments=arguments_of(item.get("arguments")),
            output="\n".join(text for text in texts if text),
            is_error=item.get("success") is False or as_str(item.get("status")) in _UNFINISHED,
        )
    )
