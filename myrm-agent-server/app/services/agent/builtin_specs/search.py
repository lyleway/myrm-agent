"""Built-in agent specs — search agent.

[INPUT]
app.services.agent.builtin_specs.types::_BuiltInAgentSpec, _TOOL_* (POS: 类型与工具集常量)

[OUTPUT]
_SEARCH_BUILTIN_AGENTS: Tuple segment for _BUILTIN_AGENTS aggregation.

[POS]
builtin_specs 子包：1 个搜索预置智能体规格；它不带自己的轮次预算，一次运行沿用全产品默认的轮数预算与循环检测
"""

from app.services.agent.builtin_specs.types import (
    _BuiltInAgentSpec,
)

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
