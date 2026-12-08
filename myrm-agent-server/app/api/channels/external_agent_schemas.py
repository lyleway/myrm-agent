"""Pydantic schemas of the external-agent check of the channels API.

[INPUT]
- api.channels.schemas::ReasonedTestResponse (POS: the verdict every connection check shares, with its failure reason)

[OUTPUT]
- ExternalAgentTestRequest: one saved entry of an external agent, as the settings form saves it
- ExternalAgentTestResponse: the verdict, with what the agent says of itself and the command that signs it in

[POS]
Request and response models of ``POST /external-agents/test``, the check of one external-agent entry.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.api.channels.schemas import ReasonedTestResponse


class ExternalAgentTestRequest(BaseModel):
    """An external agent as the settings form saves it: the check judges that entry the way a turn would.

    Only the fields a turn reads are named here; the rest of the saved entry is ignored.
    """

    name: str = Field(..., min_length=1)
    command: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    agent_type: str = Field(default="cli", alias="type")
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] | None = None
    account: str | None = None
    permission_mode: str | None = Field(default=None, alias="permissionMode")
    ask_mode: str | None = Field(default=None, alias="askMode")
    auth_mode: str | None = Field(default=None, alias="authMode")


class ExternalAgentTestResponse(ReasonedTestResponse):
    """The verdict on an external agent: ``agentVersion`` is what the agent says of itself, and ``loginCommand`` is the
    command a person runs in a terminal to sign in, which the server shows and never runs."""

    agent_version: str | None = Field(default=None, alias="agentVersion")
    login_command: str | None = Field(default=None, alias="loginCommand")

    class Config:
        populate_by_name = True
