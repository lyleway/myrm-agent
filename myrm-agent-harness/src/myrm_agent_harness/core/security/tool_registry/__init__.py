"""Tool safety registry domain — built-in tool names, safety metadata, PTC registration.

Aggregates ``registry.py`` (tool registry SSOT: built-in tool names, safety
metadata, permission resolution; it re-exports the MCP tool safety records of ``ptc_safety.py``) and ``safety.py`` (module-load
gate warning on missing safety declarations; taint argument extractors live in
``taint_extractors.py``) behind ``core.security.tool_registry``,
preserving the flat-module import surface for all consumers.

[INPUT]
- (none — pure data + logic module)

[OUTPUT]
- BUILTIN_TOOL_NAMES / TOOL_SAFETY_METADATA — tool safety SSOT
- PARENT_BOUND_WRITER_TOOLS — writers over the running agent's own todo file, goal and kanban board
- PERSISTENT_STATE_MUTATOR_TOOLS — the memory, kanban-orchestrator and skill-install mutators that a read-only session denies and the untrusted ingress fence fences (``persistent_state_tools.py``)
- TOOL_PERMISSION_MAP / AUTO_APPROVED_BUILTIN_TOOLS / EXPLICIT_MCP_FALLBACK_TOOLS / DYNAMICALLY_RESOLVED_TOOL_NAMES / RULESET_COVERAGE_WHITELIST — governance audit declarations
- SafetyMetadata / MCPAnnotations / resolve_safety_metadata / resolve_permission_type
- McpToolSafety / NO_MCP_TOOL_SAFETY / mcp_tool_safety_var / active_mcp_tool_safety: the MCP tool safety records of the running agent
- compute_canonical_args_hash
- host_file_paths / typed_file_args / names_host_file / is_url / coerce_path_list / PATHS_ALIAS_KEYS — the host files a file-tool call may open, and the text it opens each under (``file_args.py``)
- READ_RANGE_PATTERN / strip_read_range — the one grammar of a path argument's ``:START-END`` line range, shared by the file tools and the verdict (``file_args.py``)
- URL_BEARING_PERMISSIONS / url_arg_values / url_arg_hosts / url_host / url_arg_error — the permission types of the tools that take URLs, the URLs a call of theirs names, the hosts they name and why a URL has no canonical form (``url_args.py``)
- check_safety_coverage / _check_safety_coverage — module-load safety gate
- _FAIL_CLOSED_DEFAULTS — internal helper
"""

from .file_args import (
    PATHS_ALIAS_KEYS,
    READ_RANGE_PATTERN,
    coerce_path_list,
    host_file_paths,
    is_url,
    names_host_file,
    strip_read_range,
    typed_file_args,
)
from .persistent_state_tools import PERSISTENT_STATE_MUTATOR_TOOLS
from .registry import (
    AUTO_APPROVE_REASONS,
    AUTO_APPROVED_BUILTIN_TOOLS,
    BUILTIN_TOOL_NAMES,
    DYNAMICALLY_RESOLVED_TOOL_NAMES,
    EXPLICIT_MCP_FALLBACK_TOOLS,
    NO_MCP_TOOL_SAFETY,
    PARENT_BOUND_WRITER_TOOLS,
    RULESET_COVERAGE_WHITELIST,
    TOOL_CANONICAL_PARAMS,
    TOOL_GROUP_MAP,
    TOOL_GROUP_NAMES,
    TOOL_PERMISSION_MAP,
    TOOL_TO_GROUP,
    MCPAnnotations,
    McpToolSafety,
    _check_safety_coverage,
    active_mcp_tool_safety,
    compute_canonical_args_hash,
    mcp_tool_safety_var,
    resolve_permission_type,
    resolve_safety_metadata,
)
from .safety import check_safety_coverage
from .safety_table import (
    _FAIL_CLOSED_DEFAULTS,
    TOOL_SAFETY_METADATA,
    SafetyMetadata,
)
from .third_party_visible import (
    is_registered_third_party_visible,
    overlay_third_party_visible,
    register_third_party_visible_tools,
    registered_third_party_visible_tools,
    reset_third_party_visible_registry,
)
from .url_args import URL_BEARING_PERMISSIONS, url_arg_error, url_arg_hosts, url_arg_values, url_host

__all__ = [
    "AUTO_APPROVED_BUILTIN_TOOLS",
    "AUTO_APPROVE_REASONS",
    "BUILTIN_TOOL_NAMES",
    "DYNAMICALLY_RESOLVED_TOOL_NAMES",
    "EXPLICIT_MCP_FALLBACK_TOOLS",
    "PARENT_BOUND_WRITER_TOOLS",
    "PERSISTENT_STATE_MUTATOR_TOOLS",
    "RULESET_COVERAGE_WHITELIST",
    "TOOL_CANONICAL_PARAMS",
    "TOOL_GROUP_MAP",
    "TOOL_GROUP_NAMES",
    "TOOL_PERMISSION_MAP",
    "TOOL_SAFETY_METADATA",
    "TOOL_TO_GROUP",
    "URL_BEARING_PERMISSIONS",
    "_FAIL_CLOSED_DEFAULTS",
    "NO_MCP_TOOL_SAFETY",
    "PATHS_ALIAS_KEYS",
    "READ_RANGE_PATTERN",
    "MCPAnnotations",
    "McpToolSafety",
    "SafetyMetadata",
    "_check_safety_coverage",
    "active_mcp_tool_safety",
    "check_safety_coverage",
    "coerce_path_list",
    "compute_canonical_args_hash",
    "host_file_paths",
    "is_url",
    "mcp_tool_safety_var",
    "names_host_file",
    "resolve_permission_type",
    "resolve_safety_metadata",
    "is_registered_third_party_visible",
    "overlay_third_party_visible",
    "register_third_party_visible_tools",
    "registered_third_party_visible_tools",
    "reset_third_party_visible_registry",
    "strip_read_range",
    "typed_file_args",
    "url_arg_error",
    "url_arg_hosts",
    "url_arg_values",
    "url_host",
]
