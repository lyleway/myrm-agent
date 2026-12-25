"""A tool result without structure to extract keeps its real first and last lines; no model is asked.

Covers the two inputs of the head/tail preview: grep/glob row listings (typed by tool name) and web pages, Markdown
and prose (typed by content), then end to end through ``FilterProcessor`` with real persistence and the real
``file_read_tool``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.context_management.infra.schemas import DEFAULT_CONTEXT_CONFIG
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor import FilterProcessor
from myrm_agent_harness.agent.context_management.strategies.filter import (
    ROW_LISTING_TOOLS,
    create_filtered_result,
    should_filter,
)
from myrm_agent_harness.agent.context_management.strategies.filters.head_tail_filter import HEAD_TAIL_MAX_CHARS
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
from myrm_agent_harness.agent.meta_tools.file_search.glob_tool import create_glob_tool
from myrm_agent_harness.agent.meta_tools.file_search.grep_tool import create_grep_tool
from myrm_agent_harness.core.context_vars import chat_id_var, workspace_root_var
from myrm_agent_harness.core.security.detection.content_boundary import wrap_tool_output, wrap_untrusted
from myrm_agent_harness.toolkits.code_execution import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import reset_executor, set_executor
from myrm_agent_harness.toolkits.code_execution.executors.local import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import WorkspacePathResolver
from myrm_agent_harness.utils.text_utils import get_token_count

# Neither a row-listing tool nor filter-protected, so its text is typed by detection.
READER_TOOL = "docs_reader_tool"


def _grep_listing() -> str:
    """Output shaped like grep_tool with context lines: a path line, then ``N:`` match and ``N-`` context rows."""
    rows = ["Found 100 match(es) for 'import':", ""]
    for index in range(100):
        rows.append(f"src/pkg/module_{index:03d}.py")
        rows.extend(f"  {line}- context row {index}.{line}" for line in range(10, 13))
        rows.append(f"  13: from pkg.shared import helper_{index}, other_{index}")
        rows.extend(f"  {line}- context row {index}.{line}" for line in range(14, 17))
        rows.append("")
    rows.append("... (limited to first 100 results)")
    return "\n".join(rows)


def _glob_listing() -> str:
    return "\n".join(f"src/pkg/part_{index % 40:02d}/module_{index:04d}.py" for index in range(1200))


def _html_page() -> str:
    items = "\n".join(
        f'    <li class="row"><a href="/item/{index}">Item {index}</a> <span>price {index}</span></li>'
        for index in range(1500)
    )
    return (
        "<!DOCTYPE html>\n<html>\n<head><title>Catalog</title></head>\n<body>\n  <ul>\n"
        f"{items}\n  </ul>\n  <footer>end of catalog</footer>\n</body>\n</html>"
    )


def _markdown_document() -> str:
    sections = "\n\n".join(
        f"## Section {index}\n\nThis section explains topic {index} in a few plain sentences, "
        f"with a [link](https://example.com/{index}) and **bold** text."
        for index in range(700)
    )
    return f"# Field report\n\n{sections}\n\n## Conclusion\n\nThe report ends here."


def _plain_prose() -> str:
    paragraphs = "\n".join(
        f"Paragraph {index} describes what happened during the review and why the committee asked for more time."
        for index in range(900)
    )
    return f"Opening remarks of the review.\n{paragraphs}\nClosing remarks of the review."


def _json_array() -> str:
    return json.dumps([{"id": index, "name": f"user {index}", "tags": ["a", "b"]} for index in range(1500)])


LISTINGS = [("grep_tool", _grep_listing), ("glob_tool", _glob_listing)]
TEXTS = [("html", _html_page), ("markdown", _markdown_document), ("plain_text", _plain_prose)]

_ZH = "国家统计局发布数据显示，初步核算全年国内生产总值同比增长百分之五，经济运行总体平稳、稳中有进。"
_EN = "The national bureau of statistics reported that full-year output grew steadily, with services leading the expansion. "
_FOOTER = "Use numbered source markers when citing. " * 2
_OPEN_MARKER = re.compile(r"<<<(UNTRUSTED_DATA|TOOL_OUTPUT)\b")
_CLOSE_MARKER = re.compile(r"<<<END_(UNTRUSTED_DATA|TOOL_OUTPUT)\b")


def _footer_of(chars: int) -> str:
    return "\n" + "\n".join([_FOOTER] * max(1, chars // 85))[:chars]


# Hostile shapes of the envelope that wraps external data: one very long line, no newline at all, CRLF, text after the
# closing marker, a huge last content line, a web page.
WRAPPED_SHAPES: dict[str, Callable[[], str]] = {
    "multiline_zh": lambda: wrap_untrusted("\n".join(_ZH for _ in range(900)), source="https://example.com/a"),
    "multiline_en_markdown": lambda: wrap_untrusted(
        "\n\n".join(f"## Section {index}\n{_EN * 4}" for index in range(400)), source="https://example.com/b"
    ),
    "single_giant_line": lambda: wrap_untrusted(_EN * 1800, source="https://example.com/c"),
    "no_newline_zh": lambda: wrap_untrusted("统计数据" * 30000),
    "tool_output_long_lines": lambda: wrap_tool_output("\n".join("x" * 400 for _ in range(300))),
    "closing_followed_by_footer": lambda: (
        wrap_untrusted("\n".join(_ZH for _ in range(900))) + "\n" + "Use numbered source markers when citing. " * 20
    ),
    "huge_last_content_line": lambda: wrap_untrusted("\n".join([_ZH] * 50 + [_EN * 3000])),
    "crlf_content": lambda: wrap_untrusted("\r\n".join(_ZH for _ in range(900))),
    "html_page": lambda: wrap_untrusted(_html_page(), source="https://example.com/catalog"),
}


@contextmanager
def _evicted_scope(workspace: str, chat_id: str) -> Iterator[None]:
    workspace_token = workspace_root_var.set(workspace)
    chat_token = chat_id_var.set(chat_id)
    try:
        yield
    finally:
        workspace_root_var.reset(workspace_token)
        chat_id_var.reset(chat_token)


def _tool_context(
    tool_name: str,
    content: str,
    *,
    llm: BaseChatModel | None = None,
    summarizer_llm: BaseChatModel | None = None,
) -> ProcessorContext:
    return ProcessorContext(
        messages=[ToolMessage(content=content, tool_call_id="call-1", name=tool_name)],
        user_query="find the imports",
        llm=llm,
        summarizer_llm=summarizer_llm,
    )


def _real_lines_only(shown: str, content: str) -> list[str]:
    """Shown lines that are not lines of ``content`` (the truncation marker is the only allowed addition)."""
    content_lines = set(content.splitlines())
    return [
        line
        for line in shown.splitlines()
        if line.strip() and not line.startswith("[Truncated:") and line not in content_lines
    ]


@pytest.fixture
def file_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[BaseTool]:
    """The real file_read_tool over a real local executor rooted at the temporary workspace."""
    monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
    WorkspacePathResolver._cached_workspace_root = None
    token = set_executor(LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path)))
    yield create_file_read_tool()
    reset_executor(token)
    WorkspacePathResolver._cached_workspace_root = None


_GUTTER = re.compile(r"^ *(?P<line>\d+)\|(?P<text>.*)$")


async def _read_lines(reader: BaseTool, path: str, first: int, last: int) -> list[str]:
    """Lines ``first``..``last`` of ``path`` exactly as the tool returns them."""
    output = await reader.ainvoke({"paths": [f"{path}:{first}-{last}"]}, config=RunnableConfig())
    returned = {int(match["line"]): match["text"] for match in map(_GUTTER.match, str(output).split("\n")) if match}
    return [returned[line] for line in range(first, last + 1)]


def test_row_listing_tools_are_the_names_of_the_search_tools() -> None:
    """A renamed search tool must fail here instead of silently losing its row-listing typing."""
    assert {create_grep_tool().name, create_glob_tool().name} == ROW_LISTING_TOOLS


class TestRowListingResult:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("tool_name", "make_listing"), LISTINGS)
    async def test_first_and_last_rows_are_shown_exactly_as_returned(
        self, tool_name: str, make_listing: Callable[[], str]
    ) -> None:
        listing = make_listing()
        assert should_filter(listing, threshold=DEFAULT_CONTEXT_CONFIG.tool_result_evict_threshold)

        result = await create_filtered_result(listing, "saved.txt", "find the imports", tool_name=tool_name)

        rows = listing.splitlines()
        shown = result.structure_overview
        assert rows[0] in shown
        assert rows[-1] in shown
        assert len(shown) <= HEAD_TAIL_MAX_CHARS
        assert "[Truncated:" in shown
        assert _real_lines_only(shown, listing) == []

    @pytest.mark.asyncio
    async def test_counts_describe_the_whole_listing_not_the_sample(self) -> None:
        listing = _grep_listing()

        result = await create_filtered_result(listing, "saved.txt", "q", tool_name="grep_tool")

        assert result.total_lines == len(listing.splitlines())
        assert result.total_chars == len(listing)
        assert result.estimated_tokens == get_token_count(listing)

    @pytest.mark.asyncio
    async def test_a_listing_that_mentions_code_words_is_not_typed_as_code(self) -> None:
        listing = _grep_listing()

        result = await create_filtered_result(listing, "saved.txt", "q", tool_name="grep_tool")

        assert result.content_type == "plain_text"

    @pytest.mark.asyncio
    async def test_only_the_search_tools_are_typed_by_their_name(self) -> None:
        listing = _grep_listing()

        unnamed = await create_filtered_result(listing, "saved.txt", "q")
        named = await create_filtered_result(listing, "saved.txt", "q", tool_name="web_search_tool")
        listing_tool = await create_filtered_result(listing, "saved.txt", "q", tool_name="grep_tool")

        assert named == unnamed
        assert listing_tool != unnamed


class TestTextPreviewResult:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("content_type", "make_text"), TEXTS)
    async def test_first_and_last_lines_are_shown_exactly_as_returned(
        self, content_type: str, make_text: Callable[[], str]
    ) -> None:
        text = make_text()
        assert should_filter(text, threshold=DEFAULT_CONTEXT_CONFIG.tool_result_evict_threshold)

        result = await create_filtered_result(text, "saved.txt", "q", tool_name=READER_TOOL)

        lines = text.splitlines()
        shown = result.structure_overview
        assert result.content_type == content_type
        assert lines[0] in shown
        assert lines[-1] in shown
        assert lines[len(lines) // 2] not in shown
        assert len(shown) <= HEAD_TAIL_MAX_CHARS
        assert "[Truncated:" in shown
        assert _real_lines_only(shown, text) == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("content_type", "make_text"), TEXTS)
    async def test_the_description_tells_the_reader_it_is_a_preview(
        self, content_type: str, make_text: Callable[[], str]
    ) -> None:
        result = await create_filtered_result(make_text(), "saved.txt", "q", tool_name=READER_TOOL)

        assert "Preview only" in result.summary

    @pytest.mark.asyncio
    async def test_structured_data_keeps_its_structural_outline(self) -> None:
        result = await create_filtered_result(_json_array(), "saved.txt", "q", tool_name=READER_TOOL)

        assert result.content_type == "json"
        assert "Preview only" not in result.summary
        assert "[Truncated:" not in result.structure_overview


class TestFilterProcessorRowListing:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("tool_name", "make_listing"), LISTINGS)
    async def test_message_carries_real_rows_and_the_full_copy_stays_on_disk(
        self, tmp_path: Path, tool_name: str, make_listing: Callable[[], str]
    ) -> None:
        listing = make_listing()
        rows = listing.splitlines()
        middle = next(row for row in rows[len(rows) // 2 :] if row.strip())

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(_tool_context(tool_name, listing))

        saved = list((tmp_path / ".context" / "chat-1" / "evicted").glob("*.txt"))
        assert len(saved) == 1
        rel_path = f".context/chat-1/evicted/{saved[0].name}"
        message = str(result.messages[0].content)
        assert rows[0] in message
        assert rows[-1] in message
        assert middle not in message
        assert middle in saved[0].read_text(encoding="utf-8")
        assert f"Full output saved to: {rel_path}" in message
        assert get_token_count(message) < get_token_count(listing) / 3
        assert result.tokens_saved > 0

    @pytest.mark.asyncio
    async def test_unsaved_listing_still_shows_rows_and_claims_no_copy(self, tmp_path: Path) -> None:
        listing = _grep_listing()
        rows = listing.splitlines()

        with _evicted_scope(str(tmp_path), ""):
            result = await FilterProcessor().process(_tool_context("grep_tool", listing))

        message = str(result.messages[0].content)
        assert rows[0] in message
        assert rows[-1] in message
        assert "NO SAVED COPY" in message
        assert "Full output saved to" not in message


class TestFilterProcessorText:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("content_type", "make_text"), TEXTS)
    async def test_text_is_previewed_and_no_model_is_called(
        self, tmp_path: Path, content_type: str, make_text: Callable[[], str]
    ) -> None:
        text = make_text()
        lines = text.splitlines()
        main_model = AsyncMock(spec=BaseChatModel)
        auxiliary_model = AsyncMock(spec=BaseChatModel)

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(
                _tool_context(READER_TOOL, text, llm=main_model, summarizer_llm=auxiliary_model)
            )

        message = str(result.messages[0].content)
        assert f"Type: {content_type}" in message
        assert lines[0] in message
        assert lines[-1] in message
        assert lines[len(lines) // 2] not in message
        assert main_model.mock_calls == []
        assert auxiliary_model.mock_calls == []
        saved = list((tmp_path / ".context" / "chat-1" / "evicted").glob("*.txt"))
        assert [path.read_text(encoding="utf-8") for path in saved] == [text]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("content_type", "make_text"), TEXTS)
    async def test_the_omitted_middle_is_readable_by_lines_with_the_real_file_read_tool(
        self, tmp_path: Path, file_reader: BaseTool, content_type: str, make_text: Callable[[], str]
    ) -> None:
        text = make_text()
        lines = text.splitlines()
        middle = len(lines) // 2

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(_tool_context(READER_TOOL, text))
            saved_path = re.search(r"Full output saved to: (\S+)", str(result.messages[0].content))
            assert saved_path is not None
            read_back = await _read_lines(file_reader, saved_path[1], middle, middle + 4)

        assert read_back == lines[middle - 1 : middle + 4]


class TestWrappedResults:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("shape", list(WRAPPED_SHAPES))
    async def test_the_envelope_of_external_data_stays_balanced(self, tmp_path: Path, shape: str) -> None:
        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(_tool_context(READER_TOOL, WRAPPED_SHAPES[shape]()))

        message = str(result.messages[0].content)
        opened, closed = len(_OPEN_MARKER.findall(message)), len(_CLOSE_MARKER.findall(message))
        assert opened == closed >= 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("footer_chars", [250, 600])
    async def test_the_closing_marker_survives_a_short_text_after_it(self, tmp_path: Path, footer_chars: int) -> None:
        wrapped = wrap_untrusted("\n".join(_ZH for _ in range(900)), source="https://example.com/a")

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(_tool_context(READER_TOOL, wrapped + _footer_of(footer_chars)))

        assert _CLOSE_MARKER.search(str(result.messages[0].content))


class TestFilterProcessorStructured:
    @pytest.mark.asyncio
    async def test_json_keeps_its_structural_outline_and_a_saved_copy(self, tmp_path: Path) -> None:
        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(_tool_context(READER_TOOL, _json_array()))

        message = str(result.messages[0].content)
        assert "Type: json" in message
        assert "JSON 数组，共 1500 个元素" in message
        assert "Preview only" not in message
        assert len(list((tmp_path / ".context" / "chat-1" / "evicted").glob("*.txt"))) == 1


class TestIntegration:
    @pytest.mark.asyncio
    async def test_a_markdown_result_and_a_wrapped_html_result_pass_one_filter_without_a_model(
        self, tmp_path: Path, file_reader: BaseTool
    ) -> None:
        results = [_markdown_document(), wrap_untrusted(_html_page(), source="https://example.com/catalog")]
        main_model = AsyncMock(spec=BaseChatModel)
        auxiliary_model = AsyncMock(spec=BaseChatModel)
        context = ProcessorContext(
            messages=[
                ToolMessage(content=text, tool_call_id=f"call-{index}", name=READER_TOOL)
                for index, text in enumerate(results)
            ],
            user_query="summarise the pages",
            llm=main_model,
            summarizer_llm=auxiliary_model,
        )

        with _evicted_scope(str(tmp_path), "chat-1"):
            filtered = await FilterProcessor().process(context)
            for original, message in zip(results, filtered.messages, strict=True):
                lines, shown = original.splitlines(), str(message.content)
                assert lines[0] in shown
                assert lines[-1] in shown
                assert "[Truncated:" in shown
                assert len(_OPEN_MARKER.findall(shown)) == len(_CLOSE_MARKER.findall(shown))
                saved_path = re.search(r"Full output saved to: (\S+)", shown)
                assert saved_path is not None
                middle = len(lines) // 2
                assert (
                    await _read_lines(file_reader, saved_path[1], middle, middle + 4) == lines[middle - 1 : middle + 4]
                )

        assert len(_OPEN_MARKER.findall(str(filtered.messages[1].content))) == 1
        assert main_model.mock_calls == []
        assert auxiliary_model.mock_calls == []
