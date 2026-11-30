"""The tip that tells the model how to make a large snapshot cheaper.

A region (`selector`) and `compact` shrink the text; `scope` only decides which elements get a ref, so it is never
offered as a way to save tokens.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.session.snapshot_suggestion import generate_snapshot_suggestion


def _tip(ref_count: int, estimated_tokens: int, *, compact: bool = False, selector: str = "") -> str:
    return generate_snapshot_suggestion(
        ref_count=ref_count, estimated_tokens=estimated_tokens, current_compact=compact, current_selector=selector
    )


class TestLargePage:
    def test_a_large_page_without_a_region_points_to_browser_inspect_and_compact(self) -> None:
        tip = _tip(500, 3000)

        assert "browser_inspect()" in tip
        assert "Quick fix: compact=True" in tip
        assert "3000 tokens" in tip

    def test_the_tip_states_the_mechanism_and_promises_no_saving(self) -> None:
        assert "%" not in _tip(500, 3000)
        assert "%" not in _tip(250, 1500)

    def test_browser_inspect_comes_before_compact_when_both_apply(self) -> None:
        tip = _tip(300, 3000)

        assert "browser_inspect()" in tip

    def test_a_page_already_read_through_a_region_is_not_sent_to_browser_inspect(self) -> None:
        assert "browser_inspect()" not in _tip(300, 3000, selector="main")


class TestManyRefs:
    def test_many_refs_without_compact_point_to_compact(self) -> None:
        tip = _tip(250, 1500)

        assert "compact=True" in tip
        assert "fewer tokens" in tip

    def test_a_region_does_not_silence_the_compact_tip(self) -> None:
        assert "compact=True" in _tip(500, 1200, selector="main")

    def test_nothing_is_suggested_once_compact_is_on(self) -> None:
        assert _tip(500, 1200, compact=True, selector="main") == ""


@pytest.mark.parametrize(
    ("ref_count", "estimated_tokens", "compact", "selector"),
    [(500, 3000, False, ""), (250, 1500, False, ""), (300, 3000, False, "main")],
)
def test_scope_is_never_offered_as_a_way_to_save_tokens(
    ref_count: int, estimated_tokens: int, compact: bool, selector: str
) -> None:
    assert "scope" not in _tip(ref_count, estimated_tokens, compact=compact, selector=selector)


class TestThresholds:
    def test_a_small_page_gets_no_tip(self) -> None:
        assert _tip(50, 500) == ""

    def test_the_thresholds_themselves_do_not_trigger(self) -> None:
        assert _tip(200, 2000) == ""

    def test_one_step_past_the_thresholds_does(self) -> None:
        assert "browser_inspect()" in _tip(201, 2001)
