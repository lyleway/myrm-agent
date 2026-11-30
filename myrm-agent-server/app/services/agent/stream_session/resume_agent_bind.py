"""Run a resumed turn as the agent that asked for the approval.

[INPUT]
- app.services.agent.params::AgentRequest (POS: agent_id that every consumer of the turn reads)
- app.services.chat.chat_service::ChatService (POS: chat row whose agent_id is the agent of the last turn that ran)

[OUTPUT]
- bind_resumed_agent: sets a resume request's agent_id to the agent the chat row stores

[POS]
A resume carries only the answer, yet the chat's wiki, memory and security profile follow the agent id, so the resumed turn
must run as the agent of the turn that parked. That is the agent the chat row stores: a new message is refused while an
approval waits and retires any other parked card, so no later turn can have replaced it. The agent the client names is not
consulted: a page that has not re-bound its agent after a reload, or that answers the card of another chat, names the
wrong one. A chat row that stores no agent leaves the request as it is.
"""

from __future__ import annotations

from app.services.agent.params import AgentRequest

# What the first turn stores when it names no agent (stream_session.chat_history_bootstrap).
_NO_AGENT = "default"


async def bind_resumed_agent(request: AgentRequest) -> None:
    """Make a resume run as the agent the chat row stores.

    A failed read is not swallowed: running the turn as another agent would put what it writes in that agent's wiki.
    """
    if request.resume_value is None or not request.chat_id:
        return

    from app.services.chat.chat_service import ChatService

    chat = await ChatService.get_chat_metadata(request.chat_id)
    stored = chat.agent_id if chat is not None else None
    if stored and stored != _NO_AGENT:
        request.agent_id = stored
