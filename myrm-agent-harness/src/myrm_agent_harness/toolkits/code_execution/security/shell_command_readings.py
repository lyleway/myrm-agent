"""Shell Command Readings — the texts the shell command rule tables are matched against.

A rule written for one command has to fire wherever the shell runs it, so a command line is judged in more than one
reading, the line as written first:

- every command line the line hands to a shell, read with the shell's own quoting: the script of ``sh -c`` / ``eval``
  and a ``trap`` handler wherever the interpreter stands in a command (``then sh -c '...'``, ``docker exec ctr sh -c
  '...'``), and the body of a ``$(...)`` or backtick substitution, however they are quoted and whatever the body
  holds (``x=$(a | b)``, ``echo "$(f "x; y")"``): each is found in a command of the line and in the line as a whole;
- each command of the line and of those scripts apart, also without the closer of a grouping glued to its end
  (``(cd d && echo x > uv.lock)``), so a pattern that ends at its command is not hidden by what the line puts behind it.

A command behind ``sudo``, ``env`` or ``timeout`` is judged where it stands: the rules match a command wherever it
stands in the text, and the quoted text of its arguments stays masked.

The work is bounded, and a line that does not fit is refused, never judged on the part that does: when a bound runs
out ``CommandReadings.complete`` is False and the caller refuses the line, because a payload may sit in what was not
read. Each reading is expanded once. The scripts and substitutions nest, so reading them costs readings x length
(``eval eval eval ...``): they are limited to ``MAX_COMMAND_READINGS`` texts, and all the readings beside the line
itself to ``MAX_READING_CHARS`` characters. The commands apart are read in full, however many a line holds, because
the line as written can be thrown off by an apostrophe inside double quotes (``echo "it's"; rm -rf ~; echo 'x'``
masks the middle of it) and the command alone is then the only reading that shows what it does; they partition the
line, so they cost no more than its length.

[INPUT]
- core.security.shell_command_lexer::read_commands, split_command_spans (POS: Shared lexical layer of the shell command security checks)
- core.security.shell_wrapper_peel::MAX_COMMAND_READINGS, SHELLS, shell_script (POS: Shared reading of shell prefixes, the single home of the transparent-wrapper table)
- core.security.shell_substitution::substitution_bodies (POS: The one scan for command substitutions, shared by the prefix peel, the command readings and the risk classifier)

[OUTPUT]
- MAX_READING_CHARS: The most characters the readings beside the line itself may add up to.
- UNREAD_EVIDENCE: The bounds a line that does not fit ran into, as the threat evidence words them.
- CommandReadings: The texts to judge for a command line, whether every text it needs is among them, and which of them are whole command lines (``lines``).
- command_readings: The readings of a command line, the line as written first.

[POS]
Shell Command Readings — the texts the shell command rule tables are matched against.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Final, NamedTuple

from myrm_agent_harness.core.security.shell_command_lexer import read_commands, split_command_spans
from myrm_agent_harness.core.security.shell_substitution import substitution_bodies
from myrm_agent_harness.core.security.shell_wrapper_peel import MAX_COMMAND_READINGS, SHELLS, shell_script

# Every reading is matched against the whole rule catalogue, so a line that nests the same long script hundreds of
# times (``eval eval eval ...``) costs readings x length; the budget keeps that to a fraction of a second, far above
# what a real line nests.
MAX_READING_CHARS: Final = 256 * 1024

UNREAD_EVIDENCE: Final = f"more than {MAX_COMMAND_READINGS} readings or {MAX_READING_CHARS // 1024} KB of text"


class CommandReadings(NamedTuple):
    """The texts to judge for a command line, and whether every text it needs is among them."""

    texts: tuple[str, ...]
    complete: bool
    # How many of ``texts``, from the first, are whole command lines: the line as written, then each script.
    line_count: int

    @property
    def lines(self) -> tuple[str, ...]:
        """The line as written and each command line it hands to a shell, without the commands apart.

        For a check that reads the words of a command line itself, where the commands apart would only repeat words
        and show a heredoc body or a quoted text as if it ran.
        """
        return self.texts[: self.line_count]


def _statements(text: str) -> list[str]:
    """Each command of *text* apart (``a;b && c`` is three)."""
    return [text[start:end] for start, end in split_command_spans(text)]


# A ``(`` that opens a group: at the start of a command, or after a blank, a separator, another ``(`` or ``!``. One
# glued to a word is a substitution (``$(``, ``<(``) or part of a script's own text (``print(x)``).
_GROUP_OPENER: Final = re.compile(r"(?:^|[\s;&|({!])\(")


def _without_closers(statement: str) -> str:
    """*statement* without the ``)`` of a group glued to its end: ``echo x > uv.lock)`` of ``(cd d && ...)``.

    A rule whose pattern ends at its command or file name (``(?:\\s|$)``) does not see through a ``)`` stuck to it.
    A group opens in this statement or an earlier one, so a trailing ``)`` is read as a group closer when the
    statement holds a group opener or more ``)`` than ``(``. The ``)`` of ``print(x)`` or ``$(...)`` closes nothing
    the line puts behind it, and reading those statements twice would double the work on every line of a script.
    """
    stripped = statement.rstrip(") \t")
    if stripped == statement:
        return statement
    closes_group = statement.count(")") > statement.count("(") or _GROUP_OPENER.search(statement) is not None
    return stripped if closes_group else statement


def _embedded_scripts(statement: str) -> tuple[str, ...]:
    """The scripts a shell, ``eval`` or ``trap`` anywhere in *statement* is given (``trap 'cleanup' EXIT``).

    A script is run whatever stands in front of its interpreter: a prefix (``sudo``, ``env``, ``timeout``), a
    reserved word (``then sh -c '...'``), a redirection, ``docker exec ctr`` or ``ssh host``, a ``case`` arm. So each
    word that names an interpreter is tried, in the words of each command as ``read_commands`` resolves them:
    quotes removed, grouping parentheses and reserved words left out. ``eval`` joins every word after it into its
    script, so only the first ``eval`` of a command is read here; a later one is inside that script and is read
    with it.
    """
    scripts: list[str] = []
    for command in read_commands(statement):
        words = command.words
        eval_read = False
        for index, word in enumerate(words):
            base = word.rsplit("/", 1)[-1]
            script: str | None = None
            if base == "trap" and index + 2 < len(words) and not words[index + 1].startswith("-"):
                script = words[index + 1]
            elif base in SHELLS or (base == "eval" and not eval_read):
                eval_read = eval_read or base == "eval"
                script = shell_script(words, index)
            if script is not None:
                scripts.append(script.strip())
    return tuple(scripts)


def _handed_to_a_shell(text: str, statements: list[str]) -> Iterator[str]:
    """The command lines *text* hands to a shell: the scripts and the bodies of the substitutions of its *statements*.

    Each statement is read as written and without the closer of a grouping glued to its end, which is how the
    commands of the line are judged apart. A substitution can span statements, because its body holds a separator
    (``x=$(a | b)``) or quotes that end the quote the statement starts in (``echo "$(f "x; y")"``), and then no
    statement holds all of it: the bodies are also read in *text* as a whole.
    """
    for statement in statements:
        for source in dict.fromkeys((statement, _without_closers(statement))):
            yield from _nonblank(_embedded_scripts(source))
            yield from _nonblank(substitution_bodies(source))
    yield from _nonblank(substitution_bodies(text))


def _nonblank(scripts: Iterable[str]) -> Iterator[str]:
    """The *scripts* that say something, each without the blanks around it."""
    return (script.strip() for script in scripts if script.strip())


def command_readings(command: str) -> CommandReadings:
    """The texts to judge for *command*, the line as written first, then what it hands to a shell, then each command.

    The scripts are found first, in every command of the line and in the line as a whole and, one nesting level at a
    time, of each script; the commands of the line and of its scripts come last, each apart. A text that no longer fits
    the bounds leaves ``complete`` False: the texts found so far are all there is to judge, and the caller refuses the
    line.
    """
    root = command.strip()
    readings: dict[str, None] = {root: None}
    room = MAX_READING_CHARS
    pending = [root]
    parsed: list[list[str]] = []
    while pending:
        text = pending.pop()
        statements = _statements(text)
        parsed.append(statements)
        for script in _handed_to_a_shell(text, statements):
            if script in readings:
                continue
            room -= len(script)
            if len(readings) >= MAX_COMMAND_READINGS or room < 0:
                return CommandReadings(tuple(readings), complete=False, line_count=len(readings))
            readings[script] = None
            pending.append(script)
    line_count = len(readings)
    for statements in reversed(parsed):
        for statement in statements:
            for text in (statement, _without_closers(statement)):
                if not text or text in readings:
                    continue
                room -= len(text)
                if room < 0:
                    return CommandReadings(tuple(readings), complete=False, line_count=line_count)
                readings[text] = None
    return CommandReadings(tuple(readings), complete=True, line_count=line_count)
