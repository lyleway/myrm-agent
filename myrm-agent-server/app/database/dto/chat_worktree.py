"""Chat worktree DTO.

[INPUT]
- pydantic (POS: validation and ORM-attribute reading)

[OUTPUT]
- ChatWorktreeDTO: one isolated working copy of a chat, as the services read and write it

[POS]
The value the session worktree service passes around instead of an ORM row, so a row never outlives its session.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ChatWorktreeDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: str
    chat_id: str
    source_root: str
    path: str
    branch: str
    base_branch: str | None
    base_commit: str
    workspace_subpath: str | None
    previous_workspace_dir: str | None
    created_at: datetime | None = None
