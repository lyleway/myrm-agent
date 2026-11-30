"""The paths a bash command names, as the shell hands them to its programs.

The path whitelist judges where a word lands, not how it was typed: ``cat<~/x``, ``cat "$HOME"/x`` and
``cat {~,/tmp}/x`` all name files in the home directory or outside it, and a ``cd`` without a directory goes home.
The words come from ``core.security.shell_operands``, read from the command line and from every script it hands to
a shell (``bash -c``, ``eval``, ``$(...)``), with quotes resolved and the home directory and the braces expanded.
Path-shaped text that is no word of a command (a quoted sentence, a heredoc body) is still found by a pattern over
the text, as written.

[INPUT]
- core.security.shell_operands::script_operands, BRACE_EXPANSION_LIMIT (POS: Shared reading of the file-naming words of a shell script)
- core.security.shell_wrapper_peel::MAX_COMMAND_READINGS (POS: Shared reading of shell prefixes, the single home of the transparent-wrapper table)
- security.shell_command_readings::command_readings (POS: The texts the shell command rule tables are matched against, bounded)

[OUTPUT]
- UNREAD_PATHS: The refusal reason when not every word of a command could be read.
- PathOperands: The locations a command names and whether all of its words were read.
- extract_path_words: The path-shaped words of a command's text, as written.
- path_operands: The locations one bash command names, as written and as the shell reads them.
- names_unresolvable_path: Whether a path starts with a variable that only has a value at run time.

[POS]
The paths of a bash command for the workspace whitelist and the read-only classifier.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final, NamedTuple

from myrm_agent_harness.core.security.shell_operands import BRACE_EXPANSION_LIMIT, script_operands
from myrm_agent_harness.core.security.shell_wrapper_peel import MAX_COMMAND_READINGS
from myrm_agent_harness.toolkits.code_execution.security.shell_command_readings import command_readings

UNREAD_PATHS: Final = (
    f"Access denied: the command expands to more than {BRACE_EXPANSION_LIMIT} paths in one word or nests more than "
    f"{MAX_COMMAND_READINGS} scripts, so its paths cannot all be checked. Write the paths out."
)

# Path-shaped text: ``~``, ``$HOME``, an absolute path, a ``..`` path or any word with ``/..`` in it, after a blank.
_PATH_PATTERN: Final = re.compile(
    r"""
    (?:^|\s)                    # start or whitespace
    (
        ~(?:/[^\s;|&><"']*)?    # ~ or ~/xxx
        |
        \$HOME(?:/[^\s;|&><"']*)? # $HOME or $HOME/xxx
        |
        /[^\s;|&><"']+          # absolute path
        |
        \.\.(?:/[^\s;|&><"']*)?  # relative path starting with ..
        |
        [^\s;|&><"']*(?:/\.\.)[^\s;|&><"']*  # any path containing /.. (traversal)
    )
    """,
    re.VERBOSE,
)
# Variables and substitutions with a value known before the command runs: the home directory, which the whitelist
# judges, and the working directory, which is where a relative path starts.
_KNOWN_PLACES: Final = frozenset({"$HOME", "${HOME}", "$PWD", "${PWD}", "$(pwd)", "`pwd`"})
_SUBSTITUTION_STARTS: Final = ("$", "`")


class PathOperands(NamedTuple):
    """The locations a command names, and whether all of its words were read."""

    # Each once, in the order they appear: the path-shaped text of the command as written, then the absolute and
    # ``..`` words the shell hands to its programs, home spellings expanded.
    paths: tuple[str, ...]
    # False when a word could not be read (too many brace-expanded words, too much text): the caller refuses.
    complete: bool


def extract_path_words(command: str) -> list[str]:
    """Return the path-shaped words of *command*'s text, as written (no quote, brace or home expansion)."""
    words = (match.group(1).strip() for match in _PATH_PATTERN.finditer(" ".join(command.split())))
    return [word for word in words if word]


def path_operands(command: str) -> PathOperands:
    """Return the locations *command* names: the text as written, and the words of it and of every script it runs.

    The body of a heredoc a command only reads (``cat <<EOF``) contributes no word, only what the pattern over the
    text as written finds in it; the body of a heredoc given to a shell is a script and is read with the rest.
    """
    readings = command_readings(command)
    paths = dict.fromkeys(extract_path_words(command))
    complete = readings.complete
    for line in readings.lines:
        operands = script_operands(line, read_data=False)
        complete = complete and operands.complete
        for word in operands.words:
            for candidate in _candidates(word):
                if _leaves_working_directory(candidate):
                    paths[candidate] = None
    return PathOperands(tuple(paths), complete)


def _candidates(word: str) -> tuple[str, ...]:
    """*word* and, when it has the shape ``option=path``, the path: ``--file=/x``, ``of=/x``, ``d=$HOME``.

    A value with a colon is a list of directories (``PATH=/a:/b``), not one location, and is left to the word.
    """
    _, separator, value = word.partition("=")
    if separator and value and ":" not in value:
        return (word, value)
    return (word,)


def _leaves_working_directory(word: str) -> bool:
    """Whether *word* names a location by an absolute path or by climbing out with ``..``."""
    return word.startswith("/") or ".." in word.split("/")


def names_unresolvable_path(words: Sequence[str]) -> bool:
    """Whether a path among *words* starts with a variable or substitution that only has a value at run time.

    ``$d/credentials``, ``$(whoami)/x`` and ``--file=$d/x`` land wherever the variable or substitution points, so no
    text check can place them. ``$HOME`` is judged by the whitelist, and ``$PWD`` and ``$(pwd)`` name the working
    directory like a relative path. A variable inside a path (``src/$name``) or in a sentence
    (``cost: $price/unit``) leaves the path under the working directory and is not flagged.
    """
    return any(
        location.startswith(_SUBSTITUTION_STARTS) and "/" in location and location.split("/", 1)[0] not in _KNOWN_PLACES
        for location in map(_option_value, words)
    )


def _option_value(word: str) -> str:
    """The value of a word shaped ``option=value`` whose option is no path (``--file=$d/x``); any other word as it is."""
    head, separator, value = word.partition("=")
    return value if separator and "/" not in head else word
