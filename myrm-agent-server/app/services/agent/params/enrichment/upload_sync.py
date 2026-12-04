"""
[INPUT]
app.core.storage.service::FilesService (POS: file storage service)
app.core.storage.models::File (POS: stored file metadata)
..helpers::_append_text_to_query (POS: query text append that leaves the passed query untouched)

[OUTPUT]
sync_uploaded_files_to_workspace: copy large uploaded files, images and the stored files an @ reference could not inline to workspace; name the files that had to be copied and were not
inject_uploaded_files_into_query: append file paths to the user query, and the names of the files that have none

[POS]
Uploaded-file workspace sync. Copies attached files from StorageProvider
to the agent workspace so code execution tools (bash, file_read) can access them.
Syncs files exceeding the inline context limit (100 KB) and every image: the model sees an attached image as a
content block with no name, so the workspace path is the only handle it can pass to ``image_tool`` to edit it.
A stored file an @ reference could not inline is synced whatever its size: the workspace path is the only way left to read it.
The copy is written on a worker thread, so a large file does not hold up the event loop, and a file the workspace already
holds with the same bytes is reused instead of copied again, so a file referenced in several turns keeps one path.
A file that had to be copied and was not (the call's file or byte limit was reached, the storage no longer has it, or
reading or writing it failed) is handed back to the caller, and the query names it as a file with no workspace path: the
model is not left to look for a path that was never made.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from xml.sax.saxutils import quoteattr

from ..helpers import _append_text_to_query
from ..models import MultimodalQuery

if TYPE_CHECKING:
    from app.core.storage.models import File

logger = logging.getLogger(__name__)

_SYNC_THRESHOLD_BYTES = 100 * 1024  # 100 KB — matches _MENTION_MAX_INLINE_BYTES
_UPLOADED_DIR_NAME = "_uploaded"
_MAX_SYNC_FILES = 20
_MAX_SYNC_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MB of new copies per call
_COMPARE_CHUNK_BYTES = 1024 * 1024
_OVER_BUDGET = "over_sync_budget"
_OVER_FILE_LIMIT = "over_file_limit"
_NOT_FOUND = "not_found"
_COPY_FAILED = "copy_failed"
# The model reads the block as data: it needs to be told that the files have no path, what of them it still has (an
# attached image is in the message itself) and what to say about the rest.
_NOT_COPIED_NOTICE = (
    "These files could not be copied into the workspace, so they have no path there and no tool can open them. "
    "What this message already shows of them is still yours to use; if the request needs more, "
    "tell the user they could not be read and do not answer as if they had been."
)


def _needs_copy(file_meta: File, always_sync: bool) -> bool:
    """Whether the file must have a workspace copy: the caller named it, it is an image or it exceeds the inline limit."""
    return always_sync or file_meta.size > _SYNC_THRESHOLD_BYTES or file_meta.content_type.startswith("image/")


def _owed_copy_name(file_id: str, file_meta: File | None, always_sync: bool) -> str | None:
    """The name to report a file under if it was owed a workspace copy, else None.

    A file the caller named is always owed one, and is known by its id alone when the storage cannot describe it; any
    other file is owed one when its size or type says so, which takes its metadata.
    """
    if file_meta is None:
        return file_id if always_sync else None
    return file_meta.filename if _needs_copy(file_meta, always_sync) else None


async def sync_uploaded_files_to_workspace(
    file_ids: list[str],
    workspace_dir: str,
    always_sync_ids: Collection[str] = (),
    *,
    not_copied: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    """Copy uploaded files from StorageProvider to ``{workspace_dir}/_uploaded/``.

    Copies files whose size exceeds *_SYNC_THRESHOLD_BYTES*, every image and every file named in *always_sync_ids*,
    whatever its size. A file whose bytes the directory already holds is listed under that path and not copied again.
    Returns a list of ``(filename, workspace_relative_path)`` tuples for
    successfully synced files. A file that had to be copied and was not is appended to *not_copied* as
    ``(filename, reason)``; a file the caller named that the storage cannot describe is reported by its id, and any
    other such file is left out: without its metadata there is no telling whether it needed a copy. Only the first
    *_MAX_SYNC_FILES* ids are looked at, so a request cannot make the server read any number of files: the rest are
    counted in one ``("N more files", reason)`` entry instead of being named.
    """
    from app.core.storage import files_service

    uploaded_dir = os.path.join(workspace_dir, _UPLOADED_DIR_NAME)
    synced: list[tuple[str, str]] = []
    missed = [] if not_copied is None else not_copied
    total_bytes = 0

    for file_id in file_ids[:_MAX_SYNC_FILES]:
        file_meta: File | None = None
        try:
            file_meta = await files_service.get_file(file_id)
            if file_meta is None:
                logger.debug("Uploaded file %s not found, skipping sync", file_id)
                if file_id in always_sync_ids:
                    missed.append((file_id, _NOT_FOUND))
                continue

            if not _needs_copy(file_meta, file_id in always_sync_ids):
                continue

            if total_bytes + file_meta.size > _MAX_SYNC_TOTAL_BYTES:
                logger.warning(
                    "Skipping file %s (%d bytes): would exceed %d MB sync budget",
                    file_id,
                    file_meta.size,
                    _MAX_SYNC_TOTAL_BYTES // (1024 * 1024),
                )
                missed.append((file_meta.filename, _OVER_BUDGET))
                continue

            content = await files_service.get_file_content_by_path(file_meta.storage_path)
            if content is None:
                logger.warning("Could not read content for file %s", file_id)
                missed.append((file_meta.filename, _COPY_FAILED))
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
            owed_name = _owed_copy_name(file_id, file_meta, file_id in always_sync_ids)
            if owed_name is not None:
                missed.append((owed_name, _COPY_FAILED))

    if len(file_ids) > _MAX_SYNC_FILES:
        missed.append((f"{len(file_ids) - _MAX_SYNC_FILES} more files", _OVER_FILE_LIMIT))
    return synced


def inject_uploaded_files_into_query(
    query: MultimodalQuery,
    synced_files: list[tuple[str, str]],
    not_copied: Sequence[tuple[str, str]] = (),
) -> MultimodalQuery:
    """Append the workspace paths of the uploaded files, and the names of those that have none, to the user query."""
    blocks: list[str] = []
    if synced_files:
        file_lines = [
            f"  <file name={quoteattr(original_name)} workspace_path={quoteattr(rel_path)}/>"
            for original_name, rel_path in synced_files
        ]
        blocks.append("\n".join(["<uploaded_files_in_workspace>", *file_lines, "</uploaded_files_in_workspace>"]))
    if not_copied:
        missing_lines = [f"  <file name={quoteattr(name)} reason={quoteattr(reason)}/>" for name, reason in not_copied]
        blocks.append(
            "\n".join(
                ["<uploaded_files_not_in_workspace>", _NOT_COPIED_NOTICE, *missing_lines, "</uploaded_files_not_in_workspace>"]
            )
        )
    if not blocks:
        return query
    return _append_text_to_query(query, "\n".join(blocks), separator="\n\n")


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
