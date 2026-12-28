"""The zones a command or a file path may land in, and the test that says whether a name lies in one.

A name is allowed when it resolves inside a zone: the session workspace, a granted directory, ``/workspace``,
``/tmp``, the context root, or the discard device by name. ``FORBIDDEN_PATHS`` are refused wherever they lie. The
verdict is about the name the command uses, not about how the validating process was started.

[INPUT]
- core.paths::get_context_root (POS: Foundation-layer path roots)
- core.security.path::is_within_boundary (POS: Path security domain, the single import surface for path protection rules)

[OUTPUT]
- FORBIDDEN_PATHS: Paths refused wherever they lie.
- is_forbidden_path: Whether a path falls under FORBIDDEN_PATHS.
- get_allowed_paths: The zones a session may touch.
- is_in_a_zone: Whether a name, with the place it resolves to, lies inside one of the zones.
- placed_names: The names a word stands for where the shell opens it, with its glob expanded.

[POS]
Path zones shared by the command and file-path validators of code execution.
"""

import glob
import os
import re
from pathlib import Path
from typing import Final

from myrm_agent_harness.core.paths import get_context_root
from myrm_agent_harness.core.security.path import is_within_boundary

FORBIDDEN_PATHS: frozenset[str] = frozenset(
    {
        "~/.ssh",
        "~/.gnupg",
        "~/.gpg",
        "~/.aws",
        "~/.config/gcloud",
        "~/.azure",
        "/etc/shadow",
        "/etc/passwd",
        "/proc",
        "/sys",
    }
)

# The one device file the path guard lets through by name: writes to it are dropped and reads return EOF, so
# a redirect such as ``cmd > /dev/null 2>&1`` or ``cmd < /dev/null`` neither exposes nor changes anything.
_DISCARD_DEVICE = Path("/dev/null")

# Names under these roots can stand for an object of whichever process opens them: ``/dev/stderr`` is
# ``/proc/self/fd/2`` and ``/proc/self/cwd`` is a working directory. Resolving one follows the descriptors of the
# process that validates, not those of the command, so a test run that captures stderr into a file in /tmp would
# find ``/dev/stderr`` inside the /tmp zone.
_PROCESS_ROOTS = (Path("/dev"), Path("/proc"))


def is_forbidden_path(path_str: str) -> bool:
    """Check if a path falls under any FORBIDDEN_PATHS entry."""
    normalized = os.path.realpath(os.path.expanduser(os.path.expandvars(path_str)))
    for fp in FORBIDDEN_PATHS:
        normalized_fp = os.path.realpath(os.path.expanduser(os.path.expandvars(fp)))
        if is_within_boundary(normalized, normalized_fp):
            return True
    return False


def get_allowed_paths(
    workspace_path: Path | None = None,
    additional_paths: list[Path] | None = None,
) -> list[Path]:
    """Build the list of allowed paths (strict session isolation).

    Allows access to:
    1. Current session workspace directory
    2. Explicitly allowed additional paths (e.g. skill directories)
    3. /workspace (container-isolated)
    4. /tmp (temporary files)
    5. The context root in effect, so an agent reading its own offloaded context is not blocked
    6. /dev/null, the sink and empty source of shell redirections (no other device file)

    Args:
        workspace_path: Current session workspace directory.
        additional_paths: Extra allowed paths.

    Returns:
        List of allowed paths.
    """
    allowed: list[Path] = []

    if workspace_path:
        allowed.append(workspace_path.resolve())

    if additional_paths:
        for path in additional_paths:
            allowed.append(path.resolve())

    allowed.append(Path("/workspace"))
    allowed.append(Path("/tmp"))
    allowed.append(Path(get_context_root()))
    allowed.append(_DISCARD_DEVICE)

    return allowed


def _is_process_alias(resolved: Path, spelled: Path) -> bool:
    """Whether ``spelled`` is a name under /dev or /proc that ``resolved`` has left, such as ``/dev/stderr``."""
    named = Path(os.path.abspath(spelled))
    return any(named.is_relative_to(root) and not resolved.is_relative_to(root) for root in _PROCESS_ROOTS)


def _is_inside(resolved: Path, allowed: Path, spelled: Path) -> bool:
    """Whether ``resolved``, where ``spelled`` leads, lies inside the ``allowed`` root.

    The discard device is allowed by name: ``/dev/stdin`` resolves to it whenever the process's stdin is
    /dev/null, and letting that alias through would make the verdict depend on how the process was started
    instead of on the path the command names.
    """
    if allowed == _DISCARD_DEVICE and spelled.name != _DISCARD_DEVICE.name:
        return False
    try:
        resolved.relative_to(allowed.resolve())
    except ValueError:
        return False
    return True


def is_in_a_zone(resolved: Path, spelled: Path, zones: list[Path]) -> bool:
    """Whether the name ``spelled``, which resolves to ``resolved``, lies inside one of the ``zones``.

    An alias of the validating process's own descriptors is inside no zone wherever it points, for the same
    reason the discard device passes by name: the verdict is about the name the command uses.
    """
    return not _is_process_alias(resolved, spelled) and any(_is_inside(resolved, zone, spelled) for zone in zones)


_GLOB_CHARACTERS: Final = re.compile(r"[*?[]")


def _glob_free_directory(word: str) -> str:
    """The part of *word* in front of its first glob component, without a trailing slash.

    ``/etc/*`` lies in ``/etc`` and ``/*`` in the root directory, which is ``/`` and not the empty path of a relative
    ``*.py``. The component that holds the glob is not a directory yet, so it is dropped.
    """
    glob_match = _GLOB_CHARACTERS.search(word)
    directory = word if glob_match is None else word[: word.rfind("/", 0, glob_match.start()) + 1]
    return directory.rstrip("/") or ("/" if directory.startswith("/") else "")


def placed_names(word: str, base: Path | None) -> tuple[Path, ...]:
    """The names *word* stands for where the shell opens it from *base*, the directory the command starts in.

    A word without a glob stands for its own name. A glob stands for the directory in front of it, which is the
    directory it ranges over, and for every name it matches: a match may be a symlink that leads out of the zones,
    which the directory alone cannot show. Without a base the word is placed as this process sees it.
    """
    spelled = Path(word) if base is None else base / word
    if not _GLOB_CHARACTERS.search(word):
        return (spelled,)
    directory = _glob_free_directory(word) or "."
    anchor = Path(directory) if base is None else base / directory
    return (anchor, *(Path(match) for match in glob.glob(str(spelled), include_hidden=True)))
