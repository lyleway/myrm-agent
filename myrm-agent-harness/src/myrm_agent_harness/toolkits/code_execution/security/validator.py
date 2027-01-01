"""Unified security validator for code execution.

All checks return a ``ValidationResult`` with structured error information.

Path security is a whitelist of zones (``path_zones.get_allowed_paths``) with ``FORBIDDEN_PATHS`` refused wherever they
lie. The permission engine judges the paths of the file tools; for a shell command it judges the threats it carries and
the protected instruction files it writes, not where the paths it names land. The path stage of ``validate_command``
is therefore the zone gate of the local executor's bash channel.

[INPUT]
- security.blacklist::DANGEROUS_MODULES, DANGEROUS_MODULES_REASONS (POS: Security blacklists for code execution)
- security.home_directory_delete::HOME_DIRECTORY_DELETE, find_home_directory_delete (POS: Deletion of the home directory, judged on where each operand lands)
- security.path_operands::path_operands, UNREAD_PATHS (POS: The paths of a bash command for the workspace whitelist and the read-only classifier)
- security.path_zones::get_allowed_paths, is_forbidden_path, is_in_a_zone, placed_names (POS: The zones a command or a file path may land in)
- security.shell_command_analyzer::analyze_command, ThreatLevel (POS: Unified security analysis for shell commands)
- security.shell_command_readings::command_readings (POS: The texts the shell command rule tables are matched against, bounded)

[OUTPUT]
- ValidationResult: Validation result.
- validate_module / is_module_allowed: Python module import checks.
- validate_command / is_command_allowed: Bash command checks (threat analysis, path and host allow-lists).
- validate_path / is_path_allowed: File path access checks.

[POS]
Unified security validator for code execution.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from myrm_agent_harness.toolkits.code_execution.security.blacklist import (
    DANGEROUS_MODULES,
    DANGEROUS_MODULES_REASONS,
)
from myrm_agent_harness.toolkits.code_execution.security.home_directory_delete import (
    HOME_DIRECTORY_DELETE,
    find_home_directory_delete,
)
from myrm_agent_harness.toolkits.code_execution.security.path_operands import UNREAD_PATHS, path_operands
from myrm_agent_harness.toolkits.code_execution.security.path_zones import (
    get_allowed_paths,
    is_forbidden_path,
    is_in_a_zone,
    placed_names,
)
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    ThreatLevel,
)
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
    analyze_command as _analyze_shell_threats,
)
from myrm_agent_harness.toolkits.code_execution.security.shell_command_readings import command_readings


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


def _lands_in_zone(name: Path, allowed_paths: list[Path]) -> bool:
    """Whether the placed name *name* is refused nowhere: it is no forbidden path and resolves inside a zone."""
    return not is_forbidden_path(str(name)) and is_in_a_zone(name.resolve(), name, allowed_paths)


def _is_path_allowed(path_str: str, allowed_paths: list[Path], base: Path | None = None) -> bool:
    """Check if every location a path word names lies within the allowed zones.

    Rules:
    1. Forbidden paths (FORBIDDEN_PATHS) are always denied, also when reached through a symlink
    2. A word is placed under *base*, the directory the command starts in; the executor always passes it. Without a
       base the caller names no start directory, and every word of a command is a candidate: a relative word without
       ``..`` is then not placed, since judging a bare word such as ``hello`` against the process directory would
       refuse it
    3. Each placed name must resolve, through symlinks, inside an allowed directory. A relative name is judged the
       same way as an absolute one, because the shell opens it through the same links
    4. A glob is judged by the directory in front of it and by every name it matches (see ``placed_names``)

    ``Path.resolve`` is non-strict, so paths that do not exist yet still resolve; comparing resolved forms (never a
    walked-up ancestor) is what keeps ``/evil/x`` out.
    """
    if is_forbidden_path(path_str):
        return False

    try:
        if base is None and not path_str.startswith("/") and ".." not in path_str:
            return True

        return all(_lands_in_zone(name, allowed_paths) for name in placed_names(path_str, base))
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
    """Return a guided block reason when bash targets the MCP virtual /mcp/ namespace.

    The namespace is absolute. A relative ``mcp/`` names a directory of the workspace, which is judged as any other.
    """
    normalized = path.replace("\\", "/").strip()
    if normalized.startswith("/mcp"):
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
            allowed_paths = get_allowed_paths(workspace_path, additional_paths)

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

        # The text layer reads the words as written; in the workspace they are placed and resolved, so a symlink
        # into the home directory is found too.
        if workspace_path is not None:
            home_line = find_home_directory_delete(command_readings(command).lines, workspace_path)
            if home_line is not None:
                return ValidationResult(
                    is_safe=False, reason=f"{HOME_DIRECTORY_DELETE} ({home_line})", blocked_item=home_line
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
    2. The name must resolve, through symlinks, inside allowed_dirs. A relative name is opened from the process's
       working directory, so it is resolved from there, as the OS resolves it.
    """
    path_str = str(path)
    path_obj = Path(path) if isinstance(path, str) else path

    if is_forbidden_path(path_str):
        return ValidationResult(
            is_safe=False,
            reason=f"Access denied: {path}. Path is in a forbidden security zone.",
            blocked_item=path_str,
        )

    if allowed_dirs is None:
        allowed_dirs = get_allowed_paths()

    try:
        if is_in_a_zone(path_obj.resolve(), path_obj, allowed_dirs):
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
