"""API endpoint for importing external session transcripts directly into chats.

[INPUT]
- ImportTranscriptRequest / Multipart File: Raw JSON / JSONL external transcript payload
- db: AsyncSession database dependency

[OUTPUT]
- ImportTranscriptResponse: Created chat ID, title, and token reduction metrics

[POS]
app/api/chats/chat/import_session.py
Enables zero-friction one-click import of a pasted or uploaded conversation transcript (JSONL or plain text)
directly from chat sidebar or creation dialog with strict Prompt Cache affinity.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from myrm_agent_harness.runtime.context.transcripts import CleanTranscriptReducer
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import get_db
from app.database.models import Chat, Message
from app.services.workspace.workspace_path_policy import (
    WorkspacePathValidationError,
    resolve_workspace_path,
    workspace_path_http_error,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="", tags=["chat-import"])


class ImportTranscriptRequest(BaseModel):
    """Payload for importing a raw transcript string."""

    raw_content: str = Field(..., description="Raw JSON or JSONL transcript string")
    target_workspace: str | None = Field(None, description="Optional target workspace directory")
    target_agent_id: str | None = Field(None, description="Optional target agent id")
    title_override: str | None = Field(None, description="Optional custom title for the imported session")


class ImportTranscriptResponse(BaseModel):
    """Result of external session transcript import."""

    ok: bool = True
    chat_id: str
    title: str
    turns_count: int
    source_platform: str
    raw_tokens_estimate: int
    clean_tokens_estimate: int
    reduction_ratio: float


@router.post("/import-transcript", response_model=ImportTranscriptResponse)
async def import_transcript_json(
    req: ImportTranscriptRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ImportTranscriptResponse:
    """Import a raw JSON/JSONL transcript text directly into a native chat."""
    if not req.raw_content.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Transcript content cannot be empty",
        )

    return await _process_import(
        raw_content=req.raw_content,
        target_workspace=req.target_workspace,
        target_agent_id=req.target_agent_id,
        title_override=req.title_override,
        db=db,
    )


@router.post("/import-transcript/file", response_model=ImportTranscriptResponse)
async def import_transcript_file(
    db: Annotated[AsyncSession, Depends(get_db)],
    file: UploadFile = File(...),
    target_workspace: Annotated[str | None, Form()] = None,
    target_agent_id: Annotated[str | None, Form()] = None,
    title_override: Annotated[str | None, Form()] = None,
) -> ImportTranscriptResponse:
    """Import an uploaded JSON/JSONL transcript file directly into a native chat."""
    content_bytes = await file.read()
    raw_content = content_bytes.decode("utf-8", errors="replace").strip()
    if not raw_content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )

    return await _process_import(
        raw_content=raw_content,
        target_workspace=target_workspace,
        target_agent_id=target_agent_id,
        title_override=title_override or file.filename,
        db=db,
    )


def _import_workspace_dir(target_workspace: str | None, transcript_cwd: str | None) -> str | None:
    """Workspace for the imported chat; None leaves it to the chat's own sandbox workspace.

    An explicit target is refused loudly when it cannot be a workspace. The cwd a transcript records is
    untrusted input, so an unusable one is dropped instead of becoming the sandbox write root.
    """
    explicit = (target_workspace or "").strip()
    if explicit:
        try:
            return resolve_workspace_path(explicit, require_directory=True)
        except WorkspacePathValidationError as exc:
            raise workspace_path_http_error(exc, field="target_workspace") from exc

    recorded = (transcript_cwd or "").strip()
    if not recorded:
        return None
    try:
        return resolve_workspace_path(recorded, require_directory=True)
    except WorkspacePathValidationError as exc:
        logger.warning("Ignoring transcript cwd as workspace (%s): %s", exc.issue.value, recorded)
        return None


async def _process_import(
    raw_content: str,
    target_workspace: str | None,
    target_agent_id: str | None,
    title_override: str | None,
    db: AsyncSession,
) -> ImportTranscriptResponse:
    lines = raw_content.splitlines()

    # Pass through CleanTranscriptReducer for Token reduction metrics and secret scrubbing
    clean_res = CleanTranscriptReducer.reduce(lines)
    if not clean_res.turns:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No valid conversational turns could be extracted from transcript",
        )

    chat_id = f"chat_{clean_res.source_tool}_{uuid4().hex[:16]}"
    effective_title = (
        title_override.strip()
        if title_override and title_override.strip()
        else (clean_res.session_title or "Imported Conversation")[:60]
    )
    workspace_dir = _import_workspace_dir(target_workspace, clean_res.cwd)
    now_utc = datetime.now(tz=UTC)

    first_msg = clean_res.turns[0].user_content if clean_res.turns else ""
    last_msg = clean_res.turns[-1].assistant_content if clean_res.turns else ""

    # Create first-class chat (is_incognito=False guarantees sidebar visibility)
    new_chat = Chat(
        id=chat_id,
        agent_id=target_agent_id,
        title=effective_title,
        first_message=first_msg,
        last_message=last_msg,
        action_mode="agent",
        source=f"imported_{clean_res.source_tool}",
        workspace_dir=workspace_dir,
        is_incognito=False,
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(new_chat)

    # Persist turns as Message records
    total_raw_tokens = sum(t.raw_tokens_estimate for t in clean_res.turns)
    total_clean_tokens = sum(t.clean_tokens_estimate for t in clean_res.turns)

    for turn in clean_res.turns:
        # User message
        if turn.user_content:
            u_msg = Message(
                id=f"msg_{chat_id[:24]}_{turn.turn_index}_u",
                chat_id=chat_id,
                role="user",
                content=turn.user_content,
                sent_at=now_utc,
                sent_timezone="UTC",
                created_at=now_utc,
            )
            db.add(u_msg)

        # Assistant message with folded tools
        if turn.assistant_content:
            extra: dict[str, object] = {}
            if turn.tools_summary:
                extra["tools_summary"] = turn.tools_summary

            a_msg = Message(
                id=f"msg_{chat_id[:24]}_{turn.turn_index}_a",
                chat_id=chat_id,
                role="assistant",
                content=turn.assistant_content,
                sent_at=now_utc,
                sent_timezone="UTC",
                extra_data=extra if extra else None,
                created_at=now_utc,
            )
            db.add(a_msg)

    await db.commit()

    return ImportTranscriptResponse(
        ok=True,
        chat_id=chat_id,
        title=effective_title,
        turns_count=len(clean_res.turns),
        source_platform=clean_res.source_tool,
        raw_tokens_estimate=total_raw_tokens,
        clean_tokens_estimate=total_clean_tokens,
        reduction_ratio=clean_res.reduction_ratio,
    )
