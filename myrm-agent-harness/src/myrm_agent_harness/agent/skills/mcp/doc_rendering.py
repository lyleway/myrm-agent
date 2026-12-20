"""MCP SKILL.md rendering: the L2 tool-section budget ladder and its text helpers.

[INPUT]
- agent.skills.mcp.schema_doc_utils (POS: JSON Schema to markdown documents and schema normalization)
- agent.skills.mcp.schema_returns (POS: outputSchema to a compact return type)
- agent.skills.mcp.schema_signature (POS: input schema to a one-line signature, at three levels of detail)
- agent.skills.mcp.tool_name_utils (POS: canonical to Python tool names)

[OUTPUT]
- cap_instructions() / instructions_token_cap(): bound server instructions inside the L2 ceiling
- tool_section_budget(): tokens the tool section may use per tier family (signatures / names) after instructions
- l2_ceiling(): the SKILL.md ceiling of a chosen tier
- build_tool_section(): render the L2 tool section once and report its tier
- render_tool_tier() / build_tool_index(): the individual ladder rungs
- tier_note(): the sentence that tells the model what the chosen rung left out
- truncate_to_sentence() / clean_markdown() / text_field(): shared text helpers

[POS]
Pure rendering layer for the generated MCP SKILL.md. Token-budget arithmetic and
the full -> required -> compact -> slim -> names degradation live here so the generator stays an
orchestrator and each concern has one implementation. Every rung before ``names`` keeps a signature
per tool, because a signature spares the model a doc read before the first call.
"""

from __future__ import annotations

import logging
import re
from typing import Literal, NamedTuple

from myrm_agent_harness.agent.skills.mcp.schema_doc_utils import normalize_input_schema
from myrm_agent_harness.agent.skills.mcp.schema_returns import render_output_type
from myrm_agent_harness.agent.skills.mcp.schema_signature import SignatureDetail, render_signature
from myrm_agent_harness.agent.skills.mcp.tool_name_utils import build_tool_name_map
from myrm_agent_harness.utils.text_utils import get_token_count

logger = logging.getLogger(__name__)

type JsonDict = dict[str, object]
type SignatureTier = Literal["full", "flat", "required", "compact", "slim"]
type Tier = SignatureTier | Literal["names"]

SIGNATURE_TIERS: tuple[SignatureTier, ...] = ("full", "flat", "required", "compact", "slim")
"""The rungs that list a signature per tool, richest first; ``names`` is the rung below them.

The fields of objects and the items of arrays go first when the budget tightens (``flat``), then the optional
parameters (``required``), then the descriptions (``compact``), then the types (``slim``): each step drops the
information a model can fetch most cheaply from the tool's own doc.
"""

_TIER_RENDER: dict[SignatureTier, tuple[SignatureDetail, bool]] = {
    "full": ("full", True),
    "flat": ("full", False),
    "required": ("required", False),
    "compact": ("required", False),
    "slim": ("names", False),
}
"""Per rung: the signature detail and whether nested shapes are shown."""

_DESCRIBED_TIERS: frozenset[SignatureTier] = frozenset({"full", "flat", "required"})

INSTRUCTIONS_TOKEN_LIMIT = 2_000
"""Server instructions are capped here so one verbose server cannot blow up L2."""

L2_SIGNATURE_MAX_TOKENS = 8_000
"""Ceiling for a SKILL.md body that lists signatures (every tier but ``names``).

A signature in L2 saves the per-tool doc read before the first call, so it earns its tokens
until the list outgrows what the model can scan; a 150-tool server then costs 7 rounds on a
debugging task instead of 10 (ptc benchmark, equal correctness). Every part is bounded, so
the assembled body can never exceed this.
"""

L2_NAMES_MAX_TOKENS = 3_000
"""Ceiling for a name-only SKILL.md body (the ``names`` tier), and the space instructions are measured against.

Names are an index, not documentation: past this size the tail is dropped and the truncation line points at
the page of `/mcp/<skill>` that lists the rest, so a larger server does not buy a larger prompt.
"""

INDEX_NOTE_TOKENS = 96
"""Reserve for the tier note the generator appends after the tool section.

Covers a long server/skill name in the `/mcp/<skill>/<func>.md` pointer; the note is
only appended for the tiers that leave something out, so reserving the maximum keeps the
whole L2 body inside its tier ceiling for every tier.
"""

MIN_TOOL_SECTION_TOKENS = 680
"""Floor left for tools when server instructions use their cap."""

SIGNATURE_TOKENS_PER_TOOL = 120
"""Budget for one signature line; past it the line degrades to ``name(…)`` + a doc pointer."""

TOOL_LINE_DESC_CHARS = 60
"""Characters of tool description kept after a signature line."""


def cap_instructions(text: str, skill_name: str, limit: int) -> str:
    """Bound server-provided instructions so one verbose server cannot blow up L2.

    Cut on a sentence boundary near the token budget; the marker tells the model
    that a rule may be missing so it asks instead of inventing one.
    """
    if not text:
        return ""
    tokens = get_token_count(text)
    if limit <= 0:
        return ""
    if tokens <= limit:
        return text
    budget = max(1, int(len(text) * limit / tokens))
    head = text[:budget]
    for separator in ("。", "\n", ". "):
        cut = head.rfind(separator)
        if cut > budget * 0.6:
            head = head[: cut + len(separator)]
            break
    logger.warning(
        "MCP instructions for '%s' truncated: %d -> about %d tokens",
        skill_name,
        tokens,
        limit,
    )
    return f"{head.rstrip()}\n\n[instructions truncated at ~{limit} tokens; ask the user when a rule is unclear]"


def text_field(schema: JsonDict, key: str, default: str) -> str:
    """Return the string stored under *key* in a tool schema, or *default* when it is absent or not a string."""
    value = schema.get(key)
    return value if isinstance(value, str) else default


_SENTENCE_END = re.compile(r"[。\n]|[.!?](?=\s+[A-Z\"'(\[])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "mr.", "mrs.", "ms.", "dr.", "st.", "no.")


def truncate_to_sentence(text: str, max_len: int = 150) -> str:
    """Truncate at the first real sentence boundary, ignoring common abbreviations.

    A Latin ``.`` only ends a sentence when whitespace and a capital follow, which
    keeps ``e.g.`` / ``i.e.`` / ``Dr.`` from cutting a description mid-thought.
    Single-letter initials (``J. Smith``) are skipped too: they satisfy the
    whitespace+capital test but are not sentence ends.
    """
    for match in _SENTENCE_END.finditer(text):
        if match.end() > max_len:
            break
        prefix = text[: match.end()]
        if prefix.lower().endswith(_ABBREVIATIONS):
            continue
        if match.group() in ".!?":
            before = text[: match.start()]
            if before and before[-1].isalpha() and (len(before) < 2 or not before[-2].isalnum()):
                continue
        return prefix.strip()
    if len(text) > max_len:
        return text[:max_len].strip() + "..."
    return text


def clean_markdown(text: str) -> str:
    """Strip markdown formatting from text."""
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"#+\s*", "", text)
    return re.sub(r"\n+", " ", text).strip()


class ToolSectionBudget(NamedTuple):
    """Tokens the tool section may use: a signature tier gets ``signatures``, the name-only index ``names``."""

    signatures: int
    names: int


def instructions_token_cap(fixed_tokens: int) -> int:
    """Instructions are sized against the name-only ceiling, so the tool section keeps its floor in every tier."""
    room = L2_NAMES_MAX_TOKENS - fixed_tokens - INDEX_NOTE_TOKENS - MIN_TOOL_SECTION_TOKENS
    return max(0, min(INSTRUCTIONS_TOKEN_LIMIT, room))


def l2_ceiling(tier: Tier) -> int:
    """Ceiling of the SKILL.md body for a tier returned by ``build_tool_section``."""
    return L2_NAMES_MAX_TOKENS if tier == "names" else L2_SIGNATURE_MAX_TOKENS


def tool_section_budget(instructions: str, fixed_tokens: int = 0) -> ToolSectionBudget:
    """Tools get whatever the fixed L2 prefix and instructions leave under each tier's ceiling."""
    used = fixed_tokens + INDEX_NOTE_TOKENS + (get_token_count(instructions) if instructions else 0)
    return ToolSectionBudget(
        signatures=max(0, L2_SIGNATURE_MAX_TOKENS - used),
        names=max(0, L2_NAMES_MAX_TOKENS - used),
    )


def build_tool_section(
    tools: list[str],
    tool_schemas: dict[str, JsonDict],
    skill_name: str,
    budget: ToolSectionBudget,
) -> tuple[str, Tier]:
    """Render the L2 tool section once and return it with the tier that was chosen."""
    name_map = build_tool_name_map(tools)
    for tier in SIGNATURE_TIERS:
        text = render_tool_tier(tools, tool_schemas, name_map, skill_name, tier)
        if get_token_count(text) <= budget.signatures:
            return text, tier
    return build_tool_index(tools, name_map, skill_name, budget.names), "names"


def _tool_line(func_name: str, schema: JsonDict, skill_name: str, tier: SignatureTier) -> str:
    """One tool of a signature tier; a ``full`` line over its budget loses its nested shapes, then its parameters."""
    input_schema = normalize_input_schema(schema.get("inputSchema"))
    described = tier in _DESCRIBED_TIERS
    desc = (
        truncate_to_sentence(text_field(schema, "description", ""), max_len=TOOL_LINE_DESC_CHARS).strip()
        if described
        else ""
    )
    output_schema = schema.get("outputSchema") if described else None
    detail, nested_shapes = _TIER_RENDER[tier]
    for nested in (True, False) if nested_shapes else (False,):
        signature = render_signature(func_name, input_schema, detail=detail, nested=nested)
        if isinstance(output_schema, dict) and output_schema:
            signature = f"{signature} -> {render_output_type(output_schema)}"
        line = f"- {signature} — {desc}" if desc else f"- {signature}"
        if get_token_count(line) <= SIGNATURE_TOKENS_PER_TOOL:
            return line
    pointer = f"/mcp/{skill_name}/{func_name}.md" if skill_name else "the function doc"
    if not described:
        return f"- {func_name}(…)（参数见 {pointer}）"
    return f"- {func_name}(…) -> ? — {desc or 'no description'}（参数见 {pointer}）"


def render_tool_tier(
    tools: list[str],
    tool_schemas: dict[str, JsonDict],
    name_map: dict[str, str],
    skill_name: str,
    tier: SignatureTier,
) -> str:
    """Render the tool section for one signature tier."""
    return "\n".join(_tool_line(name_map[name], tool_schemas.get(name, {}), skill_name, tier) for name in tools)


def tier_note(tier: Tier, tool_count: int, skill_name: str) -> str:
    """The sentence after the tool section that says what the chosen rung left out; empty for ``full``."""
    pointer = f"`/mcp/{skill_name}/<func_name>.md`"
    if tier == "names":
        return (
            f"\nThis server exposes {tool_count} tools, so only names are listed. "
            f"Read {pointer} with `file_read_tool` for the 1-2 tools you will call, then write the call.\n"
        )
    if tier == "flat":
        return "\nObject and array parameters show their type only; read the tool doc for their fields.\n"
    if tier == "required":
        return (
            "\nSignatures list required parameters only (`…` marks the omitted optionals); "
            "read the tool doc when an optional parameter matters.\n"
        )
    if tier == "compact":
        return (
            "\nSignatures list required parameters only, without descriptions (`…` marks the omitted optionals); "
            f"read {pointer} with `file_read_tool` for descriptions, optional parameters and object fields.\n"
        )
    if tier == "slim":
        return (
            "\nSignatures list the names of the required parameters only (`…` marks the omitted optionals); "
            f"read {pointer} with `file_read_tool` for types, descriptions, optional parameters and object fields.\n"
        )
    return ""


def build_tool_index(tools: list[str], name_map: dict[str, str], skill_name: str, budget: int) -> str:
    """Name-only index, the last rung of the budget ladder.

    Descriptions are dropped on purpose: name-only costs 960 tokens for 100 tools
    and 2,360 for 300, while a first-sentence hint per tool would exceed the L2
    ceiling. The model reads the doc for the one or two tools it needs.

    When the hard ceiling cannot fit every name, the tail is dropped with an
    explicit count and the page of the skill directory that lists it, so the
    omission is visible and the omitted names are one read away. The directory
    lists the tools in this order, which makes the entry after the last listed
    name the first omitted one.
    """
    lines = [f"- {name_map[tool_name]}" for tool_name in tools]

    def _render(count: int) -> str:
        omitted = len(lines) - count
        if not omitted:
            return "\n".join(lines)
        pointer = f"`/mcp/{skill_name}:{count + 1}-`" if skill_name else "the skill directory"
        suffix = f"\n[{omitted} more tools not shown; list them by reading {pointer} with `file_read_tool`]"
        return "\n".join(lines[:count]) + suffix

    low, high, best = 0, len(lines), ""
    while low <= high:
        middle = (low + high) // 2
        candidate = _render(middle)
        if get_token_count(candidate) <= budget:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best or _render(0)
