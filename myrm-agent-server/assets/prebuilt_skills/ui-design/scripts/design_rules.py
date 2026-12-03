"""Mechanical design rules: the checkable subset of the ui-design skill's 10-Tell diagnostic and quality floor.

[INPUT]
- Source text of HTML, CSS, JSX, TSX, Vue, Svelte or Astro files, passed in as ``Source`` objects

[OUTPUT]
- RULES: the rule table (id, tier, tell number, advice); the skill's 10-Tell table names the same ids
- check_sources: ``Finding`` list for a set of sources, treated as one project
- has_explicit_focus_style: whether the sources style keyboard focus themselves
- font_families: the font families the sources name, generic keywords left out

[POS]
Engine behind ``check_ui_design.py``. The checks are regular expressions over source text, so a finding is a prompt
to look, never a verdict: a font, colour or motion choice that the brief, brand or existing design system fixes is
correct as written. Floor rules are accessibility minimums; finish rules are taste signals tied to one numbered tell.
"""

from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

TIER_FLOOR = "floor"
TIER_FINISH = "finish"


@dataclass(frozen=True)
class Rule:
    """One mechanically checkable rule; ``tell`` is its row in the skill's 10-Tell table (finish tier only)."""

    id: str
    tier: str
    tell: int | None
    advice: str


RULES: tuple[Rule, ...] = (
    Rule(
        "focus-visible",
        TIER_FLOOR,
        None,
        "Focus outline is removed with no visible replacement, so keyboard users lose their place. "
        "Add a :focus-visible style (outline, ring or box-shadow) before removing the default.",
    ),
    Rule(
        "reduced-motion",
        TIER_FLOOR,
        None,
        "Animation or transform motion is used without a prefers-reduced-motion fallback. "
        "Wrap motion in @media (prefers-reduced-motion: no-preference) or add motion-reduce: variants.",
    ),
    Rule(
        "ai-gradient",
        TIER_FINISH,
        3,
        "Purple/blue gradient, the default AI palette. Ignore if the brief, brand or design system specifies it; "
        "otherwise justify it with the concept or pick the colours the concept calls for.",
    ),
    Rule(
        "default-font",
        TIER_FINISH,
        4,
        "Only Inter, Roboto, Arial, Helvetica, Space Grotesk or the system stack is used. Ignore if the brief, "
        "brand or design system specifies it; otherwise pair a distinctive display font with a refined body font.",
    ),
    Rule(
        "stock-motion",
        TIER_FINISH,
        8,
        "transition-all is used on many elements, the stock hover motion. Transition only the properties that "
        "change and give the entrance its own timing.",
    ),
)
_RULE = {rule.id: rule for rule in RULES}


@dataclass(frozen=True)
class Source:
    """One source file: its display path and text."""

    path: str
    text: str


@dataclass(frozen=True)
class Finding:
    """One rule hit at a line of one source file."""

    rule: Rule
    path: str
    line: int


# Hue band (degrees) from blue-violet to magenta is the "AI gradient" family. A colour below the saturation and value
# floor is a grey or near-black whose slight tint says nothing about the palette (Tailwind grays lean blue).
_AI_HUE_RANGE = (215.0, 335.0)
_MIN_CHROMA = 0.25
_MIN_GRADIENT_STOPS = 2
_STOCK_MOTION_THRESHOLD = 3


def _hue_table(spec: str) -> dict[str, float]:
    return {name: float(hue) for name, hue in (pair.split("=") for pair in spec.split())}


_TAILWIND_FAMILY_HUE = _hue_table("blue=217 indigo=239 violet=258 purple=271 fuchsia=292 pink=330")
_NAMED_COLOR_HUE = _hue_table(
    "blue=240 royalblue=225 slateblue=248 mediumslateblue=249 blueviolet=271 indigo=275 mediumpurple=260 purple=300 "
    "rebeccapurple=270 darkviolet=282 violet=300 magenta=300 fuchsia=300 orchid=302"
)
_DEFAULT_FONTS = frozenset(
    "inter|roboto|arial|helvetica|helvetica neue|space grotesk|system-ui|ui-sans-serif|sans-serif|-apple-system"
    "|blinkmacsystemfont|segoe ui".split("|")
)
_NEUTRAL_FONTS = frozenset("serif|monospace|ui-serif|ui-monospace|cursive|fantasy|inherit|initial".split("|"))

_COMMENT = re.compile(r"/\*.*?\*/|<!--.*?-->", re.DOTALL)
_CUSTOM_PROPERTY = re.compile(r"(--[\w-]+)\s*:\s*([^;}\n]+)")
_VAR_REFERENCE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,[^)]*)?\)")
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
_FUNCTION_COLOR = re.compile(r"(rgba?|hsla?)\(\s*([^)]*)\)", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z]+")
_GRADIENT_START = re.compile(r"(?:repeating-)?(?:linear|radial|conic)-gradient\(", re.IGNORECASE)
_CLASS_LIST = re.compile(r"""class(?:Name)?\s*=\s*(?:"([^"]*)"|'([^']*)'|\{`([^`]*)`\})|\b(?:cn|clsx|twMerge)\(([^()]*)\)""")
_TAILWIND_STOP = re.compile(r"(?<![\w-])(?:[\w-]+:)*(?:from|via|to)-(?:\[(#[0-9a-fA-F]{3,8})\]|([a-z]+)-\d{2,3})(?![\w-])")

_FONT_DECLARATION = re.compile(r"font-family\s*:\s*([^;}\n]+)|--font-[\w-]+\s*:\s*([^;}\n]+)", re.IGNORECASE)
_FONT_OBJECT_STYLE = re.compile(r"""fontFamily\s*:\s*['"]([^'"]+)""")
_GOOGLE_FONTS_FAMILY = re.compile(r"[?&]family=([^:&\"')\s>]+)", re.IGNORECASE)
_TAILWIND_ARBITRARY_FONT = re.compile(r"(?<![\w-])font-\[['\"]?([^\]'\",]+)")
_TAILWIND_FONT_CONFIG = re.compile(r"fontFamily\s*:\s*\{(.*?)\}", re.DOTALL)
_CONFIG_FIRST_FAMILY = re.compile(r"""[\w$-]+\s*:\s*\[\s*['"]([^'"]+)['"]""")
_TAILWIND_DEFAULT_FONT = re.compile(r"cdn\.tailwindcss\.com|(?<![\w-])font-sans(?![\w-])")

_STOCK_TRANSITION = re.compile(r"(?<![\w-])transition-all(?![\w-])|transition(?:-property)?\s*:\s*all\b", re.IGNORECASE)

_INTERACTIVE = re.compile(
    r"""<(?:button|select|textarea|input)\b|<a\b[^>]*\bhref\s*=|\brole\s*=\s*["']button["']|\bonClick\s*=""",
    re.IGNORECASE,
)
_FOCUS_SUPPRESSED = re.compile(r"outline\s*:\s*(?:none|0)\b|(?<![\w-])(?:[\w-]+:)*outline-(?:none|hidden)(?![\w-])")
_FOCUS_VISIBLE = re.compile(r":focus-visible|(?<![\w-])(?:[\w-]+:)*focus-visible:")
_FOCUS_UTILITY = re.compile(r"(?<![\w-])(?:[\w-]+:)*focus:(?:ring|shadow|border|outline-(?!none|hidden))")
_FOCUS_BLOCK = re.compile(r":focus(?:-within)?\s*\{([^}]*)\}")
_FOCUS_BLOCK_STYLE = re.compile(r"box-shadow\s*:\s*(?!none)|border(?:-color)?\s*:|outline\s*:\s*(?!none|0\b)")

_MOTION = re.compile(
    r"@keyframes\b|(?<![\w-])animation(?:-name)?\s*:|(?<![\w-])(?:[\w-]+:)*animate-(?!none)[a-z\[]"
    r"|transition(?:-property)?\s*:[^;{}]*\b(?:transform|all)\b|(?<![\w-])transition-(?:transform|all)(?![\w-])"
    r"|<motion\.|\bgsap\.|\bscroll-behavior\s*:\s*smooth",
    re.IGNORECASE,
)
_REDUCED_MOTION = re.compile(
    r"prefers-reduced-motion|(?<![\w-])(?:[\w-]+:)*motion-(?:reduce|safe):|\buseReducedMotion\b", re.IGNORECASE
)


def _blank_comments(text: str) -> str:
    """Replace comments with spaces so a rule never fires on prose, keeping every line number intact."""
    return _COMMENT.sub(lambda match: re.sub(r"[^\n]", " ", match.group()), text)


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _custom_properties(texts: Iterable[str]) -> dict[str, str]:
    properties: dict[str, str] = {}
    for text in texts:
        for name, value in _CUSTOM_PROPERTY.findall(text):
            properties[name] = value.strip()
    return properties


def _resolve_variables(value: str, properties: dict[str, str]) -> str:
    """Substitute ``var(--x)`` references a few levels deep, enough for palette-to-role aliasing."""
    for _ in range(3):
        resolved = _VAR_REFERENCE.sub(lambda match: properties.get(match.group(1), match.group(0)), value)
        if resolved == value:
            break
        value = resolved
    return value


def _chromatic_hue(red: float, green: float, blue: float) -> float | None:
    hue, saturation, value = colorsys.rgb_to_hsv(red, green, blue)
    if saturation < _MIN_CHROMA or value < _MIN_CHROMA:
        return None
    return hue * 360.0


def _hex_hue(token: str) -> float | None:
    digits = token[1:]
    if len(digits) in (3, 4):
        digits = "".join(character * 2 for character in digits)
    return _chromatic_hue(*(int(digits[index : index + 2], 16) / 255.0 for index in (0, 2, 4)))


def _function_hue(kind: str, arguments: str) -> float | None:
    numbers = [float(part) for part in re.findall(r"-?\d+(?:\.\d+)?", arguments)[:3]]
    if len(numbers) < 3:
        return None
    if kind.lower().startswith("rgb"):
        return _chromatic_hue(*(min(max(number, 0.0), 255.0) / 255.0 for number in numbers))
    hue, saturation, lightness = (numbers[0] % 360.0) / 360.0, numbers[1] / 100.0, numbers[2] / 100.0
    return _chromatic_hue(*colorsys.hls_to_rgb(hue, min(max(lightness, 0.0), 1.0), min(max(saturation, 0.0), 1.0)))


def _color_hues(text: str) -> list[float]:
    """Hues of every chromatic colour token in ``text`` (hex, rgb/hsl, named), in source order."""
    found: list[tuple[int, float]] = []
    for match in _HEX_COLOR.finditer(text):
        hue = _hex_hue(match.group())
        if hue is not None:
            found.append((match.start(), hue))
    for match in _FUNCTION_COLOR.finditer(text):
        hue = _function_hue(match.group(1), match.group(2))
        if hue is not None:
            found.append((match.start(), hue))
    for match in _WORD.finditer(text):
        named = _NAMED_COLOR_HUE.get(match.group().lower())
        if named is not None:
            found.append((match.start(), named))
    return [hue for _, hue in sorted(found)]


def _in_ai_band(hue: float | None) -> bool:
    return hue is not None and _AI_HUE_RANGE[0] <= hue <= _AI_HUE_RANGE[1]


def _gradient_arguments(text: str, start: int) -> str:
    depth = 1
    for index in range(start, len(text)):
        depth += {"(": 1, ")": -1}.get(text[index], 0)
        if depth == 0:
            return text[start:index]
    return text[start:]


def _css_gradient_lines(text: str, properties: dict[str, str]) -> list[int]:
    lines: list[int] = []
    for match in _GRADIENT_START.finditer(text):
        arguments = _resolve_variables(_gradient_arguments(text, match.end()), properties)
        hues = _color_hues(_VAR_REFERENCE.sub(" ", arguments))
        if sum(1 for hue in hues if _in_ai_band(hue)) >= _MIN_GRADIENT_STOPS:
            lines.append(_line_of(text, match.start()))
    return lines


def _tailwind_gradient_lines(text: str) -> list[int]:
    lines: list[int] = []
    for match in _CLASS_LIST.finditer(text):
        classes = next(group for group in match.groups() if group is not None)
        hues = [
            _hex_hue(stop.group(1)) if stop.group(1) else _TAILWIND_FAMILY_HUE.get(stop.group(2))
            for stop in _TAILWIND_STOP.finditer(classes)
        ]
        if sum(1 for hue in hues if _in_ai_band(hue)) >= _MIN_GRADIENT_STOPS:
            lines.append(_line_of(text, match.start()))
    return lines


def _first_family(stack: str, properties: dict[str, str]) -> str:
    first = _resolve_variables(stack, properties).split(",")[0]
    return first.strip().strip("'\"").lower()


def _font_families(text: str, properties: dict[str, str]) -> set[str]:
    """Every font family the sources name: first family of each stack, web-font imports, Tailwind config."""
    stacks = [css or token for css, token in _FONT_DECLARATION.findall(text)] + _FONT_OBJECT_STYLE.findall(text)
    families = {_first_family(stack, properties) for stack in stacks}
    families.update(query.replace("+", " ").lower() for query in _GOOGLE_FONTS_FAMILY.findall(text))
    families.update(family.strip().lower() for family in _TAILWIND_ARBITRARY_FONT.findall(text))
    for config in _TAILWIND_FONT_CONFIG.findall(text):
        families.update(family.lower() for family in _CONFIG_FIRST_FAMILY.findall(config))
    return {family for family in families if family and not family.startswith("var(")}


def _has_explicit_focus_style(text: str) -> bool:
    if _FOCUS_VISIBLE.search(text) or _FOCUS_UTILITY.search(text):
        return True
    return any(_FOCUS_BLOCK_STYLE.search(block) for block in _FOCUS_BLOCK.findall(text))


def _without_comments(sources: Sequence[Source]) -> tuple[list[Source], str]:
    """The sources with comments blanked, and their text joined: fonts, focus and motion are declared across files."""
    cleaned = [Source(source.path, _blank_comments(source.text)) for source in sources]
    return cleaned, "\n".join(source.text for source in cleaned)


def has_explicit_focus_style(sources: Sequence[Source]) -> bool:
    """True when the sources style keyboard focus themselves instead of relying on the browser default."""
    return _has_explicit_focus_style(_without_comments(sources)[1])


def font_families(sources: Sequence[Source]) -> frozenset[str]:
    """First family of every font stack the sources name, web-font imports and Tailwind config included, in lower case.

    Generic keywords such as ``monospace`` are left out: they name no typeface.
    """
    cleaned, combined = _without_comments(sources)
    properties = _custom_properties(source.text for source in cleaned)
    return frozenset(_font_families(combined, properties) - _NEUTRAL_FONTS)


def _first_hit(sources: Sequence[Source], pattern: re.Pattern[str]) -> tuple[str, int] | None:
    for source in sources:
        match = pattern.search(source.text)
        if match is not None:
            return source.path, _line_of(source.text, match.start())
    return None


def check_sources(sources: Sequence[Source]) -> list[Finding]:
    """Run every rule over ``sources`` as one project."""
    cleaned, combined = _without_comments(sources)
    properties = _custom_properties(source.text for source in cleaned)
    findings: list[Finding] = []

    for source in cleaned:
        lines = _css_gradient_lines(source.text, properties) + _tailwind_gradient_lines(source.text)
        if lines:
            findings.append(Finding(_RULE["ai-gradient"], source.path, min(lines)))

    families = _font_families(combined, properties)
    relies_on_default = bool(families & _DEFAULT_FONTS) or (not families and bool(_TAILWIND_DEFAULT_FONT.search(combined)))
    if relies_on_default and all(family in _DEFAULT_FONTS or family in _NEUTRAL_FONTS for family in families):
        where = _first_hit(cleaned, _FONT_DECLARATION) or _first_hit(cleaned, _TAILWIND_DEFAULT_FONT)
        findings.append(Finding(_RULE["default-font"], *(where or (cleaned[0].path, 1))))

    stock = [(s.path, _line_of(s.text, m.start())) for s in cleaned for m in _STOCK_TRANSITION.finditer(s.text)]
    if len(stock) >= _STOCK_MOTION_THRESHOLD:
        findings.append(Finding(_RULE["stock-motion"], *stock[0]))

    if _INTERACTIVE.search(combined) and not _has_explicit_focus_style(combined):
        suppressed = _first_hit(cleaned, _FOCUS_SUPPRESSED)
        if suppressed is not None:
            findings.append(Finding(_RULE["focus-visible"], *suppressed))

    if _MOTION.search(combined) and not _REDUCED_MOTION.search(combined):
        motion = _first_hit(cleaned, _MOTION)
        if motion is not None:
            findings.append(Finding(_RULE["reduced-motion"], *motion))

    return sorted(findings, key=lambda finding: (finding.rule.tier != TIER_FLOOR, finding.path, finding.line))
