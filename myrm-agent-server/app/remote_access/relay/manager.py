"""Owner of this machine's relay link: the saved settings, the connector task and the status the settings page shows.

[INPUT]
- app.server.runtime_dev_info (POS: the backend port this process actually listens on)
- app.config.deploy_mode (POS: managed-sandbox detection)
- app.remote_access.relay.config (POS: validated settings and their persistence)
- app.remote_access.relay.connector (POS: the outbound connection)
- app.remote_access.relay.upstream (POS: the call into the local WebUI)

[OUTPUT]
- RelayManager: ``status``, ``configure``, ``clear``, ``restore``, ``shutdown``, ``link_base``, ``relay_url``
- RelayStatus: what the settings API reports (never the token); its state is the connector's LinkState
- get_relay_manager: the process-wide instance

[POS]
One manager per process, like the tunnel manager, but with a stable identity: the relay address and this desktop's
device id are saved, so the link a phone saved keeps working across restarts and the connection comes back on its own.
Every change goes through one lock and replaces the connector whole (stop, then start), so a status report can never
come from a connector that was already replaced. The link phones are given is only advertised while the relay is
connected: a pairing QR for a relay that cannot be reached would be a dead end.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from app.config.deploy_mode import is_sandbox
from app.remote_access.relay.config import (
    RelayConfigError,
    RelaySettings,
    delete_settings,
    load_settings,
    new_device_id,
    normalize_base_url,
    save_settings,
    validate_token,
)
from app.remote_access.relay.connector import Backoff, Connector, LinkState
from app.remote_access.relay.upstream import Upstream
from app.server.runtime_dev_info import get_runtime_dev_info

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RelayStatus:
    state: LinkState
    configured: bool
    base_url: str
    device_id: str
    # Where a phone's link starts; empty unless the relay is connected right now.
    link_base: str
    error: str


class RelayManager:
    def __init__(self, *, backoff: Backoff = Backoff()) -> None:  # noqa: B008 - immutable
        self._backoff = backoff
        self._lock = asyncio.Lock()
        self._settings: RelaySettings | None = None
        self._task: asyncio.Task[None] | None = None
        self._upstream: Upstream | None = None
        self._state = LinkState.OFF
        self._error = ""

    def status(self) -> RelayStatus:
        current = self._settings
        return RelayStatus(
            state=self._state,
            configured=current is not None,
            base_url=current.base_url if current else "",
            device_id=current.device_id if current else "",
            link_base=self.link_base() or "",
            error=self._error,
        )

    def link_base(self) -> str | None:
        current = self._settings
        if current is not None and self._state is LinkState.CONNECTED:
            return current.link_base
        return None

    def relay_url(self) -> str:
        """The relay's origin while this desktop is set to use it, for the Host allowlist."""
        current = self._settings
        return current.base_url if current is not None and current.enabled else ""

    async def restore(self) -> None:
        """Load the saved settings and reconnect when they were left enabled (startup)."""
        if is_sandbox():
            return
        async with self._lock:
            self._settings = await asyncio.to_thread(load_settings)
            if self._settings is not None and self._settings.enabled:
                self._start(self._settings)

    async def configure(
        self, *, base_url: str | None = None, token: str | None = None, enabled: bool | None = None
    ) -> RelayStatus:
        """Save a changed address, token or switch and apply it; omitted fields keep their saved value.

        A new relay needs both an address and a token; once saved, either can change alone.
        """
        async with self._lock:
            current = self._settings
            address = normalize_base_url(base_url) if base_url is not None else (current.base_url if current else None)
            secret = validate_token(token) if token is not None else (current.token if current else None)
            if address is None or secret is None:
                raise RelayConfigError("A relay address and token are required")
            updated = RelaySettings(
                base_url=address,
                token=secret,
                device_id=current.device_id if current else new_device_id(),
                enabled=enabled if enabled is not None else (current.enabled if current else True),
            )
            if updated != current:
                await asyncio.to_thread(save_settings, updated)
                self._settings = updated
            elif self._task is not None and not self._task.done():
                return self.status()
            await self._stop()
            if updated.enabled:
                self._start(updated)
            return self.status()

    async def clear(self) -> RelayStatus:
        """Disconnect and forget the relay, its token and this desktop's device id."""
        async with self._lock:
            await self._stop()
            await asyncio.to_thread(delete_settings)
            self._settings = None
            return self.status()

    async def shutdown(self) -> None:
        async with self._lock:
            await self._stop()

    def _report(self, state: LinkState, error: str) -> None:
        self._state = state
        self._error = error

    def _start(self, current: RelaySettings) -> None:
        backend_port = get_runtime_dev_info()["backend_port"]
        self._upstream = Upstream(f"http://127.0.0.1:{backend_port}")
        connector = Connector(current, self._upstream, self._report, backoff=self._backoff)
        self._state = LinkState.CONNECTING
        self._error = ""
        self._task = asyncio.create_task(self._supervise(connector), name="relay-connector")

    async def _supervise(self, connector: Connector) -> None:
        try:
            await connector.run()
        except Exception:
            logger.exception("The relay connector stopped unexpectedly")
            self._report(LinkState.FAILED, "The relay connector stopped unexpectedly; see the desktop log")

    async def _stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        upstream, self._upstream = self._upstream, None
        if upstream is not None:
            await upstream.close()
        self._state = LinkState.OFF
        self._error = ""


_manager: RelayManager | None = None


def get_relay_manager() -> RelayManager:
    global _manager
    if _manager is None:
        _manager = RelayManager()
    return _manager
