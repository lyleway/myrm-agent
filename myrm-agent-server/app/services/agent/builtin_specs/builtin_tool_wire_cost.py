"""Measured Turn-1 token cost of the GUI-togglable built-in tools.

[INPUT]
- myrm_agent_harness.utils.locale::is_chinese (POS: Chinese-family test that tool descriptions branch on)

[OUTPUT]
- BUILTIN_TOOL_TOKENS: toggle ID → description language → tokens of the tool definitions the toggle mounts
- ToggleToolCost: one switched-on toggle with its token cost
- toggle_tool_costs(): the costs of the toggles an agent has on, largest first, for a session language

[POS]
Zero-I/O source of the numbers the agent editor shows for built-in tools. A figure is
``estimate_tools_schema_tokens`` (name, description and parameter schema, the estimate context budgeting and the
PTC router use) over the tools the toggle mounts for the chat agent, built by ``tests/support/builtin_tool_probes.py``
and pinned by ``tests/services/agent/test_builtin_tool_wire_cost.py``. Costs assume the toggle's tools are mounted:
a toggle whose service is not configured (a search key, a media credential) mounts nothing. The agent baseline
(file and shell tools, web fetch) is the same for every agent and is no toggle, so it has no entry. Descriptions
come in two languages; the costs follow the session's.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from myrm_agent_harness.utils.locale import is_chinese

BUILTIN_TOOL_TOKENS: Final[Mapping[str, Mapping[str, int]]] = {
    "web_search": {"en": 1361, "zh": 1503},
    "memory": {"en": 1822, "zh": 1922},
    "wiki": {"en": 890, "zh": 978},
    "browser": {"en": 3880, "zh": 3880},
    "computer_use": {"en": 1452, "zh": 1452},
    "image_generation": {"en": 766, "zh": 766},
    "video_generation": {"en": 796, "zh": 796},
    "tts": {"en": 249, "zh": 249},
    "kanban": {"en": 2361, "zh": 2361},
    "cron": {"en": 2030, "zh": 2260},
    "planning": {"en": 530, "zh": 530},
    "structured_clarify": {"en": 806, "zh": 964},
    "external_cli": {"en": 421, "zh": 421},
    "skill_market": {"en": 455, "zh": 464},
    "skill_manage": {"en": 559, "zh": 585},
}


@dataclass(frozen=True, slots=True)
class ToggleToolCost:
    toggle_id: str
    tokens: int


def toggle_tool_costs(enabled_toggle_ids: Iterable[str], locale: str | None) -> list[ToggleToolCost]:
    """The costs of the toggles that are on, largest first; an ID with no entry (an agent baseline ID) costs nothing."""
    language = "zh" if is_chinese(locale) else "en"
    costs = [
        ToggleToolCost(toggle_id, BUILTIN_TOOL_TOKENS[toggle_id][language])
        for toggle_id in dict.fromkeys(enabled_toggle_ids)
        if toggle_id in BUILTIN_TOOL_TOKENS
    ]
    return sorted(costs, key=lambda cost: (-cost.tokens, cost.toggle_id))
