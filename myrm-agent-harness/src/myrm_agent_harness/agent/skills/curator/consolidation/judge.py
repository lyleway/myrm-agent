"""Consolidation judge — LLM-driven merge strategy decision.

Receives SkillCluster candidates and calls an LLM to determine optimal
consolidation actions (MERGE / CREATE_UMBRELLA / DEMOTE / KEEP).

[INPUT]
- langchain_core.language_models::BaseChatModel (POS: LangChain LLM base class; its ``with_structured_output`` carries the reply contract)
- .types::SkillCluster, ConsolidationAction, ConsolidationPlan, occupied_names (POS: consolidation types)
- backends.skills.types::SkillMetadata (POS: Skill system core data types.)

[OUTPUT]
- ConsolidationJudge: LLM-driven judge that produces a ConsolidationPlan.

[POS]
LLM judge layer for skill consolidation. Determines merge strategy per cluster. The prompt states the task only:
the field names and their meaning reach the model through the judgment schema, which the model binding appends
as the reply contract. The target name is the LLM's to propose and never trusted: an action aimed at a taken
umbrella name or an unknown skill is dropped, so the preview never promises what the executor would refuse.
A cluster with no usable verdict (the call failed, the answer was unusable or the action was dropped) is counted
in ``ConsolidationPlan.failed_clusters`` and never passes for a cluster that needs nothing: a plan with no
actions only means 'nothing to consolidate' when that count is 0.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from .types import (
    ConsolidationAction,
    ConsolidationActionType,
    ConsolidationPlan,
    SkillCluster,
    occupied_names,
)

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from myrm_agent_harness.backends.skills.types import SkillMetadata

logger = logging.getLogger(__name__)


class _ClusterJudgment(BaseModel):
    """Structured LLM output for a single cluster's consolidation decision."""

    action: Literal["merge", "create_umbrella", "demote", "keep"] = Field(
        ...,
        description=(
            "Action to take: "
            "'merge' = absorb members into an existing broader skill; "
            "'create_umbrella' = create a new class-level umbrella skill; "
            "'demote' = move narrow skills to support files; "
            "'keep' = no action needed."
        ),
    )
    target_skill_name: str = Field(
        ...,
        description=(
            "For 'merge': name of the existing broader skill to expand. "
            "For 'create_umbrella': proposed name for the new umbrella. "
            "For 'demote': name of the primary skill that keeps its identity. "
            "For 'keep': any member name."
        ),
    )
    keep_standalone: list[str] = Field(
        default_factory=list,
        description=(
            "Cluster members that do not belong with the rest and must stay untouched. "
            "Every other member, except the target, is absorbed by the action."
        ),
    )
    reasoning: str = Field(
        ...,
        description="Concise explanation of why this action is appropriate.",
    )
    umbrella_description: str = Field(
        default="",
        description="For 'create_umbrella': brief description of the umbrella skill.",
    )
    umbrella_content_outline: str = Field(
        default="",
        description="For 'create_umbrella': markdown outline of what the umbrella covers.",
    )
    demote_target_dir: Literal["references", "templates", "scripts"] = Field(
        default="references",
        description="For 'demote': subdirectory to move content into.",
    )


class _ClusterNotJudgedError(Exception):
    """The judge has no usable verdict for a cluster, which is not the same as a verdict that it needs nothing."""


_JUDGE_PROMPT_TEMPLATE = """You are an expert skill architect evaluating a cluster of similar agent skills.

**Context**: The system has detected a cluster of {cluster_size} skills whose names share a prefix.
Your task is to determine the optimal consolidation strategy.

**Cluster Information**:
- Shared name prefix: {shared_domain}

**Skills in this cluster**:
{skills_detail}

**Available broader skills outside this cluster** (potential merge targets):
{broader_skills}

**Instructions**:
1. Analyze the cluster members. Are they truly related, or just superficially similar?
2. If related, choose the BEST consolidation strategy:
   - **merge**: One existing skill is clearly the "umbrella" and others are sub-cases.
     Use when one skill is already broad enough to encompass the others.
   - **create_umbrella**: No single skill is broad enough. Create a new class-level
     skill that encompasses all members. Name it at the domain level (e.g. "git_operations_skill"
     instead of "git_commit_skill").
   - **demote**: Some skills are too narrow/specific to be standalone. Their content
     should become support files (references/templates/scripts) of a parent skill.
   - **keep**: The skills are related but serve distinct purposes. No consolidation needed.
3. For 'merge' or 'create_umbrella', the consolidated skill MUST use a class-level name.
4. Prefer 'merge' over 'create_umbrella' when a suitable target exists.
5. Choose 'keep' if consolidation would lose important distinctions.
6. Every cluster member except the target is absorbed. List the members that must stay standalone in
   keep_standalone instead of describing them as exceptions in the reasoning.
"""


class ConsolidationJudge:
    """LLM-driven judge for skill consolidation decisions.

    Evaluates each SkillCluster independently and determines the optimal
    consolidation action. Uses structured output for reliable parsing.
    """

    def __init__(self, llm: BaseChatModel) -> None:
        self._llm = llm

    async def judge_clusters(
        self,
        clusters: list[SkillCluster],
        all_skills: list[SkillMetadata],
        *,
        reserved_names: frozenset[str] = frozenset(),
    ) -> ConsolidationPlan:
        """Evaluate all clusters and produce a consolidation plan.

        Args:
            clusters: Detected skill clusters to evaluate.
            all_skills: Complete skill list (for identifying broader merge targets).
            reserved_names: Skills the host keeps out of this run. They are absent from ``all_skills``, but a
                new umbrella must not take their names.

        Returns:
            ConsolidationPlan with actions for each cluster that needs consolidation.
        """
        plan = ConsolidationPlan()
        occupied = occupied_names(all_skills, reserved_names)

        for cluster in clusters:
            try:
                action = await self._judge_single_cluster(cluster, all_skills, occupied)
            except _ClusterNotJudgedError:
                plan.failed_clusters += 1
                continue
            if action is not None:
                plan.actions.append(action)
                plan.total_skills_affected += len(action.source_skills)
                plan.estimated_reduction += action.net_reduction

        if plan.failed_clusters:
            logger.warning(
                "ConsolidationJudge: %d of %d clusters could not be judged",
                plan.failed_clusters,
                len(clusters),
            )
        return plan

    async def _judge_single_cluster(
        self,
        cluster: SkillCluster,
        all_skills: list[SkillMetadata],
        occupied: frozenset[str],
    ) -> ConsolidationAction | None:
        """Judge a single cluster using LLM structured output.

        Returns the action, or None when the cluster was judged and needs none.

        Raises:
            _ClusterNotJudgedError: The model call failed, its answer was unusable or its target cannot be acted on.
                Each case is logged where it happens.
        """
        cluster_skill_set = set(cluster.skill_names)
        cluster_skills = [s for s in all_skills if s.name in cluster_skill_set]
        broader_skills = [s for s in all_skills if s.name not in cluster_skill_set]

        skills_detail = "\n".join(
            f"- **{s.name}**: {s.description} (calls: {s.usage_stats.call_count}, "
            f"last used: {s.usage_stats.last_used_at or 'never'})"
            for s in cluster_skills
        )

        broader_detail = "\n".join(f"- {s.name}: {s.description}" for s in broader_skills[:15]) or "None"

        prompt = _JUDGE_PROMPT_TEMPLATE.format(
            cluster_size=len(cluster.skill_names),
            shared_domain=cluster.shared_domain,
            skills_detail=skills_detail,
            broader_skills=broader_detail,
        )

        try:
            structured_llm = self._llm.with_structured_output(_ClusterJudgment)
            judgment = await structured_llm.ainvoke(prompt)

            if not isinstance(judgment, _ClusterJudgment):
                logger.warning(
                    "ConsolidationJudge: LLM returned no usable judgment for cluster '%s'",
                    cluster.cluster_id,
                )
                raise _ClusterNotJudgedError

            action_type = ConsolidationActionType(judgment.action)

            if action_type == ConsolidationActionType.KEEP:
                logger.info(
                    "ConsolidationJudge: KEEP cluster '%s' — %s",
                    cluster.cluster_id,
                    judgment.reasoning,
                )
                return None

            problem = self._target_problem(action_type, judgment.target_skill_name, all_skills, occupied)
            if problem is not None:
                logger.warning(
                    "ConsolidationJudge: dropped %s for cluster '%s': %s",
                    action_type.value,
                    cluster.cluster_id,
                    problem,
                )
                raise _ClusterNotJudgedError

            left_alone = {judgment.target_skill_name, *judgment.keep_standalone}
            source_skills = tuple(name for name in cluster.skill_names if name not in left_alone)
            if not source_skills:
                logger.info("ConsolidationJudge: nothing left to consolidate in cluster '%s'", cluster.cluster_id)
                return None

            return ConsolidationAction(
                action_type=action_type,
                target_skill=judgment.target_skill_name,
                source_skills=source_skills,
                reasoning=judgment.reasoning,
                umbrella_description=judgment.umbrella_description,
                umbrella_content_outline=judgment.umbrella_content_outline,
                demote_target_dir=judgment.demote_target_dir,
            )

        except _ClusterNotJudgedError:
            raise
        except Exception as e:
            logger.error(
                "ConsolidationJudge: Failed to judge cluster '%s': %s",
                cluster.cluster_id,
                e,
            )
            raise _ClusterNotJudgedError from e

    @staticmethod
    def _target_problem(
        action_type: ConsolidationActionType,
        target: str,
        all_skills: list[SkillMetadata],
        occupied: frozenset[str],
    ) -> str | None:
        """Why the name the LLM proposed cannot be acted on, or None when it can.

        An umbrella is written to disk, so its name must be free; a merge or demote writes into an
        existing skill, so the target must be one of the skills this run may modify.
        """
        if action_type is ConsolidationActionType.CREATE_UMBRELLA:
            return f"umbrella name '{target}' is already taken by a skill" if target.casefold() in occupied else None
        return None if any(skill.name == target for skill in all_skills) else f"target '{target}' is not a known skill"
