"""结果格式化器

负责格式化文件操作的输出结果。

[INPUT]
- parked_file_view::is_parked_path, wrap_long_lines, wrapped_rows_notice (POS: rows of a parked paste)
- utils.line_endings::strip_utf8_bom, view_lines (POS: Line-ending rules shared by the edit pipeline and the view)

[OUTPUT]
- FileContent: class — File Content
- DirectoryListing: class — Directory Listing
- ResultFormatter: class — Result Formatter

[POS]
Provides FileContent, DirectoryListing, ResultFormatter.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..constants import LINE_NUMBER_WIDTH, SEPARATOR_WIDTH
from ..utils.line_endings import strip_utf8_bom, view_lines
from .operation_context import ViewRange
from .parked_file_view import is_parked_path, wrap_long_lines, wrapped_rows_notice

# 类型别名
type DirectoryEntry = tuple[str, bool, int]  # (name, is_dir, size)

# 截断标记，用于标记被 clamp 的超长行
_TRUNCATED_MARKER = "... [truncated]"


def clamp_line(line: str, max_length: int | None) -> str:
    """Clamp a single line to ``max_length`` characters on a code-point boundary.

    Returns the line unchanged when ``max_length`` is ``None`` or the line fits.
    A clamped line gets a ``... [truncated]`` marker so the model knows the line
    was cut and never mistakes it for the full content (minified/wide lines).
    """
    if max_length is None or len(line) <= max_length:
        return line
    return f"{line[:max_length]}{_TRUNCATED_MARKER}"


@dataclass
class FileContent:
    """文件内容数据"""

    path: str  # 文件路径
    display_path: str  # 显示路径（模型所写的路径，不含行号范围）
    lines: list[str]  # 文件行列表
    view_range: ViewRange | None = None  # 视图范围


@dataclass
class DirectoryListing:
    """目录列表数据"""

    path: str  # 目录路径
    display_path: str  # 显示路径
    entries: list[DirectoryEntry]  # 目录条目列表
    view_range: ViewRange | None = None  # 条目号范围（1-indexed，写法与文件的行号范围相同）
    max_chars: int | None = None  # 一页输出（含安全包裹）的字符上限；None 表示不分页


def _rows_within(rows: list[str], budget: int) -> int:
    """这些行本身（含换行）至多放得下前几行；再多的行无论外层加什么都放不下。"""
    used = 0
    for count, row in enumerate(rows):
        used += len(row) + 1
        if used > budget:
            return count
    return len(rows)


def _largest_page(render: Callable[[int], str], upper: int, budget: int) -> int:
    """``[1, upper]`` 内页面 ``render(count)`` 不超过 ``budget`` 字符的最大条数；都超出时取 1，保证一页至少列一条。"""
    low, high = 1, upper
    while low < high:
        middle = (low + high + 1) // 2
        if len(render(middle)) <= budget:
            low = middle
        else:
            high = middle - 1
    return low


class ResultFormatter:
    """结果格式化器

    提供统一的格式化输出方法。
    """

    @staticmethod
    def _is_skill_instruction_document(path: str) -> bool:
        """判断是否是技能指令文档（SOP）

        技能指令文档需要被模型遵循，不应该被 tool_output 标签包裹。

        Args:
            path: 文件路径

        Returns:
            是否是技能指令文档
        """
        # MCP 虚拟路径：/mcp/{skill_name}/{function_name}.md
        if path.startswith("/mcp/"):
            return True

        # 技能文档：.claude/skills/*/SKILL.md 或 skills/*/SKILL.md
        return bool("SKILL.md" in path and ("/.claude/skills/" in path or "/skills/" in path))

    @staticmethod
    def format_file_content(content: FileContent, max_line_length: int | None = None) -> str:
        """格式化文件内容

        技能指令文档（SOP）：不加标签，让模型遵循
        普通文件：使用 <tool_output> 标签包裹，防止 prompt injection

        Args:
            content: 文件内容数据
            max_line_length: 每行长度上限，超长行 clamp + 截断标记。None 不限制。
                上下文守卫落盘的长文本（``.myrm/pastes``、``.myrm/spillover``）例外：超长行按此宽度拆成多行，不截断。

        Returns:
            格式化后的字符串
        """
        # The lines carry the file's own endings (the integrity hash and the edit pipeline need the raw text); the
        # view shows plain lines, because an edit writes the file's endings back and the model never has to type them.
        lines = view_lines(content.lines)
        if lines:
            lines[0] = strip_utf8_bom(lines[0])

        # A parked paste keeps every character of a long line: the line is split into rows instead of cut.
        notice = ""
        if max_line_length is not None and is_parked_path(content.path):
            lines, first_split = wrap_long_lines(lines, max_line_length)
            if first_split is not None:
                notice = f"{wrapped_rows_notice(max_line_length, first_split)}\n"
        total_lines = len(lines)

        if content.view_range:
            start_idx, end_idx = content.view_range.to_slice(total_lines)
            selected_lines = lines[start_idx:end_idx]

            # 添加行号（超长行按 max_line_length clamp）
            numbered_lines = [
                f"{i + start_idx + 1:{LINE_NUMBER_WIDTH}}|{clamp_line(line, max_line_length)}"
                for i, line in enumerate(selected_lines)
            ]
            result_content = "\n".join(numbered_lines)

            formatted = (
                f" {content.display_path} (lines {start_idx + 1}-{end_idx} of {total_lines}):\n{notice}{result_content}"
            )
        else:
            # 添加行号（超长行按 max_line_length clamp）
            numbered_lines = [
                f"{i + 1:{LINE_NUMBER_WIDTH}}|{clamp_line(line, max_line_length)}" for i, line in enumerate(lines)
            ]
            result_content = "\n".join(numbered_lines)

            formatted = f" {content.display_path} ({total_lines} lines):\n{notice}{result_content}"

        # 判断是否是技能指令文档
        if ResultFormatter._is_skill_instruction_document(content.path):
            # 技能文档（SOP）：不加标签，让模型遵循
            return formatted
        else:
            # 普通文件：包裹 tool_output 标签（防止 prompt injection）
            from myrm_agent_harness.utils.context_format import wrap_with_tool_output_tag

            return wrap_with_tool_output_tag(formatted)

    @staticmethod
    def _format_entry(entry: DirectoryEntry) -> str:
        """目录列表中的一行"""
        name, is_dir, size = entry
        return f" {name}/" if is_dir else f" {name} ({ResultFormatter._format_size(size)})"

    @staticmethod
    def format_directory_listing(listing: DirectoryListing) -> str:
        """格式化目录列表

        使用 <tool_output> 标签包裹，防止 prompt injection。

        条目按目录给出的顺序编号，范围（``path:N-M``）选出要列的条目。所选条目一页放不下时只列放得下的前若干条，
        并写明接着读的 ``path:N-``：大目录的每个条目都读得到，而不是只见第一页。

        Args:
            listing: 目录列表数据

        Returns:
            格式化后的字符串
        """
        from myrm_agent_harness.utils.context_format import wrap_with_tool_output_tag

        total = len(listing.entries)
        start, end = listing.view_range.to_slice(total) if listing.view_range else (0, total)
        rows = [ResultFormatter._format_entry(entry) for entry in listing.entries[start:end]]
        if total and not rows:
            return wrap_with_tool_output_tag(
                f" {listing.display_path}: no entries in the requested range; the directory has {total}."
            )
        resume_path = listing.display_path.rstrip("/") or "/"
        # An end the caller wrote stays in the continuation, so the continuation reads what was asked.
        resume_end = str(end) if listing.view_range is not None and listing.view_range.end != -1 else ""

        def render(count: int) -> str:
            stop = start + count
            if start == 0 and stop == total:
                header = f" {listing.display_path}:"
            else:
                header = f" {listing.display_path} (entries {start + 1}-{stop} of {total}):"
            lines = [header, *rows[:count]]
            if stop < end:
                lines.append(f" [{end - stop} more entries; read {resume_path}:{stop + 1}-{resume_end} to continue]")
            return wrap_with_tool_output_tag("\n".join(lines))

        count = len(rows)
        budget = listing.max_chars
        if budget is not None and rows:
            upper = _rows_within(rows, budget)
            if upper < count or len(render(count)) > budget:
                count = _largest_page(render, max(1, min(upper, count - 1)), budget)
        return render(count)

    @staticmethod
    def format_multiple_results(results: list[str]) -> str:
        """格式化多个结果

        Args:
            results: 结果列表

        Returns:
            合并后的字符串
        """
        if len(results) == 1:
            return results[0]

        separator = "\n\n" + "=" * SEPARATOR_WIDTH + "\n\n"
        return separator.join(results)

    @staticmethod
    def format_success(operation: str, path: str) -> str:
        """格式化成功消息

        Args:
            operation: 操作名称
            path: 文件路径

        Returns:
            成功消息
        """
        return f" Successfully {operation} file: {path}"

    @staticmethod
    def _format_size(size: int) -> str:
        """格式化文件大小

        Args:
            size: 字节数

        Returns:
            格式化后的大小字符串
        """
        if size < 1024:
            return f"{size}B"
        elif size < 1024 * 1024:
            return f"{size / 1024:.1f}KB"
        else:
            return f"{size / (1024 * 1024):.1f}MB"
