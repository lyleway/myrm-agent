"""Unit tests for DynamicLLMSecurityReviewer.

Validates:
- Correct parameter forwarding to TranscriptClassifier (especially trusted_domains)
- The judge model is requested with temperature 0
- A model that cannot be built or fails to answer raises; the approval layer holds the call for a person
- Warning log when no model_id is specified
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.middlewares.approval import _batch_review
from myrm_agent_harness.agent.middlewares.approval.batch_processor import register_security_reviewer
from myrm_agent_harness.agent.security.types import (
    RecentToolCall,
    ReviewDecision,
    ReviewResult,
)

from app.core.security.llm_reviewer import DynamicLLMSecurityReviewer


@pytest.fixture
def reviewer() -> DynamicLLMSecurityReviewer:
    return DynamicLLMSecurityReviewer()


class TestParameterForwarding:
    """Ensure all parameters are correctly forwarded to TranscriptClassifier."""

    @pytest.mark.asyncio
    async def test_trusted_domains_forwarded(self, reviewer: DynamicLLMSecurityReviewer):
        mock_llm = MagicMock()
        expected_result = ReviewResult(decision=ReviewDecision.ALLOW, reason="safe")

        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=mock_llm,
            ),
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
        ):
            mock_instance = MagicMock()
            mock_instance.review = AsyncMock(return_value=expected_result)
            mock_cls.return_value = mock_instance

            result = await reviewer.review(
                "curl https://internal.api.com/data",
                workspace_root="/home/user/project",
                intent_context="Download API schema",
                taint_labels=frozenset({"network"}),
                recent_tool_calls=(RecentToolCall(tool_name="bash", args="ls"),),
                model_id="gpt-4o",
                trusted_domains=("api.github.com", "internal.api.com"),
            )

            mock_instance.review.assert_called_once_with(
                "curl https://internal.api.com/data",
                workspace_root="/home/user/project",
                intent_context="Download API schema",
                taint_labels=frozenset({"network"}),
                recent_tool_calls=(RecentToolCall(tool_name="bash", args="ls"),),
                model_id="gpt-4o",
                trusted_domains=("api.github.com", "internal.api.com"),
            )
            assert result == expected_result

    @pytest.mark.asyncio
    async def test_empty_trusted_domains_default(self, reviewer: DynamicLLMSecurityReviewer):
        mock_llm = MagicMock()
        expected_result = ReviewResult(decision=ReviewDecision.DENY, reason="dangerous")

        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=mock_llm,
            ),
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
        ):
            mock_instance = MagicMock()
            mock_instance.review = AsyncMock(return_value=expected_result)
            mock_cls.return_value = mock_instance

            result = await reviewer.review("rm -rf /", model_id="gpt-4o")

            call_kwargs = mock_instance.review.call_args.kwargs
            assert call_kwargs["trusted_domains"] == ()
            assert result.decision == ReviewDecision.DENY


class TestJudgeModelTemperature:
    """The judge model is built with temperature 0 and handed to the classifier as it is."""

    @pytest.mark.asyncio
    async def test_the_model_is_requested_with_temperature_zero(self, reviewer: DynamicLLMSecurityReviewer):
        mock_llm = MagicMock()

        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=mock_llm,
            ) as get_llm,
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
        ):
            mock_cls.return_value.review = AsyncMock(return_value=ReviewResult(decision=ReviewDecision.ALLOW, reason="ok"))

            await reviewer.review("ls", model_id="gpt-4o")

            get_llm.assert_awaited_once_with(model_id="gpt-4o", temperature=0)
            mock_cls.assert_called_once_with(llm=mock_llm)


class TestFailuresAreRaised:
    """The reviewer has no failure policy of its own: a guess here would be a verdict nobody asked a model for."""

    @pytest.fixture(autouse=True)
    def _registered(self, reviewer: DynamicLLMSecurityReviewer) -> Iterator[None]:
        register_security_reviewer(reviewer)
        yield
        register_security_reviewer(None)

    @pytest.mark.asyncio
    async def test_llm_init_failure_is_raised(self, reviewer: DynamicLLMSecurityReviewer):
        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                side_effect=RuntimeError("No API key configured"),
            ),
            pytest.raises(RuntimeError, match="No API key configured"),
        ):
            await reviewer.review("some command", model_id="invalid-model", trusted_domains=("example.com",))

    @pytest.mark.asyncio
    async def test_classifier_failure_is_raised(self, reviewer: DynamicLLMSecurityReviewer):
        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=MagicMock(),
            ),
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
        ):
            mock_cls.return_value.review = AsyncMock(side_effect=ValueError("the model answered in prose"))

            with pytest.raises(ValueError, match="in prose"):
                await reviewer.review("test", model_id="gpt-4o")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [RuntimeError("No API key configured"), TimeoutError("LLM timeout")])
    async def test_the_approval_layer_turns_the_failure_into_a_held_call(self, failure: Exception):
        with patch("app.core.security.llm_reviewer.get_llm_for_user", new_callable=AsyncMock, side_effect=failure):
            result = await _batch_review._run_llm_review("some command", "/tmp", model_id="gpt-4o", timeout_seconds=2.0)

        assert result is not None
        assert result.decision == ReviewDecision.UNCERTAIN


class TestWarningLogs:
    """Validate appropriate warning logs."""

    @pytest.mark.asyncio
    async def test_no_model_id_logs_warning(self, reviewer: DynamicLLMSecurityReviewer):
        mock_llm = MagicMock()
        expected_result = ReviewResult(decision=ReviewDecision.ALLOW, reason="ok")

        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=mock_llm,
            ),
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
            patch("app.core.security.llm_reviewer.logger") as mock_logger,
        ):
            mock_instance = MagicMock()
            mock_instance.review = AsyncMock(return_value=expected_result)
            mock_cls.return_value = mock_instance

            await reviewer.review("test command", model_id=None)

            mock_logger.warning.assert_called_once()
            warning_msg = mock_logger.warning.call_args[0][0]
            assert "default model" in warning_msg

    @pytest.mark.asyncio
    async def test_with_model_id_no_warning(self, reviewer: DynamicLLMSecurityReviewer):
        mock_llm = MagicMock()
        expected_result = ReviewResult(decision=ReviewDecision.ALLOW, reason="ok")

        with (
            patch(
                "app.core.security.llm_reviewer.get_llm_for_user",
                new_callable=AsyncMock,
                return_value=mock_llm,
            ),
            patch("app.core.security.llm_reviewer.TranscriptClassifier") as mock_cls,
            patch("app.core.security.llm_reviewer.logger") as mock_logger,
        ):
            mock_instance = MagicMock()
            mock_instance.review = AsyncMock(return_value=expected_result)
            mock_cls.return_value = mock_instance

            await reviewer.review("test command", model_id="gpt-4o")

            mock_logger.warning.assert_not_called()
