"""[INPUT]
- （无跨模块依赖）

[OUTPUT]
- get_tool_timeout: 按工具名与参数推导默认超时
- is_self_timed: 工具是否自带时钟与重试（执行器不设期限、只跑一次）

[POS]
`_tool_helpers/` 的超时策略；只读工具名与参数。
"""

from __future__ import annotations

# A delegation owns the clock of the agent it starts. An external agent's turn limit (``RuntimeConfig.timeout_seconds``)
# stands still while a person decides on one of its permission requests and the delegation retries a transient failure
# itself; a subagent runs for the time of its own configuration (``SubagentConfig.timeout_seconds``, which a type may
# leave open), and delegating the same task again is refused as a repeat. A wall-clock deadline of the executor would
# cut work that is in order, and replaying it would start the delegated agent over (a second run, a second question to
# the person), so the executor leaves the clock and the retry of these tools to the tool.
SELF_TIMED_TOOLS: frozenset[str] = frozenset({"invoke_acp_agent_tool", "delegate_task_tool"})


def is_self_timed(tool_name: str) -> bool:
    """Whether the tool keeps its own clock and retry: the executor gives it no deadline and runs it once."""
    return tool_name in SELF_TIMED_TOOLS


def get_tool_timeout(tool_name: str, tool_args: dict[str, object] | None = None) -> float:
    """Get timeout for tool based on name pattern matching (zero-config).

    When a tool's input schema declares an explicit ``timeout`` argument (e.g.
    ``bash_code_execute_tool``), the caller supplies ``tool_args`` so the executor
    honors it for long-running commands instead of silently killing them at the
    zero-config default.

    Returns:
        Timeout in seconds: 300s for media generation (image, video, speech), 120s for
        shell/browser/mcp, 30s for file I/O, 60s default. An explicit
        ``tool_args["timeout"]`` on shell/browser/mcp floats the floor up to it (clamped
        to 600s, matching the ``BashInput.timeout`` max).

    The executor cuts a call that outlives this deadline and runs it once more, so a
    tool whose own HTTP timeout is longer would be cut mid-request and started over;
    the deadline of a tool therefore stays above the timeout the tool enforces itself.
    """
    base = 60.0
    if tool_name.startswith(("image_tool", "video_tool", "tts_generate")):
        base = 300.0
    elif tool_name.startswith(("bash", "browser", "mcp_")):
        base = 120.0
    elif tool_name.startswith(("file_read", "file_write", "file_edit", "glob", "grep")):
        base = 30.0

    explicit = tool_args and tool_args.get("timeout")
    if (
        tool_name.startswith(("bash", "browser", "mcp_"))
        and isinstance(explicit, int)
        and not isinstance(explicit, bool)
        and explicit > 0
    ):
        return min(float(explicit), 600.0)
    return base
