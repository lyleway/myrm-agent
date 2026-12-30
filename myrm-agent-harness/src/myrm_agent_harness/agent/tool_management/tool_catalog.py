"""LLM Action Tool catalog metadata — load condition and derived product ID.

[INPUT]
- .tool_layers::ToolLayer (POS: CORE/HIGH_PRIORITY/EXTENDED/EXTERNAL priority)
- .env_dependency::get_tool_env_dependencies, probe_tool_env_health (POS: Tool runtime environment requirements)
- core.security.tool_registry::TOOL_TO_GROUP (POS: harness tool group SSOT)

[OUTPUT]
- BUILTIN_TOOL_ID_TO_GROUP: GUI-togglable product ID → harness tool group SSOT
- get_tool_load_condition(): human-readable load gate
- get_tool_product_id(): enabled_builtin_tools ID when applicable
- get_tool_env_profile(): get declared environment dependencies
- probe_tool_runtime_health(): probe whether tool dependencies are satisfied
- validate_tool_catalog(): consistency checks for Action Tool names in _TOOL_LAYERS
- validate_layer_product_consistency(): HIGH_PRIORITY/CORE layer vs product default-on SSOT
- build_tool_catalog_rows(): sorted rows for doc generation

[POS]
Catalog metadata for Action Tools only (``_TOOL_LAYERS`` entries).
Orchestration signals live under ``agent/orchestration/``; only the Verifier signal is registered today.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from myrm_agent_harness.agent.tool_management.env_dependency import (
    ToolEnvDependencyProfile,
    ToolEnvHealthReport,
    get_tool_env_dependencies,
    probe_tool_env_health,
)
from myrm_agent_harness.agent.tool_management.tool_layers import (
    ToolLayer,
    get_tool_layer,
)
from myrm_agent_harness.core.security.tool_registry import TOOL_TO_GROUP


class ToolCatalogRole(StrEnum):
    """Action Tool catalog role (product-facing capabilities only)."""

    USER_CAPABILITY = "user_capability"


# GUI-togglable product ID -> harness tool group. Left out: skill_market / skill_manage (no tool
# group) and the agent baseline file_ops / code_execute (forced on, no product toggle).
BUILTIN_TOOL_ID_TO_GROUP: dict[str, str] = {
    "web_search": "web",
    "memory": "memory",
    "browser": "browser",
    "computer_use": "computer_use",
    "wiki": "wiki",
    "kanban": "kanban",
    "structured_clarify": "structured_clarify",
    "planning": "planning",
    "cron": "cron",
    "image_generation": "image_generation",
    "video_generation": "video_generation",
    "tts": "tts",
    "external_cli": "external_cli",
}

_GROUP_TO_PRODUCT_ID: dict[str, str] = {group: product_id for product_id, group in BUILTIN_TOOL_ID_TO_GROUP.items()}

_BASELINE_TOOL_GROUPS: frozenset[str] = frozenset({"file_ops", "shell"})

_PRODUCT_ID_TOOL_OVERRIDES: dict[str, str] = {}

_LOAD_CONDITION_OVERRIDES: dict[str, str] = {
    "web_fetch_tool": "Agent baseline; Turn1 when enable_web_fetch (Fast mode may omit file/bash only)",
    "bash_code_execute_tool": "Agent baseline file_ops+code_execute; Turn1",
    "file_read_tool": "Agent baseline file_ops; or UECD read-only when FileAccessMode.SPILL_AND_UPLOADS (WEB_FAST)",
    "file_write_tool": "Agent baseline file_ops; Turn1",
    "file_edit_tool": "Agent baseline file_ops; Turn1",
    "glob_tool": "Agent baseline file_ops; Turn1",
    "grep_tool": "Agent baseline file_ops; Turn1",
    "web_search_tool": "enabled_builtin_tools: web_search (default on)",
    "memory_search_tool": "enable_memory + enabled_builtin_tools: memory; corpus=sessions when memoryEnableConversationSearch",
    "memory_save_tool": "enable_memory + enabled_builtin_tools: memory",
    "memory_manage_tool": "enable_memory + enabled_builtin_tools: memory",
    "todo_write": "planning, or existing workspace todos for a top-level agent (not a delegated child)",
    "bash_process_tool": "Turn1 when shell enabled (CORE; co-mounted with bash_code_execute)",
    "skill_market_tool": "enabled_builtin_tools: skill_market (server ToolSetupMixin Turn1)",
    "skill_search_tool": "Turn1 or first overflow of a continued thread's inline catalog (hidden_count > 0) with searchable model-invocable bound skills; a thread told about it keeps it",
    "skill_select_tool": "non-empty skills and skill_backend present",
    "skill_manage_tool": "enabled_builtin_tools: skill_manage or /learn force_skill_manage (server Turn1)",
    "delegate_task_tool": "SubagentManagementExtension + entitlements",
    "subagent_control_tool": "SubagentManagementExtension + entitlements",
    "complete_goal_tool": "active Goal on chat",
    "channel_notify_tool": "Agent notify_targets configured",
    "cron_manage_tool": "user cron capability wired",
    "invoke_acp_agent_tool": "external ACP agent configured",
    "ask_question_tool": "server mount policy (interactive web_chat); requires_confirmation WebUI emphasis; ClarificationGuardMiddleware one call/turn; HitlToolPolicy L1 subagent block",
    "image_tool": "enabled_builtin_tools: image_generation",
    "video_tool": "enabled_builtin_tools: video_generation",
    "tts_generate": "enabled_builtin_tools: tts",
}

_DEFAULT_LOAD_BY_LAYER: dict[ToolLayer, str] = {
    ToolLayer.CORE: "Agent baseline; Turn1 eager",
    ToolLayer.HIGH_PRIORITY: "Profile togglable; Turn1 when enabled (default-on product IDs only)",
    ToolLayer.EXTENDED: "Opt-in Turn1; see product switch",
    ToolLayer.EXTERNAL: "Server vendor / MCP direct / OpenAPI / unregistered dynamic tools",
}

# SSOT for layer-product CI gate; aligned with server ``builtin_tool_ids.py``
# ``DEFAULT_ENABLED_BUILTIN_TOOLS`` and frontend ``DEFAULT_ENABLED_BUILTIN_TOOLS``.
DEFAULT_ENABLED_PRODUCT_IDS: frozenset[str] = frozenset(
    {
        "web_search",
        "memory",
        "structured_clarify",
    }
)

CORE_ACTION_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "web_fetch_tool",
        "bash_code_execute_tool",
        "bash_process_tool",
        "file_edit_tool",
        "file_read_tool",
        "file_write_tool",
        "glob_tool",
        "grep_tool",
    }
)

# EXTENDED-layer tools whose product_id is default-on. They are mounted and bound on Turn1
# like any mounted tool; staying EXTENDED sorts them after CORE and HIGH_PRIORITY, so they
# never shift the cached prefix of those layers. The catalog check exempts them from
# "a default-on product must not be EXTENDED" and requires them to stay EXTENDED.
EXTENDED_DEFAULT_ON_TOOL_EXCEPTIONS: frozenset[str] = frozenset(
    {
        "ask_question_tool",
    }
)


@dataclass(frozen=True, slots=True)
class ToolCatalogRow:
    """One Action Tool row for docs and validation."""

    name: str
    layer: ToolLayer
    role: ToolCatalogRole
    load_condition: str
    product_id: str | None


def get_tool_catalog_role(tool_name: str) -> ToolCatalogRole:
    """Return catalog role; Action Tools are always user_capability."""
    return ToolCatalogRole.USER_CAPABILITY


def get_tool_env_profile(tool_name: str) -> ToolEnvDependencyProfile:
    """Return declared environmental dependencies for an Action Tool."""
    return get_tool_env_dependencies(tool_name)


def probe_tool_runtime_health(tool_name: str) -> ToolEnvHealthReport:
    """Probe live environment satisfaction for an Action Tool."""
    return probe_tool_env_health(tool_name)


def get_tool_product_id(tool_name: str) -> str | None:
    """Map @tool name to enabled_builtin_tools product ID when applicable."""
    override = _PRODUCT_ID_TOOL_OVERRIDES.get(tool_name)
    if override is not None:
        return override

    group = TOOL_TO_GROUP.get(tool_name)
    if group is None or group in _BASELINE_TOOL_GROUPS:
        return None
    if group == "web" and tool_name != "web_search_tool":
        return None

    return _GROUP_TO_PRODUCT_ID.get(group)


def get_tool_load_condition(tool_name: str, *, layer: ToolLayer | None = None) -> str:
    """Human-readable load gate for docs and onboarding."""
    if tool_name in _LOAD_CONDITION_OVERRIDES:
        return _LOAD_CONDITION_OVERRIDES[tool_name]
    product_id = get_tool_product_id(tool_name)
    if product_id is not None:
        return f"enabled_builtin_tools: {product_id}"
    resolved_layer = layer if layer is not None else get_tool_layer(tool_name)
    return _DEFAULT_LOAD_BY_LAYER.get(resolved_layer, "Opt-in; see factory wiring")


def build_tool_catalog_row(tool_name: str, *, layer: ToolLayer | None = None) -> ToolCatalogRow:
    """Build a catalog row for one Action Tool name."""
    resolved_layer = layer if layer is not None else get_tool_layer(tool_name)
    return ToolCatalogRow(
        name=tool_name,
        layer=resolved_layer,
        role=get_tool_catalog_role(tool_name),
        load_condition=get_tool_load_condition(tool_name, layer=resolved_layer),
        product_id=get_tool_product_id(tool_name),
    )


def _coerce_layer(layer: ToolLayer | str) -> ToolLayer:
    if isinstance(layer, ToolLayer):
        return layer
    return ToolLayer[str(layer)]


def build_tool_catalog_rows(
    registered: Mapping[str, ToolLayer | str],
) -> list[ToolCatalogRow]:
    """Sorted catalog rows for all Action Tool names in _TOOL_LAYERS."""
    rows = [build_tool_catalog_row(name, layer=_coerce_layer(layer)) for name, layer in registered.items()]
    rows.sort(key=lambda row: (int(row.layer), row.name))
    return rows


def validate_layer_product_consistency(
    registered: Mapping[str, ToolLayer | str],
    *,
    default_enabled_product_ids: frozenset[str] | None = None,
) -> list[str]:
    """Return errors when tool layer assignment disagrees with product default-on SSOT."""
    defaults = default_enabled_product_ids or DEFAULT_ENABLED_PRODUCT_IDS
    errors: list[str] = []

    core_registered = {name for name, layer in registered.items() if _coerce_layer(layer) == ToolLayer.CORE}
    if core_registered != CORE_ACTION_TOOL_NAMES:
        missing = sorted(CORE_ACTION_TOOL_NAMES - core_registered)
        extra = sorted(core_registered - CORE_ACTION_TOOL_NAMES)
        if missing:
            errors.append(f"CORE layer missing tools: {missing}")
        if extra:
            errors.append(f"CORE layer has unexpected tools: {extra}")

    for name, layer_raw in registered.items():
        layer = _coerce_layer(layer_raw)
        product_id = get_tool_product_id(name)

        if name in EXTENDED_DEFAULT_ON_TOOL_EXCEPTIONS:
            if layer != ToolLayer.EXTENDED:
                errors.append(f"{name}: must stay EXTENDED (default-on HITL / prompt-cache tail policy)")
            continue

        if layer == ToolLayer.HIGH_PRIORITY:
            if name == "skill_select_tool":
                continue
            if product_id is None:
                errors.append(f"{name}: HIGH_PRIORITY layer tools must map to a GUI product_id")
            elif product_id not in defaults:
                errors.append(
                    f"{name}: HIGH_PRIORITY layer requires default-on product_id "
                    f"(got {product_id!r}; defaults={sorted(defaults)})"
                )
            continue

        if layer == ToolLayer.EXTENDED and product_id is not None and product_id in defaults:
            errors.append(
                f"{name}: product_id {product_id!r} is default-on but tool is EXTENDED; "
                "move to HIGH_PRIORITY or add to EXTENDED_DEFAULT_ON_TOOL_EXCEPTIONS with rationale"
            )

    return errors


def validate_tool_catalog(registered: Mapping[str, ToolLayer | str]) -> list[str]:
    """Return error strings when Action Tool catalog metadata is inconsistent."""
    errors: list[str] = []
    for name in registered:
        if name.startswith("_"):
            errors.append(f"{name}: Action Tools must not use underscore prefix")
    errors.extend(validate_layer_product_consistency(registered))
    return errors


def format_tool_catalog_markdown(rows: list[ToolCatalogRow]) -> str:
    """Render the auto-generated Action Tool catalog table."""
    lines = [
        "| Tool | Layer | Role | Product ID | Load condition |",
        "|------|-------|------|------------|----------------|",
    ]
    for row in rows:
        product = row.product_id or "—"
        lines.append(f"| `{row.name}` | {row.layer.name} | {row.role.value} | {product} | {row.load_condition} |")
    return "\n".join(lines)
