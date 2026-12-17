"""Base class for RuntimeBackend implementations.

Encapsulates common logic shared by AcpRuntime and CliRuntime:
environment variable sanitization, timeout control, and response truncation.

[INPUT]
- toolkits.acp.types::AcpError, AcpErrorCode, BackendCapabilities, normalize_workspace (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- infra.tls_compat::with_node_system_ca (POS: Enterprise TLS compatibility: the system trust store for a Node child)
- toolkits.acp.auth.launch_env::account_env, cli_base_env (POS: The environment every launch of a CLI starts from)
- toolkits.acp.runtime.orphans::HOST_ENV, host_marker (POS: Agents that outlive the host that started them, and the sweep that ends them)
- toolkits.acp.runtime.turn_permissions::TurnPermissions (POS: The permission broker of one turn, as the backend of that turn sees it)

[OUTPUT]
- BaseRuntime: Abstract base for RuntimeBackend implementations; a runtime belongs to one workspace for its whole life.
- build_safe_env: Build the environment of a delegated child process: core variables only, plus the configured env, plus the home of its account, plus the system trust store while enterprise network compatibility is on.
- truncate_response: Truncate response text if it exceeds the configured limit.
- KEEPALIVE_SECONDS / working_status: how long a turn may be silent, and the ``working`` status it reports then.
- UNAUTHORIZED_RETRIES_LIMIT: how many refused-login retries in a row an agent's turn is given up after.

[POS]
Base class for RuntimeBackend implementations.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from typing import TYPE_CHECKING

from myrm_agent_harness.infra.tls_compat import with_node_system_ca
from myrm_agent_harness.toolkits.acp.auth.launch_env import account_env, cli_base_env
from myrm_agent_harness.toolkits.acp.drivers.host_env import host_owned_env
from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig
from myrm_agent_harness.toolkits.acp.runtime.orphans import HOST_ENV, host_marker
from myrm_agent_harness.toolkits.acp.runtime.turn_permissions import TurnPermissions
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    BackendCapabilities,
    BackendInfo,
    BackendStatus,
    BackendType,
    PermissionBroker,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
    normalize_workspace,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.context_brief import HistoryProvider

logger = logging.getLogger(__name__)

# An agent is silent while one tool call runs (a build, a long test run). Every this many seconds of silence the
# turn says it is still working, so a host that watches for activity does not take the quiet for a hang.
KEEPALIVE_SECONDS = 15.0
# Consecutive retries of a request answered 401 after which a turn is given up: a rejected login does not heal by
# retrying, while a token the agent refreshes on its own needs one retry.
UNAUTHORIZED_RETRIES_LIMIT = 3


def working_status(session_id: str, elapsed_seconds: float) -> RuntimeEvent:
    """The status of a silent turn: still ``working``, with how long it has been running.

    Not ``warning``: the tool path counts that as an error.
    """
    minutes, seconds = divmod(int(elapsed_seconds), 60)
    running = f"{minutes}m {seconds:02d}s" if minutes else f"{seconds}s"
    return create_event(RuntimeEventType.STATUS_UPDATE, session_id, status="working", message=running)


# Provider-secret env prefixes, for the ``config.env`` of a subscription-mode backend: an injected provider key
# would make the CLI bill an API key instead of the user's own login session.
# Kept exhaustive across the providers our backends (Codex/Claude/Gemini/Qwen/…) reach.
_SENSITIVE_ENV_PREFIXES = frozenset(
    {
        "OPENAI_",
        "ANTHROPIC_",
        "AZURE_",
        "GOOGLE_",
        "GEMINI_",
        "VERTEX_",
        "DEEPSEEK_",
        "TOGETHER_",
        "GROQ_",
        "COHERE_",
        "MISTRAL_",
        "XAI_",
        "QWEN_",
        "DASHSCOPE_",
        "MOONSHOT_",
        "KIMI_MODEL_",
        "PERPLEXITY_",
        "CEREBRAS_",
        "FIREWORKS_",
        "OPENROUTER_",
        "HF_",
        "HUGGINGFACE_",
        "AWS_SECRET",
        "AWS_BEARER_TOKEN",
    }
)


def _is_sensitive_key(upper_key: str) -> bool:
    """Whether an env var name matches a known provider-secret prefix."""
    return any(upper_key.startswith(prefix) for prefix in _SENSITIVE_ENV_PREFIXES)


def build_safe_env(
    config: RuntimeConfig,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build the environment of a delegated child process.

    Two layers, both honouring ``config.auth_mode``, then the account's home and the trust setting:

    1. Baseline — from the parent environment only the shared core variables (PATH, HOME, locale, proxy, …)
       and the variable that relocates this CLI's own login home are inherited. A delegated CLI hands its
       environment on to every command the model runs, so provider keys and the operator's other secrets
       stay behind; what a backend needs beyond the core is set through ``config.env``.
    2. Credential injection from ``config.env``:
       - ``api_key``: applied verbatim, letting the host inject the single
         provider key this backend should bill against.
       - ``subscription``: only non-secret entries are applied; injected provider
         secrets are dropped so the CLI is forced onto its own logged-in
         subscription session rather than silently falling back to a key.

    The home of the account the agent runs as (``config.account_home``) is applied over whatever the baseline or
    ``config.env`` says, so the agent can only ever see that account's login. The variables the host owns
    (``drivers.host_env.host_owned_env``: a contract's fixed settings and its inline configuration) come after it, so a
    configured value cannot switch off what the host relies on.

    While enterprise network compatibility is on, ``NODE_USE_SYSTEM_CA=1`` is added so a Node-based CLI validates
    against the operating system's trust store the way the host does; a value ``config.env`` sets wins.

    Last, ``MYRM_AGENT_HOST`` names this process as the host that started the agent (``orphans.host_marker``), whatever
    ``config.env`` says, so a host that is killed leaves agents the next host can tell from any other process.
    """
    env = cli_base_env(config.command, os.environ if base_env is None else base_env)

    if config.env:
        if config.auth_mode == "subscription":
            overrides = {k: v for k, v in config.env.items() if not _is_sensitive_key(k.upper())}
            dropped = config.env.keys() - overrides.keys()
            if dropped:
                logger.warning(
                    "build_safe_env auth_mode=subscription dropped injected provider secret(s)=%s",
                    sorted(dropped),
                )
            env.update(overrides)
        else:
            env.update(config.env)

    env.update(account_env(config.command, config.account_home))
    env.update(host_owned_env(config.command, env))
    env = with_node_system_ca(env)
    marker = host_marker()
    if marker is not None:
        env[HOST_ENV] = marker
    return env


def truncate_response(text: str, max_chars: int) -> str:
    """Truncate response text if it exceeds the configured limit."""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[truncated — response exceeded limit]"


class BaseRuntime:
    """Abstract base for RuntimeBackend implementations.

    Subclasses must implement ``_do_run_turn``, ``_do_cancel``, ``_do_resume``,
    ``_do_close``, and ``_do_get_status``.
    """

    def __init__(self, runtime_name: str, config: RuntimeConfig, backend_type: BackendType, *, workspace: str) -> None:
        self._name = runtime_name
        self._config = config
        self._backend_type: BackendType = backend_type
        # The directory the agent starts in and the root its file access is confined to; fixed at creation so a
        # runtime never serves a second workspace (the pool keeps one runtime per backend and workspace).
        self._workspace = normalize_workspace(workspace)
        self._alive = False

    # -- Properties (satisfy RuntimeBackend Protocol) --

    @property
    def name(self) -> str:
        return self._name

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities()

    @property
    def is_alive(self) -> bool:
        return self._alive

    # -- Public API --

    async def run_turn(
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
        """Execute a turn with timeout control and streaming truncation.

        Wraps ``_do_run_turn`` with ``asyncio.timeout``, applies per-character
        truncation on TEXT_DELTA events, and emits an error event on timeout
        or unexpected failure. The time limit does not run while ``permissions`` waits for a person.
        ``history`` is asked for the earlier messages only when the turn starts a session fresh.
        """
        char_count = 0
        max_chars = self._config.max_response_chars
        truncated = False

        try:
            # ``aclosing`` ends the turn generator (and so its process) the moment this stream stops, not at GC.
            async with asyncio.timeout(self._config.timeout_seconds) as clock:
                turn_permissions = None if permissions is None else TurnPermissions(permissions, clock)
                try:
                    async with aclosing(
                        self._do_run_turn(
                            prompt,
                            session_id,
                            mcp_servers=mcp_servers,
                            images=images,
                            roots=roots,
                            permissions=turn_permissions,
                            history=history,
                        )
                    ) as events:
                        async for event in events:
                            if truncated:
                                if event.type == RuntimeEventType.TEXT_DELTA:
                                    continue
                                yield event
                                continue

                            if event.type == RuntimeEventType.TEXT_DELTA:
                                content = event.data.get("content", "")
                                if isinstance(content, str):
                                    char_count += len(content)
                                    if char_count > max_chars:
                                        yield create_event(
                                            RuntimeEventType.TEXT_DELTA,
                                            session_id,
                                            content="\n\n[truncated — response exceeded limit]",
                                        )
                                        truncated = True
                                        continue

                            yield event
                finally:
                    if turn_permissions is not None:
                        turn_permissions.close()
        except TimeoutError:
            logger.error(
                "runtime_timeout name=%s session=%s timeout=%ds", self._name, session_id, self._config.timeout_seconds
            )
            # Terminate the spawned external process so a timed-out turn does not
            # leave an orphan CLI agent running in the background.
            await self.cancel(session_id)
            yield create_event(
                RuntimeEventType.ERROR,
                session_id,
                error=AcpError(
                    code=AcpErrorCode.TIMEOUT,
                    message=f"Agent '{self._name}' timed out after {self._config.timeout_seconds}s",
                    retryable=True,
                ),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("runtime_error name=%s session=%s error=%s", self._name, session_id, exc, exc_info=True)
            # A failed turn may still have a live process; clean it up before
            # surfacing the error to avoid process leaks on unexpected failures.
            await self.cancel(session_id)
            yield create_event(
                RuntimeEventType.ERROR,
                session_id,
                error=self._classify_failure(exc)
                or AcpError(
                    code=AcpErrorCode.UNKNOWN,
                    message=f"Agent '{self._name}' failed: {type(exc).__name__}: {exc}",
                ),
            )

    async def cancel(self, session_id: str) -> None:
        try:
            await self._do_cancel(session_id)
        except Exception:
            logger.debug("runtime_cancel_failed name=%s session=%s", self._name, session_id, exc_info=True)

    async def resume(self, session_id: str) -> bool:
        return await self._do_resume(session_id)

    async def get_info(self) -> BackendInfo:
        status = await self._do_get_status()
        return BackendInfo(
            name=self._name,
            backend_type=self._backend_type,
            status=status,
            capabilities=self.capabilities,
        )

    async def close(self) -> None:
        try:
            await self._do_close()
        except Exception:
            logger.debug("runtime_close_failed name=%s", self._name, exc_info=True)
        finally:
            self._alive = False
            logger.info("runtime_closed name=%s", self._name)

    # -- Template methods (subclasses implement) --

    def _classify_failure(self, exc: Exception) -> AcpError | None:
        """The structured error for a failure this transport can name (a refused login), or None for an unknown one."""
        return None

    async def _do_run_turn(
        self,
        prompt: str,
        session_id: str,
        *,
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: TurnPermissions | None = None,
        history: HistoryProvider | None = None,
    ) -> AsyncGenerator[RuntimeEvent]:
        raise NotImplementedError
        yield  # pragma: no cover — makes this an async generator

    async def _do_cancel(self, session_id: str) -> None:
        pass

    async def _do_resume(self, session_id: str) -> bool:
        return False

    async def _do_close(self) -> None:
        pass

    async def _do_get_status(self) -> BackendStatus:
        return "ready" if self._alive else "stopped"
