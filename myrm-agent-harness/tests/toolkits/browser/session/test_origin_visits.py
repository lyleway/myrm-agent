"""Unit tests for the origin visit log of a browser context."""

from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.session.origin_visits import (
    OriginVisitLog,
    origin_visit_log,
    track_origin_visits,
)

_ORIGIN = "https://example.com"


def _navigate(log: OriginVisitLog, frame: MagicMock) -> None:
    """Deliver a framenavigated event for *frame* to a page the log watches."""
    page = MagicMock()
    log.watch_page(page)
    assert page.on.call_args.args[0] == "framenavigated"
    page.on.call_args.args[1](frame)


def test_note_and_forget_move_an_origin_in_and_out_of_the_log() -> None:
    log = OriginVisitLog()
    assert _ORIGIN not in log

    log.note(_ORIGIN)
    assert _ORIGIN in log

    log.forget(_ORIGIN)
    assert _ORIGIN not in log
    log.forget("https://never-visited.example")


@pytest.mark.parametrize(
    ("parent_frame", "url", "origin", "logged"),
    [
        (None, "https://example.com/app?tab=1", "https://example.com", True),
        (None, "http://127.0.0.1:8080/", "http://127.0.0.1:8080", True),
        (MagicMock(), "https://ads.example/frame", "https://ads.example", False),
        (None, "about:blank", None, False),
    ],
    ids=["top-level-https", "top-level-loopback", "iframe", "about-blank"],
)
def test_only_top_level_documents_of_a_web_origin_are_logged(
    parent_frame: MagicMock | None, url: str, origin: str | None, logged: bool
) -> None:
    log = OriginVisitLog()
    _navigate(log, MagicMock(parent_frame=parent_frame, url=url))

    assert (origin is not None and origin in log) is logged


@pytest.mark.parametrize(
    ("url", "noted"),
    [
        ("https://example.com/app", ["https://example.com"]),
        ("chrome-error://chromewebdata/", []),
        ("about:blank", []),
    ],
    ids=["committed-web-document", "failed-navigation", "about-blank"],
)
def test_a_document_committed_before_the_page_is_watched_is_noted_from_its_url(url: str, noted: list[str]) -> None:
    """A popup opened straight at its URL can commit before the page event reaches the log, so no event reports it."""
    log = OriginVisitLog()
    page = MagicMock(main_frame=MagicMock(parent_frame=None, url=url))

    with patch.object(log, "note") as note:
        log.watch_page(page)

    assert [call.args[0] for call in note.call_args_list] == noted


def test_track_origin_visits_watches_each_page_the_context_opens() -> None:
    context = MagicMock()

    track_origin_visits(context)

    event, watch_page = context.on.call_args.args
    assert event == "page"
    log = origin_visit_log(context)
    assert watch_page.__self__ is log


def test_tracking_a_context_twice_is_refused_so_no_page_loses_its_log() -> None:
    context = MagicMock()
    track_origin_visits(context)

    with pytest.raises(RuntimeError, match="already tracked"):
        track_origin_visits(context)


def test_origin_visit_log_refuses_a_context_the_pool_did_not_create() -> None:
    with pytest.raises(RuntimeError, match="browser pool"):
        origin_visit_log(MagicMock())
