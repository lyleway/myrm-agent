"""Lazy judge-completion seam for eval assertions.

[INPUT]
- myrm_agent_harness.eval.judge_call::judge_completion (POS: LLM judge call with bounded retry)

[OUTPUT]
- judge_completion: one-shot judge answer text, importing the LLM transport only on call

[POS]
Keeps eval assertions importable without loading the model transport; the HTTP server imports the eval package at
startup, so the real judge call must stay behind this seam while tests can still patch
``myrm_agent_harness.eval.assertions.judge_completion``.
"""

from __future__ import annotations


async def judge_completion(
    *,
    model: str,
    prompt: str,
    api_key: str | None = None,
    api_base: str | None = None,
) -> str:
    from .judge_call import judge_completion as _judge

    return await _judge(model=model, prompt=prompt, api_key=api_key, api_base=api_base)
