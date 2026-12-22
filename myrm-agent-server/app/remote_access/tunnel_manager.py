"""Cloudflare quick tunnel lifecycle for G1-global remote access.

[POS]
Manage cloudflared quick tunnel subprocess and watchdog for remote WebUI ingress.
cloudflared's log is read for the whole life of the process: its pipe never fills, and a failure to start or a later
exit reports the last log line.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
from collections import deque
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)

_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_WATCHDOG_INTERVAL_SECONDS = 5.0
# A quick tunnel is one round trip to Cloudflare's API, and cloudflared stays silent while it waits; on a slow network
# that silence lasts several seconds, so the wait is bounded as a whole and never by the gap between two log lines.
_START_TIMEOUT_SECONDS = 45.0
_LOG_TAIL_LINES = 20
_LOG_DETAIL_MAX_CHARS = 200


class TunnelState(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TunnelStatus:
    state: TunnelState
    public_url: str = ""
    error: str = ""
    provider: str = "cloudflare_quick"


class TunnelManager:
    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._state = TunnelState.STOPPED
        self._public_url = ""
        self._error = ""
        self._lock = asyncio.Lock()
        self._watchdog_task: asyncio.Task[None] | None = None
        self._log_task: asyncio.Task[None] | None = None
        self._log_tail: deque[str] = deque(maxlen=_LOG_TAIL_LINES)

    def status(self) -> TunnelStatus:
        return TunnelStatus(
            state=self._state,
            public_url=self._public_url,
            error=self._error,
        )

    async def start(self, *, local_port: int) -> TunnelStatus:
        async with self._lock:
            if self._state == TunnelState.RUNNING and self._public_url:
                return self.status()
            await self._stop_locked()
            if shutil.which("cloudflared") is None:
                self._state = TunnelState.ERROR
                self._error = "cloudflared binary not found in PATH"
                return self.status()

            self._state = TunnelState.STARTING
            self._error = ""
            self._public_url = ""
            self._log_tail.clear()
            try:
                from myrm_agent_harness.api import (
                    EnvInheritPolicy,
                    build_isolated_child_env,
                )

                # cloudflared logs to stderr only; stdout goes nowhere, so no pipe is left that nobody reads.
                process = await asyncio.create_subprocess_exec(
                    "cloudflared",
                    "tunnel",
                    "--url",
                    f"http://127.0.0.1:{local_port}",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    env=build_isolated_child_env(inherit_policy=EnvInheritPolicy.CORE),
                )
            except OSError as exc:
                self._state = TunnelState.ERROR
                self._error = str(exc)
                return self.status()

            self._process = process
            assert process.stderr is not None
            url_ready: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._log_task = asyncio.create_task(self._consume_log(process.stderr, url_ready))
            try:
                public_url: str | None = await asyncio.wait_for(url_ready, timeout=_START_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                public_url = None

            if public_url:
                self._public_url = public_url
                self._state = TunnelState.RUNNING
                logger.info("Cloudflare quick tunnel ready: %s", self._public_url)
                self._ensure_watchdog()
                return self.status()

            failure = self._with_log_detail(
                "Timed out waiting for cloudflared public URL"
                if public_url is None
                else "cloudflared exited before publishing a public URL"
            )
            await self._stop_locked()
            self._state = TunnelState.ERROR
            self._error = failure
            return self.status()

    async def stop(self) -> TunnelStatus:
        async with self._lock:
            await self._stop_locked()
            return self.status()

    async def shutdown(self) -> None:
        await self.stop()
        await self._cancel_watchdog()

    async def _consume_log(self, stderr: asyncio.StreamReader, url_ready: asyncio.Future[str]) -> None:
        """Read cloudflared's log until it ends, so a full pipe never stalls the tunnel.

        The first tunnel URL resolves ``url_ready``; it resolves to an empty string when the log ends without one.
        """
        while line := await stderr.readline():
            text = line.decode("utf-8", errors="ignore").rstrip()
            self._log_tail.append(text)
            if not url_ready.done() and (match := _URL_PATTERN.search(text)):
                url_ready.set_result(match.group(0))
        if not url_ready.done():
            url_ready.set_result("")

    def _with_log_detail(self, summary: str) -> str:
        """``summary`` followed by cloudflared's last log line, which is where the reason for a failure is."""
        last = self._log_tail[-1] if self._log_tail else ""
        return f"{summary}: {last[:_LOG_DETAIL_MAX_CHARS]}" if last else summary

    def _ensure_watchdog(self) -> None:
        if self._watchdog_task is not None and not self._watchdog_task.done():
            return
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def _cancel_watchdog(self) -> None:
        task = self._watchdog_task
        self._watchdog_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _watchdog_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(_WATCHDOG_INTERVAL_SECONDS)
                async with self._lock:
                    process = self._process
                    if process is None:
                        continue
                    if process.returncode is None:
                        continue
                    self._state = TunnelState.ERROR
                    self._error = self._with_log_detail(f"cloudflared exited with code {process.returncode}")
                    self._public_url = ""
                    self._process = None
                    logger.warning("Cloudflare quick tunnel exited: %s", self._error)
        except asyncio.CancelledError:
            raise

    async def _stop_locked(self) -> None:
        process = self._process
        self._process = None
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        log_task, self._log_task = self._log_task, None
        if log_task is not None:
            log_task.cancel()
            await asyncio.gather(log_task, return_exceptions=True)
        self._state = TunnelState.STOPPED
        self._public_url = ""
        self._error = ""


_tunnel_manager = TunnelManager()


def get_tunnel_manager() -> TunnelManager:
    return _tunnel_manager


__all__ = ["TunnelManager", "TunnelState", "TunnelStatus", "get_tunnel_manager"]
