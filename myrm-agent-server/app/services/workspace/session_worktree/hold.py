"""Keep a turn from starting in a chat while its folders are changed.

[INPUT]
- app.services.chat.session_continuity_service::hold_session_for_continuity (POS: refuses new turns of a chat while its stored state is rewritten, and refuses to start when a turn holds it)
- .types (POS: the refusal a client can tell apart)

[OUTPUT]
- hold_chat_folders: an async context that holds the chat, or raises ``SessionWorktreeError(CHAT_BUSY)``

[POS]
Giving a chat a copy, or taking it away, changes the directory the next turn works in over several steps. A turn that is
running holds the old directory and a turn that starts between the steps would find the new one half made, so both are
kept out. The import is deferred: the session continuity service pulls in the agent gateway, which this package must not
load when it is only measuring paths.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from .types import SessionWorktreeError, SessionWorktreeFailure


@contextlib.asynccontextmanager
async def hold_chat_folders(chat_id: str) -> AsyncIterator[None]:
    from app.services.chat.session_continuity_service import SessionBusyError, hold_session_for_continuity

    async with contextlib.AsyncExitStack() as held:
        # Only the refusal to enter is a busy chat; whatever the caller's own body raises passes through untouched.
        try:
            await held.enter_async_context(hold_session_for_continuity(chat_id))
        except SessionBusyError as exc:
            raise SessionWorktreeError(SessionWorktreeFailure.CHAT_BUSY) from exc
        yield
