"""The history an ACP agent replays when it loads a session, as canonical turns.

[INPUT]
- toolkits.acp.runtime.codex.wire::Json, as_list, as_obj, as_str (POS: Typed reads of the decoded JSON that Codex's app server sends)
- .tool_compactor::compact_tool_output
- .types::CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole, arguments_of

[OUTPUT]
- canonical_turns: the ``session/update`` notifications of a replay (each as the JSON it travelled as) as the turns a person had

[POS]
runtime/context/transcripts/acp_history.py
Pure folding, no I/O. A replay is the stream the agent once sent while the conversation happened: the fragments of one
message arrive as many chunks, a tool call as a start and one or more updates. What the agent sends is untrusted shape, so
every read degrades to "nothing there" and an update this does not know (modes, commands, plans) is left out.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from myrm_agent_harness.toolkits.acp.runtime.codex.wire import Json, as_list, as_obj, as_str

from .tool_compactor import compact_tool_output
from .types import CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole, arguments_of

_IMAGE_MARK = "[image]"
_FAILED = "failed"


@dataclass(slots=True)
class _Call:
    """A tool call as far as the replay has told it."""

    call_id: str
    name: str
    arguments: dict[str, object]
    output: str = ""
    failed: bool = False


@dataclass(slots=True)
class _Work:
    """What the agent did since the last prompt, collected until the next prompt closes it."""

    timestamp: float = 0.0
    texts: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    calls: dict[str, _Call] = field(default_factory=dict)
    # The last update extended the last text (a message arrives as many chunks); anything else starts the next one.
    streaming_text: bool = False
    streaming_thought: bool = False


@dataclass(slots=True)
class _Prompt:
    timestamp: float = 0.0
    chunks: list[str] = field(default_factory=list)


def canonical_turns(updates: Sequence[Json]) -> list[CanonicalTranscriptTurn]:
    """The conversation a replay tells: a user turn per prompt, an assistant turn per run of the agent between prompts."""
    turns: list[CanonicalTranscriptTurn] = []
    prompt = _Prompt()
    work = _Work()

    def close_prompt() -> None:
        if text := "".join(prompt.chunks).strip():
            turns.append(
                CanonicalTranscriptTurn(
                    turn_id=f"acp_u_{len(turns)}",
                    role=CanonicalTurnRole.USER,
                    content=text,
                    timestamp=prompt.timestamp,
                    source_event_type="user_message_chunk",
                )
            )
        prompt.chunks.clear()
        prompt.timestamp = 0.0

    def close_work() -> None:
        nonlocal work
        if work.texts or work.thinking or work.calls:
            turns.append(
                CanonicalTranscriptTurn(
                    turn_id=f"acp_a_{len(turns)}",
                    role=CanonicalTurnRole.ASSISTANT,
                    content="\n\n".join(work.texts),
                    thinking_trace="\n\n".join(work.thinking) or None,
                    tool_calls=[_canonical(call) for call in work.calls.values()],
                    timestamp=work.timestamp,
                    source_event_type="agent",
                )
            )
        work = _Work()

    for update in updates:
        stamp = as_obj(update.get("_meta")).get("timestamp")
        seconds = stamp / 1000 if isinstance(stamp, int | float) and not isinstance(stamp, bool) else 0.0
        match as_str(update.get("sessionUpdate")):
            case "user_message_chunk":
                close_work()
                prompt.timestamp = prompt.timestamp or seconds
                prompt.chunks.append(_text(as_obj(update.get("content"))))
            case "agent_message_chunk":
                close_prompt()
                _extend(work.texts, _text(as_obj(update.get("content"))), work.streaming_text)
                work.timestamp = work.timestamp or seconds
                work.streaming_text, work.streaming_thought = True, False
            case "agent_thought_chunk":
                close_prompt()
                _extend(work.thinking, _text(as_obj(update.get("content"))), work.streaming_thought)
                work.timestamp = work.timestamp or seconds
                work.streaming_text, work.streaming_thought = False, True
            case "tool_call":
                close_prompt()
                call = _started(update)
                work.calls[call.call_id] = call
                work.timestamp = work.timestamp or seconds
                work.streaming_text = work.streaming_thought = False
            case "tool_call_update":
                if (started := work.calls.get(as_str(update.get("toolCallId")))) is not None:
                    _progress(started, update)
    close_prompt()
    close_work()
    return turns


def _extend(pieces: list[str], chunk: str, continuing: bool) -> None:
    """Add ``chunk`` to the last piece when the stream goes on, else as a piece of its own."""
    if not chunk:
        return
    if continuing and pieces:
        pieces[-1] += chunk
    else:
        pieces.append(chunk)


def _text(block: Json) -> str:
    match as_str(block.get("type")):
        case "text":
            return as_str(block.get("text"))
        case "image":
            return _IMAGE_MARK
        case _:
            return ""


def _started(update: Json) -> _Call:
    meta = as_obj(update.get("_meta"))
    # The agent's own name for the tool (the protocol's ``name``, else the one agents have been seen to put in ``_meta``),
    # then what kind of tool it is, then its title.
    name = (
        as_str(update.get("name"))
        or as_str(meta.get("toolName"))
        or as_str(update.get("kind"))
        or as_str(update.get("title"))
        or "tool"
    )
    call = _Call(as_str(update.get("toolCallId")), name, arguments_of(update.get("rawInput")))
    _progress(call, update)
    return call


def _progress(call: _Call, update: Json) -> None:
    """What an update says of a call: how it stands, and what it printed."""
    if as_str(update.get("status")) == _FAILED:
        call.failed = True
    if text := _output(update):
        call.output = text


def _output(update: Json) -> str:
    """The text a call produced: what its content says, else the raw output the agent kept."""
    parts: list[str] = []
    for raw in as_list(update.get("content")):
        item = as_obj(raw)
        if as_str(item.get("type")) == "content":
            parts.append(_text(as_obj(item.get("content"))))
        elif as_str(item.get("type")) == "diff":
            parts.append(f"[diff] {as_str(item.get('path'))}")
    if text := "\n".join(part for part in parts if part):
        return text
    raw_output = update.get("rawOutput")
    if isinstance(raw_output, str):
        return raw_output
    return json.dumps(raw_output, ensure_ascii=False) if raw_output not in (None, {}, []) else ""


def _canonical(call: _Call) -> CanonicalToolCall:
    return compact_tool_output(
        CanonicalToolCall(
            call_id=call.call_id,
            tool_name=call.name,
            arguments=call.arguments,
            output=call.output,
            is_error=call.failed,
        )
    )
