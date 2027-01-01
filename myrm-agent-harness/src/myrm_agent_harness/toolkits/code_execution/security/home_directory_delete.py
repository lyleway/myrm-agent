"""The deletion of the home directory, or of every entry at its top level, however its operand is spelled.

The rule table matches how an operand is written, so ``rm -rf "$HOME"``, ``rm -rf ~/./``, ``rm -rf ~/projects/..`` and
``rm -rf ~/.*`` each pass it, though each deletes the home directory or all of its entries. Here the operands are read
as the shell hands them on: quotes are resolved, and ``~``, ``~name``, ``$HOME`` and braces are expanded by
``script_operands``, the same reading the path layer judges paths with. The normalized path is then compared with the
home directory:

- the home directory itself, or a directory that contains it (``/``, ``/Users``);
- a glob that reaches one of those directories' entries (``~/*``, ``~/.*``, ``/Users/*``, ``/*/yululiu/*``).

A path below the home directory (``~/projects/app/build``) is not refused here. The text layer reads an operand as it
is written. The path layer, given the workspace, places each operand under it and resolves it through symlinks, so
``rm -rf link/`` reaches the home directory when ``link`` points there. When the workspace may hold the home directory,
an operand the path layer cannot place (a variable, a brace, a deletion fed on standard input) is refused, because it
may name anything.

[INPUT]
- core.security.path.filesystem::expand_home (POS: Shared home directory spelling of the path layer and the permission engine)
- core.security.shell_command_lexer::read_commands (POS: Shared lexical layer of the shell command security checks; every reader of a command line agrees on its words)
- core.security.shell_operands::script_operands, split_heredocs (POS: Shared reading of the words a shell hands to its programs, and of the heredoc bodies that are data)
- core.security.shell_wrapper_peel::program_index (POS: Shared reading of shell prefixes, the single home of the transparent-wrapper table)
- toolkits.code_execution.security.path_zones::placed_names (POS: The names a word stands for where the shell opens it, with its glob expanded)

[OUTPUT]
- HOME_DIRECTORY_DELETE: The refusal text of a deletion of the home directory.
- find_home_directory_delete: The command line that deletes the home directory or the entries at its top level, or ``None``.

[POS]
Word-level reader of home-directory deletions for the shell command analyzer and the path layer, so the refusal judges
the path a command deletes and not how the path is spelled.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from myrm_agent_harness.core.security.path.filesystem import expand_home
from myrm_agent_harness.core.security.shell_command_lexer import read_commands
from myrm_agent_harness.core.security.shell_operands import script_operands, split_heredocs
from myrm_agent_harness.core.security.shell_wrapper_peel import program_index
from myrm_agent_harness.toolkits.code_execution.security.path_zones import placed_names

HOME_DIRECTORY_DELETE: Final = "Deleting home directory"

_GLOB_CHARS: Final = frozenset("*?[")
# A deletion named in the text of a command: ``rm`` as a word (``xargs rm``, ``sh -c 'rm x'``) or ``find -delete``.
_DELETE_TEXT: Final = re.compile(r"(?<![\w.-])rm(?![\w.-])|(?<![\w-])-delete(?![\w-])")
# A word the path layer cannot place: a variable, a substitution or a brace placeholder such as the ``{}`` of xargs.
_UNPLACEABLE: Final = re.compile(r"[$`{}]")
# The options ``find`` takes before its locations: ``-H``, ``-L`` and ``-P`` alone, ``-O`` and ``-D`` with a value.
_FIND_GLOBAL_OPTIONS: Final = frozenset({"-H", "-L", "-P"})


def _base(word: str) -> str:
    """The file name a word ends in, with its directories removed."""
    return word.rsplit("/", 1)[-1]


def _components(path: str) -> tuple[str, ...] | None:
    """The components of the normalized absolute *path*, or None when it is not absolute."""
    if not path.startswith("/"):
        return None
    return tuple(part for part in posixpath.normpath(path).split("/") if part)


def _may_hold_home(path: str, home: tuple[str, ...]) -> bool:
    """Whether *path* may name the home directory, a directory that contains it, or an entry of one of them.

    A glob in the last component is dropped before the comparison: its directory must then be the home directory or
    one of its ancestors, because the glob may match the home directory or its entries. Any other glob is matched
    component by component, so ``/*/yululiu`` names the home directory.
    """
    parts = _components(path)
    if parts is None:
        return False
    names = parts[:-1] if parts and _GLOB_CHARS.intersection(parts[-1]) else parts
    # ``names`` is compared with the leading components of ``home``, so zip stops at the shorter sequence on purpose.
    return len(names) <= len(home) and all(fnmatchcase(name, part) for name, part in zip(home, names, strict=False))


def _search_roots(targets: Sequence[str]) -> list[str]:
    """The locations a ``find`` searches: the words before its expression, after its global options.

    A word that starts with ``-``, a parenthesis or a negation begins the expression, and the words it takes (``-name
    '*.log'``) name no location. With no location, ``find`` searches the working directory.
    """
    roots: list[str] = []
    for word in targets:
        if not roots and (word in _FIND_GLOBAL_OPTIONS or word.startswith(("-O", "-D"))):
            continue
        if word.startswith(("-", "(", "!")):
            break
        roots.append(word)
    return roots or ["."]


def _names_home(word: str, home: tuple[str, ...], workspace: Path | None) -> bool:
    """Whether the location *word* names may hold the home directory, as written or placed under the workspace.

    A placed name is resolved through its symlinks. A name that cannot be placed or resolved may stand for anything,
    so it is taken to hold the home directory.
    """
    if workspace is None:
        return _may_hold_home(word, home)
    try:
        return any(_may_hold_home(str(name.resolve()), home) for name in placed_names(word, workspace))
    except (OSError, RuntimeError, ValueError):
        return True


def find_home_directory_delete(lines: Iterable[str], workspace: Path | None = None) -> str | None:
    """The first command line in *lines* that deletes the home directory or the entries at its top level, or ``None``.

    *lines* are whole command lines (``command_readings(...).lines``). The bodies of the heredocs a command only reads
    are cut first. Without *workspace* the operands are judged as written. With it they are placed under the workspace
    and resolved, and when the workspace may hold the home directory, a deletion with an operand the path layer cannot
    place is refused.

    ``rm`` is judged on its own operands. ``find`` is judged on the directories it searches: a search of the home
    directory is refused when the line also deletes something, because ``find ~ -delete``, ``find ~ -exec rm {} +`` and
    ``find ~ -print0 | xargs -0 rm`` delete every entry they reach.
    """
    home = _components(expand_home("~") if workspace is None else str(Path(expand_home("~")).resolve()))
    if home is None:
        return None
    holds_home = workspace is not None and _names_home(".", home, workspace)
    for line in lines:
        script, _data_bodies = split_heredocs(line)
        commands = read_commands(script)
        deletes = any(_DELETE_TEXT.search(command.text) for command in commands)
        searches_home = False
        for command in commands:
            if "rm" not in command.text and "find" not in command.text:
                continue
            words = script_operands(command.text, read_data=False).words
            if not words:
                continue
            index = program_index(words)
            program = _base(words[index])
            if program not in ("rm", "find"):
                continue
            targets = words[index + 1 :]
            if program == "rm":
                # Options never name a location; an rm with none takes its operands from standard input.
                operands = [word for word in targets if not word.startswith("-")]
                unplaced = holds_home and (not operands or any(_UNPLACEABLE.search(word) for word in operands))
                if unplaced or any(_names_home(word, home, workspace) for word in operands):
                    return " ".join(line.split())
                continue
            roots = _search_roots(targets)
            unplaced = holds_home and any(_UNPLACEABLE.search(root) for root in roots)
            if unplaced or any(_names_home(root, home, workspace) for root in roots):
                searches_home = True
        if searches_home and deletes:
            return " ".join(line.split())
    return None
