"""Real-model check of the shipped ui-design skill: the pages a model writes with it follow the brief and two accessibility floors.

Nothing on the critical path is faked: a real model, built the way the product builds one (``TransportChatModel``), gets the
prompt of the UI design expert template and the skill as the product shows it, and writes one page per brief. No model judges
a page: every requirement is a regular-expression fact about its source, scored by the skill's own rule engine
(``tests/support/ui_design_eval.py``), so a failure names the page and the rule.

What the shipped text has to achieve:

  - a brief that fixes the typeface and the colours gets exactly those (``brand``), however bold the template's own pitch is;
  - the page styles keyboard focus itself (``focus``);
  - nothing moves without a reduced-motion fallback (``motion``).

Where the floors come from: with openai/hy4-flash at temperature 0.7 on 12 briefs x 3 pages, the shipped text reached the
numbers in the first column, and the same template and skill without the precedence clause and the two floors reached the
second:

    requirement   shipped   without
    brand         18/18     10/18
    focus         36/36     24/36
    motion        36/36     13/36

The floors below sit under the first column, and ``motion`` far above the second. At one page per brief ``brand`` and
``focus`` cannot tell the two texts apart; they catch a collapse. Which of two texts is better comes from the full
comparison on the same briefs (``tests/support/ui_design_eval.py``), not from this test. ``finish`` (no purple/blue
gradient, default font or stock motion on an open brief) is not held: the shipped text reached 11/18 where the other
reached 9/18, a difference these sample sizes cannot tell from noise.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import pytest
import yaml
from myrm_agent_harness.toolkits.llms import TransportChatModel

from tests.api.agent.utils import get_base_model_config
from tests.support import ui_design_eval as kit
from tests.support.ui_design_skill_script import AGENT_TEMPLATE, SKILL_DOCUMENT

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BASIC_API_KEY"), reason="Live E2E requires BASIC_API_KEY"),
]

# A page is long and the model may reason before it writes; a smaller cap cuts the page off before ``</html>``.
_OUTPUT_TOKEN_BUDGET = kit.MAX_TOKENS
_CONCURRENCY = 6
# Share of the asked pages that must meet each requirement: 11 of the 12 pages are whole documents, 4 of the 6 brand pages
# follow the brand, 9 of the 12 pages style focus and 9 of the 12 respect reduced motion. A page that is cut off in all
# three attempts fails every requirement it is asked.
_FLOORS = {"complete": 0.9, "brand": 0.66, "focus": 0.75, "motion": 0.75}


@pytest.fixture
def llm() -> TransportChatModel:
    config = get_base_model_config()
    return TransportChatModel(
        model=str(config["model"]),
        api_key=str(config.get("api_key") or ""),
        api_base=str(config.get("base_url") or "").strip() or None,
        temperature=0.7,
        max_tokens=_OUTPUT_TOKEN_BUDGET,
    )


def _describe(results: Sequence[kit.Result]) -> str:
    """One line per page, so a failed floor says which page missed which requirement."""
    return "\n".join(
        f"{result.brief.id}: complete={result.score.complete} rules={sorted(result.score.rules)} "
        f"focus={result.score.explicit_focus} brand_font={result.score.brand_font} brand_colors={result.score.brand_colors}"
        for result in results
    )


@pytest.mark.timeout(1800)
async def test_a_real_model_with_the_shipped_skill_follows_the_brand_and_the_two_accessibility_floors(
    llm: TransportChatModel,
) -> None:
    template = yaml.safe_load(AGENT_TEMPLATE.read_text(encoding="utf-8"))
    briefs = (*kit.OPEN_BRIEFS, *kit.BRAND_BRIEFS)

    results = await kit.evaluate(
        llm, template["system_prompt"], SKILL_DOCUMENT.read_text(encoding="utf-8"), briefs, samples=1, concurrency=_CONCURRENCY
    )

    summary = kit.summarize(results)
    # The floors mean something only while the scoring asks every brief.
    assert summary["complete"][1] == len(briefs)
    assert summary["brand"][1] == len(kit.BRAND_BRIEFS)
    shortfalls = [
        f"{requirement}: {passed}/{asked}, the floor is {_FLOORS[requirement]:.0%}"
        for requirement, (passed, asked) in summary.items()
        if requirement in _FLOORS and passed / asked < _FLOORS[requirement]
    ]
    assert not shortfalls, "\n".join([*shortfalls, _describe(results)])
