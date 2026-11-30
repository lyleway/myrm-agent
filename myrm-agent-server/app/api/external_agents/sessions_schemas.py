"""Data contracts of the saved-session API.

[INPUT]
- app.services.external_agents.session_import::ImportableAgent, ImportedSession, ListedSession, SessionListing, Unavailable (POS: what the service answers with)

[OUTPUT]
- SessionAgentsResponse / SessionAgentResponse: whether saved sessions can be brought in on this connection, and the agents that keep some
- SavedSessionsResponse / SavedSessionResponse: a page of an agent's saved sessions
- ImportSessionRequest / ImportSessionResponse: bring one into a chat, and where it went

[POS]
Field names are snake_case, like the other APIs of the panels this sits beside. Every reason a client has to tell apart is
an enum value, never text to parse; times are epoch seconds and null when the agent does not say.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.services.external_agents.session_import import (
    ImportableAgent,
    ImportedSession,
    ListedSession,
    SessionListing,
    Unavailable,
)


class SessionAgentResponse(BaseModel):
    name: str
    backend: str = Field(description="The kind of agent: a known agent's name, else the transport it was set up with")
    needs_folder: bool = Field(description="The agent lists its sessions one folder at a time, so a request names the folder")

    @classmethod
    def of(cls, agent: ImportableAgent) -> SessionAgentResponse:
        return cls(name=agent.name, backend=agent.backend, needs_folder=agent.needs_folder)


class SessionAgentsResponse(BaseModel):
    available: bool = Field(description="False when this connection may not bring in saved sessions; nothing else is asked then")
    reason: Unavailable | None = Field(description="Why not, when it is not available")
    agents: list[SessionAgentResponse]


class SavedSessionResponse(BaseModel):
    session_id: str
    title: str
    cwd: str | None = Field(description="The folder the session ran in; null when the agent does not say")
    created_at: float | None
    updated_at: float | None
    chat_id: str | None = Field(description="The chat that already holds the session; opening it beats importing it again")
    task_id: str | None = Field(description="The kanban task that continues the session; it cannot be brought into a chat")

    @classmethod
    def of(cls, listed: ListedSession) -> SavedSessionResponse:
        summary = listed.summary
        return cls(
            session_id=summary.session_id,
            title=summary.title,
            cwd=summary.cwd,
            created_at=summary.created_at or None,
            updated_at=summary.updated_at or None,
            chat_id=listed.chat_id,
            task_id=listed.task_id,
        )


class SavedSessionsResponse(BaseModel):
    sessions: list[SavedSessionResponse]
    next_cursor: str | None = Field(description="Where the next page starts; null after the last")

    @classmethod
    def of(cls, listing: SessionListing) -> SavedSessionsResponse:
        return cls(sessions=[SavedSessionResponse.of(listed) for listed in listing.sessions], next_cursor=listing.next_cursor)


class ImportSessionRequest(BaseModel):
    agent: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    folder: str | None = Field(
        default=None, description="The folder the list was asked about; required for an agent that needs one"
    )


class ImportSessionResponse(BaseModel):
    chat_id: str
    created: bool = Field(description="False when the session was in Myrm already and its chat is returned")
    continues: bool = Field(
        description="The agent can carry on the conversation from the chat; false when it keeps the history only"
    )

    @classmethod
    def of(cls, imported: ImportedSession) -> ImportSessionResponse:
        return cls(chat_id=imported.chat_id, created=imported.created, continues=imported.continues)
