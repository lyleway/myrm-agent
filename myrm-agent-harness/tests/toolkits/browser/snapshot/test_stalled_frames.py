"""Iframes that do not answer are left out of a capture instead of holding it up, on scripted frames and a scripted page.

The same behaviour against a real Chromium, with an iframe in its own process that never stops running a script, is pinned
by ``tests/toolkits/browser/test_stalled_iframe_real_browser.py``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Literal, Self, cast

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.snapshot import aria_acquisition, stalled_frames
from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import restore_page_refs
from myrm_agent_harness.toolkits.browser.snapshot.stalled_frames import hidden_stalled_frames

if TYPE_CHECKING:
    from patchright.async_api import Page

# What one `aria_snapshot` call does: answer, answer late, never come back, or fail after the browser's own timeout.
Read = Literal["text", "slow", "never", "times_out"] | Exception


@pytest.fixture(autouse=True)
def short_patience(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stalled_frames, "_ANSWER_PATIENCE_S", 0.05)
    monkeypatch.setattr(aria_acquisition, "_FRAME_PATIENCE_S", 0.05)


class _Holder:
    """The element that holds a frame; it keeps its inline `visibility` (value, priority) the way the page would."""

    def __init__(self, mark: tuple[str, str] = ("", ""), *, show_error: Exception | None = None) -> None:
        self.mark = mark
        self.show_error = show_error
        self.touched = False
        self.disposed = False

    async def evaluate(self, expression: str, arg: list[str] | None = None) -> list[str] | None:
        self.touched = True
        if arg is None:
            previous, self.mark = list(self.mark), ("hidden", "important")
            return previous
        if self.show_error is not None:
            raise self.show_error
        self.mark = (arg[0], arg[1])
        return None

    async def dispose(self) -> None:
        self.disposed = True


class _Frame:
    def __init__(
        self,
        *,
        stuck: bool = False,
        parent: _Frame | None = None,
        holder: _Holder | None = None,
        holder_error: Exception | None = None,
        detached: bool = False,
        evaluate_error: Exception | None = None,
    ) -> None:
        self.stuck = stuck
        self.parent_frame = parent
        self.holder = holder or _Holder()
        self.holder_error = holder_error
        self.detached = detached
        self.evaluate_error = evaluate_error
        self.asked = 0

    def is_detached(self) -> bool:
        return self.detached

    async def evaluate(self, expression: str) -> int:
        self.asked += 1
        if self.evaluate_error is not None:
            raise self.evaluate_error
        if self.stuck:
            await asyncio.Event().wait()
        return 0

    async def frame_element(self) -> _Holder:
        if self.holder_error is not None:
            raise self.holder_error
        return self.holder


class _Page:
    """A page whose `aria_snapshot` does what ``reads`` say, call by call; it is its own locator."""

    def __init__(self, frames: list[_Frame], *reads: Read) -> None:
        self.main_frame = _Frame()
        for frame in frames:
            frame.parent_frame = frame.parent_frame or self.main_frame
        self.frames = [self.main_frame, *frames]
        self.reads = list(reads)
        self.started = 0
        self.cancelled = 0
        self.marks_at_read: list[list[tuple[str, str]]] = []

    def locator(self, selector: str) -> Self:
        return self

    async def aria_snapshot(self, **_: object) -> str:
        step = self.reads[self.started]
        self.started += 1
        self.marks_at_read.append([frame.holder.mark for frame in self.frames[1:]])
        if isinstance(step, Exception):
            raise step
        if step == "never":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        if step in ("slow", "times_out"):
            await asyncio.sleep(0.2)
        if step == "times_out":
            raise TimeoutError("Locator.aria_snapshot: Timeout 10000ms exceeded.")
        return "- document [ref=e1]"


class TestHiddenStalledFrames:
    async def test_a_frame_that_answers_is_left_alone(self) -> None:
        frame = _Frame()

        async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
            assert hidden == 0

        assert not frame.holder.touched

    async def test_a_stuck_iframe_is_hidden_while_the_block_runs_and_put_back_after(self) -> None:
        frame = _Frame(stuck=True)

        async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
            assert hidden == 1
            assert frame.holder.mark == ("hidden", "important")

        assert frame.holder.mark == ("", "")
        assert frame.holder.disposed

    async def test_the_style_an_iframe_carried_before_comes_back(self) -> None:
        frame = _Frame(stuck=True, holder=_Holder(("visible", "important")))

        async with hidden_stalled_frames(cast("Page", _Page([frame]))):
            pass

        assert frame.holder.mark == ("visible", "important")

    async def test_a_stuck_frame_inside_a_stuck_frame_is_covered_by_the_outer_one(self) -> None:
        outer = _Frame(stuck=True)
        inner = _Frame(stuck=True, parent=outer)

        async with hidden_stalled_frames(cast("Page", _Page([outer, inner]))) as hidden:
            assert hidden == 1
            assert outer.holder.mark == ("hidden", "important")
            assert not inner.holder.touched

    async def test_a_stuck_page_has_nothing_to_hide_from(self) -> None:
        frame = _Frame(stuck=True)
        page = _Page([frame])
        page.main_frame.stuck = True

        async with hidden_stalled_frames(cast("Page", page)) as hidden:
            assert hidden == 0

        assert not frame.holder.touched

    async def test_a_stuck_iframe_whose_holder_cannot_be_reached_is_skipped(self) -> None:
        frame = _Frame(stuck=True, holder_error=RuntimeError("Frame has been detached."))

        async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
            assert hidden == 0

    async def test_a_frame_that_went_away_while_asked_is_not_a_stuck_one(self) -> None:
        frame = _Frame(evaluate_error=RuntimeError("Frame was detached"))

        async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
            assert hidden == 0

        assert frame.asked == 1
        assert not frame.holder.touched

    async def test_a_style_that_cannot_be_put_back_is_logged_and_the_holder_is_still_released(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        holder = _Holder(show_error=RuntimeError("holder is gone"))
        frame = _Frame(stuck=True, holder=holder)

        with caplog.at_level(logging.DEBUG, logger=stalled_frames.logger.name):
            async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
                assert hidden == 1

        assert holder.disposed
        assert "Could not put back the style" in caplog.text

    async def test_a_detached_frame_is_not_asked(self) -> None:
        frame = _Frame(stuck=True, detached=True)

        async with hidden_stalled_frames(cast("Page", _Page([frame]))) as hidden:
            assert hidden == 0

        assert frame.asked == 0

    async def test_the_marks_come_back_when_the_block_fails(self) -> None:
        frame = _Frame(stuck=True)

        with pytest.raises(RuntimeError, match="read failed"):
            async with hidden_stalled_frames(cast("Page", _Page([frame]))):
                raise RuntimeError("read failed")

        assert frame.holder.mark == ("", "")


class TestCaptureWithAStalledFrame:
    """`restore_page_refs` is a plain page capture: what it does when the browser does not come back in time."""

    async def test_a_capture_that_comes_back_in_time_asks_no_frame(self) -> None:
        frame = _Frame(stuck=True)
        page = _Page([frame], "text")

        await restore_page_refs(cast("Page", page))

        assert page.started == 1
        assert frame.asked == 0

    async def test_a_slow_capture_of_a_page_without_stuck_frames_is_waited_for(self) -> None:
        frame = _Frame()
        page = _Page([frame], "slow")

        await restore_page_refs(cast("Page", page))

        assert page.started == 1
        assert frame.asked == 1
        assert not frame.holder.touched

    async def test_a_capture_held_up_by_a_stuck_iframe_is_read_again_without_it(self) -> None:
        frame = _Frame(stuck=True)
        page = _Page([frame], "never", "text")

        await restore_page_refs(cast("Page", page))

        assert page.marks_at_read == [[("", "")], [("hidden", "important")]]
        assert page.cancelled == 1
        assert frame.holder.mark == ("", "")

    async def test_a_page_that_is_stuck_itself_fails_the_capture(self) -> None:
        frame = _Frame(stuck=True)
        page = _Page([frame], "times_out")
        page.main_frame.stuck = True

        with pytest.raises(AriaAcquisitionError, match="Failed to acquire ARIA tree"):
            await restore_page_refs(cast("Page", page))

        assert not frame.holder.touched

    async def test_a_failing_capture_is_reported_without_asking_any_frame(self) -> None:
        frame = _Frame(stuck=True)
        page = _Page([frame], RuntimeError("Target closed"))

        with pytest.raises(AriaAcquisitionError, match="Failed to acquire ARIA tree"):
            await restore_page_refs(cast("Page", page))

        assert frame.asked == 0
