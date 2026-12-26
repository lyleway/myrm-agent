"""Whether an ACP agent can take a turn, judged by a real handshake before the first turn starts it.

[INPUT]
- toolkits.acp.drivers::command_driver, resolve_acp_args (POS: The contract of every known agent: its login, launch, transport and permission facts)
- toolkits.acp.runtime._base::build_safe_env (POS: Base class for RuntimeBackend implementations.)
- toolkits.acp.runtime.acp.ask_mode::SessionReport, ask_proof_refusal, expected_ask_mode, hold_to_ask_mode (POS: The mode an ACP agent reports a session to be in: the one fact ``safe`` holds the agent to)
- toolkits.acp.runtime.acp.capabilities::AgentCapabilities (POS: What an ACP agent said it can do in ``initialize``)
- toolkits.acp.runtime.acp.refused_callbacks::RefusedCallbacks (POS: The client callbacks a host does not serve, each refused as ``method not found``)
- toolkits.acp.runtime.acp.sdk_log::quiet_vendor_notifications (POS: The one record of the ACP SDK's logging that is not a failure)
- toolkits.acp.runtime.acp.sessions::AUTH_REQUIRED_CODE (POS: The continuity half of AcpRuntime)
- toolkits.acp.runtime.acp.startup::StartRefusedError, agent_argv, missing_program_refusal, require_acp_sdk, require_supported_version, said_version (POS: What must hold before an ACP agent takes a turn: the SDK is installed, the agent can be held to the permission mode, the command can be started with its arguments, and the agent is not older than the host speaks to)
- toolkits.acp.runtime.acp.stalled_agent::leave_transport (POS: Bounded stop of an ACP agent that has stopped reading its stdin)
- toolkits.acp.types::RuntimeConfig (POS: ACP runtime type definitions layer.)
- acp (POS: ACP SDK; optional extra, imported when a probe runs)

[OUTPUT]
- PreflightOutcome: how a probe ended, one name per way a turn would be refused or would fail to start
- PreflightResult: the outcome, the version the agent says it is, the sign-in command it declares, and what a person is told
- preflight: start the agent of a config as a turn would, open a session, and say whether a turn could run

[POS]
The check a host runs before it offers an agent. It uses what a turn uses: the environment of the account (``build_safe_env``),
the arguments of the contract, the version floor and the ask-mode hold, judged on the agent's own answers to
``initialize`` and ``session/new``; an agent whose contract declares no proof that it asks is refused for ``safe``
before it is started. The session is opened in an empty folder and removed again, and the agent is ended
before ``preflight`` returns. The probe declares the terminal login capability, and nothing else: that makes the agent
declare its terminal sign-in, whose command line is only shown, since a probe never signs in and writes no file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import ValidationError

from myrm_agent_harness.toolkits.acp.drivers import command_driver, resolve_acp_args
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.runtime.acp.ask_mode import (
    SessionReport,
    ask_proof_refusal,
    expected_ask_mode,
    hold_to_ask_mode,
)
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities
from myrm_agent_harness.toolkits.acp.runtime.acp.refused_callbacks import RefusedCallbacks
from myrm_agent_harness.toolkits.acp.runtime.acp.sdk_log import quiet_vendor_notifications
from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AUTH_REQUIRED_CODE
from myrm_agent_harness.toolkits.acp.runtime.acp.stalled_agent import leave_transport
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import (
    StartRefusedError,
    agent_argv,
    missing_program_refusal,
    require_acp_sdk,
    require_supported_version,
    said_version,
)

if TYPE_CHECKING:
    from acp import ClientSideConnection
    from acp.schema import (
        ClientCapabilities,
        InitializeResponse,
        PermissionOption,
        RequestPermissionResponse,
        ToolCallUpdate,
        WriteTextFileResponse,
    )

    from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

logger = logging.getLogger(__name__)

# How long the agent has to answer the handshake and the session. The removal of the probe's session and the end of
# its process follow, each bounded on its own.
PREFLIGHT_TIMEOUT_SECONDS = 30.0
_SESSION_END_TIMEOUT_SECONDS = 4.0
# What a person is told when an answer of the agent is outside the protocol's shape.
_UNREADABLE_ANSWER = "The agent answered with a message the host cannot read"


class PreflightOutcome(StrEnum):
    """How a probe ended: ``READY`` when a turn could run, else the refusal or failure a turn would meet."""

    READY = "ready"
    NOT_STARTED = "not_started"
    TOO_OLD = "too_old"
    NOT_LOGGED_IN = "not_logged_in"
    ASK_MODE_UNAVAILABLE = "ask_mode_unavailable"
    TIMED_OUT = "timed_out"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class PreflightResult:
    """What a probe found: its outcome, and what the agent says of itself."""

    outcome: PreflightOutcome
    # What the agent says it is in ``initialize``; empty when it says nothing or never answered.
    agent_version: str = ""
    # The command a person runs in a terminal to sign in, when the agent declares a terminal sign-in; shown, never run.
    sign_in_command: tuple[str, ...] = ()
    # What a person is told when the outcome is not ``READY``.
    message: str = ""


class _ProbeClient(RefusedCallbacks):
    """The client of a probe: it opens no turn, so it refuses every permission request and takes no notice of updates."""

    async def request_permission(
        self, session_id: str, tool_call: ToolCallUpdate, options: list[PermissionOption], **kwargs: object
    ) -> RequestPermissionResponse:
        from acp.schema import DeniedOutcome, RequestPermissionResponse

        return RequestPermissionResponse(outcome=DeniedOutcome())

    async def session_update(self, session_id: str, update: object, **kwargs: object) -> None:
        return None

    def on_connect(self, conn: object) -> None:
        return None

    async def write_text_file(self, *args: object, **kwargs: object) -> WriteTextFileResponse | None:
        # A probe writes nothing: its capabilities declare no file write.
        from acp import RequestError

        raise RequestError.method_not_found("fs/write_text_file")


def _probe_capabilities() -> ClientCapabilities:
    """What a probe offers in ``initialize``: no file access, since a probe writes nothing, and a terminal login."""
    from acp.schema import AuthCapabilities, ClientCapabilities, FileSystemCapabilities

    return ClientCapabilities(
        fs=FileSystemCapabilities(read_text_file=False, write_text_file=False),
        terminal=False,
        auth=AuthCapabilities(terminal=True),
    )


async def preflight(
    config: RuntimeConfig, name: str, *, timeout_seconds: float = PREFLIGHT_TIMEOUT_SECONDS
) -> PreflightResult:
    """Start the agent of ``config`` as a turn would and say whether a turn could run; the agent is ended before this returns.

    Whatever the agent or the host answers, or fails to do, is the returned outcome, not an exception.
    """
    command = config.command
    if command is None:
        return PreflightResult(PreflightOutcome.NOT_STARTED, message="The agent has no command to start")
    problem = ask_proof_refusal(config, name)
    if problem is not None:
        return PreflightResult(PreflightOutcome.ASK_MODE_UNAVAILABLE, message=problem)
    try:
        require_acp_sdk()
        env = build_safe_env(config)
        argv = agent_argv(command, config.args, env, name)
    except StartRefusedError as refusal:
        return PreflightResult(PreflightOutcome.NOT_STARTED, message=refusal.error.message)
    except ValueError as exc:
        # The configured environment cannot be merged with the host's settings, so the agent is not started with it.
        return PreflightResult(PreflightOutcome.NOT_STARTED, message=str(exc))
    quiet_vendor_notifications()
    try:
        workspace = tempfile.TemporaryDirectory(prefix="myrm-acp-preflight-", ignore_cleanup_errors=True)
    except OSError as exc:
        return PreflightResult(
            PreflightOutcome.NOT_STARTED, message=f"The host cannot make a folder to probe in: {exc}"
        )
    with workspace as folder:
        return await _probe(config, name, argv, env, folder, timeout_seconds)


async def _probe(
    config: RuntimeConfig,
    name: str,
    argv: list[str],
    env: dict[str, str],
    folder: str,
    timeout_seconds: float,
) -> PreflightResult:
    from acp import PROTOCOL_VERSION, RequestError, spawn_agent_process
    from acp.schema import Implementation

    ctx = spawn_agent_process(_ProbeClient(), *argv, env=env, cwd=folder)
    try:
        conn, process = await ctx.__aenter__()
    except FileNotFoundError:
        # A missing working directory fails the same way; only a missing program means the agent is not installed.
        if not os.path.isdir(folder):
            raise
        refusal = missing_program_refusal(config.command or "", argv, name)
        return PreflightResult(PreflightOutcome.NOT_STARTED, message=refusal.error.message)
    except OSError as exc:
        return PreflightResult(PreflightOutcome.NOT_STARTED, message=str(exc))
    # Set once the agent has answered ``initialize``: every outcome after that names the version and sign-in it declared.
    init: InitializeResponse | None = None
    try:
        async with asyncio.timeout(timeout_seconds):
            client = config.client
            init = await conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=_probe_capabilities(),
                client_info=Implementation(name=client.name, title=client.title, version=client.version),
            )
            return await _judge(conn, config, name, folder, init)
    except TimeoutError:
        logger.warning("acp_preflight_no_answer name=%s timeout_s=%g", name, timeout_seconds)
        message = f"The agent did not answer within {timeout_seconds:g} seconds"
        return _failed(config, init, PreflightOutcome.TIMED_OUT, message)
    except RequestError as exc:
        return _failed(config, init, PreflightOutcome.FAILED, str(exc))
    except ValidationError as exc:
        # An answer outside the protocol's shape: a turn with this agent would fail on the same answer.
        logger.warning("acp_preflight_unreadable_answer name=%s errors=%d", name, exc.error_count())
        return _failed(config, init, PreflightOutcome.FAILED, _UNREADABLE_ANSWER)
    except OSError as exc:
        return _failed(config, init, PreflightOutcome.FAILED, f"The agent stopped before it answered: {exc}")
    finally:
        # The outcome is the handshake's: a transport that cannot be left is logged, and does not replace it.
        try:
            await leave_transport(ctx, process, name)
        except Exception:
            logger.warning("acp_preflight_transport_not_left name=%s", name, exc_info=True)


def _failed(
    config: RuntimeConfig, init: InitializeResponse | None, outcome: PreflightOutcome, message: str
) -> PreflightResult:
    """A probe that reached no verdict; it names the version and sign-in the agent declared, if it answered ``initialize``."""
    if init is None:
        return PreflightResult(outcome, message=message)
    return PreflightResult(outcome, said_version(init), _sign_in_command(config, init), message)


def _sign_in_command(config: RuntimeConfig, init: InitializeResponse) -> tuple[str, ...]:
    """The command line that starts the agent's terminal sign-in: its launch, then the arguments it declares for it.

    The launch of a known agent is its contract's (its adapter's executable, if it has one), since the args of a config
    do not start it; any other agent is started by the args the config gives it. An agent that declares no terminal
    sign-in has no command line to show.
    """
    from acp.schema import TerminalAuthMethod

    method = next((m for m in init.auth_methods or () if isinstance(m, TerminalAuthMethod)), None)
    if method is None or config.command is None:
        return ()
    driver = command_driver(config.command)
    launch = driver.launch_args if driver is not None else tuple(config.args)
    return (resolve_acp_args(config.command, []).executable, *launch, *(method.args or ()))


async def _judge(
    conn: ClientSideConnection, config: RuntimeConfig, name: str, folder: str, init: InitializeResponse
) -> PreflightResult:
    """Judge the agent that answered ``initialize``: its version floor, its login, and whether it holds the ask mode."""
    from acp import RequestError

    said = said_version(init)
    sign_in = _sign_in_command(config, init)
    try:
        require_supported_version(init, command_driver(config.command), name)
    except StartRefusedError as refusal:
        return PreflightResult(PreflightOutcome.TOO_OLD, said, sign_in, refusal.error.message)

    try:
        created = await conn.new_session(cwd=folder)
    except RequestError as exc:
        if exc.code == AUTH_REQUIRED_CODE:
            return PreflightResult(
                PreflightOutcome.NOT_LOGGED_IN, said, sign_in, "The agent needs its login before it opens a session"
            )
        return PreflightResult(PreflightOutcome.FAILED, said, sign_in, str(exc))

    agent = AgentCapabilities.of(init)
    problem: str | None = None
    try:
        if config.permission_mode == "safe":
            report = SessionReport(created.modes, created.config_options)
            problem = await hold_to_ask_mode(conn, created.session_id, report, expected_ask_mode(config), name)
    finally:
        await _end_session(conn, agent, created.session_id)
    if problem is not None:
        return PreflightResult(PreflightOutcome.ASK_MODE_UNAVAILABLE, said, sign_in, problem)
    return PreflightResult(PreflightOutcome.READY, said, sign_in)


async def _end_session(conn: ClientSideConnection, agent: AgentCapabilities, session_id: str) -> None:
    """Remove the probe's session: deleted when the agent can delete one, else closed.

    An agent that can neither keeps the record of the session, which is an empty folder of the probe's own. The outcome
    is the handshake's, so a session that cannot be removed is only logged.
    """
    try:
        async with asyncio.timeout(_SESSION_END_TIMEOUT_SECONDS):
            if agent.delete_session:
                await conn.delete_session(session_id=session_id)
            elif agent.close_session:
                await conn.close_session(session_id=session_id)
    except Exception:
        logger.warning("acp_preflight_session_not_removed session=%s", session_id, exc_info=True)
