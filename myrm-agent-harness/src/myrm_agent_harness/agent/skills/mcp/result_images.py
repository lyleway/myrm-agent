"""The pictures a tool returns to a script: saved as files, never handed over as pixels.

[INPUT]
- utils.mime_types::sniff_image_mime, extension_for_mime, VISION_IMAGE_MIME_TYPES (POS: image type from magic bytes, and the formats a vision model takes)
- utils.image_utils::MAX_IMAGE_READ_BYTES (POS: the largest image file the reader takes into memory)
- toolkits.code_execution.executors.base::CodeExecutor (POS: the execution backend whose file API writes the pictures)

[OUTPUT]
- ResultImageStore: saves the pictures of one execution's tool results and records where they went
- MAX_IMAGES_PER_RESULT: how many pictures of one result are kept
- images_dir: the workspace-relative folder one chat's result pictures go to

[POS]
An MCP tool may return a picture next to its text. A script that received it as base64 would hold megabytes it cannot
read through its stdout, and the host would carry them through the IPC response, the call preview and the result
cache. The proxy hands every raw result to ``ResultImageStore.externalize`` first: each picture is written through the
executor's file API (the boundary and write guards the file tools meet) into the chat's folder under ``.context``,
where the context retention task cleans it, and the script receives ``{"type": "image", "path", "mime_type",
"bytes"}`` in its place. The paths the store recorded join the generated files of the bash result, so a vision model
sees these pictures the way it sees a chart a script drew. A picture the store cannot keep becomes a text note, never
base64.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from typing import TYPE_CHECKING, Final

from myrm_agent_harness.utils.image_utils import MAX_IMAGE_READ_BYTES
from myrm_agent_harness.utils.mime_types import VISION_IMAGE_MIME_TYPES, extension_for_mime, sniff_image_mime

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

logger = logging.getLogger(__name__)

MAX_IMAGES_PER_RESULT: Final = 8
"""Pictures of one result that are saved; the later ones become notes. A script reads a result, it does not look at it."""

_MAX_BASE64_CHARS: Final = (MAX_IMAGE_READ_BYTES + 2) // 3 * 4
"""Encoded length of the largest picture the reader takes: a longer payload is refused before it is decoded."""
_NAME_HEX_CHARS: Final = 16


def images_dir(session_id: str) -> str:
    """Workspace-relative folder of one chat's result pictures, ``.context/{chat}/mcp_images``, beside its evicted outputs."""
    from myrm_agent_harness.agent.context_management.infra.evicted import normalize_delivery_chat_id
    from myrm_agent_harness.runtime.paths.execution_paths import CONTEXT_SUBDIRS, sanitize_path_segment

    chat = sanitize_path_segment(normalize_delivery_chat_id(session_id))
    return f".context/{chat}/{CONTEXT_SUBDIRS['mcp_images']}"


class _NotSavedError(Exception):
    """A picture that was not kept; the message is the reason the script is told."""


class ResultImageStore:
    """Saves the pictures in one execution's tool results and remembers where it put them.

    One store belongs to one execution (``CallerScope`` carries it), so ``saved`` is exactly what that execution
    produced. A store without an executor or a folder saves nothing: every picture it meets becomes a note.
    """

    def __init__(self, executor: CodeExecutor | None = None, directory: str | None = None) -> None:
        self._executor = executor
        self._directory = directory
        self._saved: list[str] = []

    @property
    def saved(self) -> tuple[str, ...]:
        """The workspace-relative paths of the pictures saved so far, in the order they arrived, each once."""
        return tuple(self._saved)

    async def externalize(self, raw_result: object) -> object:
        """``raw_result`` with each picture replaced by a reference to its file, or by a note when it cannot be kept.

        Reads the shapes a tool call returns: a ``(content, artifact)`` tuple (only the content can hold pictures a
        script would see), a list of blocks, and a single block. What is not a picture comes back unchanged, and so
        does a picture that only names a ``url``: it carries no pixels.
        """
        if isinstance(raw_result, tuple) and raw_result:
            return (await self.externalize(raw_result[0]), *raw_result[1:])
        if isinstance(raw_result, dict):
            pixels = _pixels(raw_result)
            return raw_result if pixels is None else await self._save_or_note(pixels, keep=True)
        if not isinstance(raw_result, list):
            return raw_result

        blocks: list[object] = []
        pictures = 0
        for block in raw_result:
            pixels = _pixels(block)
            if pixels is None:
                blocks.append(block)
                continue
            pictures += 1
            blocks.append(await self._save_or_note(pixels, keep=pictures <= MAX_IMAGES_PER_RESULT))
        return blocks

    async def _save_or_note(self, pixels: str, *, keep: bool) -> dict[str, object]:
        if not keep:
            return _note(f"only the first {MAX_IMAGES_PER_RESULT} pictures of a result are kept")
        try:
            return await self._save(pixels)
        except _NotSavedError as refusal:
            return _note(str(refusal))

    async def _save(self, pixels: str) -> dict[str, object]:
        """The reference to the saved picture.

        The picture's type is read from its bytes: what the server declared is never trusted, and only the formats a
        vision model takes are kept. The name is the digest of the bytes, so one picture returned twice is one file.
        Line breaks inside the base64 are tolerated (a server may wrap it); any other stray character is not.
        """
        if self._executor is None or self._directory is None:
            raise _NotSavedError("there is no workspace to save it in")
        if len(pixels) > _MAX_BASE64_CHARS:
            raise _NotSavedError("it is too large")
        try:
            data = base64.b64decode("".join(pixels.split()), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise _NotSavedError("its data is not valid base64") from exc
        mime = sniff_image_mime(data)
        if mime not in VISION_IMAGE_MIME_TYPES:
            raise _NotSavedError("it is not a PNG, JPEG, GIF or WebP picture")

        path = f"{self._directory}/{hashlib.sha256(data).hexdigest()[:_NAME_HEX_CHARS]}.{extension_for_mime(mime)}"
        try:
            await self._executor.write_file_bytes(path, data)
        except Exception as exc:
            # The call that returned the picture already succeeded: a folder that refuses the write costs the picture, not the call.
            logger.warning("A tool's picture was not saved to %s: %s", path, exc)
            raise _NotSavedError("it could not be written to the workspace") from exc
        if path not in self._saved:
            self._saved.append(path)
        return {"type": "image", "path": path, "mime_type": mime, "bytes": len(data)}


def _pixels(block: object) -> str | None:
    """The base64 payload of an image block that carries its pixels; ``None`` for any other block."""
    if not isinstance(block, dict) or block.get("type") != "image":
        return None
    for key in ("base64", "data"):
        value = block.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _note(reason: str) -> dict[str, object]:
    return {"type": "text", "text": f"[picture not kept: {reason}]"}
