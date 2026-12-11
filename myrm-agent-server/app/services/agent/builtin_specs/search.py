"""Built-in agent specs — search agent.

[INPUT]
app.services.agent.builtin_specs.types::_BuiltInAgentSpec, _TOOL_* (POS: 类型与工具集常量)

[OUTPUT]
_SEARCH_BUILTIN_AGENTS: Tuple segment for _BUILTIN_AGENTS aggregation.
FAST_SEARCH_MAX_TOOL_CALLS, FAST_SEARCH_MAX_ITERATIONS: the turn budget of a fast-search run.

[POS]
builtin_specs 子包：1 个搜索预置智能体规格与快速搜索的轮次预算（预置行与快速模式入口共用同一份数字）
"""

from app.services.agent.builtin_specs.types import (
    _BuiltInAgentSpec,
)

# A fast-search turn is a one-shot answer run: the entry surface writes this budget to every fast turn's profile, and
# the preset row stores the same numbers, so both read them from here.
FAST_SEARCH_MAX_TOOL_CALLS = 8
FAST_SEARCH_MAX_ITERATIONS = 30

_SEARCH_BUILTIN_AGENTS: tuple[_BuiltInAgentSpec, ...] = (
    # ─── Search 1 ─────────────────────────────────────────────────────────
    _BuiltInAgentSpec(
        id="builtin-fast-search",
        name="Quick Search",
        description="Fast web search — concise, real-time answers with source citations. Ideal for quick facts and news.",
        icon_id="search",
        system_prompt="",
        enabled_builtin_tools=("web_search",),
        prompt_mode="search",
        engine_params={"max_tool_calls": FAST_SEARCH_MAX_TOOL_CALLS},
        max_iterations=FAST_SEARCH_MAX_ITERATIONS,
        suggestion_prompts=(
            "What happened in the world today?",
            "What's the current weather in Tokyo?",
            "Find the latest reviews for the new iPhone",
            "What are today's top trending topics on social media?",
            "Look up the exchange rate between USD and EUR",
            "What are the showtimes for movies near me this weekend?",
        ),
    ),
)
