"""Behavioral tests for ``myrm_agent_harness.api.hooks`` and ``api.skills``."""

from __future__ import annotations

from pathlib import Path

import pytest

_MINIMAL_SKILL_MD = """---
name: demo-skill
description: Demo skill for api.skills smoke test.
---

# Demo
"""


@pytest.mark.api
@pytest.mark.parametrize(
    ("module_name", "expected_all"),
    [
        (
            "myrm_agent_harness.api.hooks",
            [
                "auto_extract_memories",
                "BackgroundJobFinishHandler",
                "BackgroundJobFinishResult",
                "BackgroundJobRecord",
                "BackgroundProcessInfo",
                "configure_background_job_store",
                "count_running_background_shell_jobs",
                "create_extraction_llm_func",
                "EVICTED_BASENAME_PATTERN",
                "get_background_job_store",
                "get_background_registry",
                "get_event_logger",
                "get_global_background_job_finish_handler",
                "get_memory_manager",
                "get_memory_runtime_budget",
                "get_memory_runtime_injection_contract",
                "get_memory_runtime_injection",
                "get_privacy_policy",
                "get_pseudonym_store",
                "get_task_intent",
                "get_terminal_errors",
                "get_workspace_root",
                "INPUT_WAIT_IDLE_SECONDS",
                "install_memory_pseudonymizer",
                "invalidate_permissions",
                "map_store_status_to_shell_task_status",
                "MountMode",
                "MountSpec",
                "MountValidationResult",
                "MountViolationType",
                "normalize_delivery_chat_id",
                "build_evicted_basename",
                "build_pseudonym_store",
                "build_step_data",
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
                # App attribution: the identity a host registers and the Vercel header set built from it.
                "ClientAttribution",
                "vercel_headers",
                # Provider-window wait vocabulary for goal holds and host-side deferral.
                "GOAL_WAIT_KIND_KEY",
                "GOAL_WAIT_KIND_USAGE_LIMIT",
                "GOAL_WAIT_RESUME_AT_KEY",
                "PROVIDER_WINDOW_HOLD_MAX_S",
                "ProviderWindowHint",
                "deferral_wait_s",
                "pause_goal_after_missed_wake",
                "discard_shared_venv",
            ],
        ),
        (
            "myrm_agent_harness.api.skills",
            [
                "WORKSPACE_SKILL_DIRS",
                "SkillInstallResult",
                "SkillMetadataError",
                "build_skill_metadata",
                "compute_content_hash",
                "load_clean_yaml",
                "parse_skill_frontmatter",
                "read_skill_md",
                "update_frontmatter_evolution_lock",
            ],
        ),
    ],
)
def test_api_submodule_exports_match_all(module_name: str, expected_all: list[str]) -> None:
    module = __import__(module_name, fromlist=["__all__"])
    assert sorted(module.__all__) == sorted(expected_all)


_HOOKS_NON_CALLABLE_EXPORTS: frozenset[str] = frozenset(
    {
        "EVICTED_BASENAME_PATTERN",
        "INPUT_WAIT_IDLE_SECONDS",
        # Provider-window vocabulary: keys and the hold ceiling are values, not callables.
        "GOAL_WAIT_KIND_KEY",
        "GOAL_WAIT_KIND_USAGE_LIMIT",
        "GOAL_WAIT_RESUME_AT_KEY",
        "PROVIDER_WINDOW_HOLD_MAX_S",
    }
)


@pytest.mark.api
def test_api_hooks_callables_are_functions() -> None:
    from myrm_agent_harness.api import hooks

    for name in hooks.__all__:
        if name in _HOOKS_NON_CALLABLE_EXPORTS:
            continue
        value = getattr(hooks, name)
        assert callable(value), f"{name} should be callable"


@pytest.mark.api
def test_api_hooks_session_context_defaults() -> None:
    from myrm_agent_harness.api.hooks import (
        get_event_logger,
        get_memory_manager,
        get_memory_runtime_budget,
        get_memory_runtime_injection,
        get_memory_runtime_injection_contract,
        get_terminal_errors,
    )

    assert get_memory_manager() is None
    assert get_memory_runtime_budget() is None
    assert get_memory_runtime_injection() is None
    assert get_memory_runtime_injection_contract()["states"] == ("applied", "not_applied")
    assert get_event_logger() is None
    assert get_terminal_errors() is not None


@pytest.mark.api
def test_api_hooks_background_registry_singleton() -> None:
    from myrm_agent_harness.api.hooks import get_background_registry

    first = get_background_registry()
    second = get_background_registry()
    assert first is second


@pytest.mark.api
def test_api_skills_parse_and_hash_roundtrip() -> None:
    from myrm_agent_harness.api.skills import compute_content_hash, parse_skill_frontmatter

    frontmatter = parse_skill_frontmatter(_MINIMAL_SKILL_MD, "demo-skill")
    assert frontmatter.description.startswith("Demo skill")
    assert frontmatter.name == "demo-skill"

    digest = compute_content_hash(_MINIMAL_SKILL_MD)
    assert digest.startswith("sha256:")
    assert digest == compute_content_hash(_MINIMAL_SKILL_MD)


@pytest.mark.api
def test_api_skills_build_metadata_and_update_lock(tmp_path: Path) -> None:
    from myrm_agent_harness.api.skills import (
        build_skill_metadata,
        parse_skill_frontmatter,
        update_frontmatter_evolution_lock,
    )
    from myrm_agent_harness.backends.skills.types import SkillTrust

    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(_MINIMAL_SKILL_MD, encoding="utf-8")

    frontmatter = parse_skill_frontmatter(_MINIMAL_SKILL_MD, "demo-skill")
    metadata = build_skill_metadata(
        skill_name="demo-skill",
        frontmatter=frontmatter,
        storage_path=str(tmp_path),
        content=_MINIMAL_SKILL_MD,
        trust=SkillTrust.TRUSTED,
    )
    assert metadata.name == "demo-skill"

    update_frontmatter_evolution_lock(skill_md, locked=True)
    updated = skill_md.read_text(encoding="utf-8")
    assert "evolution_locked: true" in updated


@pytest.mark.api
def test_api_skills_metadata_error_on_invalid_frontmatter() -> None:
    from myrm_agent_harness.api.skills import SkillMetadataError, parse_skill_frontmatter

    with pytest.raises(SkillMetadataError):
        parse_skill_frontmatter("---\nname: broken\n---\n", "broken")
