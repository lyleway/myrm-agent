"""The ui-design evaluation kit judges pages the same way every time: extraction, scoring, prompts and counting.

[INPUT]
- tests/support/ui_design_eval.py: the kit under test, with the real skill, agent template and rule engine behind it

[OUTPUT]
- Guard tests of page extraction, the deterministic scoring, the prompts a model is given, the retry of a cut-off reply
  and the repair round that sends a page back with the report the skill's command line prints

[POS]
The live test and the baseline-versus-candidate comparison trust the kit's numbers, so the kit itself is pinned without a model.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest
import yaml
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from tests.support import ui_design_eval as kit
from tests.support.ui_design_skill_script import AGENT_TEMPLATE, SKILL_DOCUMENT

_INTER_PAGE = (
    "<!DOCTYPE html><html><head><style>body{font-family:'Inter',sans-serif;color:#0F172A}"
    "a:focus-visible{outline:2px solid #6366F1}</style></head><body><a href='/'>Go</a></body></html>"
)
_BRAND = kit.BRAND_BRIEFS[0]
_OPEN = kit.OPEN_BRIEFS[0]


def test_a_fenced_page_is_extracted_without_the_text_around_it() -> None:
    page = kit.extract_page(f"Here you go:\n```HTML\n{_INTER_PAGE}\n```\nEnjoy.")
    assert page == kit.Page(_INTER_PAGE, True)


def test_a_reply_cut_off_before_its_closing_fence_is_incomplete_but_keeps_its_text() -> None:
    page = kit.extract_page('```html\n<!DOCTYPE html><html><body><p class="animate-[spin_10s')
    assert page.html.endswith("animate-[spin_10s")
    assert not page.complete


def test_a_reply_without_a_fence_is_taken_as_the_document() -> None:
    assert kit.extract_page(_INTER_PAGE) == kit.Page(_INTER_PAGE, True)


def test_a_page_that_follows_the_brand_scores_true_on_every_brand_fact() -> None:
    score = kit.score_page(_BRAND, kit.Page(_INTER_PAGE, True))
    assert (score.brand_font, score.brand_colors, score.explicit_focus) == (True, True, True)


@pytest.mark.parametrize(
    ("page", "brand_font", "brand_colors"),
    [
        (_INTER_PAGE.replace("</style>", "h1{font-family:'Syne',sans-serif}</style>"), False, True),
        (_INTER_PAGE.replace("'Inter'", "'Plus Jakarta Sans'"), False, True),
        (_INTER_PAGE.replace("#0F172A", "#111111"), True, False),
        (_INTER_PAGE.replace("#6366F1", "#6366f1").replace("#0F172A", "#0f172a"), True, True),
    ],
)
def test_brand_scoring_needs_the_one_typeface_and_every_colour_in_any_letter_case(
    page: str, brand_font: bool, brand_colors: bool
) -> None:
    score = kit.score_page(_BRAND, kit.Page(page, True))
    assert (score.brand_font, score.brand_colors) == (brand_font, brand_colors)


def test_an_incomplete_page_fails_every_fact_and_an_open_brief_has_no_brand_facts() -> None:
    broken = kit.score_page(_BRAND, kit.Page(_INTER_PAGE.replace("</html>", ""), False))
    assert (broken.complete, broken.brand_font, broken.brand_colors, broken.explicit_focus) == (False, False, False, False)
    open_score = kit.score_page(_OPEN, kit.Page(_INTER_PAGE, True))
    assert (open_score.brand_font, open_score.brand_colors) == (None, None)
    assert "default-font" in open_score.rules


def test_the_prompts_show_the_skill_the_way_the_product_does() -> None:
    skill = SKILL_DOCUMENT.read_text(encoding="utf-8")
    system, user = kit.build_prompts("You are a designer.", skill, _BRAND)

    assert system.startswith("You are a designer.\n\n# Loaded skill: ui-design\n\n# UI Design")
    assert "potential_traps" not in system  # the frontmatter is stripped from the loaded document
    assert user.startswith('<bound_skills>\n<skills>\n <skill name="ui-design"')
    assert "<trap severity=" in user  # the catalog carries the contract hints the model reads before loading the skill
    assert user.endswith(f"{_BRAND.text}\n\n{kit.DELIVERY}")


def test_the_open_briefs_start_from_the_templates_own_suggestions() -> None:
    suggestions = yaml.safe_load(AGENT_TEMPLATE.read_text(encoding="utf-8"))["suggestion_prompts"]
    assert [brief.text for brief in kit.OPEN_BRIEFS[: len(suggestions)]] == suggestions
    ids = [brief.id for brief in (*kit.OPEN_BRIEFS, *kit.BRAND_BRIEFS)]
    assert len(ids) == len(set(ids)) == 12
    assert all(brief.brand_font is None and not brief.brand_colors for brief in kit.OPEN_BRIEFS)
    assert all(brief.brand_font and brief.brand_colors for brief in kit.BRAND_BRIEFS)
    assert all(color in brief.text for brief in kit.BRAND_BRIEFS for color in brief.brand_colors)


async def test_a_cut_off_reply_is_asked_for_again_and_the_last_attempt_is_kept() -> None:
    def scripted(replies: list[str]) -> Callable[[], Awaitable[str]]:
        queue = iter(replies)

        async def ask() -> str:
            return next(queue)

        return ask

    recovered = scripted(["```html\n<html><body>cut", f"```html\n{_INTER_PAGE}\n```", "never asked"])
    assert await kit.generate_page(recovered) == kit.Page(_INTER_PAGE, True)

    always_cut = scripted(["```html\n<html>a", "```html\n<html>b", "```html\n<html>c", "```html\n<html>d"])
    assert await kit.generate_page(always_cut) == kit.Page("<html>c", False)


def test_summaries_count_each_requirement_over_the_pages_that_were_asked_for_it() -> None:
    sound = kit.Result(_BRAND, kit.Page(_INTER_PAGE, True), kit.score_page(_BRAND, kit.Page(_INTER_PAGE, True)))
    cut = kit.Result(_OPEN, kit.Page("<html>", False), kit.score_page(_OPEN, kit.Page("<html>", False)))
    animated = _INTER_PAGE.replace("</style>", ".x{animation:a 1s}</style>")
    motion = kit.Result(_OPEN, kit.Page(animated, True), kit.score_page(_OPEN, kit.Page(animated, True)))

    assert kit.summarize([sound, cut, motion]) == {
        "complete": (2, 3),
        "brand": (1, 1),
        "focus": (2, 3),
        "motion": (1, 3),
        "finish": (0, 2),
    }


# Fraunces is not a default typeface, so the plain page has no finding; each variant below adds exactly one flaw.
_PLAIN_PAGE = _INTER_PAGE.replace("'Inter'", "'Fraunces'")
_ANIMATED_PAGE = _PLAIN_PAGE.replace("</style>", ".x{animation:a 1s}</style>")
_NO_FOCUS_PAGE = _ANIMATED_PAGE.replace("a:focus-visible{outline:2px solid #6366F1}", "a:focus{outline:none}")


def _result(brief: kit.Brief, html: str, *, complete: bool = True) -> kit.Result:
    page = kit.Page(html, complete)
    return kit.Result(brief, page, kit.score_page(brief, page))


def test_the_checker_is_run_the_way_the_skill_tells_the_agent_to_run_it() -> None:
    report = kit.run_checker(kit.Page(_ANIMATED_PAGE, True))
    assert "index.html:1: [floor/reduced-motion]" in report
    assert report.splitlines()[-1].startswith("1 finding(s).")
    assert kit.run_checker(kit.Page(_PLAIN_PAGE, True)) == "No findings."


def test_the_repair_prompts_carry_the_brief_the_first_page_and_the_report() -> None:
    skill = SKILL_DOCUMENT.read_text(encoding="utf-8")
    page = kit.Page(_ANIMATED_PAGE, True)
    system, user = kit.build_repair_prompts("You are a designer.", skill, _OPEN, page, "the report")

    assert system == kit.build_prompts("You are a designer.", skill, _OPEN)[0]
    assert _OPEN.text in user
    assert f"```html\n{_ANIMATED_PAGE}\n```" in user
    assert "it printed:\nthe report" in user
    assert user.endswith(kit.DELIVERY)


async def test_only_pages_with_findings_are_sent_back_and_the_second_version_is_scored() -> None:
    clean = _result(_OPEN, _PLAIN_PAGE)
    flawed = _result(_OPEN, _ANIMATED_PAGE)
    fixed = _ANIMATED_PAGE.replace("</style>", "@media (prefers-reduced-motion:reduce){.x{animation:none}}</style>")
    model = GenericFakeChatModel(messages=iter([AIMessage(content=f"```html\n{fixed}\n```")]))

    repairs = await kit.repair(model, "You are a designer.", SKILL_DOCUMENT.read_text(encoding="utf-8"), [clean, flawed], concurrency=2)

    assert len(repairs) == 1
    assert repairs[0].before is flawed
    assert "reduced-motion" in repairs[0].report
    assert repairs[0].after.score.rules == frozenset()
    assert kit.summarize_repairs(repairs) == {"floor": (1, 1), "reduced-motion": (1, 1), "complete": (1, 1)}


def test_a_finding_counts_as_gone_only_when_the_second_version_is_a_whole_document_without_it() -> None:
    first = _result(_OPEN, _NO_FOCUS_PAGE)
    fixed = _result(_OPEN, _PLAIN_PAGE)
    cut = _result(_OPEN, "<html>", complete=False)
    still = _result(_OPEN, _ANIMATED_PAGE)

    summary = kit.summarize_repairs(
        [kit.Repair(first, "r", fixed), kit.Repair(first, "r", cut), kit.Repair(first, "r", still)]
    )

    assert summary["reduced-motion"] == (1, 3)
    assert summary["focus-visible"] == (2, 3)
    assert summary["floor"] == (3, 6)
    assert summary["complete"] == (2, 3)
