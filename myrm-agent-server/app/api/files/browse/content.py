"""[INPUT]
- .common (POS: shared router, models and helpers)
- app.api.files.scan_slot::run_scan (POS: runs a blocking workspace scan off the event loop, one at a time)

[OUTPUT]
- browse_content

[POS]
Workspace browse API: file content preview/download. Everything that touches the file system (resolving the path,
judging it, reading a text file) is one synchronous function the handler runs through ``run_scan``; a binary file is
only judged there, and ``FileResponse`` streams it afterwards.
"""

from __future__ import annotations

import mimetypes
import os
from dataclasses import dataclass

from fastapi import Query
from fastapi.responses import FileResponse, Response

from app.api.files.content_disposition import build_content_disposition
from app.api.files.scan_slot import run_scan
from app.core.utils.errors import validation_error

from .common import (
    _MAX_CONTENT_SIZE,
    _is_text_file,
    _is_within_boundary,
    router,
)


@dataclass(frozen=True, slots=True)
class _Preview:
    """A file that passed every check: its text, or ``None`` for a binary file that is streamed from ``path``."""

    path: str
    media_type: str
    headers: dict[str, str]
    content: bytes | None


def _read_preview(path: str, workspace: str, download: bool) -> _Preview:
    """Resolve *path* inside *workspace*, judge it, and read it when it is text.

    All of a preview's file-system work in one piece, so the handler takes it off the event loop in one go.
    """
    from myrm_agent_harness.agent.security.path_security import is_dangerous_path, is_sensitive_file

    workspace_resolved = os.path.realpath(os.path.expanduser(workspace))
    raw_path = os.path.expanduser(path)
    if os.path.isabs(raw_path):
        resolved = os.path.realpath(raw_path)
    else:
        resolved = os.path.realpath(os.path.join(workspace_resolved, raw_path))

    if is_dangerous_path(resolved):
        raise validation_error(f"Access denied: {path}")

    if not _is_within_boundary(resolved, workspace_resolved):
        raise validation_error("File is outside workspace boundary")

    if is_sensitive_file(resolved):
        raise validation_error("Access denied: sensitive file")

    if not os.path.isfile(resolved):
        raise validation_error(f"Not a file: {path}")

    file_size = os.path.getsize(resolved)

    filename = os.path.basename(resolved)
    content_type, _ = mimetypes.guess_type(filename)
    is_text = _is_text_file(filename)
    if content_type is None:
        content_type = "text/plain" if is_text else "application/octet-stream"

    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": build_content_disposition(disposition, filename),
    }

    # Binary files are streamed in full (no truncation) so rich media
    # previews — images, PDFs, audio/video, office docs — render correctly.
    # FileResponse handles HTTP Range requests, enabling seeking for media.
    if not is_text:
        return _Preview(path=resolved, media_type=content_type, headers=headers, content=None)

    is_truncated = file_size > _MAX_CONTENT_SIZE

    try:
        with open(resolved, "rb") as f:
            if is_truncated:
                content = f.read(_MAX_CONTENT_SIZE)
            else:
                content = f.read()
    except PermissionError:
        raise validation_error(f"Permission denied: {path}") from None
    except OSError as e:
        raise validation_error(f"Cannot read file: {e}") from e

    headers["Content-Length"] = str(len(content))
    if is_truncated:
        headers["X-Content-Truncated"] = "true"

    return _Preview(path=resolved, media_type=content_type, headers=headers, content=content)


@router.get("/browse/content", response_model=None)
async def browse_content(
    path: str = Query(
        ...,
        description="Absolute file path, or path relative to the resolved workspace when using chat_id/workspace",
    ),
    workspace: str | None = Query(None, description="Workspace root boundary (omit when chat_id is provided)"),
    chat_id: str | None = Query(
        None,
        description="Chat id — resolves workspace root via Chat metadata (JIT sandbox bind when unset)",
    ),
    download: bool = Query(False, description="True to trigger download instead of inline preview"),
) -> Response:
    """Read file content for preview or download.

    Text files are returned inline with a 1MB truncation guard. Binary
    files (images/PDF/audio/video/office docs) are streamed in full via
    ``FileResponse`` — no size limit, with HTTP Range support so rich
    media previews and seeking work for large files.

    Either ``workspace`` or ``chat_id`` must be provided so the server can
    establish the allowed root (matches Active Files previews when the
    UI has not yet synced ``workspace_dir`` into client state).
    """
    from app.services.chat.chat_service import ChatService

    if workspace and workspace.strip():
        workspace_root = workspace.strip()
    elif chat_id and chat_id.strip():
        from app.services.chat.effective_workspace import resolve_effective_chat_workspace

        meta = await ChatService.get_chat_metadata(chat_id.strip())
        if meta is None:
            raise validation_error("Unknown chat_id")
        ws = await resolve_effective_chat_workspace(
            meta,
            jit_fallback=True,
            persist_jit=False,
        )
        if not ws:
            raise validation_error("Could not resolve workspace for chat")
        workspace_root = ws.strip()
    else:
        raise validation_error("Either workspace or chat_id is required")

    preview = await run_scan(_read_preview, path, workspace_root, download)
    if preview.content is None:
        return FileResponse(preview.path, media_type=preview.media_type, headers=preview.headers)
    return Response(content=preview.content, media_type=preview.media_type, headers=preview.headers)
