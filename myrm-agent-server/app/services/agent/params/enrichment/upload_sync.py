"""
[INPUT]
app.core.storage.service::FilesService (POS: file storage service)
..helpers::_append_text_to_query (POS: query text append that leaves the passed query untouched)

[OUTPUT]
sync_uploaded_files_to_workspace: copy large uploaded files, images and the stored files an @ reference could not inline to workspace
inject_uploaded_files_into_query: append file paths to the user query

[POS]
Uploaded-file workspace sync. Copies attached files from StorageProvider
to the agent workspace so code execution tools (bash, file_read) can access them.
Syncs files exceeding the inline context limit (100 KB) and every image: the model sees an attached image as a
content block with no name, so the workspace path is the only handle it can pass to ``image_tool`` to edit it.
A stored file an @ reference could not inline is synced whatever its size: the workspace path is the only way left to read it.
The copy is written on a worker thread, so a large file does not hold up the event loop, and a file the workspace already
holds with the same bytes is reused instead of copied again, so a file referenced in several turns keeps one path.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Collection
from pathlib import Path
from xml.sax.saxutils import quoteattr

from ..helpers import _append_text_to_query
from ..models import MultimodalQuery

logger = logging.getLogger(__name__)

_SYNC_THRESHOLD_BYTES = 100 * 1024  # 100 KB — matches _MENTION_MAX_INLINE_BYTES
_UPLOADED_DIR_NAME = "_uploaded"
_MAX_SYNC_FILES = 20
_MAX_SYNC_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MB of new copies per call
_COMPARE_CHUNK_BYTES = 1024 * 1024


async def sync_uploaded_files_to_workspace(
    file_ids: list[str],
    workspace_dir: str,
    always_sync_ids: Collection[str] = (),
) -> list[tuple[str, str]]:
    """Copy uploaded files from StorageProvider to ``{workspace_dir}/_uploaded/``.

    Copies files whose size exceeds *_SYNC_THRESHOLD_BYTES*, every image and every file named in *always_sync_ids*,
    whatever its size. A file whose bytes the directory already holds is listed under that path and not copied again.
    Returns a list of ``(filename, workspace_relative_path)`` tuples for
    successfully synced files.
    """
    from app.core.storage import files_service

    uploaded_dir = os.path.join(workspace_dir, _UPLOADED_DIR_NAME)
    synced: list[tuple[str, str]] = []
    total_bytes = 0

    for file_id in file_ids[:_MAX_SYNC_FILES]:
        try:
            file_meta = await files_service.get_file(file_id)
            if file_meta is None:
                logger.debug("Uploaded file %s not found, skipping sync", file_id)
                continue

            if (
                file_id not in always_sync_ids
                and file_meta.size <= _SYNC_THRESHOLD_BYTES
                and not file_meta.content_type.startswith("image/")
            ):
                continue

            if total_bytes + file_meta.size > _MAX_SYNC_TOTAL_BYTES:
                logger.warning(
                    "Skipping file %s (%d bytes): would exceed %d MB sync budget",
                    file_id,
                    file_meta.size,
                    _MAX_SYNC_TOTAL_BYTES // (1024 * 1024),
                )
                continue

            content = await files_service.get_file_content_by_path(file_meta.storage_path)
            if content is None:
                logger.warning("Could not read content for file %s", file_id)
                continue

            stored_name, written = await asyncio.to_thread(
                _store_copy, uploaded_dir, _sanitize_filename(file_meta.filename), content
            )
            rel_path = os.path.join(_UPLOADED_DIR_NAME, stored_name)
            synced.append((file_meta.filename, rel_path))
            if written:
                total_bytes += file_meta.size
            logger.info(
                "Synced uploaded file %s → %s (%d bytes, %s)",
                file_id,
                rel_path,
                file_meta.size,
                "copied" if written else "already in the workspace",
            )

        except Exception:
            logger.warning("Failed to sync uploaded file %s", file_id, exc_info=True)

    return synced


def inject_uploaded_files_into_query(query: MultimodalQuery, synced_files: list[tuple[str, str]]) -> MultimodalQuery:
    """Append the workspace paths of the uploaded files to the user query."""
    if not synced_files:
        return query

    file_lines = [
        f"  <file name={quoteattr(original_name)} workspace_path={quoteattr(rel_path)}/>"
        for original_name, rel_path in synced_files
    ]
    context = "\n".join(["<uploaded_files_in_workspace>", *file_lines, "</uploaded_files_in_workspace>"])
    return _append_text_to_query(query, context, separator="\n\n")


def _store_copy(uploaded_dir: str, safe_name: str, content: bytes) -> tuple[str, bool]:
    """Put *content* in *uploaded_dir* and return the name it sits under and whether bytes were written.

    The name is *safe_name*, or ``stem_N`` when a different file holds it; a file that already holds exactly *content*
    is reused, so the same upload keeps one path across turns. Exclusive creation means a name taken in the meantime
    moves on to the next suffix instead of being overwritten.
    """
    os.makedirs(uploaded_dir, exist_ok=True)
    stem, suffix = Path(safe_name).stem, Path(safe_name).suffix
    name, counter = safe_name, 0
    while True:
        path = os.path.join(uploaded_dir, name)
        try:
            with open(path, "xb") as f:
                f.write(content)
            return name, True
        except FileExistsError:
            if _holds(path, content):
                return name, False
        counter += 1
        name = f"{stem}_{counter}{suffix}"


def _holds(path: str, content: bytes) -> bool:
    """Whether the file at *path* holds exactly *content*, compared chunk by chunk so nothing is loaded twice."""
    try:
        if os.path.getsize(path) != len(content):
            return False
        with open(path, "rb") as f:
            return all(
                f.read(_COMPARE_CHUNK_BYTES) == content[start : start + _COMPARE_CHUNK_BYTES]
                for start in range(0, len(content), _COMPARE_CHUNK_BYTES)
            )
    except OSError:
        return False


def _sanitize_filename(filename: str) -> str:
    """Remove path separators and null bytes from a filename."""
    name = os.path.basename(filename)
    name = name.replace("\0", "").replace("/", "_").replace("\\", "_")
    return name or "unnamed_file"
