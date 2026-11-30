"""[INPUT]
- myrm_agent_harness.api.terminal::MAX_TERMINAL_DIMENSION (POS: the largest column or row count a terminal may have)
- app.services.terminal::SessionInfo, SessionKind, Unavailable (POS: the facts of a session, what it is for, why none can be offered)

[OUTPUT]
- TerminalAvailability: whether a terminal can be opened, and if not why
- CreateTerminalRequest: what to open
- TerminalSessionResponse: the facts of one terminal
- ResizeFrame: the control frame a client sends over the stream to resize the window

[POS]
Data contracts of the terminal API. Field names are snake_case, like the workbench console this terminal sits beside.
"""

from __future__ import annotations

from typing import Literal, Self

from myrm_agent_harness.api.terminal import MAX_TERMINAL_DIMENSION
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.terminal import SessionKind, Unavailable


class TerminalAvailability(BaseModel):
    available: bool
    reason: Unavailable | None = Field(
        default=None,
        description="Why no terminal can be opened: the deployment gives users no shell, the connection is not one a shell is given to, or this machine cannot host one",
    )


class CreateTerminalRequest(BaseModel):
    kind: SessionKind = SessionKind.SHELL
    chat_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        description="Chat whose workspace a shell starts in; without one it starts in the user's home",
    )
    backend: str | None = Field(default=None, min_length=1, description="Agent whose CLI login a login terminal runs")
    account: str | None = Field(default=None, description="Named account to log in to; omitted: the login in the CLI's own home")
    remote: bool = Field(
        default=False,
        description="The browser that signs in is on another machine than this server, so the CLI is asked for a login that works from there",
    )
    columns: int = Field(default=80, ge=1, le=MAX_TERMINAL_DIMENSION)
    rows: int = Field(default=24, ge=1, le=MAX_TERMINAL_DIMENSION)

    @model_validator(mode="after")
    def _fields_belong_to_kind(self) -> Self:
        if self.kind is SessionKind.LOGIN and self.backend is None:
            msg = "A login terminal needs the backend to log in to"
            raise ValueError(msg)
        if self.kind is SessionKind.SHELL and (self.backend is not None or self.account is not None):
            msg = "backend and account belong to a login terminal"
            raise ValueError(msg)
        return self


class TerminalSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: SessionKind
    program: str
    chat_id: str | None
    backend: str | None
    account: str | None
    columns: int
    rows: int
    created_at: float
    exit_code: int | None = Field(description="None while the process runs")


class ResizeFrame(BaseModel):
    type: Literal["resize"]
    columns: int = Field(ge=1, le=MAX_TERMINAL_DIMENSION)
    rows: int = Field(ge=1, le=MAX_TERMINAL_DIMENSION)
