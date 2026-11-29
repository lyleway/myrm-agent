"""A long input goes to the provider a few requests at a time, and each request is retried on its own."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Sequence

import httpx
import pytest

from myrm_agent_harness.toolkits.llms.transport.errors import LLMHTTPError
from myrm_agent_harness.toolkits.retriever.embedding import cloud_embedding
from myrm_agent_harness.toolkits.retriever.embedding.cloud_embedding import (
    _MAX_CONCURRENT_BATCHES,
    _MAX_TEXTS_PER_BATCH,
    CloudEmbedding,
)

BATCHES = 12
TEXTS = [f"text {index}" for index in range(BATCHES * _MAX_TEXTS_PER_BATCH)]


def _refusal(status: int) -> LLMHTTPError:
    request = httpx.Request("POST", "https://provider.test/v1/embeddings")
    return LLMHTTPError("openai", status, "refused", httpx.Response(status, request=request))


def _batch_of(texts: Sequence[str]) -> int:
    return int(texts[0].split()[1]) // _MAX_TEXTS_PER_BATCH


class _Provider:
    """``aembed`` stand-in that answers each text with its own number and keeps track of its requests."""

    def __init__(
        self,
        delay: Callable[[int], float] = lambda batch: 0.02,
        failures: dict[int, list[BaseException]] | None = None,
    ) -> None:
        self._delay = delay
        self._failures = {batch: list(errors) for batch, errors in (failures or {}).items()}
        self.requests: list[list[str]] = []
        self.in_flight = 0
        self.peak_in_flight = 0
        self.cut_off = 0

    async def __call__(self, model: str, texts: Sequence[str], **_: object) -> list[list[float]]:
        self.requests.append(list(texts))
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        batch = _batch_of(texts)
        try:
            await asyncio.sleep(self._delay(batch))
            if self._failures.get(batch):
                raise self._failures[batch].pop(0)
            return [[float(text.split()[1])] for text in texts]
        except asyncio.CancelledError:
            self.cut_off += 1
            raise
        finally:
            self.in_flight -= 1


def _service(monkeypatch: pytest.MonkeyPatch, provider: _Provider) -> CloudEmbedding:
    monkeypatch.setattr(cloud_embedding, "aembed", provider)
    return CloudEmbedding(model="text-embedding-3-small", api_key="k", retry_wait_min=0, retry_wait_max=0)


async def test_requests_run_a_few_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _Provider()

    vectors = await _service(monkeypatch, provider).embed_batch(TEXTS)

    assert len(vectors) == len(TEXTS)
    assert len(provider.requests) == BATCHES
    assert 1 < _MAX_CONCURRENT_BATCHES == provider.peak_in_flight


async def test_answers_keep_the_order_of_the_texts_whatever_order_the_requests_finish_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _Provider(delay=lambda batch: 0.06 - 0.004 * batch)

    vectors = await _service(monkeypatch, provider).embed_batch(TEXTS)

    assert [vector[0] for vector in vectors] == [float(index) for index in range(len(TEXTS))]


async def test_a_transient_refusal_sends_only_the_request_that_failed_again(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _Provider(failures={7: [_refusal(503)]})

    vectors = await _service(monkeypatch, provider).embed_batch(TEXTS)

    assert [vector[0] for vector in vectors] == [float(index) for index in range(len(TEXTS))]
    sent = Counter(text for request in provider.requests for text in request)
    again = {text for text, count in sent.items() if count > 1}
    assert again == {text for text in TEXTS if _batch_of([text]) == 7}
    assert len(provider.requests) == BATCHES + 1


async def test_a_refusal_that_will_repeat_stops_the_other_requests_and_reaches_the_caller_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _Provider(delay=lambda batch: 0.0 if batch == 1 else 0.3, failures={1: [_refusal(401)]})

    with pytest.raises(LLMHTTPError) as raised:
        await _service(monkeypatch, provider).embed_batch(TEXTS)

    assert raised.value.status_code == 401
    assert provider.in_flight == 0
    assert provider.cut_off == len(provider.requests) - 1, "every request but the refused one was cut off"
    assert len(provider.requests) < BATCHES, "the batches still waiting for a slot never started"


async def test_a_caller_that_gives_up_cuts_off_every_request(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _Provider(delay=lambda batch: 0.5)
    call = asyncio.create_task(_service(monkeypatch, provider).embed_batch(TEXTS))
    while provider.in_flight < _MAX_CONCURRENT_BATCHES:
        await asyncio.sleep(0)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert provider.in_flight == 0
    assert provider.cut_off == len(provider.requests)
    assert asyncio.all_tasks() == {asyncio.current_task()}
