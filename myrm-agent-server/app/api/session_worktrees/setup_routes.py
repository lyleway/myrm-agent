"""How a new copy is prepared: the files to copy, the directories to link and the user's own command.

[INPUT]
- app.api.session_worktrees.errors::command_unavailable_for (POS: whether this connection may set the command)
- app.api.session_worktrees.schemas::SetupSettings, SetupSettingsResponse (POS: data contracts)
- app.services.workspace.session_worktree.settings (POS: the stored setting)

[OUTPUT]
- router: read and write the setup of new copies

[POS]
The command is a shell line that runs as the user on this machine whenever a copy is made, so only a connection the
server trusts with the machine's own tools may write it: a refused write answers 403 and changes nothing, so a remote
client can never plant a line a local one later runs. The files and directories are free to every connection.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.session_worktrees.errors import command_unavailable_for, refusal
from app.api.session_worktrees.schemas import SetupSettings, SetupSettingsResponse
from app.services.workspace.session_worktree.settings import load_setup, save_setup

router = APIRouter()


@router.get("", response_model=SetupSettingsResponse)
async def read_setup(request: Request) -> SetupSettingsResponse:
    settings = SetupSettings.from_setup(await load_setup())
    return SetupSettingsResponse(**settings.model_dump(), command_unavailable=command_unavailable_for(request))


@router.put("", response_model=SetupSettingsResponse)
async def write_setup(body: SetupSettings, request: Request) -> SetupSettingsResponse:
    """Replace the setup. A command that differs from the stored one is refused to a connection that may not set it."""
    unavailable = command_unavailable_for(request)
    stored = await load_setup()
    wanted = body.to_setup()
    if unavailable is not None and wanted.command != stored.command:
        raise refusal(unavailable)
    saved = await save_setup(wanted)
    return SetupSettingsResponse(**SetupSettings.from_setup(saved).model_dump(), command_unavailable=unavailable)
