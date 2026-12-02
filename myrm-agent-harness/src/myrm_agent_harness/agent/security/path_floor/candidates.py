"""Which texts of a tool call's parameters the floor reads as paths.

A tool call forwarded to an MCP server carries a path under any name the server chooses, so the floor judges every
string the parameters hold. The values under a path key are paths by their key and always count. Any other string is
free text, a URL, an id or a path, and a text is judged as one only when it looks like one, so that prose and ids cost
nothing.

[INPUT]
- .file_url::normalize_path_text, NormalizedText, FileUrlRefusal (POS: the one spelling every text is read in)
- .literals::has_protected_literal (POS: whether a text holds a segment spelled as a protected name)
- core.security.tool_registry.file_args::host_file_paths (POS: the host files a call names under its path keys)

[OUTPUT]
- MCP_EXTRA_PATH_KEYS: the argument keys an MCP tool takes a path under beyond the file tools' own
- MAX_LEAVES: the most strings of one call that are looked at
- TooManyLeavesError: raised when a call holds more strings than that
- candidate_texts(params) -> Iterator[NormalizedText | FileUrlRefusal]: the texts to judge, each once

[POS]
Candidate extraction of the MCP path floor; it decides what is a path and leaves judging it to the floor.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import chain

from myrm_agent_harness.agent.security.path_floor.file_url import FileUrlRefusal, NormalizedText, normalize_path_text
from myrm_agent_harness.agent.security.path_floor.literals import has_protected_literal
from myrm_agent_harness.core.security.tool_registry.file_args import host_file_paths

__all__ = ("MAX_LEAVES", "MCP_EXTRA_PATH_KEYS", "TooManyLeavesError", "candidate_texts")

# MCP tools name a copy's or a download's other end beside the file tools' own keys.
MCP_EXTRA_PATH_KEYS: tuple[str, ...] = ("destination", "output_path")

# A request may be 10 MiB of short strings; looking at each costs time, so a call past this many is refused as a whole.
MAX_LEAVES = 100_000

_ANCHORED = re.compile(r"[/~\\]|[A-Za-z]:[\\/]")
_PARENT_SEGMENT = re.compile(r"(?:^|[/\\])\.\.(?:[/\\]|$)")
_WHITESPACE = re.compile(r"\s")


class TooManyLeavesError(Exception):
    """A call holds more strings than the floor looks at."""


def _string_leaves(params: dict[str, object]) -> Iterator[str]:
    """Every string the parameters hold, in the order written: the values at any depth and the keys of nested objects.

    The top-level keys are the tool's parameter names. The keys below them may be file names (a map from a path to the
    text to write), so they are read like values. The walk keeps its own stack, so a deeply nested value cannot
    exhaust the interpreter's.
    """
    stack: list[Iterator[object]] = [iter(params.values())]
    seen = 0
    while stack:
        for node in stack[-1]:
            if isinstance(node, str):
                seen += 1
                if seen > MAX_LEAVES:
                    raise TooManyLeavesError
                yield node
            elif isinstance(node, dict):
                stack.append(chain(node.keys(), node.values()))
                break
            elif isinstance(node, list):
                stack.append(iter(node))
                break
        else:
            stack.pop()


def _looks_like_path(text: str) -> bool:
    """Whether a string under no path key is read as a path.

    Several lines or a code fence is content, not a path. Otherwise a text counts when it starts like a path (a root, a
    home, a drive, a backslash), holds a ``..`` segment, or, when it has no whitespace, holds a segment spelled as a
    protected name. A text with whitespace and none of the first two is prose; a bare word is neither.
    """
    if not text or "\n" in text or "\r" in text or "```" in text:
        return False
    if _ANCHORED.match(text) or _PARENT_SEGMENT.search(text):
        return True
    return _WHITESPACE.search(text) is None and has_protected_literal(text)


def candidate_texts(params: dict[str, object]) -> Iterator[NormalizedText | FileUrlRefusal]:
    """The texts of a call's parameters the floor judges as paths: the values under path keys, then the strings that look like paths.

    A refused ``file:`` URL is yielded where its text would be, for the floor to refuse. Each distinct text comes once.
    Raises ``TooManyLeavesError`` while walking a call with more strings than ``MAX_LEAVES``.
    """
    seen: set[str] = set()

    for raw in host_file_paths(params, extra_keys=MCP_EXTRA_PATH_KEYS):
        read = normalize_path_text(raw)
        if isinstance(read, FileUrlRefusal):
            yield read
        elif read.text and read.text not in seen:
            seen.add(read.text)
            yield read

    for raw in _string_leaves(params):
        read = normalize_path_text(raw)
        if isinstance(read, FileUrlRefusal):
            yield read
        elif read.text not in seen and _looks_like_path(read.text):
            seen.add(read.text)
            yield read
