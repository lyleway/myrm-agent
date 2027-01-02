"""The mode an ACP agent reports a session to be in: the one fact ``safe`` holds the agent to.

[INPUT]
- toolkits.acp.drivers::command_driver (POS: The contract of every known agent: its login, launch, transport and permission facts)
- acp (POS: ACP SDK; optional extra, imported when a report is read)
- toolkits.acp.runtime.acp.sessions::OpenedSession (POS: The ACP session a turn runs in, with what the agent reported of it)

[OUTPUT]
- ReportedMode: the mode a session is in as its agent reports it, the modes it offers and the request that changes it
- SessionReport: what an agent reports of a session it has just opened or given back, and the mode it reports there
- expected_ask_mode: the mode in which the agent of a config asks the host, from its contract or its own ``ask_mode``
- ask_proof_refusal: why ``safe`` is refused for an agent whose contract declares no proof that it asks, before anything is started
- hold_to_ask_mode: put a session in the mode in which its agent asks the host, or say why the agent cannot be run in ``safe``
- hold_opened_session: the refusal that keeps a session its agent has just opened from running in ``safe``, or ``None`` when it may run

[POS]
What ``safe`` rests on for an ACP agent: the session is in the mode in which the agent puts what it may not do to the
host. An agent reports that mode as session modes (``modes``) or as a ``mode`` option among its config options
(``configOptions``); the agent's own report is the only authority on what it will do. A session the host has no mode to
hold the agent to (an agent that is neither in the contract nor declared one, or whose contract declares it has none),
or one the agent reports no mode for, cannot be held to ``safe`` at all, so it is refused instead of run on the agent's
own say-so. What the contract alone settles is refused before the agent is started.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.acp.drivers import command_driver

if TYPE_CHECKING:
    from acp import ClientSideConnection
    from acp.schema import SessionConfigOptionBoolean, SessionConfigOptionSelect, SessionModeState

    from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import OpenedSession
    from myrm_agent_harness.toolkits.acp.types import RuntimeConfig

    type ConfigOption = SessionConfigOptionSelect | SessionConfigOptionBoolean

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ReportedMode:
    """The mode an agent says a session is in, the modes it offers and where it keeps the mode."""

    current: str
    offered: frozenset[str]
    # The config option that holds the mode; ``None``: the agent reports session modes.
    option: str | None = None

    async def put(self, conn: ClientSideConnection, agent_session_id: str, mode: str) -> str | None:
        """Ask the agent to put the session in ``mode``; the mode it reports afterwards, ``None`` when its reply says none."""
        if self.option is None:
            await conn.set_session_mode(session_id=agent_session_id, mode_id=mode)
            return None
        reply = await conn.set_config_option(config_id=self.option, session_id=agent_session_id, value=mode)
        now = _mode_option(reply.config_options)
        return now.current if now is not None else None


@dataclass(frozen=True, slots=True)
class SessionReport:
    """What an agent reports of a session it has just opened or given back."""

    modes: SessionModeState | None = None
    config_options: Sequence[ConfigOption] | None = None

    @property
    def mode(self) -> ReportedMode | None:
        """The mode the session is in: as session modes, else as the select option of category ``mode``; ``None`` for neither."""
        if self.modes is not None:
            return ReportedMode(self.modes.current_mode_id, frozenset(mode.id for mode in self.modes.available_modes))
        return _mode_option(self.config_options)


def _mode_option(options: Sequence[ConfigOption] | None) -> ReportedMode | None:
    for option in options or ():
        if option.type == "select" and option.category == "mode":
            return ReportedMode(option.current_value, frozenset(_values(option)), option.id)
    return None


def _values(option: SessionConfigOptionSelect) -> Iterator[str]:
    """Every value a select option offers, the ones inside its groups too."""
    from acp.schema import SessionConfigSelectGroup

    for entry in option.options:
        if isinstance(entry, SessionConfigSelectGroup):
            yield from (inner.value for inner in entry.options)
        else:
            yield entry.value


def expected_ask_mode(config: RuntimeConfig) -> str | None:
    """The mode in which the agent of ``config`` asks the host: the contract's for a known agent, else its ``ask_mode``."""
    profile = command_driver(config.command)
    return profile.acp_ask_mode if profile is not None else config.ask_mode


def ask_proof_refusal(config: RuntimeConfig, agent: str) -> str | None:
    """Why ``config`` cannot be run in ``safe``, read from the contract alone; ``None`` when the contract does not rule it out.

    A contract that declares no proof that its agent asks leaves no session a mode could hold the agent to, so the
    answer needs no process: asking the agent to vouch for itself would be running it on its own say-so.
    """
    profile = command_driver(config.command)
    if config.permission_mode != "safe" or profile is None or not profile.acp_no_ask_proof:
        return None
    return (
        f"Agent '{agent}' ({profile.title}) gives the host nothing that shows it asks before it acts, so it cannot be "
        "held to 'safe': run it with permission mode 'allow_all'"
    )


async def hold_to_ask_mode(
    conn: ClientSideConnection, agent_session_id: str, report: SessionReport, expected: str | None, agent: str
) -> str | None:
    """Put the session in ``expected``, the mode in which ``agent`` asks the host; why it cannot be run, or ``None`` once it is there.

    ``expected`` is what the contract (or the config) says about the agent, ``None`` when nothing does: the agent's
    report has then nothing to be held to. The launch args ask for that mode, but the agent's own settings or a trust
    rule can still leave the session in one that acts without asking.
    """
    if expected is None:
        return (
            f"Agent '{agent}' is not a known agent and declares no session mode in which it asks the host (ask_mode), "
            "so it cannot be held to 'safe': run it with permission mode 'allow_all', or declare that mode"
        )
    mode = report.mode
    if mode is None:
        return f"Agent '{agent}' reports neither session modes nor a mode option, so it cannot be told whether it asks before it acts"
    if mode.current == expected:
        return None
    problem = f"Agent '{agent}' reports session mode '{mode.current}', in which it need not ask the host"
    if expected not in mode.offered:
        return f"{problem}, and offers no mode '{expected}' to leave it for"
    try:
        now = await mode.put(conn, agent_session_id, expected)
    except Exception as exc:
        return f"{problem}, and could not be put in '{expected}': {exc}"
    if now is not None and now != expected:
        return f"{problem}, and still reports '{now}' after being asked to leave it for '{expected}'"
    logger.warning("acp_session_mode_reset name=%s from=%s to=%s", agent, mode.current, expected)
    return None


async def hold_opened_session(
    conn: ClientSideConnection, config: RuntimeConfig, opened: OpenedSession, name: str
) -> str | None:
    """Why ``opened`` cannot run in ``safe``, or ``None`` once it may; only ``safe`` holds a session to its ask mode.

    A session the running agent already held carries no report: it was held to its mode when it was opened.
    """
    if config.permission_mode != "safe" or opened.reported is None:
        return None
    return await hold_to_ask_mode(conn, opened.agent_session_id, opened.reported, expected_ask_mode(config), name)
