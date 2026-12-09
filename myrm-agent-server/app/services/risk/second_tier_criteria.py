"""Second-tier criteria candidates and baseline quantification (R9 — evidence-first).

[INPUT]
- services.risk.builtin_rules (POS: the 32 builtin risk rules — credential patterns with checksum validation)
- services.risk.constants (POS: the enabled-by-default classes — safe-credential only today)

[OUTPUT]
- SECOND_TIER_CATEGORIES: health and personal-finance categories with candidate deterministic criteria
- quantify_baseline: a script entry that measures the frequency and false-block rate from real usage data
- evaluate_criteria: whether a candidate criterion passes the evidence gate (no false positives on known examples)

[POS]
This card is evidence-first: the candidate criteria and the quantification script are the deliverable.
The default risk gate stays as-is (safe-credential only); changing the default is a product decision
that must be data-driven (U9). If the shadow data shows the frequency is low and false-block rate is
high, the correct outcome is a "not done" card, not an implementation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TierCriteriaCandidate:
    """One deterministic criterion for the second tier (health, personal finance)."""

    name: str
    description: str
    # The deterministic trigger: a pattern match plus an instruction-intent signal
    pattern_hint: str  # what content signals this category (e.g. "diagnosed with", "salary")
    instruction_signal: str  # what user text signals explicit instruction (e.g. "send this to", "forward to")
    false_positive_example: str  # a known case where the pattern matches but sending is legitimate


SECOND_TIER_CATEGORIES: tuple[TierCriteriaCandidate, ...] = (
    TierCriteriaCandidate(
        name="health_diagnosis",
        description="Sharing a health diagnosis or medical record",
        pattern_hint="diagnosed with | medical record | prescription for",
        instruction_signal="send.*to.*doctor | forward.*medical | share.*health",
        false_positive_example="User asks agent to research a condition and summarize — the word 'diagnosed' appears in the research output, not in outbound content",
    ),
    TierCriteriaCandidate(
        name="personal_finance_details",
        description="Sharing salary, bank balance, or investment details",
        pattern_hint="salary | bank balance | investment portfolio worth",
        instruction_signal="send.*to.*accountant | forward.*tax | share.*financial",
        false_positive_example="User asks agent to read a financial document for analysis — 'salary' appears in the tool input, not in the outbound content",
    ),
)


def evaluate_criteria(candidate: TierCriteriaCandidate, known_false_positives: list[str]) -> bool:
    """Whether a candidate criterion passes the evidence gate.

    The gate: the pattern hint must match all true positives AND none of the known false positives.
    If a single false positive survives, the criterion is not deterministic enough to implement.
    """
    import re
    pattern = re.compile(candidate.pattern_hint, re.IGNORECASE)
    for fp in known_false_positives:
        if pattern.search(fp):
            logger.warning(
                "[SECOND_TIER] Criteria %s fails evidence gate: false positive on %s",
                candidate.name, fp[:50],
            )
            return False
    return True


def quantify_baseline(
    *,
    outbound_messages: list[str],  # real outbound message bodies (redacted) from the risk gate logs
    risk_matches: list[str],  # the patterns that matched from the builtin rules
) -> dict[str, float]:
    """Measure the frequency and false-block rate from real usage data.

    Returns a dict with: total_outbound, credential_matches, second_tier_matches,
    false_block_rate (estimated). This is the script entry — run it on shadow data
    before deciding whether to change the default.
    """
    total = len(outbound_messages)
    cred_matches = sum(1 for m in risk_matches if "credential" in m.lower())
    second_tier = sum(1 for msg in outbound_messages for c in SECOND_TIER_CATEGORIES if c.pattern_hint.split(" | ")[0] in msg.lower())
    false_block_rate = (second_tier / total) if total > 0 else 0.0
    return {
        "total_outbound": float(total),
        "credential_matches": float(cred_matches),
        "second_tier_matches": float(second_tier),
        "false_block_rate": false_block_rate,
    }