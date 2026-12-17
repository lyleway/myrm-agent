"""The prompt commands of the scripted agent that call the client back, and the report each one returns.

``MockAcpAgent._run_script`` answers a prompt that is one of these commands (their protocol is documented in
``_mock_acp_agent.py``): the introspection reports (``/argv``, ``/mode``, ...), a permission request (``/permission``),
a file write (``/write``, ``/edit``), a story around a tool call (``/story``) and a notification the client receives
(``/notify``). They are a mixin of ``MockAcpAgent``: they use the connection and the session state the agent holds.
"""

from __future__ import annotations

import json
import sys
from typing import Protocol, TypedDict, TypeGuard, get_args, runtime_checkable

import acp
from acp.schema import (
    AgentMessageChunk,
    ClientCapabilities,
    FileEditToolCallContent,
    Implementation,
    PermissionOption,
    StopReason,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    ToolKind,
)

_OPTIONS = [
    PermissionOption(option_id="allow-once", name="Allow once", kind="allow_once"),
    PermissionOption(option_id="allow-always", name="Allow always", kind="allow_always"),
    PermissionOption(option_id="reject-once", name="Reject once", kind="reject_once"),
    PermissionOption(option_id="reject-always", name="Reject always", kind="reject_always"),
]


def _failure(verb: str, error: acp.RequestError) -> str:
    """How a JSON-RPC error from the client reads in a report: the code, the message and the error's data."""
    return f"[{verb}] error {error.code} {error} {json.dumps(error.data)}"


_STOP_REASONS: frozenset[str] = frozenset(get_args(StopReason))


def _is_stop_reason(value: str) -> TypeGuard[StopReason]:
    return value in _STOP_REASONS


class _Notification(TypedDict):
    """The JSON a ``/notify`` prompt carries."""

    method: str
    params: object


class _PermissionArgs(TypedDict, total=False):
    """The JSON a ``/permission`` or ``/edit`` prompt carries: the tool call the agent asks the client about."""

    kind: ToolKind
    title: str
    raw_input: object
    locations: list[str]
    diff_path: str
    meta: dict[str, object]


class _WriteArgs(TypedDict):
    """The JSON a ``/write`` or ``/edit`` prompt carries: the file to write and the content to write into it."""

    path: str
    content: str


@runtime_checkable
class _Wire(Protocol):
    """The SDK connection under the client."""

    async def send_notification(self, method: str, params: object = None) -> None: ...


class ScriptedPrompts:
    """The scripted prompts of MockAcpAgent: each one reports what the client did or said back."""

    # The state MockAcpAgent holds for the prompts: the connection to the client, what the client introduced itself
    # with and offered, and the records of the sessions.
    _conn: acp.Client | None
    _client_capabilities: ClientCapabilities | None
    _client_info: Implementation | None
    _history: dict[str, list[str]]
    _mcp_servers: dict[str, list[dict[str, object]]]
    _modes: dict[str, str]
    _roots: dict[str, list[str]]
    _stop_reason: StopReason | None

    @property
    def _client(self) -> acp.Client:
        assert self._conn is not None, "the agent is not connected to a client"
        return self._conn

    async def _run_script(self, session_id: str, text: str) -> str | None:
        """The report of a ``/permission``, ``/write``, ``/edit`` or introspection prompt, or None for any other prompt."""
        verb, _, rest = text.partition(" ")
        if verb == "/argv":
            return f"[argv] {json.dumps(sys.argv[1:])}"
        if verb == "/mode":
            return f"[mode] {self._modes.get(session_id)}"
        if verb == "/capabilities":
            offered = self._client_capabilities
            dumped = None if offered is None else offered.model_dump(exclude_none=True)
            return f"[capabilities] {json.dumps(dumped, sort_keys=True)}"
        if verb == "/client":
            introduced = None if self._client_info is None else self._client_info.model_dump(exclude_none=True)
            return f"[client] {json.dumps(introduced, sort_keys=True)}"
        if verb == "/session":
            return f"[session] {session_id}"
        if verb == "/history":
            return f"[history] {'|'.join(self._history[session_id][:-1])}"
        if verb == "/story":
            return await self._tell_around_a_tool_call(session_id)
        if verb == "/mcp":
            return f"[mcp] {json.dumps(self._mcp_servers.get(session_id, []), sort_keys=True)}"
        if verb == "/roots":
            return f"[roots] {json.dumps(self._roots.get(session_id, []))}"
        if verb == "/stop":
            if not _is_stop_reason(rest):
                raise ValueError(f"/stop takes an ACP stop reason, not {rest!r}")
            self._stop_reason = rest
            return f"[stop] {rest}"
        if verb == "/notify":
            return await self._notify(json.loads(rest))
        if verb not in ("/permission", "/write", "/edit"):
            return None
        args = json.loads(rest)
        try:
            if verb == "/permission":
                return await self._ask(session_id, args)
            if verb == "/write":
                return await self._write(session_id, args)
            # ``/edit``: an agent that edits asks for permission first, then writes the file it named.
            asked = await self._ask(
                session_id, {"kind": "edit", "title": f"Edit {args['path']}", "locations": [args["path"]]}
            )
            return f"{asked} {await self._write(session_id, args)}"
        except Exception as error:
            # Reported instead of raised, so a test sees what broke rather than a bare JSON-RPC "Internal error".
            return f"[{verb[1:]}] crashed {type(error).__name__}: {error}"

    async def _notify(self, args: _Notification) -> str:
        """Send a notification outside the ACP method names (the SDK itself sends only ``_``-prefixed ones)."""
        # The SDK's client object holds the connection that sends any method name, as ``_conn``.
        wire = getattr(self._client, "_conn", None)
        if not isinstance(wire, _Wire):
            raise RuntimeError("the client holds no connection to send a notification through")
        await wire.send_notification(args["method"], args["params"])
        return f"[notify] {args['method']}"

    async def _tell_around_a_tool_call(self, session_id: str) -> str:
        """Say "before", run a tool call, and leave "after" to be said as the prompt's reply."""
        await self._client.session_update(
            session_id=session_id, update=AgentMessageChunk(content=TextContentBlock(text="before"))
        )
        await self._client.session_update(
            session_id=session_id, update=ToolCallStart(tool_call_id="story-1", title="Read", kind="read")
        )
        await self._client.session_update(
            session_id=session_id, update=ToolCallProgress(tool_call_id="story-1", status="completed")
        )
        return "after"

    async def _ask(self, session_id: str, args: _PermissionArgs) -> str:
        tool_call = ToolCallUpdate(
            tool_call_id="call-1",
            kind=args.get("kind"),
            title=args.get("title"),
            raw_input=args.get("raw_input"),
            field_meta=args.get("meta"),
            locations=[ToolCallLocation(path=path) for path in args.get("locations", [])] or None,
            content=[FileEditToolCallContent(type="diff", path=args["diff_path"], new_text="new")]
            if "diff_path" in args
            else None,
        )
        response = await self._client.request_permission(session_id=session_id, tool_call=tool_call, options=_OPTIONS)
        return f"[permission] {response.outcome.outcome} {getattr(response.outcome, 'option_id', '')}".strip()

    async def _write(self, session_id: str, args: _WriteArgs) -> str:
        try:
            await self._client.write_text_file(session_id=session_id, path=args["path"], content=args["content"])
        except acp.RequestError as error:
            return _failure("write", error)
        return "[write] ok"
