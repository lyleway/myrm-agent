"""A directory listing that does not fit one page is paged by entry number, and every entry stays reachable."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from myrm_agent_harness.agent.config import DEFAULT_FILE_IO_CONFIG
from myrm_agent_harness.agent.meta_tools.file_ops.core.file_view_service import FileViewService
from myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context import (
    OperationContext,
    OperationType,
    ViewRange,
)
from myrm_agent_harness.agent.meta_tools.file_ops.core.result_formatter import (
    DirectoryEntry,
    DirectoryListing,
    ResultFormatter,
)
from myrm_agent_harness.agent.meta_tools.file_ops.observers.observer_manager import ObserverManager
from myrm_agent_harness.agent.meta_tools.file_ops.strategies.mcp_strategy import MCPFileSystemStrategy
from myrm_agent_harness.agent.meta_tools.file_ops.utils.file_utils import parse_path_with_range
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata

_CAP = DEFAULT_FILE_IO_CONFIG.max_read_chars
_CONTINUE = re.compile(r"read (\S+) to continue\]")
_MODULE = "myrm_agent_harness.agent.meta_tools.file_ops.core.file_view_service"


def _entries(count: int) -> list[DirectoryEntry]:
    return [(f"tool_{index:05d}.md", False, 1024) for index in range(1, count + 1)]


def _names(text: str) -> list[str]:
    return re.findall(r"^ (tool_\d{5})\.md", text, re.M)


def _list(
    entries: list[DirectoryEntry],
    *,
    view_range: ViewRange | None = None,
    max_chars: int | None = _CAP,
    path: str = "/d",
) -> str:
    listing = DirectoryListing(
        path=path, display_path=path, entries=entries, view_range=view_range, max_chars=max_chars
    )
    return ResultFormatter.format_directory_listing(listing)


def _follow(entries: list[DirectoryEntry], *, max_chars: int = _CAP) -> list[str]:
    """Read a listing the way the model does: take the page, then the range its continuation names."""
    pages: list[str] = []
    view_range: ViewRange | None = None
    for _ in range(200):
        page = _list(entries, view_range=view_range, max_chars=max_chars)
        pages.append(page)
        resume = _CONTINUE.search(page)
        if resume is None:
            return pages
        view_range = parse_path_with_range(resume.group(1))[1]
    raise AssertionError("the continuations never reached the end of the listing")


class TestWholeListing:
    def test_a_listing_that_fits_keeps_its_plain_form(self) -> None:
        text = _list(_entries(3))
        assert " /d:\n tool_00001.md (1.0KB)\n tool_00002.md (1.0KB)\n tool_00003.md (1.0KB)\n" in text
        assert "entries" not in text

    def test_directories_and_files_are_told_apart(self) -> None:
        text = _list([("src", True, 0), ("a.py", False, 2048)])
        assert " src/\n" in text and " a.py (2.0KB)\n" in text

    def test_an_empty_directory_has_a_header_only(self) -> None:
        assert " /d:\n<<<END_TOOL_OUTPUT" in _list([])

    def test_without_a_cap_every_entry_is_listed(self) -> None:
        text = _list(_entries(2_000), max_chars=None)
        assert len(_names(text)) == 2_000 and "more entries" not in text


class TestPaging:
    def test_a_page_stays_under_the_cap_and_says_where_it_goes_on(self) -> None:
        text = _list(_entries(1_000))
        listed = len(_names(text))
        assert 0 < listed < 1_000 and len(text) <= _CAP
        assert f"(entries 1-{listed} of 1000):" in text
        assert f"[{1_000 - listed} more entries; read /d:{listed + 1}- to continue]" in text

    def test_a_page_is_as_full_as_the_cap_allows(self) -> None:
        assert len(_list(_entries(1_000))) > _CAP - 60

    def test_the_continuations_reach_every_entry_once(self) -> None:
        entries = _entries(5_000)
        pages = _follow(entries)
        listed = [name for page in pages for name in _names(page)]
        assert len(pages) > 2 and all(len(page) <= _CAP for page in pages)
        assert listed == [name[:-3] for name, _, _ in entries]

    def test_the_last_page_has_no_continuation(self) -> None:
        last = _follow(_entries(1_000))[-1]
        assert "to continue" not in last and "of 1000):" in last

    def test_a_cap_below_one_row_still_lists_one_entry_per_page(self) -> None:
        pages = _follow(_entries(5), max_chars=10)
        assert [_names(page) for page in pages] == [[f"tool_{index:05d}"] for index in range(1, 6)]

    def test_an_entry_larger_than_the_cap_is_listed_alone(self) -> None:
        entries: list[DirectoryEntry] = [("x" * (_CAP * 2), False, 1), *_entries(2)]
        pages = _follow(entries)
        assert "x" * _CAP in pages[0] and _names(pages[0]) == []
        assert [name for page in pages[1:] for name in _names(page)] == ["tool_00001", "tool_00002"]


class TestRanges:
    def test_a_range_selects_the_entries_by_number(self) -> None:
        text = _list(_entries(100), view_range=ViewRange(10, 12))
        assert _names(text) == ["tool_00010", "tool_00011", "tool_00012"]
        assert "(entries 10-12 of 100):" in text and "to continue" not in text

    def test_an_open_range_runs_to_the_last_entry(self) -> None:
        text = _list(_entries(100), view_range=ViewRange(98, -1))
        assert _names(text) == ["tool_00098", "tool_00099", "tool_00100"]
        assert "(entries 98-100 of 100):" in text and "to continue" not in text

    def test_the_end_the_caller_wrote_stays_in_the_continuation(self) -> None:
        text = _list(_entries(1_000), view_range=ViewRange(1, 900))
        listed = len(_names(text))
        assert f"[{900 - listed} more entries; read /d:{listed + 1}-900 to continue]" in text

    def test_a_range_past_the_end_says_how_many_entries_there_are(self) -> None:
        text = _list(_entries(100), view_range=ViewRange(500, -1))
        assert "no entries in the requested range; the directory has 100." in text and not _names(text)

    def test_a_trailing_slash_is_not_repeated_in_the_continuation(self) -> None:
        text = _list(_entries(1_000), path="/mcp/some_skill/")
        resume = _CONTINUE.search(text)
        assert resume is not None and re.fullmatch(r"/mcp/some_skill:\d+-", resume.group(1))


def _mcp_skill(tools: list[str]) -> SkillMetadata:
    mcp = MCPSkillData(server="big", tools=tools, config=[], tool_schemas={})
    return SkillMetadata(name="mcp_big_skill", description="d", mcp=mcp)


@contextmanager
def _serving(strategy: AsyncMock | MCPFileSystemStrategy) -> Iterator[None]:
    with (
        patch(f"{_MODULE}.FileSystemStrategyFactory.create_strategy", return_value=strategy),
        patch(f"{_MODULE}.ValidatorChain") as validators,
    ):
        validators.return_value.validate = AsyncMock()
        yield


async def _view(path: str) -> str:
    context = OperationContext(operation=OperationType.VIEW, paths=[path], executor=None)
    return await FileViewService(context, DEFAULT_FILE_IO_CONFIG, ObserverManager()).execute()


class TestThroughTheViewService:
    async def test_the_range_after_a_path_pages_its_directory(self) -> None:
        strategy = AsyncMock()
        strategy.is_directory.return_value = True
        strategy.list_directory.return_value = _entries(1_000)
        with _serving(strategy):
            first = await _view("/big")
            resume = _CONTINUE.search(first)
            assert resume is not None
            second = await _view(resume.group(1))
        assert _names(second)[0] == f"tool_{len(_names(first)) + 1:05d}"
        assert len(_names(first)) + len(_names(second)) < 1_000  # a thousand entries need three pages here

    async def test_a_big_mcp_skill_lists_every_tool_by_following_the_continuations(self) -> None:
        tools = [f"tool_{index:05d}" for index in range(1, 1_501)]
        listed: list[str] = []
        with _serving(MCPFileSystemStrategy([_mcp_skill(tools)])):
            path = "/mcp/mcp_big_skill"
            for _ in range(20):
                page = await _view(path)
                assert len(page) <= _CAP
                listed.extend(_names(page))
                resume = _CONTINUE.search(page)
                if resume is None:
                    break
                path = resume.group(1)
        assert listed == tools

    async def test_an_invalid_range_after_a_directory_is_refused_as_a_range(self) -> None:
        strategy = AsyncMock()
        strategy.is_directory.return_value = True
        strategy.list_directory.return_value = _entries(10)
        with _serving(strategy):
            from_zero = await _view("/big:0-5")
            inverted = await _view("/big:5-2")
        assert "Invalid range start in '/big:0-5': start must be a positive integer" in from_zero
        assert "Invalid range in '/big:5-2': end (2) cannot be less than start (5)" in inverted
        strategy.list_directory.assert_not_awaited()
