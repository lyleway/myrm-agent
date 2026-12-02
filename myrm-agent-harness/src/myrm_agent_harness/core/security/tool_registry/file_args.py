"""Path arguments of the file tools: the one place that says which arguments carry files.

[INPUT]
- (none — pure functions over tool-call argument dicts)

[OUTPUT]
- FILE_ARG_KEYS: every argument name a file tool receives its files under
- PATHS_ALIAS_KEYS: the single-path spellings ``file_read_tool`` accepts for its ``paths`` list
- coerce_path_list: an array argument as a list, reading a string that holds a JSON array the way the tool does (``url_args`` reads ``urls`` with it too)
- typed_file_args: each non-empty path string among those arguments (and among the extra argument names a caller adds), passed as a string, a JSON array string or a list, exactly as sent: the text a file tool opens
- file_arg_values: the typed paths, each followed by its spelling without the whitespace around it
- READ_RANGE_PATTERN: the one grammar of the ``:START-END`` line-range selector after a file name (groups: file, start, end)
- strip_read_range: the file a path argument names: the path without its ``:START-END`` line-range selector
- is_url: whether a path is a network URL, which file tools refuse
- names_host_file: whether a path argument names a file on the host: not a network URL and not a virtual namespace
- host_file_paths: the host-filesystem paths a call may open, in every form a reader could open them; a caller may name more argument keys than the file tools take

[POS]
Shared by the permission engine (path-zone verdict and rule targets), the session directory grant, the
approval-hash canonical parameters and the taint extractors, so that a path sent under any spelling is
judged the same way everywhere. The file tools parse a range with the same ``READ_RANGE_PATTERN`` that the
verdict strips it with, so the file a read opens is the file the verdict judged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

# ``file_read_tool`` batches its files in a ``paths`` list and accepts every single-path spelling below as an alias,
# so models send any of them.
FILE_ARG_KEYS: tuple[str, ...] = (
    "path",
    "paths",
    "file_path",
    "filePath",
    "filepath",
    "file",
    "files",
    "filename",
    "target",
    "target_file",
    "source_file",
    "path_list",
)

# The subset of the spellings above that ``file_read_tool`` folds into its ``paths`` list. Every one must stay in
# ``FILE_ARG_KEYS``: a file the tool opens under a name the verdict does not read would never be judged.
PATHS_ALIAS_KEYS: tuple[str, ...] = (
    "filePath",
    "file_path",
    "path",
    "file",
    "files",
    "filename",
    "target",
    "path_list",
)

_URL_SCHEMES = ("http://", "https://", "ftp://", "ftps://")

# Namespaces the read tool serves itself and that name no host file: MCP skill documents and Artifact Vault pointers.
_VIRTUAL_PREFIXES = ("/mcp/", "vault://")

# The line-range selector ``file_read_tool`` takes after a file name: ``path:START-END`` or ``path:START-``. Only that
# trailing form is a range; every other colon (a drive letter, ``notes:v2.md``) belongs to the file name.
READ_RANGE_PATTERN = re.compile(r"^(.+):(\d+)-(\d*)$")


def coerce_path_list(value: object) -> list[object] | None:
    """A path (or URL) argument as a list: a list stays one, a string holding a JSON array becomes that array, any
    other string is a single path, and anything else is not a path argument.

    Models often send an array argument as its JSON text. The tool reads it as the array, so every judgement of
    the call must read it the same way: the paths inside are the files that get opened.
    """
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, RecursionError):
            return [value]
        return parsed if isinstance(parsed, list) else [value]
    return None


def typed_file_args(args: dict[str, object], *, extra_keys: tuple[str, ...] = ()) -> Iterator[str]:
    """Yield every non-empty path string in the arguments exactly as sent.

    The file tools open this text: ``"a "`` is a file of its own and a name made only of whitespace is a file name.
    ``extra_keys`` names argument keys beyond the file tools' own for a caller that judges the arguments of a tool
    that is not one of them (an MCP tool's ``destination``); ``FILE_ARG_KEYS`` is shared and stays as it is.
    """
    for key in (*FILE_ARG_KEYS, *extra_keys):
        for item in coerce_path_list(args.get(key)) or ():
            if isinstance(item, str) and item:
                yield item


def file_arg_values(args: dict[str, object], *, extra_keys: tuple[str, ...] = ()) -> Iterator[str]:
    """Yield every typed path, each followed by its spelling without the whitespace around it.

    A tool whose path does not exist opens the trimmed spelling instead (``find_existing_unicode_path``), so a
    verdict that judges both can only tighten.
    """
    for item in typed_file_args(args, extra_keys=extra_keys):
        yield item
        trimmed = item.strip()
        if trimmed and trimmed != item:
            yield trimmed


def strip_read_range(path: str) -> str:
    """The file a path argument names: the path without a trailing ``:START-END`` line-range selector.

    Nothing is validated and no file id is resolved, so it is safe on any text; the file tools parse the range's
    numbers with the same ``READ_RANGE_PATTERN``.
    """
    match = READ_RANGE_PATTERN.match(path)
    return match.group(1) if match else path


def is_url(path: str) -> bool:
    """Whether the path is a network URL (http, https, ftp, ftps)."""
    return path.lower().startswith(_URL_SCHEMES)


def names_host_file(path: str) -> bool:
    """Whether a path argument names a file on the host: not a network URL and not a virtual namespace.

    A scheme or namespace counts only at the start of the text; after a space it is a name on the host.
    """
    return not (is_url(path) or path.startswith(_VIRTUAL_PREFIXES))


def host_file_paths(args: dict[str, object], *, extra_keys: tuple[str, ...] = ()) -> list[str]:
    """The host-filesystem paths the arguments may open, each in every form a reader could open it.

    URLs and the virtual namespaces name no host file and are left out. ``file_read_tool`` opens a path without
    its trailing line range; the form cut at the first colon is returned too, so that a reader that stops at a
    colon cannot open a file the verdict never saw.
    """
    paths: dict[str, None] = {}  # insertion-ordered set: a membership test on a list is quadratic in the list
    for raw in file_arg_values(args, extra_keys=extra_keys):
        if not names_host_file(raw):
            continue
        for candidate in (strip_read_range(raw), raw.split(":", 1)[0]):
            if candidate:
                paths[candidate] = None
    return list(paths)
