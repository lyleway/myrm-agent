"""Where a failed tool result stops being written for a person and starts being written for the model.

[INPUT]
- (none — pure text)

[OUTPUT]
- SYSTEM_NOTE_OPEN: the opening of a ``[System: ...]`` note addressed to the model
- DIAGNOSTIC_OPEN: the opening of the ``[SECURITY_DENIAL_DIAGNOSTIC]`` block addressed to the model
- SELF_CORRECTION_OPEN: the opening of the self-correction guidance the replan loop appends to a tool error
- ENGINE_LIMIT_OPEN: the opening of the stop instruction the replan loop appends once a tool has failed too often
- user_facing_text: the first characters of a failed tool result, without the notes that instruct the model

[POS]
A failed tool call is answered by one ToolMessage that the model and the person watching the run both read: its first
line says what failed and why, and the notes after it tell the model how to proceed in the model's vocabulary and
mean nothing to a person. The producers open a note with these constants and a consumer that shows the result to a
person cuts at them, so the two cannot drift apart.
"""

from __future__ import annotations

SYSTEM_NOTE_OPEN = "[System: "
DIAGNOSTIC_OPEN = "[SECURITY_DENIAL_DIAGNOSTIC]"
SELF_CORRECTION_OPEN = "### Autonomous Self-Correction Guidance"
ENGINE_LIMIT_OPEN = "Engine limit reached: "

_BLOCK_STARTS = tuple(
    f"\n\n{opening}" for opening in (SYSTEM_NOTE_OPEN, DIAGNOSTIC_OPEN, SELF_CORRECTION_OPEN, ENGINE_LIMIT_OPEN)
)
_LONGEST_BLOCK_START = max(len(start) for start in _BLOCK_STARTS)


def user_facing_text(content: str, max_chars: int) -> str:
    """The first *max_chars* characters of *content* before the first note addressed to the model.

    It is empty when *content* opens with a note. Only *max_chars* plus the longest opening is read, however long
    *content* is: a note that starts inside the kept part ends inside what is read, and one that starts after it
    only moves the cut beyond the kept part.
    """
    head = content[: max_chars + _LONGEST_BLOCK_START]
    cuts = [at for start in _BLOCK_STARTS if (at := head.find(start)) != -1]
    return (head[: min(cuts)] if cuts else head)[:max_chars]
