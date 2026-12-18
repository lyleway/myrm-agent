"""The browser inspector payload: refs with their boxes, the viewport they were measured in and the page shown."""

from __future__ import annotations

from types import MappingProxyType
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult
from myrm_agent_harness.toolkits.browser.session.view_update_payload import (
    build_browser_view_update_data,
    capture_browser_view_update_data,
    refs_data_from_ref_map,
    resolve_viewport_from_refs,
)
from myrm_agent_harness.toolkits.browser.snapshot import BBox, RefInfo, SnapshotMeta
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import ATTACHED_BUDGET_S

_BOX = BBox(
    x=10,
    y=60,
    width=100,
    height=40,
    centerX=60,
    centerY=80,
    viewport_x=10,
    viewport_y=20,
    viewport_width=1440,
    viewport_height=900,
)
_BOXED = RefInfo(role="button", name="Go", bbox=_BOX, position="top-left")
_BARE = RefInfo(role="link", name="Home")
_SESSION_CLASS = "myrm_agent_harness.toolkits.browser.session.browser_session.BrowserSession"


class TestRefsData:
    def test_a_ref_with_a_box_carries_all_of_its_numbers(self) -> None:
        data = refs_data_from_ref_map({"e1": _BOXED})

        assert data == {
            "e1": {
                "role": "button",
                "name": "Go",
                "position": "top-left",
                "bbox": {
                    "x": 10,
                    "y": 60,
                    "width": 100,
                    "height": 40,
                    "centerX": 60,
                    "centerY": 80,
                    "viewport_x": 10,
                    "viewport_y": 20,
                    "viewport_width": 1440,
                    "viewport_height": 900,
                },
            }
        }

    def test_a_ref_without_a_box_has_none(self) -> None:
        assert refs_data_from_ref_map({"e2": _BARE})["e2"] == {
            "role": "link",
            "name": "Home",
            "position": None,
            "bbox": None,
        }


class TestViewport:
    def test_the_viewport_is_the_one_the_boxes_were_measured_in(self) -> None:
        refs = refs_data_from_ref_map({"e1": _BARE, "e2": _BOXED})

        assert resolve_viewport_from_refs(refs) == (1440, 900)

    def test_without_a_box_the_default_applies(self) -> None:
        refs = refs_data_from_ref_map({"e1": _BARE})

        assert resolve_viewport_from_refs(refs) == (1280, 720)
        assert resolve_viewport_from_refs(refs, default_width=800, default_height=600) == (800, 600)

    def test_a_side_that_is_given_wins_and_the_other_is_derived(self) -> None:
        refs = refs_data_from_ref_map({"e2": _BOXED})

        data = build_browser_view_update_data(
            screenshot_base64="", refs_data=refs, page_url="u", page_title="t", viewport_width=500
        )

        assert (data["viewport_width"], data["viewport_height"]) == (500, 900)

    def test_a_screenshot_is_declared_a_jpeg_and_no_screenshot_has_no_type(self) -> None:
        shown = build_browser_view_update_data(screenshot_base64="abc", refs_data={}, page_url="u", page_title="t")
        blank = build_browser_view_update_data(screenshot_base64="", refs_data={}, page_url="u", page_title="t")

        assert (shown["mime_type"], blank["mime_type"]) == ("image/jpeg", "")
        assert (shown["viewport_width"], shown["viewport_height"]) == (1280, 720)


class _Page:
    def __init__(self, url: str, title: str | Exception) -> None:
        self.url = url
        self._title = title

    async def title(self) -> str:
        if isinstance(self._title, Exception):
            raise self._title
        return self._title


class _Tabs:
    def __init__(self, page: _Page | None) -> None:
        self._page = page

    def get_active_page(self) -> _Page | None:
        return self._page


class _Session:
    """What the payload builder asks of a session: a snapshot, a screenshot and the active tab."""

    def __init__(self, page: _Page | None) -> None:
        self._tab_controller = _Tabs(page)
        self.snapshot = AsyncMock(
            return_value=SnapshotResult(
                aria_tree="tree",
                refs=MappingProxyType({"e1": _BOXED}),
                meta=SnapshotMeta(ref_count=1, estimated_tokens=1),
                is_incremental=False,
            )
        )
        self.extract_screenshot = AsyncMock(return_value="img")


class TestCapture:
    async def test_the_payload_shows_the_page_the_screenshot_was_taken_of(self) -> None:
        session = _Session(_Page("https://example.test/a", "Example"))

        with patch(_SESSION_CLASS, _Session):
            data = await capture_browser_view_update_data(session)

        assert (data["page_url"], data["page_title"], data["screenshot_base64"]) == (
            "https://example.test/a",
            "Example",
            "img",
        )
        assert (data["viewport_width"], data["viewport_height"]) == (1440, 900)
        refs = data["refs"]
        assert isinstance(refs, dict)
        assert set(refs) == {"e1"}
        assert session.snapshot.await_args is not None
        assert session.snapshot.await_args.kwargs["publish_inspector_view"] is False

    async def test_the_picture_is_asked_for_with_the_budget_of_an_image_that_rides_along(self) -> None:
        session = _Session(_Page("https://example.test/a", "Example"))

        with patch(_SESSION_CLASS, _Session):
            await capture_browser_view_update_data(session)

        session.extract_screenshot.assert_awaited_once_with(scale=1.0, budget_s=ATTACHED_BUDGET_S)

    async def test_a_snapshot_the_caller_has_is_not_taken_again(self) -> None:
        session = _Session(_Page("https://example.test/a", "Example"))
        result = session.snapshot.return_value

        with patch(_SESSION_CLASS, _Session):
            await capture_browser_view_update_data(session, snapshot_result=result)

        session.snapshot.assert_not_awaited()

    async def test_a_title_that_cannot_be_read_leaves_the_url_that_was(self) -> None:
        session = _Session(_Page("https://example.test/a", RuntimeError("page closed")))

        with patch(_SESSION_CLASS, _Session):
            data = await capture_browser_view_update_data(session)

        assert (data["page_url"], data["page_title"]) == ("https://example.test/a", "")

    async def test_a_session_without_an_active_page_shows_no_page(self) -> None:
        session = _Session(None)

        with patch(_SESSION_CLASS, _Session):
            data = await capture_browser_view_update_data(session)

        assert (data["page_url"], data["page_title"]) == ("", "")

    async def test_only_a_browser_session_can_be_captured(self) -> None:
        with pytest.raises(TypeError, match="session must be BrowserSession"):
            await capture_browser_view_update_data(object())
