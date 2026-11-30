"""PTC 执行器

负责 PTC（Programmatic Tool Calling）检测、代码预处理和执行准备。

核心职责：
1. 检测命令（内联 Python）或保存脚本中是否包含 PTC 调用（skills.xxx 或 tools.xxx）
2. 获取技能的 MCP 配置
3. 将 IPC 客户端代码注入到用户代码（或保存脚本的启动器）中
4. 返回预处理后的代码供 executor 执行

[INPUT]
- agent.skills.mcp.ipc_types::IPCEndpoint (POS: what the generated client needs to reach one IPC server)
- agent.skills.mcp.skill_set::McpSkillSet (POS: the MCP skills one agent can call from a script)
- agent.skills.mcp.tool_name_utils::build_tool_name_map (POS: canonical MCP tool names → Python identifiers)
- toolkits.code_execution::MCPConfigItem (POS: Code execution toolkit entry point. Aggregates execution configuration, executor implementations, workspace management, and factory functions for the Agent-in-Sandbox architecture.)
- toolkits.code_execution.python_extractor::SKILL_IMPORT_RE, TOOLS_IMPORT_RE, detect_ptc_imports (POS: Python text helpers of the skill executor, the bash tool's guards and the execution syntax pre-check)
- toolkits.code_execution.python_program::extract_python_from_bash (POS: Reader that decides which commands the bash tool hands to Python)
- toolkits.code_execution.saved_script::SavedScript (POS: A workspace script that ``python file.py`` would run; builds its in-process launcher)
- utils.python_parse::PYTHON_PARSE_ERRORS (POS: Python parse error tuple for AST fallback)

[OUTPUT]
- SkillExecutionContext: class — Skill Execution Context
- SkillExecutor: class — Skill Executor

[POS]
Provides SkillExecutionContext, SkillExecutor. One executor serves one agent: it finds the skills a script imports in
that agent's ``McpSkillSet``, so a script can only be prepared against skills its own agent has.
"""

import ast
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass

from myrm_agent_harness.agent.skills.mcp.ipc_types import IPCEndpoint
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.agent.skills.mcp.tool_name_utils import build_tool_name_map
from myrm_agent_harness.toolkits.code_execution import MCPConfigItem
from myrm_agent_harness.toolkits.code_execution.python_extractor import (
    SKILL_IMPORT_RE,
    TOOLS_IMPORT_RE,
    detect_ptc_imports,
)
from myrm_agent_harness.toolkits.code_execution.saved_script import SavedScript
from myrm_agent_harness.utils.python_parse import PYTHON_PARSE_ERRORS

logger = logging.getLogger(__name__)

# 用于重写缺少 skills. 前缀的 import 语句
# 匹配 "from xxx_skill import" 但不匹配 "from skills.xxx_skill import"
_BARE_SKILL_IMPORT_PATTERN = re.compile(r"from\s+([\w]+_skill)\s+import")


@dataclass
class SkillExecutionContext:
    """技能执行上下文

    包含技能执行所需的所有信息
    """

    is_skill: bool
    """是否是技能调用"""

    skill_name: str | None
    """技能名称"""

    mcp_config: list[MCPConfigItem] | None
    """MCP 配置"""

    original_code: str
    """原始代码"""

    prepared_code: str
    """预处理后的代码（包含 MCP 代理客户端）"""

    user_code: str
    """prepared_code 里客户端之后的部分（内联技能代码，或运行保存脚本的启动器）：包装脚本把它当作独立程序编译运行，行号以它的第一行为 1"""


class SkillExecutor:
    """技能执行器

    负责：
    1. 检测命令中是否包含技能调用
    2. 获取技能的 MCP 配置
    3. 将 MCP 代理客户端代码注入到用户代码中
    """

    def __init__(self, skills: McpSkillSet) -> None:
        """初始化技能执行器

        Args:
            skills: 这个执行器所属 Agent 的 MCP 技能；脚本导入的技能只在其中查找
        """
        self._skills = skills

    def prepare_for_execution(
        self,
        command: str,
        endpoint: IPCEndpoint,
    ) -> SkillExecutionContext:
        """准备代码执行

        检测命令中是否包含技能调用，如果是则：
        1. 提取 Python 代码
        2. 注入 MCP IPC 客户端代码（指向这次执行专属的服务端）
        3. 返回预处理后的代码

        Args:
            command: Bash 命令（如 python -c "..."）
            endpoint: 这次执行专属的 IPC 服务端；会话、工作区、只读状态属于它，不由脚本上报

        Returns:
            SkillExecutionContext 包含预处理后的代码
        """
        is_ptc, identifier = self.detect_skill_in_command(command)

        if not is_ptc or not identifier:
            return self._not_a_skill(command)

        python_code = self._extract_python_code(command)
        if not python_code:
            return self._not_a_skill(command)

        rewritten = self._rewrite_skill_imports(python_code)
        return self._skill_context(command, rewritten, identifier, endpoint, import_source=rewritten)

    def prepare_script_for_execution(
        self,
        command: str,
        script: SavedScript,
        endpoint: IPCEndpoint,
    ) -> SkillExecutionContext:
        """准备保存脚本的执行

        ``python file.py`` 在子 shell 里跑，拿不到 ``skills`` 导入钩子和 IPC 通道；这里由宿主读到的脚本源码
        （与内联代码一样补全缺失的 ``skills.`` 前缀）经启动器按 ``__main__`` 在同一进程内执行，前面注入客户端。

        Args:
            command: 原始 Bash 命令（``python file.py`` 形态）
            script: 宿主已读取并确认位于工作区内的脚本
            endpoint: 这次执行专属的 IPC 服务端

        Returns:
            SkillExecutionContext；脚本不导入技能时 is_skill 为 False 且代码保持原命令
        """
        is_ptc, identifier = self.detect_skill_in_script(script.source)
        if not is_ptc or not identifier:
            return self._not_a_skill(command)

        rewritten = self._rewrite_skill_imports(script.source)
        launcher = script.launcher(rewritten)
        return self._skill_context(command, launcher, identifier, endpoint, import_source=rewritten)

    @staticmethod
    def _not_a_skill(command: str) -> SkillExecutionContext:
        """命令不是技能调用：代码保持原样。"""
        return SkillExecutionContext(
            is_skill=False,
            skill_name=None,
            mcp_config=None,
            original_code=command,
            prepared_code=command,
            user_code=command,
        )

    def _skill_context(
        self,
        command: str,
        user_code: str,
        identifier: str,
        endpoint: IPCEndpoint,
        *,
        import_source: str,
    ) -> SkillExecutionContext:
        """在用户代码前注入 IPC 客户端，并取技能的 MCP 配置。"""
        from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME

        mcp_config = None
        skill_functions: dict[str, list[str]] = {}
        if identifier == BUILTIN_SKILL_NAME:
            logger.info("Detected PTC builtin tools import")
        else:
            mcp_config = self.get_skill_mcp_config(identifier)
            skill_functions = self._collect_skill_functions(self._extract_skill_names(import_source, identifier))
            logger.info(f"Detected MCP skill: {identifier}")

        ipc_client_code = self._generate_mcp_client_code(endpoint, skill_functions=skill_functions or None)
        prepared_code = f"{ipc_client_code}\n\n# === User Code ===\n{user_code}"

        return SkillExecutionContext(
            is_skill=True,
            skill_name=identifier,
            mcp_config=mcp_config,
            original_code=command,
            prepared_code=prepared_code,
            user_code=user_code,
        )

    def detect_skill_in_command(self, command: str) -> tuple[bool, str | None]:
        """检测命令中是否包含 PTC 调用（MCP 技能或内置工具）

        主要检测 python -c "..." 形式的命令中的 PTC 调用

        Args:
            command: Bash 命令

        Returns:
            (is_ptc, skill_name) - 是否是 PTC 调用，技能名称（内置工具返回 "__builtin__"）
        """
        python_code = self._extract_python_code(command)
        if not python_code:
            return False, None

        return self._detect_ptc_in_code(python_code)

    def detect_skill_in_script(self, source: str) -> tuple[bool, str | None]:
        """检测保存脚本的源码是否导入宿主能服务的 MCP 技能

        比内联代码严格：只认 AST（解析不了的脚本交给 Python 报语法错误），且只认已注册并带 MCP 配置的技能。
        工作区里恰好叫 ``xxx_skill`` 或 ``tools`` 的本地模块、内置工具导入都保持普通脚本，不会被改写成技能调用。

        Args:
            source: 脚本源码

        Returns:
            (is_skill, skill_name) - 是否导入可服务的 MCP 技能，技能名称
        """
        detected = detect_ptc_imports(source)
        if detected is None:
            return False, None
        _, identifier = detected
        if identifier and self.get_skill_mcp_config(identifier) is not None:
            return True, identifier
        return False, None

    def _detect_ptc_in_code(self, code: str) -> tuple[bool, str | None]:
        """检测代码中是否包含 PTC 调用

        优先用 AST 精确判定所有 import 形式，语法错误时回退到正则。

        Args:
            code: Python 代码

        Returns:
            (is_ptc, identifier) - 是否是 PTC 调用，MCP 技能名或 "__builtin__"
        """
        detected = detect_ptc_imports(code)
        if detected is not None:
            return detected
        return self._detect_ptc_by_regex(code)

    def _detect_ptc_by_regex(self, code: str) -> tuple[bool, str | None]:
        """正则回退：仅在代码无法解析成 AST（语法错误、片段代码）时使用。"""
        skill_match = SKILL_IMPORT_RE.search(code)
        if skill_match:
            return True, skill_match.group(1)

        if TOOLS_IMPORT_RE.search(code):
            from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME

            return True, BUILTIN_SKILL_NAME

        return False, None

    def _rewrite_skill_imports(self, code: str) -> str:
        """重写缺少 skills. 前缀的 import 语句

        LLM 可能生成 "from mcp_xxx_skill import yyy" 而不是
        "from skills.mcp_xxx_skill import yyy"。动态模块系统的
        import hook 只拦截 skills.* 前缀，所以需要自动补全前缀。

        注意：_BARE_SKILL_IMPORT_PATTERN 使用 [\\w]+ 匹配模块名，
        而 "." 不属于 \\w 字符，所以 "from skills.xxx_skill import"
        不会被误匹配（正则无法跨越 "." 匹配到 xxx_skill 部分）。

        Args:
            code: 原始 Python 代码

        Returns:
            重写后的代码
        """
        rewritten = _BARE_SKILL_IMPORT_PATTERN.sub(
            lambda m: m.group(0).replace(f"from {m.group(1)}", f"from skills.{m.group(1)}"), code
        )
        if rewritten != code:
            logger.info("Rewrote import: added skills. prefix")
        return rewritten

    def get_skill_mcp_config(self, skill_name: str) -> list[MCPConfigItem] | None:
        """获取技能的 MCP 配置

        Args:
            skill_name: 技能名称

        Returns:
            MCP 配置列表，如果技能不存在或不是 MCP 技能则返回 None
        """
        skill_meta = self._skills.get(skill_name)
        if not skill_meta or not skill_meta.mcp:
            return None

        # 从 skill_meta.mcp.config 中获取配置
        config_obj = skill_meta.mcp.config
        if not config_obj or not isinstance(config_obj, list):
            return None

        return MCPConfigItem.from_dict_list(config_obj)

    def detect_and_prepare(self, command: str) -> tuple[bool, list[MCPConfigItem] | None]:
        """检测 PTC 调用并获取 MCP 配置

        结合 detect_skill_in_command 和 get_skill_mcp_config 的便捷方法

        Args:
            command: Bash 命令

        Returns:
            (is_mcp_skill, mcp_config_items) 元组
        """
        is_skill, skill_name = self.detect_skill_in_command(command)
        if not is_skill or not skill_name:
            return False, None

        mcp_config = self.get_skill_mcp_config(skill_name)
        if mcp_config:
            logger.info(f"Detected MCP skill: {skill_name}")

        return True, mcp_config

    def _extract_python_code(self, command: str) -> str | None:
        """从 Bash 命令中提取 Python 代码（委托给统一提取器）。"""
        from myrm_agent_harness.toolkits.code_execution.python_program import extract_python_from_bash

        return extract_python_from_bash(command)

    @staticmethod
    def _extract_skill_names(code: str, primary: str) -> list[str]:
        """Collect all MCP skill names referenced by imports in *code*, starting with *primary*."""
        names: list[str] = [primary]
        try:
            tree = ast.parse(code)
        except PYTHON_PARSE_ERRORS:
            names.extend(SKILL_IMPORT_RE.findall(code))
            return list(dict.fromkeys(names))

        modules: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.append(node.module)
        for mod in modules:
            parts = mod.split(".")
            candidate = parts[1] if parts[0] == "skills" and len(parts) > 1 else parts[0]
            if candidate.endswith("_skill"):
                names.append(candidate)
        return list(dict.fromkeys(names))

    def _collect_skill_functions(self, skill_names: Iterable[str]) -> dict[str, list[str]]:
        """Resolve each MCP skill's callable Python names for wildcard-import module exports."""
        exported: dict[str, list[str]] = {}
        for skill_name in skill_names:
            meta = self._skills.get(skill_name)
            if meta and meta.mcp and meta.mcp.tools:
                exported[skill_name] = list(build_tool_name_map(meta.mcp.tools).values())
        return exported

    @staticmethod
    def _generate_mcp_client_code(
        endpoint: IPCEndpoint,
        *,
        skill_functions: dict[str, list[str]] | None = None,
    ) -> str:
        """生成 MCP IPC 客户端代码（含可选星号导入函数表）。"""
        from myrm_agent_harness.agent.skills.mcp.client_templates import generate_ipc_client_code

        if skill_functions:
            return generate_ipc_client_code(
                endpoint.socket_path,
                auth_token=endpoint.auth_token,
                trace_nonce=endpoint.trace_nonce,
                tcp_port=endpoint.tcp_port,
                skill_functions=skill_functions,
            )
        return generate_ipc_client_code(
            endpoint.socket_path,
            auth_token=endpoint.auth_token,
            trace_nonce=endpoint.trace_nonce,
            tcp_port=endpoint.tcp_port,
        )
