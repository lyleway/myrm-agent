"""Built-in security checks — Layer 2 & 2.5 of the onion security architecture.

Path policy evaluation, URL scheme validation, and shell threat analysis.
All checks are functions without side effects; the only I/O is the read-only resolution of a path a call names.

[INPUT]
- approval_reason::ApprovalReasonCode, CodedReason (POS: tags each decision that waits for a human with a stable code)
- command_rules::COMMAND_BEARING_PERMISSIONS, command_text (POS: the permission types whose tool input carries command text, and the text the tool runs)
- path_security (POS: protected-file, sensitive-file, canonical-path containment, deny form, network-path and segment-limit predicates, and the file a typed path opens)
- types::PathPolicy, PermissionAction (POS: the path zones and the verdict vocabulary)
- observability.metrics.security_metrics::record_floor_hit (POS: counts a guard that decided on its own)
- toolkits.code_execution.code_detector::runs_as_python (POS: whether the bash tool runs a command as Python or as shell)
- toolkits.code_execution.security.shell_command_analyzer::PROTECTED_WRITE_CATEGORY, ThreatLevel, analyze_command, analyze_hidden_characters (POS: threat layers)
- toolkits.code_execution.security.protected_instruction_command::protected_instruction_mutation_target (POS: the shell-side reading of the protected instruction files)

[OUTPUT]
- check_path_policy: the verdict for one host path; an ASK reason is a CodedReason
- zone_real_path: the absolute path a configured zone (forbidden path, access root, workspace) is compared as
- check_navigate_scheme: the verdict for a navigation URL's scheme
- check_shell_threats: the verdict for a shell command; an escalation reason is a CodedReason
- check_command_protected_write: the ask for a shell command that writes a protected instruction file, the same ask
  ``check_path_policy`` gives the file tools

[POS]
Layers 2 and 2.5 of the permission engine's deterministic evaluation: per-call checks the engine composes with its
rule lookup.
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode, CodedReason
from myrm_agent_harness.agent.security.command_rules import COMMAND_BEARING_PERMISSIONS, command_text
from myrm_agent_harness.agent.security.path_security import (
    MAX_PATH_SEGMENTS,
    deny_form,
    exceeds_path_segment_limit,
    is_canonical_subpath,
    is_executable_git_metadata_file,
    is_network_or_nt_path,
    is_protected_instruction_file,
    is_sensitive_file,
    network_path_refusal,
    opened_path,
)
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction
from myrm_agent_harness.observability.metrics.security_metrics import record_floor_hit

# ---------------------------------------------------------------------------
# Path Policy — forbidden/access path zones for file operations (Layer 2.5)
# ---------------------------------------------------------------------------


def zone_real_path(raw: str) -> str:
    """A configured zone path with ``~`` and environment variables expanded, resolved to the absolute path it is compared as."""
    return os.path.realpath(os.path.expanduser(os.path.expandvars(raw)))


def check_path_policy(
    raw_path: str,
    policy: PathPolicy,
    workspace_root: str | None,
    *,
    require_write: bool = False,
) -> tuple[PermissionAction, str]:
    """Evaluate a file path against the PathPolicy.

    Returns (DENY, reason) if blocked by forbidden paths (read in the deny form: ``~/.SSH`` is a forbidden ``~/.ssh``
    where the volume ignores case), or if the typed text names more than
    ``MAX_PATH_SEGMENTS`` segments (a CPU guard, decided on the text before anything is resolved: resolving a path costs
    time in proportion to its segments), or if the path is spelled as a network share or NT
    namespace (decided on the text, before the path is normalised: opening such a path on Windows connects to the
    host it names), or if no file can be named by its text (a NUL byte or a lone surrogate: the tools cannot open it).
    Returns (ALLOW, "") if in a writable access root or workspace (when writing).
    Returns (ALLOW, "") for read-only roots when require_write is False.
    Returns (ASK, reason) for write attempts on read-only roots (triggers write escalation).
    Returns (ASK, reason) if outside allowed zones, requiring user approval; (DENY, reason) instead when the
    policy does not allow directory grants, since no approval could widen the zones.
    Returns (ASK, reason) for a write to a protected instruction file or to git hook/config metadata.
    Returns (ASK, reason) for a sensitive file (credentials, env files) in an allowed zone, whether the path names
    it or a link in the path leads to it.
    Every ASK reason is a ``CodedReason``, so the approval card can word it in the viewer's language.
    The path is read as the file tools open it (with a workspace known, ``/workspace/x`` is ``<workspace>/x``; a bare
    ``~`` is the user's home, nothing else is expanded); a relative path is resolved against workspace_root when
    available.
    """
    if exceeds_path_segment_limit(raw_path):
        record_floor_hit("path_segments_over_limit")
        return PermissionAction.DENY, f"Path names more than {MAX_PATH_SEGMENTS} segments, too deep to check"

    if is_network_or_nt_path(raw_path):
        return PermissionAction.DENY, network_path_refusal(raw_path)

    normalized = opened_path(raw_path, workspace_root)
    if normalized is None:
        # ``!r`` keeps the reason encodable: the text holds a NUL byte or a lone surrogate.
        return PermissionAction.DENY, f"Path cannot be resolved: {raw_path!r}"

    # A forbidden zone refuses, so both sides are read in the deny form: ``~/.SSH`` is ``~/.ssh`` on a volume that
    # ignores case. The zones that allow (access roots, workspace) compare exactly.
    refusal_form = deny_form(normalized)
    for fp in policy.forbidden_paths:
        if is_canonical_subpath(refusal_form, deny_form(zone_real_path(fp))):
            return PermissionAction.DENY, f"Path in forbidden zone: {raw_path}"

    matched_writable = False
    matched_readonly = False

    for root in policy.access_roots:
        root_norm = zone_real_path(root.path)
        if is_canonical_subpath(normalized, root_norm):
            if root.writable:
                matched_writable = True
            else:
                matched_readonly = True

    if workspace_root and is_canonical_subpath(normalized, zone_real_path(workspace_root)):
        matched_writable = True

    if not (matched_writable or matched_readonly) and not policy.allow_directory_grants:
        return PermissionAction.DENY, f"Path outside allowed zones, and folder access cannot be granted: {raw_path}"

    if require_write and (is_protected_instruction_file(raw_path) or is_protected_instruction_file(normalized)):
        return PermissionAction.ASK, _protected_write_reason(os.path.basename(raw_path))

    if require_write and (is_executable_git_metadata_file(raw_path) or is_executable_git_metadata_file(normalized)):
        return (
            PermissionAction.ASK,
            CodedReason(
                f"Git hook or config write requires human approval: {raw_path}",
                ApprovalReasonCode.GIT_METADATA_WRITE,
                raw_path,
            ),
        )

    sensitive_form = _sensitive_form(raw_path, normalized)

    if matched_writable:
        if sensitive_form is not None:
            return PermissionAction.ASK, _sensitive_file_reason(sensitive_form)
        return PermissionAction.ALLOW, ""

    if matched_readonly:
        if require_write:
            return (
                PermissionAction.ASK,
                CodedReason(
                    f"Path is read-only, write permission required: {raw_path}",
                    ApprovalReasonCode.PATH_READ_ONLY,
                    raw_path,
                ),
            )
        if sensitive_form is not None:
            return PermissionAction.ASK, _sensitive_file_reason(sensitive_form)
        return PermissionAction.ALLOW, ""

    return (
        PermissionAction.ASK,
        CodedReason(
            f"Path outside allowed zones: {raw_path}",
            ApprovalReasonCode.PATH_OUTSIDE_ZONES,
            raw_path,
        ),
    )


def _sensitive_form(raw_path: str, normalized: str) -> str | None:
    """The spelling the sensitive-file rules match: the path as written, or the file a link in it leads to.

    ``notes.txt -> .env`` is the credential file whatever it is called, so the resolved path is judged beside the
    typed one, as it already is for the protected instruction and git metadata files. A directory is no credential
    file however it is named (``conf -> .env.d/``, a workspace called ``.envs``), so the resolved form counts only
    when it names a file; the typed form is read as written. Only the disk says whether the resolved path is a
    directory: the tools drop a trailing separator and open the same file, so one in the text proves nothing.
    """
    if is_sensitive_file(raw_path):
        return raw_path
    if is_sensitive_file(normalized) and not os.path.isdir(normalized):
        return normalized
    return None


def _sensitive_file_reason(sensitive_form: str) -> CodedReason:
    name = os.path.basename(sensitive_form)
    return CodedReason(f"Sensitive file: {name}", ApprovalReasonCode.SENSITIVE_FILE, name)


def _protected_write_reason(name: str) -> CodedReason:
    """The ask for a write to a protected instruction file, worded once for every tool that can make one.

    The gates an allow-always entry must never lift (allowlist stage, pending annotation) recognise the decision by
    its code (``is_protected_instruction_write``), never by this text.
    """
    return CodedReason(
        f"Protected instruction file write requires human approval: {name}",
        ApprovalReasonCode.PROTECTED_INSTRUCTION_WRITE,
        name,
    )


# ---------------------------------------------------------------------------
# URL Scheme Check — browser_navigate scheme validation (Layer 2)
# ---------------------------------------------------------------------------

_BROWSER_NAVIGATE_PERMISSION = "browser_navigate"
_ALLOWED_NAVIGATE_SCHEMES: frozenset[str] = frozenset({"http", "https"})
_HAS_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+\-.]*://")


def _has_explicit_scheme(url: str) -> bool:
    """Return True if *url* has an explicit scheme (``http://``, ``file://``, etc.).

    Bare hostnames with ports (``localhost:3000``) are NOT considered to have
    a scheme. Opaque schemes (``javascript:...``, ``data:...``) are detected
    by checking that the part after ``:`` is not a pure port number.
    """
    if _HAS_SCHEME_RE.match(url):
        return True
    colon = url.find(":")
    if colon <= 0:
        return False
    after_colon = url[colon + 1 :].split("/", 1)[0]
    return not after_colon.isdigit()


def check_navigate_scheme(permission: str, tool_input: dict[str, object]) -> tuple[PermissionAction | None, str]:
    """Validate URL scheme for browser_navigate (Layer 2 Built-in Blacklist).

    Only ``http://`` and ``https://`` are allowed. All other schemes
    (``file://``, ``javascript:``, ``data:``, etc.) are unconditionally
    denied. This check cannot be overridden by user configuration.

    Returns (DENY, reason) if blocked, or (None, "") if clean.
    """
    if permission != _BROWSER_NAVIGATE_PERMISSION:
        return None, ""
    url = str(tool_input.get("url", "")).strip()
    if not url:
        return None, ""
    if not _has_explicit_scheme(url):
        return None, ""
    scheme = urlparse(url).scheme.lower()
    if not scheme:
        return None, ""
    if scheme not in _ALLOWED_NAVIGATE_SCHEMES:
        return (
            PermissionAction.DENY,
            f"Blocked URL scheme: {scheme}:// (only http/https allowed)",
        )
    return None, ""


# ---------------------------------------------------------------------------
# Shell Command Analyzer — injection vector detection (Layer 2)
# ---------------------------------------------------------------------------

_SHELL_EXEC_PERMISSION = "shell_exec"
# Categories whose evidence is unambiguous: bytes and quoting a command line never legitimately carries, and
# a form that exists only to hide what runs. They are BLOCK-level and hold for every command-bearing permission
# (for Python source only the bytes apply, see ``check_shell_threats``), which closes the gap where the primary
# shell tool ran with no analyzer at all. The remaining categories stay scoped to ``shell_exec`` because their
# patterns also match ordinary agent work (``python -c``, ``node -e``, ``sudo``, ``;`` chaining, shell loops),
# which the approval layer must not refuse outright.
_UNCONDITIONAL_BLOCK_CATEGORIES = frozenset({"binary_injection", "obfuscation"})


def _is_python_source(permission: str, command: str, tool_input: dict[str, object]) -> bool:
    """Whether the bash tool runs *command* as Python source in its wrapper, which no shell reads.

    There ``$'`` and ``$"`` are a regex end anchor beside a string quote (``re.match(r'^v\\d+$', s)``), not shell
    quoting, and the wrapper's audit hook refuses the subprocess calls through which the text could reach a shell, so
    only the language-independent hidden-character layer applies. A background spawn is always a shell.
    """
    from myrm_agent_harness.toolkits.code_execution.code_detector import runs_as_python

    return permission != _SHELL_EXEC_PERMISSION and runs_as_python(
        command, run_in_background=bool(tool_input.get("run_in_background"))
    )


def check_shell_threats(permission: str, tool_input: dict[str, object]) -> tuple[PermissionAction | None, str]:
    """Analyze shell commands via shell_command_analyzer (Layer 2).

    Returns (action, reason) if a threat is detected, or (None, "") if clean.
    BLOCK threats → DENY. ESCALATE threats → ASK; a write to a protected instruction file outranks the other
    escalations of the same line, because its ask is the one the gates an allow-always entry must not lift recognise.

    ``shell_exec`` sees every category. A command-bearing permission that is not ``shell_exec``
    (``code_interpreter``, the bash tool) sees only the unconditional block categories, so an ordinary
    ``python -c`` or ``node -e`` keeps reaching the ruleset and the read-only classifier. Python source the bash
    tool runs in its wrapper is judged for hidden characters only. The execution layer does not go through this
    filter: the foreground and background paths judge every BLOCK category themselves.
    """
    if permission not in COMMAND_BEARING_PERMISSIONS:
        return None, ""

    from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import (
        PROTECTED_WRITE_CATEGORY,
        ThreatLevel,
        analyze_command,
        analyze_hidden_characters,
    )

    command = command_text(permission, tool_input)
    if not command:
        return None, ""

    if _is_python_source(permission, command, tool_input):
        threats = analyze_hidden_characters(command)
    else:
        threats = tuple(
            threat
            for threat in analyze_command(command)
            if permission == _SHELL_EXEC_PERMISSION or threat.category in _UNCONDITIONAL_BLOCK_CATEGORIES
        )
    if not threats:
        return None, ""

    first = threats[0]
    reason = f"Shell threat [{first.category}]: {first.detail}"
    if first.level == ThreatLevel.BLOCK:
        return PermissionAction.DENY, reason
    protected = next((threat for threat in threats if threat.category == PROTECTED_WRITE_CATEGORY), None)
    if protected is not None:
        return PermissionAction.ASK, _protected_write_reason(protected.evidence)
    return PermissionAction.ASK, CodedReason(reason, ApprovalReasonCode.SHELL_THREAT, first.detail)


def check_command_protected_write(
    permission: str, tool_input: dict[str, object]
) -> tuple[PermissionAction, str] | None:
    """The ask for a shell command that writes a protected instruction file, or ``None`` when it writes none.

    The file tools ask for such a write through ``check_path_policy``; this is the same ask for the commands that
    reach the files through a shell. Python source the bash tool runs is not shell syntax and is not read here.
    """
    if permission not in COMMAND_BEARING_PERMISSIONS:
        return None

    from myrm_agent_harness.toolkits.code_execution.security.protected_instruction_command import (
        protected_instruction_mutation_target,
    )

    command = command_text(permission, tool_input)
    if not command or _is_python_source(permission, command, tool_input):
        return None
    name = protected_instruction_mutation_target(command)
    return None if name is None else (PermissionAction.ASK, _protected_write_reason(name))
