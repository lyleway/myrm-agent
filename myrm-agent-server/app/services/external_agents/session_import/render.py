"""A saved conversation as the messages of a chat.

[INPUT]
- myrm_agent_harness.api::CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole (POS: one turn of a saved conversation, in the words every agent's format is read into)
- app.services.memory.imports.secret_scrubber::scrub_sensitive_data (POS: removes the credentials a transcript carries before anything is stored)

[OUTPUT]
- RenderedMessage: one message of the chat: who said it, what, and when
- render_messages: the turns of a conversation as messages, oldest first, each sent strictly after the one before

[POS]
What an agent did is kept as one line per tool call (the tool and the argument that says most), not as the output it
printed: the output is long, is the likeliest place for a credential, and the conversation reads without it. The agent's
reasoning is not kept. The lines hold no words of any language, so a conversation reads the same in every locale.
Credentials are scrubbed from every message before it is stored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from myrm_agent_harness.api import CanonicalToolCall, CanonicalTranscriptTurn, CanonicalTurnRole

from app.services.memory.imports.secret_scrubber import scrub_sensitive_data

Role = Literal["user", "assistant"]

_ROLES: Final[Mapping[CanonicalTurnRole, Role]] = {
    CanonicalTurnRole.USER: "user",
    CanonicalTurnRole.ASSISTANT: "assistant",
}
# Messages are read back in the order of their send times, so two never share one.
_STEP: Final = timedelta(milliseconds=1)
# Seconds since the epoch of the year 2100: a larger stamp is milliseconds, or nothing sensible, and counts as unknown.
_LATEST_STAMP: Final = 4_102_444_800.0
# The argument of a tool call that says what it did, in the order they are tried; the first text argument is the fallback.
_ARGUMENT_KEYS: Final = ("command", "cmd", "file_path", "path", "pattern", "query", "url", "description", "prompt")
_PREVIEW_CHARS: Final = 120


@dataclass(frozen=True, slots=True)
class RenderedMessage:
    role: Role
    content: str
    sent_at: datetime


@dataclass(slots=True)
class _Block:
    role: Role
    stamp: float
    parts: list[str]


def render_messages(turns: Sequence[CanonicalTranscriptTurn], *, created_at: float, now: datetime) -> list[RenderedMessage]:
    """The messages ``turns`` make: consecutive turns of one speaker are one message, and a turn with nothing to show is none.

    Messages are sent in order, each after the one before: one keeps the time its turn carries unless that is unknown or not
    after the one before, and then it is sent a millisecond after it (the ones before the first time the agent gave, a
    millisecond apart before it). A conversation with no time at all begins at ``created_at``, or ends just before ``now``
    when that is unknown too.
    """
    blocks = _blocks(turns)
    sent = _send_times([_moment(block.stamp) for block in blocks], created_at, now)
    return [
        RenderedMessage(block.role, scrub_sensitive_data("\n\n".join(block.parts)), sent_at)
        for block, sent_at in zip(blocks, sent, strict=True)
    ]


def _send_times(stamps: list[datetime | None], created_at: float, now: datetime) -> list[datetime]:
    known = next(((index, stamp) for index, stamp in enumerate(stamps) if stamp is not None), None)
    if known is None:
        origin = _moment(created_at) or now - _STEP * len(stamps)
        return [origin + _STEP * index for index in range(len(stamps))]
    first_known, anchor = known
    resolved = [anchor - _STEP * (first_known - index) if index < first_known else stamp for index, stamp in enumerate(stamps)]
    times: list[datetime] = []
    for stamp in resolved:
        if stamp is None:
            times.append(times[-1] + _STEP)
        else:
            times.append(max(stamp, times[-1] + _STEP) if times else stamp)
    return times


def _blocks(turns: Sequence[CanonicalTranscriptTurn]) -> list[_Block]:
    blocks: list[_Block] = []
    for turn in turns:
        role = _ROLES.get(turn.role)
        text = _text_of(turn)
        if role is None or not text:
            continue
        if blocks and blocks[-1].role == role:
            blocks[-1].parts.append(text)
        else:
            blocks.append(_Block(role, turn.timestamp, [text]))
    return blocks


def _text_of(turn: CanonicalTranscriptTurn) -> str:
    parts = [turn.content.strip()] if turn.content.strip() else []
    if turn.tool_calls:
        parts.append("\n".join(_tool_line(call) for call in turn.tool_calls))
    return "\n\n".join(parts)


def _tool_line(call: CanonicalToolCall) -> str:
    line = f"- `{_inline(call.tool_name, _PREVIEW_CHARS)}`"
    if preview := _preview(call.arguments):
        line += f": `{preview}`"
    if call.exit_code:
        line += f" (exit {call.exit_code})"
    return line


def _preview(arguments: Mapping[str, object]) -> str:
    candidates = [arguments.get(key) for key in _ARGUMENT_KEYS]
    candidates.extend(arguments.values())
    return _inline(next((value for value in candidates if isinstance(value, str) and value.strip()), ""), _PREVIEW_CHARS)


def _inline(text: str, limit: int) -> str:
    """``text`` on one line that cannot end the code span it is put in, cut to ``limit`` characters."""
    # Only what can survive the cut is normalised: a tool may be handed a whole file as an argument.
    line = " ".join(text[: limit * 4].split()).replace("`", "'")
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _moment(stamp: float) -> datetime | None:
    return datetime.fromtimestamp(stamp, tz=UTC) if 0 < stamp <= _LATEST_STAMP else None
