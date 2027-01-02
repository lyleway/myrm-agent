"""ACP protocol runtime backend.

Spawns an external ACP-compatible agent process (Gemini CLI, Qwen Code, etc.)
and communicates via the standard ACP JSON-RPC protocol over stdin/stdout.

[INPUT]
- toolkits.acp.context_brief::brief_prompt, history_relayed_event (POS: The earlier conversation a fresh agent session is given back)
- toolkits.acp.mcp_servers::McpServerConfig, read_only_names (POS: The MCP servers a host hands a delegated agent)
- toolkits.acp.types::AcpError, AcpErrorCode, BackendCapabilities, BackendStatus, CliSessionStore, PermissionBroker (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- toolkits.acp.status_updates::images_not_sent_event, mcp_not_attached_event, roots_not_attached_event (POS: ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them)
- toolkits.acp.drivers::command_driver (POS: The contract of every known agent: its login, launch, transport and permission facts)
- toolkits.acp.runtime._base::BaseRuntime, build_safe_env (POS: Base class for RuntimeBackend implementations.)
- toolkits.acp.runtime.acp.ask_mode::expected_ask_mode, hold_to_ask_mode (POS: The mode an ACP agent reports a session to be in: the one fact ``safe`` holds the agent to)
- toolkits.acp.runtime.acp.callback::AcpCallbackHandler, StartupPrelude, client_capabilities (POS: ACP callback handler for the AcpRuntime backend.)
- toolkits.acp.runtime.acp.capabilities::AgentCapabilities (POS: What an ACP agent said it can do in ``initialize``)
- toolkits.acp.runtime.acp.failures::classify_failure (POS: ACP failure classification of AcpRuntime: a refused login and an agent that stopped while working)
- toolkits.acp.runtime.acp.prompting::consume_events, run_prompt, settle_prompt (POS: One ACP prompt of a turn and the events it causes)
- toolkits.acp.runtime.acp.sdk_log::quiet_vendor_notifications (POS: The one record of the ACP SDK's logging that is not a failure: a notification that no route of the client handles)
- toolkits.acp.runtime.acp.sessions::AgentSessions, OpenedSession (POS: The continuity half of AcpRuntime)
- toolkits.acp.runtime.acp.startup::StartRefusedError, agent_argv, missing_program_refusal, require_acp_sdk, require_ask_proof, require_supported_version (POS: What must hold before an ACP agent takes a turn: the SDK is installed, the agent can be held to the permission mode, the command can be started with its arguments, and the agent is not older than the host speaks to)
- toolkits.acp.runtime.image_blocks::ImageBlock, load_image_blocks (POS: Image input shared by CliRuntime and AcpRuntime)
- toolkits.acp.runtime.acp.stalled_agent::cancel_session, end_agent, leave_transport (POS: Bounded stop of an ACP agent that has stopped reading its stdin)
- toolkits.acp.runtime.stop_signal::StopSignal, WaitStoppedError, stopped_error (POS: The stop that cuts short the waits before a turn exists)

[OUTPUT]
- AcpRuntime: RuntimeBackend implementation using the ACP protocol (stdin/stdout JSON-RPC).

[POS]
ACP protocol runtime backend. Every optional ACP method is used only when the agent advertised it in ``initialize``
(``AgentCapabilities``). A harness session is an ACP session of the agent, recorded so that a new agent process or host
process gets the conversation back (``sessions``); ``session/close`` is bounded, so a silent agent cannot skip the
transport teardown that terminates its process.
The host's policy answers every permission request the agent makes, so a known agent is started with its contract's
entry args (the flag that makes it ask the host included) and without the configured flags that let it skip asking
(``--yolo``, ``--approval-mode``). In ``safe`` mode a session that the agent reports in a mode that never asks is put
back in the mode that asks, or the turn is refused: the agent's own report is the only authority on what it will do.
The mode that asks is the contract's, or the config's ``ask_mode`` for an agent outside the contract; an agent with
neither, and one that reports no mode, cannot be held to ``safe`` and is refused too (``ask_mode``).
A cancel answers the permission requests still waiting as cancelled, so the agent can end its prompt.
A stop that comes before the session exists (the agent is starting, or is asked to open the session) ends that wait at
once; the agent whose start was cut short (by a stop, a timeout or a cancelled turn) is ended with everything it
started, so no later turn is handed one that never finished starting.
A refused login (JSON-RPC ``auth_required``) ends the turn as ``AUTH_FAILED`` with the agent's own words.
An agent whose output has ended counts as gone even before its exit is reported, so the turn after a crash starts a
new one.
A silent agent (one long tool call) is reported as still working at a fixed interval, as ``CliRuntime`` does. A turn that
cannot start the agent ends with the error the refusal carries (``startup``): a missing ACP SDK (the optional ``acp``
extra) is a ``BACKEND_NOT_FOUND`` error that says how to install it, an agent older than the floor of its contract is
a ``PROCESS_CRASHED`` error that is not retryable and says which version is needed, and so is a Windows batch file
that cannot be given an argument as it is.

The MCP servers of a turn are handed over when the session is opened; an HTTP server goes only to an agent that
advertised ``mcpCapabilities.http``, and a turn on a session that runs without a server opens with an
``mcp_not_attached`` status update naming it.

The extra folders of a turn are handed over with the session (``additionalDirectories``), only to an agent that
advertised it; a turn that names another set reopens the session with it (``sessions``), and one on a session that runs
without folders it was given opens with a ``roots_not_attached`` status update.

The images of a turn travel as image content blocks after the text, only to an agent that advertised
``promptCapabilities.image``; for any other agent the turn opens with an ``images_not_sent`` status
update and carries the text alone. Cancel and transport exit are bounded (``stalled_agent``), so an agent that has
stopped reading a prompt of several MiB cannot hold up a stop. A prompt failure surfaces as an error event only
once the events have been consumed to the end; when the consumer closed the turn first (the stop ended the agent) it
is logged at INFO, so closing is never replaced by that failure.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncGenerator, Sequence
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.context_brief import brief_prompt, history_relayed_event
from myrm_agent_harness.toolkits.acp.drivers import command_driver
from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig, read_only_names
from myrm_agent_harness.toolkits.acp.runtime._base import BaseRuntime, build_safe_env
from myrm_agent_harness.toolkits.acp.runtime.acp.ask_mode import expected_ask_mode, hold_to_ask_mode
from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler, StartupPrelude, client_capabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.failures import classify_failure
from myrm_agent_harness.toolkits.acp.runtime.acp.prompting import consume_events, run_prompt, settle_prompt
from myrm_agent_harness.toolkits.acp.runtime.acp.sdk_log import quiet_vendor_notifications
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AgentSessions, OpenedSession
from myrm_agent_harness.toolkits.acp.runtime.acp.stalled_agent import cancel_session, end_agent, leave_transport
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import (
    StartRefusedError,
    agent_argv,
    missing_program_refusal,
    require_acp_sdk,
    require_ask_proof,
    require_supported_version,
)
from myrm_agent_harness.toolkits.acp.runtime.image_blocks import ImageBlock, load_image_blocks
from myrm_agent_harness.toolkits.acp.runtime.stop_signal import StopSignal, WaitStoppedError, stopped_error
from myrm_agent_harness.toolkits.acp.status_updates import (
    images_not_sent_event,
    mcp_not_attached_event,
    roots_not_attached_event,
)
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    BackendCapabilities,
    BackendStatus,
    CliSessionStore,
    PermissionBroker,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)

if TYPE_CHECKING:
    from asyncio.subprocess import Process

    from acp import ClientSideConnection

    from myrm_agent_harness.toolkits.acp.context_brief import HistoryProvider

logger = logging.getLogger(__name__)

# `session/close` is advisory. Bounded so an agent that advertises it but never answers still reaches the
# transport teardown (SDK-bounded terminate/kill) that actually stops the process.
_CLOSE_SESSION_TIMEOUT_SECONDS = 4.0


class AcpRuntime(BaseRuntime):
    """RuntimeBackend implementation using the ACP protocol (stdin/stdout JSON-RPC).

    Spawns an external agent process and communicates via the official ACP SDK.
    Supports session reuse, cancel, and resume (across an agent restart too, given a ``CliSessionStore``).
    """

    def __init__(
        self,
        runtime_name: str,
        config: RuntimeConfig,
        *,
        workspace: str,
        session_store: CliSessionStore | None = None,
    ) -> None:
        super().__init__(runtime_name, config, backend_type="acp", workspace=workspace)
        self._conn: ClientSideConnection | None = None
        self._process: Process | None = None
        self._ctx_manager: AbstractAsyncContextManager[tuple[ClientSideConnection, Process]] | None = None
        self._handler: AcpCallbackHandler | None = None
        self._agent = AgentCapabilities()
        # The home the agent really runs in is the one its launch environment names, so the account is read from it.
        driver = command_driver(config.command)
        self._sessions = AgentSessions(
            runtime_name,
            self._workspace,
            session_store,
            account=None if driver is None else str(driver.resolve_home(build_safe_env(config))),
            bridge_state=driver is not None and driver.bridge_state,
        )
        self._stop = StopSignal()

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            supports_resume=True,
            supports_mcp=True,
            supports_streaming=True,
            supports_tools=True,
            supports_images=True,
            supports_roots=True,
            supports_permission_requests=True,
        )

    @property
    def is_alive(self) -> bool:
        process = self._process
        if process is None:
            return False
        # The SDK closes its connection when the agent's output ends, and the loop can report that before it reports
        # the exit: the turn that follows must not be handed a connection that is already closed.
        return process.returncode is None and not (process.stdout is not None and process.stdout.at_eof())

    async def _do_run_turn(
        self,
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: PermissionBroker | None = None,
        history: HistoryProvider | None = None,
    ) -> AsyncGenerator[RuntimeEvent]:
        self._stop.reset()
        try:
            if not self.is_alive:
                yield create_event(
                    RuntimeEventType.STATUS_UPDATE,
                    session_id,
                    status="starting",
                    message="Spawning ACP agent process",
                )
                try:
                    await self._ensure_connection()
                except StartRefusedError as refusal:
                    logger.warning("acp_start_refused name=%s reason=%s", self._name, refusal.reason)
                    yield create_event(RuntimeEventType.ERROR, session_id, error=refusal.error)
                    return

            handler, conn = self._handler, self._conn
            if handler is None or conn is None:
                msg = "Handler not initialized"
                raise RuntimeError(msg)
            opened = await self._open_session(handler, session_id, mcp_servers, roots or ())
        except WaitStoppedError:
            await self._stop_agent(with_tools=True)
            yield create_event(RuntimeEventType.ERROR, session_id, error=stopped_error())
            return
        except asyncio.CancelledError:
            await asyncio.shield(self._stop_agent(with_tools=True))
            raise
        startup = StartupPrelude(opened.agent_session_id, opened.startup_info) if opened.startup_info else None
        handler.begin_turn(permissions, session_id, read_only_names(mcp_servers), opened.roots, startup)
        if opened.notice is not None:
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status=opened.notice)
        if opened.mcp_left_out:
            yield mcp_not_attached_event(session_id, opened.mcp_left_out)
        if left_out_roots := len(roots or ()) - len(opened.roots):
            yield roots_not_attached_event(session_id, left_out_roots)

        if opened.fresh:
            briefed = await brief_prompt(
                prompt, history, token_budget=self._config.history_token_budget, owner=self._name
            )
            if briefed.turns:
                yield history_relayed_event(session_id, briefed.turns)
                prompt = briefed.prompt

        blocks: list[ImageBlock] = []
        if images and self._agent.image_prompts:
            blocks = await asyncio.to_thread(load_image_blocks, images)
        elif images:
            logger.info(
                "acp_runtime_images_skipped backend=%s images=%d reason=agent_without_image_prompt",
                self._name,
                len(images),
            )
            yield images_not_sent_event(session_id, len(images))
        if self._stop.requested:
            # A stop that came while the earlier messages and the images were prepared found no prompt to cancel.
            handler.end_turn()
            yield create_event(RuntimeEventType.ERROR, session_id, error=stopped_error())
            return
        prompt_task = asyncio.create_task(run_prompt(conn, prompt, blocks, handler, opened.agent_session_id))

        drained = False
        try:
            async for event in consume_events(handler, session_id):
                yield event
            drained = True
        finally:
            handler.end_turn()
            await settle_prompt(prompt_task, drained=drained, owner=self._name)

    async def _do_cancel(self, session_id: str) -> None:
        # Before the session exists there is no prompt to cancel: the stop ends the wait the turn is in.
        self._stop.request()
        agent_session_id = self._sessions.agent_session(session_id)
        if self._conn is None or agent_session_id is None:
            return
        # An agent that waits for the answer to a request does not end its prompt on ``session/cancel`` alone: the
        # requests still waiting are answered as cancelled, which ACP asks of a client that cancels.
        if self._handler is not None:
            self._handler.end_turn()
        await cancel_session(self._conn, agent_session_id, self._process, self._name)

    async def _do_resume(self, session_id: str) -> bool:
        return session_id in self._sessions and self.is_alive

    async def _do_close(self) -> None:
        await self._stop_agent()
        self._sessions.clear_memory()

    async def _stop_agent(self, *, with_tools: bool = False) -> None:
        """Stop the agent process, and with it the sessions it held; the conversations recorded stay resumable.

        ``with_tools`` ends every process the agent started first, as an agent that does not answer must be ended.
        """
        if with_tools:
            await end_agent(self._process)
        # ACP: a client MUST NOT call `session/close` unless the agent advertised sessionCapabilities.close.
        if self._conn is not None and self._agent.close_session:
            try:
                async with asyncio.timeout(_CLOSE_SESSION_TIMEOUT_SECONDS):
                    for agent_session_id in self._sessions.held():
                        await self._conn.close_session(session_id=agent_session_id)
            except TimeoutError:
                logger.warning(
                    "acp_close_session_timeout name=%s timeout_s=%.0f", self._name, _CLOSE_SESSION_TIMEOUT_SECONDS
                )
            except Exception:
                logger.debug("acp_close_session_failed name=%s", self._name, exc_info=True)

        if self._ctx_manager is not None:
            try:
                await leave_transport(self._ctx_manager, self._process, self._name)
            except Exception:
                logger.debug("acp_ctx_exit_failed name=%s", self._name, exc_info=True)

        self._conn = None
        self._process = None
        self._ctx_manager = None
        self._handler = None
        self._agent = AgentCapabilities()
        self._sessions.agent_lost()

    async def _do_get_status(self) -> BackendStatus:
        if self.is_alive:
            return "ready"
        if self._process is not None and self._process.returncode is not None:
            return "error"
        return "stopped"

    # -- Internal --

    async def _ensure_connection(self) -> None:
        """Spawn the external agent process and establish ACP connection."""
        require_ask_proof(self._config, self._name)
        require_acp_sdk()
        quiet_vendor_notifications()
        await self._stop_agent()

        from acp import PROTOCOL_VERSION, spawn_agent_process
        from acp.schema import Implementation

        self._handler = AcpCallbackHandler(self._config, agent=self._name, workspace=self._workspace)
        safe_env = build_safe_env(self._config)

        command = self._config.command
        if command is None:
            msg = "AcpRuntime requires 'command' in RuntimeConfig"
            raise ValueError(msg)

        # The handler serves the callbacks this connection uses (permission, session, file writes); the rest of the
        # client protocol is refused by its base, so the handler is a complete client.
        argv = agent_argv(command, self._config.args, safe_env, self._name)
        ctx = spawn_agent_process(
            self._handler,
            *argv,
            env=safe_env,
            cwd=self._workspace,
        )
        self._ctx_manager = ctx
        try:
            conn, process = await ctx.__aenter__()
        except FileNotFoundError as exc:
            if not os.path.isdir(self._workspace):  # a missing working directory is not a missing program
                raise
            raise missing_program_refusal(command, argv, self._name) from exc
        self._conn = conn
        self._process = process
        self._alive = True

        client = self._config.client
        init_response = await self._stop.guard(
            conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=client_capabilities(),
                client_info=Implementation(name=client.name, title=client.title, version=client.version),
            )
        )
        try:
            require_supported_version(init_response, command_driver(command), self._name)
        except StartRefusedError:
            await self._stop_agent()  # no later turn finds a refused agent still running
            raise
        self._agent = AgentCapabilities.of(init_response, command_driver(command))
        logger.info("acp_runtime_connected name=%s pid=%s capabilities=%s", self._name, process.pid, self._agent)

    async def _open_session(
        self,
        handler: AcpCallbackHandler,
        session_id: str,
        mcp_servers: Sequence[McpServerConfig] | None,
        roots: Sequence[str],
    ) -> OpenedSession:
        """The ACP session of ``session_id`` (opened, or given back from the agent's storage), in a mode that asks."""
        if self._conn is None:
            msg = "Cannot open a session: connection not established"
            raise RuntimeError(msg)
        opened = await self._stop.guard(self._sessions.open(self._conn, session_id, self._agent, mcp_servers, roots))
        await self._stop.guard(self._require_ask_mode(self._conn, opened))
        return opened

    async def _require_ask_mode(self, conn: ClientSideConnection, opened: OpenedSession) -> None:
        """In ``safe`` mode, hold a session the agent has just opened to the mode in which it asks the host, or refuse to run it.

        A session the running agent already held was held to it when it was opened.
        """
        if self._config.permission_mode != "safe" or opened.reported is None:
            return
        expected = expected_ask_mode(self._config)
        problem = await hold_to_ask_mode(conn, opened.agent_session_id, opened.reported, expected, self._name)
        if problem is not None:
            await self._stop_agent()  # no later turn finds an agent whose session cannot be run safely half set up
            raise RuntimeError(problem)

    def _classify_failure(self, exc: Exception) -> AcpError | None:
        return classify_failure(self._name, exc)
