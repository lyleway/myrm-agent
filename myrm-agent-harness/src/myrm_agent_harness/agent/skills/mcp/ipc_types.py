"""PTC IPC 的线协议类型与调用方范围

[INPUT]
- core.security.types::PathPolicy (POS: the path zones of a run's security configuration)
- skill_set::McpSkillSet, NO_MCP_SKILLS (POS: the MCP skills one agent can call from a script)
- result_images::ResultImageStore (POS: saves the pictures a tool returns to a script as files and records where they went)
- langchain_core.runnables::RunnableConfig (POS: the active run's config, which carries its StreamWriter)

[OUTPUT]
- IPCCallContext: Frozen per-call context (session_id, workspace_root, trace_id, run_config).
- ipc_call_context_var / get_ipc_call_context: ContextVar and accessor for builtin handlers.
- CallerScope: Whom the script's calls are made for; fixed by the host when the server starts, carrying the run's
  RunnableConfig so handlers emit into that run's stream.
- IPCEndpoint: What the generated client needs to reach one server (path/port, token, marker nonce).
- MCPIPCRequest / MCPIPCResponse: Wire types.

[POS]
Types shared by the IPC server (``ipc_proxy``), its policy gates (``ipc_request_policy``), the endpoint that starts it
(``ipc_endpoint``) and the bash tool that fixes its scope. The caller's identity is the server's, not the request's: a
script can write to the socket itself, so nothing in a request may say whose run it is.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import BaseModel

from myrm_agent_harness.agent.skills.mcp.result_images import ResultImageStore
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, McpSkillSet
from myrm_agent_harness.core.security.types import PathPolicy

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig


@dataclass(frozen=True, slots=True)
class IPCCallContext:
    """Per-call context for IPC handlers (notify/...).

    Set by the IPC server before dispatching to a builtin handler. Read via
    :func:`get_ipc_call_context`. Frozen so handlers cannot mutate it.
    """

    session_id: str | None
    workspace_root: str | None
    trace_id: str
    run_config: RunnableConfig | None = field(default=None, compare=False, repr=False)
    """The LangGraph config of the run this call belongs to, copied from the server's scope for handlers that emit
    into that run's stream. A carrier, not part of the call's identity: it stays out of equality and hashing, and the
    callbacks and session ids inside it stay out of the repr."""


ipc_call_context_var: ContextVar[IPCCallContext | None] = ContextVar("ipc_call_context", default=None)


def get_ipc_call_context() -> IPCCallContext | None:
    """Return the current IPC call context, or None if outside an IPC dispatch."""
    return ipc_call_context_var.get()


@dataclass(frozen=True, slots=True)
class CallerScope:
    """Whom a server's calls are made for, fixed by the host when the server starts.

    The script can write to the socket itself, so nothing in a request may say which session it
    belongs to, which workspace it may touch, or whether the run is read-only: every policy and
    budget decision reads these values from the server instead.
    """

    session_id: str | None = None
    agent_id: str | None = None
    """Agent identity for MCP scope-gate policy lookup; distinct from session_id."""
    workspace_root: str | None = None
    readonly_workspace: bool = False
    """True when the run holds a read-only capability handle: the server then refuses every MCP tool.
    Carried here, not read from the capability ContextVar, because the handler runs in the server's task,
    which cannot observe the calling run's handle."""
    script_file: bool = False
    """True when the run is a saved script file: the host approved the command, never the file's code, so the
    server refuses every MCP tool."""
    path_policy: PathPolicy = field(default_factory=PathPolicy)
    """The path zones the run's security configuration sets; the path floor judges every path a request names against
    them. The default zones when none reached the host."""
    tool_call_id: str = ""
    """The bash call the script runs in, for audit lines and hook events; empty outside a tool call."""
    script_tools: frozenset[str] | None = None
    """The prefixed names of every tool the script's imports reach, read from its code when the host could read it
    whole; the server then refuses any other tool. ``None`` when the code could not be read: a person read it before
    it ran, or no one did, and the server limits it no further."""
    script_approved: bool = False
    """True when a person approved this script call by call from its code (not the allowlist, not YOLO mode, not a
    reviewer). Only then may a payment the script makes go through."""
    mcp_skills: McpSkillSet = NO_MCP_SKILLS
    """The MCP skills of the agent the run belongs to: the only tools a request of this server can reach. Every name
    a gate judges and every tool the proxy calls is resolved in this set."""
    result_images: ResultImageStore = field(default_factory=ResultImageStore, compare=False)
    """Where the pictures a tool returns to the script are saved: a script receives a reference to the file, never the
    pixels. The host reads the paths back after the run; the default store saves nothing and turns every picture
    into a note. A recorder, not part of whom the scope serves, so it stays out of equality."""
    run_config: RunnableConfig | None = field(default=None, compare=False, repr=False)
    """The LangGraph config of the run the server serves, so a handler can emit into that run's stream. Carried per
    execution like ``result_images``, never looked up by session: two executions of one session overlap, and each
    must reach its own stream. A carrier, not part of whom the scope serves, so it stays out of equality; the
    callbacks and session ids inside it stay out of the repr."""


@dataclass(frozen=True, slots=True)
class IPCEndpoint:
    """How the generated in-script client reaches one IPC server and authenticates to it."""

    socket_path: str
    tcp_port: int
    """Loopback port on the non-POSIX transport, else 0."""
    auth_token: str
    trace_nonce: str
    """Authenticates in-script call markers on stdout: the host accepts only markers carrying it, so text
    returned by a tool (a web page, an API payload) cannot forge a citation or cut a real marker short."""


class MCPIPCRequest(BaseModel):
    """PTC IPC 请求；调用方范围不在其中（见 ``CallerScope``），请求里多出的字段被忽略。"""

    skill_name: str
    tool_name: str
    params: dict[str, object]
    trace_id: str = ""
    """Log correlation only; budgets are keyed by the server, which the script cannot re-key."""
    auth_token: str | None = None
    """Bearer token of this server; the server rejects requests that omit or fake it."""


class MCPIPCResponse(BaseModel):
    """MCP IPC 响应"""

    success: bool
    result: object | None = None
    error: str | None = None
