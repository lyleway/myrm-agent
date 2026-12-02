"""The skill catalog the model reads: the ``<skills>`` XML and what each entry costs in tokens.

[INPUT]
- backends.skills.types::SkillMetadata (POS: skill metadata type definition)
- agent.skills.runtime.function_index::fit_function_indexes / FUNCTION_INDEX_RULES (POS: ``<functions>`` lines of PTC-routed MCP entries and the rules for them)
- utils.text_utils::get_token_count (POS: text processing utilities; the token count of a rendered entry)

[OUTPUT]
- L1_CATALOG_MAX_TOKENS / L1_HIDDEN_NAMES_MAX_TOKENS / MAX_SKILL_FILE_BYTES: the catalog's budgets
- estimate_skill_entry_tokens(): exact token cost of one rendered entry
- get_metadata_summary(): XML-format skill summary (embedded in first HumanMessage ``<bound_skills>``, not tool schema; the hidden skill names drive the dynamic listed/select vs search rules and the ``<hidden_skill_names>`` line; an MCP entry that lists its functions adds a ``<functions>`` line and the one ``<function_index_rules>`` block)

[POS]
Catalog rendering. Pure functions of the skills the caller selected; it keeps no registry of skills.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from xml.sax.saxutils import escape, quoteattr

from myrm_agent_harness.agent.skills.runtime.function_index import FUNCTION_INDEX_RULES, fit_function_indexes
from myrm_agent_harness.backends.skills.types import SkillMetadata
from myrm_agent_harness.utils.text_utils import get_token_count

L1_CATALOG_MAX_TOKENS = 2_000
"""L1 catalog token ceiling; wrapper/rules reserve lives in catalog_display."""
L1_HIDDEN_NAMES_MAX_TOKENS = 1_500
"""Ceiling of the ``<hidden_skill_names>`` line, counted apart from the inline entries' L1_CATALOG_MAX_TOKENS.

The line rides in every turn's prompt, so a very large library must not grow it without bound.
"""
MAX_SKILL_FILE_BYTES = 128 * 1024  # 128 KB per skill file
_CONTRACT_TEXT_LIMIT = 160


def _truncate_summary_text(text: str, limit: int = _CONTRACT_TEXT_LIMIT) -> str:
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 1].rstrip() + "…"


def _append_contract_summary(lines: list[str], skill: SkillMetadata) -> None:
    contract = skill.contract
    if contract is None:
        return

    attrs = [
        f"steps={quoteattr(str(len(contract.steps)))}",
        f"judgments={quoteattr(str(len(contract.key_judgments)))}",
        f"traps={quoteattr(str(len(contract.potential_traps)))}",
        f"verifications={quoteattr(str(len(contract.verification_steps)))}",
    ]
    if contract.estimated_duration_seconds is not None:
        attrs.append(f"duration_seconds={quoteattr(f'{contract.estimated_duration_seconds:g}')}")

    lines.append(f" <contract {' '.join(attrs)}>")

    if contract.success_criteria:
        lines.append(f" <success>{escape(_truncate_summary_text(contract.success_criteria))}</success>")

    if contract.dependencies:
        dependency_text = ", ".join(contract.dependencies[:5])
        lines.append(f" <dependencies>{escape(_truncate_summary_text(dependency_text))}</dependencies>")

    for verification in contract.verification_steps[:2]:
        verification_hint = verification.description
        if verification.expected_output:
            verification_hint = f"{verification.description} -> {verification.expected_output}"
        lines.append(f" <verify>{escape(_truncate_summary_text(verification_hint))}</verify>")

    for trap in contract.potential_traps[:2]:
        trap_hint = f"{trap.description}; mitigate: {trap.mitigation}"
        lines.append(f" <trap severity={quoteattr(trap.severity)}>{escape(_truncate_summary_text(trap_hint))}</trap>")

    lines.append(" </contract>")


def _routing_rules(hidden_skill_count: int) -> list[str]:
    """Dynamic catalog-only rules; generic selection rules live in skill_select_tool."""
    if hidden_skill_count <= 0:
        return []
    return [
        " <routing_rules>",
        " If a listed skill matches the request: use skill_select_tool.",
        " If the user names a skill or its name is known from this conversation: use skill_select_tool directly, even if it is not listed.",
        " If you only know the required capability and cannot identify a name: use skill_search_tool, then skill_select_tool.",
        " </routing_rules>",
    ]


def _render_skill_entry(skill: SkillMetadata, function_index: str = "") -> list[str]:
    """Render one XML skill entry shared by the catalog and its token estimate.

    ``function_index`` is the entry's ``<functions>`` line; the token estimate leaves it out because it is budgeted
    apart (``function_index.L1_FUNCTION_INDEX_MAX_TOKENS``).
    """
    attrs = f"name={quoteattr(skill.name)} available={quoteattr(str(skill.available).lower())} trust={quoteattr(skill.trust.name.lower())}"
    if not skill.available and skill.unavailable_reason:
        attrs += f" reason={quoteattr(skill.unavailable_reason)}"
    if skill.always:
        attrs += ' always="true"'
    if skill.usage_stats.is_stale:
        attrs += ' stale="true"'

    lines = [
        f" <skill {attrs}>",
        f" <description>{escape(skill.description)}</description>",
    ]
    if function_index:
        lines.append(function_index)
    _append_contract_summary(lines, skill)
    lines.append(" </skill>")
    return lines


@lru_cache(maxsize=4096)
def _entry_token_cost(rendered_entry: str) -> int:
    return get_token_count(rendered_entry)


def estimate_skill_entry_tokens(skill: SkillMetadata) -> int:
    """Exact token cost of one rendered catalog entry (cached by rendered bytes)."""
    return _entry_token_cost("\n".join(_render_skill_entry(skill)))


@lru_cache(maxsize=4096)
def _hidden_name_token_cost(name: str) -> int:
    return get_token_count(f"{name}, ")


def _fit_hidden_names(names: Sequence[str]) -> tuple[list[str], int]:
    """Longest prefix of ``names`` within ``L1_HIDDEN_NAMES_MAX_TOKENS`` and how many names fell off."""
    remaining = L1_HIDDEN_NAMES_MAX_TOKENS
    listed: list[str] = []
    for name in names:
        cost = _hidden_name_token_cost(name)
        if cost > remaining:
            break
        listed.append(name)
        remaining -= cost
    return listed, len(names) - len(listed)


def _render_hidden_names(names: Sequence[str]) -> list[str]:
    """One line naming the skills that have no inline entry, so the model can load them by name."""
    if not names:
        return []
    listed, overflow = _fit_hidden_names(names)
    parts = [escape(name) for name in listed]
    if overflow:
        parts.append(f"and {overflow} more not listed (use skill_search_tool)")
    return [f" <hidden_skill_names>{', '.join(parts)}</hidden_skill_names>"]


def get_metadata_summary(
    skills: list[SkillMetadata],
    *,
    hidden_skill_names: Sequence[str] = (),
) -> str:
    """Generate the XML skill catalog body for HumanMessage catalog blocks.

    The caller owns selection. ``catalog_display`` fills ``skills`` with full entries within
    ``L1_CATALOG_MAX_TOKENS``; every other model-visible skill arrives as ``hidden_skill_names``
    and is rendered as one name line (alphabetical, within ``L1_HIDDEN_NAMES_MAX_TOKENS``), so
    a known name goes straight to ``skill_select_tool`` and an unknown capability goes to
    ``skill_search_tool``. A PTC-routed MCP entry also carries its ``<functions>`` line (budgeted apart in
    ``function_index``), so a task those functions cover needs no ``skill_select_tool`` round.

    Cache impact: stable catalog bytes keep tool schema bytes stable; catalog
    size still counts toward the cached conversation prefix when present.
    """
    names = sorted(set(hidden_skill_names))
    if not skills and not names:
        return "<skills>No skills available.</skills>"

    function_indexes = fit_function_indexes(skills)
    lines = ["<skills>", *_routing_rules(len(names)), *(FUNCTION_INDEX_RULES if function_indexes else ())]
    for skill in skills:
        lines.extend(_render_skill_entry(skill, function_indexes.get(skill.name, "")))
    lines.extend(_render_hidden_names(names))
    lines.append("</skills>")
    return "\n".join(lines)


__all__ = [
    "L1_CATALOG_MAX_TOKENS",
    "L1_HIDDEN_NAMES_MAX_TOKENS",
    "MAX_SKILL_FILE_BYTES",
    "estimate_skill_entry_tokens",
    "get_metadata_summary",
]
