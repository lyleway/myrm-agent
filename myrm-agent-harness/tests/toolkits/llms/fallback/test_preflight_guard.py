"""The preflight guard refuses a prompt that cannot fit the model's window before any request is sent.

The budget is ``(window - output tokens) * 0.98``; the tests fix what the guard measures (see ``measure_prompt``) so
every verdict is checked against that arithmetic, boundary included.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import HumanMessage

import myrm_agent_harness.toolkits.llms.utils.model_utils as model_utils
import myrm_agent_harness.utils.token_estimation as token_estimation
from myrm_agent_harness.toolkits.llms.errors import MyrmLLMError
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from myrm_agent_harness.toolkits.llms.fallback.preflight_guard import run_preflight_guard

_MESSAGES = [HumanMessage(content="question")]
_TOOLS = [{"type": "function"}]
_GUARD_LOGGER = "myrm_agent_harness.toolkits.llms.fallback.preflight_guard"


async def test_prompt_over_the_budget_is_refused(measure_prompt: Callable[..., None]) -> None:
    measure_prompt(window=1000, prompt=900)

    with pytest.raises(MyrmLLMError) as refused:
        await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=100)

    assert refused.value.error_code == FailoverReason.CONTEXT_OVERFLOW
    assert refused.value.default_msg == "Context length exceeded (Preflight Guard): 900 > 882"


async def test_prompt_within_the_budget_goes_through(measure_prompt: Callable[..., None]) -> None:
    measure_prompt(window=1000, prompt=900)

    await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=10)


@pytest.mark.parametrize(
    ("max_tokens", "refused"),
    [(10, False), (50, True)],
    ids=["tools_still_fit", "tools_tip_it_over"],
)
async def test_bound_tools_count_against_the_budget(
    measure_prompt: Callable[..., None], max_tokens: int, refused: bool
) -> None:
    # The prompt alone is 900 tokens; the tools add 50, so the request needs 950 against 970 or 931.
    measure_prompt(window=1000, prompt=900, tools=50)

    if refused:
        with pytest.raises(MyrmLLMError) as raised:
            await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=max_tokens, tools=_TOOLS)
        assert raised.value.error_code == FailoverReason.CONTEXT_OVERFLOW
    else:
        await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=max_tokens, tools=_TOOLS)


async def test_the_budget_is_the_main_models_window(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[object] = []
    monkeypatch.setattr(model_utils, "get_model_context_limit", lambda llm: asked.append(llm) or 1000)
    monkeypatch.setattr(token_estimation, "estimate_messages_tokens", lambda messages: 1)
    main = MagicMock()

    await run_preflight_guard(main, _MESSAGES, max_tokens=10)

    assert asked == [main]


@pytest.mark.parametrize(
    ("prompt", "refused"),
    [(121_425, False), (121_426, True)],
    ids=["at_the_limit", "one_over"],
)
async def test_unnamed_window_and_output_fall_back_to_the_defaults(
    measure_prompt: Callable[..., None], prompt: int, refused: bool
) -> None:
    # No window (128000) and no output budget (4096): int((128000 - 4096) * 0.98) = 121425.
    measure_prompt(window=None, prompt=prompt)

    if refused:
        with pytest.raises(MyrmLLMError, match=f"{prompt} > 121425"):
            await run_preflight_guard(MagicMock(), _MESSAGES)
    else:
        await run_preflight_guard(MagicMock(), _MESSAGES)


async def test_tools_that_cannot_be_written_as_json_are_left_out(
    measure_prompt: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=_GUARD_LOGGER)
    measure_prompt(window=1000, prompt=900, tools=50)
    cyclic: list[object] = []
    cyclic.append(cyclic)

    await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=10, tools=cyclic)

    assert "Failed to estimate tools tokens: Circular reference detected" in caplog.text


async def test_a_guard_that_fails_to_run_lets_the_call_through(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _broken(messages: object) -> int:
        raise RuntimeError("tokenizer unavailable")

    caplog.set_level(logging.DEBUG, logger=_GUARD_LOGGER)
    monkeypatch.setattr(model_utils, "get_model_context_limit", lambda llm: 1000)
    monkeypatch.setattr(token_estimation, "estimate_messages_tokens", _broken)

    await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=10)

    assert "Preflight guard failed to run, bypassing: tokenizer unavailable" in caplog.text


async def test_counting_does_not_run_on_the_event_loop_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    counted_on: list[int] = []

    def _count(messages: object) -> int:
        counted_on.append(threading.get_ident())
        return 1

    monkeypatch.setattr(model_utils, "get_model_context_limit", lambda llm: 1000)
    monkeypatch.setattr(token_estimation, "estimate_messages_tokens", _count)

    await run_preflight_guard(MagicMock(), _MESSAGES, max_tokens=10)

    assert counted_on
    assert threading.get_ident() not in counted_on
