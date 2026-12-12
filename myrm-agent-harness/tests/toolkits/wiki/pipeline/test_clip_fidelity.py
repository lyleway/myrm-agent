"""Clip fidelity judgement: shape fixtures, threshold boundaries, row definitions."""

from __future__ import annotations

import time

import pytest

from myrm_agent_harness.toolkits.wiki.pipeline.ingress.clip_fidelity import (
    NAVIGATION_LINK_SHARE_FLOOR,
    NAVIGATION_RETENTION_CEILING,
    ClipEvaluation,
    evaluate_clip_markdown,
)
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import _html_to_markdown
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import ClipRejectReason
from tests.toolkits.wiki.pipeline.clip_page_shapes import (
    PAGE_URL,
    article_html,
    docs_home_html,
    function_manual_html,
    link_directory_html,
    portal_html,
    shell_html,
    zh_article_html,
)


def _link_rows(count: int) -> str:
    return "\n".join(f"- [Entry {i:04d}](https://example.com/entry/{i:04d})" for i in range(count))


def _body_row(index: int) -> str:
    """A 74-char prose row whose middle (the retention probe) is unique per index."""
    return f"{'lead ' * 6}token-{index:04d}-end {'tail ' * 6}".strip()


def _body_rows(indexes: range) -> list[str]:
    return [_body_row(i) for i in indexes]


def _page(*, links: int, body: range) -> str:
    return _link_rows(links) + "\n\n" + "\n\n".join(_body_rows(body)) + "\n"


def _fit_keeping(body: range) -> str:
    return "\n\n".join(_body_rows(body)) if len(body) else ""


# --- shape fixtures: the page kinds the thresholds were drawn from --------------------------------------------------


def test_portal_page_pruned_to_nothing_is_navigation_only() -> None:
    raw = _page(links=25, body=range(6))

    verdict = evaluate_clip_markdown(raw, "")

    assert 0.57 <= verdict.link_share <= 0.78
    assert verdict.retention == 0.0
    assert verdict.rejected is ClipRejectReason.NAVIGATION_ONLY


def test_portal_page_with_a_sliver_of_fit_is_still_navigation_only() -> None:
    raw = _page(links=40, body=range(20))

    verdict = evaluate_clip_markdown(raw, _fit_keeping(range(1)))

    assert verdict.link_share >= NAVIGATION_LINK_SHARE_FLOOR
    assert verdict.retention == pytest.approx(0.05)
    assert verdict.rejected is ClipRejectReason.NAVIGATION_ONLY


def test_function_manual_page_half_links_high_retention_passes() -> None:
    raw = _page(links=22, body=range(15))

    verdict = evaluate_clip_markdown(raw, _fit_keeping(range(14)))

    assert 0.5 <= verdict.link_share < 0.55
    assert verdict.retention == pytest.approx(14 / 15)
    assert verdict.rejected is None


def test_docs_home_page_mostly_links_full_retention_passes() -> None:
    raw = _page(links=19, body=range(4))

    verdict = evaluate_clip_markdown(raw, _fit_keeping(range(4)))

    assert 0.75 <= verdict.link_share < 0.8
    assert verdict.retention == 1.0
    assert verdict.rejected is None


@pytest.mark.parametrize("raw", ["", "   ", "\n\t \n\n", "\u3000\u00a0\n"])
@pytest.mark.parametrize("fit", [None, "", "anything"])
def test_blank_page_is_empty_body_whatever_the_fit(raw: str, fit: str | None) -> None:
    verdict = evaluate_clip_markdown(raw, fit)

    assert verdict.rejected is ClipRejectReason.EMPTY_BODY
    assert verdict.link_share == 0.0
    assert verdict.retention is None


def test_page_without_body_rows_has_no_retention_and_is_kept() -> None:
    raw = _link_rows(30)

    for fit in ("", raw):
        verdict = evaluate_clip_markdown(raw, fit)
        assert verdict.retention is None
        assert verdict.link_share == 1.0
        assert verdict.rejected is None


def test_unpruned_link_directory_is_kept_but_the_same_page_pruned_to_nothing_is_not() -> None:
    raw = _page(links=300, body=range(3))

    unpruned = evaluate_clip_markdown(raw, None)
    pruned_to_nothing = evaluate_clip_markdown(raw, "")

    assert unpruned.retention is None
    assert unpruned.rejected is None
    assert unpruned.link_share == pytest.approx(pruned_to_nothing.link_share)
    assert pruned_to_nothing.retention == 0.0
    assert pruned_to_nothing.rejected is ClipRejectReason.NAVIGATION_ONLY


def test_prose_page_pruned_to_nothing_is_kept_because_it_is_not_link_heavy() -> None:
    raw = _page(links=2, body=range(12))

    verdict = evaluate_clip_markdown(raw, "")

    assert verdict.retention == 0.0
    assert verdict.link_share < NAVIGATION_LINK_SHARE_FLOOR
    assert verdict.rejected is None


# --- the same shapes as HTML, through the real converter and pruner -------------------------------------------------
# These lock the thresholds against the converter and the pruner: if either changes its output enough to flip a
# verdict below, the thresholds must be re-measured in the same commit.


def _judge_html(html: str) -> tuple[str, str | None, ClipEvaluation]:
    raw, fit = _html_to_markdown(html, base_url=PAGE_URL, full_page=True)
    return raw, fit, evaluate_clip_markdown(raw, fit)


def test_portal_html_is_navigation_only() -> None:
    _, fit, verdict = _judge_html(portal_html())

    assert fit is not None
    assert 0.57 <= verdict.link_share <= 0.78
    assert verdict.retention == 0.0
    assert verdict.rejected is ClipRejectReason.NAVIGATION_ONLY


def test_function_manual_html_half_links_passes() -> None:
    _, _, verdict = _judge_html(function_manual_html())

    assert 0.5 <= verdict.link_share < 0.55
    assert verdict.retention is not None
    assert verdict.retention >= 0.9
    assert verdict.rejected is None


def test_docs_home_html_mostly_links_passes() -> None:
    _, _, verdict = _judge_html(docs_home_html())

    assert 0.7 <= verdict.link_share < 0.8
    assert verdict.retention == 1.0
    assert verdict.rejected is None


def test_zh_article_html_under_a_long_menu_keeps_its_prose_and_passes() -> None:
    raw, fit, verdict = _judge_html(zh_article_html())

    assert fit is not None
    assert verdict.link_share >= NAVIGATION_LINK_SHARE_FLOOR
    assert verdict.retention == 1.0
    assert verdict.rejected is None
    assert "频道 3" in raw
    assert "频道 3" not in fit
    assert "第0段" in fit


def test_link_directory_html_has_no_retention_and_passes() -> None:
    _, _, verdict = _judge_html(link_directory_html())

    assert verdict.link_share >= 0.9
    assert verdict.retention is None
    assert verdict.rejected is None


def test_shell_html_is_empty_body() -> None:
    raw, _, verdict = _judge_html(shell_html())

    assert raw == ""
    assert verdict.rejected is ClipRejectReason.EMPTY_BODY


def test_article_html_passes_and_pruning_drops_what_the_raw_text_keeps() -> None:
    raw, fit, verdict = _judge_html(article_html())

    assert verdict.rejected is None
    assert verdict.retention == 1.0
    assert fit is not None
    assert "Nav 3" in raw
    assert "Nav 3" not in fit


# --- threshold boundaries -------------------------------------------------------------------------------------------


def test_thresholds_are_the_measured_ones() -> None:
    assert NAVIGATION_RETENTION_CEILING == 0.10
    assert NAVIGATION_LINK_SHARE_FLOOR == 0.5


@pytest.mark.parametrize(
    ("body_count", "kept", "rejected"),
    [
        (10, 0, True),
        (100, 9, True),
        (10, 1, False),
        (100, 10, False),
    ],
)
def test_retention_ceiling_boundary_is_exclusive(body_count: int, kept: int, rejected: bool) -> None:
    raw = _page(links=300, body=range(body_count))

    verdict = evaluate_clip_markdown(raw, _fit_keeping(range(kept)))

    assert verdict.retention == pytest.approx(kept / body_count)
    assert verdict.link_share >= NAVIGATION_LINK_SHARE_FLOOR
    assert (verdict.rejected is ClipRejectReason.NAVIGATION_ONLY) is rejected


def _half_link_page(*, body_chars: int) -> str:
    """One 60-char link row and one body row of ``body_chars`` chars (no spaces, so chars == non-whitespace)."""
    return f"[{'a' * 55}](u)\n{'b' * body_chars}\n"


def test_link_share_floor_boundary_is_inclusive() -> None:
    at_floor = evaluate_clip_markdown(_half_link_page(body_chars=60), "")
    just_below = evaluate_clip_markdown(_half_link_page(body_chars=61), "")

    assert at_floor.link_share == 0.5
    assert at_floor.rejected is ClipRejectReason.NAVIGATION_ONLY
    assert just_below.link_share == pytest.approx(60 / 121)
    assert just_below.link_share < NAVIGATION_LINK_SHARE_FLOOR
    assert just_below.rejected is None


# --- row definitions ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "row",
    ["[a](u)", "- [a](u)", "* [a](u)", "+ [a](u)", "1. [a](u)", "12) [a](u)", "   - [a](https://x.test/p)   ", "[](u)"],
)
def test_single_link_rows_count_as_links(row: str) -> None:
    assert evaluate_clip_markdown(row, None).link_share == 1.0


@pytest.mark.parametrize(
    "row",
    [
        "[a](u) trailing words",
        "leading [a](u)",
        "![a](u)",
        "[a](u) [b](v)",
        "> [a](u)",
        "[a] (u)",
        "[a](u",
        "plain text",
    ],
)
def test_other_rows_do_not_count_as_links(row: str) -> None:
    assert evaluate_clip_markdown(row, None).link_share == 0.0


def test_link_share_counts_non_whitespace_characters_only() -> None:
    raw = "[ab](u)\n\n   \nxx  yy\n"

    assert evaluate_clip_markdown(raw, None).link_share == pytest.approx(7 / 11)
    assert evaluate_clip_markdown("", None).link_share == 0.0


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("x" * 59, None),
        ("x" * 60, 0.0),
        (f"   {'x' * 59}\t ", None),
        (f"[{'a' * 100}](u)", None),
        (f"- [{'a' * 100}](u)", None),
        ("", None),
    ],
)
def test_body_rows_are_prose_sized_non_link_rows(raw: str, expected: float | None) -> None:
    assert evaluate_clip_markdown(raw, "").retention == expected


def test_retention_reads_the_middle_of_each_row_not_its_edges() -> None:
    row = _body_row(7)
    middle = len(row) // 2
    probe = row[middle - 15 : middle + 15]

    assert evaluate_clip_markdown(row, probe).retention == 1.0
    assert evaluate_clip_markdown(row, row[:30]).retention == 0.0
    assert evaluate_clip_markdown(row, row[-30:]).retention == 0.0


def test_retention_is_undefined_without_a_pruned_text() -> None:
    assert evaluate_clip_markdown(_body_row(1), None).retention is None
    assert evaluate_clip_markdown(_body_row(1), "").retention == 0.0


def test_retention_ignores_where_in_fit_the_row_survives() -> None:
    raw = "\n\n".join(_body_rows(range(4)))
    scrambled = "\n".join(reversed(_body_rows(range(4))))

    assert evaluate_clip_markdown(raw, scrambled).retention == 1.0


# --- cost -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "[" * 200_000,
        "[a](" + "x" * 200_000,
        "- " + " " * 200_000 + "x",
        "[a](u)" + " " * 200_000 + "x",
        "1" * 200_000,
    ],
)
def test_adversarial_single_lines_are_judged_in_linear_time(raw: str) -> None:
    started = time.perf_counter()
    evaluate_clip_markdown(raw, "")
    elapsed = time.perf_counter() - started

    assert elapsed < 1.0
