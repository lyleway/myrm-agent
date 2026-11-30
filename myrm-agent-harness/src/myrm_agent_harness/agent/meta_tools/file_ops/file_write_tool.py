"""文件写入工具

1. 本文件的 INPUT/OUTPUT/POS 注释

[INPUT]
- core::FileOperationService, OperationContext, OperationType (POS: 文件操作服务和上下文)
- agent.meta_tools._context_recovery::ensure_executor (POS: Executor ContextVar recovery)
- langchain.tools::tool (POS: LangChain 工具装饰器)
- pydantic::Field (POS: 参数验证)
- unsupported_arguments::FileToolInput, name_unsupported_arguments (POS: 输入模型保留未声明参数；回复里点名它们)

[OUTPUT]
- FileWriteInput: 文件写入输入参数模型
- create_file_write_tool: 创建文件写入工具的工厂函数

[POS]
File write tool. Creates new files; rejects empty/whitespace-only content; automatic artifact registration, and real-time frontend push.

"""

from __future__ import annotations

import logging
import unicodedata
from typing import TYPE_CHECKING

from langchain.tools import tool
from langchain_core.runnables import RunnableConfig
from pydantic import Field

from myrm_agent_harness.agent.meta_tools._context_recovery import ensure_executor
from myrm_agent_harness.utils.errors import ToolError
from myrm_agent_harness.utils.locale import is_chinese

from .constants import MAX_FILE_WRITE_SIZE_BYTES, REASON_FIELD_DESCRIPTION
from .core import FileOperationService, OperationContext, OperationType
from .unsupported_arguments import FileToolInput, name_unsupported_arguments

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

    from myrm_agent_harness.backends.skills.types import SkillMetadata

logger = logging.getLogger(__name__)


def _is_invisible_format_char(ch: str) -> bool:
    """Unicode Cf (format) chars are not meaningful standalone file content."""
    return unicodedata.category(ch) == "Cf"


def _is_blank_file_content(content: str) -> bool:
    """True when content is empty, whitespace-only, or invisible-char-only."""
    collapsed = content.strip()
    if not collapsed:
        return True
    without_invisible = "".join(ch for ch in collapsed if not _is_invisible_format_char(ch)).strip()
    return not without_invisible


class FileWriteInput(FileToolInput):
    """文件写入工具输入参数"""

    # The parameter descriptions are the English schema every locale sends; only the tool description is localized.
    path: str = Field(description="File path.")
    content: str = Field(description="Full file content; must not be empty.")
    reason: str | None = Field(default=None, description=REASON_FIELD_DESCRIPTION)


_FILE_WRITE_TOOL_DESCRIPTION_ZH = (
    "创建新文件（缺失的父目录会自动创建）；目标路径已存在时会被拒绝，修改已有文件请用 file_edit_tool。"
    "禁止用 bash echo/heredoc/tee 写文件。"
)

_FILE_WRITE_TOOL_DESCRIPTION_EN = (
    "Create a new file (missing parent directories are created). A path that already exists is rejected; "
    "change existing files with file_edit_tool. Never write files with bash echo/heredoc/tee."
)


def resolve_file_write_tool_description(locale: str | None = None) -> str:
    """Resolve LLM-facing file_write_tool description."""
    if is_chinese(locale):
        return _FILE_WRITE_TOOL_DESCRIPTION_ZH
    return _FILE_WRITE_TOOL_DESCRIPTION_EN


def create_file_write_tool(
    skills: list[SkillMetadata] | None = None,
    *,
    locale: str | None = None,
) -> BaseTool:
    """创建文件写入工具

    内部使用 FileOperationService，自动处理：
    - Artifact 自动注册和实时推送
    - ArtifactTracker 记录
    - 路径安全验证
    - 策略自动选择（StorageBackendStrategy）

    Args:
        skills: MCP 技能列表（保留仅供工具创建时使用）
        locale: 提示词语言

    Returns:
        file_write_tool 工具函数

    Note:
        StorageProvider 通过 context 注入
    """

    @tool(
        "file_write_tool",
        description=resolve_file_write_tool_description(locale),
        args_schema=FileWriteInput,
    )
    @name_unsupported_arguments("file_write_tool", FileWriteInput)
    async def file_write_func(
        path: str,
        content: str,
        reason: str | None = None,
        *,  # 强制后续参数为关键字参数
        config: RunnableConfig,  # LangChain 注入的配置
    ) -> str:
        """创建新文件

        Args:
            path: 文件路径
            content: 文件内容
            reason: 操作原因（可选，用于日志）
            config: LangChain 运行时配置，包含 context

        Returns:
            操作成功消息

        Raises:
            ValueError: 参数错误
            PermissionError: 权限不足
        """
        logger.info("file_write_func called for path: %s", path)
        try:
            if _is_blank_file_content(content):
                raise ToolError(
                    message="Cannot write empty file content",
                    user_hint=(
                        "The file content is empty or whitespace-only. "
                        "Please provide the actual file content you want to write."
                    ),
                )

            # 检查文件大小（5MB 限制）
            content_bytes = content.encode("utf-8")
            content_size = len(content_bytes)
            if content_size > MAX_FILE_WRITE_SIZE_BYTES:
                size_mb = content_size / 1024 / 1024
                raise ToolError(
                    message=f"File content too large: {size_mb:.2f}MB exceeds 5MB limit",
                    user_hint=(
                        f"The file you're trying to create is {size_mb:.2f}MB, which exceeds the 5MB limit. "
                        "Please reduce the content size or split it into multiple smaller files."
                    ),
                )

            executor = ensure_executor(config)

            context = OperationContext(
                operation=OperationType.CREATE,
                executor=executor,
                skills=skills or [],
                path=path,
                file_text=content,
                reason=reason,  # 操作原因（日志）
            )

            # 创建服务并执行
            service = FileOperationService(context)
            result = await service.execute()
            return result

        except ToolError:
            # ToolError 已经包含友好提示，直接传播
            raise
        except FileExistsError as e:
            # 路径已存在：本工具只创建，修改已有文件走 file_edit_tool
            raise ToolError(
                message=str(e),
                user_hint=(
                    "This path already exists and file_write_tool only creates new files. "
                    "Use file_edit_tool to change it, or choose a different path."
                ),
            ) from e
        except PermissionError as e:
            # 权限不足（如 MCP 虚拟路径、只读文件）
            raise ToolError(
                message=str(e),
                user_hint="Permission denied. You cannot write to this path.",
            ) from e
        except ValueError as e:
            # 参数错误（如路径格式错误）或语法校验错误
            error_str = str(e).lower()
            if "syntax" in error_str:
                hint = f"Syntax validation failed. Please fix the syntax error in your content: {e}"
            else:
                hint = "Invalid parameter. Please check the file path and content."
            raise ToolError(
                message=str(e),
                user_hint=hint,
            ) from e
        except Exception as e:
            # 未预期的错误
            logger.exception(f"Unexpected error in file_write_tool: {e}")
            raise ToolError(
                message=f"Unexpected error during file write: {e}",
                user_hint="An unexpected error occurred. Please check the file path and try again.",
            ) from e

    return file_write_func
