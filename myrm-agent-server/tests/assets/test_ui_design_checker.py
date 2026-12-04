"""The ui-design skill's rule engine: what each rule reports on realistic sources, and what it leaves alone.

[INPUT]
- tests/support/ui_design_skill_script.py: the ``design_rules`` module of the skill's scripts

[OUTPUT]
- Guard tests of the five rules (two floor, three finish), line numbers, comment handling, variable resolution and the
  project-level reading of several files

[POS]
Pins the checker's behaviour on both sides: a rule that stops firing lets the failure it names through, a rule that fires on
a sound page teaches the agent to ignore the checker.
"""

from __future__ import annotations

import pytest

from tests.support.ui_design_skill_script import load_design_rules

rules = load_design_rules()


def _ids(html: str) -> list[str]:
    return [finding.rule.id for finding in rules.check_sources([rules.Source("index.html", html)])]


def _line(html: str, rule_id: str) -> int:
    findings = rules.check_sources([rules.Source("index.html", html)])
    return int(next(finding.line for finding in findings if finding.rule.id == rule_id))


_FOCUS_AND_MOTION_SAFE = (
    "<style>a:focus-visible{outline:2px solid #c2410c}"
    "@media (prefers-reduced-motion: no-preference){.x{animation:rise 1s}}</style>"
)


@pytest.mark.parametrize(
    "source",
    [
        ".hero{background:linear-gradient(135deg,#6366f1,#8b5cf6)}",
        ".hero{background:linear-gradient(to right, rgb(99 102 241), hsl(270 80% 60%))}",
        ".hero{background:radial-gradient(circle,blueviolet,royalblue)}",
        ":root{--a:#6366f1;--b:#8b5cf6}.hero{background:linear-gradient(90deg,var(--a),var(--b))}",
        '<div class="bg-gradient-to-r from-purple-500 to-blue-500"></div>',
        '<div className="bg-gradient-to-br from-indigo-600 via-violet-600 to-fuchsia-500" />',
        '<div class="from-[#6366f1] to-[#8b5cf6] bg-gradient-to-r"></div>',
    ],
)
def test_ai_gradient_is_reported_for_a_purple_blue_gradient(source: str) -> None:
    assert "ai-gradient" in _ids(source)


@pytest.mark.parametrize(
    "source",
    [
        ".hero{background:linear-gradient(135deg,#f97316,#facc15)}",
        ".hero{background:linear-gradient(#0f172a,#1e293b)}",
        ".hero{background:linear-gradient(135deg,#6366f1,#f97316)}",
        ".hero{background:linear-gradient(#6366f1,transparent)}",
        '<div class="bg-gradient-to-r from-emerald-500 to-amber-400"></div>',
        '<div class="bg-gradient-to-r from-purple-500 to-orange-400"></div>',
        "<style>/* .hero{background:linear-gradient(#6366f1,#8b5cf6)} */</style>",
        '<!-- <div class="from-purple-500 to-blue-500"> -->',
    ],
)
def test_ai_gradient_leaves_other_palettes_neutral_darks_and_comments_alone(source: str) -> None:
    assert "ai-gradient" not in _ids(source)


def test_a_finding_carries_the_line_of_its_source() -> None:
    html = "<html>\n<style>\n/* a\nmulti-line comment */\n.hero{\n  background:linear-gradient(#6366f1,#8b5cf6)}\n</style>"
    assert _line(html, "ai-gradient") == 6


@pytest.mark.parametrize(
    "source",
    [
        "body{font-family:Inter,sans-serif}",
        "body{font-family:'Helvetica Neue',Arial,sans-serif}",
        "body{font-family:system-ui,-apple-system,sans-serif}",
        ":root{--font-body:Inter,sans-serif}body{font-family:var(--font-body)}",
        '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&display=swap" rel="stylesheet">',
        '<script src="https://cdn.tailwindcss.com"></script><body class="p-4">',
        '<p class="font-sans">text</p>',
        "body{font-family:Inter,sans-serif}code{font-family:monospace}",
    ],
)
def test_default_font_is_reported_when_only_stock_typefaces_are_named(source: str) -> None:
    assert "default-font" in _ids(source)


@pytest.mark.parametrize(
    "source",
    [
        "body{font-family:'Plus Jakarta Sans',sans-serif}",
        "h1{font-family:'Playfair Display',serif}body{font-family:Inter,sans-serif}",
        '<link href="https://fonts.googleapis.com/css2?family=Fraunces:wght@600&family=Inter" rel="stylesheet">',
        '<script src="https://cdn.tailwindcss.com"></script><script>tailwind.config={theme:{extend:{fontFamily:{display:["Syne","sans-serif"]}}}}</script>',
        "<p class=\"font-['DM_Sans']\">text</p>",
        "code{font-family:monospace}",
        "<style>/* body{font-family:Inter} */</style>",
        ".card{padding:1rem}",
    ],
)
def test_default_font_leaves_a_distinctive_typeface_and_pages_without_fonts_alone(source: str) -> None:
    assert "default-font" not in _ids(source)


def test_stock_motion_needs_the_transition_on_several_elements() -> None:
    three = '<a class="transition-all">a</a><b class="transition-all">b</b><i class="hover:x transition-all">c</i>'
    two = '<a class="transition-all">a</a><b class="transition-all">b</b>'
    assert "stock-motion" in _ids(three)
    assert "stock-motion" not in _ids(two)
    assert "stock-motion" in _ids(".a,.b,.c{transition:all .3s}.d{transition: all 200ms ease}.e{transition-property:all}")
    assert "stock-motion" not in _ids('<a class="transition-colors">a</a>' * 5)


@pytest.mark.parametrize(
    "source",
    [
        "<button>Go</button><style>button{outline:none}</style>",
        '<a href="/x">Go</a><style>a{outline:0}</style>',
        '<button class="outline-none">Go</button>',
        '<button class="focus:outline-none px-4">Go</button>',
        '<div role="button" class="outline-hidden">Go</div>',
    ],
)
def test_focus_visible_is_reported_when_the_outline_goes_without_a_replacement(source: str) -> None:
    assert "focus-visible" in _ids(source)


@pytest.mark.parametrize(
    "source",
    [
        "<button>Go</button><style>button{outline:none}button:focus-visible{outline:2px solid #c2410c}</style>",
        '<button class="focus:outline-none focus:ring-2 ring-orange-500">Go</button>',
        '<button class="outline-none focus-visible:ring-2">Go</button>',
        "<input><style>input{outline:none}input:focus{border-color:#c2410c}</style>",
        "<input><style>input{outline:none}input:focus{box-shadow:0 0 0 3px #fdba74}</style>",
        "<button>Go</button><style>button{color:#111}</style>",
        "<p>No controls</p><style>p{outline:none}</style>",
        "<button>Go</button><style>/* button{outline:none} */</style>",
    ],
)
def test_focus_visible_leaves_a_replaced_outline_the_browser_default_and_pages_without_controls_alone(source: str) -> None:
    assert "focus-visible" not in _ids(source)


@pytest.mark.parametrize(
    "source",
    [
        "<style>@keyframes rise{from{opacity:0}to{opacity:1}}.x{animation:rise 1s}</style>",
        '<div class="animate-pulse">…</div>',
        '<div class="hover:animate-bounce">…</div>',
        '<div className="animate-in fade-in" />',
        ".card:hover{transition:transform .3s}",
        "<motion.div animate={{ y: 0 }} />",
        "html{scroll-behavior:smooth}",
    ],
)
def test_reduced_motion_is_reported_for_motion_without_a_fallback(source: str) -> None:
    assert "reduced-motion" in _ids(source)


@pytest.mark.parametrize(
    "source",
    [
        "<style>@keyframes rise{from{opacity:0}}.x{animation:rise 1s}@media (prefers-reduced-motion:reduce){.x{animation:none}}</style>",
        '<div class="animate-pulse motion-reduce:animate-none">…</div>',
        '<div class="motion-safe:animate-bounce">…</div>',
        "const reduce = useReducedMotion(); <motion.div animate={{ y: 0 }} />",
        ".card{transition:opacity .2s, color .2s}",
        "<style>/* @keyframes rise{} */</style>",
        "<p>still</p>",
    ],
)
def test_reduced_motion_leaves_pages_with_a_fallback_or_no_motion_alone(source: str) -> None:
    assert "reduced-motion" not in _ids(source)


def test_a_sound_page_has_no_findings() -> None:
    html = (
        '<link href="https://fonts.googleapis.com/css2?family=Fraunces&family=DM+Sans" rel="stylesheet">'
        "<style>body{font-family:'DM Sans',sans-serif}.hero{background:linear-gradient(#7c2d12,#c2410c)}"
        "button{transition:background-color .2s}</style><button>Go</button>" + _FOCUS_AND_MOTION_SAFE
    )
    assert _ids(html) == []


def test_floor_findings_come_before_finish_findings() -> None:
    html = "<style>body{font-family:Inter,sans-serif}.x{animation:a 1s}</style><button>Go</button>"
    tiers = [finding.rule.tier for finding in rules.check_sources([rules.Source("index.html", html)])]
    assert tiers == sorted(tiers, key=lambda tier: tier != rules.TIER_FLOOR)
    assert tiers[0] == rules.TIER_FLOOR


def test_files_are_read_as_one_project() -> None:
    page = rules.Source(
        "index.html", '<script src="https://cdn.tailwindcss.com"></script><button style="outline:none">Go</button>'
    )
    stylesheet = rules.Source("app.css", "body{font-family:'Fraunces',serif}button:focus-visible{outline:2px solid #c2410c}")
    alone = [finding.rule.id for finding in rules.check_sources([page])]
    assert {"default-font", "focus-visible"} <= set(alone)
    assert rules.check_sources([page, stylesheet]) == []
    assert rules.has_explicit_focus_style([page, stylesheet])
    assert not rules.has_explicit_focus_style([page])


def test_font_families_name_the_first_family_of_every_stack_and_skip_generic_keywords() -> None:
    html = (
        '<link href="https://fonts.googleapis.com/css2?family=Open+Sans:wght@400&family=Space+Grotesk" rel="stylesheet">'
        "<style>body{font-family:'Open Sans',Arial,sans-serif}code{font-family:monospace}</style>"
    )
    assert rules.font_families([rules.Source("index.html", html)]) == {"open sans", "space grotesk"}
