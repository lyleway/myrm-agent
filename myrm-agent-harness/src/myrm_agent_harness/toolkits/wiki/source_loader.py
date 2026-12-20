"""Source loading for Wiki ingestion: the readable text of a web page or a local file, or a reason it has none.

[INPUT]
- toolkits.web_fetch::web_fetch_tools (POS: Global FetchEngine singleton — SSRF-guarded HTTP fetch, YouTube/Bilibili subtitles)
- toolkits.file_parsers::get_parser, is_supported, supported_extensions (POS: Document parsers for PDF, Office, images and more)
- toolkits.file_parsers::TextDecodingError, decode_text_bytes (POS: Text bytes to str: UTF-8, Unicode BOM or an identifiable legacy encoding such as GBK)
- utils.content_sniff::PayloadKind, classify_payload (POS: Tells a binary file from text)
- core.security.path::opened_path, is_content_not_path, is_network_or_nt_path, network_path_refusal (POS: The file the tools open for a typed path; network shares and NT namespaces refused on their text)
- core.context_vars::workspace_root_var (POS: The workspace root of the current run)
- .ingest_chunking::IngestTooLargeError, MAX_INGEST_CHARS (POS: The size one ingest takes)

[OUTPUT]
- SourceLoadError: a source that cannot become readable text; the message names the cause and is safe to show
- fetch_url_markdown: the readable markdown of a URL
- read_local_file: the text of a local file
- looks_like_path: whether an ingestion source is spelled like a local file path, judged on its text alone; the one predicate of the ingest tool's file branch, the MCP adapter's refusal and the permission engine's read check
- resolve_local_source: the file a path-like source names (an error when no file is there), None for a URL or text

[POS]
Turns an ingestion source into text for the raw/ layer. It never invents content: a page that could not be
fetched, a file no parser supports, bytes that are not text and text in an encoding that cannot be identified raise
SourceLoadError, so nothing but real text is written to the knowledge base and compiled. A source spelled like a
path is a file or an error and never text, so a path that names no file cannot end up as a one-line document. The
permission engine judges a path-like source as the ``file_read`` of the file the tool opens
(``agent.security.judged_paths.contained_read_paths``), so the verdict and the ingestion agree on which sources are files.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.core.security.path import (
    is_content_not_path,
    is_network_or_nt_path,
    network_path_refusal,
    opened_path,
)
from myrm_agent_harness.utils.content_sniff import PayloadKind, classify_payload

from .ingest_chunking import MAX_INGEST_CHARS, IngestTooLargeError

# Longer strings are pasted text, never a path.
_MAX_PATH_CHARS = 260
# Enough leading bytes to tell a binary file from text without reading a large file into memory first.
_SNIFF_BYTES = 8192
# A character takes at most four bytes in any text encoding, so a text file above this holds more characters than one
# ingest takes and is refused before it is read into memory.
_MAX_TEXT_FILE_BYTES = MAX_INGEST_CHARS * 4
# How a path starts: a root, the home directory (``~`` or ``~/``; ``~5%`` is text), a relative start or a drive letter.
_PATH_START = re.compile(r"[/\\]|~(?:[/\\]|$)|\.{1,2}[/\\]|[A-Za-z]:[/\\]")


class SourceLoadError(Exception):
    """The source could not be turned into readable text."""


def looks_like_path(source: str) -> bool:
    """Whether an ingestion source is spelled like a local file path, judged on its text alone.

    A path starts at a root, the home directory, a relative start or a drive letter, or is one word that ends in an
    extension a parser reads (``notes.md``, ``docs/spec.pdf``). A URL, a text of several lines, a long text and prose
    with spaces are text. No file is looked up: a path with no file behind it is an error to report, not text to
    ingest, and a verdict that depended on the file would tell a remote caller which files exist.
    """
    from myrm_agent_harness.toolkits.file_parsers import supported_extensions

    text = source.strip()
    if (
        not text
        or len(text) >= _MAX_PATH_CHARS
        or is_content_not_path(text)
        or text.startswith(("http://", "https://"))
    ):
        return False
    if _PATH_START.match(text):
        return True
    return not any(char.isspace() for char in text) and Path(text).suffix.lower() in supported_extensions()


def _opened_if_exists(text: str, workspace_root: str) -> Path | None:
    """The file the tools open for *text*, or None when none is there; the lookup's filesystem calls all run here."""
    opened = opened_path(text, workspace_root)
    if opened is None:
        return None
    path = Path(opened)
    return path if path.exists() else None


async def resolve_local_source(source: str) -> Path | None:
    """The file a path-like ingestion source names, or None when the source is a URL or text.

    The file is the one the file tools open for that text: a relative path lies below the workspace root of the run
    and ``/workspace`` is the workspace. A network share or NT namespace path is refused on its text before any
    filesystem call. A path-like source with no file behind it raises SourceLoadError that says how to ingest it as
    text. The lookup runs in a worker thread so a slow or remote filesystem cannot stop the event loop.
    """
    if not looks_like_path(source):
        return None
    text = source.strip()
    if is_network_or_nt_path(text):
        raise SourceLoadError(network_path_refusal(text))
    path = await asyncio.to_thread(_opened_if_exists, text, workspace_root_var.get())
    if path is None:
        raise SourceLoadError(
            f"No file exists at {text}. A relative path is read from the workspace root. "
            "To ingest this text itself, not a file, put a title line above it."
        )
    return path


async def fetch_url_markdown(url: str) -> str:
    """Fetch a URL through the FetchEngine (SSRF guard, subtitle extractors).

    A page with nothing readable raises SourceLoadError, and so does a URL the SSRF guard blocks: the engine
    answers a blocked, timed-out or unreachable URL with no document. A page behind a sign-in wall says so in the
    error, because signing in is what the user can do about it. An unexpected engine failure propagates.
    """
    from myrm_agent_harness.toolkits.web_fetch import web_fetch_tools

    doc = await web_fetch_tools.crawl(url)
    if doc is not None and doc.page_content.strip():
        return doc.page_content
    failure = web_fetch_tools.get_failure_reason(url) if doc is None else None
    cause = ": the page requires signing in" if failure is not None and failure[0] == "needs_login" else ""
    raise SourceLoadError(f"No readable content could be fetched from {url}{cause}")


def _undecodable(path: Path) -> SourceLoadError:
    return SourceLoadError(
        f"{path.name} is not UTF-8 text and its encoding could not be identified reliably; "
        "save it as UTF-8 and ingest it again"
    )


def _read_text_file(path: Path) -> str:
    from myrm_agent_harness.toolkits.file_parsers import TextDecodingError, decode_text_bytes

    try:
        with path.open("rb") as handle:
            if classify_payload(None, handle.read(_SNIFF_BYTES)) is PayloadKind.BINARY:
                raise SourceLoadError(f"{path.name} is a binary file that no parser supports")
            handle.seek(0)
            data = handle.read(_MAX_TEXT_FILE_BYTES + 1)
    except OSError as exc:
        raise SourceLoadError(f"{path.name} could not be read") from exc
    if len(data) > _MAX_TEXT_FILE_BYTES:
        raise IngestTooLargeError(f"{path.name} (more than {_MAX_TEXT_FILE_BYTES:,} bytes)")
    try:
        return decode_text_bytes(data)
    except TextDecodingError as exc:
        raise _undecodable(path) from exc


async def read_local_file(path: Path) -> str:
    """The text of a local file: parsed when a parser supports its format, read as text otherwise.

    Text is UTF-8, UTF-16/32 with a byte-order mark, or a legacy encoding such as GBK that can be identified from
    the bytes. A binary file no parser supports and text whose encoding cannot be identified reliably are refused
    instead of being decoded into replacement characters, which would be compiled into the knowledge base as garbage.
    A text file too large for one ingest raises IngestTooLargeError after at most one byte more than the limit is read.
    """
    from myrm_agent_harness.toolkits.file_parsers import TextDecodingError, get_parser, is_supported

    if not await asyncio.to_thread(path.is_file):
        raise SourceLoadError(f"{path.name} is not a regular file")
    if await asyncio.to_thread(is_supported, str(path)):
        try:
            text = await get_parser(str(path)).parse(str(path))
        except TextDecodingError as exc:
            raise _undecodable(path) from exc
        if not text.strip():
            raise SourceLoadError(f"The parser found no text in {path.name}")
        return text
    text = await asyncio.to_thread(_read_text_file, path)
    if not text.strip():
        raise SourceLoadError(f"{path.name} is empty")
    return text
