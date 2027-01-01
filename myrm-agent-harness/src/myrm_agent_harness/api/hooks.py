"""Stable integration hooks for product consumers (server, desktop).

[INPUT]
- myrm_agent_harness.agent.skill_agent.context (POS: per-agent runtime context registry)
- myrm_agent_harness.agent._internals.context_budget (POS: read-only context budget and auxiliary extraction char-cap helpers)
- myrm_agent_harness.agent._internals.memory_extraction (POS: session memory extraction helpers)
- myrm_agent_harness.agent.middlewares._session_context (POS: middleware session ContextVar registry)
- myrm_agent_harness.agent.meta_tools.bash._background.registry (POS: background bash job registry)
- myrm_agent_harness.core.security.guards.privacy_tracker (POS: ContextVar privacy policy access)
- myrm_agent_harness.utils.runtime.background_job_finish_registry (POS: bash job finish hook registry)
- myrm_agent_harness.toolkits.llms.adapters.chat_model.api_key_refresher (POS: LLM API key renewal hook registry)
- myrm_agent_harness.toolkits.llms.core.attribution (POS: app-attribution identity registry and header sets for OpenRouter and Vercel AI Gateway)
- myrm_agent_harness.toolkits.code_execution.executors.common.venv_manager (POS: shared Python environment lifecycle)

[OUTPUT]
- Session, skill-agent context, task intent, memory telemetry (budget/injection)
  and injection contract, memory-extraction, bash-registry, background-job-finish,
  privacy-context (policy/pseudonym-store/pseudonymizer) hook callables, the LLM API key
  renewal registration (``set_api_key_refresher``), the app-attribution identity registration
  (``ClientAttribution`` / ``set_client_attribution`` / ``vercel_headers``), the shared Python environment reset
  (``discard_shared_venv``), and the goal
  provider-window wait vocabulary (``GOAL_WAIT_*`` / ``pause_goal_after_missed_wake`` /
  ``ProviderWindowHint`` / ``PROVIDER_WINDOW_HOLD_MAX_S`` / ``deferral_wait_s``) for server integration.

[POS]
Public re-export facade. Product code imports hooks here instead of private ``agent._*`` modules.
Names resolve lazily so importing the hooks surface does not pull the agent runtime into every
startup path that only needs a ContextVar accessor or a constant.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent._internals.context_budget import resolve_extraction_max_input_chars
    from myrm_agent_harness.agent._internals.memory_extraction import (
        auto_extract_memories,
        create_extraction_llm_func,
        persist_extracted_memories,
    )
    from myrm_agent_harness.agent.context_management.infra.evicted import (
        EVICTED_BASENAME_PATTERN,
        build_evicted_basename,
        normalize_delivery_chat_id,
        read_evicted_line_range,
    )
    from myrm_agent_harness.agent.goals.wait_provider_window import (
        WAIT_KIND_KEY as GOAL_WAIT_KIND_KEY,
    )
    from myrm_agent_harness.agent.goals.wait_provider_window import (
        WAIT_KIND_USAGE_LIMIT as GOAL_WAIT_KIND_USAGE_LIMIT,
    )
    from myrm_agent_harness.agent.goals.wait_provider_window import (
        WAIT_RESUME_AT_KEY as GOAL_WAIT_RESUME_AT_KEY,
    )
    from myrm_agent_harness.agent.goals.wait_provider_window import (
        pause_goal_after_missed_wake,
    )
    from myrm_agent_harness.agent.meta_tools.bash._background.job_store import (
        configure_background_job_store,
        get_background_job_store,
    )
    from myrm_agent_harness.agent.meta_tools.bash._background.job_store_core import (
        BackgroundJobRecord,
        map_store_status_to_shell_task_status,
    )
    from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry
    from myrm_agent_harness.agent.meta_tools.bash._background.store_sync import (
        persist_terminal_state,
        persist_vault_log_ref,
    )
    from myrm_agent_harness.agent.meta_tools.bash._background.types import (
        INPUT_WAIT_IDLE_SECONDS,
        BackgroundProcessInfo,
    )
    from myrm_agent_harness.agent.middlewares._session_context import (
        get_event_logger,
        get_pseudonym_store,
        get_terminal_errors,
        set_approval_user_id,
        set_pseudonym_store,
        set_security_config,
    )
    from myrm_agent_harness.agent.skill_agent.context import (
        get_memory_manager,
        get_memory_runtime_budget,
        get_memory_runtime_injection,
        get_memory_runtime_injection_contract,
        get_task_intent,
        invalidate_permissions,
        set_permission_invalidation_callback,
        set_task_intent,
    )
    from myrm_agent_harness.agent.streaming.step_builder import build_step_data
    from myrm_agent_harness.core.security.detection.pseudonym_store import (
        PseudonymStore,
    )
    from myrm_agent_harness.core.security.detection.pseudonym_store import (
        get_pseudonym_store as build_pseudonym_store,
    )
    from myrm_agent_harness.core.security.guards.privacy_tracker import get_privacy_policy, set_privacy_policy
    from myrm_agent_harness.core.security.persistence.content_scan import PseudonymizeFn
    from myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate import (
        MountMode,
        MountSpec,
        MountValidationResult,
        MountViolationType,
        validate_and_sanitize_mounts,
        validate_mount_spec,
    )
    from myrm_agent_harness.toolkits.llms.adapters.chat_model.api_key_refresher import set_api_key_refresher
    from myrm_agent_harness.toolkits.llms.core.attribution import (
        ClientAttribution,
        set_client_attribution,
        vercel_headers,
    )
    from myrm_agent_harness.toolkits.llms.errors.provider_window import (
        HOLD_MAX_S as PROVIDER_WINDOW_HOLD_MAX_S,
    )
    from myrm_agent_harness.toolkits.llms.errors.provider_window import (
        ProviderWindowHint,
        deferral_wait_s,
    )
    from myrm_agent_harness.utils.runtime.background_job_finish_registry import (
        BackgroundJobFinishHandler,
        BackgroundJobFinishResult,
        get_global_background_job_finish_handler,
        set_global_background_job_finish_handler,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "EVICTED_BASENAME_PATTERN": ("myrm_agent_harness.agent.context_management.infra.evicted", "EVICTED_BASENAME_PATTERN"),
    "GOAL_WAIT_KIND_KEY": ("myrm_agent_harness.agent.goals.wait_provider_window", "WAIT_KIND_KEY"),
    "GOAL_WAIT_KIND_USAGE_LIMIT": ("myrm_agent_harness.agent.goals.wait_provider_window", "WAIT_KIND_USAGE_LIMIT"),
    "GOAL_WAIT_RESUME_AT_KEY": ("myrm_agent_harness.agent.goals.wait_provider_window", "WAIT_RESUME_AT_KEY"),
    "INPUT_WAIT_IDLE_SECONDS": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "INPUT_WAIT_IDLE_SECONDS"),
    "PROVIDER_WINDOW_HOLD_MAX_S": ("myrm_agent_harness.toolkits.llms.errors.provider_window", "HOLD_MAX_S"),
    "BackgroundJobFinishHandler": (
        "myrm_agent_harness.utils.runtime.background_job_finish_registry",
        "BackgroundJobFinishHandler",
    ),
    "BackgroundJobFinishResult": (
        "myrm_agent_harness.utils.runtime.background_job_finish_registry",
        "BackgroundJobFinishResult",
    ),
    "BackgroundJobRecord": ("myrm_agent_harness.agent.meta_tools.bash._background.job_store_core", "BackgroundJobRecord"),
    "BackgroundProcessInfo": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "BackgroundProcessInfo"),
    "ClientAttribution": ("myrm_agent_harness.toolkits.llms.core.attribution", "ClientAttribution"),
    "MountMode": ("myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate", "MountMode"),
    "MountSpec": ("myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate", "MountSpec"),
    "MountValidationResult": (
        "myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate",
        "MountValidationResult",
    ),
    "MountViolationType": (
        "myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate",
        "MountViolationType",
    ),
    "ProviderWindowHint": ("myrm_agent_harness.toolkits.llms.errors.provider_window", "ProviderWindowHint"),
    "auto_extract_memories": ("myrm_agent_harness.agent._internals.memory_extraction", "auto_extract_memories"),
    "build_evicted_basename": ("myrm_agent_harness.agent.context_management.infra.evicted", "build_evicted_basename"),
    "build_pseudonym_store": ("myrm_agent_harness.core.security.detection.pseudonym_store", "get_pseudonym_store"),
    "build_step_data": ("myrm_agent_harness.agent.streaming.step_builder", "build_step_data"),
    "configure_background_job_store": (
        "myrm_agent_harness.agent.meta_tools.bash._background.job_store",
        "configure_background_job_store",
    ),
    "create_extraction_llm_func": (
        "myrm_agent_harness.agent._internals.memory_extraction",
        "create_extraction_llm_func",
    ),
    "deferral_wait_s": ("myrm_agent_harness.toolkits.llms.errors.provider_window", "deferral_wait_s"),
    "get_background_job_store": (
        "myrm_agent_harness.agent.meta_tools.bash._background.job_store",
        "get_background_job_store",
    ),
    "get_background_registry": ("myrm_agent_harness.agent.meta_tools.bash._background.registry", "get_background_registry"),
    "get_event_logger": ("myrm_agent_harness.agent.middlewares._session_context", "get_event_logger"),
    "get_global_background_job_finish_handler": (
        "myrm_agent_harness.utils.runtime.background_job_finish_registry",
        "get_global_background_job_finish_handler",
    ),
    "get_memory_manager": ("myrm_agent_harness.agent.skill_agent.context", "get_memory_manager"),
    "get_memory_runtime_budget": ("myrm_agent_harness.agent.skill_agent.context", "get_memory_runtime_budget"),
    "get_memory_runtime_injection": ("myrm_agent_harness.agent.skill_agent.context", "get_memory_runtime_injection"),
    "get_memory_runtime_injection_contract": (
        "myrm_agent_harness.agent.skill_agent.context",
        "get_memory_runtime_injection_contract",
    ),
    "get_privacy_policy": ("myrm_agent_harness.core.security.guards.privacy_tracker", "get_privacy_policy"),
    "get_pseudonym_store": ("myrm_agent_harness.agent.middlewares._session_context", "get_pseudonym_store"),
    "get_task_intent": ("myrm_agent_harness.agent.skill_agent.context", "get_task_intent"),
    "get_terminal_errors": ("myrm_agent_harness.agent.middlewares._session_context", "get_terminal_errors"),
    "invalidate_permissions": ("myrm_agent_harness.agent.skill_agent.context", "invalidate_permissions"),
    "map_store_status_to_shell_task_status": (
        "myrm_agent_harness.agent.meta_tools.bash._background.job_store_core",
        "map_store_status_to_shell_task_status",
    ),
    "normalize_delivery_chat_id": (
        "myrm_agent_harness.agent.context_management.infra.evicted",
        "normalize_delivery_chat_id",
    ),
    "pause_goal_after_missed_wake": (
        "myrm_agent_harness.agent.goals.wait_provider_window",
        "pause_goal_after_missed_wake",
    ),
    "persist_extracted_memories": (
        "myrm_agent_harness.agent._internals.memory_extraction",
        "persist_extracted_memories",
    ),
    "persist_terminal_state": ("myrm_agent_harness.agent.meta_tools.bash._background.store_sync", "persist_terminal_state"),
    "persist_vault_log_ref": ("myrm_agent_harness.agent.meta_tools.bash._background.store_sync", "persist_vault_log_ref"),
    "read_evicted_line_range": (
        "myrm_agent_harness.agent.context_management.infra.evicted",
        "read_evicted_line_range",
    ),
    "resolve_extraction_max_input_chars": (
        "myrm_agent_harness.agent._internals.context_budget",
        "resolve_extraction_max_input_chars",
    ),
    "set_api_key_refresher": ("myrm_agent_harness.toolkits.llms.adapters.chat_model.api_key_refresher", "set_api_key_refresher"),
    "set_approval_user_id": ("myrm_agent_harness.agent.middlewares._session_context", "set_approval_user_id"),
    "set_client_attribution": ("myrm_agent_harness.toolkits.llms.core.attribution", "set_client_attribution"),
    "set_global_background_job_finish_handler": (
        "myrm_agent_harness.utils.runtime.background_job_finish_registry",
        "set_global_background_job_finish_handler",
    ),
    "set_permission_invalidation_callback": (
        "myrm_agent_harness.agent.skill_agent.context",
        "set_permission_invalidation_callback",
    ),
    "set_privacy_policy": ("myrm_agent_harness.core.security.guards.privacy_tracker", "set_privacy_policy"),
    "set_pseudonym_store": ("myrm_agent_harness.agent.middlewares._session_context", "set_pseudonym_store"),
    "set_security_config": ("myrm_agent_harness.agent.middlewares._session_context", "set_security_config"),
    "set_task_intent": ("myrm_agent_harness.agent.skill_agent.context", "set_task_intent"),
    "validate_and_sanitize_mounts": (
        "myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate",
        "validate_and_sanitize_mounts",
    ),
    "validate_mount_spec": ("myrm_agent_harness.toolkits.code_execution.sandbox.mount_security_gate", "validate_mount_spec"),
    "vercel_headers": ("myrm_agent_harness.toolkits.llms.core.attribution", "vercel_headers"),
}

__all__ = [
    "EVICTED_BASENAME_PATTERN",
    "GOAL_WAIT_KIND_KEY",
    "GOAL_WAIT_KIND_USAGE_LIMIT",
    "GOAL_WAIT_RESUME_AT_KEY",
    "INPUT_WAIT_IDLE_SECONDS",
    "PROVIDER_WINDOW_HOLD_MAX_S",
    "BackgroundJobFinishHandler",
    "BackgroundJobFinishResult",
    "BackgroundJobRecord",
    "BackgroundProcessInfo",
    "ClientAttribution",
    "MountMode",
    "MountSpec",
    "MountValidationResult",
    "MountViolationType",
    "ProviderWindowHint",
    "auto_extract_memories",
    "build_evicted_basename",
    "build_pseudonym_store",
    "build_step_data",
    "configure_background_job_store",
    "count_running_background_shell_jobs",
    "create_extraction_llm_func",
    "deferral_wait_s",
    "discard_shared_venv",
    "get_background_job_store",
    "get_background_registry",
    "get_event_logger",
    "get_global_background_job_finish_handler",
    "get_memory_manager",
    "get_memory_runtime_budget",
    "get_memory_runtime_injection",
    "get_memory_runtime_injection_contract",
    "get_privacy_policy",
    "get_pseudonym_store",
    "get_task_intent",
    "get_terminal_errors",
    "get_workspace_root",
    "install_memory_pseudonymizer",
    "invalidate_permissions",
    "map_store_status_to_shell_task_status",
    "normalize_delivery_chat_id",
    "pause_goal_after_missed_wake",
    "persist_extracted_memories",
    "persist_terminal_state",
    "persist_vault_log_ref",
    "read_evicted_line_range",
    "resolve_extraction_max_input_chars",
    "restore_memory_pseudonymizer",
    "set_api_key_refresher",
    "set_approval_user_id",
    "set_client_attribution",
    "set_global_background_job_finish_handler",
    "set_permission_invalidation_callback",
    "set_privacy_policy",
    "set_pseudonym_store",
    "set_security_config",
    "set_task_intent",
    "set_workspace_root",
    "validate_and_sanitize_mounts",
    "validate_mount_spec",
    "vercel_headers",
]


def count_running_background_shell_jobs(session_id: str | None = None) -> int:
    """Return the number of running harness background shell jobs."""
    from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry

    return get_background_registry().count_running(session_id)


def discard_shared_venv() -> bool:
    """Remove the shared Python environment so the next command rebuilds it from scratch.

    The path comes from the active execution config, exactly as the executor resolves it.
    Call it only while no agent process is using the environment (for example at startup).
    Returns True if an environment existed and was removed.
    """
    from myrm_agent_harness.toolkits.code_execution.config import get_execution_config
    from myrm_agent_harness.toolkits.code_execution.executors.common.venv_manager import VenvManager

    return VenvManager(get_execution_config()).discard()


def get_workspace_root() -> str:
    """Return the workspace root bound for the current async context."""
    from myrm_agent_harness.agent.middlewares._session_context import get_workspace_root as _get_workspace_root

    return _get_workspace_root()


def set_workspace_root(path: str) -> None:
    """Bind the workspace root for the current async context.

    Re-exported so product code can resolve container/snapshot paths (e.g.
    ``/workspace/...``) without importing harness internals. Sets both the
    middleware-local and the cross-layer ``core.context_vars`` value.
    """
    from myrm_agent_harness.agent.middlewares._session_context import set_workspace_root as _set_workspace_root

    return _set_workspace_root(path)


def install_memory_pseudonymizer(policy: object, store: PseudonymStore | None) -> PseudonymizeFn | None:
    """Install the memory-write PII pseudonymizer for a background task context.

    Uses the same closure builder as the agent-run path so regex-level S2/S3
    pseudonymization behaves identically for out-of-run persistence (e.g. memory
    extraction retries). Returns the previously installed pseudonymizer (or None)
    so the caller can restore it via :func:`restore_memory_pseudonymizer`.
    """
    from myrm_agent_harness.agent._internals.pseudonym_context import register_pii_pseudonymizer
    from myrm_agent_harness.core.security.persistence.content_scan import get_pii_pseudonymizer

    previous = get_pii_pseudonymizer()
    register_pii_pseudonymizer(policy, store)
    return previous


def restore_memory_pseudonymizer(previous: PseudonymizeFn | None) -> None:
    """Restore the memory-write PII pseudonymizer captured by install."""
    from myrm_agent_harness.core.security.persistence.content_scan import set_pii_pseudonymizer

    set_pii_pseudonymizer(previous)


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
