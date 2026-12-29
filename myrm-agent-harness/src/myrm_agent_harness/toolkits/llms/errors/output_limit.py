"""Output-token and total-context-window limits that a provider states when rejecting a request.

[INPUT]
- errors.normalize::normalize_provider_error (POS: lower-cased text of an error including nested bodies)

[OUTPUT]
- OutputLimit: the largest ``max_tokens`` a provider says it accepts, and what kind of statement that is
- parse_output_limit(): read an OutputLimit from a rejected-request exception
- parse_context_window_limit(): read an explicit deployment total context window from an overflow exception

[POS]
Pure wording parser shared by the generation retry loops, the presumed-overflow gate, and run-scoped
overflow window clamping. It only reads explicit limits the provider printed itself; output caps,
per-request remaining room, rate-limit/TPM ceilings, tier gates, and generic 400s never masquerade as
a deployment context window.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from myrm_agent_harness.toolkits.llms.errors.normalize import normalize_provider_error

_NUM = r"(\d[\d,]*)"

# Plausible physical deployment context windows: rejects nonsensical tiny values and overflow noise
# while covering 10M+ deployments (e.g. Llama 4 Scout at 10,485,760 tokens).
_MIN_PLAUSIBLE_CONTEXT_WINDOW: Final[int] = 1_024
_MAX_PLAUSIBLE_CONTEXT_WINDOW: Final[int] = 20_000_000


@dataclass(frozen=True, slots=True)
class OutputLimit:
    """A provider-stated limit on the completion budget of a rejected request.

    ``model_cap`` is True when the provider named the model's own output ceiling, which holds for
    every request to that model. It is False when the number is what this single request's context
    window has left after its prompt, which changes as the prompt does.
    """

    tokens: int
    model_cap: bool


# Wordings in which the provider names the model's own output ceiling.
_MODEL_CEILING_PATTERNS: tuple[re.Pattern[str], ...] = (
    # DashScope: "Range of max_tokens should be [1, 8192]"
    re.compile(rf"range of max_tokens should be\s*\[\s*\d+\s*,\s*{_NUM}\s*\]"),
    # DeepSeek: "the valid range of max_tokens is [1, 8192]"
    re.compile(rf"valid range of max_tokens is\s*\[\s*\d+\s*,\s*{_NUM}\s*\]"),
    # Azure / OpenAI: "This model supports at most 16384 completion tokens"
    re.compile(rf"supports at most\s+{_NUM}\s+completion tokens"),
    # Anthropic: "max_tokens: 8192 > 4096, which is the maximum allowed number of output tokens for <model>"
    re.compile(rf"max_tokens:\s*\d+\s*>\s*{_NUM}\s*,\s*which is the maximum allowed number of output tokens"),
    # OpenAI-compatible gateways: "max_tokens (384000) exceeds model's maximum output tokens (65536)"
    re.compile(
        rf"max_\w*tokens\s*\(\s*\d+\s*\)\s*exceeds (?:the )?(?:model's )?maximum output tokens\s*\(\s*{_NUM}\s*\)"
    ),
    # Volcengine Ark: "The parameter `max_tokens` ... is not valid: integer above maximum value, expected a value <= N"
    re.compile(rf"max_(?:completion_)?tokens\W.{{0,120}}?integer above maximum value\W+expected a value\s*<=\s*{_NUM}"),
    # Groq: "max_completion_tokens must be less than or equal to 40960"
    # SiliconFlow (code 20015): "max_tokens: Must be less than or equal to 16384"
    # Cohere: "too many tokens: max tokens must be less than or equal to 4096, the maximum output length for this model"
    re.compile(rf"max[_ ](?:completion[_ ])?tokens:?\s*must be less than or equal to\s*{_NUM}"),
    # AWS Bedrock Converse: "The maximum tokens you requested exceeds the model limit of 8192. Try again with ..."
    re.compile(rf"maximum tokens you requested exceeds the model limit of\s*{_NUM}"),
)

# Vertex / Gemini: "... a maxOutputTokens value of 65536 but the supported range is from 1 (inclusive) to 65536
# (exclusive)". The upper bound is exclusive, so the largest accepted value is one lower. Pinned to
# maxOutputTokens because temperature / topK rejections share the range wording.
_EXCLUSIVE_CEILING_RE = re.compile(
    rf"maxoutputtokens value of\s*\d+\s*but the supported range is from\s*\d+\s*\(inclusive\)\s*to\s*{_NUM}\s*\(exclusive\)"
)

# Wordings in which the provider prints the room its context window leaves for the completion.
_AVAILABLE_TOKENS_RE = re.compile(r"available\s*_?tokens\s*:\s*(\d+)")
_OPENROUTER_BREAKDOWN_RE = re.compile(r"\((\d+)\s+of text input,\s*(\d+)\s+of tool input,\s*\d+\s+in the output\)")
_MAX_CTX_LENGTH_RE = re.compile(rf"maximum context length is {_NUM}\s*token")
_CHAR_PROMPT_RE = re.compile(r"prompt contains (\d+)\s*character")
_INPUT_TOKENS_RE = re.compile(r"prompt contains (?:at least )?(\d+)\s*input tokens")
_OPENAI_SPLIT_RE = re.compile(rf"\(\s*{_NUM}\s+in (?:the messages|your prompt)")
_PASSED_INPUT_TOKENS_RE = re.compile(
    rf"you passed\s+{_NUM}\s+input tokens.*?context length is only\s+{_NUM}\s+tokens", re.S
)
_CONTEXT_SUM_RE = re.compile(rf"exceed context limit\D*{_NUM}\s*\+\s*{_NUM}\s*>\s*{_NUM}")
# Hugging Face TGI: "`inputs` tokens + `max_new_tokens` must be <= 4096. Given: 3000 `inputs` tokens and 2000
# `max_new_tokens`". The first number is the whole window, the second the prompt; gateways may strip the backticks.
_TOTAL_TOKENS_RE = re.compile(
    rf"inputs`?\s+tokens\s*\+\s*`?max_new_tokens`?\s*must be\s*<=\s*{_NUM}\.\s*given:\s*{_NUM}\s*`?inputs"
)

# Rate-limit / throughput / subscription tier gates never state a deployment's total context window.
_NON_CONTEXT_WINDOW_RE = re.compile(
    r"\btpm\b|tokens?\s*(?:per\s+minute|/\s*min(?:ute)?)|rate.?limit|too many requests"
    r"|requests per (?:minute|hour|day)|extra usage.+(?:required|needed).+long context"
    r"|\bfree\s+tier\b|\bsubscription\s+tier\b"
    r"|\bplan(?:'s)?\s+(?:maximum\s+)?(?:context|token)\s+(?:window|length|size|limit)\b"
)

# Wordings in which the provider explicitly names the deployment's total context window.
# Each entry pairs a compiled pattern with the 1-based capture group holding the total window.
_CONTEXT_WINDOW_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    # OpenAI / Azure / OpenRouter / vLLM / DeepSeek / LM Studio
    (_MAX_CTX_LENGTH_RE, 1),
    # "you passed X input tokens ... context length is only Y tokens"
    (_PASSED_INPUT_TOKENS_RE, 2),
    # Anthropic: "prompt is too long: 215000 tokens > 200000 maximum"
    (re.compile(rf"prompt is too long:\s*\d[\d,]*\s*tokens?\s*>\s*{_NUM}\s*maximum\b"), 1),
    # "exceed context limit ... X + Y > Z"
    (_CONTEXT_SUM_RE, 3),
    # Hugging Face TGI: "`inputs` tokens + `max_new_tokens` must be <= 4096"
    (re.compile(rf"inputs`?\s+tokens\s*\+\s*`?max_new_tokens`?\s*must be\s*<=\s*{_NUM}\b"), 1),
    # vLLM / SGLang: "exceeds the max_model_len of 32768", "max_model_len=65536"
    (re.compile(rf"\bmax_model_len\b\s*(?:is|of)?\s*[:=(]?\s*{_NUM}\b"), 1),
    (re.compile(rf"\bmaximum model length\b\s*(?:is|of)?\s*[:=(]?\s*{_NUM}\b"), 1),
    # Gemini / Vertex: "input token count (150000) exceeds the maximum number of tokens allowed (131072)"
    (
        re.compile(
            rf"input token count\s*\(\s*\d[\d,]*\s*\)\s*exceeds the maximum number of tokens allowed\s*\(\s*{_NUM}\s*\)"
        ),
        1,
    ),
    # llama.cpp: "available context size (8192 tokens)"
    (re.compile(rf"available context size\s*\(\s*{_NUM}\s*(?:tokens?)?\s*\)"), 1),
    # Explicit "exceeds ... context window/length/size/limit of N tokens"
    (
        re.compile(
            rf"exceed(?:s|ed)?\s+(?:the\s+)?(?:model(?:'s)?\s+)?(?:maximum\s+)?(?:available\s+)?"
            rf"context\s+(?:window|length|size|limit)\s*(?:of|is|:)?\s*{_NUM}\s*tokens?\b"
        ),
        1,
    ),
    # Explicit "context window/length/size/limit is/of N tokens"
    (
        re.compile(
            rf"(?:model(?:'s)?\s+)?(?:maximum\s+)?context\s+(?:window|length|size|limit)"
            rf"\s*(?:is|of|:)\s*{_NUM}\s*tokens?\b"
        ),
        1,
    ),
    # "longer than the model's maximum context length of N tokens"
    (
        re.compile(
            rf"longer than the model(?:'s)?\s+(?:maximum\s+)?context\s+(?:length|window)"
            rf"\s*(?:of\s*)?{_NUM}\s*tokens?\b"
        ),
        1,
    ),
    # Cohere: "too many tokens: size limit exceeded ... The limit for this model is 132000 tokens."
    (re.compile(rf"too many tokens:.*?(?:the\s+)?limit for this model is\s*{_NUM}\s*tokens?\b", re.S), 1),
    # OpenAI-compatible: "Maximum input length is 32768 tokens, but got 40000 tokens."
    (re.compile(rf"maximum input length is\s*{_NUM}\s*tokens?\b"), 1),
)

# Keyword groups that mark a message as an output-budget complaint for the window formats whose
# regexes alone are loose (they also appear in plain prompt-overflow rejections).
_OUTPUT_BUDGET_KEYWORDS: tuple[tuple[str, ...], ...] = (
    ("max_tokens", "available_tokens"),
    ("max_tokens", "available tokens"),
    ("in the output", "maximum context length"),
    ("maximum context length", "requested", "output tokens"),
)


def _as_int(raw: str) -> int:
    return int(raw.replace(",", ""))


def _looks_like_output_budget_error(msg: str) -> bool:
    return any(all(keyword in msg for keyword in group) for group in _OUTPUT_BUDGET_KEYWORDS)


def _model_ceiling(msg: str) -> int | None:
    for pattern in _MODEL_CEILING_PATTERNS:
        match = pattern.search(msg)
        if match and (tokens := _as_int(match.group(1))) >= 1:
            return tokens
    if (match := _EXCLUSIVE_CEILING_RE.search(msg)) and (tokens := _as_int(match.group(1)) - 1) >= 1:
        return tokens
    return None


def _remainder_candidates(msg: str) -> Iterator[int]:
    """Yield the completion room each recognised wording implies, most direct statement first."""
    gated = _looks_like_output_budget_error(msg)
    ctx = _MAX_CTX_LENGTH_RE.search(msg)
    window = _as_int(ctx.group(1)) if ctx else 0

    if gated and (match := _AVAILABLE_TOKENS_RE.search(msg)):
        yield int(match.group(1))
    if gated and window and (match := _OPENROUTER_BREAKDOWN_RE.search(msg)):
        yield window - int(match.group(1)) - int(match.group(2))
    if gated and window and (match := _INPUT_TOKENS_RE.search(msg)):
        yield window - int(match.group(1))
    if gated and window and (match := _CHAR_PROMPT_RE.search(msg)):
        # LM Studio / llama.cpp report characters; ~3 characters per token is the conservative estimate.
        yield window - (int(match.group(1)) + 2) // 3
    if window and (match := _OPENAI_SPLIT_RE.search(msg)):
        yield window - _as_int(match.group(1))
    if match := _PASSED_INPUT_TOKENS_RE.search(msg):
        yield _as_int(match.group(2)) - _as_int(match.group(1))
    if match := _CONTEXT_SUM_RE.search(msg):
        yield _as_int(match.group(3)) - _as_int(match.group(1))
    if match := _TOTAL_TOKENS_RE.search(msg):
        yield _as_int(match.group(1)) - _as_int(match.group(2))


def _window_remainder(msg: str) -> int | None:
    return next((room for room in _remainder_candidates(msg) if room >= 1), None)


def parse_output_limit(exc: Exception) -> OutputLimit | None:
    """Extract the output limit a provider stated in a rejection, or None when it stated none."""
    msg = normalize_provider_error(exc).message
    if (ceiling := _model_ceiling(msg)) is not None:
        return OutputLimit(tokens=ceiling, model_cap=True)
    if (room := _window_remainder(msg)) is not None:
        return OutputLimit(tokens=room, model_cap=False)
    return None


def parse_context_window_limit(exc: Exception) -> int | None:
    """Extract an explicit deployment total context window from a provider rejection.

    Strictly rejects HTTP 429, rate-limit/TPM/subscription-tier gates, pure output-ceiling
    rejections, remaining-room numbers, prompt-size-only messages, and generic 400s.
    """
    normalized = normalize_provider_error(exc)
    if normalized.status_code == 429:
        return None
    msg = normalized.message
    if not msg or _NON_CONTEXT_WINDOW_RE.search(msg) or _model_ceiling(msg) is not None:
        return None
    for pattern, group_index in _CONTEXT_WINDOW_PATTERNS:
        match = pattern.search(msg)
        if match:
            tokens = _as_int(match.group(group_index))
            if _MIN_PLAUSIBLE_CONTEXT_WINDOW <= tokens <= _MAX_PLAUSIBLE_CONTEXT_WINDOW:
                return tokens
    return None


__all__ = ["OutputLimit", "parse_context_window_limit", "parse_output_limit"]
