"""The snapshot diff compares lines as rendered: a ref is the browser's own handle, so a new ref is a new element."""

from __future__ import annotations

from myrm_agent_harness.toolkits.browser.session.snapshot_diff import SnapshotDiffEngine
from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo


def _diff_text(
    previous: str, current: str, *, previous_refs: dict[str, RefInfo], current_refs: dict[str, RefInfo]
) -> str:
    engine = SnapshotDiffEngine()
    engine.update_baseline(previous, previous_refs)
    return engine.compute_diff(current, current_refs, max_tokens=0, chars_per_token=4).diff_text


def test_a_changed_name_is_reported_as_removed_and_added() -> None:
    text = _diff_text(
        '- button "Old" [ref=e1]',
        '- button "New" [ref=e1]',
        previous_refs={"e1": RefInfo(role="button", name="Old")},
        current_refs={"e1": RefInfo(role="button", name="New")},
    )

    assert "--- Snapshot diff ---" in text
    assert '- - button "Old" [ref=e1]' in text
    assert '+ - button "New" [ref=e1]' in text


def test_the_same_element_keeps_its_line_when_only_a_neighbour_changes() -> None:
    previous = '- button "Submit" [ref=e1]\n- link "Home" [ref=e2]\n- textbox "Search" [ref=e3]'
    current = '- button "Submit" [ref=e1]\n- link "About" [ref=e2]\n- textbox "Search" [ref=e3]'
    refs = {
        "e1": RefInfo(role="button", name="Submit"),
        "e3": RefInfo(role="textbox", name="Search"),
    }

    text = _diff_text(
        previous,
        current,
        previous_refs={**refs, "e2": RefInfo(role="link", name="Home")},
        current_refs={**refs, "e2": RefInfo(role="link", name="About")},
    )

    assert '  - button "Submit" [ref=e1]' in text
    assert '- - link "Home" [ref=e2]' in text
    assert '+ - link "About" [ref=e2]' in text
    assert '  - textbox "Search" [ref=e3]' in text


def test_a_re_created_element_is_reported_with_its_new_ref() -> None:
    """The model has to learn the new ref, so a changed ref is a changed line, never folded as unchanged."""
    text = _diff_text(
        '- button "Submit" [ref=e1]',
        '- button "Submit" [ref=e9]',
        previous_refs={"e1": RefInfo(role="button", name="Submit")},
        current_refs={"e9": RefInfo(role="button", name="Submit")},
    )

    assert '- - button "Submit" [ref=e1]' in text
    assert '+ - button "Submit" [ref=e9]' in text


def test_an_iframe_ref_is_compared_like_any_other() -> None:
    previous = '- iframe [ref=e2]:\n  - button "Pay" [ref=f1e1]'
    current = '- iframe [ref=e2]:\n  - button "Pay now" [ref=f1e1]'

    text = _diff_text(
        previous,
        current,
        previous_refs={"f1e1": RefInfo(role="button", name="Pay")},
        current_refs={"f1e1": RefInfo(role="button", name="Pay now")},
    )

    assert '+   - button "Pay now" [ref=f1e1]' in text
