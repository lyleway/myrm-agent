"""Fixtures for LLM fallback tests."""

from __future__ import annotations

from collections.abc import Callable

import pytest

import myrm_agent_harness.toolkits.llms.utils.model_utils as model_utils
import myrm_agent_harness.utils.text_utils as text_utils
import myrm_agent_harness.utils.token_estimation as token_estimation
from myrm_agent_harness.toolkits.llms.fallback.probe_throttle import (
    get_global_probe_throttle,
)


@pytest.fixture(autouse=True)
def _reset_global_probe_throttle() -> None:
    """Reset GlobalProbeThrottle singleton before each test.

    GlobalProbeThrottle is a module-level singleton that persists across tests.
    Without this fixture, a probe recorded in one test can throttle probes in
    subsequent tests that reuse the same model name.
    """
    get_global_probe_throttle().clear()


@pytest.fixture
def measure_prompt(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Fix what the preflight guard measures: the model's window, the prompt and the bound tools, in tokens."""

    def _measure(*, window: int | None, prompt: int, tools: int = 0) -> None:
        monkeypatch.setattr(model_utils, "get_model_context_limit", lambda llm: window)
        monkeypatch.setattr(token_estimation, "estimate_messages_tokens", lambda messages: prompt)
        monkeypatch.setattr(text_utils, "get_token_count", lambda text: tools)

    return _measure
