"""Where an Anthropic request carries the cache breakpoint of a message.

[INPUT]
- (none) Pure function over the content blocks one message became.

[OUTPUT]
- place_message_marker: the blocks of a message with its message-level ``cache_control`` set on the block the API reads it from

[POS]
The context pipeline marks whole messages; the Anthropic API reads a breakpoint on a content block and caches the
prompt up to and including that block. The marker therefore belongs on the message's last block that can carry one:
reasoning blocks take none, and a block that already carries a marker of its own keeps the one the caller wrote, so
the message ends in exactly one breakpoint. A message with nothing to carry it (every part was blank and dropped)
loses its marker, which is the right outcome: the API refuses a breakpoint on an empty block.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

Block = dict[str, object]

# The block types that take ``cache_control``; ``thinking`` and ``redacted_thinking`` do not.
_CARRIERS: Final = frozenset({"text", "image", "document", "tool_use", "tool_result"})


def place_message_marker(message: Mapping[str, object], blocks: list[Block]) -> list[Block]:
    """``blocks`` with the message's marker on the last block that can carry it; ``blocks`` itself when unmarked."""
    marker = message.get("cache_control")
    if not isinstance(marker, Mapping):
        return blocks
    for index in range(len(blocks) - 1, -1, -1):
        block = blocks[index]
        if block.get("type") not in _CARRIERS:
            continue
        if "cache_control" in block:
            return blocks
        return [*blocks[:index], {**block, "cache_control": dict(marker)}, *blocks[index + 1 :]]
    return blocks
