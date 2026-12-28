"""BashExecutor background process spawn.

[INPUT]
- ._background.registry::get_background_registry, BackgroundQuotaError (POS: Background job registry)
- .error::BashExecutionError (POS: Shared error type for BashExecutor mixins and bash_code_execute_tool error surfacing)
- core.security.redact::command_preview (POS: Log-safe command preview)
- toolkits.code_execution.security.shell_command_analyzer::has_block_threat (POS: Text-threat verdict the foreground also applies, applied to the command before a background shell reads it)
- toolkits.code_execution.security.shell_command_rules::PYTHON_INLINE_EXECUTION, PYTHON_INLINE_IN_BACKGROUND (POS: Refusal texts of a python -c, the foreground's and a background job's)
- toolkits.code_execution.executors.base::ExecutionContext, CodeExecutor (POS: Code executor base classes)
- toolkits.code_execution.executors.common::CommandRewriter (POS: Shared execution utilities)
- toolkits.code_execution.platform::detect_platform (POS: Cross-platform runtime detection and shell configuration)
- toolkits.code_execution::ExecutionConfig (POS: Code execution configuration layer)
- .workspace_manager::WorkspaceManager (POS: Workspace Manager)
- .skill_workspace_manager::SkillWorkspaceManager (POS: Skill Workspace Manager)

[OUTPUT]
- BashExecutorBackgroundMixin.spawn_background: refuses on the two verdicts a foreground shell command meets (the analyzer's BLOCK verdict on the typed command, then the executor's path and host verdict), then starts the command in the executor's root; the shell reads ``/workspace`` as that root, while the verdicts, the job list and the execution record keep the command as typed

[POS]
Long-running shell spawn via background process registry; bypasses skill/python fast path. Its verdicts are the foreground's:
the analyzer's full BLOCK level, which the approval layer's category filter does not narrow, and the path and host policy.
A bash job reads the same resilience header as a foreground command, but its environment holds no per-command
credentials: only the foreground path builds them.
"""

from __future__ import annotations

import logging
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.meta_tools.bash._executor.error import (
    BashExecutionError,
)
from myrm_agent_harness.core.security.redact import command_preview
from myrm_agent_harness.toolkits.code_execution.executors.base import ExecutionContext
from myrm_agent_harness.toolkits.code_execution.executors.common import CommandRewriter
from myrm_agent_harness.toolkits.code_execution.platform import detect_platform
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import has_block_threat
from myrm_agent_harness.toolkits.code_execution.security.shell_command_rules import (
    PYTHON_INLINE_EXECUTION,
    PYTHON_INLINE_IN_BACKGROUND,
)

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.bash._background.registry import (
        BackgroundProcessInfo,
        FinishListener,
        ProgressListener,
    )
    from myrm_agent_harness.agent.meta_tools.bash._executor.skill_workspace_manager import (
        SkillWorkspaceManager,
    )
    from myrm_agent_harness.agent.meta_tools.bash._executor.workspace_manager import (
        WorkspaceManager,
    )
    from myrm_agent_harness.toolkits.code_execution import ExecutionConfig
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

logger = logging.getLogger(__name__)

_POSIX_SH = "sh"


def _background_shell() -> str:
    """The shell that reads a background command: the platform's bash, the one the foreground session runs.

    Without one (Windows with PowerShell or cmd) it is the ``sh`` on PATH.
    """
    platform_info = detect_platform()
    return platform_info.shell_path if platform_info.shell_type == "bash" else _POSIX_SH


def strip_trailing_background_ampersand(command: str) -> str:
    """Remove a bare trailing ``&`` so the shell cannot orphan the spawned job.

    ``spawn_background`` runs ``<shell> -c <command>``. A trailing ``&`` makes the shell
    return immediately while the real process keeps running detached: the
    registered PID then points at an already-exited shell and every
    ``bash_process_tool`` action (output/kill/wait) silently fails. ``&&`` is a
    chaining operator and is preserved.
    """
    stripped = command.rstrip()
    if stripped.endswith("&") and not stripped.endswith("&&"):
        return stripped[:-1].rstrip()
    return command


class BashExecutorBackgroundMixin:
    """Spawn long-running shell commands via the background process registry."""

    # Provided by BashExecutor.__init__
    _executor: CodeExecutor
    _workspace_manager: WorkspaceManager
    _skill_manager: SkillWorkspaceManager
    _global_env: dict[str, str] | None

    if TYPE_CHECKING:
        # Provided by BashExecutor / BashExecutorContextMixin.
        @property
        def config(self) -> ExecutionConfig: ...
        def _execution_workspace_root(self, session_root: str | None) -> str | None: ...
        def _inject_resilience_script(self, prepared_code: str) -> str: ...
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

    async def spawn_background(
        self,
        command: str,
        session_id: str,
        *,
        finish_listener: FinishListener | None = None,
        progress_listener: ProgressListener | None = None,
    ) -> BackgroundProcessInfo:
        """Spawn a long-running shell command and immediately return its PID."""
        from myrm_agent_harness.utils.text_utils import unwrap_markdown_fence

        unwrapped = unwrap_markdown_fence(command)
        if unwrapped is not command:
            command = unwrapped

        normalized = strip_trailing_background_ampersand(command)
        if normalized != command:
            logger.warning(
                " [BashExecutor] Background command had a trailing '&' that would orphan "
                "the spawned process; stripped it: %r",
                command_preview(command, 200),
            )
            command = normalized

        # A background command is always read by a shell, so it takes the text verdict the foreground gives a shell
        # command. The approval layer's category filter exists for approval cards and lets ``python -c`` through; a
        # shell must not. A lone ``python -c`` runs in the foreground's wrapper, which a job lacks, so it is refused.
        threat = has_block_threat(command)
        if threat is not None:
            reason = PYTHON_INLINE_IN_BACKGROUND if threat.detail == PYTHON_INLINE_EXECUTION else threat.detail
            raise BashExecutionError(
                f"Command blocked for security reasons: {reason} ({threat.evidence})",
                phase="validation",
                error_category="SHELL_THREAT",
                error_hint=(
                    "A background job runs in a shell: rewrite the construct named in the reason, "
                    "or put the program in a script file and start that file."
                ),
            )

        workspace, invalidated_workspace_id = await self._workspace_manager.get_or_create(session_id)
        if invalidated_workspace_id:
            self._skill_manager.clear_workspace_cache(invalidated_workspace_id)

        # The job starts where a foreground command does, in the root ``/workspace`` means to the executor: the project
        # for a project-bound chat, not the session's own storage directory. Starting a job leaves that binding alone.
        workspace_root = self._execution_workspace_root(self._workspace_manager.get_workspace_path(workspace)) or ""
        # A shell has no ``/workspace``: the path the model writes for the project is replaced by that root, as a
        # foreground command's is, quoted for the bash or sh that runs the job. What was typed stays the command that
        # was judged above and is recorded below.
        shell_command = CommandRewriter().rewrite_workspace_paths(
            command, Path(workspace_root) if workspace_root else None, posix_shell=True
        )

        network_config = self.config.network

        # The header is bash text: the ``sh`` that stands in on a host without bash must not read it.
        shell = _background_shell()
        script = shell_command if shell == _POSIX_SH else self._inject_resilience_script(shell_command)

        context = ExecutionContext(
            code=shell,
            args=["-c", script],
            original_code=command,
            session_id=session_id,
            work_dir="/workspace",
            workspace_root=workspace_root,
            active_skills=[],
            env=dict(self._global_env) if self._global_env else None,
            allow_network=network_config.allow_network,
            allowed_hosts=network_config.get_effective_allowed_hosts(),
            mcp_config=None,
        )

        # The path and host verdict the foreground takes for this command, under the same workspace and grants.
        verdict = self._executor.validate_bash_command(context)
        if not verdict.is_safe:
            raise BashExecutionError(
                f"Command blocked for security reasons: {verdict.reason}",
                phase="validation",
                error_category="PERMISSION_DENIED",
                error_hint="The foreground refuses this command too: name only paths in the session workspace and hosts on the allowlist.",
            )

        spawn_method = getattr(self._executor, "spawn_background_process", None)
        if spawn_method is None:
            raise BashExecutionError(
                f"Background execution is not supported by the active executor ({self._executor.get_executor_name()}).",
                phase="validation",
                error_category="BACKGROUND_UNSUPPORTED",
                error_hint="Use a LocalExecutor backend or omit run_in_background.",
            )

        proc = await spawn_method(context)

        from myrm_agent_harness.agent.meta_tools.bash._background.registry import (
            BackgroundQuotaError,
            get_background_registry,
        )

        registry = get_background_registry()
        try:
            info = await registry.register(
                proc,
                command=command,
                session_id=session_id,
                finish_listener=finish_listener,
                progress_listener=progress_listener,
            )
        except BackgroundQuotaError as exc:
            with suppress(ProcessLookupError, OSError):
                proc.kill()
            raise BashExecutionError(
                str(exc),
                phase="validation",
                error_category="BACKGROUND_QUOTA_EXCEEDED",
                error_hint=("Stop or wait for an existing background job before starting a new one."),
            ) from exc

        await self._log_bash_command_execution(
            command=command,
            session_id=session_id,
            exit_code=0,
            stdout=f"[background_spawn] pid={info.pid}",
            stderr="",
            duration_ms=0,
            success=True,
        )
        return info
