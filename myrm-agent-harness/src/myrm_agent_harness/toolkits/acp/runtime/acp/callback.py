"""ACP callback handler for the AcpRuntime backend.

Implements the acp.Client callback interface: streams RuntimeEvent instances
through an asyncio.Queue for real-time consumption by AcpRuntime._do_run_turn.
Also answers permission requests (``permission_policy``) and serves the agent's file writes
inside the workspace and the turn's extra folders, reporting every refusal and failure to the agent as a
JSON-RPC error.

[INPUT]
- toolkits.acp.types::PermissionBroker, RuntimeConfig, RuntimeEvent, normalize_workspace (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- toolkits.acp.runtime.acp.permission_policy::AcpPermissionPolicy (POS: How a turn of an ACP agent is answered when the agent asks to do something)
- toolkits.acp.runtime.acp.refused_callbacks::RefusedCallbacks (POS: The client callbacks a host does not serve, each refused as ``method not found``)
- toolkits.acp.runtime.event_text::paragraph_break (POS: Texts shared by the runtimes)
- acp (POS: ACP SDK; optional extra, imported when a callback runs)

[OUTPUT]
- AcpCallbackHandler: Implements acp.Client callbacks for the ACP runtime.
- StartupPrelude: The startup text an adapter sent as it created a session, which the turn of that session drops.
- client_capabilities: What the host offers the agent in ``initialize``: exactly what the handler serves.

[POS]
ACP callback handler for the AcpRuntime backend. It receives the SDK's own typed objects. A file is written as
bytes, so what the agent writes is what lands on disk (line endings included). It serves no file reads: the
runtime does not offer them, because the agent shares the host's disk and a refusal to read a file that does not
exist yet (the way a new file is told apart from an existing one) is not understood by every agent.
Updates are the turn's output only once the turn begins: the history an agent replays on ``session/load`` arrives
before it and is dropped by ``begin_turn``, and the messages an agent streams on either side of a tool call are set
apart by a blank line. A new session's startup text (``StartupPrelude``) is dropped the one time it is the first
message of that session.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from myrm_agent_harness.core.security.path import is_within_boundary
from myrm_agent_harness.toolkits.acp.runtime.acp.permission_policy import AcpPermissionPolicy
from myrm_agent_harness.toolkits.acp.runtime.acp.refused_callbacks import RefusedCallbacks
from myrm_agent_harness.toolkits.acp.runtime.acp.tool_calls import ToolCallLedger, as_tool_call_update
from myrm_agent_harness.toolkits.acp.runtime.event_text import paragraph_break
from myrm_agent_harness.toolkits.acp.status_updates import unapproved_write_event
from myrm_agent_harness.toolkits.acp.types import (
    PermissionBroker,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
    normalize_workspace,
)

if TYPE_CHECKING:
    from acp.schema import (
        ClientCapabilities,
        PermissionOption,
        RequestPermissionResponse,
        ToolCallUpdate,
        WriteTextFileResponse,
    )
    from pydantic import BaseModel

logger = logging.getLogger(__name__)

# JSON-RPC implementation-defined error: the user (or the absence of anyone to ask) refused the write.
_PERMISSION_DENIED_CODE = -32001


def client_capabilities() -> ClientCapabilities:
    """What the host offers an agent in ``initialize``: the one file operation it governs, a write.

    No file reads. The agent shares the host's disk, so a read offered here is only a second reader that can disagree
    with the agent's own, and not every agent understands its refusal: Gemini (0.71.1) tells a new file from an
    existing one by reading it, takes the error for "not found" for a failure, and then cannot create the file at all.
    """
    from acp.schema import ClientCapabilities, FileSystemCapabilities

    return ClientCapabilities(fs=FileSystemCapabilities(read_text_file=False, write_text_file=True), terminal=False)


def _resolve_safe_path(path_str: str, cwd: str, roots: Sequence[str] = ()) -> Path | None:
    """Resolve path within cwd or one of the extra folders ``roots``, returning None if outside all of them."""
    try:
        candidate = Path(path_str)
        if not candidate.is_absolute():
            candidate = Path(cwd) / candidate
        resolved = candidate.resolve()
        if any(is_within_boundary(resolved, folder) for folder in (cwd, *roots)):
            return resolved
        return None
    except (ValueError, OSError):
        return None


def _get_attr(obj: object, *keys: str) -> object | None:
    """Extract an attribute from an object or dict by trying multiple keys."""
    for key in keys:
        val: object | None = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
        if val is not None:
            return val
    return None


def _extract_text_content(content: object) -> str | None:
    """Extract text from an ACP content block."""
    if content is None:
        return None
    content_type = _get_attr(content, "type")
    if content_type == "text":
        text = _get_attr(content, "text")
        return str(text) if text is not None else None
    return None


def _tool_output_text(content: object) -> str:
    """The readable text of a tool call's content blocks: its text, and the files its edits touched."""
    if not isinstance(content, Sequence) or isinstance(content, str):
        return ""
    lines: list[str] = []
    for item in content:
        kind = _get_attr(item, "type")
        if kind == "content":
            text = _extract_text_content(_get_attr(item, "content"))
            if text:
                lines.append(text)
        elif kind == "diff":
            lines.append(f"Edited {_get_attr(item, 'path')}")
    return "\n".join(lines)


def _tool_output(update: object, content: object) -> str:
    """The readable output of a finished tool call: its content's text, else the terminal output its metadata carries.

    A shell that runs in a terminal keeps its output in the metadata of the update; its content is a reference to that
    terminal, which carries no text, so the content alone would leave the result of the call empty.
    """
    text = _tool_output_text(content)
    if text:
        return text
    meta = _get_attr(update, "field_meta", "_meta")
    terminal = meta.get("terminal_output") if isinstance(meta, dict) else None
    return terminal if isinstance(terminal, str) else ""


class StartupPrelude(NamedTuple):
    """The text an adapter sends once as a session is created, ahead of the output of its first prompt."""

    agent_session_id: str
    text: str


class AcpCallbackHandler(RefusedCallbacks):
    """Implements acp.Client callbacks for the ACP runtime; the callbacks it does not serve are refused by its base.

    Streams RuntimeEvent instances through an asyncio.Queue for real-time
    consumption by AcpRuntime._do_run_turn.
    """

    def __init__(self, config: RuntimeConfig, *, agent: str, workspace: str) -> None:
        self._config = config
        # The host's id of the running turn: the id every event of the turn carries.
        self._session_id = ""
        self._cwd = normalize_workspace(workspace)
        # The extra folders the running turn's session was opened with: the agent's files there are served too.
        self._roots: tuple[str, ...] = ()
        self._policy = AcpPermissionPolicy(config.permission_mode, agent, self._cwd)
        self._ledger = ToolCallLedger()
        self._event_queue: asyncio.Queue[RuntimeEvent | None] = asyncio.Queue()
        # The last characters of the text streamed this turn, and whether a tool call has come since.
        self._text_tail = ""
        self._break_pending = False
        # The startup text of the session the turn runs in, until that session's first message has been checked.
        self._startup: StartupPrelude | None = None

    @property
    def event_queue(self) -> asyncio.Queue[RuntimeEvent | None]:
        return self._event_queue

    def begin_turn(
        self,
        permissions: PermissionBroker | None,
        session_id: str,
        read_only_servers: Collection[str] = (),
        roots: Sequence[str] = (),
        startup: StartupPrelude | None = None,
    ) -> None:
        """Start the turn ``session_id`` (the host's id for it): ``permissions`` is who is asked while it runs.

        The tools of ``read_only_servers`` (MCP servers the host declared ``read_only``) run without asking.
        ``roots`` are the extra folders the session runs with: the agent's file writes there are served like the
        ones in the workspace.

        What the agent sent before is not the turn's output and is dropped: the history of a session it was given
        back with ``session/load``, which the SDK has handed over in full by the time that call returns.

        ``startup`` is the startup text of the session the turn runs in, when the adapter just created that session.
        """
        self._session_id = session_id
        self._roots = tuple(roots)
        self._text_tail = ""
        self._break_pending = False
        self._startup = startup
        while not self._event_queue.empty():
            try:
                self._event_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._ledger.begin_turn()
        self._policy.begin_turn(permissions, session_id, read_only_servers)

    def end_turn(self) -> None:
        """End the turn: nobody is asked for what the agent still does after it, and a request that waits is cancelled."""
        self._roots = ()
        self._policy.end_turn()

    def mark_done(self, stop_reason: str) -> None:
        """Signal that the prompt has completed. Pushes a DONE event + sentinel."""
        self._event_queue.put_nowait(create_event(RuntimeEventType.DONE, self._session_id, stop_reason=stop_reason))
        self._event_queue.put_nowait(None)

    def on_connect(self, conn: object) -> None:
        pass

    def _push_event(self, event: RuntimeEvent) -> None:
        """Push a RuntimeEvent to the queue for real-time consumption."""
        self._event_queue.put_nowait(event)

    async def session_update(
        self,
        session_id: str,
        update: BaseModel,
        **kwargs: object,
    ) -> None:
        """Convert session_update events to RuntimeEvents and push to queue."""
        update_type = _get_attr(update, "session_update", "sessionUpdate")
        content = _get_attr(update, "content")

        if update_type == "agent_message_chunk":
            text = _extract_text_content(content)
            if text and not self._is_startup_text(session_id, text):
                text = self._message_text(text)
                self._push_event(create_event(RuntimeEventType.TEXT_DELTA, self._session_id, content=text))

        elif update_type == "tool_call":
            self._ledger.record(as_tool_call_update(update))
            title = str(_get_attr(update, "title") or "unknown")
            # What the agent says next is a new message; it is set apart from the one before the call.
            self._break_pending = True
            tool_call_id = str(_get_attr(update, "tool_call_id", "toolCallId") or title)
            self._push_event(
                create_event(
                    RuntimeEventType.TOOL_START,
                    self._session_id,
                    tool_name=title,
                    tool_call_id=tool_call_id,
                )
            )

        elif update_type == "tool_call_update":
            call = self._ledger.record(as_tool_call_update(update))
            status = str(_get_attr(update, "status") or "")
            if status in ("completed", "failed"):
                tool_id = str(_get_attr(update, "tool_call_id", "toolCallId") or "")
                self._push_event(
                    create_event(
                        RuntimeEventType.TOOL_RESULT,
                        self._session_id,
                        tool_call_id=tool_id,
                        output=_tool_output(update, content),
                        is_error=(status == "failed"),
                    )
                )
                if status == "completed" and self._policy.unapproved_write(call):
                    logger.warning("acp_unapproved_write session=%s tool_call=%s", self._session_id, tool_id)
                    self._push_event(unapproved_write_event(self._session_id, tool_id))

        elif update_type == "agent_thought_chunk":
            text = _extract_text_content(content)
            if text:
                self._push_event(create_event(RuntimeEventType.REASONING_DELTA, self._session_id, content=text))

    def _message_text(self, text: str) -> str:
        """``text`` of the agent's message, set apart from what it said before the tool call that came between."""
        if self._break_pending:
            self._break_pending = False
            text = paragraph_break(self._text_tail, text) + text
        self._text_tail = (self._text_tail + text)[-2:]
        return text

    def _is_startup_text(self, agent_session_id: str, text: str) -> bool:
        """Whether ``text`` is the startup text of ``agent_session_id``, which is not the turn's output.

        The adapter sends its startup text right after it creates the session, before any reply, so only the
        session's first message can be it. Checking that one message, once, keeps a reply that repeats the text from
        being dropped.
        """
        startup = self._startup
        if startup is None or startup.agent_session_id != agent_session_id:
            return False
        self._startup = None
        return text == startup.text

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: object,
    ) -> RequestPermissionResponse:
        """Answer the agent's request for permission to run a tool call, by the backend's permission mode.

        The request may omit what the agent said of the call when it started: those fields are taken from the ledger.
        """
        return await self._policy.answer(self._ledger.complete(tool_call), options)

    async def write_text_file(
        self,
        session_id: str,
        path: str,
        content: str,
        **kwargs: object,
    ) -> WriteTextFileResponse:
        """Write a file inside the workspace or the turn's extra folders, byte for byte, once the permission mode allows it."""
        from acp import RequestError
        from acp.schema import WriteTextFileResponse

        resolved = _resolve_safe_path(path, self._cwd, self._roots)
        if resolved is None:
            logger.warning("acp_file_write_outside_workspace path=%s", path)
            raise RequestError.invalid_params({"path": path, "reason": "the path is outside the workspace"})
        if not await self._policy.allows_write(str(resolved)):
            logger.info("acp_file_write_refused path=%s", path)
            raise RequestError(_PERMISSION_DENIED_CODE, "Permission denied", {"path": path})
        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            # Bytes, not ``write_text``: text mode writes ``\n`` as ``\r\n`` on Windows, which would turn a CRLF text
            # into CR CR LF.
            resolved.write_bytes(content.encode("utf-8"))
        except OSError as exc:
            logger.error("acp_file_write_failed path=%s error=%s", path, exc)
            raise RequestError.internal_error({"path": path, "reason": exc.strerror or type(exc).__name__}) from exc
        return WriteTextFileResponse()
