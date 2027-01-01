"""The awk program that starts a command or opens a socket, read from the words a shell passes on.

awk starts a command with ``system()``, with a pipe to or from a command (``print | "sh"``, ``"id" | getline``) or with a
coprocess (``|&``), and opens a socket by the names ``/inet/tcp/...`` and ``/dev/tcp/...``. Its program is a quoted
argument, and the quote-stripped text the rule tables read masks that argument, so no table rule sees the escape. The
words a shell passes on carry the program with its quotes resolved, so every argument of an awk command is searched.

A pipe is an escape only where awk reads one: it is followed by a command name, a quoted command or ``getline``. A
pipe inside a string (``print $1 " | " $2``) and the logical ``||`` are text and stay allowed.

[INPUT]
- core.security.shell_command_lexer::read_commands (POS: Shared lexical layer of the shell command security checks; every reader of a command line agrees on its words)
- core.security.shell_operands::split_heredocs (POS: Shared reading of the file-naming words of a shell script)
- core.security.shell_wrapper_peel::program_index (POS: Shared reading of shell prefixes, the single home of the prefix table)

[OUTPUT]
- AWK_PROGRAM_ESCAPE: The refusal text of an awk program that starts a command or opens a socket.
- find_awk_program_escape: The command line whose awk command carries such an escape, or ``None``.

[POS]
Word-level reader of awk's command and socket escapes for the shell command analyzer, so the refusal judges the program a
shell hands to awk and not the quoting around it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from myrm_agent_harness.core.security.shell_command_lexer import read_commands
from myrm_agent_harness.core.security.shell_operands import split_heredocs
from myrm_agent_harness.core.security.shell_wrapper_peel import program_index

AWK_PROGRAM_ESCAPE: Final = "AWK program that starts a command or opens a socket"

_AWK_PROGRAMS: Final = frozenset({"awk", "gawk", "mawk", "nawk"})
# A single pipe (not the logical ``||``) followed by a quoted command name, ``getline`` or a bare command; a quote then a
# space is text. ``system(`` calls a shell, and the two socket names are gawk's network files.
_ESCAPE: Final = re.compile(
    r"system\s*\(|(?<!\|)\|(?!\|)&?\s*(?:\"[^\s\"]|getline\b|[A-Za-z_$(])|/(?:inet|dev)/(?:tcp|udp)/"
)


def find_awk_program_escape(lines: Iterable[str]) -> str | None:
    """The first command line in *lines* whose awk command starts a command or opens a socket, or ``None``.

    *lines* are whole command lines: the line as written and each command line it hands to a shell
    (``command_readings(...).lines``). The bodies of the heredocs a command only reads are cut first, as
    ``find_inline_python`` cuts them.
    """
    for line in lines:
        script, _data_bodies = split_heredocs(line)
        for command in read_commands(script):
            words = command.words
            program = program_index(words)
            if words[program].rsplit("/", 1)[-1] not in _AWK_PROGRAMS:
                continue
            if any(_ESCAPE.search(word) for word in words[program + 1 :]):
                return " ".join(line.split())
    return None
