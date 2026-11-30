"""Unified security validator for code execution.

All checks return a ``ValidationResult`` with structured error information.

Path security is a whitelist of zones (``_get_allowed_paths``) with ``FORBIDDEN_PATHS`` refused wherever they lie.
The permission engine judges the paths of the file tools; for a shell command it judges the threats it carries and
the protected instruction files it writes, not where the paths it names land. The path stage of ``validate_command``
is therefore the zone gate of the local executor's bash channel.

[INPUT]
- core.paths::get_context_root (POS: Foundation-layer path roots)
- core.security.path::is_within_boundary (POS: Path security domain, the single import surface for path protection rules)
- security.blacklist::DANGEROUS_MODULES, DANGEROUS_MODULES_REASONS (POS: Security blacklists for code execution)
- security.path_operands::path_operands, UNREAD_PATHS (POS: The paths of a bash command for the workspace whitelist and the read-only classifier)
- security.shell_command_analyzer::analyze_command, ThreatLevel (POS: Unified security analysis for shell commands)

[OUTPUT]
- ValidationResult: Validation result.
- validate_module / is_module_allowed: Python module import checks.
- validate_command / is_command_allowed: Bash command checks (threat analysis, path and host allow-lists).
- validate_path / is_path_allowed: File path access checks.

[POS]
Unified security validator for code execution.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from myrm_agent_harness.core.paths import get_context_root
from myrm_agent_harness.core.security.path import is_within_boundary
from myrm_agent_harness.toolkits.code_execution.security.blacklist import (
    DANGEROUS_MODULES,
    DANGEROUS_MODULES_REASONS,
)
from myrm_agent_harness.toolkits.code_execution.security.path_operands import UNREAD_PATHS, path_operands
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    ThreatLevel,
)
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    analyze_command as _analyze_shell_threats,
)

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


def _is_forbidden_path(path_str: str) -> bool:
    """Check if a path falls under any FORBIDDEN_PATHS entry."""
    normalized = os.path.realpath(os.path.expanduser(os.path.expandvars(path_str)))
    for fp in FORBIDDEN_PATHS:
        normalized_fp = os.path.realpath(os.path.expanduser(os.path.expandvars(fp)))
        if is_within_boundary(normalized, normalized_fp):
            return True
    return False


@dataclass
class ValidationResult:
    """Validation result."""

    is_safe: bool
    reason: str | None = None
    blocked_item: str | None = None


# ============================================================
# Module validation
# ============================================================


def validate_module(module_name: str) -> ValidationResult:
    """Validate whether a Python module import is safe.

    Args:
        module_name: Module name to validate.

    Returns:
        ValidationResult with validation outcome.
    """
    main_module = module_name.split(".")[0]

    if module_name in DANGEROUS_MODULES:
        return ValidationResult(
            is_safe=False,
            reason=DANGEROUS_MODULES_REASONS.get(module_name, "Security risk"),
            blocked_item=module_name,
        )

    if main_module in DANGEROUS_MODULES:
        return ValidationResult(
            is_safe=False,
            reason=DANGEROUS_MODULES_REASONS.get(main_module, "Security risk"),
            blocked_item=main_module,
        )

    return ValidationResult(is_safe=True)


def is_module_allowed(module_name: str) -> bool:
    """Check if a module import is allowed (convenience wrapper)."""
    return validate_module(module_name).is_safe


# ============================================================
# Command validation
# ============================================================

# The one device file the path guard lets through by name: writes to it are dropped and reads return EOF, so
# a redirect such as ``cmd > /dev/null 2>&1`` or ``cmd < /dev/null`` neither exposes nor changes anything.
_DISCARD_DEVICE = Path("/dev/null")

# Names under these roots can stand for an object of whichever process opens them: ``/dev/stderr`` is
# ``/proc/self/fd/2`` and ``/proc/self/cwd`` is a working directory. Resolving one follows the descriptors of the
# process that validates, not those of the command, so a test run that captures stderr into a file in /tmp would
# find ``/dev/stderr`` inside the /tmp zone.
_PROCESS_ROOTS = (Path("/dev"), Path("/proc"))


def _get_allowed_paths(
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


def _is_in_a_zone(resolved: Path, spelled: Path, zones: list[Path]) -> bool:
    """Whether the name ``spelled``, which resolves to ``resolved``, lies inside one of the ``zones``.

    An alias of the validating process's own descriptors is inside no zone wherever it points, for the same
    reason the discard device passes by name: the verdict is about the name the command uses.
    """
    return not _is_process_alias(resolved, spelled) and any(_is_inside(resolved, zone, spelled) for zone in zones)


_GLOB_CHARACTERS = re.compile(r"[*?]")


def _glob_free_directory(path_str: str) -> str:
    """Return what is certain about where *path_str* lands: the path up to the component that holds a glob.

    ``/etc/*`` lands in ``/etc`` and ``/*`` in the root directory, which is ``/`` and not the empty path of a
    relative ``*.py``; the component with the glob is not a directory yet, so it is dropped.
    """
    glob = _GLOB_CHARACTERS.search(path_str)
    directory = path_str if glob is None else path_str[: path_str.rfind("/", 0, glob.start()) + 1]
    return directory.rstrip("/") or ("/" if directory.startswith("/") else "")


def _is_path_allowed(path_str: str, allowed_paths: list[Path], base: Path | None = None) -> bool:
    """Check if a path is within allowed zones (whitelist + forbidden check).

    Rules:
    1. Forbidden paths (FORBIDDEN_PATHS) → always denied
    2. Relative path without .. → safe (within workspace)
    3. Absolute or .. path → must resolve inside an allowed directory. ``Path.resolve`` is non-strict,
       so paths that do not exist yet still resolve; comparing resolved forms (never a walked-up
       ancestor) is what keeps ``/evil/x`` out.
    4. A name under /dev or /proc that resolves out of it (``/dev/stderr``) is inside no zone.

    A glob is judged by the directory in front of it. A relative path with ``..`` is resolved from *base*, the
    directory the command starts in (the process's own directory when None).
    """
    if _is_forbidden_path(path_str):
        return False

    try:
        directory = _glob_free_directory(path_str)
        if not directory:
            return True

        path = Path(directory)

        if not path.is_absolute() and ".." not in directory:
            return True

        spelled = path if base is None else base / path
        return _is_in_a_zone(spelled.resolve(), spelled, allowed_paths)
    except Exception:
        return False


# Regex to extract URLs from commands (curl/wget etc.)
_URL_PATTERN = re.compile(
    r"""
    (?:https?|ftp)://       # protocol
    (?:[^\s\"'<>]+)          # rest of URL (no whitespace or quotes)
    """,
    re.VERBOSE,
)


def _extract_url_hosts(command: str) -> list[str]:
    """Extract target hostnames from URLs in a command.

    Handles IPv4/IPv6, user:pass@host, port numbers, and URL encoding
    via urllib.parse.

    Args:
        command: Command string.

    Returns:
        List of hostnames.
    """
    hosts: list[str] = []

    for match in _URL_PATTERN.finditer(command):
        url = match.group(0)
        try:
            parsed = urlparse(url)
            if parsed.netloc:
                netloc = parsed.netloc.split("@")[-1]

                if netloc.startswith("["):
                    # IPv6: [::1]:8000 -> ::1
                    host = netloc.split("]")[0][1:]
                else:
                    # IPv4/domain: example.com:8000 -> example.com
                    host = netloc.split(":")[0]

                if host:
                    hosts.append(host)
        except Exception:
            continue

    return hosts


def _mcp_virtual_path_blocked_reason(path: str) -> str | None:
    """Return a guided block reason when bash targets the MCP virtual /mcp/ namespace."""
    normalized = path.replace("\\", "/").strip()
    if normalized.startswith("/mcp") or normalized.startswith("mcp/"):
        return (
            f"Access denied: {path}. /mcp/ is a virtual skill-doc path, not a filesystem directory. "
            "Use skill_select_tool first, then file_read_tool on "
            "`/mcp/<skill_name>/<function_name>.md` — do not use bash ls/cat on /mcp/."
        )
    return None


def validate_command(
    command: str,
    workspace_path: Path | None = None,
    additional_paths: list[Path] | None = None,
    check_paths: bool = True,
    allowed_hosts: frozenset[str] | None = None,
) -> ValidationResult:
    """Validate a Bash command for security (session-isolated).

    Security layers:
    1. Shell Command Analyzer (injection vectors + dangerous patterns)
    2. Path whitelist — only session workspace and explicitly allowed paths
    3. Host whitelist — restrict curl/wget targets if configured

    Args:
        command: command string to validate
        workspace_path: session workspace directory
        additional_paths: extra allowed paths (e.g. skill directories)
        check_paths: whether to enforce path restrictions (default True)
        allowed_hosts: host whitelist (None=no check, empty=block all network)

    Returns:
        ValidationResult with structured error information
    """
    threats = _analyze_shell_threats(command)
    for threat in threats:
        if threat.level == ThreatLevel.BLOCK:
            return ValidationResult(
                is_safe=False,
                reason=f"{threat.detail} ({threat.evidence})",
                blocked_item=threat.evidence,
            )

    if check_paths:
        operands = path_operands(command)
        if not operands.complete:
            return ValidationResult(is_safe=False, reason=UNREAD_PATHS, blocked_item="path expansion limit")

        if operands.paths:
            allowed_paths = _get_allowed_paths(workspace_path, additional_paths)

            for path in operands.paths:
                mcp_reason = _mcp_virtual_path_blocked_reason(path)
                if mcp_reason is not None:
                    return ValidationResult(
                        is_safe=False,
                        reason=mcp_reason,
                        blocked_item=path,
                    )
                if not _is_path_allowed(path, allowed_paths, workspace_path):
                    return ValidationResult(
                        is_safe=False,
                        reason=f"Access denied: {path}. Only current session workspace is accessible.",
                        blocked_item=path,
                    )

    # Host whitelist check for network access
    if allowed_hosts is not None:
        url_hosts = _extract_url_hosts(" ".join(command.split()))

        if url_hosts:
            for host in url_hosts:
                if host not in allowed_hosts:
                    return ValidationResult(
                        is_safe=False,
                        reason=f"Network access to '{host}' is blocked. Allowed hosts: {', '.join(sorted(allowed_hosts))}",
                        blocked_item=host,
                    )

    return ValidationResult(is_safe=True)


def is_command_allowed(command: str) -> bool:
    """Check if a command is allowed (convenience wrapper)."""
    return validate_command(command).is_safe


# ============================================================
# Path validation
# ============================================================


def validate_path(
    path: str | Path,
    allowed_dirs: list[Path] | None = None,
    mode: str = "read",
) -> ValidationResult:
    """Validate file path access (whitelist + forbidden check).

    Security layers:
    1. FORBIDDEN_PATHS hard-block (defense-in-depth)
    2. Relative path without .. → safe
    3. Absolute/.. path → must be under allowed_dirs
    """
    path_str = str(path)
    path_obj = Path(path) if isinstance(path, str) else path

    if _is_forbidden_path(path_str):
        return ValidationResult(
            is_safe=False,
            reason=f"Access denied: {path}. Path is in a forbidden security zone.",
            blocked_item=path_str,
        )

    if allowed_dirs is None:
        allowed_dirs = _get_allowed_paths()

    if not path_obj.is_absolute() and ".." not in path_str:
        return ValidationResult(is_safe=True)

    try:
        if _is_in_a_zone(path_obj.resolve(), path_obj, allowed_dirs):
            return ValidationResult(is_safe=True)
    except (OSError, RuntimeError, ValueError) as e:
        return ValidationResult(
            is_safe=False,
            reason=f"Cannot resolve path {path}: {e}",
            blocked_item=path_str,
        )

    return ValidationResult(
        is_safe=False,
        reason=f"Access denied ({mode}): {path}. Only workspace directory is accessible.",
        blocked_item=path_str,
    )


def is_path_allowed(path: str | Path, mode: str = "read") -> bool:
    """Check if a path is allowed (convenience wrapper)."""
    return validate_path(path, mode=mode).is_safe


__all__ = [
    "ValidationResult",
    "is_command_allowed",
    "is_module_allowed",
    "is_path_allowed",
    "validate_command",
    "validate_module",
    "validate_path",
]
