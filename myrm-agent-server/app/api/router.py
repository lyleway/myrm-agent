from fastapi import APIRouter

from app.api.agents import agent as user_agent
from app.api.agents import (
    agent_extras,
    agent_history,
    agent_portability,
    ai_build,
    fleet_overview,
    general_agent,
    generate_prompt,
    openapi_services,
    profile_audit,
    providers,
    readiness,
    recovery,
    subagent_presets,
    subagents,
    suggestions,
    templates,
)
from app.api.api_keys import router as api_keys_router
from app.api.approvals import router as approvals_router
from app.api.artifact_apps import router as artifact_apps_router
from app.api.audit.bash_router import router as audit_router
from app.api.background_tasks.router import router as background_tasks_router
from app.api.batch_directory import router as batch_directory_router
from app.api.browser_domain_skills import router as browser_domain_skills_router
from app.api.browser_recording import router as browser_recording_router
from app.api.browser_sessions import router as browser_sessions_router
from app.api.budget import budget_router
from app.api.chats import router as chat_router
from app.api.chats.chat.share import public_router as chat_share_public_router
from app.api.checkpoint import router as checkpoint_router
from app.api.client_logs import router as client_logs_router
from app.api.commerce.spending_router import router as commerce_spending_router
from app.api.companion.doctor_router import router as companion_doctor_router
from app.api.companion.router import router as companion_router
from app.api.compounding_playbook import router as compounding_playbook_router
from app.api.config.router import router as config_router
from app.api.connect.router import router as connect_router
from app.api.context.router import router as context_bundle_router
from app.api.credentials.router import router as credentials_router
from app.api.cron.routes import router as cron_router
from app.api.datasets import router as datasets_router
from app.api.dev_ports import router as dev_ports_router
from app.api.eval.router import router as eval_router
from app.api.extension import router as extension_router
from app.api.extension import ws_router as extension_ws_router
from app.api.external_agents import router as external_agents_router
from app.api.faq import router as faq_router
from app.api.features.router import router as features_router
from app.api.files.artifact_share_api import (
    public_router as artifact_share_public_router,
)
from app.api.files.router import router as files_router
from app.api.files.vault_proxy import router as vault_proxy_router
from app.api.goals.router import router as goals_router
from app.api.health.router import router as health_router
from app.api.instance_archive.router import router as instance_archive_router
from app.api.integrations import router as integrations_router
from app.api.kanban.pipeline_router import pipeline_router as kanban_pipeline_router
from app.api.kanban.router import router as kanban_router
from app.api.media import media_router
from app.api.memory.router import router as memory_router
from app.api.migration.discovery import router as migration_discovery_router
from app.api.migration.upload import router as migration_upload_router
from app.api.notifications.router import router as notifications_router
from app.api.ops.router import router as ops_router
from app.api.plugins import export_router as plugins_export_router
from app.api.plugins import import_router as plugins_import_router
from app.api.presentation import router as presentation_router
from app.api.progression import router as progression_router
from app.api.projects import router as project_router
from app.api.providers import provider_balance_router
from app.api.remote_access.router import router as remote_access_router
from app.api.risk.router import router as risk_router
from app.api.runs import router as runs_router
from app.api.security.allowlist import router as allowlist_router
from app.api.security.estop import router as security_estop_router
from app.api.security.generate import router as security_generate_router
from app.api.security.managed_policy import router as security_managed_policy_router
from app.api.security.profiles import router as security_profiles_router
from app.api.security.router import router as security_dashboard_router
from app.api.security.vault import router as vault_router
from app.api.security.vault_credentials import router as vault_credentials_router
from app.api.security.workspace_trust import router as workspace_trust_router
from app.api.self_evolution import router as self_evolution_router
from app.api.session_map import router as session_map_router
from app.api.session_worktrees import router as session_worktrees_router
from app.api.skill_optimization import router as skill_optimization_router
from app.api.skills import router as skills_router
from app.api.skills.evolution import router as evolution_router
from app.api.skills.growth import router as skill_growth_router
from app.api.skills.migrations import router as migrations_router
from app.api.spreadsheet import router as spreadsheet_router
from app.api.ssh_vault.router import router as ssh_vault_router
from app.api.statistics import build_statistics_router
from app.api.stt.router import router as stt_router
from app.api.stt.ws_stream import router as stt_ws_router
from app.api.system.router import router as system_router
from app.api.system.shutdown import router as system_shutdown_router
from app.api.system_assistant import router as system_assistant_router
from app.api.tasks.router import router as tasks_router
from app.api.terminal import router as terminal_router
from app.api.theme.router import router as theme_router
from app.api.tts.router import router as tts_router
from app.api.voice.gemini_live import router as voice_gemini_live_router
from app.api.voice.realtime import router as voice_realtime_router
from app.api.voice.ws_session import router as voice_ws_router
from app.api.web_push.router import router as web_push_router
from app.api.webhook.routes import router as lifecycle_webhook_router
from app.api.widget_storage import router as widget_storage_router
from app.api.wiki import router as wiki_router
from app.api.workbench import workbench_router
from app.api.workflow_templates import router as workflow_templates_router
from app.api.workspace.router import router as workspace_router
from app.config.deploy_mode import is_local_mode

api_router = APIRouter()

# First-screen routers: every router the main screen calls while it loads (captured from the real frontend, listed in
# tests/startup/first_screen_requests.txt). FastAPI matches included routers in registration order and builds the
# route state of every router a request has to walk past, so these come before all others; the rest of the table is built
# after the screen has loaded (app.server.lifespan.route_warmup). A router the first screen does not call goes below this
# block; tests/startup/test_route_table_order.py pins it.
api_router.include_router(health_router, prefix="/health", tags=["health"])
api_router.include_router(security_managed_policy_router, tags=["security"])
api_router.include_router(security_estop_router, tags=["security"])
api_router.include_router(features_router, prefix="/features", tags=["features"])
api_router.include_router(progression_router, prefix="/progression", tags=["progression"])
api_router.include_router(notifications_router)
# 本地模式：事件通知（SSE）
if is_local_mode():
    from app.api.events import router as events_router

    api_router.include_router(events_router, tags=["events"])
api_router.include_router(general_agent.router, prefix="/agents", tags=["agents"])
api_router.include_router(templates.router, prefix="/agents", tags=["agents"])
api_router.include_router(user_agent.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(goals_router)
api_router.include_router(approvals_router)
api_router.include_router(chat_router, prefix="/chats", tags=["chats"])
api_router.include_router(subagents.router, prefix="/chats", tags=["subagents"])
api_router.include_router(project_router, prefix="/projects", tags=["projects"])
api_router.include_router(skills_router, prefix="/skills", tags=["skills"])
api_router.include_router(config_router, prefix="/config", tags=["config"])
api_router.include_router(build_statistics_router(), prefix="/statistics", tags=["statistics"])
api_router.include_router(budget_router, prefix="/budget", tags=["budget"])
api_router.include_router(migration_discovery_router, tags=["migration"])
api_router.include_router(memory_router, prefix="/memory", tags=["memory"])
api_router.include_router(extension_router, tags=["extension"])
api_router.include_router(dev_ports_router, prefix="/dev-ports", tags=["dev-ports"])
api_router.include_router(background_tasks_router, prefix="/background-tasks", tags=["background-tasks"])
api_router.include_router(tasks_router, prefix="/tasks", tags=["tasks"])
api_router.include_router(cron_router, prefix="/cron", tags=["cron"])
api_router.include_router(integrations_router, prefix="/integrations", tags=["integrations"])
api_router.include_router(instance_archive_router, prefix="/instance-archive", tags=["instance-archive"])
api_router.include_router(workspace_router, prefix="/workspace", tags=["workspace"])


# AI Agents

api_router.include_router(web_push_router)
api_router.include_router(subagent_presets.router, prefix="/agents", tags=["agents"])
api_router.include_router(suggestions.router, prefix="/agents", tags=["agents"])
api_router.include_router(generate_prompt.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(ai_build.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(agent_extras.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(agent_portability.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(agent_history.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(providers.router, prefix="/user-agents/providers", tags=["user-agents"])

api_router.include_router(fleet_overview.router, prefix="/agents", tags=["agents"])
api_router.include_router(openapi_services.router, prefix="/agents", tags=["agents"])
api_router.include_router(profile_audit.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(readiness.router, prefix="/user-agents", tags=["user-agents"])
api_router.include_router(recovery.router, tags=["user-agents"])
api_router.include_router(external_agents_router, prefix="/external-agents", tags=["external-agents"])


# 核心业务
api_router.include_router(files_router, prefix="/files", tags=["files"])
api_router.include_router(theme_router)
api_router.include_router(
    artifact_share_public_router,
    prefix="/public/artifact-share",
    tags=["public-artifact-share"],
)
api_router.include_router(
    chat_share_public_router,
    prefix="/public/chat-share",
    tags=["public-chat-share"],
)
api_router.include_router(vault_proxy_router, prefix="/files", tags=["files"])
api_router.include_router(ssh_vault_router, prefix="", tags=["ssh-vault"])
api_router.include_router(browser_domain_skills_router, prefix="/browser", tags=["browser-domain-skills"])
api_router.include_router(browser_recording_router, prefix="/browser", tags=["browser-recording"])
api_router.include_router(browser_sessions_router, prefix="/browser", tags=["browser-sessions"])
api_router.include_router(skill_growth_router, tags=["skill-growth"])
api_router.include_router(evolution_router, tags=["evolution"])
api_router.include_router(migration_upload_router, tags=["migration"])
api_router.include_router(migrations_router, tags=["migrations"])
api_router.include_router(skill_optimization_router, tags=["skill-optimization"])
api_router.include_router(batch_directory_router, tags=["batch-directories"])
api_router.include_router(credentials_router, prefix="/credentials", tags=["credentials"])
api_router.include_router(context_bundle_router, tags=["context-bundle"])
api_router.include_router(wiki_router, prefix="/wiki", tags=["wiki"])
api_router.include_router(faq_router, prefix="/faq", tags=["faq"])
api_router.include_router(widget_storage_router, tags=["widget-storage"])
api_router.include_router(artifact_apps_router, tags=["artifact-apps"])
api_router.include_router(kanban_router)
api_router.include_router(kanban_pipeline_router)

api_router.include_router(runs_router)
api_router.include_router(eval_router, tags=["eval"])
api_router.include_router(commerce_spending_router)

api_router.include_router(datasets_router, prefix="/datasets", tags=["datasets"])
api_router.include_router(lifecycle_webhook_router, tags=["lifecycle-webhooks"])
api_router.include_router(self_evolution_router, prefix="/self-evolution", tags=["self-evolution"])
api_router.include_router(system_assistant_router, prefix="/system-assistant", tags=["system-assistant"])
api_router.include_router(presentation_router, prefix="/presentation", tags=["presentation"])
api_router.include_router(spreadsheet_router, prefix="/spreadsheet", tags=["spreadsheet"])
api_router.include_router(session_map_router, prefix="/session-map", tags=["session-map"])
api_router.include_router(workbench_router, prefix="/workbench", tags=["workbench"])
api_router.include_router(terminal_router, prefix="/terminal", tags=["terminal"])
api_router.include_router(session_worktrees_router, prefix="/session-worktrees", tags=["session-worktrees"])

# Channels - webhook routes are dynamically registered via init_channel_routes() in main.py

if is_local_mode():
    from app.api.channels.bitable_copilot_router import (
        router as channels_bitable_copilot_router,
    )
    from app.api.channels.data_plane import router as channels_data_plane_router
    from app.api.channels.feishu_register import router as feishu_register_router
    from app.api.channels.instances import router as channels_instances_router
    from app.api.channels.instances_credentials import (
        router as channels_instances_credentials_router,
    )
    from app.api.channels.login import router as channels_login_router
    from app.api.channels.router import router as channels_manage_router
    from app.api.channels.test_connections import router as channels_test_router
    from app.api.channels.topics import router as channels_topics_router
    from app.api.channels.wechat import router as channels_wechat_router
    from app.api.channels.wechat_official import (
        router as channels_wechat_official_router,
    )

    api_router.include_router(channels_login_router, prefix="/channels", tags=["channels"])
    api_router.include_router(channels_manage_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(channels_test_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(channels_wechat_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(channels_wechat_official_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(feishu_register_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(channels_instances_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(
        channels_instances_credentials_router,
        prefix="/channels/manage",
        tags=["channels"],
    )
    api_router.include_router(channels_data_plane_router, prefix="/channels/manage", tags=["channels"])
    api_router.include_router(channels_bitable_copilot_router, tags=["channels"])
    api_router.include_router(channels_topics_router, prefix="/channels/manage", tags=["channels"])


# Provider Live Balance & Quotas
api_router.include_router(provider_balance_router, tags=["provider-balance"])


# Agent Plugins (Agent Plugins 1.0.0 import / expert export)
api_router.include_router(plugins_import_router, prefix="/plugins", tags=["plugins"])
api_router.include_router(plugins_export_router, prefix="/plugins", tags=["plugins"])

# 集成与基础设施
api_router.include_router(connect_router, tags=["connect"])
api_router.include_router(allowlist_router, prefix="/security/allowlist", tags=["security"])
api_router.include_router(workspace_trust_router, prefix="/security/workspace-trust", tags=["security"])
api_router.include_router(security_dashboard_router, tags=["security"])
api_router.include_router(security_generate_router, tags=["security"])
api_router.include_router(security_profiles_router, tags=["security"])
api_router.include_router(vault_router, prefix="/security", tags=["security"])
api_router.include_router(vault_credentials_router, prefix="/security", tags=["security"])
api_router.include_router(risk_router, prefix="/risk", tags=["risk"])
api_router.include_router(audit_router, tags=["audit"])
api_router.include_router(ops_router)
api_router.include_router(checkpoint_router, tags=["checkpoint"])
api_router.include_router(stt_router, prefix="/stt", tags=["stt"])
api_router.include_router(stt_ws_router, prefix="/ws/stt", tags=["stt"])
api_router.include_router(tts_router, prefix="/tts", tags=["tts"])
api_router.include_router(voice_ws_router, prefix="/ws/voice", tags=["voice"])
api_router.include_router(voice_realtime_router, prefix="/voice", tags=["voice"])
api_router.include_router(voice_gemini_live_router, prefix="/voice", tags=["voice"])
api_router.include_router(system_router, prefix="/system", tags=["system"])
api_router.include_router(system_shutdown_router, prefix="/system", tags=["system"])
api_router.include_router(remote_access_router, prefix="/remote-access", tags=["remote-access"])

api_router.include_router(api_keys_router)
api_router.include_router(companion_router, prefix="/companion", tags=["companion"])
api_router.include_router(companion_doctor_router, prefix="/companion", tags=["companion"])
api_router.include_router(compounding_playbook_router, tags=["compounding-playbook"])
api_router.include_router(workflow_templates_router, tags=["workflow-templates"])
api_router.include_router(media_router, prefix="/media", tags=["media"])
api_router.include_router(client_logs_router, tags=["logs"])

api_router.include_router(extension_ws_router, prefix="/ws", tags=["extension"])
