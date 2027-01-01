"""TabController keeps the pages that record video, so their files can be named after the pages close.

A page without video is not kept, and close_all forgets the kept pages once the session has read them.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session.tab_controller import TabController
from tests.toolkits.browser._tab_controller_doubles import add_mock_tab, make_mock_page


def _controller(*pages: MagicMock) -> TabController:
    """A controller whose pool hands out `pages` in order, with no browser behind it."""
    pool = MagicMock()
    pool.release_page = AsyncMock()
    pool.acquire_page = AsyncMock(side_effect=[(page, "default") for page in pages])
    return TabController(pool, ContextType.CRAWL)


def _recording_page() -> MagicMock:
    page = make_mock_page()
    page.video = object()
    return page


@pytest.mark.asyncio
async def test_a_recording_tab_is_kept_after_it_closes() -> None:
    recording = _recording_page()
    tc = _controller(recording)
    tab_id = await tc.create_tab()

    await tc.close_tab(tab_id)

    assert tc.recording_pages() == [recording]


@pytest.mark.asyncio
async def test_a_tab_without_video_is_not_kept() -> None:
    tc = _controller(make_mock_page())

    await tc.create_tab()

    assert tc.recording_pages() == []


@pytest.mark.asyncio
async def test_a_recording_popup_is_kept_after_it_closes() -> None:
    tc = _controller()
    await add_mock_tab(tc)
    popup = _recording_page()

    await tc._on_popup(popup)
    await tc.close_tab(tc.get_active_tab_id())

    assert tc.recording_pages() == [popup]


@pytest.mark.asyncio
async def test_the_reported_page_is_the_tab_that_closed_last_not_the_one_opened_last() -> None:
    first, second = _recording_page(), _recording_page()
    tc = _controller(first, second)
    first_tab = await tc.create_tab()
    second_tab = await tc.create_tab()

    await tc.close_tab(second_tab)
    assert tc.reported_page() is first

    await tc.close_tab(first_tab)
    assert tc.reported_page() is first
    assert tc.recording_pages() == [first, second]


@pytest.mark.asyncio
async def test_a_popup_closed_as_the_last_tab_is_the_reported_page() -> None:
    tc = _controller()
    popup = _recording_page()
    await tc._on_popup(popup)

    tc._on_popup_close("tab0")

    assert tc.reported_page() is popup


@pytest.mark.asyncio
async def test_close_all_forgets_the_kept_pages_and_the_reported_page() -> None:
    tc = _controller(_recording_page())
    await tc.create_tab()

    await tc.close_all()

    assert tc.recording_pages() == []
    assert tc.reported_page() is None
