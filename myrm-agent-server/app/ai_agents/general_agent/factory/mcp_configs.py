"""[INPUT]
- app.ai_agents.general_agent.agent::GeneralAgent (POS: 通用 Agent 核心实现。管理 Agent 初始化与流式执行， 工具创建委托给 ToolSetupMixin，资源释放委托给 AgentLifecycleMixin。)
- app.core.types::MCPServerConfig (POS: Core types package)
- app.services.agent.mcp_runtime_prepare::prepare_mcp_configs_for_runtime (POS: Server business layer. Shared by GeneralAgent factory build and catalog capability hot reload.)
- app.ai_agents.general_agent.mcp_vault_handler::build_mcp_vault_handler (POS: Server-layer bridge between MCP oversized-output callback (harness) and ArtifactVault (harness).)
- app.services.agent.backends.mcp_elicitation_handler::build_mcp_elicitation_handler (POS: Bridges MCP protocol-level elicitation to the product's approval UI. One handler per MCP server config, shared across sessions.)

[OUTPUT]
- prepare_run_mcp_configs: the MCP configs one run connects with

[POS]
装配阶段：把会话的 MCP 配置补齐为本次运行实际连接的配置（密钥与 OAuth、超大结果转存、征询回调）；只被 factory 包内部调用。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent
    from app.core.types import MCPServerConfig

logger = logging.getLogger(__name__)


async def prepare_run_mcp_configs(
    agent_wrapper: GeneralAgent,
    *,
    chat_id: str,
    workspace_root: str | None,
) -> list[MCPServerConfig] | None:
    """The agent's MCP configs with secrets, OAuth, the oversized-result vault and the elicitation handler attached.

    A failed secret or OAuth preparation keeps the configs as they were: the servers that need them then fail on their
    own, and the other servers still connect.
    """
    configs = agent_wrapper.mcp_config
    if configs and agent_wrapper.agent_id:
        try:
            from app.services.agent.mcp_runtime_prepare import prepare_mcp_configs_for_runtime

            configs = await prepare_mcp_configs_for_runtime(agent_wrapper.agent_id, configs)
        except Exception as e:
            logger.warning("Failed to prepare MCP configs for agent %s: %s", agent_wrapper.agent_id, e)

    if not configs:
        return configs

    if workspace_root:
        from app.ai_agents.general_agent.mcp_vault_handler import build_mcp_vault_handler

        vault_handler = build_mcp_vault_handler(workspace_root)
        configs = [cfg.model_copy(update={"oversized_result_handler": vault_handler}) for cfg in configs]

    from app.services.agent.backends.mcp_elicitation_handler import build_mcp_elicitation_handler

    elicitation_handler = build_mcp_elicitation_handler(agent_id=agent_wrapper.agent_id or "default", chat_id=chat_id)
    return [cfg.model_copy(update={"elicitation_handler": elicitation_handler}) for cfg in configs]
