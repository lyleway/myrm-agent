"""What must hold before an ACP agent takes a turn: the SDK is installed, the agent can be held to the permission mode, the command can be started with its arguments, and the agent is not older than the host speaks to.

[INPUT]
- toolkits.acp.drivers::resolve_acp_args (POS: The command line of a known agent: one resolver per transport)
- toolkits.acp.runtime.acp.ask_mode::ask_proof_refusal (POS: The mode an ACP agent reports a session to be in: the one fact ``safe`` holds the agent to)
- toolkits.acp.runtime.windows_launch::resolve_launch, LaunchRefusedError (POS: The one step between a configured command and CreateProcess: where a bare command name is found on Windows, and what a batch file does to its arguments)
- toolkits.acp.drivers.spec::DriverSpec (POS: The contract of every known agent: its login, launch, transport and permission facts)
- toolkits.acp.types::AcpError, AcpErrorCode (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- acp.schema::InitializeResponse (POS: ACP SDK; optional extra, imported for typing only)

[OUTPUT]
- StartRefusedError: a reason not to start the agent, as the error its turn ends with
- require_acp_sdk: refuses a host without the optional ``acp`` extra
- require_ask_proof: refuses ``safe`` for an agent whose contract declares no proof that it asks, before the agent is started
- launch_argv: the argv that starts the agent (the file Windows runs for a bare command), or the refusal of a batch file that cannot be given its arguments
- agent_argv: ``launch_argv`` for the executable and arguments of the agent's contract, without the flags that make it skip asking the host
- require_executable: refuses to start when the program of ``argv`` is not installed, naming the adapter's package when it is the adapter that is missing
- require_supported_version: refuses an agent (its adapter, if it has one) older than the floor of its contract
- said_version, version_key: the version an agent says in ``initialize``, and that text as a key that orders as SemVer

[POS]
The refusals that end a turn before the agent does any work. Each carries the structured error the turn ends with, so
the caller reads a named failure instead of a traceback, and the host's guidance follows the error code.
A command that is a Windows batch file is started with the arguments cmd.exe leaves alone, or not at all (``windows_launch``).
The floor is the oldest version the real-binary tests run against; an agent that does not say its version is let through
and noted, because refusing what cannot be told apart from a current agent would break a working install.
"""

from __future__ import annotations

import importlib
import logging
import re
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.drivers import command_driver, resolve_acp_args
from myrm_agent_harness.toolkits.acp.drivers.spec import executable_stem
from myrm_agent_harness.toolkits.acp.runtime.acp.ask_mode import ask_proof_refusal
from myrm_agent_harness.toolkits.acp.runtime.windows_launch import LaunchRefusedError, resolve_launch
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from acp.schema import InitializeResponse

    from myrm_agent_harness.toolkits.acp.drivers.spec import DriverSpec
    from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

logger = logging.getLogger(__name__)

# SemVer: a pre-release (``0.58.0-preview.0``) leads up to its release and is older than it; build metadata is ignored.
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
_VERSION_LOGGED_CHARS = 120


class StartRefusedError(Exception):
    """The agent is not started: ``error`` is what the turn ends with, ``reason`` the name the log gives it."""

    def __init__(self, error: AcpError, reason: str) -> None:
        super().__init__(error.message)
        self.error = error
        self.reason = reason


def require_acp_sdk() -> None:
    """Refuse to start an agent on a host without the ACP SDK (the optional ``acp`` extra), saying how to install it."""
    try:
        importlib.import_module("acp")
    except ModuleNotFoundError as exc:
        if exc.name != "acp":
            raise
        msg = "The ACP SDK is not installed; install it with: pip install 'myrm-agent-harness[acp]'"
        raise StartRefusedError(AcpError(AcpErrorCode.BACKEND_NOT_FOUND, msg), "acp_sdk_missing") from exc


def require_ask_proof(config: RuntimeConfig, name: str) -> None:
    """Refuse to start an agent that ``safe`` cannot hold to asking: its contract says nothing would show that it does."""
    problem = ask_proof_refusal(config, name)
    if problem is not None:
        raise StartRefusedError(AcpError(AcpErrorCode.UNKNOWN, problem, retryable=False), "no_ask_proof")


def launch_argv(command: str, args: Sequence[str], env: Mapping[str, str]) -> list[str]:
    """The argv that starts the agent, or the refusal to start it: a batch file cannot be given an argument as it is."""
    try:
        return resolve_launch(command, args, env)
    except LaunchRefusedError as exc:
        raise StartRefusedError(
            AcpError(AcpErrorCode.PROCESS_CRASHED, str(exc), retryable=False), "launch_unsafe"
        ) from exc


def agent_argv(command: str, args: list[str], env: Mapping[str, str], name: str) -> list[str]:
    """The argv that starts the agent: its executable and contract's arguments (a known agent) and the configured ones, minus the flags that skip asking.

    The host's policy answers this agent's permission requests; a flag that makes the agent skip asking (``--yolo``)
    would walk past it, whatever mode the host selected.
    """
    launch = resolve_acp_args(command, args)
    if launch.dropped:
        logger.warning("acp_approval_flags_dropped name=%s flags=%s", name, launch.dropped)
    return launch_argv(launch.executable, launch.args, env)


def missing_program_refusal(command: str, argv: Sequence[str], name: str) -> StartRefusedError:
    """The refusal for the program ``argv`` names that the host could not start because it is not installed.

    The error is ``BACKEND_NOT_FOUND`` so the host shows its install guidance; when the missing program is the adapter
    of a known agent the text names the adapter's package and the install command that brings both packages in.
    """
    program = argv[0] if argv else command
    driver = command_driver(command)
    adapter = driver.adapter if driver is not None else None
    if driver is not None and adapter is not None and executable_stem(program) == adapter.executable:
        packages = " ".join(driver.install_packages)
        msg = (
            f"Agent '{name}' ({driver.title}) needs its adapter {adapter.package}@{adapter.version}, which is not "
            f"installed ({program} was not found). Install it with: npm install -g {packages}"
        )
    elif driver is not None:
        packages = " ".join(driver.install_packages)
        msg = (
            f"Agent '{name}' ({driver.title}) is not installed ({program} was not found). "
            f"Install it with: npm install -g {packages}"
        )
    else:
        msg = f"Agent '{name}' cannot be started: {program} was not found."
    return StartRefusedError(AcpError(AcpErrorCode.BACKEND_NOT_FOUND, msg), "not_installed")


def require_supported_version(response: InitializeResponse, driver: DriverSpec | None, name: str) -> None:
    """Refuse an agent older than the floor of its contract: starting it again cannot help, so the error is not retryable.

    An agent outside the contract, and one whose contract names no floor, are never refused.
    """
    if driver is None or driver.minimum_version is None:
        return
    said = said_version(response)
    version = version_key(said)
    if version is None:
        logger.warning("acp_agent_version_unreadable name=%s version=%r", name, said[:_VERSION_LOGGED_CHARS])
        return
    if version < (*driver.minimum_version, 1):
        needed = ".".join(map(str, driver.minimum_version))
        # The version is the adapter's, so it is the adapter that is out of date.
        who = driver.title if driver.adapter is None else f"{driver.title} adapter {driver.adapter.package}"
        msg = f"The installed {who} ({said}) is too old: {needed} or newer is needed. Update {who} and try again."
        raise StartRefusedError(AcpError(AcpErrorCode.PROCESS_CRASHED, msg, retryable=False), "agent_too_old")


def said_version(response: InitializeResponse) -> str:
    """The version an agent says it is in ``initialize``, without surrounding space; empty when it says none."""
    return response.agent_info.version.strip() if response.agent_info is not None else ""


def version_key(text: str) -> tuple[int, int, int, int] | None:
    """``text`` as a tuple that orders as SemVer does (the last item is 1 for a release, 0 for a pre-release), or None."""
    found = _VERSION.fullmatch(text)
    if found is None:
        return None
    major, minor, patch, pre_release = found.groups()
    return int(major), int(minor), int(patch), 0 if pre_release else 1
