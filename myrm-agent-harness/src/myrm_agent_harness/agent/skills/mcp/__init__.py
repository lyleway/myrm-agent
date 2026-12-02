"""MCP Skills — Agent-layer MCP skill transformation.

将 MCP Tools 转换为 Agent 内部使用的 SkillMetadata。

MCP (Model Context Protocol) 是通用的工具提供能力，位于 toolkits/mcp/。
此模块负责将 MCP 提供的工具转换为 Agent 内部的技能表示。
子进程通过 Unix Socket IPC 回调 Agent 主进程调用 MCP 工具。
"""

from myrm_agent_harness.toolkits.mcp import MCPConfig

from .core_generator import MCPSkillGenerator
from .executor import SkillExecutionContext, SkillExecutor
from .ipc_endpoint import mcp_ipc_endpoint
from .ipc_proxy import MCPIPCServer
from .ipc_types import CallerScope, IPCCallContext, IPCEndpoint, get_ipc_call_context
from .proxy_service import MCPSkillProxyService
from .result_parsing import parse_mcp_result
from .skill_set import NO_MCP_SKILLS, McpSkillSet, active_mcp_skills

__all__ = [
    "CallerScope",
    "NO_MCP_SKILLS",
    "IPCCallContext",
    "IPCEndpoint",
    "MCPConfig",
    "MCPIPCServer",
    "MCPSkillGenerator",
    "MCPSkillProxyService",
    "McpSkillSet",
    "SkillExecutionContext",
    "SkillExecutor",
    "active_mcp_skills",
    "get_ipc_call_context",
    "mcp_ipc_endpoint",
    "parse_mcp_result",
]
