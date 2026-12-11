"""One system message for the chat endpoints whose engine template reads only the first.

[INPUT]
- (none) Pure function over the OpenAI-shaped messages of one request.

[OUTPUT]
- single_system_message: the messages with every system or developer message after the leading one folded into the user message next to it

[POS]
Serving engines render the conversation through a chat template, and many templates accept a system message only in
first place: some reject a later one, others silently drop it, so the model never sees the memory or the instruction
the message carried. The harness sends several later system messages per call (memory and workspace blocks, the data
boundary rules, the canary). A route that declares ``fold_system`` gets them as plain text inside user messages
instead, where every template renders them. Putting them all into the leading message would make the bytes after the
cached prefix vary from session to session, so each one stays where the conversation put it: a run right behind a
user message joins that message's end, a run right before one joins its start. A run with no user message next to it
could only be placed by moving its text across a turn, so that request is sent as it is. A later system message
with a part that is not plain text (an image, a cache marker, a text that is not a string) cannot be folded as text
without losing that part, so that request is sent as it is too. The harness puts a later
system message before a user message or right behind one, so two calls over the same conversation fold to byte
prefixes of one another.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

Message = Mapping[str, object]

_SYSTEM_ROLES: Final = frozenset({"system", "developer"})
_SEPARATOR: Final = "\n\n"


def _is_system(message: Message) -> bool:
    return message.get("role") in _SYSTEM_ROLES


def _plain_text(content: object) -> str | None:
    """The text of ``content`` when it holds nothing but text; None for an image or any part with another key."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts: list[str] = []
        for part in content:
            if not (isinstance(part, Mapping) and set(part) == {"type", "text"} and part["type"] == "text"):
                return None
            text = part["text"]
            if not isinstance(text, str):
                return None
            texts.append(text)
        return "".join(texts)
    return None


def _attach(message: Message, text: str, *, before: bool) -> dict[str, object]:
    """``message`` with ``text`` before or after its content, set apart by a blank line."""
    content = message.get("content")
    if isinstance(content, str):
        merged: object = f"{text}{_SEPARATOR}{content}" if before else f"{content}{_SEPARATOR}{text}"
    elif isinstance(content, list):
        # Both outbound wires join text parts without a separator, so the part carries its own blank line.
        part = {"type": "text", "text": f"{text}{_SEPARATOR}" if before else f"{_SEPARATOR}{text}"}
        merged = [part, *content] if before else [*content, part]
    else:
        merged = text
    return {**message, "content": merged}


def single_system_message(messages: Sequence[Message]) -> list[dict[str, object]]:
    """``messages`` with the leading system message as the only one; every later system text moves into a user message.

    The texts keep their order and their words. A request that cannot be folded without loss comes back unchanged:
    a later system message holding an image or a cache marker, or one with no user message next to it. Folding is
    idempotent and leaves ``messages`` untouched.
    """
    original = [dict(message) for message in messages]
    folded = original[:1] if original and _is_system(original[0]) else []
    opening = ""  # text of the run just behind ``folded``, for the user message that must come next
    i = len(folded)
    while i < len(original):
        message = original[i]
        if not _is_system(message):
            if opening:
                if message.get("role") != "user":
                    return original
                message = _attach(message, opening, before=True)
                opening = ""
            folded.append(message)
            i += 1
            continue
        run: list[str] = []
        while i < len(original) and _is_system(original[i]):
            text = _plain_text(original[i].get("content"))
            if text is None:
                return original
            if text.strip():
                run.append(text)
            i += 1
        joined = _SEPARATOR.join(run)
        if joined and folded[-1].get("role") == "user":
            folded[-1] = _attach(folded[-1], joined, before=False)
        else:
            opening = joined
    return original if opening else folded
