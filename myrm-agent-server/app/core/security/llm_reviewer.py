"""Dynamic LLM security reviewer for the server layer.

[INPUT]
- myrm_agent_harness.agent.security.types::ReviewResult, SecurityReviewerProtocol, RecentToolCall
- app.services.agent.llm_access::get_llm_for_user

[OUTPUT]
- DynamicLLMSecurityReviewer: Server-layer implementation of SecurityReviewerProtocol

[POS]
Server-layer security reviewer that dynamically fetches the user's latest LLM configuration for each review request,
rather than binding to a static model, and builds it with temperature 0 so repeated reviews of one command vary as
little as the provider allows. It owns neither a clock nor a failure policy: a model that cannot be built or fails to
answer makes ``review`` raise, and the approval layer times the call and holds it for a person.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.agent.security.transcript_classifier import (
    TranscriptClassifier,
)
from myrm_agent_harness.agent.security.types import (
    RecentToolCall,
    ReviewResult,
    SecurityReviewerProtocol,
)

from app.services.agent.llm_access import get_llm_for_user

logger = logging.getLogger(__name__)


class DynamicLLMSecurityReviewer(SecurityReviewerProtocol):
    """Server-layer security reviewer that fetches the LLM dynamically."""

    async def review(
        self,
        command: str,
        *,
        workspace_root: str | None = None,
        intent_context: str | None = None,
        taint_labels: frozenset[str] | None = None,
        recent_tool_calls: tuple[RecentToolCall, ...] = (),
        model_id: str | None = None,
        trusted_domains: tuple[str, ...] = (),
    ) -> ReviewResult:
        if not model_id:
            logger.warning(
                "Transcript classifier running with user's default model "
                "(no auto_review_model configured). "
                "Consider selecting a dedicated reviewer model for consistent security quality."
            )
        llm = await get_llm_for_user(model_id=model_id, temperature=0)

        return await TranscriptClassifier(llm=llm).review(
            command,
            workspace_root=workspace_root,
            intent_context=intent_context,
            taint_labels=taint_labels,
            recent_tool_calls=recent_tool_calls,
            model_id=model_id,
            trusted_domains=trusted_domains,
        )
