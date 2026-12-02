"""Security config parsing — deserialise JSON config into SecurityConfig.

Converts raw JSON/dict configuration into typed SecurityConfig, PermissionRuleset,
CapabilitySet, and PathPolicy objects.

[INPUT]
  PermissionRuleset, SecurityConfig, DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS, DEFAULT_CAPABILITIES, DEFAULT_RULESET
  restrictions::DENY_EVERYTHING, restriction_layer (POS: the layers a config's restrictions are made of, and what an unreadable one becomes)
  core.security.tool_registry::PERSISTENT_STATE_MUTATOR_TOOLS (POS: the tools whose writes outlive the session)

[OUTPUT]
- from_config(): deserialise permission rules from config dict
- normalize_delegate_permissions(): fan-out legacy delegate_agent permission key
- expand_capability_surface_permissions(): a capability-surface key expanded into the permissions it governs, except
  those the config names explicitly
- parse_security_config(): full SecurityConfig from JSON, its explicit rules laid over a base ruleset and its
  ``restrictions`` read as layers (a layer that cannot be read denies every call)
- with_restriction(): a config dict with one more restriction layer appended
- remote_exposed_permissions() / read_only_permissions(): the permission keys of the two restrictive request overlays

[POS]
Called at application startup and on config updates. Pure functions.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TypeGuard

from myrm_agent_harness.agent.security.engine import merge
from myrm_agent_harness.agent.security.restrictions import DENY_EVERYTHING, restriction_layer
from myrm_agent_harness.agent.security.types import (
    DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS,
    DEFAULT_CAPABILITIES,
    DEFAULT_RULESET,
    Capability,
    CapabilitySet,
    InjectionPolicy,
    PathPolicy,
    PermissionAction,
    PermissionRule,
    PermissionRuleset,
    SecurityConfig,
    _default_dangerous_paths,
)
from myrm_agent_harness.core.security.tool_registry import PERSISTENT_STATE_MUTATOR_TOOLS
from myrm_agent_harness.utils.coercion import parse_float, parse_int

logger = logging.getLogger(__name__)

_LEGACY_DELEGATE_PERMISSION = "delegate_agent"
_SPAWN_SUBAGENT_PERMISSION = "spawn_subagent"
_INVOKE_EXTERNAL_AGENT_PERMISSION = "invoke_external_agent"


def normalize_delegate_permissions(
    raw: dict[str, str | dict[str, str]],
) -> dict[str, str | dict[str, str]]:
    """Fan-out legacy ``delegate_agent`` into spawn vs external CLI permission keys."""
    if _LEGACY_DELEGATE_PERMISSION not in raw:
        return raw
    normalized = dict(raw)
    legacy = normalized.pop(_LEGACY_DELEGATE_PERMISSION)
    if _SPAWN_SUBAGENT_PERMISSION not in normalized:
        normalized[_SPAWN_SUBAGENT_PERMISSION] = legacy
    if _INVOKE_EXTERNAL_AGENT_PERMISSION not in normalized:
        normalized[_INVOKE_EXTERNAL_AGENT_PERMISSION] = legacy
    return normalized


def expand_capability_surface_permissions(
    raw: dict[str, str | dict[str, str]],
) -> dict[str, str | dict[str, str]]:
    """Expand high-level capability surfaces into underlying fine-grained permission rules."""
    from myrm_agent_harness.core.security.types import (
        CAPABILITY_SURFACE_PERMISSIONS,
    )

    expanded = dict(raw)
    for surface_enum, governed_perms in CAPABILITY_SURFACE_PERMISSIONS.items():
        surface_key = surface_enum.value
        if surface_key in raw:
            action = raw[surface_key]
            for target_perm in governed_perms:
                if target_perm not in expanded:
                    expanded[target_perm] = action
    return expanded


def from_config(raw: dict[str, str | dict[str, str]]) -> PermissionRuleset:
    """Deserialise a config dict into a PermissionRuleset.

    Accepts two formats::

        # Simple: permission → action
        {"shell_exec": "ask", "file_write": "deny"}

        # Nested: permission → {pattern: action}
        {"file_read": {"*": "allow", "*.env": "ask"}}

    Returns a PermissionRuleset (tuple of PermissionRule).
    """
    rules: list[PermissionRule] = []
    for key, value in raw.items():
        if isinstance(value, str):
            rules.append(PermissionRule(permission=key, pattern="*", action=PermissionAction(value)))
        elif isinstance(value, dict):
            for pattern, action in value.items():
                rules.append(PermissionRule(permission=key, pattern=pattern, action=PermissionAction(str(action))))
    return tuple(rules)


def _permissions_ruleset(permissions: dict[str, str | dict[str, str]]) -> PermissionRuleset:
    """The rules of a permission map: legacy delegate keys fanned out, capability surfaces expanded."""
    return from_config(expand_capability_surface_permissions(normalize_delegate_permissions(permissions)))


def _is_permission_map(raw: object) -> TypeGuard[dict[str, str | dict[str, str]]]:
    """Whether *raw* maps each permission to an action or to ``{pattern: action}``, every key being text.

    A pattern that is no text would parse and then raise in the matcher on every call it is compared with.
    """
    return isinstance(raw, dict) and all(
        isinstance(permission, str)
        and (isinstance(rule, str) or (isinstance(rule, dict) and all(isinstance(pattern, str) for pattern in rule)))
        for permission, rule in raw.items()
    )


def _parse_restriction_layer(raw: object) -> PermissionRuleset:
    """One restriction layer from its permission map; a layer that cannot be read denies every call.

    Leaving an unreadable layer out would lift a restriction nobody chose to lift.
    """
    if _is_permission_map(raw):
        try:
            return restriction_layer(_permissions_ruleset(raw))
        except ValueError:  # an action that is no PermissionAction
            pass
    logger.warning("Unreadable security restriction layer, denying every call instead: %.200r", raw)
    return DENY_EVERYTHING


def _parse_restrictions(raw: object) -> tuple[PermissionRuleset, ...]:
    """The restriction layers of a config: a list of permission maps, none when the key is absent."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        logger.warning("Security config 'restrictions' is not a list of permission maps, denying every call instead")
        return (DENY_EVERYTHING,)
    return tuple(_parse_restriction_layer(layer) for layer in raw)


def with_restriction(raw: dict[str, object] | None, permissions: Mapping[str, str]) -> dict[str, object]:
    """A copy of the config dict *raw* with *permissions* appended as one more restriction layer.

    Layers only tighten, so the layers already in *raw* stay in front and stand. A ``restrictions`` value that
    is not a list is kept as a layer that denies every call, not dropped.
    """
    existing = (raw or {}).get("restrictions")
    layers: list[object] = (
        list(existing) if isinstance(existing, list) else ([] if existing is None else [{"*": "deny"}])
    )
    return {**(raw or {}), "restrictions": [*layers, dict(permissions)]}


def _parse_capabilities(raw: list[dict[str, str] | str]) -> CapabilitySet:
    """Parse a list of capability grants into a CapabilitySet.

    Accepts two formats per entry::

        "shell_exec"                         → Capability("shell_exec", "*")
        {"permission": "file_read", "pattern": "*.py"} → Capability("file_read", "*.py")
    """
    caps: set[Capability] = set()
    for entry in raw:
        if isinstance(entry, str):
            caps.add(Capability(entry, "*"))
        elif isinstance(entry, dict):
            caps.add(Capability(permission=str(entry.get("permission", "*")), pattern=str(entry.get("pattern", "*"))))
    return frozenset(caps)


def _parse_path_policy(raw: dict[str, object]) -> PathPolicy:
    """Parse a pathPolicy config dict into a PathPolicy.

    Expected format::

        {
            "forbiddenPaths": ["~/.ssh", "/etc/shadow"],
            "allowedRoots": ["~/.claude", "~/projects"],
            "workspaceLabel": "My Projects",
            "allowDirectoryGrants": false
        }

    Missing fields use defaults; ``allowDirectoryGrants`` is true unless it is explicitly false.
    """
    forbidden = _default_dangerous_paths()
    forbidden_raw = raw.get("forbiddenPaths")
    if isinstance(forbidden_raw, list):
        forbidden = frozenset(str(p) for p in forbidden_raw) | _default_dangerous_paths()

    from myrm_agent_harness.core.security.types import access_roots_from_paths

    allowed: tuple[str, ...] = ()
    allowed_raw = raw.get("allowedRoots")
    if isinstance(allowed_raw, list):
        allowed = tuple(str(p) for p in allowed_raw)

    workspace_label_raw = raw.get("workspaceLabel")
    workspace_label = str(workspace_label_raw) if workspace_label_raw else None

    return PathPolicy(
        forbidden_paths=forbidden,
        access_roots=access_roots_from_paths(allowed),
        workspace_label=workspace_label,
        allow_directory_grants=raw.get("allowDirectoryGrants") is not False,
    )


def _yolo_timer(raw: dict[str, object], snake_key: str, camel_key: str) -> object | None:
    """A YOLO timer value from the config.

    The snake_case key is what server-side grants write, so it wins whenever it is present, ``None`` included:
    that is a grant without a time limit and must not inherit a timer the user once set in the web UI, whose
    camelCase key is only the fallback.
    """
    return raw[snake_key] if snake_key in raw else raw.get(camel_key)


def parse_security_config(
    raw: dict[str, object] | None,
    *,
    base_ruleset: PermissionRuleset = DEFAULT_RULESET,
) -> SecurityConfig | None:
    """Parse a JSON config dict into a SecurityConfig.

    Expected format::

        {
            "capabilities": [
                "shell_exec",
                {"permission": "file_read", "pattern": "*.py"}
            ],
            "permissions": {"shell_exec": "ask", "file_read": {"*.env": "ask"}},
            "restrictions": [{"file_write": "ask"}],
            "approvalTimeoutSeconds": 120,
            "approvalTimeoutBehavior": "deny",
            "pathPolicy": {
                "forbiddenPaths": ["~/.ssh"],
                "allowedRoots": ["~/.claude"]
            }
        }

    *base_ruleset* is the rule layer every explicit ``permissions`` rule is laid over (last match wins), so
    an explicit rule always outranks it. Each ``restrictions`` entry is a permission map of its own, a layer
    the engine judges apart from the ruleset (see ``restrictions.py``), so it can only tighten it.

    Returns None if *raw* is None or empty — meaning "no config, use defaults".
    """
    if not raw:
        return None

    timeout_raw = raw.get("approvalTimeoutSeconds", 120)
    timeout = parse_int(timeout_raw, 120, min_val=1, max_val=3600)

    timeout_behavior_raw = raw.get("approvalTimeoutBehavior", "deny")
    timeout_behavior = str(timeout_behavior_raw) if timeout_behavior_raw in ("deny", "allow") else "deny"

    capabilities: CapabilitySet = DEFAULT_CAPABILITIES
    capabilities_raw = raw.get("capabilities")
    if isinstance(capabilities_raw, list):
        capabilities = _parse_capabilities(capabilities_raw)

    ruleset: PermissionRuleset = base_ruleset
    permissions_raw = raw.get("permissions")
    matrix_raw = raw.get("capabilityMatrix", raw.get("capability_matrix"))

    typed_permissions: dict[str, str | dict[str, str]] = {}
    if isinstance(matrix_raw, dict):
        for key, value in matrix_raw.items():
            if isinstance(key, str) and isinstance(value, (str, dict)):
                typed_permissions[key] = value
    if isinstance(permissions_raw, dict):
        for key, value in permissions_raw.items():
            if isinstance(key, str) and isinstance(value, (str, dict)):
                typed_permissions[key] = value

    if typed_permissions:
        ruleset = merge(base_ruleset, _permissions_ruleset(typed_permissions))

    restrictions = _parse_restrictions(raw.get("restrictions"))

    path_policy = PathPolicy()
    path_policy_raw = raw.get("pathPolicy")
    if isinstance(path_policy_raw, dict):
        path_policy = _parse_path_policy(path_policy_raw)

    network_allowlist: tuple[str, ...] = ()
    allowlist_raw = raw.get("networkAllowlist")
    if isinstance(allowlist_raw, list):
        network_allowlist = tuple(s.strip().lower() for s in allowlist_raw if isinstance(s, str) and s.strip())

    network_blocklist: tuple[str, ...] = ()
    blocklist_raw = raw.get("networkBlocklist")
    if isinstance(blocklist_raw, list):
        network_blocklist = tuple(s.strip().lower() for s in blocklist_raw if isinstance(s, str) and s.strip())

    command_denylist: tuple[str, ...] = ()
    cmd_deny_raw = raw.get("commandDenylist")
    if isinstance(cmd_deny_raw, list):
        command_denylist = tuple(s.strip() for s in cmd_deny_raw if isinstance(s, str) and s.strip())

    domain_hitl_enabled = bool(raw.get("domainHitlEnabled", True))

    if "autoModeEnabled" in raw:
        auto_review_enabled = bool(raw["autoModeEnabled"])
    elif "autoReviewEnabled" in raw:
        auto_review_enabled = bool(raw["autoReviewEnabled"])
    else:
        auto_review_enabled = True
    auto_review_model_raw = raw.get("autoReviewModel")
    auto_review_model = str(auto_review_model_raw) if auto_review_model_raw else None
    auto_review_timeout = parse_float(
        raw.get("autoReviewTimeoutSeconds"), DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS, min_val=0.1, max_val=60.0
    )

    transcript_window_raw = raw.get("transcriptWindowSize", 20)
    transcript_window_size = parse_int(transcript_window_raw, 20, min_val=1, max_val=200)

    plan_confirm_enabled = bool(raw.get("planConfirmEnabled") or raw.get("plan_confirm_enabled", False))

    injection_policy_raw = raw.get("injectionPolicy") or raw.get("injection_policy", "log_only")
    injection_policy: InjectionPolicy = "fail_closed" if injection_policy_raw == "fail_closed" else "log_only"

    yolo_mode_enabled = bool(raw.get("yoloModeEnabled") or raw.get("yolo_mode_enabled", False))
    yolo_mode_enabled_at_raw = _yolo_timer(raw, "yolo_mode_enabled_at", "yoloModeEnabledAt")
    yolo_mode_enabled_at = parse_float(yolo_mode_enabled_at_raw, 0.0) if yolo_mode_enabled_at_raw is not None else None
    yolo_mode_timeout_raw = _yolo_timer(raw, "yolo_mode_timeout", "yoloModeTimeout")
    yolo_mode_timeout = parse_int(yolo_mode_timeout_raw, 0, min_val=1) if yolo_mode_timeout_raw is not None else None

    classify_all_shell = bool(
        raw.get("classifyAllShellInAutoMode") or raw.get("classify_all_shell_in_auto_mode", False)
    )

    return SecurityConfig(
        capabilities=capabilities,
        ruleset=ruleset,
        restrictions=restrictions,
        approval_timeout_seconds=timeout,
        approval_timeout_behavior=timeout_behavior,
        path_policy=path_policy,
        network_allowlist=network_allowlist,
        network_blocklist=network_blocklist,
        command_denylist=command_denylist,
        domain_hitl_enabled=domain_hitl_enabled,
        injection_policy=injection_policy,
        auto_mode_enabled=auto_review_enabled,
        auto_review_model=auto_review_model,
        auto_review_timeout_seconds=auto_review_timeout,
        transcript_window_size=transcript_window_size,
        plan_confirm_enabled=plan_confirm_enabled,
        yolo_mode_enabled=yolo_mode_enabled,
        yolo_mode_enabled_at=yolo_mode_enabled_at,
        yolo_mode_timeout=yolo_mode_timeout,
        classify_all_shell_in_auto_mode=classify_all_shell,
    )


def _ruleset_to_permissions(ruleset: PermissionRuleset) -> dict[str, str]:
    permissions: dict[str, str] = {}
    for rule in ruleset:
        if rule.pattern == "*":
            permissions[rule.permission] = rule.action.value
    return permissions


def remote_exposed_permissions() -> dict[str, str]:
    """Deny-only permission keys for remote-exposed HTTP admission."""
    return _ruleset_to_permissions(SecurityConfig.remote_exposed().ruleset)


# State-changing permission types that ``SecurityConfig.readonly()`` leaves to its wildcard allow. A read-only
# session denies them too: the wildcard would otherwise open them without the approval the default rules ask for.
_READ_ONLY_EXTRA_DENIALS = ("knowledge_write", "desktop_control")


def read_only_permissions() -> dict[str, str]:
    """Permission keys of a read-only chat session.

    The ``readonly()`` profile, the extra denials, and every tool whose writes outlive the session
    (``PERSISTENT_STATE_MUTATOR_TOOLS``): those tools are their own permission types, so no profile rule names them.
    The profile's wildcard allow is left out: a restriction layer starts from allow-all on its own, and a wildcard
    saved among a config's permissions would reopen what the default rules ask about.
    """
    permissions = _ruleset_to_permissions(SecurityConfig.readonly().ruleset)
    permissions.pop("*", None)
    deny = PermissionAction.DENY.value
    permissions.update(dict.fromkeys((*_READ_ONLY_EXTRA_DENIALS, *sorted(PERSISTENT_STATE_MUTATOR_TOOLS)), deny))
    return permissions
