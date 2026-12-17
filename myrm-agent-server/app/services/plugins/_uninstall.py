"""Plugin uninstallation and installed-plugins listing (business layer).

Handles full 3-dimensional capability eviction when uninstalling plugins:
1. MCP servers and Agent binding revocation.
2. Cron jobs cascade: an active job whose name or prompt mentions the plugin name or one of its server names is
   paused, never deleted (case-insensitive; an ASCII name counts only as a whole word, a name with non-ASCII
   characters counts as a substring). The link is only a name match, so the job and its run history stay and the
   paused job names are returned for the user to review.
3. Physical bundle and data directory removal.

[INPUT]
- app.services.config.service::config_service (POS: persisted MCP server records.)
- app.core.skills.store.evolution_store (POS: skills database path.)
- app.core.cron.adapters.setup::get_cron_manager (POS: app-layer assembly of the framework cron manager.)
- myrm_agent_harness.toolkits.cron.types::CronJobPatch, JobStatus (POS: cron job domain types.)
- ._mcp_persist (POS: MCP config queries and agent unbinding.)
- ._plugin_files (POS: safe plugin name check and directory removal.)

[OUTPUT]
- list_installed_plugins: query and group installed plugins by provenance.
- uninstall_plugin: perform 3-dimensional capability eviction for a plugin.

[POS]
Clean teardown module for Agent Plugins, maintaining lifecycle separation
from the installation orchestration pipeline.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

__all__ = [
    "list_installed_plugins",
    "uninstall_plugin",
]


def _compile_name_matcher(plugin_name: str, server_names: list[str]) -> re.Pattern[str]:
    """One case-insensitive pattern for the plugin name and its server names.

    A job is tied to a plugin only by the names it mentions, so a server called ``ai`` must not match "Email triage"
    or "Daily weather digest": an ASCII name matches only as a whole word. A name with non-ASCII characters has no
    word boundary to check (Chinese is not space-delimited) and matches as a substring. ``plugin_name`` is a
    validated non-empty name; an empty server name is dropped because an empty alternative would match every job.
    """
    names = sorted({plugin_name, *server_names} - {""})
    parts = [re.escape(n) if not n.isascii() else rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])" for n in names]
    return re.compile("|".join(parts), re.IGNORECASE)


async def list_installed_plugins() -> list[dict[str, object]]:
    """Return imported plugins grouped by their provenance ``extra_params.plugin_name``.

    Only servers imported through this service carry the plugin marker;
    user-configured servers are not listed here.
    """
    from app.services.config.service import config_service

    from ._mcp_persist import _load_persisted_mcp_configs

    entries = await _load_persisted_mcp_configs(config_service)
    by_plugin: dict[str, list[dict[str, object]]] = {}
    for cfg in entries:
        name = str(cfg.get("name", "")).strip()
        extra = cfg.get("extra_params")
        plugin_name = None
        if isinstance(extra, dict):
            raw = extra.get("plugin_name")
            if isinstance(raw, str) and raw:
                plugin_name = raw
        if not plugin_name or not name:
            continue
        by_plugin.setdefault(plugin_name, []).append(
            {
                "name": name,
                "enabled": False if cfg.get("enabled") is not True else True,
                "capabilities": cfg.get("capabilities", []),
            }
        )

    result_list: list[dict[str, object]] = []
    for plugin_name, server_infos in sorted(by_plugin.items()):
        all_caps: set[str] = set()
        for item in server_infos:
            caps = item.get("capabilities")
            if isinstance(caps, list):
                all_caps.update(str(c) for c in caps)
        result_list.append(
            {
                "name": plugin_name,
                "servers": sorted(str(item["name"]) for item in server_infos),
                "server_meta": sorted(
                    server_infos,
                    key=lambda item: str(item["name"]),
                ),
                "has_bundled_files": _plugin_dir_exists(plugin_name),
                "capabilities": sorted(all_caps),
            }
        )
    return result_list


def _plugin_dir_exists(plugin_name: str) -> bool:
    """True when the plugin's bundled-file directory exists on disk."""
    try:
        from app.core.skills.store.evolution_store import (
            get_evolution_skill_store_db_path,
        )

        from ._plugin_files import is_safe_plugin_name, plugin_dir_exists

        if not is_safe_plugin_name(plugin_name):
            return False
        data_dir = get_evolution_skill_store_db_path().parent
        return plugin_dir_exists(data_dir, plugin_name)
    except Exception as exc:  # defensive: listing must never fail on lookup
        logger.warning("Failed to check plugin dir for '%s': %s", plugin_name, exc)
        return False


async def uninstall_plugin(plugin_name: str) -> dict[str, object]:
    """Uninstall a plugin: remove its MCP servers, agent bindings, and files, and pause the cron jobs that mention it.

    Performs complete 3-Dimensional Runtime Capability Eviction:
    1. MCP Server process/config teardown & Agent binding revocation
    2. Cron jobs cascade: an active job whose name or prompt mentions the plugin name or one of its server names is
       paused, never deleted (see ``_compile_name_matcher`` for what counts as a mention); the paused job names are
       returned as ``paused_cron_jobs``
    3. Physical bundle & data directory removal + audit log

    The safety records of a server's tools live with the agent that routed them, so there is no process-wide
    registry to clear.
    """
    from ._plugin_files import is_safe_plugin_name

    if not is_safe_plugin_name(plugin_name):
        logger.warning("Refusing to uninstall plugin with unsafe name %r", plugin_name)
        return {
            "plugin_name": plugin_name,
            "removed_servers": 0,
            "unbound_agents": 0,
            "paused_cron_jobs": [],
            "removed_files": False,
        }

    from ._mcp_persist import (
        _remove_plugin_mcp_servers,
        _unbind_plugin_from_agents,
    )

    installed = await list_installed_plugins()
    server_names: list[str] = []
    for item in installed:
        if item["name"] == plugin_name:
            servers = item["servers"]
            server_names = [str(s) for s in servers] if isinstance(servers, list) else []
            break

    # D1: MCP Servers removal and Agent unbinding
    removed_servers = await _remove_plugin_mcp_servers(plugin_name)
    unbound_agents = await _unbind_plugin_from_agents(server_names)

    # D2: Cron jobs that mention the plugin are paused, not deleted: the link is a name match, and a deleted job
    # takes its run history with it. The names are collected as each job is paused, so a failure midway still
    # reports the jobs that were stopped.
    paused_cron_jobs: list[str] = []
    try:
        from myrm_agent_harness.toolkits.cron.types import CronJobPatch, JobStatus

        from app.core.cron.adapters.setup import get_cron_manager

        mgr = get_cron_manager()
        all_jobs = await mgr.list_jobs(limit=200)
        matcher = _compile_name_matcher(plugin_name, server_names)

        for job in all_jobs:
            if job.status != JobStatus.ACTIVE:
                continue
            if matcher.search(job.name) is None and matcher.search(job.prompt or "") is None:
                continue
            await mgr.update_job(job.id, CronJobPatch(status=JobStatus.PAUSED))
            paused_cron_jobs.append(job.name)
    except Exception as exc:
        logger.warning("Failed to cascade-clean cron jobs for '%s': %s", plugin_name, exc)

    # D3: Physical files removal
    removed_files = False
    try:
        from app.core.skills.store.evolution_store import (
            get_evolution_skill_store_db_path,
        )

        from ._plugin_files import remove_plugin_files

        data_dir = get_evolution_skill_store_db_path().parent
        removed_files = remove_plugin_files(plugin_name, data_dir)
    except Exception as exc:
        logger.warning("Failed to remove plugin files for '%s': %s", plugin_name, exc)

    logger.info(
        "Plugin %s evicted: %d servers, %d agents unbound, %d cron paused, files=%s",
        plugin_name,
        removed_servers,
        unbound_agents,
        len(paused_cron_jobs),
        removed_files,
    )

    return {
        "plugin_name": plugin_name,
        "removed_servers": removed_servers,
        "unbound_agents": unbound_agents,
        "paused_cron_jobs": paused_cron_jobs,
        "removed_files": removed_files,
    }
