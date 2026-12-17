"""What an ACP agent said it can do in ``initialize``.

[INPUT]
- acp.schema::InitializeResponse (POS: ACP SDK; optional extra, imported for typing only)
- toolkits.acp.drivers::DriverSpec (POS: The contract of every known agent; imported for typing only)

[OUTPUT]
- AgentCapabilities: the capabilities of one agent that the runtime acts on

[POS]
ACP capability negotiation. Every optional ACP method is conditional on what the agent advertised, and an agent is not
asked for what it did not advertise (Gemini answers ``session/resume`` with "method not found"), so the runtime decides
by this record alone. A capability enters it together with the code that acts on it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from acp.schema import InitializeResponse

    from myrm_agent_harness.toolkits.acp.drivers import DriverSpec


@dataclass(frozen=True, slots=True)
class AgentCapabilities:
    """The capabilities of one agent process; everything it did not advertise is False."""

    # ``promptCapabilities.image``: the prompt may carry image content blocks.
    image_prompts: bool = False
    # ``loadSession``: ``session/load`` continues a stored session and replays its history as updates.
    load_session: bool = False
    # ``sessionCapabilities.list``: ``session/list`` lists the sessions the agent keeps, so a host need not scan its files.
    list_sessions: bool = False
    # ``sessionCapabilities.resume``: ``session/resume`` continues a stored session without replaying it.
    resume_session: bool = False
    # ``sessionCapabilities.close``: ``session/close`` frees an open session.
    close_session: bool = False
    # ``sessionCapabilities.delete``: ``session/delete`` removes a session the agent keeps, so a probe leaves no record.
    delete_session: bool = False
    # ``mcpCapabilities.http``: a session may be given an MCP server to connect to over HTTP (stdio servers need no
    # advertisement: every agent takes them).
    mcp_http: bool = False
    # ``sessionCapabilities.additionalDirectories``: a session may be opened or reopened with workspace folders beside
    # its ``cwd``, unless the agent takes them only at creation (see ``of``).
    additional_directories: bool = False

    @classmethod
    def of(cls, response: InitializeResponse, contract: DriverSpec | None = None) -> AgentCapabilities:
        """The capabilities ``response`` advertises, as the host can use them.

        An agent whose ``contract`` says it takes folders only when it creates a session (``roots_at_create_only``)
        keeps the folders of a resumed session as they were, so the host could not keep them in step with a turn: it is
        not given ``additionalDirectories``.
        """
        advertised = response.agent_capabilities
        if advertised is None:
            return cls()
        sessions = advertised.session_capabilities
        prompts = advertised.prompt_capabilities
        mcp = advertised.mcp_capabilities
        folders = sessions is not None and sessions.additional_directories is not None
        create_only = contract is not None and contract.roots_at_create_only
        return cls(
            image_prompts=prompts is not None and bool(prompts.image),
            load_session=bool(advertised.load_session),
            list_sessions=sessions is not None and sessions.list is not None,
            resume_session=sessions is not None and sessions.resume is not None,
            close_session=sessions is not None and sessions.close is not None,
            delete_session=sessions is not None and sessions.delete is not None,
            mcp_http=mcp is not None and bool(mcp.http),
            additional_directories=folders and not create_only,
        )
