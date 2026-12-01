"""The words of a shell script that can name files, as the shell hands them to a program.

A check that reads the text of a command sees what was typed. The shell opens what the words become once it has
split the line at its operators, dropped the quotes, expanded the braces and the home directory and found where a
redirection ends: ``cat<~/x`` reads ``/home/me/x``, ``cat {~,/tmp}/x`` reads two files, ``cd`` with no directory moves
to the home directory, ``cat '~/x'`` reads a file of the working directory. This module is that reading, so the path
whitelist and the credential gate judge the same words.

[INPUT]
- core.security.shell_command_lexer::read_commands, operand_text, restore_operand_text, iter_syntax_chars, shell_words, UNTERMINATED (POS: Shared lexical layer of the shell command security checks)
- core.security.shell_wrapper_peel::SHELLS (POS: Shared reading of shell prefixes)
- core.security.path::expand_home (POS: The one tilde form every gate expands alike)

[OUTPUT]
- BRACE_EXPANSION_LIMIT: The most words one word may become by brace expansion.
- expand_braces: The words a word becomes by brace expansion, or None when that is more than the limit.
- split_heredocs: A script without the heredoc bodies that are data, and those bodies.
- Operands: The words a script's commands run with, the words of its data bodies, and whether all were read.
- script_operands: The operands of one script.

[POS]
Shared reading of the file-naming words of a shell script. Functions over ``shell_command_lexer`` and
``shell_wrapper_peel`` (the home directory is the only thing read from the environment), so ``agent/`` and
``toolkits/`` read the files a command names identically.
"""

from __future__ import annotations

import os
import re
from bisect import bisect_left
from collections.abc import Sequence
from typing import Final, NamedTuple

from myrm_agent_harness.core.security.path import expand_home
from myrm_agent_harness.core.security.shell_command_lexer import (
    UNTERMINATED,
    iter_syntax_chars,
    operand_text,
    read_commands,
    restore_operand_text,
    shell_words,
)
from myrm_agent_harness.core.security.shell_wrapper_peel import SHELLS

# A word that becomes more words than this is refused, not read: ``{,}{,}{,}{,}{,}{,}{,}{,}~/x`` is 256 spellings of
# one path, and a verdict on some of them would not hold for the rest.
BRACE_EXPANSION_LIMIT: Final = 128
# No real word has this many opening braces; the cap keeps the search for a closing brace linear.
_MAX_OPENING_BRACES: Final = 64
# ``{1..3}`` and ``{a..c}``, with an optional step.
_SEQUENCE: Final = re.compile(r"(?:-?\d+\.\.-?\d+|[A-Za-z]\.\.[A-Za-z])(?:\.\.-?\d+)?")

# ``<<``, an optional ``-``, and the delimiter word with its quotes still on.
_HEREDOC_OPERATOR: Final = re.compile(r"""<<(-?)[ \t]*((?:[^\s;&|<>()'"\\]|\\.|'[^']*'|"[^"]*")+)""")
# After these a heredoc body is a script that runs, not text that is read.
_SCRIPT_READERS: Final = SHELLS | frozenset({"eval", "source", "."})

_REDIRECTION: Final = re.compile(r"^[<>]+&?")
# A tilde that ends its word, its path component (``~/x``) or its list entry (``~:x``) is the home directory.
_HOME_TILDE_END: Final = frozenset({"", "/", ":"})
# ``$HOME`` and ``${HOME}``, but not the variable ``$HOMEDIR``.
_HOME_VARIABLE: Final = re.compile(r"\$(?:HOME(?![A-Za-z0-9_])|\{HOME\})")
# A word shaped like an assignment (``of=~/x``, ``PATH=~/bin:~/lib``): bash expands a tilde after its ``=`` and ``:``.
_ASSIGNMENT: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_CD_COMMANDS: Final = frozenset({"cd", "pushd"})
_BUILTIN_PREFIXES: Final = frozenset({"builtin", "command"})


class Operands(NamedTuple):
    """What one script hands to the programs it runs."""

    # Every word of the script's commands, the program first: redirection operators removed, braces and the home
    # directory expanded (other variables are not known); a ``cd`` or ``pushd`` without a directory adds the home
    # directory it goes to.
    words: tuple[str, ...]
    # The words of the heredoc bodies that feed a command text to read (``cat <<EOF``): written like the rest, but
    # not operands of the command that reads them. Empty when the reading was made without ``read_data``.
    data_words: tuple[str, ...]
    # False when a word was left unexpanded because its braces make too many words; the caller must refuse the line.
    complete: bool


def expand_braces(word: str) -> tuple[str, ...] | None:
    """Return the words *word* becomes by brace expansion, in bash's order, or None when they are too many.

    ``{a,b}c`` is ``ac bc`` and ``{x,{y,z}}`` is ``x y z``. ``${`` opens a parameter expansion, ``{}`` and ``{a}`` have
    nothing to expand and a brace that never closes is text. A sequence such as ``{1..3}`` is read as its first end:
    digits and letters cannot make a ``/``, ``~`` or ``$``, so every member lands where the first one does.
    """
    if "{" not in word:
        return (word,)
    if word.count("{") > _MAX_OPENING_BRACES:
        return None
    return _expand(word)


def _expand(word: str) -> tuple[str, ...] | None:
    group = _first_group(word)
    if group is None:
        return (word,)
    opening, closing, alternatives = group
    tails = _expand(word[closing + 1 :])
    if tails is None:
        return None
    words: list[str] = []
    for alternative in alternatives:
        heads = _expand(alternative)
        if heads is None:
            return None
        words.extend(f"{word[:opening]}{head}{tail}" for head in heads for tail in tails)
        if len(words) > BRACE_EXPANSION_LIMIT:
            return None
    return tuple(words)


def _first_group(word: str) -> tuple[int, int, list[str]] | None:
    """Positions of the first ``{`` and its ``}`` in *word* that expand, and what they expand to."""
    opening = word.find("{")
    while opening >= 0:
        if opening == 0 or word[opening - 1] != "$":
            closing = _closing_brace(word, opening)
            if closing > 0:
                alternatives = _alternatives(word[opening + 1 : closing])
                if alternatives:
                    return opening, closing, alternatives
        opening = word.find("{", opening + 1)
    return None


def _closing_brace(word: str, opening: int) -> int:
    """Index of the ``}`` that closes the ``{`` at *opening*, or -1."""
    depth = 0
    for position in range(opening, len(word)):
        if word[position] == "{":
            depth += 1
        elif word[position] == "}":
            depth -= 1
            if depth == 0:
                return position
    return -1


def _alternatives(body: str) -> list[str]:
    """What the text between a pair of braces expands to; empty when it is not an expansion."""
    parts: list[str] = []
    depth = 0
    start = 0
    for position, char in enumerate(body):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:position])
            start = position + 1
    parts.append(body[start:])
    if len(parts) > 1:
        return parts
    return [body.split("..")[0]] if _SEQUENCE.fullmatch(body) else []


def split_heredocs(script: str) -> tuple[str, tuple[str, ...]]:
    """Return *script* without the heredoc bodies that are data, and those bodies in order.

    ``cat <<EOF`` writes its body and ``bash <<EOF`` runs it, so the body of a heredoc stays in the script when its
    line has a shell, ``eval`` or ``source`` on it. Only what is certain is cut: an unquoted ``<<`` that is not a
    here-string or an arithmetic shift, a delimiter word, and a line that is exactly the delimiter. Whatever else
    is left as it is, so text the reader cannot place is still read.
    """
    if "<<" not in script:
        return script, ()
    kept: list[str] = []
    bodies: list[str] = []
    keep_from = 0
    terminators = _TerminatorLines(script)
    # Every search resumes where no quote is open (just after a ``<<`` or a terminator line), and the terminator of a
    # heredoc is looked up, not read on to, so the text is walked once however many heredocs it holds, closed or not.
    scan_from = 0
    line_start = 0
    while (found := _next_heredoc(script, scan_from, line_start)) is not None:
        marker, line_start, line_end = found
        scan_from = marker + 2
        span = _body_span(script, marker, line_start, line_end, terminators)
        if span is None:
            continue
        start, end, after = span
        bodies.append(script[start:end])
        kept.append(script[keep_from:start])
        keep_from = scan_from = line_start = after
    kept.append(script[keep_from:])
    return "".join(kept), tuple(bodies)


def _next_heredoc(text: str, start: int, line_start: int) -> tuple[int, int, int] | None:
    """Index of the first unquoted ``<<`` at or after *start*, and where the line that holds it starts and ends.

    *start* lies outside any quote, on the line that begins at *line_start*.
    """
    marker = -1
    skip_until = 0
    for offset, char in iter_syntax_chars(text[start:]):
        index = start + offset
        if char == UNTERMINATED:
            return None
        if char == "\n":
            if marker >= 0:
                return marker, line_start, index
            line_start = index + 1
        elif marker < 0 and char == "<" and index >= skip_until:
            if text.startswith("<<<", index):
                skip_until = index + 3
            elif text.startswith("<<", index):
                marker = index
    return None


class _TerminatorLines:
    """The lines of one script by their text, to find the line that closes a heredoc without reading on to it.

    A heredoc that is never closed would otherwise read to the end of the script, once for each of them: a script made
    of thousands of unclosed openers would cost the square of its length. The lines are indexed once, when the first
    heredoc asks, and a lookup is a binary search.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self._starts: dict[bool, dict[str, list[int]]] = {}

    def first_at_or_after(self, line: str, position: int, *, strip_tabs: bool) -> int | None:
        """Where the first line that is *line* starts at or after *position*; ``<<-`` ignores a line's leading tabs."""
        starts = self._starts.get(strip_tabs)
        if starts is None:
            starts = self._starts[strip_tabs] = self._index(strip_tabs)
        positions = starts.get(line, ())
        found = bisect_left(positions, position)
        return positions[found] if found < len(positions) else None

    def _index(self, strip_tabs: bool) -> dict[str, list[int]]:
        starts: dict[str, list[int]] = {}
        position = 0
        while True:
            end = self._text.find("\n", position)
            line = self._text[position : len(self._text) if end < 0 else end]
            starts.setdefault(line.lstrip("\t") if strip_tabs else line, []).append(position)
            if end < 0:
                return starts
            position = end + 1


def _body_span(
    text: str, marker: int, line_start: int, line_end: int, terminators: _TerminatorLines
) -> tuple[int, int, int] | None:
    """Where the body of the heredoc at *marker* starts, ends and where the text after its terminator resumes."""
    operator = _HEREDOC_OPERATOR.match(text, marker)
    if operator is None:
        return None
    delimiter = shell_words(operator.group(2))
    if delimiter is None or len(delimiter) != 1:
        return None
    if "((" in text[line_start:marker] or _runs_a_script(text[line_start:line_end]):
        return None
    position = terminators.first_at_or_after(delimiter[0], line_end + 1, strip_tabs=bool(operator.group(1)))
    if position is None:
        return None
    end = text.find("\n", position)
    return line_end + 1, position, (len(text) if end < 0 else end) + 1


def _runs_a_script(line: str) -> bool:
    """Whether a shell, ``eval`` or ``source`` stands among the words of *line*."""
    return any(word.rsplit("/", 1)[-1] in _SCRIPT_READERS for command in read_commands(line) for word in command.words)


def script_operands(script: str, *, read_data: bool = True) -> Operands:
    """Read the operands of *script*: its own commands, and apart the data bodies of its heredocs.

    A data body names no file, so a check that judges the locations a command names leaves it out with
    ``read_data=False`` and skips lexing text that can be long; a check that looks for a name anywhere (the
    credential gate) reads it.
    """
    home = expand_home("~")
    main, bodies = split_heredocs(script)
    words, complete = _read(main, home)
    data: list[str] = []
    for body in bodies if read_data else ():
        body_words, body_complete = _read(body, home)
        data.extend(body_words)
        complete = complete and body_complete
    return Operands(words, tuple(data), complete)


def _read(text: str, home: str) -> tuple[tuple[str, ...], bool]:
    """The operand words of every command in *text*, and whether none had too many braces to expand."""
    words: list[str] = []
    complete = True
    for command in read_commands(operand_text(text)):
        for word in command.words:
            operand = _REDIRECTION.sub("", word)
            # What still holds ``<`` or ``>`` was quoted: text such as ``'<div>'``, not a file name.
            if not operand or "<" in operand or ">" in operand:
                continue
            expanded = expand_braces(operand)
            if expanded is None:
                complete = False
                expanded = (operand,)
            # An unquoted empty word is dropped by the shell, and an empty one names nothing.
            words.extend(landed for item in expanded if (landed := restore_operand_text(_land(item, home))))
        if _goes_home(command.words):
            words.append(home)
    return tuple(words), complete


def _land(word: str, home: str) -> str:
    """*word* as the shell hands it on once the tildes and ``$HOME`` are expanded, in that order."""
    assignment = _ASSIGNMENT.match(word)
    if assignment is None:
        tilde_expanded = _expand_tilde(word)
    else:
        value = word[assignment.end() :]
        tilde_expanded = word[: assignment.end()] + ":".join(_expand_tilde(part) for part in value.split(":"))
    return _HOME_VARIABLE.sub(lambda _: home, tilde_expanded)


def _expand_tilde(part: str) -> str:
    """Expand the tilde a word or assignment value starts with: ``~``, ``~/x`` and ``~name`` of an existing user."""
    if not part.startswith("~"):
        return part
    if part[1:2] in _HOME_TILDE_END:
        return expand_home(part[:1]) + part[1:]
    return os.path.expanduser(part) if os.name == "posix" else part


def _goes_home(words: Sequence[str]) -> bool:
    """Whether *words* run ``cd`` or ``pushd`` without a directory, which changes to the home directory."""
    index = 0
    while index < len(words) and words[index] in _BUILTIN_PREFIXES:
        index += 1
    if index >= len(words) or words[index] not in _CD_COMMANDS:
        return False
    # Options start with ``-`` (``-P``, ``--``); a lone ``-`` is the previous directory; a redirection is no operand.
    return not any(
        not word.startswith(("<", ">")) and (word == "-" or not word.startswith("-")) for word in words[index + 1 :]
    )
