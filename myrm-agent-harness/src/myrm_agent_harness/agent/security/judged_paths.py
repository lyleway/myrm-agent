"""The files a call is judged on and the files it opens.

A verdict judges every spelling the tool may open and errs wide, so a respelling can only tighten it. A grant covers
the files the tool opens and no spelling it does not open.

[INPUT]
- core.security.path::find_existing_unicode_path (POS: the spelling a read opens in place of a typed one that names no file)
- core.security.tool_registry::host_file_paths (POS: the host files a call names, in every form a reader could open them)
- core.security.tool_registry::typed_file_args, names_host_file, strip_read_range (POS: the text a file tool opens, whether it names a host file, and the file a read opens for a path with a line range)
- toolkits.wiki.source_loader::looks_like_path (POS: whether an ingestion source is spelled like a local file path; the ingest tool opens a file for exactly the sources it holds true for; imported on use)

[OUTPUT]
- judged_file_paths(permission, tool_input, workspace_root) -> list[str]: the typed host files, then the spelling a read opens in place of each
- opened_file_paths(permission, tool_input, workspace_root) -> list[str]: the one host file each typed path opens
- CONTAINED_READ_TOOLS: the tools whose permission is no file permission and that still open a host file their arguments name
- contained_read_paths(tool_name, tool_input) -> list[str]: the host files such a tool opens for a call, as typed; empty for every other call

[POS]
``judged_file_paths`` is the target set of the permission engine's rule matching and zone check for file tools: a superset of the files the tool can open, so a respelling can only tighten a verdict. ``opened_file_paths`` is the target set of the directory grants an approval plans and opens, so that what an approval opens is what the tool opens. ``contained_read_paths`` is the file set of a call that is a file read under another permission (the wiki ingestion of a path): the engine, the scheduled-run policy and the path pin judge those files as a ``file_read`` would, so a permission that does not look at files is no way to a file a read is kept from.
"""

from __future__ import annotations

from collections.abc import Callable

from myrm_agent_harness.core.security.path import find_existing_unicode_path
from myrm_agent_harness.core.security.tool_registry import (
    host_file_paths,
    names_host_file,
    strip_read_range,
    typed_file_args,
)


def judged_file_paths(permission: str, tool_input: dict[str, object], workspace_root: str | None) -> list[str]:
    """The host files a call names and, for a read, the spelling it opens in place of one that names no file.

    ``file_read`` opens the respelling of a typed path that names nothing (``find_existing_unicode_path``), so rules
    and zones must judge that file too: a quote, a backtick or a decomposed accent would otherwise be enough to read a
    file the typed text keeps out of reach. Every other file tool opens exactly the path it is given.
    """
    paths = host_file_paths(tool_input)
    if permission != "file_read":
        return paths
    respelled = (find_existing_unicode_path(path, workspace_root) for path in paths)
    return list(dict.fromkeys([*paths, *filter(None, respelled)]))


def opened_file_paths(permission: str, tool_input: dict[str, object], workspace_root: str | None) -> list[str]:
    """The host file each path argument opens, where ``judged_file_paths`` lists every spelling it might.

    A grant must not follow a spelling the tool does not open: the trimmed spelling of a folder named ``"d "`` names
    nothing, and a grant that falls back to its parent would open the folder above. A read opens its path without a
    line range and, when that names nothing, the respelling of it; every other file tool opens exactly the text it
    is given.
    """
    opened = (
        _opened_path(permission, typed, workspace_root)
        for typed in typed_file_args(tool_input)
        if names_host_file(typed)
    )
    return list(dict.fromkeys(opened))


def _opened_path(permission: str, typed: str, workspace_root: str | None) -> str:
    if permission != "file_read":
        return typed
    named = strip_read_range(typed)
    return find_existing_unicode_path(named, workspace_root) or named


def _ingest_source(tool_input: dict[str, object]) -> list[str]:
    """The file ``wiki_ingest_tool`` opens: its ``source`` when that is spelled like a path, trimmed as the tool trims it.

    The tool opens the text itself, with no line range cut off and no respelling tried, so that text is the file.
    """
    from myrm_agent_harness.toolkits.wiki.source_loader import looks_like_path

    source = tool_input.get("source")
    return [source.strip()] if isinstance(source, str) and looks_like_path(source) else []


# Each reader answers, for one tool, which files its input makes it open. The key is the tool name because the
# permission is shared: ``wiki_apply_tool`` has the same one and opens no file.
_CONTAINED_READERS: dict[str, Callable[[dict[str, object]], list[str]]] = {"wiki_ingest_tool": _ingest_source}
CONTAINED_READ_TOOLS: frozenset[str] = frozenset(_CONTAINED_READERS)


def contained_read_paths(tool_name: str | None, tool_input: dict[str, object]) -> list[str]:
    """The host files a call opens through a permission that is no file permission, exactly as typed.

    Empty for a call of any other tool, and for one whose input names no file (a URL, a text).
    """
    reader = _CONTAINED_READERS.get(tool_name or "")
    return reader(tool_input) if reader else []
