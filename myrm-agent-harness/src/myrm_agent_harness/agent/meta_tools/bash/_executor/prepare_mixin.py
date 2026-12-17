"""BashExecutor preparation, MCP IPC scope, and skill path helpers.

[INPUT]
- agent.skills.mcp.ipc_endpoint::mcp_ipc_endpoint, ipc_types::CallerScope (POS: per-execution MCP IPC server and the run it serves)
- agent.skills.mcp.result_images::ResultImageStore, images_dir (POS: saves the pictures a tool returns to a script under the chat's context folder and records where they went)
- agent.security.ptc_script::extract_ptc_script, agent.skills.mcp.skill_set::McpSkillSet (POS: the tools a pure script's code names, resolved in the agent's skills the way approval and the proxy resolve them)
- agent.skills.mcp.executor::SkillExecutor (POS: one executor serves one agent: it finds the skills a script imports in that agent's ``McpSkillSet``)
- observability.metrics.security_metrics::record_script_read (POS: counts the inline scripts the host read whole and the ones it could not read)
- toolkits.code_execution.executors.base::CodeExecutor (POS: code executor base classes)
- toolkits.code_execution.code_detector::code_detector, CodeType (POS: Python vs Bash code type detector)
- toolkits.code_execution.python_program::PythonWrapper, read_python_program (POS: Reader that decides which commands the bash tool hands to Python)
- toolkits.code_execution.saved_script::resolve_saved_script (POS: ``python file.py`` -> the workspace script it runs)
- agent.skills.runtime.command_paths::rewrite_skill_paths, detect_skill_script_command (POS: Skill command path utilities for bash execution.)
- .error::BashExecutionError (POS: Shared error type for BashExecutor mixins and bash_code_execute_tool error surfacing)
- .constants::MCP_MIN_TIMEOUT, MCP_HOST_MARGIN_SECONDS (POS: MCP timeout floor and the margin the host keeps over the servers' call limits)
- langchain_core.runnables::RunnableConfig (POS: the active run's config, which carries its StreamWriter)

[OUTPUT]
- PreparedExecution: what one execution runs and which marker nonce authenticates its output
- BashExecutorPrepareMixin: _prepare_execution (refuses a Python program behind a ``cd`` that leaves the workspace root), _caller_scope, skill path rewrite

[POS]
Code-type detection, skill staging, per-execution MCP IPC server startup, and Python execution preparation.
"""

from __future__ import annotations

import logging
import math
import re
from contextlib import AsyncExitStack
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from myrm_agent_harness.agent.meta_tools.bash._executor.constants import (
    MCP_HOST_MARGIN_SECONDS,
    MCP_MIN_TIMEOUT,
)
from myrm_agent_harness.agent.meta_tools.bash._executor.error import (
    BashExecutionError,
)
from myrm_agent_harness.agent.security.ptc_script import extract_ptc_script
from myrm_agent_harness.agent.skills.mcp.ipc_endpoint import mcp_ipc_endpoint
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope
from myrm_agent_harness.agent.skills.mcp.result_images import ResultImageStore, images_dir
from myrm_agent_harness.agent.skills.runtime.command_paths import (
    detect_skill_script_command,
    rewrite_skill_paths,
)
from myrm_agent_harness.observability.metrics.security_metrics import record_script_read
from myrm_agent_harness.toolkits.code_execution.code_detector import (
    CodeType,
    code_detector,
)
from myrm_agent_harness.toolkits.code_execution.python_program import PythonWrapper, read_python_program
from myrm_agent_harness.toolkits.code_execution.saved_script import resolve_saved_script
from myrm_agent_harness.toolkits.code_execution.utils import WorkspacePathResolver

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig

    from myrm_agent_harness.agent.meta_tools.bash._executor.workspace_manager import WorkspaceManager
    from myrm_agent_harness.agent.skills.mcp.executor import SkillExecutor
    from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
    from myrm_agent_harness.core.security.types import PathPolicy
    from myrm_agent_harness.toolkits.code_execution import Workspace
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor
    from myrm_agent_harness.toolkits.code_execution.executors.mcp_config import MCPConfigItem

logger = logging.getLogger(__name__)


class PreparedExecution(NamedTuple):
    """What one execution runs, and the nonce that authenticates the MCP markers in its output."""

    use_python_execution: bool
    code: str
    mcp_config_items: list[MCPConfigItem] | None
    trace_nonce: str | None
    """None when the execution has no IPC server, so no marker in its output can be trusted."""


class BashExecutorPrepareMixin:
    """Detect execution mode and prepare code, MCP IPC scope, and skill staging helpers."""

    _last_python_c_transform_hint: str | None = None

    if TYPE_CHECKING:
        # Provided by BashExecutor and BashExecutorContextMixin.
        _enable_skill_execution: bool
        _executor: CodeExecutor
        _skill_executor: SkillExecutor | None
        _mcp_skills: McpSkillSet
        _workspace_manager: WorkspaceManager
        _path_policy: PathPolicy | None
        _run_config: RunnableConfig | None

        def _execution_workspace_root(self, session_root: str | None) -> str | None: ...

    @staticmethod
    def _is_read_only_scope() -> bool:
        """True when the active capability handle carries no WRITE.

        Mirrors ``LocalExecutor._scoped_context`` so the IPC server enforces the
        same scope for MCP tools that the direct Function-Calling path applies.
        """
        from myrm_agent_harness.core.security.ocap import CapabilityAction
        from myrm_agent_harness.core.security.ocap.guard import check_capability_access

        return not check_capability_access(CapabilityAction.WRITE)

    def _caller_scope(self, session_id: str, workspace_root: str | None) -> CallerScope:
        """The run an MCP IPC server serves; the server enforces it, the script cannot restate it."""
        from myrm_agent_harness.agent.middlewares._session_context import get_agent_id
        from myrm_agent_harness.core.context_vars import current_tool_call_id_var, is_script_call_approved
        from myrm_agent_harness.core.security.types import PathPolicy

        call_id = current_tool_call_id_var.get()
        path_policy = self._path_policy
        if path_policy is None:
            logger.warning("No path policy reached the bash tool; the MCP path floor uses the default forbidden zones")
            path_policy = PathPolicy()
        return CallerScope(
            session_id=session_id,
            agent_id=get_agent_id() or None,
            workspace_root=workspace_root,
            readonly_workspace=self._is_read_only_scope(),
            path_policy=path_policy,
            tool_call_id=call_id,
            script_approved=is_script_call_approved(call_id),
            mcp_skills=self._mcp_skills,
            result_images=ResultImageStore(self._executor, images_dir(session_id)),
            run_config=self._run_config,
        )

    def _script_tools(self, command: str) -> frozenset[str] | None:
        """The prefixed names of the tools an inline script's code names; ``None`` when the host cannot read it whole.

        The approval stages read the same command through the same reader and the same skills (a star import is
        expanded by what those skills export), so the server limits the script to the tools they judged. Every
        inline script that imports a skill and is run comes through here once, and is counted as read or unread.
        """
        script = extract_ptc_script(command.strip(), self._mcp_skills.exports)
        record_script_read("unread" if script is None else "read")
        return None if script is None else frozenset(self._mcp_skills.resolve_tools(script.tools).values())

    async def _prepare_execution(
        self,
        command: str,
        scope: CallerScope,
        ipc_servers: AsyncExitStack,
    ) -> PreparedExecution:
        """Detect execution mode (Python/Bash/Skill) and prepare code.

        A skill command gets its own MCP IPC server, registered on ``ipc_servers`` so it stops
        with the execution that owns the stack. The same holds for a saved script that imports skills, whose
        server refuses every MCP tool.

        Raises ``BashExecutionError`` for a Python program behind a ``cd`` that leaves the workspace root.
        """
        self._check_program_directory(command, scope)
        use_python_execution = False
        prepared_code = command
        user_code = command
        mcp_config_items = None
        trace_nonce = None

        if self._enable_skill_execution and self._skill_executor:
            script = None
            is_skill, skill_name = self._skill_executor.detect_skill_in_command(command)
            if not is_skill:
                # A saved script started as a plain `python file.py` is read by the host so that it gets the skill
                # runtime too, but its code was never reviewed: its server refuses every MCP tool.
                script = resolve_saved_script(command, self._execution_workspace_root(scope.workspace_root))
                if script is not None:
                    is_skill, skill_name = self._skill_executor.detect_skill_in_script(script.source)

            if is_skill and skill_name:
                use_python_execution = True
                scope = (
                    replace(scope, script_file=True)
                    if script is not None
                    else replace(scope, script_tools=self._script_tools(command))
                )
                endpoint = await ipc_servers.enter_async_context(mcp_ipc_endpoint(scope))
                logger.info(f" [MCP] Using IPC mode (socket: {endpoint.socket_path})")

                skill_context = (
                    self._skill_executor.prepare_script_for_execution(command, script, endpoint)
                    if script is not None
                    else self._skill_executor.prepare_for_execution(command=command, endpoint=endpoint)
                )
                prepared_code = skill_context.prepared_code
                user_code = skill_context.user_code
                mcp_config_items = skill_context.mcp_config
                trace_nonce = endpoint.trace_nonce

        if not use_python_execution:
            detection_result = code_detector.detect(command)
            if detection_result.code_type == CodeType.PYTHON:
                use_python_execution = True
                prepared_code = user_code = detection_result.extracted_code
                logger.info(f" Python code detected ({detection_result.detection_reason})")
                if detection_result.wrapper is PythonWrapper.INLINE_FLAG:
                    self._last_python_c_transform_hint = (
                        "Detected `python -c` wrapper — auto-rewrote to file-mode "
                        "execution. Next time pass Python source directly; the "
                        "tool auto-detects code type and avoids shell quoting bugs."
                    )
                elif detection_result.wrapper is PythonWrapper.FILE_HEREDOC:
                    self._last_python_c_transform_hint = (
                        "Detected `cat > file << EOF` shell wrapper — auto-rewrote to "
                        "file-mode execution. Next time pass Python source directly to "
                        "bash_code_execute_tool, or use file_write_tool + `python script.py`."
                    )

        if use_python_execution:
            # The wrapper compiles the user's program on its own, after the IPC client: check that text, so the
            # line numbers are the model's and a leading `from __future__` import is as valid as it is at run time.
            self._validate_python_syntax(user_code, command)

        return PreparedExecution(use_python_execution, prepared_code, mcp_config_items, trace_nonce)

    def _check_program_directory(self, command: str, scope: CallerScope) -> None:
        """Refuse a Python program behind a ``cd`` that leaves the workspace root.

        The wrapper starts in the root and runs no ``cd``, so it would run the program in a directory the model did not
        pick. A shell is no way out: the command was read as Python, and the checks that stand down for Python rest
        on the wrapper.

        The ways out are in the message, not the hint: the replan middleware of the default chain drops the hint.
        """
        program = read_python_program(command)
        if program is None:
            return
        leaving = program.cd_targets_outside_root(self._execution_workspace_root(scope.workspace_root))
        if not leaving:
            return
        raise BashExecutionError(
            (
                f"A Python program cannot run after `cd {leaving[0]}`: "
                "the Python wrapper always starts in the workspace root. "
                "Drop the `cd` and name the directory in the program (`os.chdir(...)` or paths below the workspace "
                "root), or save the program to a file and run it as `cd <dir> && python3 <file>.py`."
            ),
            phase="preparation",
            error_category="PYTHON_DIRECTORY_UNSUPPORTED",
        )

    def consume_python_c_transform_hint(self) -> str | None:
        """Return + clear the last ``python -c`` transform hint, if any."""
        hint = self._last_python_c_transform_hint
        self._last_python_c_transform_hint = None
        return hint

    @staticmethod
    def _validate_python_syntax(code: str, original_command: str) -> None:
        """Pre-check extracted Python code before execution, compiled the way the wrapper compiles it."""
        from myrm_agent_harness.toolkits.code_execution.python_extractor import (
            validate_python_syntax,
        )

        error = validate_python_syntax(code)
        if error is None:
            return

        is_python_c = code_detector.detect(original_command).wrapper is PythonWrapper.INLINE_FLAG
        hint = (
            (
                "The python3 -c command produced invalid Python after shell quote processing. "
                "Pass your Python code directly to bash_code_execute_tool WITHOUT the "
                "'python3 -c' wrapper — the tool auto-detects Python."
            )
            if is_python_c
            else (f"Pre-execution syntax check failed: {error}. Fix the code before retrying.")
        )

        raise BashExecutionError(
            f"Python syntax validation failed: {error}",
            phase="preparation",
            error_hint=hint,
            error_category="syntax",
        )

    def _inject_resilience_script(self, prepared_code: str) -> str:
        """Prepend the bash resilience init script if available."""
        script_path = Path(__file__).parent.parent / "scripts" / "resilience_init.sh"
        if not script_path.exists():
            return prepared_code
        try:
            resilience_script = script_path.read_text(encoding="utf-8")
            if resilience_script.startswith("#!/bin/bash"):
                resilience_script = resilience_script[len("#!/bin/bash") :].lstrip()
            return f"{resilience_script}\n\n{prepared_code}"
        except Exception as e:
            logger.warning(f"Failed to inject resilience script: {e}")
            return prepared_code

    def _detect_skill_from_code(self, code: str) -> str | None:
        """Detect skill name from Python import patterns or .claude/skills paths."""
        detected, skill_name = detect_skill_script_command(code)
        if detected and skill_name:
            return skill_name

        match = re.search(r"from\s+skills\.([a-zA-Z0-9_-]+)\s+import", code)
        if match:
            return match.group(1)

        match = re.search(r"import\s+skills\.([a-zA-Z0-9_-]+)", code)
        if match:
            return match.group(1)

        return None

    def _rewrite_skill_paths(self, code: str) -> tuple[str, str | None]:
        """Rewrite skill absolute paths to relative paths in code."""
        return rewrite_skill_paths(code)

    def _convert_to_container_paths(self, workspace_skill_paths: list[str], workspace: Workspace) -> list[str]:
        """Convert local absolute paths to container paths (/workspace/...)."""
        workspace_root_str = self._workspace_manager.get_workspace_path(workspace)
        if not workspace_root_str:
            logger.warning(" workspace_root is empty, cannot convert paths")
            return []

        return WorkspacePathResolver.to_container_paths(workspace_skill_paths, workspace_root_str)

    def _maybe_extend_timeout_for_mcp(
        self,
        mcp_config_items: list[MCPConfigItem] | None,
        timeout: int | None,
    ) -> int | None:
        """Raise the timeout floor while an MCP skill runs.

        The floor is the longest tool-call limit among the skill's servers plus a margin: a call held to its limit
        then ends with its own error, which names the stuck tool, instead of with the host's kill.
        """
        if not mcp_config_items:
            return timeout
        longest_call_limit = max(item.execute_timeout for item in mcp_config_items)
        floor = max(MCP_MIN_TIMEOUT, math.ceil(longest_call_limit + MCP_HOST_MARGIN_SECONDS))
        if timeout is not None and timeout >= floor:
            return timeout
        logger.info("MCP skill execution timeout raised to %ss (requested: %s)", floor, timeout)
        return floor
