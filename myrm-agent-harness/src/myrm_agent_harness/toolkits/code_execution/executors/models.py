"""Data models for code execution.

Defines execution context, results and execution metrics.

[INPUT]
- core.security.redact::redact_sensitive_text, core.security.redact::close_open_key (POS: credential masking of an output, and the end marker of a private key the output stops inside)
- executors.error_hints::generate_error_hint (POS: the next step a failed execution carries, from its error category and error text)
- executors.mcp_config::MCPConfigItem (POS: MCP server entry a script run can call; type only)
- utils.runtime.cancellation::CancellationToken (POS: request-level cancellation flag; type only)

[OUTPUT]
- AsyncProcessProtocol: Subprocess handle exposed by CodeExecutor (stdio MCP and similar).
- ExecutionContext: Execution context (framework layer).
- ExecutionResult: Execution result.

[POS]
Data models for code execution.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from myrm_agent_harness.toolkits.code_execution.executors.error_hints import generate_error_hint

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.executors.mcp_config import MCPConfigItem
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken


@runtime_checkable
class AsyncProcessProtocol(Protocol):
    """Subprocess handle exposed by CodeExecutor (stdio MCP and similar).

    ``stdout`` and ``stderr`` are ``asyncio.StreamReader``-like. The background-job registry reads them with
    ``await read(n)``, which returns up to ``n`` bytes as soon as any are available and ``b""`` at end of stream;
    it skips a stream that has no ``read``.
    """

    @property
    def stdin(self) -> object: ...

    @property
    def stdout(self) -> object: ...

    @property
    def stderr(self) -> object: ...

    async def wait(self) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


@dataclass
class ExecutionContext:
    """Execution context (framework layer)."""

    code: str
    original_code: str | None = None
    args: list[str] | None = None
    session_id: str | None = None
    work_dir: str = "/workspace"
    enter_work_dir: bool = False
    """Start the command in ``work_dir`` whichever directory its shell is in, leaving the shell where it was.

    Set for a skill command: its paths are relative to the skill's directory, and a shell that has served earlier
    commands is not there.
    """
    workspace_root: str | None = None
    active_skills: list[str] | None = None
    allowed_credential_issuers: list[str] | None = None
    """OAuth issuer keys to inject from user_credentials_ctx.

    None = inject all session credentials (generic bash).
    [] = inject none.
    Non-empty = inject only listed issuers (skill-scoped bash).
    """
    allow_network: bool = False
    allowed_hosts: frozenset[str] | None = None
    timeout: int = 60
    max_memory_mb: int = 2048
    max_cpu_cores: float = 2.0
    env: dict[str, str] | None = None
    skill_env: dict[str, str] | None = None
    """Settings the user saved for the skill this command belongs to (``env`` carries them as well).

    A shell takes the non-secret ones from ``env``. The secret-named ones are never exported into the shell:
    they reach the commands of this skill only, each for the length of that command (``build_command_env``).
    """
    mcp_config: list[MCPConfigItem] | None = None
    readonly_workspace: bool = False
    harness_owned: bool = False
    """True for a background process the harness owns and shares across agents (MCP stdio servers).

    Such a process runs outside the running agent's capability scope and is not execution evidence: it
    serves many agents, so it must not inherit the capability of whichever agent happened to start it.
    Every other background process, notably the bash tool's ``run_in_background``, belongs to the agent
    that started it, so omitting the flag keeps it bound by that agent's capability.
    """
    additional_readonly_paths: tuple[str, ...] = ()
    """Extra read-only directories allowed for this command (command security whitelist).

    Used by post-episode graders (e.g. eval ``test_suite``) to mount external
    grading assets that live outside the agent workspace. Agent-runtime bash
    does not set this, so those assets stay unreachable during execution.
    """
    cancel_token: CancellationToken | None = None
    """Token of the request that issued the command; cancelling it stops the command while it runs.

    Only the agent-facing tools set it. Housekeeping commands (workspace cleanup, goal verification) leave it unset
    so a stopped request never cuts them short.
    """


@dataclass
class ExecutionResult:
    """Execution result.

    Output safety: stdout/stderr are auto-truncated and scrubbed across all
    execution backends, and an output that ends inside a private key leaves it closed. MCP call markers in stdout are
    the one exemption (``common.mcp_markers``): scrubbing would destroy them; the host scrubs what it decodes.
    """

    success: bool | None = None
    result: object | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    error_category: str | None = None
    error_hint: str | None = None
    plots: list[str] = field(default_factory=list)
    execution_time: float = 0.0
    container_id: str | None = None
    generated_files: list[str] = field(default_factory=list)
    exit_code: int | None = None
    """Originating OS process exit code (if applicable)."""
    network_open: bool | None = None
    """Whether the sandbox let the command reach the network; ``None`` when the executor does not know."""

    def __post_init__(self) -> None:
        from myrm_agent_harness.toolkits.code_execution.executors.common.executor_utils import (
            truncate_output,
        )
        from myrm_agent_harness.toolkits.code_execution.executors.common.mcp_markers import (
            scrub_outside_markers,
        )

        self.stdout = scrub_outside_markers(truncate_output(self.stdout), _scrub_program_output)
        self.stderr = _scrub_program_output(truncate_output(self.stderr))

        if self.success is None:
            if self.exit_code is not None:
                self.success = self.exit_code == 0
            else:
                self.success = self.error is None

        if self.success is False and self.error_category is None:
            self.error_category = classify_execution_error(self)

        if self.success is False and self.error_hint is None:
            self.error_hint = generate_error_hint(self)


_ERROR_PATTERNS: list[tuple[str, list[str]]] = [
    ("timeout", ["timeout", "timed out", "TimeoutError"]),
    (
        "oom",
        [
            "out of memory",
            "MemoryError",
            "OOMKilled",
            "Cannot allocate memory",
            "exit code 137",
        ],
    ),
    ("sandbox_ro", ["Read-only file system", "EROFS"]),
    (
        "network_blocked",
        [
            "Network access is blocked by sandbox policy",
            "urllib.error.URLError",
            "ConnectionRefusedError",
            "NewConnectionError",
            "Name or service not known",
            "Temporary failure in name resolution",
            "Network is unreachable",
        ],
    ),
    (
        "permission_denied",
        ["Permission denied", "PermissionError", "EACCES", "Operation not permitted"],
    ),
    ("syntax", ["SyntaxError", "IndentationError", "TabError", "syntax error"]),
    ("import", ["ModuleNotFoundError", "ImportError", "No module named"]),
    (
        "not_found",
        ["FileNotFoundError", "No such file or directory", "command not found"],
    ),
]


def _margin_lines(text: str) -> str:
    """The lines of ``text`` that start at the margin.

    A traceback indents its frame lines and the source line under each, and a source line names what it calls
    (``urlopen(url, timeout=3)``) rather than how the call failed; the exception that ends the traceback sits at the
    margin.
    """
    return "\n".join(line for line in text.split("\n") if not line.startswith((" ", "\t")))


def classify_execution_error(result: ExecutionResult) -> str | None:
    """Classify an execution error into a structured category.

    The category comes from the exit code, else from the lines of the output that start at the margin.
    ``network_blocked`` is ruled out where the sandbox let the network through: a refused connection or a failed
    lookup is then an ordinary failure of the command.
    """
    if result.success:
        return None

    if result.exit_code is not None:
        if result.exit_code == 124:
            return "timeout"
        if result.exit_code in (137, -9):
            return "oom"
        if result.exit_code == 127:
            return "not_found"

    combined = _margin_lines("\n".join(filter(None, [result.error, result.stderr, result.stdout[:500]])))
    for category, patterns in _ERROR_PATTERNS:
        if category == "network_blocked" and result.network_open:
            continue
        if any(pattern in combined for pattern in patterns):
            return category

    return "unknown"


_PATH_SCRUB_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"/(Users|home)/[^/\s\"'<>)]+"), "<HOME>"),
    (re.compile(r"\\/(Users|home)\\/[^/\\\s\"'<>)]+"), "<HOME>"),
    (re.compile(r"[a-zA-Z]:\\Users\\[^\s\"'<>)]+"), "<HOME>"),
    (re.compile(r"(?i)/(tmp|private|var|etc|opt|usr)/[^/\s\"'<>)]+"), "<ABS_PATH>"),
]


def scrub_sensitive_info(text: str) -> str:
    """Scrub sensitive information from text: absolute paths + credential tokens.

    Path scrubbing (unique to this function): replaces host-identifying paths
    like ``/Users/xxx`` with ``<HOME>`` to prevent host privacy leakage.

    Credential scrubbing: delegates to ``redact_sensitive_text`` which covers
    30+ API key prefixes, ENV/JSON/Header/DB/URL/CLI patterns with ReDoS-safe
    bounded replace.
    """
    if not text:
        return text

    for pattern, replacement in _PATH_SCRUB_PATTERNS:
        text = pattern.sub(replacement, text)

    from myrm_agent_harness.core.security.redact import redact_sensitive_text

    return redact_sensitive_text(text)


def _scrub_program_output(text: str) -> str:
    """``scrub_sensitive_info`` of a stretch of a program's output, ended outside any private key.

    Masking takes a header with no end marker for a key that runs to the end of its text, so output that stops inside
    a key (a program stopped while it printed one, a document that quotes the header) is masked up to its end and
    stays open. Whatever is put behind it later (the other stream, the read-back footer of an evicted output, the
    exit code) is masked with it by the next pass; closed here, the key ends where the output ends.
    """
    from myrm_agent_harness.core.security.redact import close_open_key

    return close_open_key(scrub_sensitive_info(text))


@dataclass
class ExecutionMetrics:
    """Cumulative execution statistics for monitoring and telemetry."""

    total_executions: int = 0
    total_python: int = 0
    total_bash: int = 0
    total_success: int = 0
    total_failures: int = 0
    total_time: float = 0.0
    max_time: float = 0.0
    error_counts: dict[str, int] = field(default_factory=dict)
    _start_time: float = field(default_factory=time.monotonic)

    @property
    def execution_count(self) -> int:
        return self.total_executions

    @property
    def error_count(self) -> int:
        return self.total_failures

    @property
    def total_time_ms(self) -> float:
        return self.total_time * 1000

    def record(self, result: ExecutionResult, execution_type: Literal["python", "bash"]) -> None:
        """Record a single execution result."""
        self.total_executions += 1

        if execution_type == "python":
            self.total_python += 1
        else:
            self.total_bash += 1

        if result.success:
            self.total_success += 1
        else:
            self.total_failures += 1
            category = result.error_category or "unknown"
            self.error_counts[category] = self.error_counts.get(category, 0) + 1

        self.total_time += result.execution_time
        if result.execution_time > self.max_time:
            self.max_time = result.execution_time

    @property
    def avg_time(self) -> float:
        """Average execution time in seconds."""
        return self.total_time / self.total_executions if self.total_executions > 0 else 0.0

    @property
    def success_rate(self) -> float:
        """Success rate as a fraction (0.0 to 1.0)."""
        return self.total_success / self.total_executions if self.total_executions > 0 else 0.0

    @property
    def uptime(self) -> float:
        """Seconds since metrics were created."""
        return time.monotonic() - self._start_time

    def to_dict(self) -> dict[str, object]:
        """Export metrics as a dictionary for structured logging and reporting."""
        return {
            "total_executions": self.total_executions,
            "python_executions": self.total_python,
            "bash_executions": self.total_bash,
            "success_count": self.total_success,
            "failure_count": self.total_failures,
            "success_rate": round(self.success_rate, 4),
            "total_time_seconds": round(self.total_time, 3),
            "total_time_ms": round(self.total_time_ms, 3),
            "avg_time_seconds": round(self.avg_time, 3),
            "max_time_seconds": round(self.max_time, 3),
            "uptime_seconds": round(self.uptime, 1),
            "execution_count": self.execution_count,
            "error_count": self.error_count,
            "error_counts": dict(self.error_counts),
        }
