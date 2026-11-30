"""A page of the conversations an agent saved, each with where it already lives in Myrm.

[INPUT]
- myrm_agent_harness.api::SessionSourceError, SessionSummary (POS: why a source could not answer, one saved conversation as a list shows it)
- app.platform_utils::get_session_factory (POS: database sessions)
- .agents::ImportableAgent
- .errors::from_source_error
- .holding::Holding, holdings

[OUTPUT]
- ListedSession: one saved conversation and the chat or task that holds it, if any
- SessionListing: a page of them and where the next page starts
- list_agent_sessions: the page the agent's own list gives, most recently used first

[POS]
The order and the paging are the agent's: its cursor is handed back untouched. What this adds is the answer to "have I
brought this one in already?", so the list can offer to open a conversation rather than import it again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.api import SessionSourceError

from app.platform_utils import get_session_factory

from .errors import from_source_error
from .holding import holdings

if TYPE_CHECKING:
    from myrm_agent_harness.api import SessionSummary

    from .agents import ImportableAgent
    from .holding import Holding


@dataclass(frozen=True, slots=True)
class ListedSession:
    summary: SessionSummary
    # The chat that holds the conversation, unless it is in the trash (importing brings that one back).
    chat_id: str | None
    task_id: str | None


@dataclass(frozen=True, slots=True)
class SessionListing:
    sessions: tuple[ListedSession, ...]
    next_cursor: str | None


async def list_agent_sessions(agent: ImportableAgent, *, folder: str | None, limit: int, cursor: str | None) -> SessionListing:
    """One page of the conversations ``agent`` saved in ``folder`` (all of them when it names none and the agent allows it)."""
    scope = agent.scope(folder)
    try:
        page = await agent.source.list_sessions(cwd=scope, limit=limit, cursor=cursor)
    except SessionSourceError as exc:
        raise from_source_error(exc) from exc
    async with get_session_factory()() as db:
        held = await holdings(db, agent.name, [summary.session_id for summary in page.sessions])
    return SessionListing(tuple(_listed(summary, held.get(summary.session_id)) for summary in page.sessions), page.next_cursor)


def _listed(summary: SessionSummary, holding: Holding | None) -> ListedSession:
    if holding is None:
        return ListedSession(summary, None, None)
    return ListedSession(summary, None if holding.trashed else holding.chat_id, holding.task_id)
