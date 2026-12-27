"""Give a forked chat worktrees of its own.

[INPUT]
- .isolate::isolate_chat (POS: make the copies and point the chat at them)
- .store::list_records (POS: the copies the parent chat holds)
- .types (POS: the refusal a client can tell apart)

[OUTPUT]
- isolate_forked_chat: the copies of a new fork, when it needs them (``None`` when it works in none of its parent's copies)

[POS]
A fork of a chat that works in copies must work in copies of its own, cut from what the parent has committed in each: two
chats writing one directory would overwrite each other. So a fork whose folders lie in the parent's copies always gets
copies, whatever was asked, and one that cannot get all of them is refused (the caller discards it) instead of silently
sharing the parent's.
A fork of a chat that works in its repository's own folder gets copies only when asked; a folder that is not a repository
is skipped there, like when isolating any chat.
Neither isolation writes the fork's list (``realign=False``): the fork route writes it once its copies are cut.
"""

from __future__ import annotations

from .isolate import isolate_chat
from .store import list_records
from .types import IsolationResult, SessionWorktreeError, SessionWorktreeFailure


async def isolate_forked_chat(
    parent_chat_id: str, child_chat_id: str, *, requested: bool, with_command: bool
) -> IsolationResult | None:
    """The fork's copies, or ``None`` when it needs none. Raises ``SessionWorktreeError(FORK_NOT_ISOLATED)`` when the
    fork works in a copy of its parent's and could not get one of its own."""
    parent = await list_records(parent_chat_id)
    if parent:
        inherited = await isolate_chat(child_chat_id, with_command=with_command, inherit=parent, realign=False)
        if inherited.skipped:
            raise SessionWorktreeError(
                SessionWorktreeFailure.FORK_NOT_ISOLATED,
                "; ".join(f"{skip.root}: {skip.message}" for skip in inherited.skipped),
            )
        if inherited.worktrees:
            return inherited
    if requested:
        return await isolate_chat(child_chat_id, with_command=with_command, realign=False)
    return None
