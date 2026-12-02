"""KeyPoolLLM at the edges of the pool: an exhausted pool, a key with no model behind it, an error no key can fix.

Rotation is written out once per call path (async invoke, async stream, sync invoke), so every contract is
asserted on all three; a path that drifts from the others fails under its own id.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import NoReturn
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult

from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPool
from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM

_MESSAGES = [HumanMessage(content="hi")]
_CallPath = Callable[[KeyPoolLLM], Awaitable[object]]


class _ProviderError(Exception):
    """A provider failure carrying the HTTP status the key pool classifies it by."""

    def __init__(self, status_code: int, text: str) -> None:
        super().__init__(text)
        self.status_code = status_code


def _failing_model(key: str, attempts: list[str], error: Exception) -> MagicMock:
    """A pooled model that logs its key on every attempt and fails with ``error`` on all three call paths."""

    def _attempt() -> NoReturn:
        attempts.append(key)
        raise error

    async def _agenerate(*args: object, **kwargs: object) -> ChatResult:
        _attempt()

    async def _astream(*args: object, **kwargs: object) -> AsyncIterator[ChatGenerationChunk]:
        _attempt()
        yield  # unreachable by design: its presence makes this function an async generator

    def _generate(*args: object, **kwargs: object) -> ChatResult:
        _attempt()

    model = MagicMock()
    model.model = "test-model"
    model._agenerate = _agenerate
    model._astream = _astream
    model._generate = _generate
    return model


async def _agenerate(llm: KeyPoolLLM) -> object:
    return await llm._agenerate(_MESSAGES)


async def _astream(llm: KeyPoolLLM) -> object:
    return [chunk async for chunk in llm._astream(_MESSAGES)]


async def _generate(llm: KeyPoolLLM) -> object:
    return llm._generate(_MESSAGES)


every_call_path = pytest.mark.parametrize(
    "call", [_agenerate, _astream, _generate], ids=["agenerate", "astream", "generate"]
)


@every_call_path
@pytest.mark.asyncio
async def test_exhausted_pool_raises_the_last_key_error(call: _CallPath) -> None:
    keys = ["k1", "k2", "k3"]
    attempts: list[str] = []
    pool = CredentialPool(keys)
    instances = {
        key: _failing_model(key, attempts, _ProviderError(429, f"Rate limit exceeded on {key}")) for key in keys
    }
    llm = KeyPoolLLM(instances=instances, pool=pool)

    with pytest.raises(Exception, match="Rate limit exceeded on") as raised:
        await call(llm)

    assert sorted(attempts) == keys
    assert str(raised.value) == f"Rate limit exceeded on {attempts[-1]}"
    assert pool.available_count() == 0


@every_call_path
@pytest.mark.asyncio
async def test_key_without_a_model_is_reported_instead_of_returning_nothing(call: _CallPath) -> None:
    attempts: list[str] = []
    stray = _failing_model("stray", attempts, _ProviderError(429, "Rate limit exceeded"))
    llm = KeyPoolLLM(instances={"stray": stray}, pool=CredentialPool(["orphan"]))

    with pytest.raises(RuntimeError, match="failed to locate a credential pool instance"):
        await call(llm)

    assert attempts == []


@every_call_path
@pytest.mark.asyncio
async def test_error_no_other_key_can_fix_stops_at_the_first_key(call: _CallPath) -> None:
    keys = ["k1", "k2"]
    attempts: list[str] = []
    pool = CredentialPool(keys)
    overflow = _ProviderError(400, "maximum context length exceeded")
    llm = KeyPoolLLM(instances={key: _failing_model(key, attempts, overflow) for key in keys}, pool=pool)

    with pytest.raises(Exception, match="maximum context length"):
        await call(llm)

    assert len(attempts) == 1
    assert pool.available_count() == len(keys)


def test_pool_state_is_visible_and_recoverable_through_the_model() -> None:
    keys = ["k1", "k2"]
    pool = CredentialPool(keys)
    instances = {key: _failing_model(key, [], _ProviderError(429, "Rate limit exceeded")) for key in keys}
    llm = KeyPoolLLM(instances=instances, pool=pool)

    assert llm.pool is pool
    assert llm.instances is instances

    pool.report_error("k1", "rate_limit")
    assert llm.get_pool_stats()["available_keys"] == 1

    assert llm.reset_cooldowns("k1") == 1
    assert llm.get_pool_stats()["available_keys"] == len(keys)
