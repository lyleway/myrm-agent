"""Preflight guard that refuses a request which cannot fit the model's context window.

[INPUT]
- myrm_agent_harness.toolkits.llms.errors::MyrmLLMError, FailoverReason (POS: the CONTEXT_OVERFLOW error raised on overflow)
- myrm_agent_harness.toolkits.llms.utils.model_utils::get_model_context_limit (POS: context window of a chat model)
- myrm_agent_harness.utils.token_estimation::estimate_messages_tokens, text_utils::get_token_count (POS: local token estimates)

[OUTPUT]
- run_preflight_guard: raise a CONTEXT_OVERFLOW error before any network call when the estimated prompt exceeds the window

[POS]
Zero-cost local check ManagedLLM runs ahead of every call, so an oversized prompt fails at once instead of costing a 400.
The guard never blocks a call by failing itself: anything but a detected overflow is logged and let through.
"""

from __future__ import annotations

import asyncio
import json
import logging

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage

from myrm_agent_harness.core.config.model_identity import DEFAULT_MAX_CONTEXT_TOKENS
from myrm_agent_harness.toolkits.llms.errors import MyrmLLMError
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason

logger = logging.getLogger(__name__)


async def run_preflight_guard(
    main_llm: BaseChatModel,
    messages: list[BaseMessage],
    *,
    max_tokens: int | None = None,
    tools: object | None = None,
) -> None:
    """Estimate the prompt locally and raise a context overflow when it cannot fit ``main_llm``.

    The budget is the model's context window minus the requested output tokens (4096 when the request names none),
    with 2% headroom for tokenizer variance. Bound ``tools`` count against it as their JSON text.
    """
    try:
        from myrm_agent_harness.toolkits.llms.utils.model_utils import get_model_context_limit
        from myrm_agent_harness.utils.text_utils import get_token_count
        from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

        limit = get_model_context_limit(main_llm) or DEFAULT_MAX_CONTEXT_TOKENS
        threshold = int((limit - (max_tokens or 4096)) * 0.98)

        def _estimate_all_tokens() -> int:
            total = estimate_messages_tokens(messages)
            if tools:
                try:
                    total += get_token_count(json.dumps(tools, default=str))
                except Exception as e:
                    logger.debug("Failed to estimate tools tokens: %s", e)
            return total

        # A huge context takes long enough to count that it would stall the event loop.
        tokens = await asyncio.to_thread(_estimate_all_tokens)

        if tokens > threshold:
            logger.warning(
                "Preflight Guard Blocked: Estimated tokens %s > threshold %s (limit: %s)", tokens, threshold, limit
            )
            raise MyrmLLMError(
                error_code=FailoverReason.CONTEXT_OVERFLOW,
                default_msg=f"Context length exceeded (Preflight Guard): {tokens} > {threshold}",
            )
    except MyrmLLMError:
        raise
    except Exception as e:
        logger.debug("Preflight guard failed to run, bypassing: %s", e)
