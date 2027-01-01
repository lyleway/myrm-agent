"""The flags each prefix a shell accepts in front of a command takes, and the flags after which it runs no command.

[INPUT]
- None: constants only, read by ``shell_wrapper_peel`` when it walks a command's prefix chain.

[OUTPUT]
- Prefix: how one prefix swallows the words in front of the command it hands control to (flags with a value glued
  on, flags with the value in the next word, flags after which the prefix runs nothing).
- PREFIXES: the prefixes the deny, ask and destructive directions read through, keyed by program name.

[POS]
The grammar of the wrapper prefixes (``sudo``, ``nohup``, ``env``, ``xargs``, ...), kept apart from the walk that
uses it so the table can be reviewed on its own. The transparent wrappers (``command``, ``time``, ``timeout``) are
not here: ``shell_wrapper_peel`` reads them in both directions.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final


@dataclass(frozen=True, slots=True)
class Prefix:
    """How one prefix swallows the words in front of the command it hands control to."""

    # A flag whose value is glued to it (``-o0``, ``--user=me``). Matching requires the token to be longer
    # than the prefix, so ``-o`` alone falls through to ``skips_next``.
    attached: tuple[str, ...] = ()
    # A flag whose value is the word after it.
    skips_next: frozenset[str] = frozenset()
    # A flag after which the prefix runs no command at all (``sudo -v``).
    stops: frozenset[str] = frozenset()
    # Same as ``stops``, for a flag carrying its value glued on (``ionice -p123``).
    stops_glued: tuple[str, ...] = ()


PREFIXES: Final[Mapping[str, Prefix]] = MappingProxyType(
    {
        "sudo": Prefix(
            attached=(
                "-u",
                "-g",
                "-p",
                "-C",
                "-r",
                "-t",
                "-U",
                "-T",
                "-R",
                "--user=",
                "--group=",
                "--prompt=",
                "--close-from=",
                "--chroot=",
                "--host=",
                "--role=",
                "--type=",
                "--other-user=",
                "--command-timeout=",
            ),
            skips_next=frozenset(
                {
                    "-u",
                    "-g",
                    "-p",
                    "-C",
                    "-r",
                    "-t",
                    "-U",
                    "-T",
                    "-R",
                    "--user",
                    "--group",
                    "--prompt",
                    "--close-from",
                    "--chroot",
                    "--host",
                    "--role",
                    "--type",
                    "--other-user",
                    "--command-timeout",
                }
            ),
            stops=frozenset(
                {"-v", "-k", "-l", "-V", "-h", "--validate", "--reset-timestamp", "--list", "--version", "--help"}
            ),
        ),
        "doas": Prefix(
            attached=("-u",),
            skips_next=frozenset({"-u", "-C"}),
            stops=frozenset({"-V", "-h", "--version", "--help"}),
        ),
        "nohup": Prefix(stops=frozenset({"--help", "--version"})),
        "nice": Prefix(
            attached=("-n",),
            skips_next=frozenset({"-n", "--adjustment"}),
            stops=frozenset({"--help", "--version"}),
        ),
        "env": Prefix(
            attached=("--unset=", "--chdir=", "--split-string="),
            skips_next=frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
            stops=frozenset({"--help", "--version"}),
        ),
        "setsid": Prefix(stops=frozenset({"--help", "--version"})),
        "stdbuf": Prefix(
            attached=("-i", "-o", "-e", "--input=", "--output=", "--error="),
            skips_next=frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
            stops=frozenset({"--help", "--version"}),
        ),
        "ionice": Prefix(
            attached=("-c", "-n", "--class=", "--classdata="),
            skips_next=frozenset({"-c", "-n", "--class", "--classdata"}),
            stops=frozenset({"-p", "-P", "--help", "--version"}),
            stops_glued=("-p", "-P"),
        ),
        "xargs": Prefix(
            attached=("-I", "-i", "-L", "-l", "-n", "-P", "-s", "-d", "-E", "-a"),
            skips_next=frozenset(
                {
                    "-I",
                    "-i",
                    "-L",
                    "-l",
                    "-n",
                    "-P",
                    "-s",
                    "-d",
                    "-E",
                    "-a",
                    "--arg-file",
                    "--delimiter",
                    "--eof",
                    "--replace",
                    "--max-lines",
                    "--max-args",
                    "--max-procs",
                    "--max-chars",
                }
            ),
            stops=frozenset({"--help", "--version"}),
        ),
        "watch": Prefix(
            attached=("-n",),
            skips_next=frozenset({"-n", "--interval"}),
            stops=frozenset({"-h", "--help", "-v", "--version"}),
        ),
    }
)
