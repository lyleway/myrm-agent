"""Per-skill 7-day health verdicts.

[INPUT]
- myrm_agent_harness.observability::(SkillCompoundingMetrics, SkillHealthEvaluator) (POS: pure-rule health evaluator)
- app.core.skills.curator.service::get_curator_config (POS: the observed-outcome minimum the curator itself acts on)
- app.api.statistics.skill_growth.ledger::(iter_skill_ledgers, dated_outcomes, window_is_clipped) (POS: usage ledger read path)

[OUTPUT]
- fetch_skill_health: Health score, status and evidence for every local skill that ran in the window, best first

[POS]
Health panel data of the growth dashboard. Only observed outcomes weigh on a skill; a rate or quality
status needs as many outcomes as the curator requires before it acts on one. A skill with no run in the
window has no health to report: dormancy and archiving belong to the curator's lifecycle, which the
skill library already shows. A skill that ran more often than its ledger keeps is flagged ``truncated``,
so its run count reads as a lower bound.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from myrm_agent_harness.api import as_utc
from myrm_agent_harness.observability import SkillCompoundingMetrics, SkillHealthEvaluator

from app.api.statistics.skill_growth.ledger import dated_outcomes, iter_skill_ledgers, window_is_clipped
from app.api.statistics.skill_growth.models import SkillHealthItem

logger = logging.getLogger(__name__)


async def fetch_skill_health() -> list[SkillHealthItem]:
    """Evaluate per-skill health for the last 7 days via harness rules."""
    try:
        from app.core.skills.curator.service import get_curator_config

        now = datetime.now(UTC)
        week_ago = now - timedelta(days=7)
        min_observed = max(1, get_curator_config().min_call_count_for_quality_check)
        items: list[SkillHealthItem] = []

        for skill_dir, stats in iter_skill_ledgers():
            dated = dated_outcomes(stats)
            in_week = [success for moment, success in dated if moment >= week_ago]
            calls_7d = len(in_week)
            succ_7d = in_week.count(True)
            fail_7d = in_week.count(False)

            # Counters without a history can only be placed in time by ``last_used_at``.
            if not stats.usage_history and stats.call_count > 0 and stats.last_used_at and as_utc(stats.last_used_at) >= week_ago:
                calls_7d = stats.call_count
                succ_7d = stats.success_count
                fail_7d = stats.failure_count

            if calls_7d == 0:
                continue

            evaluated = SkillHealthEvaluator.evaluate(
                SkillCompoundingMetrics(
                    skill_id=skill_dir.name,
                    invocations=calls_7d,
                    successful_invocations=succ_7d,
                    failed_invocations=fail_7d,
                ),
                min_observed=min_observed,
            )
            observed_7d = succ_7d + fail_7d

            items.append(
                SkillHealthItem(
                    skill_name=skill_dir.name,
                    health_score=evaluated.health_score,
                    status=evaluated.status.value,
                    call_count_7d=calls_7d,
                    call_count_total=stats.call_count,
                    observed_count_7d=observed_7d,
                    min_observed_count=min_observed,
                    success_rate_7d=evaluated.success_rate if observed_7d >= min_observed else None,
                    truncated=window_is_clipped(stats, dated, week_ago),
                    actionable_recommendation=evaluated.actionable_recommendation,
                )
            )

        items.sort(key=lambda item: (item.health_score, item.call_count_7d), reverse=True)
        return items
    except Exception as e:
        logger.warning("Failed to fetch skill health: %s", e)
        return []
