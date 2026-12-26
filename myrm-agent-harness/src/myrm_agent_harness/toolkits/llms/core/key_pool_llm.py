"""Key-pool LLM wrapper — transparent API key rotation on errors.

Wraps multiple ``TransportChatModel`` instances (same model, different keys)
behind a single ``BaseChatModel`` interface. On rate-limit, auth, or
billing errors the wrapper automatically rotates to the next available
key from the pool while preserving the pool's dispatch strategy.

Layering:  KeyPoolLLM (key rotation) → ManagedLLM (model failover)

[INPUT]
- core.credential_pool::CredentialPool (POS: Framework-level credential scheduling and rotation)
- errors.classifier::ErrorKind, classify_error (POS: LLM error classifier for failover decisions.)
- errors.exceptions::EgressChallengeBlockedError (POS: Standardized LLM exceptions for the Harness framework)
- errors.provider_window::extract_provider_window (POS: provider-stated retry boundary for key cooldown)
- utils.model_utils::WrapsChatModels (POS: the mixin of a chat model that serves requests through other chat models)
- utils.structured_output::StructuredOutputMixin (POS: the one ``with_structured_output`` the harness chat models share)

[OUTPUT]
- KeyPoolLLM: BaseChatModel with transparent key rotation and strategy-aware observability

[POS]
Framework-level LLM wrapper below ManagedLLM in the call chain, for high-throughput multi-pane scenarios where a
single API key would hit rate limits or become invalid. A structured answer is asked for exactly as on a single key:
the JSON-mode arguments of the binding are handed to whichever pooled model the rotation picks.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, NoReturn

from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable, RunnableBinding
from langchain_core.tools import BaseTool
from pydantic import PrivateAttr

from myrm_agent_harness.core.config.model_identity import ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPool
from myrm_agent_harness.toolkits.llms.errors.classifier import (
    ErrorKind,
    classify_error,
)
from myrm_agent_harness.toolkits.llms.errors.exceptions import EgressChallengeBlockedError
from myrm_agent_harness.toolkits.llms.errors.provider_window import extract_provider_window
from myrm_agent_harness.toolkits.llms.utils.model_utils import WrapsChatModels
from myrm_agent_harness.toolkits.llms.utils.structured_output import StructuredOutputMixin

logger = logging.getLogger(__name__)


_KEY_ROTATABLE_KINDS = frozenset(
    {
        ErrorKind.RATE_LIMIT,
        ErrorKind.AUTH,
        ErrorKind.BILLING,
    }
)


class KeyPoolLLM(StructuredOutputMixin, BaseChatModel, WrapsChatModels):
    """BaseChatModel wrapper that rotates API keys on key-specific errors.

    Holds one ``TransportChatModel`` instance per key and delegates calls to the
    currently selected instance. When a rate limit, auth failure, or billing
    error is detected, the failing key enters cooldown and the next available
    key is tried automatically.

    Transparent to callers — behaves exactly like a single ``TransportChatModel``.
    """

    _instances: dict[str, BaseChatModel] = PrivateAttr(default_factory=dict)
    _pool: CredentialPool = PrivateAttr()
    _primary_key: str = PrivateAttr(default="")

    def __init__(
        self,
        instances: dict[str, BaseChatModel],
        pool: CredentialPool,
    ) -> None:
        super().__init__()
        if not instances:
            raise ValueError("KeyPoolLLM requires at least one LLM instance")
        self._instances = instances
        self._pool = pool
        # Keep a stable reference for bind_tools / property delegation
        self._primary_key = next(iter(instances))
        logger.warning(
            "KeyPoolLLM initialized: %d keys for model %s using %s",
            pool.size,
            getattr(instances[self._primary_key], "model", "unknown"),
            pool.strategy.value,
        )

    @property
    def credential_pool(self) -> CredentialPool:
        return self._pool

    @property
    def pool(self) -> CredentialPool:
        return self._pool

    @property
    def instances(self) -> dict[str, BaseChatModel]:
        return self._instances

    # ------------------------------------------------------------------
    # BaseChatModel interface
    # ------------------------------------------------------------------

    def _report_error(self, key: str, exc: Exception, kind: ErrorKind) -> None:
        """Report an error to the pool, carrying the provider-stated wait when available."""
        hint = extract_provider_window(exc) if kind in (ErrorKind.RATE_LIMIT, ErrorKind.BILLING) else None
        self._pool.report_error(key, kind.value, cooldown_hint_s=hint.wait_s if hint else None)

    @staticmethod
    def _raise_challenge_blocked(key: str, exc: Exception, action: str = "request") -> NoReturn:
        masked_key = key[-6:] if len(key) >= 6 else "***"
        logger.error(
            "Cloudflare/WAF challenge blocked %s for key ...%s. "
            "Circuit breaker triggered: halting key rotation to protect remaining pool keys.",
            action,
            masked_key,
        )
        raise EgressChallengeBlockedError(
            default_msg=(
                f"Cloudflare/WAF anti-bot challenge blocked {action} for key ...{masked_key}: {exc}. "
                "Circuit breaker triggered: halting key rotation."
            ),
            context={"key_suffix": masked_key, "action": action},
            original_exc=exc,
        ) from exc

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        last_exc: Exception | None = None
        for _attempt in range(self._pool.size):
            key = self._pool.acquire()
            llm = self._instances.get(key)
            if llm is None:
                continue
            try:
                result = await llm._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
                self._pool.report_success(key)
                return result
            except Exception as exc:
                kind = classify_error(exc)
                if kind == ErrorKind.CHALLENGE_BLOCKED:
                    self._raise_challenge_blocked(key, exc, action="request")
                if kind not in _KEY_ROTATABLE_KINDS:
                    raise
                self._report_error(key, exc, kind)
                last_exc = exc
        if last_exc is None:
            raise RuntimeError("KeyPoolLLM failed to locate a credential pool instance")
        raise last_exc

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        last_exc: Exception | None = None
        for _attempt in range(self._pool.size):
            key = self._pool.acquire()
            llm = self._instances.get(key)
            if llm is None:
                continue
            try:
                async for chunk in llm._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                    yield chunk
                self._pool.report_success(key)
                return
            except Exception as exc:
                kind = classify_error(exc)
                if kind == ErrorKind.CHALLENGE_BLOCKED:
                    self._raise_challenge_blocked(key, exc, action="stream")
                if kind not in _KEY_ROTATABLE_KINDS:
                    raise
                self._report_error(key, exc, kind)
                last_exc = exc
        if last_exc is None:
            raise RuntimeError("KeyPoolLLM failed to locate a credential pool instance")
        raise last_exc

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Sync generation — mirrors the async rotation behavior."""
        last_exc: Exception | None = None
        for _attempt in range(self._pool.size):
            key = self._pool.acquire()
            llm = self._instances.get(key)
            if llm is None:
                continue
            try:
                result = llm._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
                self._pool.report_success(key)
                return result
            except Exception as exc:
                kind = classify_error(exc)
                if kind == ErrorKind.CHALLENGE_BLOCKED:
                    self._raise_challenge_blocked(key, exc, action="request")
                if kind not in _KEY_ROTATABLE_KINDS:
                    raise
                self._report_error(key, exc, kind)
                last_exc = exc
        if last_exc is None:
            raise RuntimeError("KeyPoolLLM failed to locate a credential pool instance")
        raise last_exc

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        """Bind tools to the pool as a whole, preserving key rotation.

        ``bind_tools`` returns a new binding and never mutates the model, so the
        binding must wrap the pool for the tools to travel with every request.
        All pooled instances share one model and endpoint, so the primary
        instance supplies the provider-specific call kwargs (tool schemas,
        ``tool_choice``, ...); re-binding them on the pool hands them to
        whichever key ``_agenerate`` / ``_astream`` select.
        """
        primary_binding = self._instances[self._primary_key].bind_tools(tools, **kwargs)
        if not isinstance(primary_binding, RunnableBinding):
            raise TypeError(f"pooled bind_tools must return a RunnableBinding, got {type(primary_binding).__name__}")
        return self.bind(**primary_binding.kwargs)

    # ------------------------------------------------------------------
    # Identity passthrough (model / api_base / base_url / wire_protocol)
    # ------------------------------------------------------------------
    # All pooled instances share the same model + endpoint, so delegate to
    # the stable primary instance. Downstream consumers (capability learning,
    # error diagnostics) read these via getattr()/property lookup.

    def wrapped_models(self) -> tuple[BaseChatModel, ...]:
        """The primary instance: every pooled instance is the same model behind another key."""
        return (self._instances[self._primary_key],)

    @property
    def model(self) -> str:
        """Model name of the pooled LLM instances."""
        return getattr(self._instances[self._primary_key], "model", "")

    @property
    def model_name(self) -> str | None:
        """Model name alias of the pooled LLM instances."""
        return getattr(self._instances[self._primary_key], "model_name", None)

    @property
    def api_base(self) -> str | None:
        """API base URL of the pooled LLM instances."""
        return getattr(self._instances[self._primary_key], "api_base", None)

    @property
    def base_url(self) -> str | None:
        """API base URL alias of the pooled LLM instances."""
        return getattr(self._instances[self._primary_key], "base_url", None) or self.api_base

    @property
    def wire_protocol(self) -> str | None:
        """Wire protocol of the pooled LLM instances (None when they declare none)."""
        return getattr(self._instances[self._primary_key], "wire_protocol", None)

    @property
    def resolved_metadata(self) -> ResolvedModelMetadata | None:
        """Resolved model identity/window/pricing metadata bound to the pooled leaf instances."""
        meta = getattr(self._instances[self._primary_key], "resolved_metadata", None)
        return meta if isinstance(meta, ResolvedModelMetadata) else None

    @property
    def _llm_type(self) -> str:
        return "key_pool_llm"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        primary = self._instances[self._primary_key]
        return {
            "model": getattr(primary, "model", "unknown"),
            "pool_size": self._pool.size,
            "pool_strategy": self._pool.strategy.value,
        }

    def get_pool_stats(self) -> dict[str, object]:
        """Get underlying credential pool stats for observability."""
        return self._pool.stats()

    def reset_cooldowns(self, key_suffix: str | None = None) -> int:
        """Reset cooldown timers in the credential pool."""
        return self._pool.reset_cooldowns(key_suffix)
