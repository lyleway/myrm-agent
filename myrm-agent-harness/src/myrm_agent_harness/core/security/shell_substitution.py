"""The command text a shell runs inside ``$(...)`` and backticks, read past the quoting the shell applies to it.

[INPUT]
- The raw text of one command line or one command, quotes, escapes and nested substitutions included.

[OUTPUT]
- substitution_bodies: the command text inside each ``$(...)`` and backtick the shell would run. An arithmetic
  ``$((...))`` runs no command of its own, so only a substitution nested inside it is returned.

[POS]
The one scan for command substitutions, shared by the prefix peel (``shell_wrapper_peel.direct_command_readings``),
the command readings and the risk classifier, so they cannot disagree about where a substitution starts or ends.
Pure function over text, with no dependency on the prefix tables.
"""

from __future__ import annotations


def substitution_bodies(text: str) -> list[str]:
    """The command text inside each ``$(...)`` and backtick substitution the shell would run.

    Text the shell does not expand is not read: a single-quoted ``$(`` is literal. An arithmetic expansion
    (``$((...))``) runs no command of its own, so its expression is not a command and is not returned — but a
    ``$(...)`` or backtick nested inside it does run, so that one is. The scan is deliberately approximate
    about quoting inside the substitution body, which can only make a caller look at more text.
    """
    bodies: list[str] = []
    _collect_bodies(text, bodies)
    return bodies


def _collect_bodies(text: str, bodies: list[str]) -> None:
    """Append the command text of each real substitution in *text* to *bodies* (see :func:`substitution_bodies`)."""
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "'":
            closing = text.find("'", index + 1)
            index = length if closing < 0 else closing + 1
            continue
        if char == "$" and text[index + 1 : index + 2] == "(":
            closing = _matching_paren(text, index + 1)
            if closing < 0:
                break
            if text[index + 2 : index + 3] == "(":
                # ``$((...))`` is arithmetic: its expression runs no command, but a substitution inside it does.
                _collect_bodies(text[index + 2 : closing], bodies)
            else:
                bodies.append(text[index + 2 : closing])
            index = closing + 1
            continue
        if char == "`":
            closing = _next_backtick(text, index + 1)
            if closing < 0:
                break
            bodies.append(text[index + 1 : closing])
            index = closing + 1
            continue
        index += 1


def _matching_paren(text: str, open_index: int) -> int:
    """Index of the ``)`` closing the ``(`` at *open_index*, or -1 when it never closes."""
    depth = 0
    index = open_index
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "'":
            closing = text.find("'", index + 1)
            if closing < 0:
                return -1
            index = closing + 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _next_backtick(text: str, start: int) -> int:
    """Index of the backtick closing a substitution opened before *start*, or -1 when it never closes."""
    index = start
    length = len(text)
    while index < length:
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "`":
            return index
        index += 1
    return -1
