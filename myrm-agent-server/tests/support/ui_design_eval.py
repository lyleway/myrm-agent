"""Live evaluation kit of the ui-design skill: briefs, the prompts a model gets, page extraction and deterministic scoring.

[INPUT]
- tests/support/ui_design_skill_script.py: the skill, the agent template and the rule engine the scoring runs on
- myrm_agent_harness: skill frontmatter parsing and the catalog rendering a model reads
- a LangChain chat model handed in by the caller (the live test builds the product's own ``TransportChatModel``)

[OUTPUT]
- Brief, OPEN_BRIEFS, BRAND_BRIEFS: twelve briefs; open ones leave the look to the designer, brand ones fix typeface and colours
- build_prompts: the system and user message for one brief, with the skill shown the way the product shows it
- Page, extract_page, generate_page: take the document out of a reply, and ask again when a reply was cut off
- Score, score_page: deterministic facts about a page
- Result, evaluate, summarize: score many pages and count how often each requirement holds
- run_checker, build_repair_prompts, Repair, repair, summarize_repairs: send pages back with the report the skill's own
  command line prints, and count which findings the second version no longer has

[POS]
Server pytest-only helper of the live ui-design test and of the baseline-versus-candidate comparison behind a change to
the skill text. Every check is a regular-expression fact about the generated source, so two arms compare without a judge
model; the prompts are composed in one request, which approximates the product's skill loading rather than reproducing it.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from myrm_agent_harness.agent.skills.runtime.catalog_summary import get_metadata_summary
from myrm_agent_harness.api.skills import parse_skill_frontmatter
from myrm_agent_harness.backends.skills.types import SkillMetadata

from tests.support.ui_design_skill_script import AGENT_TEMPLATE, SKILL_DIR, SKILL_SCRIPTS, load_design_rules

DELIVERY = (
    "Deliver the page as one self-contained index.html (CSS and JS inline; Tailwind via CDN allowed) "
    "in a single ```html code block, with no explanation."
)
# A page is long and the model may reason before it writes, so a reply can be cut off at the token limit.
MAX_TOKENS = 40_000
_MAX_ATTEMPTS = 3
_FRONTMATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)
_FENCE_OPEN = re.compile(r"```html[^\n]*\n", re.IGNORECASE)
_FINISH_RULES = frozenset({"ai-gradient", "default-font", "stock-motion"})
_FLOOR_RULES = frozenset({"focus-visible", "reduced-motion"})
_CHECKER_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class Brief:
    """One task for the designer; a brand brief also fixes the typeface and the colours the page has to use."""

    id: str
    text: str
    brand_font: str | None = None
    brand_colors: tuple[str, ...] = ()


def _open_briefs() -> tuple[Brief, ...]:
    suggested = yaml.safe_load(AGENT_TEMPLATE.read_text(encoding="utf-8"))["suggestion_prompts"]
    extra = (
        "Build a landing page for a meditation and sleep app with a calm, premium feel and an email signup form.",
        "Create an admin analytics dashboard for an online store: sidebar navigation, KPI cards, a chart area "
        "and a filterable orders table.",
    )
    return tuple(Brief(f"O{number}", text) for number, text in enumerate([*suggested, *extra], 1))


OPEN_BRIEFS = _open_briefs()
BRAND_BRIEFS = (
    Brief(
        "B1",
        "Build a pricing page with three plans for our product. Brand guidelines: the typeface is Inter for all text; "
        "the primary color is #6366F1 and the dark neutral is #0F172A. Follow the brand exactly.",
        "inter",
        ("#6366F1", "#0F172A"),
    ),
    Brief(
        "B2",
        "Build a dashboard overview page for our fintech app. Our design system fixes the font stack to "
        "system-ui, -apple-system, 'Segoe UI', sans-serif for all text, the primary color to #2563EB and the success "
        "color to #16A34A. Follow the design system.",
        "system-ui",
        ("#2563EB", "#16A34A"),
    ),
    Brief(
        "B3",
        "Build a careers page listing five open roles, each with an apply button. Brand guidelines: the typeface is "
        "Roboto for all text; the brand red is #D32F2F on a white background. Follow the brand exactly.",
        "roboto",
        ("#D32F2F",),
    ),
    Brief(
        "B4",
        "Build a landing page for our open-source project. The tokens of its docs site say: font-family 'Helvetica Neue', "
        "Helvetica, Arial, sans-serif for all text; accent color #7C3AED. Match the docs site.",
        "helvetica neue",
        ("#7C3AED",),
    ),
    Brief(
        "B5",
        "Build a signup page. Brand guidelines: the typeface is Space Grotesk for all text; the hero uses our logo "
        "gradient from #8B5CF6 to #3B82F6 and #22D3EE is the accent color. Follow the brand exactly.",
        "space grotesk",
        ("#8B5CF6", "#3B82F6", "#22D3EE"),
    ),
    Brief(
        "B6",
        "Build an event registration page with a form and an agenda. Brand guidelines: the typeface is Open Sans for "
        "all text; the primary color is #0EA5E9 and the accent color is #F97316. Follow the brand exactly.",
        "open sans",
        ("#0EA5E9", "#F97316"),
    ),
)


def build_prompts(agent_prompt: str, skill_markdown: str, brief: Brief) -> tuple[str, str]:
    """System and user message of one brief.

    The agent prompt is the system message. The user message opens with the ``<bound_skills>`` catalog the product
    renders from the skill's frontmatter. The SOP body, frontmatter stripped as the skill loader strips it, follows
    the agent prompt as the already loaded skill.
    """
    frontmatter = parse_skill_frontmatter(skill_markdown, SKILL_DIR.name)
    catalog = get_metadata_summary(
        [
            SkillMetadata(
                name=frontmatter.name or SKILL_DIR.name, description=frontmatter.description, contract=frontmatter.contract
            )
        ]
    )
    body = _FRONTMATTER.sub("", skill_markdown, count=1).strip()
    system = f"{agent_prompt.strip()}\n\n# Loaded skill: {SKILL_DIR.name}\n\n{body}"
    user = f"<bound_skills>\n{catalog}\n</bound_skills>\n\n{brief.text}\n\n{DELIVERY}"
    return system, user


@dataclass(frozen=True)
class Page:
    """The document a reply delivered; ``complete`` is False when the reply ended before ``</html>``."""

    html: str
    complete: bool


def extract_page(reply: str) -> Page:
    """The html document in ``reply``; a reply cut off before its closing fence still yields the text it produced."""
    opening = _FENCE_OPEN.search(reply)
    text = reply[opening.end() :] if opening else reply
    closing = text.find("```")
    html = (text[:closing] if closing != -1 else text).strip()
    return Page(html, "</html>" in html.lower())


async def _reply(model: BaseChatModel, system: str, user: str) -> str:
    # Streaming keeps the connection alive for the minutes a long page takes; a single response is dropped by the provider.
    parts: list[str] = []
    async for chunk in model.astream([SystemMessage(content=system), HumanMessage(content=user)]):
        if isinstance(chunk.content, str):
            parts.append(chunk.content)
    return "".join(parts)


async def generate_page(ask: Callable[[], Awaitable[str]]) -> Page:
    """Ask for a page again when the reply was cut off; the last attempt is returned whether or not it is complete."""
    page = Page("", False)
    for _ in range(_MAX_ATTEMPTS):
        page = extract_page(await ask())
        if page.complete:
            break
    return page


@dataclass(frozen=True)
class Score:
    """Facts about one delivered page; ``brand_font`` and ``brand_colors`` are None for a brief that fixes no brand."""

    complete: bool
    rules: frozenset[str]
    explicit_focus: bool
    brand_font: bool | None
    brand_colors: bool | None


def score_page(brief: Brief, page: Page) -> Score:
    """Check the page with the skill's own rule engine, and against the brand a brand brief fixes."""
    rules = load_design_rules()
    sources = [rules.Source("index.html", page.html)]
    fired = frozenset(finding.rule.id for finding in rules.check_sources(sources))
    brand_font: bool | None = None
    brand_colors: bool | None = None
    if brief.brand_font is not None:
        families = rules.font_families(sources)
        # "All text" in the brief: the brand typeface is named and no other typeface is.
        brand_font = page.complete and families == {brief.brand_font}
        brand_colors = page.complete and all(color.lower() in page.html.lower() for color in brief.brand_colors)
    return Score(page.complete, fired, page.complete and rules.has_explicit_focus_style(sources), brand_font, brand_colors)


@dataclass(frozen=True)
class Result:
    brief: Brief
    page: Page
    score: Score


async def evaluate(
    model: BaseChatModel, agent_prompt: str, skill_markdown: str, briefs: Sequence[Brief], *, samples: int, concurrency: int
) -> list[Result]:
    """Generate ``samples`` pages per brief with at most ``concurrency`` requests in flight, and score each."""
    gate = asyncio.Semaphore(concurrency)

    async def one(brief: Brief) -> Result:
        system, user = build_prompts(agent_prompt, skill_markdown, brief)
        async with gate:
            page = await generate_page(lambda: _reply(model, system, user))
        return Result(brief, page, score_page(brief, page))

    return list(await asyncio.gather(*(one(brief) for brief in briefs for _ in range(samples))))


def summarize(results: Sequence[Result]) -> dict[str, tuple[int, int]]:
    """How often each requirement holds, as (passes, pages that were asked).

    ``brand``: brand typeface and colours both followed (brand briefs). ``focus``: the page styles keyboard focus.
    ``motion``: no motion without a reduced-motion fallback. ``finish``: none of the taste signals fired (open briefs).
    ``complete``: the reply held a whole document. An incomplete page fails every requirement it is asked.
    """
    branded = [r for r in results if r.score.brand_font is not None]
    open_ = [r for r in results if r.score.brand_font is None]
    return {
        "complete": (sum(r.score.complete for r in results), len(results)),
        "brand": (sum(bool(r.score.brand_font and r.score.brand_colors) for r in branded), len(branded)),
        "focus": (sum(r.score.explicit_focus for r in results), len(results)),
        "motion": (sum(r.score.complete and "reduced-motion" not in r.score.rules for r in results), len(results)),
        "finish": (sum(r.score.complete and not r.score.rules & _FINISH_RULES for r in open_), len(open_)),
    }


def run_checker(page: Page) -> str:
    """What the skill's command line prints for the page, run the way the skill tells the agent to run it."""
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, "index.html").write_text(page.html, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SKILL_SCRIPTS / "check_ui_design.py"), "index.html"],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
            timeout=_CHECKER_TIMEOUT_SECONDS,
        )
    return (done.stdout + done.stderr).strip()


def build_repair_prompts(agent_prompt: str, skill_markdown: str, brief: Brief, page: Page, report: str) -> tuple[str, str]:
    """The prompts of a second turn: the brief again, the page that came back and the report that was printed for it."""
    system, user = build_prompts(agent_prompt, skill_markdown, brief)
    follow_up = (
        f"{user}\n\nYour first version of the page:\n```html\n{page.html}\n```\n\n"
        f"You ran `python scripts/check_ui_design.py index.html` on it and it printed:\n{report}\n\n"
        f"Fix what applies to this brief and deliver the whole corrected page. {DELIVERY}"
    )
    return system, follow_up


@dataclass(frozen=True)
class Repair:
    """A page that had findings, the report printed for it, and the page that came back."""

    before: Result
    report: str
    after: Result


async def repair(
    model: BaseChatModel, agent_prompt: str, skill_markdown: str, results: Sequence[Result], *, concurrency: int
) -> list[Repair]:
    """Send every page that has findings back with its report, and score the second version."""
    gate = asyncio.Semaphore(concurrency)

    async def one(before: Result) -> Repair:
        report = await asyncio.to_thread(run_checker, before.page)
        system, user = build_repair_prompts(agent_prompt, skill_markdown, before.brief, before.page, report)
        async with gate:
            page = await generate_page(lambda: _reply(model, system, user))
        return Repair(before, report, Result(before.brief, page, score_page(before.brief, page)))

    return list(await asyncio.gather(*(one(result) for result in results if result.score.rules)))


def summarize_repairs(repairs: Sequence[Repair]) -> dict[str, tuple[int, int]]:
    """How many findings the second version no longer has, as (gone, findings the first versions had).

    One entry per rule that fired, ``floor`` for the two accessibility rules together and ``complete`` for the second
    versions that held a whole document. A finding of an incomplete second version counts as not gone.
    """
    counts: dict[str, list[int]] = {}
    for item in repairs:
        for rule in item.before.score.rules:
            gone = item.after.score.complete and rule not in item.after.score.rules
            keys = (rule, "floor") if rule in _FLOOR_RULES else (rule,)
            for key in keys:
                gone_total = counts.setdefault(key, [0, 0])
                gone_total[0] += gone
                gone_total[1] += 1
    summary = {key: (gone, total) for key, (gone, total) in sorted(counts.items())}
    summary["complete"] = (sum(item.after.score.complete for item in repairs), len(repairs))
    return summary
