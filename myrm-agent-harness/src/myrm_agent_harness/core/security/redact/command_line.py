"""Credential redaction of a shell command, or of the Python source a run starts with, that is stored or shown.

A command is kept by the audit log and by the background-job registry, read back by the agent, and quoted by log
lines. Its credentials sit in three recognisable shapes: after a command name that takes one (``curl -u``,
``sshpass -p``), after a credential-named parameter (``--token x``, ``API_KEY=x``), and inside a value shape
(``sk-...``, ``user:pw@host``); a secret given as a bare argument (``deploy.sh s3cr3t``) has none of them and stays. The
shared redactor knows the first and the third, and the parameters whose name says a credential (``--db-password``). This
module adds the ones whose name only hints at it (``--key``, ``--auth``, ``--bearer``): the shared redactor keeps
``sort --key=2`` readable in a file or a tool result, while a text known to be a command masks it. Python source
adds two shapes no command has: a credential-named option in an argv list (``["curl", "--key", "x"]``) and an item
assigned a literal (``os.environ["X_API_KEY"] = "x"``).

[INPUT]
- bounded_replace::_replace_pattern_bounded (POS: Bounded regex replacement, the ReDoS guard of every redaction pass)
- engine::redact_sensitive_text (POS: Redaction pipeline and public API of the redactor)

[OUTPUT]
- redact_command_line(command) -> str — the command with the credentials its parameter names, command rules and value shapes give away masked; whitespace and line breaks as written
- command_preview(command, limit) -> str — the first ``limit`` characters of the masked command, ``...`` after a cut
- python_source_preview(source, limit) -> str — the same for Python source: the argv-list and item-assignment shapes are masked too

[POS]
Entry of the commands the audit log and the background-job registry keep (``agent/meta_tools/bash`` calls it for both),
of the command fields the event log persists (``agent/event_log``) and the preview of the commands a log line quotes
(bash, file operations, the completion guard, code execution, ``safe_exec``, the CLI agent runtime, skill dynamic
context and the SSH vault call it); the start line of a Python run quotes its source through ``python_source_preview``.
"""

from __future__ import annotations

import re

from .bounded_replace import _replace_pattern_bounded
from .engine import redact_sensitive_text

# A long option is named by one of these words (``--key``, ``--auth``); an assignment by a name that ends in one (``MY_TOKEN=x``).
_KEYWORDS = (
    "token", "password", "passwd", "pwd", "api_key", "apikey", "api-key", "secret", "key", "auth",
    "credential", "credentials", "access_key", "access-key", "private_key", "private-key", "bearer", "authorization",
)  # fmt: skip
_NAMES = "|".join(re.escape(keyword) for keyword in _KEYWORDS)

# A value is one quoted string or one run of unquoted characters. A single-quoted string ends at the next ``'``, a
# double-quoted one at the next ``"`` that no backslash escapes, and what is inside holds anything (a space, a separator,
# the other kind of quote). A run of unquoted characters ends at whitespace, a quote, a separator, a bracket or a
# backtick, and a backslash keeps the next character in it. A quote that follows a value is never read as its next part:
# a credential typed inside a quoted argument (``-e "API_KEY=x" -e "B=1"``) is followed by the quote that closes that
# argument, and the arguments after the value stay as written. A quoted string that is empty or never closes has nothing
# or no end to mask and is not matched.
_VALUE = r"""(?:'[^']+'|"(?:[^"\\]|\\.)+"|(?:\\.|[^\s"'`;|&<>()\\])+)"""

# ``--token=x`` / ``--token x`` / ``--token="x"`` and the environment form ``TOKEN=x``. A short option (``-t x``) has no
# name to go by: the command rules and the shared redactor handle those, this pass does not guess.
_LONG_OPTION_RE = re.compile(rf"--({_NAMES})[=\s]+{_VALUE}", re.IGNORECASE)
_ASSIGNMENT_RE = re.compile(rf"({_NAMES})={_VALUE}", re.IGNORECASE)

# A Python string literal with something in it, a backslash keeping the next character inside; ``f``, ``r`` or ``b`` may
# stand in front of the quote.
_PY_STRING = r"""[rbfuRBFU]{0,2}(?:'(?:[^'\\\n]|\\.)+'|"(?:[^"\\\n]|\\.)+")"""

# The two credential shapes only source code writes; the rest (``API_KEY = "x"``, ``f(api_key="x")``, ``{"api-key": "x"}``,
# a command line inside a string) the passes above and the shared redactor already read.
# ``["curl", "--key", "x"]``: an option whose name ends in a credential word (``--key``, ``--db-password``) and the
# element after it, which is its value.
_ARGV_OPTION_RE = re.compile(
    rf"""(?P<head>(["'])--[\w.-]*(?:{_NAMES})\2\s*,\s*)(?P<value>{_PY_STRING})""", re.IGNORECASE
)
# ``os.environ["X_API_KEY"] = "x"``: an item whose name ends in a credential word, assigned a literal.
_ITEM_ASSIGNMENT_RE = re.compile(
    rf"""(?P<head>\[\s*(["'])[^"'\n\]]*(?:{_NAMES})\2\s*\]\s*=\s*)(?P<value>{_PY_STRING})""", re.IGNORECASE
)


def _redact_named_parameters(command: str) -> str:
    """Mask the value of every credential-named parameter; whitespace and line breaks stay as written."""
    command = _replace_pattern_bounded(command, _LONG_OPTION_RE, lambda m: f"--{m.group(1)}=***REDACTED***")
    return _replace_pattern_bounded(command, _ASSIGNMENT_RE, lambda m: f"{m.group(1)}=***REDACTED***")


def _redact_credential_literals(source: str) -> str:
    """Mask the literal that follows a credential-named argv option or item: ``"x"`` becomes ``"***REDACTED***"``."""
    for pattern in (_ARGV_OPTION_RE, _ITEM_ASSIGNMENT_RE):
        source = _replace_pattern_bounded(source, pattern, lambda m: f'{m.group("head")}"***REDACTED***"')
    return source


def _cut(masked: str, limit: int) -> str:
    return masked if len(masked) <= limit else f"{masked[:limit]}..."


def redact_command_line(command: str) -> str:
    """Return ``command`` with the credentials it gives away by name, command rule or value shape masked."""
    if not command or not isinstance(command, str):
        return command
    return redact_sensitive_text(_redact_named_parameters(command))


def command_preview(command: str, limit: int) -> str:
    """Return the first ``limit`` characters of ``command`` masked as ``redact_command_line`` does, ``...`` after a cut.

    The command is masked whole and cut afterwards: a value cut off before its closing quote is an unterminated quote,
    which the named pass does not match, so the characters of it before the cut would stay.
    """
    return _cut(redact_command_line(command), limit)


def python_source_preview(source: str, limit: int) -> str:
    """Return the first ``limit`` characters of Python ``source`` with its credentials masked, ``...`` after a cut.

    A line of source says what a command says (``API_KEY = "x"``) and two things a command cannot: an argv list and an
    item assignment. Masked whole and cut afterwards, as ``command_preview`` does.
    """
    return _cut(redact_command_line(_redact_credential_literals(source)), limit)
