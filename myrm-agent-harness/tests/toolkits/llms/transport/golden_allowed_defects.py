"""Registered differences, section: defects of the baseline request construction.

[INPUT]
- golden_allowed_types (POS: AllowedDiff, the provider groups and the predicates the rules use)

[OUTPUT]
- DEFECT_RULES: the rules of this section, in registry order

[POS]
The baseline request was invalid or unsafe for the provider: a leaked or misplaced field, a wrong endpoint, a
parameter the API refuses. Assembled with the other sections into ``golden_allowed.RULES``; each rule states why the
difference is wanted.
"""

from __future__ import annotations

from .golden_allowed_types import ANTHROPIC, GEMINI, NATIVE_SEARCH_CLAUDE, AllowedDiff, _Change, contains


def _only_empty_assistant_turn_omitted(diff: _Change) -> bool:
    """Whether ``new`` equals ``old`` with only the empty ``output_text`` assistant turn removed."""
    if not isinstance(diff.old, list) or not isinstance(diff.new, list):
        return False
    empty_turn = {"role": "assistant", "content": [{"type": "output_text", "text": ""}]}
    return [item for item in diff.old if item != empty_turn] == diff.new


DEFECT_RULES: tuple[AllowedDiff, ...] = (
    # --- defects of the baseline request construction -------------------------------------------------------------
    AllowedDiff(
        "model-kwargs-leak",
        "The caller's `model_kwargs` container was copied into the provider body as an unknown top-level field.",
        "-",
        r"/body/model(_k|K)wargs",
    ),
    AllowedDiff(
        "stream-false-explicit",
        "`stream: false` (the default of every OpenAI-compatible API) was sent explicitly by some providers.",
        "-",
        r"/body/stream",
    ),
    AllowedDiff(
        "bearer-beside-vendor-key",
        "A bearer Authorization header was added next to the vendor's own key header (x-api-key, x-goog-api-key, "
        "api-key). It is sent only to custom Anthropic hosts, where gateways expect it.",
        "-",
        r"/headers/authorization",
        providers=(*ANTHROPIC, "azure", *GEMINI),
    ),
    AllowedDiff(
        "anthropic-doubled-version-path",
        "An api_base that already ended in /v1 produced `/v1/v1/messages`.",
        "~",
        r"/url",
        providers=(*ANTHROPIC, "openai_like"),
        when=contains("old", "/v1/v1/messages"),
    ),
    AllowedDiff(
        "lm-studio-default-endpoint",
        "LM Studio without an api_base was sent to api.openai.com with the caller's key; the default is its own "
        "server.",
        "~",
        r"/url",
        providers=("lm_studio",),
        when=contains("old", "api.openai.com"),
    ),
    AllowedDiff(
        "sdk-fingerprint-headers",
        "Some calls of the baseline library went through the OpenAI Python SDK, which stamps its own client "
        "fingerprint (platform, runtime, package version, retry counter, read timeout) on the request. The transport "
        "has no SDK.",
        "-",
        r"/headers/x-stainless-[a-z-]+",
    ),
    AllowedDiff(
        "thinking-floor-not-clamped-to-catalog",
        "With no budget set, a thinking model gets the 16384-token floor. The baseline library then lowered it to the "
        "catalog's output ceiling (8192 for MiniMax-M2) without saying so; the transport sends the floor and, if the "
        "provider refuses it, learns the limit from the error and retries. Not exercised against a real MiniMax "
        "server.",
        "~",
        r"/body/max_tokens",
        providers=("minimax",),
        scenarios=("defaults",),
        when=lambda diff: (diff.old, diff.new) == (8192, 16384),
    ),
    AllowedDiff(
        "anthropic-extra-body-nested",
        "`extra_body` was nested under an `extra_body` key, which the Messages API rejects; entries are merged flat.",
        "-",
        r"/body/extra_body",
        providers=ANTHROPIC,
    ),
    AllowedDiff(
        "anthropic-extra-body-merged",
        "The flat counterpart of `anthropic-extra-body-nested`.",
        "+",
        r"/body/foo",
        providers=ANTHROPIC,
    ),
    AllowedDiff(
        "anthropic-thinking-sampling",
        "An explicit temperature was sent next to extended thinking, which the API rejects.",
        "-",
        r"/body/temperature",
        providers=ANTHROPIC,
        scenarios=("reasoning_high", "reasoning_tools", "reasoning_xhigh", "reasoning_medium", "reasoning_minimal"),
    ),
    AllowedDiff(
        "anthropic-xhigh-unsupported-model",
        "Claude Sonnet 4.6 has no `xhigh` effort: the baseline library refused the call before sending anything; the "
        "wire sends the highest level the model has (`max`).",
        "count",
        r"",
        providers=("anthropic_sonnet46",),
        scenarios=("reasoning_xhigh",),
    ),
    AllowedDiff(
        "anthropic-native-search-added",
        "The bundled catalog is newer than the baseline library's price map and marks Claude Sonnet 4.6 / Opus 4.7 as "
        "offering the native web search tool; the model factory enables it for every model the catalog flags "
        "(`core/llm.py`), as it already did for GPT-5, Gemini and Grok.",
        "+",
        r"/body/tools",
        providers=NATIVE_SEARCH_CLAUDE,
        when=contains("new", "web_search_20250305"),
    ),
    AllowedDiff(
        "anthropic-native-search-appended",
        "The native search tool next to the caller's tools, or in place of the placeholder tool a tool-call history "
        "needs when the request declares none (see `anthropic-native-search-added`).",
        "~",
        r"/body/tools(\[\d+\]/(name|type))?",
        providers=NATIVE_SEARCH_CLAUDE,
        when=contains("new", "web_search"),
    ),
    AllowedDiff(
        "anthropic-native-search-replaces-placeholder",
        "The placeholder tool's fields, absent from the native search tool that makes the declaration.",
        "-",
        r"/body/tools\[\d+\]/(description|input_schema)",
        providers=NATIVE_SEARCH_CLAUDE,
        scenarios=("tool_history_unbound",),
    ),
    AllowedDiff(
        "anthropic-empty-turn-placeholder",
        "A tool-only assistant turn carried an injected placeholder text block; the turn is valid without it.",
        "~",
        r"/body/messages\[\d+\]/content",
        providers=(*ANTHROPIC, "openai_like"),
        when=contains("old", "Empty message content sanitised"),
    ),
    AllowedDiff(
        "anthropic-blank-turn-dropped",
        "A blank assistant turn between two user messages carried an injected placeholder sentence; the turn is "
        "dropped and the two user messages merge (the API takes no blank text, and the sentence read as content).",
        "~",
        r"/body/messages",
        providers=ANTHROPIC,
        scenarios=("history_blank_assistant",),
        when=contains("old", "Empty message content sanitised"),
    ),
    AllowedDiff(
        "anthropic-blank-request-placeholder",
        "A request holding nothing but blank text gets the one-character placeholder the wire already uses when the "
        "history does not open with a user turn, instead of an injected instruction-like sentence.",
        "~",
        r"/body/messages\[\d+\]/content\[\d+\]/text",
        providers=ANTHROPIC,
        scenarios=("history_blank_user",),
        when=contains("old", "Empty message content sanitised"),
    ),
    AllowedDiff(
        "openai-only-field-in-anthropic-body",
        "`parallel_tool_calls` (an OpenAI field) leaked into an Anthropic request body.",
        "-",
        r"/body/parallel_tool_calls",
        providers=("openai_like",),
        scenarios=("anthropic_wire_tools",),
    ),
    AllowedDiff(
        "anthropic-wire-stream-options",
        "`stream_options` (an OpenAI field) leaked into an Anthropic streaming request body.",
        "-",
        r"/body/stream_options",
        providers=("openai_like",),
        scenarios=("anthropic_wire_stream",),
    ),
    AllowedDiff(
        "responses-empty-assistant-turn-omitted",
        "A tool-only assistant turn emitted a bogus empty `output_text` assistant message before `function_call`; "
        "omitting it aligns the Responses wire with strict providers and preserves reasoning-to-call pairing.",
        "~",
        r"/body/input",
        providers=("openai", "openai_like", "openrouter"),
        scenarios=("responses_tools",),
        when=_only_empty_assistant_turn_omitted,
    ),
    AllowedDiff(
        "ollama-unprobed-num-ctx-not-fabricated",
        "The model factory no longer injects a hardcoded `options.num_ctx: 64000` into native Ollama requests when no "
        "context window was explicitly configured or probed (forcing 64k on smaller-context or limited-VRAM local "
        "models caused OOMs and misreported window sizes).",
        "-",
        r"/body/options(/num_ctx)?",
        providers=("ollama",),
        when=lambda diff: diff.old == 64000 or diff.old == {"num_ctx": 64000},
    ),
)
