"""Cloud Embedding Implementation.

Cloud API embedding backend for OpenAI, Azure OpenAI, Cohere, Voyage AI, Jina AI, SiliconFlow and any
OpenAI-compatible endpoint (Ollama included).

Features:
- Dimension management: uses preset dimensions for known models; auto-detects on first call for unknown models
- Optional cache integration (L1 LRU + L2 Redis + L3 API)
- Automatic retry on transient errors (network jitter, timeouts), per request: a batch that failed is sent again, the ones
  that answered are not
- Large inputs split into provider-sized requests (count, characters, a provider's token cap), a few in flight at once

[INPUT]
- .base::EmbeddingService (POS: Embedding contract layer)
- toolkits.memory.protocols.cache::EmbeddingCacheProtocol (POS: Cache protocol for embeddings)
- toolkits.llms.transport::aembed (POS: provider request and response handling)

[OUTPUT]
- CloudEmbedding: Concrete EmbeddingService backed by cloud APIs

[POS]
Cloud embedding backend. Translates the abstract EmbeddingService interface into embedding API calls with
retry, dimension detection, and optional caching.

"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

import httpx
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from myrm_agent_harness.toolkits.llms.errors.retry_after import extract_retry_after
from myrm_agent_harness.toolkits.llms.transport import LLMHTTPError
from myrm_agent_harness.toolkits.llms.transport.embeddings import aembed
from myrm_agent_harness.toolkits.retriever.embedding.base import EmbeddingService
from myrm_agent_harness.toolkits.retriever.embedding.window_policy import (
    SAFETY_MARGIN,
    EmbedInputTooLargeError,
    EmbedWindowPolicy,
    token_counter_for_model,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.memory.protocols.cache import (
        EmbeddingCacheProtocol,
    )

logger = logging.getLogger(__name__)


# Besides every 5xx: a request timeout, a conflict and a rate limit all clear by themselves.
_TRANSIENT_STATUSES = frozenset({408, 409, 429})
# A provider's own retry boundary is honoured up to this; a longer one is a quota, not a hiccup.
_MAX_RETRY_AFTER_SECONDS = 60.0


def _is_transient(exc: BaseException) -> bool:
    """A failure that may succeed on retry: a dropped or timed-out connection, a rate limit or a server-side fault."""
    if isinstance(exc, LLMHTTPError):
        status = exc.status_code
        return status is not None and (status in _TRANSIENT_STATUSES or status >= 500)
    return isinstance(exc, (httpx.TransportError, TimeoutError, ConnectionError, OSError))


DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_WAIT_MIN = 1.0
DEFAULT_RETRY_WAIT_MAX = 4.0

_MAX_TEXTS_PER_BATCH = 32
_MAX_CHARS_PER_BATCH = 100_000
# Requests of one call in flight at once: enough to hide the round trips of a long document, few enough to stay
# under the request rate a provider allows an ordinary account.
_MAX_CONCURRENT_BATCHES = 4

KNOWN_MODEL_DIMENSIONS: dict[str, int] = {
    # OpenAI
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    # Voyage AI
    "voyage-3": 1024,
    "voyage-3-lite": 512,
    "voyage-code-3": 1024,
    # Jina AI
    "jina-embeddings-v3": 1024,
    "jina-embeddings-v2-base-en": 768,
    # SiliconFlow
    "BAAI/bge-large-zh-v1.5": 1024,
    "netease-youdao/bce-embedding-base_v1": 768,
    "BAAI/bge-m3": 1024,
    "Pro/BAAI/bge-m3": 1024,
    "Qwen/Qwen3-Embedding-8B": 4096,
    "Qwen/Qwen3-Embedding-4B": 2560,
    # Cloudflare Workers AI
    "@cf/baai/bge-m3": 1024,
}

# Total tokens one request may carry, for models whose provider caps it below what a full
# _MAX_CHARS_PER_BATCH request holds. Cloudflare Workers AI answers HTTP 400 (code 8007) above 60,000 tokens
# for bge-m3, which spends up to one token per character (emoji 1.0, base64 0.76, JSON 0.66, prose 0.26-0.60),
# so the cap is spent as characters.
KNOWN_MODEL_MAX_REQUEST_TOKENS: dict[str, int] = {
    "@cf/baai/bge-m3": 60_000,
}


def _max_chars_per_request(model_variants: list[str]) -> int:
    """Characters one request may carry: the 413/timeout guard, or the provider's token cap with a safety margin."""
    for variant in model_variants:
        if variant in KNOWN_MODEL_MAX_REQUEST_TOKENS:
            return min(_MAX_CHARS_PER_BATCH, int(KNOWN_MODEL_MAX_REQUEST_TOKENS[variant] * SAFETY_MARGIN))
    return _MAX_CHARS_PER_BATCH


class CloudEmbedding(EmbeddingService):
    """Cloud embedding service.

    Supports OpenAI, Azure OpenAI, Cohere, Voyage AI, Jina AI, SiliconFlow and OpenAI-compatible endpoints
    with automatic batch splitting, retry on transient errors, and optional caching.

    Args:
        model: ``provider/model`` (e.g. "jina_ai/jina-embeddings-v3"), a bare OpenAI id ("text-embedding-3-small"),
            or any model id together with ``api_base`` (e.g. "BAAI/bge-m3").
        api_key: Provider API key; never read from the environment, so a gateway that needs none may omit it.
        api_base: Custom API base URL (optional).
        cache: Embedding cache instance for hit-rate optimization (optional).
        max_retries: Max retry attempts for transient errors (connection faults, 408/409/429 and 5xx answers).
        retry_wait_min: Minimum wait between retries in seconds.
        retry_wait_max: Maximum wait between retries in seconds.

    Example:
        ```python
        service = CloudEmbedding(
            model="BAAI/bge-m3",
            api_key="sk-xxx",
            api_base="https://api.siliconflow.cn/v1",
        )
        vectors = await service.embed_batch(["Hello world", "Another text"])
        single = await service.embed("Hello")
        ```
    """

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        api_key: str | None = None,
        api_base: str | None = None,
        cache: EmbeddingCacheProtocol | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_wait_min: float = DEFAULT_RETRY_WAIT_MIN,
        retry_wait_max: float = DEFAULT_RETRY_WAIT_MAX,
    ):
        self._model = model
        self._api_key = api_key
        self._api_base = api_base
        self._cache = cache
        self._max_retries = max_retries
        self._retry_wait_min = retry_wait_min
        self._retry_wait_max = retry_wait_max
        self._dimension: int | None = None

        model_variants: list[str] = [model]
        if "/" in model:
            model_variants.append(model.split("/", 1)[1])
            model_variants.append(model.rsplit("/", 1)[-1])
        self._max_chars_per_request = _max_chars_per_request(model_variants)

        for variant in model_variants:
            if variant in KNOWN_MODEL_DIMENSIONS:
                self._dimension = KNOWN_MODEL_DIMENSIONS[variant]
                cache_status = "enabled" if cache is not None else "disabled"
                logger.info(
                    f" Cloud embedding initialized: {model} | dim={self._dimension} | "
                    f"cache={cache_status} | retries={max_retries}"
                )
                break

        if self._dimension is None:
            cache_status = "enabled" if cache is not None else "disabled"
            logger.info(
                f" Cloud embedding initialized: {model} | dimension=auto-detect | "
                f"cache={cache_status} | retries={max_retries}"
            )

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            raise RuntimeError(
                f"Embedding dimension not yet determined for model '{self._model}'. "
                "Please call embed() or embed_batch() first to trigger auto-detection."
            )
        return self._dimension

    @property
    def input_token_limit(self) -> int:
        return EmbedWindowPolicy.for_model(self._model).max_input_tokens

    def _validate_input_sizes(self, texts: list[str]) -> None:
        limit = self.input_token_limit
        counter = token_counter_for_model(self._model)
        for text in texts:
            # o200k BPE undercounts CJK vs. BERT/XLM wordpiece (1 char == 1 token);
            # use the conservative upper-bound estimate for those models so oversized
            # inputs fail loud instead of silently truncating at the provider.
            token_count = counter(text)
            if token_count > limit:
                raise EmbedInputTooLargeError(
                    token_count=token_count,
                    limit=limit,
                    model=self._model,
                )

    def _retrying(self) -> AsyncRetrying:
        """Retry policy of one call: transient failures only, backing off, and never sooner than the provider asks."""
        backoff = wait_exponential(min=self._retry_wait_min, max=self._retry_wait_max)

        def wait(state: RetryCallState) -> float:
            delay = backoff(state)
            error = state.outcome.exception() if state.outcome is not None else None
            hinted = extract_retry_after(error) if isinstance(error, Exception) else None
            return max(delay, hinted) if hinted is not None and hinted <= _MAX_RETRY_AFTER_SECONDS else delay

        return AsyncRetrying(
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait,
            retry=retry_if_exception(_is_transient),
            reraise=True,
        )

    async def embed(self, text: str) -> list[float]:
        """Embed a single text with cache lookup and transient-error retry."""
        if self._cache is not None:
            cached = await self._cache.get(text)
            if cached is not None:
                return cached

        results = await self._embed_texts([text])
        vec = results[0] if results else []

        if self._cache is not None and vec:
            await self._cache.put(text, vec)

        return vec

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Embed multiple texts with cache integration and transient-error retry.

        Auto-detects embedding dimension on first call for unknown models.
        """
        if not texts:
            return []

        if self._cache is None:
            return await self._embed_texts(texts)

        cached = await self._cache.get_batch(texts)
        miss_indices = [i for i, v in enumerate(cached) if v is None]
        if not miss_indices:
            return [v for v in cached if v is not None]

        miss_texts = [texts[i] for i in miss_indices]

        new_vecs = await self._embed_texts(miss_texts)

        await self._cache.put_batch(miss_texts, new_vecs)

        result = list(cached)
        for idx, vec in zip(miss_indices, new_vecs, strict=True):
            result[idx] = vec
        return [v for v in result if v is not None]

    async def _embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed ``texts`` in provider-sized requests, a few at a time, each request retried on its own.

        Splits large inputs using dual protection (count + character volume) to avoid HTTP 413/timeout errors and
        provider token caps per request. A retry that covered the whole call would send the requests that already
        answered again, and the provider would bill them again.
        """
        if not texts:
            return []

        self._validate_input_sizes(texts)

        batches = self._split_into_batches(texts, self._max_chars_per_request)
        if len(batches) == 1:
            return await self._send_batch(batches[0])

        logger.debug(
            "Batch split: %d texts -> %d batches | Model: %s",
            len(texts),
            len(batches),
            self._model,
        )

        gate = asyncio.Semaphore(_MAX_CONCURRENT_BATCHES)

        async def send(batch: list[str]) -> list[list[float]]:
            async with gate:
                return await self._send_batch(batch)

        tasks = [asyncio.create_task(send(batch)) for batch in batches]
        try:
            answers = await asyncio.gather(*tasks)
        except BaseException:
            # A refused batch, or a caller that gave up, must not leave the other requests running and billing.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        return [vector for answer in answers for vector in answer]

    async def _send_batch(self, texts: list[str]) -> list[list[float]]:
        return await self._retrying()(self._call_embedding_api, texts)

    @staticmethod
    def _split_into_batches(texts: list[str], max_chars: int = _MAX_CHARS_PER_BATCH) -> list[list[str]]:
        """Greedy packing: split texts by count and character volume limits."""
        if len(texts) <= _MAX_TEXTS_PER_BATCH:
            total_chars = sum(len(t) for t in texts)
            if total_chars <= max_chars:
                return [texts]

        batches: list[list[str]] = []
        current_batch: list[str] = []
        current_chars = 0

        for text in texts:
            text_len = len(text)
            would_exceed_count = len(current_batch) >= _MAX_TEXTS_PER_BATCH
            would_exceed_chars = current_batch and (current_chars + text_len) > max_chars

            if would_exceed_count or would_exceed_chars:
                batches.append(current_batch)
                current_batch = []
                current_chars = 0

            current_batch.append(text)
            current_chars += text_len

        if current_batch:
            batches.append(current_batch)

        return batches

    async def _call_embedding_api(self, texts: list[str]) -> list[list[float]]:
        """Single API call to the embedding provider."""
        api_start = time.perf_counter()
        vectors = await aembed(
            self._model,
            [t if t.strip() else " " for t in texts],
            api_key=self._api_key,
            api_base=self._api_base,
        )
        api_time = (time.perf_counter() - api_start) * 1000

        if self._dimension is None and vectors:
            detected_dim = len(vectors[0])
            self._dimension = detected_dim
            logger.warning(
                f" Auto-detected embedding dimension: {detected_dim} for model '{self._model}'. "
                "This value will be cached for future use."
            )

        logger.debug(
            "Embedding API call completed | Texts: %d | API time: %.2fms | Model: %s",
            len(texts),
            api_time,
            self._model,
        )

        return vectors
