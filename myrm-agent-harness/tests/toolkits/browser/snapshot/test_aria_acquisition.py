"""The page-level capture, on a scripted page: depth, secrets, open layers and failures, with no browser.

The same pipeline against a real Chromium is pinned by ``tests/toolkits/browser/test_ref_identity_real_browser.py`` and
``tests/toolkits/browser/test_ref_snapshot_real_browser.py``; the log line of a slow capture by
``test_aria_acquisition_slow_capture.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from myrm_agent_harness.core.security.filled_secrets import get_filled_secrets
from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.snapshot import RefReach
from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import restore_page_refs
from tests.toolkits.browser.snapshot._scripted_page import LAYER, VIEWPORT_SCRIPT, ScriptedPage, capture_scripted

if TYPE_CHECKING:
    from patchright.async_api import Page


class TestDepth:
    @pytest.mark.parametrize(("selector", "root"), [("", ":root"), ("#main", "#main")])
    async def test_the_depth_is_the_native_one_for_a_page_and_for_a_region(self, selector: str, root: str) -> None:
        page = ScriptedPage("- document [ref=e1]")

        await capture_scripted(page, selector=selector, max_depth=2)

        assert page.snapshots == [(root, {"mode": "ai", "boxes": False, "depth": 2, "timeout": 10_000})]

    async def test_no_limit_asks_for_the_whole_tree(self) -> None:
        page = ScriptedPage("- document [ref=e1]")

        await capture_scripted(page)

        assert page.snapshots[0][1]["depth"] is None

    async def test_a_depth_below_one_is_refused_before_the_page_is_asked(self) -> None:
        page = ScriptedPage("- document [ref=e1]")

        with pytest.raises(ValueError, match="max_depth"):
            await capture_scripted(page, max_depth=0)

        assert page.snapshots == []


class TestDeadline:
    async def test_the_caller_sets_how_long_the_browser_may_take(self) -> None:
        page = ScriptedPage("- document [ref=e1]")

        await capture_scripted(page, timeout_ms=3_000)

        assert page.snapshots[0][1]["timeout"] == 3_000

    @pytest.mark.parametrize("timeout_ms", [0, -1])
    async def test_a_deadline_that_is_not_positive_is_refused_before_the_page_is_asked(self, timeout_ms: int) -> None:
        page = ScriptedPage("- document [ref=e1]")

        with pytest.raises(ValueError, match="timeout_ms"):
            await capture_scripted(page, timeout_ms=timeout_ms)

        assert page.snapshots == []


class TestFrames:
    _TEXT = '- iframe [ref=e1]:\n  - button "In frame" [ref=f1e1]\n- button "Outside" [ref=e2]'

    async def test_iframe_content_is_part_of_a_page_capture(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT), scope="full")

        assert "In frame" in capture.tree
        assert "f1e1" in capture.refs

    async def test_iframe_content_can_be_left_out(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT), scope="full", include_iframes=False)

        assert "In frame" not in capture.tree
        assert set(capture.refs) == {"e1", "e2"}

    async def test_a_region_capture_leaves_iframes_out(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT), scope="full", selector="body")

        assert "In frame" not in capture.tree


class TestPasswords:
    _TEXT = '- textbox "Password" [ref=e1]: hunter2\n- textbox "User" [ref=e2]: alice\n- textbox "Empty" [ref=e3]'

    async def test_a_password_value_never_reaches_the_text(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, passwords=frozenset({"e1"})))

        assert "hunter2" not in capture.tree
        assert '- textbox "Password" [ref=e1]: "[PASSWORD HIDDEN]"' in capture.tree
        assert "alice" in capture.tree

    async def test_the_same_text_in_another_element_is_masked_with_it(self) -> None:
        text = self._TEXT + '\n- textbox "Revealed" [ref=e4]: hunter2\n- paragraph: hunter2'

        capture = await capture_scripted(ScriptedPage(text, passwords=frozenset({"e1"})))

        assert "hunter2" not in capture.tree
        assert capture.tree.count("[PASSWORD HIDDEN]") == 3
        assert "alice" in capture.tree

    async def test_only_a_textbox_that_holds_a_value_is_asked(self) -> None:
        page = ScriptedPage(self._TEXT + '\n- button "Go" [ref=e4]: label', passwords=frozenset({"e1"}))

        await capture_scripted(page)

        assert sorted(page.probed) == ["e1", "e2"]

    async def test_a_field_that_cannot_be_inspected_is_masked(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, unprobeable=frozenset({"e2"})))

        assert "alice" not in capture.tree
        assert "hunter2" in capture.tree


class TestFilledSecrets:
    """A value the browser filled from a saved login is masked by its value, in any element and with no password field."""

    _TEXT = '- textbox "Code" [ref=e1]: 123456\n- paragraph: 123456\n- paragraph: Welcome back'

    async def test_a_filled_value_is_masked_in_a_plain_text_box_and_in_static_text(self) -> None:
        page = ScriptedPage(self._TEXT)
        get_filled_secrets().remember(page.context, "123456")

        capture = await capture_scripted(page)

        assert "123456" not in capture.tree
        assert capture.tree.count('"[PASSWORD HIDDEN]"') == 2
        assert "Welcome back" in capture.tree

    async def test_a_value_filled_in_another_context_is_not_masked(self) -> None:
        page = ScriptedPage(self._TEXT)
        other = ScriptedPage("")
        get_filled_secrets().remember(other.context, "123456")

        capture = await capture_scripted(page)

        assert capture.tree.count("123456") == 2


class TestOpenLayers:
    _TEXT = (
        '- button "Menu" [ref=e1]\n'
        '- link "Home" [ref=e2]\n'
        '- dialog "Cookies" [ref=e3]:\n'
        '  - button "Accept" [ref=e4]\n'
        '  - button "Reject" [ref=e5]'
    )
    _INSIDE = '- dialog "Cookies" [ref=e3]:\n  - button "Accept" [ref=e4]\n  - button "Reject" [ref=e5]'

    async def test_what_the_layer_covers_is_blocked_and_what_it_holds_stays_usable(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer=LAYER, layer_text=self._INSIDE))

        assert {ref: info.name for ref, info in capture.blocked.items()} == {"e1": "Menu", "e2": "Home"}
        assert set(capture.refs) == {"e4", "e5"}
        assert '- [blocked] button "Menu"' in capture.tree
        assert '- button "Accept" [ref=e4]' in capture.tree

    async def test_a_blocked_clickable_div_is_remembered_by_the_text_it_shows(self) -> None:
        text = "- generic [ref=e1] [cursor=pointer]: Open menu\n" + self._TEXT.split("\n", 1)[1]
        capture = await capture_scripted(ScriptedPage(text, layer=LAYER, layer_text=self._INSIDE))

        assert capture.blocked["e1"].name == "Open menu"

    async def test_a_layer_that_leaves_nothing_usable_blocks_nothing(self) -> None:
        page = ScriptedPage(self._TEXT, layer=LAYER, layer_text='- dialog "Cookies" [ref=e3]')

        capture = await capture_scripted(page)

        assert capture.blocked == {}
        assert {"e1", "e2", "e4", "e5"} <= set(capture.refs)

    async def test_an_unreadable_layer_blocks_nothing(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer=LAYER, layer_text=None))

        assert capture.blocked == {}

    async def test_a_failing_layer_detection_does_not_fail_the_snapshot(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer_error=RuntimeError("page closed")))

        assert capture.blocked == {}
        assert "e1" in capture.refs


class TestReach:
    """The browser resolves a ref against its latest snapshot only: what a capture leaves resolvable."""

    _TEXT = TestOpenLayers._TEXT
    _INSIDE = TestOpenLayers._INSIDE

    async def test_a_whole_page_capture_leaves_every_ref_of_the_document_resolvable(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT))

        assert capture.reach is None

    @pytest.mark.parametrize("max_depth", [None, 2])
    async def test_a_region_leaves_only_what_it_shows_resolvable(self, max_depth: int | None) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT), selector="#main", max_depth=max_depth)

        assert capture.reach is not None
        assert capture.reach == RefReach(frozenset(capture.refs), top_frame=0)
        assert {"e1", "e2"} <= capture.reach.refs

    async def test_a_depth_limit_only_trims_the_text_so_every_ref_stays_resolvable(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT), max_depth=1)

        assert capture.reach is None

    async def test_an_open_layer_leaves_only_the_refs_inside_it_resolvable(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer=LAYER, layer_text=self._INSIDE))

        assert capture.reach is not None
        assert {"e4", "e5"} <= capture.reach.refs
        assert not capture.reach.refs & {"e1", "e2"}

    async def test_a_region_beside_an_open_layer_leaves_only_what_both_snapshots_hold(self) -> None:
        inside = '- dialog "Cookies" [ref=e3]:\n  - generic [ref=e9]'  # e9 lies outside the region
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer=LAYER, layer_text=inside), selector="#main")

        assert capture.blocked == {}
        assert capture.reach is not None
        assert not capture.reach.refs & {"e1", "e2", "e4", "e5", "e9"}

    async def test_a_layer_that_cannot_be_read_guarantees_nothing(self) -> None:
        capture = await capture_scripted(ScriptedPage(self._TEXT, layer=LAYER, layer_text=None))

        assert capture.reach == RefReach(frozenset(), top_frame=0)

    async def test_the_top_frame_is_the_frame_of_the_first_node_whatever_its_number(self) -> None:
        """A tab's top frame is numbered anew with each page, so its refs carry a prefix: ``f4e1``."""
        text = (
            "- document [ref=f4e1]:\n"
            '  - button "Menu" [ref=f4e2]\n'
            "  - iframe [ref=f4e3]:\n"
            '    - button "Inner" [ref=f5e2]'
        )

        capture = await capture_scripted(ScriptedPage(text), selector="#main")

        assert capture.reach is not None
        assert capture.reach.top_frame == 4
        assert "f4e2" in capture.reach.refs
        assert "f5e2" not in capture.reach.refs

    async def test_a_capture_without_any_ref_has_no_top_frame(self) -> None:
        capture = await capture_scripted(ScriptedPage("- document"), selector="#main")

        assert capture.reach == RefReach(frozenset(), top_frame=None)


class TestRestore:
    async def test_the_whole_page_is_captured_and_nothing_is_kept(self) -> None:
        page = ScriptedPage("- document [ref=e1]")

        await restore_page_refs(cast("Page", page))

        assert page.snapshots == [(":root", {"mode": "ai", "boxes": False, "depth": None, "timeout": 10_000})]
        assert page.probed == []

    async def test_a_page_that_cannot_be_read_raises(self) -> None:
        page = ScriptedPage("", snapshot_error=TimeoutError("page closed"))

        with pytest.raises(AriaAcquisitionError):
            await restore_page_refs(cast("Page", page))


class TestOutcome:
    _BUTTON = '- button "Go" [ref=e1] [box=10,20,100,40]'

    async def test_boxes_are_not_measured_unless_asked_for(self) -> None:
        page = ScriptedPage(self._BUTTON)

        capture = await capture_scripted(page)

        assert page.snapshots[0][1]["boxes"] is False
        assert VIEWPORT_SCRIPT not in page.scripts
        assert capture.refs["e1"].bbox is None

    async def test_a_measured_box_is_page_absolute_and_keeps_the_viewport_origin(self) -> None:
        page = ScriptedPage(self._BUTTON)

        capture = await capture_scripted(page, include_bbox=True)

        bbox = capture.refs["e1"].bbox
        assert page.snapshots[0][1]["boxes"] is True
        assert bbox is not None
        assert (bbox.x, bbox.y, bbox.viewport_y) == (10, 60, 20)

    async def test_a_viewport_that_cannot_be_read_leaves_the_boxes_out_and_keeps_the_refs(self) -> None:
        page = ScriptedPage(self._BUTTON, viewport_error=RuntimeError("context destroyed"))

        capture = await capture_scripted(page, include_bbox=True)

        assert capture.refs["e1"].bbox is None
        assert capture.refs["e1"].name == "Go"

    async def test_the_document_is_told_apart_by_its_time_origin(self) -> None:
        capture = await capture_scripted(ScriptedPage("- document [ref=e1]", time_origin=1700.5))

        assert capture.document == "1700.5"

    async def test_the_url_identifies_the_document_when_the_time_origin_is_unreadable(self) -> None:
        page = ScriptedPage("- document [ref=e1]", time_origin=RuntimeError("context destroyed"))

        capture = await capture_scripted(page)

        assert capture.document == page.url

    async def test_a_budget_that_cuts_the_text_is_reported(self) -> None:
        text = "- main [ref=e1]:\n" + "\n".join(f'  - button "Button number {i}" [ref=e{i + 2}]' for i in range(100))

        cut = await capture_scripted(ScriptedPage(text), max_tokens=50)
        whole = await capture_scripted(ScriptedPage(text))

        assert (cut.truncated, whole.truncated) == (True, False)

    async def test_a_page_that_cannot_be_read_raises_with_the_selector(self) -> None:
        page = ScriptedPage("", snapshot_error=TimeoutError("no such element"))

        with pytest.raises(AriaAcquisitionError) as raised:
            await capture_scripted(page, selector="#missing")

        assert raised.value.context == {"selector": "#missing"}
        assert isinstance(raised.value.__cause__, TimeoutError)
