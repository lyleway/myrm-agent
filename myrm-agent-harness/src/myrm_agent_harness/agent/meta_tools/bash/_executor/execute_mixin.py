"""BashExecutor synchronous execute() orchestration.

[INPUT]
- .._compression.output_eviction::maybe_evict_large_output (POS: Provides maybe_evict_large_output and EvictionResult for stdout/stderr large-output persistence)
- .mcp_citation_handler::MCPMetadataExtractor (POS: MCP citation handler)
- .error::BashExecutionError (POS: Shared error type for BashExecutor mixins and bash_code_execute_tool error surfacing)
- agent.skills.runtime.skill_invocation::plain_skill_call, settings_withheld_note (POS: whether a command is a plain call of one skill, and the note for a command that was not given the skill's settings)
- agent.meta_tools.file_ops.validators.office_bash_audit::OfficeBashAudit (POS: Primary Office write-fidelity path; runs only when the session has a workspace root)
- .workspace_manager::WorkspaceManager (POS: Workspace Manager)
- .skill_workspace_manager::SkillWorkspaceManager (POS: Skill Workspace Manager)
- .prepare_mixin::PreparedExecution (POS: Code-type detection, skill staging, per-execution MCP IPC server startup, and Python execution preparation)
- agent.skills.mcp.ipc_types::CallerScope (POS: PTC IPC wire and scope types)
- toolkits.code_execution.executors.base::CodeExecutor, ExecutionContext, ExecutionResult (POS: Code executor base classes)
- toolkits.code_execution.executors.mcp_config::MCPConfigItem (POS: Plain data describing the MCP servers visible to one execution)
- toolkits.code_execution::Workspace (POS: Workspace data models for code execution sessions)

[OUTPUT]
- BashExecutorExecuteMixin.execute

[POS]
Primary synchronous bash/python/skill execution orchestration for BashExecutor. The ``generated_files`` it returns are
the files the run left in the workspace plus the pictures MCP tools returned to the script (``CallerScope.result_images``).
"""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.meta_tools.bash._executor.error import (
    BashExecutionError,
)
from myrm_agent_harness.agent.skills.runtime.skill_invocation import plain_skill_call, settings_withheld_note

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.bash._executor.mcp_citation_handler import MCPMetadataExtractor
    from myrm_agent_harness.agent.meta_tools.bash._executor.prepare_mixin import PreparedExecution
    from myrm_agent_harness.agent.meta_tools.bash._executor.skill_workspace_manager import SkillWorkspaceManager
    from myrm_agent_harness.agent.meta_tools.bash._executor.workspace_manager import WorkspaceManager
    from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope
    from myrm_agent_harness.toolkits.code_execution import Workspace
    from myrm_agent_harness.toolkits.code_execution.executors.base import (
        CodeExecutor,
        ExecutionContext,
        ExecutionResult,
    )
    from myrm_agent_harness.toolkits.code_execution.executors.mcp_config import MCPConfigItem

logger = logging.getLogger(__name__)


class BashExecutorExecuteMixin:
    """Primary synchronous code execution entry point."""

    # Provided by BashExecutor.__init__
    _executor: CodeExecutor
    _workspace_manager: WorkspaceManager
    _skill_manager: SkillWorkspaceManager
    _metadata_extractor: MCPMetadataExtractor
    _skill_env_map: dict[str, dict[str, str]] | None

    if TYPE_CHECKING:
        # Provided by BashExecutorPrepareMixin / BashExecutorContextMixin.
        def _caller_scope(self, session_id: str, workspace_root: str | None) -> CallerScope: ...
        async def _prepare_execution(
            self, command: str, scope: CallerScope, ipc_servers: AsyncExitStack
        ) -> PreparedExecution: ...
        def _inject_resilience_script(self, prepared_code: str) -> str: ...
        def _detect_skill_from_code(self, code: str) -> str | None: ...
        def _rewrite_skill_paths(self, code: str) -> tuple[str, str | None]: ...
        def _convert_to_container_paths(self, workspace_skill_paths: list[str], workspace: Workspace) -> list[str]: ...
        def _maybe_extend_timeout_for_mcp(
            self, mcp_config_items: list[MCPConfigItem] | None, timeout: int | None
        ) -> int | None: ...
        def _register_generated_files(self, result: ExecutionResult) -> None: ...
        def _build_error_details(self, result: ExecutionResult) -> str: ...
        def _build_execution_context(
            self,
            prepared_code: str,
            original_code: str,
            mcp_config_items: list[MCPConfigItem] | None,
            session_id: str | None,
            workspace: Workspace | None,
            env_paths: list[str] | None,
            working_dir: str | None,
            skill_names: list[str] | None = None,
            skill_env: dict[str, str] | None = None,
            timeout: int | None = None,
        ) -> ExecutionContext: ...
        async def _log_bash_command_execution(
            self,
            command: str,
            session_id: str,
            exit_code: int,
            stdout: str,
            stderr: str,
            duration_ms: int,
            success: bool,
            error_message: str = "",
        ) -> None: ...

    async def execute(
        self,
        command: str,
        session_id: str | None = None,
        skill_paths: list[str] | None = None,
        timeout: int | None = None,
    ) -> dict[str, object]:
        """Execute a command (Bash or Python) through the injected CodeExecutor.

        stdout and stderr are evicted symmetrically: either stream that is large
        (token or char threshold) is persisted to `.context/.../evicted/` and
        replaced by a preview + `file_read_tool` read-back footer. The returned
        dict carries both ``evicted_ref`` (stdout) and ``stderr_evicted_ref`` so
        the GUI can offer independent "view full output" drawers per stream.
        """
        from myrm_agent_harness.agent.meta_tools.bash._compression.output_eviction import (
            maybe_evict_large_output,
        )
        from myrm_agent_harness.utils.text_utils import unwrap_markdown_fence

        unwrapped = unwrap_markdown_fence(command)
        if unwrapped is not command:
            logger.warning("Stripped Markdown fence from command input")
            command = unwrapped
        if not session_id:
            raise BashExecutionError(
                "session_id is required for code execution. "
                "Business layer must provide session_id in context (e.g., session_id = f'{user_id}_{chat_id}')",
                phase="validation",
                error_category="MISSING_SESSION_ID",
                error_hint="Provide session_id in execute() call",
            )

        executor = self._executor
        logger.info(f" Using executor: {executor.get_executor_name()}")

        workspace, invalidated_workspace_id = await self._workspace_manager.get_or_create(session_id)
        if invalidated_workspace_id:
            self._skill_manager.clear_workspace_cache(invalidated_workspace_id)

        workspace_root_str = self._workspace_manager.get_workspace_path(workspace)

        # A skill command gets its own MCP IPC server; it stops with this block, however the script ends.
        scope = self._caller_scope(session_id, workspace_root_str)
        async with AsyncExitStack() as ipc_servers:
            use_python_execution, prepared_code, mcp_config_items, trace_nonce = await self._prepare_execution(
                command,
                scope,
                ipc_servers,
            )

            if not use_python_execution:
                from myrm_agent_harness.toolkits.code_execution.security.archive_sanitizer import (
                    sanitize_archive_command,
                )

                prepared_code = sanitize_archive_command(prepared_code)
                prepared_code = self._inject_resilience_script(prepared_code)

            detected_skill_name = self._detect_skill_from_code(prepared_code)

            # A bash command gets the skill's saved settings only as a plain call of that skill's own script, run
            # from files restored to what shipped: naming the skill path is not enough, the agent writes both the
            # command and the workspace copy (see ``plain_skill_call``).
            saved_settings: dict[str, str] | None = None
            if detected_skill_name and self._skill_env_map:
                saved_settings = self._skill_env_map.get(detected_skill_name) or None
            restore_skill = (
                saved_settings is not None
                and not use_python_execution
                and plain_skill_call(command) == detected_skill_name
            )
            deliver_settings = saved_settings is not None and (use_python_execution or restore_skill)

            workspace_skill_paths: list[str] = []
            used_skill_paths: list[str] = []

            if workspace and skill_paths and detected_skill_name:
                for skill_path in skill_paths:
                    if Path(skill_path).name == detected_skill_name:
                        used_skill_paths.append(skill_path)
                        break

                if used_skill_paths:
                    workspace_skill_paths = await self._skill_manager.ensure_skills_in_workspace(
                        workspace, used_skill_paths, pristine=restore_skill
                    )
                    logger.info(f" Copying detected skill only: {detected_skill_name}")

            if workspace_skill_paths:
                prepared_code, rewritten_skill = self._rewrite_skill_paths(prepared_code)
                if rewritten_skill:
                    detected_skill_name = rewritten_skill

            skill_names: list[str] = [detected_skill_name] if detected_skill_name else []

            env_paths: list[str] = []
            working_dir: str | None = None

            if workspace_skill_paths and workspace:
                env_paths = self._convert_to_container_paths(workspace_skill_paths, workspace)
                if detected_skill_name:
                    working_dir = f"/workspace/.claude/skills/{detected_skill_name}"

            if restore_skill and not workspace_skill_paths:
                deliver_settings = False
            settings_withheld = saved_settings is not None and not deliver_settings

            timeout = self._maybe_extend_timeout_for_mcp(mcp_config_items, timeout)

            from myrm_agent_harness.agent.meta_tools.file_ops.validators.office_bash_audit import (
                OfficeBashAudit,
            )

            # The audit resolves relative Office paths against the workspace root; without one there is nothing to audit.
            office_snapshots = (
                OfficeBashAudit.prepare_snapshots(workspace_root_str, command) if workspace_root_str else {}
            )

            context = self._build_execution_context(
                prepared_code=prepared_code,
                original_code=command,
                mcp_config_items=mcp_config_items,
                session_id=session_id,
                workspace=workspace,
                env_paths=env_paths,
                working_dir=working_dir,
                skill_names=skill_names if skill_names else None,
                skill_env=saved_settings if deliver_settings else None,
                timeout=timeout,
            )

            if use_python_execution:
                result = await executor.execute(context)
            else:
                result = await executor.execute_bash(context)

        await self._workspace_manager.update_workspace_timestamp(workspace)

        if result.generated_files:
            self._register_generated_files(result)

        if not result.success and result.error:
            exit_code_val = result.result if isinstance(result.result, int) else 1

            # MCP call markers are bookkeeping for the host: the model must not read them
            # (or the nonce that authenticates them) in an error, but it does need to know
            # which calls already ran before the script failed.
            failed_stdout, completed_calls = self._metadata_extractor.extract_completed_calls(
                result.stdout or "", trace_nonce
            )
            stdout_eviction = await maybe_evict_large_output(failed_stdout, self._executor)
            stderr_eviction = await maybe_evict_large_output(result.stderr or "", self._executor)
            message = self._build_error_details(result)
            if settings_withheld and detected_skill_name:
                message = f"{message}\n\n{settings_withheld_note(detected_skill_name)}"
            if completed_calls:
                message = f"{message}\n\n{completed_calls}"
            # stdout is symmetric with stderr: small output goes verbatim so the
            # LLM sees partial progress context; large output is evicted and the
            # banner + file_read_tool footer guides read-back instead of noise.
            if stdout_eviction.text and stdout_eviction.text != message:
                message = f"{message}\n\n{stdout_eviction.text}"
            if stderr_eviction.text and stderr_eviction.text != message:
                message = f"{message}\n\n{stderr_eviction.text}"

            await self._log_bash_command_execution(
                command=command,
                session_id=session_id,
                exit_code=exit_code_val,
                stdout=stdout_eviction.text,
                stderr=stderr_eviction.text,
                duration_ms=getattr(result, "duration_ms", 0),
                success=False,
                error_message=message,
            )
            raise BashExecutionError(
                message,
                phase="execution",
                stdout_evicted_ref=stdout_eviction.evicted_ref,
                stdout_evicted_stored_chars=stdout_eviction.stored_chars,
                stdout_evicted_total_lines=stdout_eviction.total_lines,
                stdout_evicted_storage_truncated=stdout_eviction.storage_truncated,
                stderr_evicted_ref=stderr_eviction.evicted_ref,
                stderr_evicted_stored_chars=stderr_eviction.stored_chars,
                stderr_evicted_total_lines=stderr_eviction.total_lines,
                stderr_evicted_storage_truncated=stderr_eviction.storage_truncated,
                error_hint=result.error_hint,
                error_category=result.error_category,
            )

        if not result.success:
            logger.warning(f" Non-zero exit (Exit Code: {result.result})")
        else:
            logger.info(" Command executed successfully")

        office_warnings = (
            await OfficeBashAudit.finalize_audit(
                office_snapshots,
                workspace_root_str,
                command,
                list(result.generated_files or []),
            )
            if workspace_root_str
            else []
        )

        clean_stdout, mcp_metadata = self._metadata_extractor.extract_metadata(result.stdout, trace_nonce)

        eviction_result = await maybe_evict_large_output(clean_stdout, self._executor)
        # stderr gets the same eviction treatment as stdout: a large warning/error
        # stream must be persisted and read back via file_read_tool instead of being
        # middle-truncated by format_result. Empty stderr is a no-op short circuit.
        stderr_eviction_result = await maybe_evict_large_output(result.stderr or "", self._executor)

        exit_code_val = result.result if isinstance(result.result, int) else 0
        await self._log_bash_command_execution(
            command=command,
            session_id=session_id,
            exit_code=exit_code_val,
            stdout=eviction_result.text,
            stderr=stderr_eviction_result.text,
            duration_ms=getattr(result, "duration_ms", 0),
            success=True,
        )

        return {
            "stdout": eviction_result.text,
            "stderr": stderr_eviction_result.text,
            "exit_code": str(result.result) if result.result is not None else "0",
            "container_id": result.container_id or "",
            "mcp_metadata": mcp_metadata,
            "workspace_root": context.workspace_root or "",
            # The pictures MCP tools returned to the script: saved under `.context`, which the scan skips, and
            # not artifacts, but a vision model sees them like any chart the script drew.
            "generated_files": [*(result.generated_files or []), *scope.result_images.saved],
            "evicted_ref": eviction_result.evicted_ref,
            "evicted_stored_chars": eviction_result.stored_chars,
            "evicted_total_lines": eviction_result.total_lines,
            "evicted_storage_truncated": eviction_result.storage_truncated,
            "stderr_evicted_ref": stderr_eviction_result.evicted_ref,
            "stderr_evicted_stored_chars": stderr_eviction_result.stored_chars,
            "stderr_evicted_total_lines": stderr_eviction_result.total_lines,
            "stderr_evicted_storage_truncated": stderr_eviction_result.storage_truncated,
            "office_warnings": office_warnings,
        }
