"""Permission brokers for tests: the person a turn asks, answering the way the test says."""

from __future__ import annotations

import asyncio
from pathlib import Path

from myrm_agent_harness.toolkits.acp.types import PermissionBroker, PermissionRequest, PermissionVerdict


class AnsweringBroker:
    """The host: answers every request with ``allowed`` (``None``: never answers) and keeps what it was asked.

    ``withdrawn`` tells that a request that was still waiting was given up (the turn ended or was stopped).
    """

    def __init__(self, allowed: bool | None) -> None:
        self._allowed = allowed
        self.asked: list[PermissionRequest] = []
        self.asked_event = asyncio.Event()
        self.withdrawn = False

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        self.asked_event.set()
        if self._allowed is None:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.withdrawn = True
                raise
        return PermissionVerdict(allowed=bool(self._allowed))


class LinkingBroker:
    """The workspace changing while the host decides: ``inner`` answers once the empty ``directory`` is a link.

    The host judged a path as it stood when the agent asked; a process that shares the workspace can swap a directory
    on that path for a link to ``elsewhere`` before the answer arrives.
    """

    def __init__(self, inner: PermissionBroker, directory: Path, elsewhere: Path) -> None:
        self._inner = inner
        self._directory = directory
        self._elsewhere = elsewhere

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self._directory.rmdir()
        self._directory.symlink_to(self._elsewhere, target_is_directory=True)
        return await self._inner.decide(request)
