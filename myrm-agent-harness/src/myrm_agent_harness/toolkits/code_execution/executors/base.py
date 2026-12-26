"""Code executor base classes.

Defines the unified interface for code execution and file operations.
CodeExecutor is the single entry point for all execution operations.

Lifecycle: bind_workspace(path) -> warm_up() -> execute()/execute_bash()/read_file()/... -> close()

Whoever builds an executor closes it, once, at the end of its life. A run closes only an executor it created itself;
an executor handed to an agent belongs to the caller that built it (a pooled chat's unit, a host application), and
that caller closes it.

[INPUT]
- toolkits.code_execution.config::ExecutionConfig (POS: Code execution configuration layer. Defines execution modes, network policies, and runtime settings for the Agent-in-Sandbox architecture.)
- toolkits.code_execution.executors.file_ops_defaults::FileOpsDefaults (POS: the default file operations that CodeExecutor inherits)
- toolkits.code_execution.security.validator::ValidationResult (POS: the path and host verdict a bash command gets before it runs)

[OUTPUT]
- CodeExecutor: Abstract base class for code executors with async close lifecycle.
- get_executor: Return the current executor for this async context, or ``None``.
- set_executor: Bind (or clear) the executor for the current async context.
- reset_executor: Restore a previous executor binding from a ContextVar token.
- require_executor: Return the current executor, raising if unavailable.
- stash_executor_for_session / get_stashed_executor: Session-keyed executor lookup that survives ContextVar loss.
- clear_stashed_executor: Drop a session's stashed executor entry; the stash only looks executors up and does not own them.
- close_executor_in_background: Close an executor on the running event loop without waiting for it.
- clear_all_stashed_executors_for_tests: Drop every stashed executor (test isolation).

[POS]
Code executor base classes.
"""

import asyncio
from abc import ABC, abstractmethod
from contextvars import ContextVar, Token

from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.file_ops_defaults import FileOpsDefaults
from myrm_agent_harness.toolkits.code_execution.executors.mcp_config import MCPConfigItem
from myrm_agent_harness.toolkits.code_execution.executors.models import (
    AsyncProcessProtocol,
    ExecutionContext,
    ExecutionMetrics,
    ExecutionResult,
)
from myrm_agent_harness.toolkits.code_execution.security.validator import ValidationResult

__all__ = [
    "CodeExecutor",
    "ExecutionContext",
    "ExecutionMetrics",
    "ExecutionResult",
    "MCPConfigItem",
    "get_executor",
    "require_executor",
    "reset_executor",
    "set_executor",
]


class CodeExecutor(FileOpsDefaults, ABC):
    """Abstract base class for code executors.

    Interface design:
    - execute() and execute_bash() are the core abstract methods
    - File operations have default implementations via execute_bash()
    - LocalExecutor overrides file methods with native pathlib I/O

    Lifecycle: bind_workspace(path) -> warm_up() -> execute()/read_file()/... -> close()

    Metrics: Each executor instance maintains an ExecutionMetrics object
    that accumulates execution statistics (counts, timings, error distribution).
    Access via ``executor.metrics.to_dict()`` for structured export.
    """

    def __init__(self, config: ExecutionConfig | None = None):
        self.config = config
        self._workspace_path: str | None = None
        self._metrics = ExecutionMetrics()

    @property
    def metrics(self) -> ExecutionMetrics:
        return self._metrics

    @property
    def workspace_path(self) -> str:
        if self._workspace_path is None:
            raise RuntimeError("Workspace not bound. Call bind_workspace() first.")
        return self._workspace_path

    def bind_workspace(self, workspace_path: str) -> None:
        """Bind this executor to a workspace directory."""
        self._workspace_path = workspace_path

    @abstractmethod
    async def execute(self, context: ExecutionContext) -> ExecutionResult:
        """Execute Python code."""
        ...

    @abstractmethod
    async def execute_bash(self, context: ExecutionContext) -> ExecutionResult:
        """Execute a Bash command."""
        ...

    def validate_bash_command(self, context: ExecutionContext) -> ValidationResult:
        """The path and host verdict a bash command gets before it runs; a foreground command and a background job share it.

        An executor that applies no path or host policy to the commands it runs keeps this default.
        """
        return ValidationResult(is_safe=True)

    def warm_up(self) -> None:
        """Start preparing, in the background, what the first execution would otherwise wait for.

        Returns immediately and must be called from a running event loop. The default has nothing to prepare.
        """
        return None

    async def close(self) -> None:
        """Release underlying processes, file descriptors, and sandbox resources."""
        return None

    async def __aenter__(self) -> "CodeExecutor":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        await self.close()

    async def spawn_background_process(self, context: ExecutionContext) -> AsyncProcessProtocol:
        """Spawn a background process returning live stdio streams.

        Executors without background-process support (e.g. read-only proxies)
        inherit this default, which raises NotImplementedError. LocalExecutor
        overrides it with a real implementation.
        """
        raise NotImplementedError(f"{type(self).__name__} does not support background processes")

    def get_executor_name(self) -> str:
        return self.__class__.__name__.removesuffix("Executor") or self.__class__.__name__


# ---------------------------------------------------------------------------
# Executor ContextVar — runtime instance management
# ---------------------------------------------------------------------------
# All tools share a single executor per async context. ContextVar avoids
# LangGraph checkpoint serialization issues (executor is not JSON-serializable).

_executor_var: ContextVar[CodeExecutor | None] = ContextVar("executor", default=None)


def get_executor() -> CodeExecutor | None:
    """Return the current executor for this async context, or ``None``."""
    return _executor_var.get()


def set_executor(executor: CodeExecutor | None) -> Token[CodeExecutor | None]:
    """Bind (or clear) the executor for the current async context."""
    return _executor_var.set(executor)


def reset_executor(token: Token[CodeExecutor | None]) -> None:
    """Restore a previous executor binding from a :func:`set_executor` token."""
    _executor_var.reset(token)


def require_executor() -> CodeExecutor:
    """Return the current executor, raising if unavailable.

    Raises:
        RuntimeError: No executor bound in the current async context.
    """
    executor = _executor_var.get()
    if executor is None:
        raise RuntimeError(
            "CodeExecutor not available. Call set_executor() to bind an executor to the current async context first."
        )
    return executor


# ---------------------------------------------------------------------------
# Session-level executor stash (survives LangGraph ContextVar loss)
# ---------------------------------------------------------------------------
# LangGraph's CompiledGraph.astream() may run tool nodes in isolated contexts
# where ContextVars set during setup_workspace are not visible. This dict
# provides a fallback lookup by session_id so tools can self-heal. It is only a
# lookup: an executor is closed by whoever built it, never through its entry here.

_session_executor_stash: dict[str, CodeExecutor] = {}


def stash_executor_for_session(session_id: str, executor: CodeExecutor) -> None:
    """Store executor reference keyed by session_id for cross-context recovery."""
    _session_executor_stash[session_id] = executor


def get_stashed_executor(session_id: str) -> CodeExecutor | None:
    """Retrieve stashed executor by session_id, or None."""
    return _session_executor_stash.get(session_id)


def clear_stashed_executor(session_id: str) -> None:
    """Drop the session's stashed executor entry; the executor itself stays open."""
    _session_executor_stash.pop(session_id, None)


_background_close_tasks: set[asyncio.Task[None]] = set()


def close_executor_in_background(executor: CodeExecutor) -> None:
    """Close ``executor`` on the running event loop without waiting for it; with no running loop, do nothing.

    The loop keeps only weak references to its tasks, so the set holds each close task until it ends.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(executor.close())
    _background_close_tasks.add(task)
    task.add_done_callback(_background_close_tasks.discard)


def clear_all_stashed_executors_for_tests() -> None:
    """Drop every stashed executor unconditionally for test isolation.

    The stash is process-global and keyed by ``session_id``; a test that spawns a
    child with a fixed id (e.g. ``test_session``) and cancels it before teardown
    leaves the entry behind, so a later test in the same session recovers the
    stale executor and fails. Production teardown clears per-session instead.
    """
    _session_executor_stash.clear()
