"""Where a bare command name is found on Windows, and what a batch file does to the arguments it is given.

CreateProcess appends ``.exe`` to a command that has no extension and tries nothing else, so ``gemini`` is not found
when npm installed it as ``gemini.cmd``. A batch file's command line is then read by ``cmd.exe``, which takes
``& | < > ^ %`` and a line break in an argument as its own syntax: ``&`` starts another command, ``>`` writes a file,
``%name%`` is replaced by the variable. An npm shim is therefore started as what it runs (``node`` and the script, or
the native program), and any other batch file only with arguments that ``cmd.exe`` leaves alone.

[INPUT]
- utils.os_compat::IS_WIN (POS: Unified abstractions for POSIX/Windows differences (file locks, process groups))

[OUTPUT]
- resolve_launch: the argv a runtime spawns for a command and its arguments
- LaunchRefusedError: a batch file that cannot be given its arguments as they are

[POS]
The one step between a configured command and CreateProcess, shared by every runtime that starts an agent. Off Windows
it returns the command line unchanged. An npm shim is recognised only when the file is exactly what npm writes for a
node script or for a native program, and what it runs is there, so a shim of any other shape is judged as the batch
file it is. A path the file system refuses to answer for counts as not there, so an unreadable directory of PATH never
keeps a command in a later one from starting.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from myrm_agent_harness.utils.os_compat import IS_WIN

_DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"
_BATCH_SUFFIXES = frozenset({".bat", ".cmd"})
# What cmd.exe reads as syntax in a batch file's command line: a command separator, a pipe, a redirection, an escape,
# a variable, a line break.
_CMD_SYNTAX = frozenset("&|<>^%\r\n")
_TARGET = "{target}"
_SHIM_HEAD = (
    "@ECHO off",
    "GOTO start",
    ":find_dp0",
    "SET dp0=%~dp0",
    "EXIT /b",
    ":start",
    "SETLOCAL",
    "CALL :find_dp0",
)
# The shim npm writes for a node script: it runs with the node beside the shim, else the one on PATH.
_NODE_SHIM = "\n".join(
    (
        *_SHIM_HEAD,
        "",
        'IF EXIST "%dp0%\\node.exe" (',
        '  SET "_prog=%dp0%\\node.exe"',
        ") ELSE (",
        '  SET "_prog=node"',
        "  SET PATHEXT=%PATHEXT:;.JS;=;%",
        ")",
        "",
        'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\{target}" %*',
    )
)
# The shim npm writes for a program that is no script (Claude Code ships its own executable): it runs as it is.
_NATIVE_SHIM = "\n".join((*_SHIM_HEAD, '"%dp0%\\{target}"   %*'))
_TARGET_MARK = '"%dp0%\\'


class LaunchRefusedError(ValueError):
    """A batch file whose command line cmd.exe would read differently from the arguments it was given."""


@dataclass(frozen=True, slots=True)
class _ShimTarget:
    path: Path
    on_node: bool


def resolve_launch(
    command: str, args: Sequence[str], env: Mapping[str, str], *, windows: bool | None = None
) -> list[str]:
    """The argv that starts ``command`` with ``args`` as ``env`` sees PATH.

    On Windows a command is resolved through PATH and PATHEXT to the file it runs, and a batch file is started as what
    it is: an npm shim as what it runs (``node`` and its script, or its program), any other as itself.

    Raises:
        LaunchRefusedError: the file is a batch file, not an npm shim, and its path or an argument holds a character
            cmd.exe would read as syntax.
    """
    on_windows = IS_WIN if windows is None else windows
    if not on_windows:
        return [command, *args]
    found = _find(command, env)
    if found is None:
        return [command, *args]  # the spawn names the program that is missing
    if found.suffix.lower() not in _BATCH_SUFFIXES:
        return [str(found), *args]
    unwrapped = _shim_command(found, env)
    if unwrapped is not None:
        return [*unwrapped, *args]
    syntax = sorted({char for part in (str(found), *args) for char in part if char in _CMD_SYNTAX})
    if syntax:
        shown = ", ".join(repr(char) for char in syntax)
        msg = (
            f"{found.name} is a batch file and cmd.exe would read {shown} in its path or arguments as part of the "
            "command line. Start the agent from its executable, or leave the character out."
        )
        raise LaunchRefusedError(msg)
    return [str(found), *args]


def _variable(env: Mapping[str, str], name: str, default: str = "") -> str:
    """``name`` in ``env`` whatever its case (Windows names have none), else in this process, else ``default``."""
    for source in (env, os.environ):
        for key, value in source.items():
            if key.upper() == name and value:
                return value
    return default


def _find(command: str, env: Mapping[str, str], pathext: str | None = None) -> Path | None:
    """The file CreateProcess or cmd.exe would run for ``command``: PATH and PATHEXT, never the current directory.

    A directory of PATH that the user may not read holds nothing and the search goes on: ``os.path.isfile`` is false
    for every error of the lookup, where ``Path.is_file`` raises for a refused one and would end the turn.
    """
    extensions = [
        extension.lower()
        for extension in (_variable(env, "PATHEXT", _DEFAULT_PATHEXT) if pathext is None else pathext).split(";")
        if extension
    ]
    suffix = os.path.splitext(command)[1].lower()
    names = [command] if suffix in extensions else [command + extension for extension in extensions]
    if os.path.dirname(command):
        directories = [""]  # the command names its own directory
    else:
        directories = [directory.strip('"') for directory in _variable(env, "PATH").split(os.pathsep) if directory]
    for directory in directories:
        for name in names:
            candidate = Path(directory, name)
            if os.path.isfile(candidate):
                return candidate
    return None


def _shim_command(shim: Path, env: Mapping[str, str]) -> list[str] | None:
    """The command an npm shim stands for, without cmd.exe; None when it is no shim this host understands."""
    target = _shim_target(shim)
    if target is None:
        return None
    if not target.on_node:
        return [str(target.path)]
    node = _node_beside(shim, env)
    return None if node is None else [str(node), str(target.path)]


def _shim_target(shim: Path) -> _ShimTarget | None:
    """What an npm shim runs, or None when the file is anything but exactly the shim npm writes for it."""
    try:
        text = shim.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip()
    except (OSError, UnicodeDecodeError):
        return None
    launch_line = text.rsplit("\n", 1)[-1]
    start = launch_line.find(_TARGET_MARK)
    end = launch_line.find('"', start + len(_TARGET_MARK)) if start >= 0 else -1
    if end < 0:
        return None
    relative = launch_line[start + len(_TARGET_MARK) : end]
    path = Path(os.path.normpath(os.path.join(shim.parent, *PureWindowsPath(relative).parts)))
    if not os.path.isfile(path):
        return None
    if text == _NODE_SHIM.replace(_TARGET, relative):
        return _ShimTarget(path, on_node=True)
    if text == _NATIVE_SHIM.replace(_TARGET, relative) and path.suffix.lower() == ".exe":
        return _ShimTarget(path, on_node=False)
    return None


def _node_beside(shim: Path, env: Mapping[str, str]) -> Path | None:
    """The node an npm shim runs: the one beside it, else the first ``node.exe`` on PATH (never a ``node.js``)."""
    local = shim.parent / "node.exe"
    return local if os.path.isfile(local) else _find("node", env, ".exe")
