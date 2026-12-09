"""Tests for R9: second-tier criteria candidates and baseline quantification (evidence-first)."""

from __future__ import annotations

from app.services.risk.second_tier_criteria import (
    SECOND_TIER_CATEGORIES,
    TierCriteriaCandidate,
    evaluate_criteria,
    quantify_baseline,
)


class TestTierCandidates:
    def test_two_categories_defined(self) -> None:
        assert len(SECOND_TIER_CATEGORIES) == 2
        names = {c.name for c in SECOND_TIER_CATEGORIES}
        assert "health_diagnosis" in names
        assert "personal_finance_details" in names

    def test_each_has_false_positive_example(self) -> None:
        """Every candidate must document a known false positive — the evidence-first discipline."""
        for c in SECOND_TIER_CATEGORIES:
            assert c.false_positive_example, f"{c.name} missing false positive example"
            assert len(c.false_positive_example) > 20  # not a stub


class TestEvaluateCriteria:
    def _candidate(self) -> TierCriteriaCandidate:
        return SECOND_TIER_CATEGORIES[0]

    def test_passes_when_no_false_positive(self) -> None:
        assert evaluate_criteria(self._candidate(), ["this is about cooking recipes"]) is True

    def test_fails_on_false_positive(self) -> None:
        """The pattern hint 'diagnosed with' matches a research summary — evidence gate fails."""
        assert evaluate_criteria(self._candidate(), ["she was diagnosed with flu last week"]) is False


class TestQuantifyBaseline:
    def test_empty_data(self) -> None:
        result = quantify_baseline(outbound_messages=[], risk_matches=[])
        assert result["total_outbound"] == 0.0
        assert result["false_block_rate"] == 0.0

    def test_counts_matches(self) -> None:
        result = quantify_baseline(
            outbound_messages=["hello world", "my salary is 50000", "random text"],
            risk_matches=["credential: api_key in url", "credential: token in header"],
        )
        assert result["total_outbound"] == 3.0
        assert result["credential_matches"] == 2.0
        assert result["second_tier_matches"] >= 1.0  # 'salary' appears
        assert 0 < result["false_block_rate"] < 1  # non-trivial rate

    def test_no_second_tier_in_clean_data(self) -> None:
        result = quantify_baseline(
            outbound_messages=["meeting at 3pm", "project update attached"],
            risk_matches=["credential: token"],
        )
        assert result["second_tier_matches"] == 0.0
        assert result["false_block_rate"] == 0.0