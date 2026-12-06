"""Memory recall budget guardrails.

[INPUT]
- toolkits.memory.agent_surface.memory_recall_formatting::sanitize_recalled_content (POS: Recall body redact → sanitize)

[OUTPUT]
- parse_recall_limit: The limit a model asked for, None when it gave none or none that parses.
- normalize_recall_limit: Normalize model-provided recall limit into a safe range.
- truncate_recall_content: Truncate recalled memory content while preserving metadata space.
- line_cost: Calculate newline-aware output cost for recall budget accounting.
- budget_recall_line: Format one sanitized recall line within the output budget.

[POS]
Memory recall budget guardrail. Keeps agent-facing recall output bounded without coupling to business context.
"""

from __future__ import annotations

from dataclasses import dataclass

from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_formatting import (
    sanitize_recalled_content,
)

# All ten lines with 900-char bodies stay in the reply for every line shape test_memory_recall_budget.py renders; above
# ten the output budget, not the limit, decides how many lines a reply carries.
DEFAULT_RECALL_LIMIT = 10
MIN_RECALL_LIMIT = 1
MAX_RECALL_LIMIT = 15
MAX_RECALL_OUTPUT_CHARS = 12_000
MAX_RECALL_CONTENT_CHARS = 900
MIN_RECALL_CONTENT_CHARS = 80

_OMITTED_CONTENT = "[content omitted: recall output budget exhausted]"


@dataclass(frozen=True)
class BudgetedRecallLine:
    line: str | None
    next_chars: int
    truncated: bool


def parse_recall_limit(value: object) -> int | None:
    """The limit a model asked for, or None when it gave none or none that parses.

    A corpus applies its own default to None, so an unset or malformed limit never decides another corpus's size.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return _parse_limit_string(value)
    return None


def normalize_recall_limit(value: object) -> int:
    """Normalize model-provided recall limit into the context-safe range."""
    requested = parse_recall_limit(value)
    raw_limit = DEFAULT_RECALL_LIMIT if requested is None else requested
    return min(max(raw_limit, MIN_RECALL_LIMIT), MAX_RECALL_LIMIT)


def truncate_recall_content(content: str, max_chars: int = MAX_RECALL_CONTENT_CHARS) -> tuple[str, bool]:
    """Return recall content truncated to fit a tool-output budget."""
    if max_chars < MIN_RECALL_CONTENT_CHARS:
        return _OMITTED_CONTENT, bool(content)
    if len(content) <= max_chars:
        return content, False

    marker = f" ... [truncated {len(content) - max_chars} chars; refine query for more detail]"
    head_chars = max_chars - len(marker)
    if head_chars < MIN_RECALL_CONTENT_CHARS:
        return _OMITTED_CONTENT, True
    return f"{content[:head_chars].rstrip()}{marker}", True


def line_cost(line: str) -> int:
    """Return output budget cost for one newline-joined line."""
    return len(line) + 1


def budget_recall_line(
    *,
    prefix: str,
    content: str,
    suffix: str,
    output_chars: int,
    max_body_chars: int,
    max_content_chars: int = MAX_RECALL_CONTENT_CHARS,
) -> BudgetedRecallLine:
    """Format a recall line if it fits the remaining output budget."""
    remaining = max_body_chars - output_chars - line_cost(prefix + suffix)
    content_limit = min(max_content_chars, remaining)
    safe_content = sanitize_recalled_content(content)
    truncated_content, was_truncated = truncate_recall_content(safe_content, content_limit)
    line = f"{prefix}{truncated_content}{suffix}"
    if output_chars + line_cost(line) > max_body_chars:
        return BudgetedRecallLine(line=None, next_chars=output_chars, truncated=True)
    return BudgetedRecallLine(line=line, next_chars=output_chars + line_cost(line), truncated=was_truncated)


def _parse_limit_string(value: str) -> int | None:
    try:
        return int(value.strip())
    except ValueError:
        return None
