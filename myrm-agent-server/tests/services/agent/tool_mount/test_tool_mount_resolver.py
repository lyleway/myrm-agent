"""Tests for tool_mount.resolve_agent_mount and apply_ptc_meta_mount."""

from __future__ import annotations

from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode

from app.services.agent.profile.profile_resolver import resolve_builtin_tool_flags
from app.services.agent.tool_mount import (
    ExecutionSurface,
    apply_ptc_meta_mount,
    reaches_external_services,
    resolve_agent_mount,
)


class TestResolveAgentMount:
    def test_web_fast_disables_meta_file_and_shell(self) -> None:
        mounted = resolve_agent_mount(
            ExecutionSurface.WEB_FAST,
            resolve_builtin_tool_flags([]),
        )
        assert mounted["file_access_mode"] == FileAccessMode.SPILL_AND_UPLOADS
        assert mounted["enable_shell_tools"] is False

    def test_web_chat_forces_general_baseline(self) -> None:
        mounted = resolve_agent_mount(
            ExecutionSurface.WEB_CHAT,
            resolve_builtin_tool_flags(["web_search"]),
        )
        assert mounted["file_access_mode"] == FileAccessMode.FULL
        assert mounted["enable_shell_tools"] is True

    def test_web_fast_keeps_the_other_profile_flags(self) -> None:
        mounted = resolve_agent_mount(
            ExecutionSurface.WEB_FAST,
            resolve_builtin_tool_flags(["wiki", "planning"]),
        )
        assert mounted["file_access_mode"] == FileAccessMode.SPILL_AND_UPLOADS
        assert mounted["enable_wiki"] is True
        assert mounted["enable_planning"] is True

    def test_cron_restricted_via_tools_policy(self) -> None:
        from app.core.cron.adapters.tools_policy import (
            intersect_cron_enabled_builtin_tools,
            resolve_cron_runtime_tool_flags,
        )

        intersected = intersect_cron_enabled_builtin_tools(
            ["web_search", "memory"],
            ("file_ops",),
        )
        flags = resolve_cron_runtime_tool_flags(intersected, ("file_ops",))
        assert flags["file_access_mode"] == FileAccessMode.FULL
        assert flags["enable_shell_tools"] is False

    def test_cron_unrestricted_applies_baseline(self) -> None:
        mounted = resolve_agent_mount(
            ExecutionSurface.CRON,
            resolve_builtin_tool_flags(["web_search"]),
            cron_job_tools_allowed=None,
        )
        assert mounted["file_access_mode"] == FileAccessMode.FULL
        assert mounted["enable_shell_tools"] is True

    def test_web_chat_preserves_skill_market_and_manage_flags(self) -> None:
        mounted = resolve_agent_mount(
            ExecutionSurface.WEB_CHAT,
            resolve_builtin_tool_flags(["skill_market", "skill_manage"]),
        )
        assert mounted["enable_skill_market"] is True
        assert mounted["enable_skill_manage"] is True

    def test_cron_restricted_returns_profile_flags_unchanged(self) -> None:
        base = resolve_builtin_tool_flags(["web_search"])
        from app.services.agent.profile.profile_resolver import BuiltinToolFlags

        restricted = BuiltinToolFlags(
            **{
                **base,
                "file_access_mode": FileAccessMode.FULL,
                "enable_shell_tools": False,
            }
        )
        mounted = resolve_agent_mount(
            ExecutionSurface.CRON,
            restricted,
            cron_job_tools_allowed=("file_ops",),
        )
        assert mounted is restricted
        assert mounted["file_access_mode"] == FileAccessMode.FULL
        assert mounted["enable_shell_tools"] is False


class TestApplyPtcMetaMount:
    def test_ptc_forces_file_and_shell_when_shell_already_on(self) -> None:
        file_mode, shell = apply_ptc_meta_mount(FileAccessMode.NONE, True, has_external_services=True)
        assert file_mode == FileAccessMode.FULL
        assert shell is True

    def test_ptc_respects_explicit_shell_off(self) -> None:
        file_mode, shell = apply_ptc_meta_mount(FileAccessMode.FULL, False, has_external_services=True)
        assert file_mode == FileAccessMode.FULL
        assert shell is False

    def test_no_external_services_is_noop(self) -> None:
        file_mode, shell = apply_ptc_meta_mount(FileAccessMode.FULL, True, has_external_services=False)
        assert file_mode == FileAccessMode.FULL
        assert shell is True

    def test_ptc_noop_when_file_and_shell_already_on(self) -> None:
        file_mode, shell = apply_ptc_meta_mount(FileAccessMode.FULL, True, has_external_services=True)
        assert file_mode == FileAccessMode.FULL
        assert shell is True

    def test_an_agent_with_only_an_openapi_service_gets_the_script_mount(self) -> None:
        file_mode, shell = apply_ptc_meta_mount(
            FileAccessMode.NONE,
            True,
            has_external_services=reaches_external_services(None, [{"name": "shop"}]),
        )
        assert file_mode == FileAccessMode.FULL
        assert shell is True


class TestReachesExternalServices:
    def test_an_agent_without_services_reaches_none(self) -> None:
        assert reaches_external_services(None, None) is False
        assert reaches_external_services([], []) is False

    def test_an_mcp_server_counts(self) -> None:
        assert reaches_external_services([{"name": "github"}], []) is True

    def test_an_openapi_service_counts_unless_it_is_switched_off(self) -> None:
        assert reaches_external_services(None, [{"name": "shop"}]) is True
        assert reaches_external_services(None, [{"name": "shop", "enabled": True}]) is True
        assert reaches_external_services(None, [{"name": "shop", "enabled": False}]) is False

    def test_one_enabled_service_among_disabled_ones_counts(self) -> None:
        services: list[dict[str, object]] = [
            {"name": "old", "enabled": False},
            {"name": "shop", "enabled": True},
        ]
        assert reaches_external_services(None, services) is True
