"""What the Python parser raises for text that is not a usable program, and the file name command text is parsed under.

``ast.parse``, ``compile`` and ``ast.literal_eval`` run on text nobody here wrote: a model's script, a skill file, a tool
argument, a workflow template. A syntax error is the common failure, but the parser has others, and a handler that names
only ``SyntaxError`` lets them escape. In a gate that crash is a verdict the author of the text chooses: the caller
either fails on every call, or, when an outer handler swallows the error, falls back to a permissive default.

``PYTHON_PARSE_ERRORS`` names every failure the text itself can cause:

- ``SyntaxError`` (and ``IndentationError``): the text is not Python.
- ``ValueError``: the parser cannot take the text at all; a lone surrogate raises its subclass ``UnicodeEncodeError``.
- ``RecursionError``: an expression chained or nested so deeply that building the tree, or a recursive walk over it,
  exceeds the interpreter's recursion limit. A visitor that recurses once per level gives up after a few hundred
  chained operators, far below any limit of the parser itself.
- ``MemoryError``: the parser's own stack is exhausted by the same kind of text.

``PYTHON_LITERAL_ERRORS`` adds ``TypeError`` for ``ast.literal_eval``, which raises it for a literal the parser accepts
but Python cannot build, such as a dict key or a set member that is a list.

Shell text is read as Python too, and the compiler warns about it before it reports the syntax error: a regex in a shell
argument holds an invalid escape sequence. The warning is no failure of the text, yet it is printed on every parse, and
under ``-W error`` it raises a ``SyntaxError`` that a gate reads as "not Python". ``COMMAND_TEXT_FILENAME`` is the
file name such text is parsed under, and importing this module silences ``SyntaxWarning`` for that name alone, ahead of
a filter set at start-up. A filter installed after the import, such as the one pytest applies around each test, sits in
front of it, so a test of the silence runs in a fresh interpreter.

[INPUT]
- (none)

[OUTPUT]
- PYTHON_PARSE_ERRORS: Every exception ``ast.parse``, ``compile`` and a recursive walk of the parsed tree raise for text
  that is not a usable program.
- PYTHON_LITERAL_ERRORS: ``PYTHON_PARSE_ERRORS`` plus ``TypeError``, the failures of ``ast.literal_eval``.
- COMMAND_TEXT_FILENAME: The file name command text is parsed under; ``SyntaxWarning`` for that name is silenced.

[POS]
The one definition of "this text could not be analysed as Python" for every site that treats such text as a normal
outcome, and of the file name that text is parsed under. An architecture test refuses a handler that names
``SyntaxError`` around a parse call without covering the rest of this set, and a completeness test checks the set
against what the running interpreter raises.
"""

from __future__ import annotations

import re
import warnings

PYTHON_PARSE_ERRORS: tuple[type[Exception], ...] = (SyntaxError, ValueError, RecursionError, MemoryError)
PYTHON_LITERAL_ERRORS: tuple[type[Exception], ...] = (*PYTHON_PARSE_ERRORS, TypeError)

# One filter installed at import: ``warnings.catch_warnings`` swaps the whole process-wide filter list and is not
# thread-safe. The filter matches this file name only, so every other warning stays loud.
COMMAND_TEXT_FILENAME = "<command-text>"
warnings.filterwarnings("ignore", category=SyntaxWarning, module=re.escape(COMMAND_TEXT_FILENAME))
