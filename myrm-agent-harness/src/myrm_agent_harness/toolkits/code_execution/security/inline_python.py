"""The inline Python a shell command line starts, read from the words a shell passes on.

``python -c`` hands a program to the interpreter. The bash tool runs one in its Python wrapper only when it is the
whole command (``python_program``); any other is refused, with the ways to run the program instead. The refusal has to
find a run wherever a shell starts one and nowhere else, which a pattern over the text cannot tell apart:

- A run stands behind whatever the line puts in front of the interpreter (``sudo``, ``env``, ``uv run``,
  ``docker exec ctr``), and the interpreter is spelled with a path (``/usr/bin/python3``), a version
  (``python3.12``), a variable named like it (``$PYTHON``) or options before ``-c`` (``-u``, ``-W ignore``, ``-uc``).
  The options are read as the interpreter reads them, so the ``-c`` of ``python3 -m pytest -c pytest.ini`` or
  ``python3 tool.py -c conf`` belongs to the module or the script and starts nothing.
- Words that only name ``python -c`` run nothing: a quoted sentence (``git commit -m "...python3 -c..."``), a comment,
  and the body of a heredoc a command only reads (``cat > notes.md <<EOF``). A line is therefore read by its words, with
  the quotes resolved, the comments dropped and the bodies of those heredocs cut. The body of a heredoc a shell reads
  is a script and stays.

The words carry no way to tell a run from a program that is only given the name ``python`` and a ``-c`` of its own
(``conda install python -c conda-forge``), so that is read as a run. The scripts a shell reads (``sh -c``, ``eval``,
``$(...)``, a heredoc fed to a shell) arrive here as lines of their own, and a ``$(...)`` in the body of a heredoc a
command only reads is one of them whatever its delimiter, since the lines are found before the bodies are cut. A string
some other program turns into a command (``ssh host "python3 -c ..."``, ``watch "..."``, ``echo "..." | sh``) is one
word of that program and is not read.

[INPUT]
- core.security.shell_command_lexer::read_commands (POS: Shared lexical layer of the shell command security checks; every reader of a command line agrees on its words)
- core.security.shell_operands::split_heredocs (POS: Shared reading of the file-naming words of a shell script)

[OUTPUT]
- find_inline_python: The words that start the first inline Python run among command lines, or ``None``.

[POS]
Word-level reader of ``python -c`` for the shell command analyzer, so the refusal judges what a shell starts and not
what a command line mentions.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from myrm_agent_harness.core.security.shell_command_lexer import read_commands
from myrm_agent_harness.core.security.shell_operands import split_heredocs

# ``python``, ``python3``, ``python3.12`` and the free-threaded and debug builds (``python3.13t``). Case-insensitive
# because the interpreter starts under any case on a case-insensitive file system.
_INTERPRETER: Final = re.compile(r"python(?:[0-9]+(?:\.[0-9]+)*[dt]{0,2})?", re.IGNORECASE)
# What a word carries glued in front of the interpreter's name: the opener of a subshell (``then (python3 -c ...)``) or
# of a process substitution (``<(python3 -c ...)``). The lexer separates them only at the start of a command.
_OPENERS: Final = re.compile(r"(?:[<>]?\()+")
# A word that is one variable (``$PYTHON``, ``${PYTHON}``): the words cannot say what it holds, its name can.
_VARIABLE: Final = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
# Short options that take a value, glued to the option (``-Wignore``) or in the next word (``-W ignore``).
_VALUE_OPTIONS: Final = "WX"
# The one long option that takes a value: the next word.
_LONG_VALUE_OPTION: Final = "--check-hash-based-pycs"


def _interpreter(word: str) -> str | None:
    """The interpreter *word* names, without the openers glued to it, or ``None``.

    A word names it by the program it ends in (``/usr/bin/python3``) or, when it is one variable, by that variable
    (``$PYTHON``).
    """
    opener = _OPENERS.match(word)
    name = word[opener.end() :] if opener else word
    variable = _VARIABLE.fullmatch(name)
    program = (variable[1] or variable[2]) if variable else name.rsplit("/", 1)[-1]
    return name if _INTERPRETER.fullmatch(program) else None


def _read_options(words: Sequence[str], start: int) -> tuple[int | None, int]:
    """Read the interpreter's options from ``words[start:]`` the way it reads its command line.

    Returns the index of the word that carries ``-c`` (``None`` when the interpreter runs a module, a script or
    standard input instead) and the index where the reading stopped. The options end at the first word that is not one
    (a script, ``-``), at ``--`` and at ``-m``. A short option cluster is read letter by letter (``-uc``); ``-c`` takes
    the rest of its word or the next one as the program, and the options that take a value (``-W``, ``-X``) leave that
    value out of the options, so it is no interpreter name nor flag.
    """
    index = start
    while index < len(words):
        word = words[index]
        if len(word) < 2 or word[0] != "-" or word == "--":
            return None, index
        index += 1
        if word[1] == "-":
            if word == _LONG_VALUE_OPTION:
                index += 1
            continue
        for offset, flag in enumerate(word[1:], start=1):
            if flag == "c":
                return index - 1, index
            if flag == "m":
                return None, index
            if flag in _VALUE_OPTIONS:
                if offset == len(word) - 1:
                    index += 1
                break
    return None, index


def _inline_run(words: Sequence[str]) -> str | None:
    """The words that start inline Python in the *words* of one command, or ``None``.

    Every word that names the interpreter is tried, wherever it stands. The words an unsuccessful reading went through
    are not read again, so a line is read once however many interpreter names its options repeat.
    """
    index = 0
    while index < len(words):
        interpreter = _interpreter(words[index])
        if interpreter is None:
            index += 1
            continue
        flag, stop = _read_options(words, index + 1)
        if flag is not None:
            # A program glued to the flag (``-c'print(1)'``) is no part of what the refusal names.
            stem = words[flag][: words[flag].index("c") + 1]
            return " ".join([interpreter, *words[index + 1 : flag], stem])
        index = stop
    return None


def find_inline_python(lines: Iterable[str]) -> str | None:
    """The words that start the first inline Python run in *lines*, or ``None`` when no command in them starts one.

    *lines* are whole command lines: the line as written and each command line it hands to a shell
    (``command_readings(...).lines``). The bodies of the heredocs a command only reads are cut first, so words in them
    are text; the commands of what is left are read with their quotes resolved and their comments dropped.
    """
    for line in lines:
        script, _data_bodies = split_heredocs(line)
        for command in read_commands(script):
            if (run := _inline_run(command.words)) is not None:
                return run
    return None
