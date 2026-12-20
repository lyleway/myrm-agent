"""操作上下文

定义文件操作的上下文信息，包含操作类型、参数、元数据等。

[INPUT]
- backends.skills.types::SkillMetadata (POS: skill metadata: frontmatter fields plus load-time computed state)
- toolkits.code_execution.executors.base::CodeExecutor (POS: Code executor base classes.)

[OUTPUT]
- OperationType: class — Operation Type
- ViewRange: class — View Range
- StrReplaceEdit: dataclass — Single batch edit payload
- OperationContext: class — Operation Context

[POS]
Provides OperationType, ViewRange, OperationContext.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.backends.skills.types import SkillMetadata
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor


class OperationType(StrEnum):
    """操作类型枚举"""

    VIEW = "view"
    CREATE = "create"
    STR_REPLACE = "str_replace"


@dataclass(frozen=True)
class StrReplaceEdit:
    """Single search-and-replace edit within a batch file edit."""

    old_str: str
    new_str: str = ""


@dataclass
class ViewRange:
    """视图范围：文件的行号范围，或目录的条目号范围（1-indexed，含两端）"""

    start: int  # 起始序号（1-indexed）
    end: int  # 结束序号（-1 表示到末尾）

    def to_slice(self, total: int) -> tuple[int, int]:
        """转换为切片索引（0-indexed）

        Args:
            total: 总数（文件为总行数，目录为总条目数）

        Returns:
            (start_idx, end_idx) 元组
        """
        start_idx = max(0, self.start - 1)
        end_idx = total if self.end == -1 else min(total, self.end)
        return start_idx, end_idx


@dataclass
class OperationContext:
    """文件操作上下文

    存储选择：
    - /mcp/ 路径：使用 skills（不需要 executor）
    - 普通路径：使用 executor 的文件操作方法
    """

    operation: OperationType

    executor: CodeExecutor | None
    skills: list[SkillMetadata] = field(default_factory=list)

    # VIEW 操作参数
    paths: list[str] = field(default_factory=list)

    # CREATE 操作参数
    path: str | None = None
    file_text: str | None = None

    # STR_REPLACE 操作参数（单事务批量应用）
    edits: tuple[StrReplaceEdit, ...] = ()

    # 元数据
    reason: str | None = None  # 操作原因（用于日志）

    def validate(self) -> None:
        """验证上下文参数的完整性

        Raises:
            ValueError: 参数不完整或不合法
        """
        if self.operation == OperationType.VIEW:
            if not self.paths:
                raise ValueError("VIEW operation requires 'paths' parameter")

        elif self.operation == OperationType.CREATE:
            if not self.path:
                raise ValueError("CREATE operation requires 'path' parameter")
            if self.file_text is None:
                raise ValueError("CREATE operation requires 'file_text' parameter")

        elif self.operation == OperationType.STR_REPLACE:
            if not self.path:
                raise ValueError("STR_REPLACE operation requires 'path' parameter")
            if not self.edits:
                raise ValueError("STR_REPLACE operation requires non-empty 'edits'")
            for index, edit in enumerate(self.edits, start=1):
                if not edit.old_str:
                    raise ValueError(f"STR_REPLACE edit {index} requires non-empty old_str")
