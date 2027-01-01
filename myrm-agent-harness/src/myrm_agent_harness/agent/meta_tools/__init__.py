"""Agent meta-tools module — tools depending on Agent framework infrastructure.

[INPUT]
- bash::create_bash_code_execute_tool (POS: Bash 代码执行工具创建函数)
- file_ops::create_file_read_tool, create_file_write_tool, create_file_edit_tool (POS: 文件操作工具创建函数)
- file_search::create_glob_tool, create_grep_tool (POS: 文件搜索工具创建函数)
- skills.select::create_select_skill_tool (POS: 技能选择工具创建函数)
- skills.market::create_skill_market_tool (POS: 外部技能市场工具创建函数)
- skills.manage::create_skill_manage_tool (POS: 技能管理工具创建函数)
- spawn_subagent::create_delegate_task_tool, create_subagent_control_tool (POS: Subagent 委派与控制 LLM 工具)
- agent.skills.mcp.skill_set::McpSkillSet, NO_MCP_SKILLS (POS: the MCP skills one agent can call from a script)
[OUTPUT]
- get_meta_tools: 获取所有元工具的函数(含自适应技能搜索逻辑)
- 各个工具的 create_xxx_tool 工厂函数
- L1_CATALOG_MAX_TOKENS: L1 目录 token 预算（定义于 agent.skills.runtime.catalog_display）

[POS]
Agent meta-tools module. Provides tools that depend on Agent framework infrastructure:
Bash, File Ops, File Search, and Skill system.

"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import create_bash_code_execute_tool
    from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import create_bash_process_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool
    from myrm_agent_harness.agent.meta_tools.file_search.glob_tool import create_glob_tool
    from myrm_agent_harness.agent.meta_tools.file_search.grep_tool import create_grep_tool
    from myrm_agent_harness.agent.meta_tools.skills.manage import create_skill_manage_tool
    from myrm_agent_harness.agent.meta_tools.skills.market import create_skill_market_tool
    from myrm_agent_harness.agent.meta_tools.skills.select import create_select_skill_tool
    from myrm_agent_harness.agent.meta_tools.spawn_subagent import (
        create_delegate_task_tool,
        create_subagent_control_tool,
    )
    from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
    from myrm_agent_harness.agent.skills.runtime.catalog_display import L1_CATALOG_MAX_TOKENS
    from myrm_agent_harness.agent.tool_management.registry import ToolRegistry
    from myrm_agent_harness.backends.skills.protocols import SkillBackend
    from myrm_agent_harness.backends.skills.types import SkillInstance, SkillMetadata

_EXPORTS: dict[str, tuple[str, str]] = {
    "L1_CATALOG_MAX_TOKENS": ("myrm_agent_harness.agent.skills.runtime.catalog_display", "L1_CATALOG_MAX_TOKENS"),
    "create_bash_code_execute_tool": (
        "myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool",
        "create_bash_code_execute_tool",
    ),
    "create_bash_process_tool": (
        "myrm_agent_harness.agent.meta_tools.bash.bash_process_tools",
        "create_bash_process_tool",
    ),
    "create_delegate_task_tool": ("myrm_agent_harness.agent.meta_tools.spawn_subagent", "create_delegate_task_tool"),
    "create_file_edit_tool": (
        "myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool",
        "create_file_edit_tool",
    ),
    "create_file_read_tool": (
        "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool",
        "create_file_read_tool",
    ),
    "create_file_write_tool": (
        "myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool",
        "create_file_write_tool",
    ),
    "create_glob_tool": ("myrm_agent_harness.agent.meta_tools.file_search.glob_tool", "create_glob_tool"),
    "create_grep_tool": ("myrm_agent_harness.agent.meta_tools.file_search.grep_tool", "create_grep_tool"),
    "create_select_skill_tool": ("myrm_agent_harness.agent.meta_tools.skills.select", "create_select_skill_tool"),
    "create_skill_manage_tool": ("myrm_agent_harness.agent.meta_tools.skills.manage", "create_skill_manage_tool"),
    "create_skill_market_tool": ("myrm_agent_harness.agent.meta_tools.skills.market", "create_skill_market_tool"),
    "create_subagent_control_tool": (
        "myrm_agent_harness.agent.meta_tools.spawn_subagent",
        "create_subagent_control_tool",
    ),
}


def get_meta_tools(
    skills: list[SkillMetadata],
    skill_backend: SkillBackend | None = None,
    skill_env_map: dict[str, dict[str, str]] | None = None,
    skill_configs: dict[str, dict[str, object]] | None = None,
    global_env: dict[str, str] | None = None,
    registry: ToolRegistry | None = None,
    file_access_mode: FileAccessMode = FileAccessMode.FULL,
    enable_shell_tools: bool = True,
    available_tool_names: frozenset[str] | None = None,
    available_tool_groups: frozenset[str] | None = None,
    skill_instances: dict[str, SkillInstance] | None = None,
    locale: str | None = None,
    mcp_skills: McpSkillSet | None = None,
) -> list[BaseTool]:
    """获取元工具列表

    返回所有元工具,用于 create_agent 时传入 tools 参数.

    **双层技能注入策略**:
    - 若提供非空 `skill_configs`:显式 `is_core` 标志优先, 未显式配置的技能仅在自身 `always=True` 时内联.
      内联技能带完整描述, 其余外围技能在目录中以名称清单列出(可按名称直接选择), 能力检索走搜索工具.
    - 若未提供或为空 (`None` 与 `{}` 同义):所有技能按 `always` 优先、名称排序在 token 预算内内联, 放不下的同样以名称清单列出.
    - available=False 的技能不内联(不浪费名额)

    **搜索模式**: BM25 词法搜索（`skill_search_tool` 的提示词引导模型用英文关键词与同义词检索）。

    Skill tools extract user_id at runtime from RunnableConfig context
    (consistent with bash_code_execute_tool's session_id pattern).

    Args:
        skills: 可用的技能列表
        skill_backend: 技能后端(用于 skill_select_tool)
        registry: ToolRegistry（必填；skill_search_tool 由 SkillAgent 末尾 sync 注册）
        skill_env_map: Per-skill resolved env vars (skill_name -> env dict).
        skill_configs: Per-agent skill configurations (e.g., is_core).
        skill_instances: Per-skill resolved SkillInstance objects (skill_name -> instance).
        mcp_skills: The MCP skills a script run by the bash tool can import.
    Returns:
        元工具列表(根据技能情况动态组合)
    """
    import logging

    from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import create_bash_code_execute_tool
    from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import create_bash_process_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool
    from myrm_agent_harness.agent.meta_tools.file_search.glob_tool import create_glob_tool
    from myrm_agent_harness.agent.meta_tools.file_search.grep_tool import create_grep_tool
    from myrm_agent_harness.agent.meta_tools.skills.select import create_select_skill_tool
    from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS
    from myrm_agent_harness.agent.skills.runtime.catalog_display import resolve_catalog_display_skills
    from myrm_agent_harness.backends.skills.types import skill_visible_for_tools

    logger = logging.getLogger(__name__)
    resolved_mcp_skills = NO_MCP_SKILLS if mcp_skills is None else mcp_skills
    resolved_file_access = file_access_mode

    if registry is None:
        raise TypeError(
            "get_meta_tools requires a ToolRegistry instance; discoverable tools and "
            "skill_search_tool register exclusively via registry."
        )

    # --- Conditional skill filtering based on agent's tool capabilities ---
    if skills and (available_tool_names is not None or available_tool_groups is not None):
        _atn = available_tool_names or frozenset()
        _atg = available_tool_groups or frozenset()
        pre_count = len(skills)
        visible: list[SkillMetadata] = []
        hidden_names: list[str] = []
        for s in skills:
            if skill_visible_for_tools(s, _atn, _atg):
                visible.append(s)
            else:
                hidden_names.append(s.name)
        if hidden_names:
            logger.info(
                " Tool-based skill filtering: %d/%d skills hidden (tool_names=%d, tool_groups=%d)",
                len(hidden_names),
                len(skills),
                pre_count,
                len(_atn),
                len(_atg),
            )
            logger.debug(" Hidden skills: %s", hidden_names)
        skills = visible

    tools = []

    if skills and skill_backend is not None:
        catalog_resolution = resolve_catalog_display_skills(
            skills,
            skill_configs=skill_configs,
            available_tool_names=available_tool_names,
            available_tool_groups=available_tool_groups,
        )
        inline_skills = catalog_resolution.display_skills
        hidden_count = catalog_resolution.hidden_skill_count
        skill_select_tool = create_select_skill_tool(
            catalog_resolution.filtered_skills,
            skill_backend,
            skill_instances=skill_instances,
            locale=locale,
        )
        tools.append(skill_select_tool)
        if skill_configs:
            logger.info(
                " Per-Agent 认知负载控制已启用: %d 个内联 (Core) + %d 个按名称列出 (Peripheral)",
                len(inline_skills),
                hidden_count,
            )
        elif hidden_count > 0:
            logger.info(
                " skill_select_tool 已加载(%d 个模型可见技能内联, %d 个走 search)",
                len(inline_skills),
                hidden_count,
            )
        else:
            logger.info(
                " skill_select_tool 已加载(%d 个模型可见技能内联)",
                len(inline_skills),
            )
    else:
        if not skills:
            logger.info(" skill_select_tool 未加载(无可用技能)")
        else:
            logger.info(" skill_select_tool 未加载(skill_backend 未提供)")

    if resolved_file_access in (FileAccessMode.FULL, FileAccessMode.WORKSPACE_READ_ONLY):
        # Tool order is part of the cached prompt prefix: FULL keeps read, write, edit, glob, grep.
        can_write = resolved_file_access == FileAccessMode.FULL
        tools.append(create_file_read_tool(skills=skills, locale=locale))
        if can_write:
            tools.append(create_file_write_tool(skills=skills, locale=locale))
            tools.append(create_file_edit_tool(skills=skills, locale=locale))
        else:
            logger.info(" Workspace read-only file tools mounted (no write/edit)")
        tools.append(create_glob_tool(locale=locale))
        tools.append(create_grep_tool(locale=locale))
    elif resolved_file_access == FileAccessMode.SPILL_AND_UPLOADS:
        file_read_tool = create_file_read_tool(skills=skills, path_policy="evicted_uploaded", locale=locale)
        tools.append(file_read_tool)
        logger.info(" UECD read-only file_read_tool mounted (evicted + uploaded paths only)")
    else:
        logger.info("File tools disabled by caller configuration")

    if enable_shell_tools:
        bash_code_execute = create_bash_code_execute_tool(
            skills=skills,
            skill_env_map=skill_env_map,
            global_env=global_env,
            locale=locale,
            mcp_skills=resolved_mcp_skills,
        )
        tools.append(bash_code_execute)
        tools.append(create_bash_process_tool(locale=locale))
    else:
        logger.info("Bash tool disabled by caller configuration")

    # discover_capability_tool → skill_search_tool SSOT: SkillAgent calls sync_discover_capability_tool()
    # after all skills are registered.
    discoverable_skills = [s for s in skills if s.model_invocable] if skills else []
    if discoverable_skills:
        logger.info(
            " skill_search_tool deferred to sync_discover_capability_tool (可搜索技能: %d)",
            len(discoverable_skills),
        )
    else:
        logger.info(" skill_search_tool 未加载(无可搜索技能)")

    return tools


__all__ = [
    "L1_CATALOG_MAX_TOKENS",
    "FileAccessMode",
    "create_bash_code_execute_tool",
    "create_bash_process_tool",
    "create_delegate_task_tool",
    "create_file_edit_tool",
    "create_file_read_tool",
    "create_file_write_tool",
    "create_glob_tool",
    "create_grep_tool",
    "create_select_skill_tool",
    "create_skill_manage_tool",
    "create_skill_market_tool",
    "create_subagent_control_tool",
    "get_meta_tools",
]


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
