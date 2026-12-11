"""The session modes the scripted agent reports, and the client's requests that switch them.

The flags the agent was started with decide what it reports. ``--mode <id>`` makes every session the agent opens or gives
back report that current mode as session modes (so does ``--approval-mode <id>``, the flag that sets the mode of Gemini
and Qwen, which ``--mode`` outranks); ``--config-mode <id>`` reports it as a ``mode`` config option, the way an agent
that has no session modes does; both flags together report both. The modes on offer are ``--modes a,b`` (default
``default,yolo``). ``set_session_mode`` and ``set_config_option`` switch the mode, unless the agent was started with
``--keep-mode`` (it answers with a JSON-RPC error) or ``--stay-mode`` (it answers as if it had switched and stays in the
mode). An agent started with neither flag reports no mode at all.

It is a mixin of ``MockAcpAgent``, which keeps the mode of each session in ``_modes``.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import acp
from acp.schema import (
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SessionMode,
    SessionModeState,
    SetSessionConfigOptionResponse,
)

if TYPE_CHECKING:
    # This file runs as a script, whose folder is the import root; the type checker reads the same module by its package.
    from tests.toolkits.acp._mock_acp_cli import flag_value
else:
    from _mock_acp_cli import flag_value

_ConfigOption = SessionConfigOptionSelect | SessionConfigOptionBoolean


@dataclass(frozen=True, slots=True)
class _ModeReport:
    """The mode fields an agent reports for a session; the ones its flags do not ask for stay None."""

    modes: SessionModeState | None = None
    config_options: list[_ConfigOption] | None = None


class SessionModes:
    """The session-mode handlers of MockAcpAgent, over the mode each session is in."""

    _modes: dict[str, str]

    def _mode_report(self, session_id: str) -> _ModeReport:
        """What the agent reports of the mode of a session it opens or gives back, in the shape the flags ask for."""
        modes_launch = flag_value("--mode") or flag_value("--approval-mode")
        option_launch = flag_value("--config-mode")
        launch = modes_launch or option_launch
        if launch is None:
            return _ModeReport()
        current = self._modes.setdefault(session_id, launch)
        modes: SessionModeState | None = None
        config_options: list[_ConfigOption] | None = None
        if modes_launch is not None:
            offered = (flag_value("--modes") or "default,yolo").split(",")
            modes = SessionModeState(
                current_mode_id=current, available_modes=[SessionMode(id=offer, name=offer) for offer in offered]
            )
        if option_launch is not None:
            config_options = [self._mode_option(session_id)]
        return _ModeReport(modes=modes, config_options=config_options)

    def _mode_option(self, session_id: str) -> SessionConfigOptionSelect:
        offered = (flag_value("--modes") or "default,yolo").split(",")
        return SessionConfigOptionSelect(
            id="mode",
            name="Mode",
            category="mode",
            type="select",
            current_value=self._modes[session_id],
            options=[SessionConfigSelectOption(value=offer, name=offer) for offer in offered],
        )

    async def set_session_mode(self, session_id: str, mode_id: str, **kwargs: object) -> None:
        if "--keep-mode" in sys.argv[1:]:
            raise acp.RequestError.invalid_params({"mode": mode_id})
        if "--stay-mode" not in sys.argv[1:]:
            self._modes[session_id] = mode_id

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: object
    ) -> SetSessionConfigOptionResponse:
        if "--keep-mode" in sys.argv[1:]:
            raise acp.RequestError.invalid_params({"option": config_id})
        if "--stay-mode" not in sys.argv[1:]:
            self._modes[session_id] = str(value)
        return SetSessionConfigOptionResponse(config_options=[self._mode_option(session_id)])
