"""The sessions Claude Code keeps under its home: listed from its project folders, read with its own parser.

[INPUT]
- .claude_entries::clean_prompt, cwd_of, message_of, parse_timestamp, read_entry
- .claude_parser::ClaudeTranscriptParser
- .sessions::DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, SessionPage, SessionSourceError, SessionSourceErrorCode, SessionSummary, title_of
- .types::TranscriptParseResult

[OUTPUT]
- ClaudeSessionSource: a ``SessionSource`` over ``<home>/projects/<folder>/<session>.jsonl``
- project_folder: the name Claude Code gives the folder of a working directory's sessions

[POS]
runtime/context/transcripts/claude_sessions.py
Claude Code has no command that lists its sessions, so its files are the list. Listing costs one ``stat`` per file and a
read of the head of only the files on the page; nothing is read in full until a session is opened.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from .claude_entries import clean_prompt, cwd_of, message_of, parse_timestamp, read_entry
from .claude_parser import ClaudeTranscriptParser
from .sessions import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    SessionPage,
    SessionSourceError,
    SessionSourceErrorCode,
    SessionSummary,
    title_of,
)
from .types import TranscriptParseResult

# How far into a file the first prompt and the folder are looked for: they come within the first few entries, and a
# prompt that carries pasted images is a line of several megabytes.
_PEEK_BYTES = 4 * 1024 * 1024
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# A session is read whole: past this size reading one would hold the host's memory for minutes, and the largest of
# thousands of real sessions was 18 MiB.
_MAX_SESSION_BYTES = 128 * 1024 * 1024
_FOLDER_SEPARATORS = re.compile(r"[^A-Za-z0-9]")
# A sub-agent's own conversation is a file of its own; it is not a conversation anyone resumes.
_SUB_AGENT_PREFIX = "agent-"


def project_folder(cwd: str) -> str:
    """The folder under ``projects`` that holds the sessions of ``cwd``: every character that is not a letter or a digit is a dash."""
    return _FOLDER_SEPARATORS.sub("-", cwd)


def _read(path: Path) -> TranscriptParseResult:
    size = path.stat().st_size
    if size > _MAX_SESSION_BYTES:
        raise SessionSourceError(
            SessionSourceErrorCode.TOO_LARGE,
            f"The session is {size // 2**20} MiB; one over {_MAX_SESSION_BYTES // 2**20} MiB is not read",
        )
    return ClaudeTranscriptParser(sandbox_root=None).parse_file(path)


@dataclass(frozen=True, slots=True)
class _File:
    modified_ns: int
    session_id: str
    path: Path

    @property
    def position(self) -> tuple[int, str]:
        return self.modified_ns, self.session_id


@dataclass(frozen=True, slots=True)
class _Head:
    title: str
    cwd: str | None
    started_at: float


def _head(path: Path) -> _Head:
    """The first prompt, the folder and the start time of a session, from the top of its file."""
    title, cwd, started_at, seen = "", None, 0.0, 0
    try:
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                seen += len(line)
                if (entry := read_entry(line)) is not None:
                    cwd = cwd or cwd_of(entry)
                    started_at = started_at or parse_timestamp(entry.get("timestamp"))
                    message = message_of(entry)
                    if not title and message is not None and message.role == "user" and not message.is_meta:
                        title = title_of(clean_prompt(message.text))
                if (title and cwd) or seen > _PEEK_BYTES:
                    break
    except OSError:
        return _Head("", None, 0.0)
    return _Head(title, cwd, started_at)


def _files(projects: Path, cwd: str | None) -> list[_File]:
    """Every session file of ``cwd``'s folder (of every folder when None), most recently used first."""
    folders = [projects / project_folder(cwd)] if cwd else _subfolders(projects)
    found: list[_File] = []
    for folder in folders:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if not name.endswith(".jsonl") or name.startswith(_SUB_AGENT_PREFIX):
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue
            if entry.is_file():
                found.append(_File(stat.st_mtime_ns, name.removesuffix(".jsonl"), Path(entry.path)))
    found.sort(key=lambda file: file.position, reverse=True)
    return found


def _subfolders(projects: Path) -> list[Path]:
    try:
        return [Path(entry.path) for entry in os.scandir(projects) if entry.is_dir()]
    except OSError:
        return []


def _decode(cursor: str) -> tuple[int, str]:
    modified, _, session_id = cursor.partition(":")
    if not modified.isdigit() or not session_id:
        raise SessionSourceError(SessionSourceErrorCode.INVALID_CURSOR, "The cursor is not one this source issued")
    return int(modified), session_id


def _same_folder(recorded: str | None, wanted: str) -> bool:
    return recorded is not None and os.path.normpath(recorded) == os.path.normpath(wanted)


def _page(projects: Path, cwd: str | None, limit: int, cursor: str | None) -> SessionPage:
    files = _files(projects, cwd)
    if cursor is not None:
        after = _decode(cursor)
        files = [file for file in files if file.position < after]
    listed: list[SessionSummary] = []
    examined = 0
    for file in files:
        examined += 1
        head = _head(file.path)
        # A folder name does not say which folder it was made from (``/a/b-c`` and ``/a/b/c`` share one), and a file with no
        # prompt in it is not a conversation anyone had.
        if not head.title or (cwd is not None and not _same_folder(head.cwd, cwd)):
            continue
        listed.append(
            SessionSummary(
                session_id=file.session_id,
                title=head.title,
                cwd=head.cwd,
                created_at=head.started_at,
                updated_at=file.modified_ns / 1e9,
            )
        )
        if len(listed) == limit:
            break
    more = len(listed) == limit and examined < len(files)
    return SessionPage(
        tuple(listed), f"{files[examined - 1].modified_ns}:{files[examined - 1].session_id}" if more else None
    )


class ClaudeSessionSource:
    """The sessions of one Claude Code home (the account's, or Claude Code's own)."""

    needs_folder: ClassVar[bool] = False

    def __init__(self, home: Path) -> None:
        self._projects = home / "projects"

    async def list_sessions(
        self, *, cwd: str | None = None, limit: int = DEFAULT_PAGE_SIZE, cursor: str | None = None
    ) -> SessionPage:
        return await asyncio.to_thread(_page, self._projects, cwd, max(1, min(limit, MAX_PAGE_SIZE)), cursor)

    async def read_session(self, session_id: str, *, cwd: str | None = None) -> TranscriptParseResult:
        path = self._locate(session_id)
        if path is None:
            raise SessionSourceError(SessionSourceErrorCode.NOT_FOUND, f"Claude Code has no session {session_id!r}")
        try:
            return await asyncio.to_thread(_read, path)
        except OSError as exc:
            raise SessionSourceError(
                SessionSourceErrorCode.UNAVAILABLE, f"The session could not be read: {exc}"
            ) from exc

    def _locate(self, session_id: str) -> Path | None:
        if not _SESSION_ID.fullmatch(session_id):
            return None
        for folder in _subfolders(self._projects):
            candidate = folder / f"{session_id}.jsonl"
            if candidate.is_file():
                return candidate
        return None
