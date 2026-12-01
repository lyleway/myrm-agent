"""Channel security presets — per-channel default capabilities & permissions.

Each channel type (web_chat, IM, cron) has a preset that defines:
- Which tool categories (capabilities) are available
- Which permission rules restrict the user's config

[INPUT]
- .types::Capability, SecurityConfig, DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS, DEFAULT_CAPABILITIES, DEFAULT_RULESET
  (POS: Foundation layer of the security type hierarchy.)
- .engine::merge (POS: Layers 1-5 of the security architecture. Pure deterministic evaluation.)
- .config::parse_security_config (POS: Called at application startup and on config updates. Pure functions.)
- .restrictions::restriction_layer (POS: The layered half of the ruleset: each layer is judged on its own, so none can loosen what the saved rules refuse or ask.)
- .agent_overrides::merge_agent_overrides (POS: The agent half of the channel assembly: an agent can tighten what the user chose, never loosen it.)

[OUTPUT]
- ChannelType: web_chat / im / cron
- ChannelSecurityPreset: (capabilities, ruleset) pair
- CHANNEL_PRESETS: registry of presets per channel type
- resolve_channel_type(): channel name → ChannelType
- get_local_browser_relaxation(): rules relaxing browser restrictions for local mode
- build_channel_security_config(): channel + user config + declared_capabilities → SecurityConfig

[POS]
Decouples channel-specific security policy from the generic Permission Engine.
A channel's preset rules are a restriction layer, judged apart from the user's ruleset and standing whenever
they are stricter, so channel restrictions cannot be bypassed by user configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum, unique

from myrm_agent_harness.agent.security.agent_overrides import merge_agent_overrides
from myrm_agent_harness.agent.security.config import parse_security_config
from myrm_agent_harness.agent.security.engine import merge
from myrm_agent_harness.agent.security.restrictions import restriction_layer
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
    PrivacyPolicy,
    SecurityConfig,
)


@unique
class ChannelType(StrEnum):
    """Channel types with distinct security postures."""

    WEB_CHAT = "web_chat"
    IM = "im"
    CRON = "cron"


@dataclass(frozen=True, slots=True)
class ChannelSecurityPreset:
    """Per-channel default security configuration.

    ``capabilities`` restricts which tool categories the channel can use.
    ``ruleset`` is the channel's restriction layer: judged apart from the user's rules, it can raise a verdict
    (allow → ask → deny) and never lower it.
    """

    capabilities: CapabilitySet
    ruleset: PermissionRuleset


_IM_CAPABILITIES: CapabilitySet = frozenset(
    {
        Capability("*", "*"),
        Capability("!browser_*", "*"),
        Capability("!desktop_*", "*"),
        Capability("!mobile_*", "*"),
    }
)

_LOCAL_BROWSER_RELAXATION: PermissionRuleset = (
    # Internal-IP navigation: override DEFAULT_RULESET DENY → ALLOW for local users
    PermissionRule("browser_navigate", "127.0.0.1*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "localhost*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "0.0.0.0*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "10.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.16.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.17.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.18.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.19.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.20.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.21.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.22.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.23.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.24.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.25.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.26.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.27.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.28.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.29.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.30.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "172.31.*", PermissionAction.ALLOW),
    PermissionRule("browser_navigate", "192.168.*", PermissionAction.ALLOW),
    # Safe browser operations: local users own their machine
    PermissionRule("browser_fill", "*", PermissionAction.ALLOW),
    PermissionRule("browser_upload", "*", PermissionAction.ALLOW),
    PermissionRule("browser_download", "*", PermissionAction.ALLOW),
    PermissionRule("browser_session", "*", PermissionAction.ALLOW),
)

CHANNEL_PRESETS: dict[ChannelType, ChannelSecurityPreset] = {
    ChannelType.WEB_CHAT: ChannelSecurityPreset(capabilities=DEFAULT_CAPABILITIES, ruleset=()),
    ChannelType.IM: ChannelSecurityPreset(
        capabilities=_IM_CAPABILITIES,
        ruleset=(
            PermissionRule("shell_exec", "*", PermissionAction.DENY),
            PermissionRule("code_interpreter", "*", PermissionAction.ASK),
            PermissionRule("mcp_invoke", "*", PermissionAction.ASK),
            PermissionRule("file_write_tool", "*", PermissionAction.ASK),
            PermissionRule("file_edit_tool", "*", PermissionAction.ASK),
        ),
    ),
    ChannelType.CRON: ChannelSecurityPreset(
        capabilities=DEFAULT_CAPABILITIES,
        ruleset=(
            PermissionRule("desktop_capture", "*", PermissionAction.DENY),
            PermissionRule("desktop_control", "*", PermissionAction.DENY),
        ),
    ),
}


# A scheduled job that does not declare ``file_write`` saves no file, whatever the rules above it say.
_UNDECLARED_CRON_FILE_DENIALS: PermissionRuleset = (
    PermissionRule("file_write_tool", "*", PermissionAction.DENY),
    PermissionRule("file_edit_tool", "*", PermissionAction.DENY),
)


def get_local_browser_relaxation() -> PermissionRuleset:
    """Rules that relax browser restrictions for local mode (desktop / CLI).

    Local users own their machine and local network, so internal-IP
    navigation, form fill, upload, download, and session management
    are allowed without approval.
    """
    return _LOCAL_BROWSER_RELAXATION


_WEB_CHAT_CHANNEL_NAMES: frozenset[str] = frozenset({"web_chat"})


def resolve_channel_type(channel_name: str) -> ChannelType:
    """Map a channel name to its ChannelType for security preset lookup.

    Default-safe: unknown channels are classified as IM (least privilege).
    Only explicitly listed web_chat and cron get elevated permissions.
    """
    if channel_name in _WEB_CHAT_CHANNEL_NAMES:
        return ChannelType.WEB_CHAT
    if channel_name == "cron":
        return ChannelType.CRON
    return ChannelType.IM


def build_channel_security_config(
    channel_name: str,
    user_config_raw: dict[str, object] | None = None,
    *,
    agent_security_raw: dict[str, object] | None = None,
    declared_capabilities: tuple[str, ...] = (),
    declared_allowed_roots: tuple[str, ...] = (),
    local_mode: bool = False,
    privacy_policy: PrivacyPolicy | None = None,
) -> SecurityConfig:
    """Build a SecurityConfig combining channel presets with user + agent overrides.

    Rule sources:
    1. Baseline: DEFAULT_RULESET, plus the local browser relaxation when ``local_mode`` (the defaults of a
       local user, which every explicit rule below outranks)
    2. User-defined rules (from UI SecurityPolicySection), last-match-wins; the restriction layers a request laid
       over them (session preset, remote admission) travel with them
    3. Agent-level overrides (per-agent security policy): the agent's own rules are a restriction layer
    4. Channel preset rules: a restriction layer (channel restrictions cannot be bypassed)

    The ruleset and each restriction layer are judged on their own and the strictest verdict stands.

    Agent merge semantics (``merge_agent_overrides``):
    - capabilities: intersection (Agent can only restrict, not expand)
    - allowed_roots: union (Agent can grant additional paths)
    - forbidden_paths: always preserved (cannot be overridden)
    - ruleset: the agent's own rules restrict the user's (they never loosen it)
    - approval and auto-review timeouts: Agent overrides user (if configured)

    For Cron jobs, a **non-empty** ``declared_capabilities`` replaces the capability
    set with that exact list. When empty, the CRON channel preset capabilities are kept and
    the job counts as undeclared: ``file_write_tool`` / ``file_edit_tool`` stay denied unless
    ``file_write`` is declared, and every ask is denied fail-closed (``resolve_cron_ask``),
    since a declaration is the only thing that can answer the ask of a scheduled run.
    ``declared_allowed_roots`` provides additional path access grants (union-merged
    with existing allowed_roots). Applies to all channel types.
    """
    channel_type = resolve_channel_type(channel_name)
    preset = CHANNEL_PRESETS[channel_type]

    baseline = merge(DEFAULT_RULESET, _LOCAL_BROWSER_RELAXATION) if local_mode else DEFAULT_RULESET
    user_config = parse_security_config(user_config_raw, base_ruleset=baseline)
    agent_config = parse_security_config(agent_security_raw, base_ruleset=baseline)
    effective = merge_agent_overrides(user_config, agent_config, baseline)

    restrictions = effective.restrictions if effective else ()
    if preset.ruleset:
        restrictions = (*restrictions, restriction_layer(preset.ruleset))
    if effective:
        capabilities = _merge_capabilities(preset.capabilities, effective.capabilities)
        ruleset = effective.ruleset
        timeout = effective.approval_timeout_seconds
        timeout_behavior = effective.approval_timeout_behavior
        path_policy = effective.path_policy
    else:
        capabilities = preset.capabilities
        ruleset = baseline
        timeout = 120
        timeout_behavior = "deny"
        path_policy = PathPolicy()

    if channel_type == ChannelType.CRON and declared_capabilities:
        capabilities = _build_declared_capability_set(declared_capabilities)

    if declared_allowed_roots:
        from myrm_agent_harness.core.security.types import access_roots_from_paths

        existing_paths = {r.path for r in path_policy.access_roots}
        extra = tuple(p for p in declared_allowed_roots if p not in existing_paths)
        merged_access = (
            *path_policy.access_roots,
            *access_roots_from_paths(extra),
        )
        path_policy = PathPolicy(
            forbidden_paths=path_policy.forbidden_paths,
            access_roots=merged_access,
            workspace_label=path_policy.workspace_label,
        )

    network_allowlist: tuple[str, ...] = ()
    network_blocklist: tuple[str, ...] = ()
    command_denylist: tuple[str, ...] = ()
    domain_hitl_enabled = False
    auto_mode_enabled = True
    auto_review_model: str | None = None
    auto_review_timeout = DEFAULT_AUTO_REVIEW_TIMEOUT_SECONDS
    plan_confirm_enabled = False
    yolo_mode_enabled = False
    yolo_mode_enabled_at: float | None = None
    yolo_mode_timeout: int | None = None
    injection_policy: InjectionPolicy = "log_only"
    if effective:
        network_allowlist = effective.network_allowlist
        network_blocklist = effective.network_blocklist
        command_denylist = effective.command_denylist
        domain_hitl_enabled = effective.domain_hitl_enabled
        auto_mode_enabled = effective.auto_mode_enabled
        auto_review_model = effective.auto_review_model
        auto_review_timeout = effective.auto_review_timeout_seconds
        plan_confirm_enabled = effective.plan_confirm_enabled
        yolo_mode_enabled = effective.yolo_mode_enabled
        yolo_mode_enabled_at = effective.yolo_mode_enabled_at
        yolo_mode_timeout = effective.yolo_mode_timeout
        injection_policy = effective.injection_policy

    if channel_type == ChannelType.CRON:
        plan_confirm_enabled = False
        # Unattended jobs write files only when their declaration names ``file_write``. The test is on
        # the declared names, not on the effective set, so the unrestricted default never grants it.
        if "file_write" not in declared_capabilities:
            restrictions = (*restrictions, restriction_layer(_UNDECLARED_CRON_FILE_DENIALS))

    if injection_policy == "log_only" and channel_type in (ChannelType.IM, ChannelType.CRON):
        injection_policy = "fail_closed"

    result = SecurityConfig(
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
        auto_mode_enabled=auto_mode_enabled,
        auto_review_model=auto_review_model,
        auto_review_timeout_seconds=auto_review_timeout,
        plan_confirm_enabled=plan_confirm_enabled,
        injection_policy=injection_policy,
        yolo_mode_enabled=yolo_mode_enabled,
        yolo_mode_enabled_at=yolo_mode_enabled_at,
        yolo_mode_timeout=yolo_mode_timeout,
        is_cron=channel_type == ChannelType.CRON,
    )
    if privacy_policy is not None:
        object.__setattr__(result, "privacy_policy", privacy_policy)
    return result


def _merge_capabilities(preset: CapabilitySet, user: CapabilitySet) -> CapabilitySet:
    """Merge channel preset capabilities with user-defined capabilities.

    Negative capabilities (``!`` prefix) from the preset are always preserved
    — they represent hard channel constraints that users cannot bypass.
    Positive capabilities are intersected when the preset is restrictive
    (not DEFAULT_CAPABILITIES), or taken from user config when the preset
    is permissive.
    """
    preset_negatives = frozenset(c for c in preset if c.permission.startswith("!"))
    preset_positives = preset - preset_negatives

    if preset_positives == DEFAULT_CAPABILITIES:
        return user | preset_negatives

    return (preset_positives & user) | preset_negatives


def _build_declared_capability_set(names: tuple[str, ...]) -> CapabilitySet:
    """Convert a list of capability names to a CapabilitySet.

    Each name becomes a Capability(name, "*") grant.
    """
    return frozenset(Capability(name, "*") for name in names)
