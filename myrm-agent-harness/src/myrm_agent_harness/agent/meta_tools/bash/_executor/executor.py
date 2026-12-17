"""Bash code execution orchestrator (aggregate root).

[INPUT]
- .execute_mixin::BashExecutorExecuteMixin (POS: Primary synchronous bash/python/skill execution orchestration for BashExecutor)
- .background_mixin::BashExecutorBackgroundMixin (POS: Background spawn via process registry.)
- .prepare_mixin::BashExecutorPrepareMixin (POS: MCP proxy, code-type detection, skill staging.)
- .context_mixin::BashExecutorContextMixin (POS: ExecutionContext build, logging, artifacts.)
- .error::BashExecutionError (POS: Shared error type for BashExecutor mixins and bash_code_execute_tool error surfacing)
- .constants::MCP_MIN_TIMEOUT (POS: MCP skill execution timeout floor.)
- agent.skills.mcp.skill_set::McpSkillSet, NO_MCP_SKILLS (POS: the MCP skills one agent can call from a script)
- agent.skills.mcp.executor::SkillExecutor (POS: one executor serves one agent: it finds the skills a script imports in that agent's ``McpSkillSet``)
- toolkits.code_execution.executors.base::CodeExecutor (POS: code executor base classes)
- langchain_core.runnables::RunnableConfig (POS: the active run's config, which carries its StreamWriter)

[OUTPUT]
- BashExecutor: Code execution orchestrator aggregate root
- BashExecutionError: Execution error with error_hint + error_category diagnostics
- _MCP_MIN_TIMEOUT: Alias of MCP_MIN_TIMEOUT for public aggregate exports

[POS]
Bash executor aggregate root. MRO: Execute → Background → Prepare → Context (locked by architecture tests).
Public import path: ``from ...bash._executor.executor import BashExecutor``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from myrm_agent_harness.agent.meta_tools.bash._executor.background_mixin import (
    BashExecutorBackgroundMixin,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.constants import (
    MCP_MIN_TIMEOUT,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.context_mixin import (
    BashExecutorContextMixin,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.error import (
    BashExecutionError,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.execute_mixin import (
    BashExecutorExecuteMixin,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.mcp_citation_handler import (
    MCPMetadataExtractor,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.prepare_mixin import (
    BashExecutorPrepareMixin,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.skill_workspace_manager import (
    SkillWorkspaceManager,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.workspace_manager import (
    WorkspaceManager,
)
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, McpSkillSet
from myrm_agent_harness.toolkits.code_execution import ExecutionConfig

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig

    from myrm_agent_harness.core.security.types import PathPolicy
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

_MCP_MIN_TIMEOUT = MCP_MIN_TIMEOUT


class BashExecutor(
    BashExecutorExecuteMixin,
    BashExecutorBackgroundMixin,
    BashExecutorPrepareMixin,
    BashExecutorContextMixin,
):
    """Code execution orchestrator (DI-based, stateless per call)."""

    def __init__(
        self,
        executor: CodeExecutor,
        enable_skill_execution: bool = True,
        mcp_skills: McpSkillSet = NO_MCP_SKILLS,
    ) -> None:
        self._executor = executor
        self._enable_skill_execution = enable_skill_execution
        self._mcp_skills = mcp_skills
        self._skill_executor = None

        self._workspace_manager = WorkspaceManager()
        self._skill_manager = SkillWorkspaceManager()
        self._metadata_extractor = MCPMetadataExtractor()

        self._skill_env_map: dict[str, dict[str, str]] | None = None
        self._skill_oauth_issuers: dict[str, str] | None = None
        self._global_env: dict[str, str] | None = None
        self._path_policy: PathPolicy | None = None
        self._run_config: RunnableConfig | None = None

        if enable_skill_execution:
            from myrm_agent_harness.agent.skills.mcp.executor import SkillExecutor

            self._skill_executor = SkillExecutor(mcp_skills)

    @property
    def config(self) -> ExecutionConfig:
        """Execution config from the underlying CodeExecutor."""
        if self._executor.config is None:
            raise RuntimeError("CodeExecutor config is None")
        return self._executor.config

    def set_skill_env_map(self, env_map: dict[str, dict[str, str]]) -> None:
        """Set per-skill resolved env vars for injection during execution."""
        self._skill_env_map = env_map

    def set_skill_oauth_issuers(self, issuers: dict[str, str]) -> None:
        """Map skill directory name -> oauth issuer for scoped credential injection."""
        self._skill_oauth_issuers = issuers

    def set_global_env(self, global_env: dict[str, str]) -> None:
        """Set global env vars for injection during execution."""
        self._global_env = global_env

    def set_path_policy(self, path_policy: PathPolicy) -> None:
        """Set the path zones of the run, which the MCP IPC server holds every path a script's tool call names to."""
        self._path_policy = path_policy

    def set_run_config(self, run_config: RunnableConfig | None) -> None:
        """Set the LangGraph config of the run, carried into the caller scope so script notifications reach its stream."""
        self._run_config = run_config


__all__ = ["_MCP_MIN_TIMEOUT", "BashExecutionError", "BashExecutor"]
