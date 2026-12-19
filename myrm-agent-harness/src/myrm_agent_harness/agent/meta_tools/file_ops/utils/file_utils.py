"""The ``path:START-END`` argument of the file tools: the path it names and the range it asks for.

[INPUT]
- core.security.tool_registry::READ_RANGE_PATTERN (POS: the one grammar of a path argument's ``:START-END`` range)
- core.operation_context::ViewRange (POS: the range of a partial view: lines of a file, entries of a directory)

[OUTPUT]
- parse_path_with_range: the path and the validated range (positive numbers, ordered) of a path argument

[POS]
The validated reading of a path argument's range. The range counts lines when the path is a file and entries when it
is a directory; the path decides, so the error messages here say range, not line. Only a trailing ``:START-END`` or
``:START-`` is a range; every other colon, such as a drive letter or the one in ``notes:v2.md``, belongs to the file
name. The grammar is the one the permission verdict strips ranges with (``strip_read_range``), so the file read is the
file judged. The file name comes back as written: no spelling of a path (a short file id, for one) is swapped for
another file after the verdict.
"""

from __future__ import annotations

from myrm_agent_harness.core.security.tool_registry import READ_RANGE_PATTERN

from ..core.operation_context import ViewRange


def parse_path_with_range(path_str: str) -> tuple[str, ViewRange | None]:
    """解析路径字符串，提取范围（文件按行号，目录按条目号）

    支持 vault 指针：vault://uuid:1-50

    Args:
        path_str: 路径字符串，如 "file.py" 或 "file.py:1-50"

    Returns:
        (路径, 范围) 元组

    Raises:
        ValueError: 当起始号或结束号为非正整数（< 1），或结束号小于起始号时抛出明确异常。
    """
    match = READ_RANGE_PATTERN.match(path_str)
    if match:
        file_path = match.group(1)
        start = int(match.group(2))
        end_str = match.group(3)
        end = int(end_str) if end_str else -1  # 空字符串表示到末尾

        if start < 1:
            raise ValueError(
                f"Invalid range start in '{path_str}': start must be a positive integer (>= 1), got {start}"
            )
        if end != -1:
            if end < 1:
                raise ValueError(f"Invalid range end in '{path_str}': end must be a positive integer (>= 1), got {end}")
            if end < start:
                raise ValueError(f"Invalid range in '{path_str}': end ({end}) cannot be less than start ({start})")

        return file_path, ViewRange(start=start, end=end)

    return path_str, None
