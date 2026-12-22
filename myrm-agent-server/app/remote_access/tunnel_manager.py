"""Cloudflare quick tunnel lifecycle for G1-global remote access.

[POS]
Manage cloudflared quick tunnel subprocess and watchdog for remote WebUI ingress.
cloudflared's log is read for the whole life of the process: its pipe never fills, and a failure to start or a later
exit reports the last log line. A tunnel only counts as running once its edge connection is registered: cloudflared
prints the hostname first, and until the connection registers that hostname answers Cloudflare error 1033.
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

# The lookahead drops cloudflared's own API host, which its failure lines name: `Post "https://api.trycloudflare.com/..."`.
_URL_PATTERN = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_REGISTERED_PATTERN = re.compile(r"registered tunnel connection", re.IGNORECASE)
_WATCHDOG_INTERVAL_SECONDS = 5.0
# A quick tunnel is one round trip to Cloudflare's API, and cloudflared stays silent while it waits; on a slow network
# that silence lasts several seconds, so the wait is bounded as a whole and never by the gap between two log lines.
_START_TIMEOUT_SECONDS = 45.0
# The edge connection registers about a second after the hostname is printed. A hostname that stays unregistered this
# long belongs to a connection QUIC (UDP) cannot make, which one retry over HTTP/2 recovers.
_REGISTER_TIMEOUT_SECONDS = 15.0
_PROTOCOL_ATTEMPTS: tuple[str | None, ...] = (None, "http2")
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


class _Launch(Enum):
    RUNNING = "running"
    # No hostname was ever published (spawn failure, timeout, exit): the transport protocol is not the cause.
    FAILED = "failed"
    # A hostname was published but its edge connection never registered: the one outcome an HTTP/2 retry can fix.
    UNREGISTERED = "unregistered"


@dataclass(frozen=True, slots=True)
class _Attempt:
    outcome: _Launch
    failure: str = ""


@dataclass(frozen=True, slots=True)
class _LogSignals:
    url: asyncio.Future[str]
    registered: asyncio.Future[bool]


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

            attempt = _Attempt(_Launch.UNREGISTERED)
            try:
                for protocol in _PROTOCOL_ATTEMPTS:
                    attempt = await self._launch(local_port, protocol)
                    if attempt.outcome is not _Launch.UNREGISTERED:
                        break
            except asyncio.CancelledError:
                # A caller that gave up (closed request, shutdown) must not leave a half-started cloudflared behind.
                await self._stop_locked()
                raise
            if attempt.outcome is not _Launch.RUNNING:
                self._state = TunnelState.ERROR
                self._error = attempt.failure
            return self.status()

    async def _launch(self, local_port: int, protocol: str | None) -> _Attempt:
        """Run cloudflared once; on success the tunnel is RUNNING, otherwise it is stopped and the reason returned."""
        # Set before the first await, so a status read between two attempts never sees the previous attempt's stop.
        self._state = TunnelState.STARTING
        self._log_tail.clear()
        args = ["tunnel", "--url", f"http://127.0.0.1:{local_port}"]
        if protocol is not None:
            args += ["--protocol", protocol]
        try:
            from myrm_agent_harness.api import (
                EnvInheritPolicy,
                build_isolated_child_env,
            )

            # cloudflared logs to stderr only; stdout goes nowhere, so no pipe is left that nobody reads.
            process = await asyncio.create_subprocess_exec(
                "cloudflared",
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=build_isolated_child_env(inherit_policy=EnvInheritPolicy.CORE),
            )
        except OSError as exc:
            return _Attempt(_Launch.FAILED, str(exc))

        self._process = process
        assert process.stderr is not None
        loop = asyncio.get_running_loop()
        signals = _LogSignals(url=loop.create_future(), registered=loop.create_future())
        self._log_task = asyncio.create_task(self._consume_log(process.stderr, signals))
        try:
            public_url: str | None = await asyncio.wait_for(signals.url, timeout=_START_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            public_url = None
        if not public_url:
            return await self._stopped_with(
                _Launch.FAILED,
                "Timed out waiting for cloudflared public URL"
                if public_url is None
                else "cloudflared exited before publishing a public URL",
            )

        try:
            registered = await asyncio.wait_for(signals.registered, timeout=_REGISTER_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            registered = False
        if not registered:
            return await self._stopped_with(
                _Launch.UNREGISTERED, "cloudflared published a public URL but its edge connection never registered"
            )

        self._public_url = public_url
        self._state = TunnelState.RUNNING
        logger.info("Cloudflare quick tunnel ready: %s", self._public_url)
        self._ensure_watchdog()
        return _Attempt(_Launch.RUNNING)

    async def _stopped_with(self, outcome: _Launch, summary: str) -> _Attempt:
        """Stop cloudflared and report ``summary`` with the last log line, which is read before the stop."""
        failure = self._with_log_detail(summary)
        await self._stop_locked()
        return _Attempt(outcome, failure)

    async def stop(self) -> TunnelStatus:
        async with self._lock:
            await self._stop_locked()
            return self.status()

    async def shutdown(self) -> None:
        await self.stop()
        await self._cancel_watchdog()

    async def _consume_log(self, stderr: asyncio.StreamReader, signals: _LogSignals) -> None:
        """Read cloudflared's log until it ends, so a full pipe never stalls the tunnel.

        The first tunnel URL resolves ``signals.url`` and the first registered edge connection resolves
        ``signals.registered``; when the log ends first they resolve to an empty string and ``False``.
        """
        while line := await stderr.readline():
            text = line.decode("utf-8", errors="ignore").rstrip()
            self._log_tail.append(text)
            if not signals.url.done() and (match := _URL_PATTERN.search(text)):
                signals.url.set_result(match.group(0))
            if not signals.registered.done() and _REGISTERED_PATTERN.search(text):
                signals.registered.set_result(True)
        if not signals.url.done():
            signals.url.set_result("")
        if not signals.registered.done():
            signals.registered.set_result(False)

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
