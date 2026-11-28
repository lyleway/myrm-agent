"""Open a terminal on the pseudo terminal facility of the host.

[INPUT]
- toolkits.terminal.posix::spawn_posix_terminal (POS: pty-backed terminal of a POSIX host)
- toolkits.terminal.windows::spawn_windows_terminal (POS: ConPTY-backed terminal of a Windows host)
- toolkits.terminal.types::Terminal, TerminalSize (POS: platform-neutral contract)
- utils.os_compat::IS_WIN (POS: whether the host is Windows)

[OUTPUT]
- open_terminal: start a process on a new pseudo terminal
- terminal_supported: whether this host can open terminals
- DEFAULT_TERM: the terminal type a process is told it runs on

[POS]
Single entry of the terminal toolkit. The platform modules are imported on the platform that uses them only: the POSIX
one needs ``termios`` and ``fcntl``, the Windows one needs pywinpty. A terminal has a person at it, so the process is
told what kind of terminal it is on (``TERM``) and is not told that a pipeline started its host.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Mapping, Sequence
from pathlib import Path

from myrm_agent_harness.toolkits.terminal.types import Terminal, TerminalSize
from myrm_agent_harness.utils.os_compat import IS_WIN

# What a terminal emulator built on xterm.js (and every other xterm-compatible one) understands.
DEFAULT_TERM = "xterm-256color"

# The names by which a process learns that a pipeline, not a person, started it. A CLI that finds one stops being
# interactive: the Gemini CLI prints "Please set an Auth method" and exits instead of showing its sign-in menu, because
# it takes ``CI`` and ``GITHUB_ACTIONS`` for a pipeline, and the ``is-in-ci`` check of the Ink framework it draws with
# looks for ``CI``, ``CONTINUOUS_INTEGRATION`` and any name that starts with ``CI_``. Besides those, the variable by which
# each common pipeline announces itself. A host that runs in a pipeline must not hand them on.
_PIPELINE_MARKERS = frozenset(
    {
        "CI",
        "CONTINUOUS_INTEGRATION",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "CIRCLECI",
        "TRAVIS",
        "BUILDKITE",
        "JENKINS_URL",
        "TF_BUILD",
        "TEAMCITY_VERSION",
        "APPVEYOR",
        "DRONE",
    }
)
_PIPELINE_MARKER_PREFIX = "CI_"


def _is_pipeline_marker(name: str) -> bool:
    upper = name.upper()
    return upper in _PIPELINE_MARKERS or upper.startswith(_PIPELINE_MARKER_PREFIX)


def terminal_supported() -> bool:
    """Whether this host can open terminals: a POSIX host always can, a Windows host needs pywinpty installed."""
    if IS_WIN:
        return importlib.util.find_spec("winpty") is not None
    return True


async def open_terminal(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    size: TerminalSize | None = None,
) -> Terminal:
    """Start ``argv`` in ``cwd`` on a new pseudo terminal.

    ``env`` is the whole environment of the process, less the names that tell a process a pipeline started it;
    ``TERM`` is added when the caller does not set it. Raises ``TerminalUnavailableError`` when the host cannot create a
    pseudo terminal, ``FileNotFoundError`` when the command or ``cwd`` does not exist and ``ValueError`` for an empty
    command.
    """
    if not argv:
        raise ValueError("A terminal needs a command to run")
    if not cwd.is_dir():
        raise FileNotFoundError(f"Terminal working directory does not exist: {cwd}")
    terminal_env = {
        "TERM": DEFAULT_TERM,
        **{name: value for name, value in env.items() if not _is_pipeline_marker(name)},
    }
    terminal_size = size or TerminalSize()
    if IS_WIN:
        from myrm_agent_harness.toolkits.terminal.windows import spawn_windows_terminal

        return await spawn_windows_terminal(argv, cwd=cwd, env=terminal_env, size=terminal_size)
    from myrm_agent_harness.toolkits.terminal.posix import spawn_posix_terminal

    return await spawn_posix_terminal(argv, cwd=cwd, env=terminal_env, size=terminal_size)
