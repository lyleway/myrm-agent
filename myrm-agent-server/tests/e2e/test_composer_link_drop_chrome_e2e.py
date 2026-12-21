"""Chrome E2E: a link dragged onto the composer is cited as a ``url`` reference, and every other drag still lands where it belongs.

Real browser, real page, trusted drag events (``Input.dispatchDragEvent``) carrying the data Chromium builds for each kind of drag:
the drop zones of the composer are judged on what the browser withholds before the drop and on what it does with an event nobody
took, which an event built inside the page cannot show. The page keeps a capture-phase audit of every drag event it receives with
the verdict of its handlers, so "the page took it" is read off the event and not guessed from the result. No model is called.

- a link dropped on the composer: the link overlay shows while it hovers, the drop is taken (the browser opens no tab), the chat
  store holds one ``url`` reference whose chip names host and path, and no address is typed into the text box
- a picture dropped on its own (only its address, no file bytes): the same, with the address of the picture
- a text dropped on the text box is typed there by the browser: the page leaves it alone, shows no overlay and adds no reference
- an address dropped as plain text is typed there the same way, and typing it makes the box ask whether to cite it
- a text dragged over the composer where nothing takes text shows no overlay and leaves again, a file drag after it still shows
  its overlay and takes it away on leaving (the text drag left no count behind), and a text dropped there is refused: the page
  cancels it and the browser delivers no drop
- a file dropped on the composer is still attached

``test_composer_drop_running_turn_chrome_e2e`` drops a link and a file on the composer while a turn runs.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_composer_link_drop_chrome_e2e.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support.chrome_composer_drop_page import (
    ARTICLE,
    ARTICLE_LABEL,
    FILE_OVERLAY,
    LINK_OVERLAY,
    assert_one_reference,
    assert_refused,
    assert_taken,
    attached_js,
    composer_page,
    drag,
    of_kind,
    only_drop,
    state_is,
    text_shown,
    wait_until,
)
from tests.support.chrome_drag_drop import TrustedDrag, bare_image_drag, file_drag, link_drag, text_drag
from tests.support.chrome_workspace_files import locale_labels

_PICTURE = "https://example.com/img/diagram.png"
_PICTURE_LABEL = "example.com/img/diagram.png"

# The title of the dialog the box opens to ask whether a typed address should be cited.
_LINK_ASKED = locale_labels("chat", "linkDetected")


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_link_dropped_on_the_composer_becomes_a_url_chip_and_is_not_typed_into_the_box() -> None:
    with composer_page() as (client, page, cdp, spots):
        records = drag(client, page, cdp, link_drag(ARTICLE, title="A guide"), spots.box, overlay=LINK_OVERLAY)

        assert_taken(records)
        # The browser is told this drag may become a link, so the cursor says so.
        assert of_kind(records, "dragover")[-1].drop_effect == "link", records
        assert_one_reference(wait_until(client, page, state_is("state.references.length === 1")), ARTICLE, ARTICLE_LABEL)
        wait_until(client, page, text_shown(LINK_OVERLAY, shown=False), timeout_sec=15.0)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_picture_dropped_on_its_own_becomes_a_url_chip_of_its_address() -> None:
    with composer_page() as (client, page, cdp, spots):
        records = drag(client, page, cdp, bare_image_drag(_PICTURE), spots.card_padding, overlay=LINK_OVERLAY)

        assert_taken(records)
        assert_one_reference(wait_until(client, page, state_is("state.references.length === 1")), _PICTURE, _PICTURE_LABEL)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_text_dropped_on_the_text_box_is_left_to_the_browser_and_cites_nothing() -> None:
    words = "words dragged out of another page"
    with composer_page() as (client, page, cdp, spots):
        records = drag(client, page, cdp, text_drag(words), spots.box, overlay=None)

        # Nobody in the page takes a text: the browser types it into the box, which it only does for a drop nobody cancelled.
        assert not only_drop(records).default_prevented, records
        state = wait_until(client, page, state_is("state.text.length > 0"))
        assert state["text"] == words and state["references"] == [], state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_an_address_dropped_as_plain_text_is_typed_by_the_browser_which_then_asks_whether_to_cite_it() -> None:
    with composer_page() as (client, page, cdp, spots):
        records = drag(client, page, cdp, text_drag(ARTICLE), spots.box, overlay=None)

        # Only a link dragged out of a page is cited by the drop itself: an address that arrives as plain text is the browser's to type.
        assert not only_drop(records).default_prevented, records
        state = wait_until(client, page, state_is("state.text.length > 0"))
        assert state["text"] == ARTICLE and state["references"] == [], state
        # Typing an address makes the box ask whether to cite it, however the address got there.
        wait_until(client, page, text_shown(_LINK_ASKED, shown=True), timeout_sec=15.0)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_text_dragged_over_the_composer_where_nothing_takes_it_is_cancelled_and_leaves_the_file_overlay_working(
    tmp_path: Path,
) -> None:
    note = tmp_path / "overlay-note.txt"
    note.write_text("note\n", encoding="utf-8")
    with composer_page() as (client, page, cdp, spots):
        # A text hovers over the card and leaves: no zone takes it, so no overlay shows.
        stray = TrustedDrag(cdp, text_drag("stray words"))
        try:
            stray.enter(*spots.card_padding)
            stray.over(*spots.card_padding)
            wait_until(client, page, text_shown(LINK_OVERLAY + FILE_OVERLAY, shown=False), timeout_sec=15.0)
            stray.over(*spots.outside)
        finally:
            stray.cancel(*spots.outside)

        # A file drag after it shows its overlay and takes it away on leaving: the text drag left no count behind.
        trusted = TrustedDrag(cdp, file_drag(note))
        try:
            trusted.enter(*spots.box)
            wait_until(client, page, text_shown(FILE_OVERLAY, shown=True), timeout_sec=15.0)
            trusted.over(*spots.outside)
            wait_until(client, page, text_shown(FILE_OVERLAY, shown=False), timeout_sec=15.0)
        finally:
            trusted.cancel(*spots.outside)

        # A text dropped there is refused: nothing takes it, and the browser would otherwise act on the drop itself.
        assert_refused(drag(client, page, cdp, text_drag("stray words"), spots.card_padding, overlay=None))
        state = wait_until(client, page, state_is("true"))
        assert state["text"] == "" and state["references"] == [], state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_file_dropped_on_the_composer_is_attached(tmp_path: Path) -> None:
    note = tmp_path / "dropped-note.txt"
    note.write_text("a note dragged in from the desktop\n", encoding="utf-8")
    with composer_page() as (client, page, cdp, spots):
        records = drag(client, page, cdp, file_drag(note), spots.box, overlay=FILE_OVERLAY)

        assert_taken(records)
        wait_until(client, page, attached_js(note.name), timeout_sec=150.0)
        state = wait_until(client, page, state_is("true"))
        assert state["references"] == [], state
