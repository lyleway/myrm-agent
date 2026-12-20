"""VIEW operation of the file tools.

[INPUT]
- strategies.strategy_factory::FileSystemStrategyFactory (POS: file-system strategy factory)
- validators.validator_chain::ValidatorChain (POS: validator chain)
- observers.observer_manager::ObserverManager (POS: observer manager)
- operation_context::OperationContext, ViewRange (POS: operation context and view range)
- result_formatter::ResultFormatter, FileContent, DirectoryListing (POS: result formatter)
- file_integrity_guard::get_file_integrity_guard (POS: records what the model has read, for the read-before-edit gate)
- context_management.infra.session_lock::get_current_chat_id (POS: current chat context)
- utils.file_utils::parse_path_with_range (POS: the path and the validated range of a path argument: lines of a file, entries of a directory)
- core.security.tool_registry::strip_read_range (POS: the file path of a path argument, without its ``:START-END`` range, for display)
- utils.token_estimation::estimate_content_tokens (POS: token estimate of the lines an archived-context read asks for)
- utils.line_endings::view_lines (POS: the lines a view counts, so a range read is charged for the lines its range selects)
- context_management.infra.archive_reference::is_context_archive_path (POS: only archived context has a read budget)
- context_management.tracking.archive_restore_runtime::evaluate_archive_refetch_for_path (POS: archived-context read budget)
- core.archive_restore_guard::evaluate_archive_full_read_before_content, format_archive_restore_block (POS: archive restore read guard)
- core.read_semaphore::get_read_semaphore (POS: read concurrency control)

[OUTPUT]
- FileViewService: reads one or several paths (files with an optional line range, directories with an optional entry
  range, paged to ``max_read_chars``) under a concurrency limit, records full reads and range reads with the
  integrity guard, and notifies the observers.

[POS]
Read side of the file tools, split from FileOperationService so the write side (create, str_replace) stays focused.
"""

from __future__ import annotations

import asyncio
import logging

from myrm_agent_harness.agent.config import FileIOConfig
from myrm_agent_harness.agent.context_management.infra.archive_reference import (
    is_context_archive_path,
)
from myrm_agent_harness.agent.context_management.infra.session_lock import (
    get_current_chat_id,
)
from myrm_agent_harness.core.security.tool_registry import strip_read_range
from myrm_agent_harness.utils.token_estimation import (
    estimate_content_tokens,
)

from ..observers.observer_manager import ObserverManager
from ..strategies.strategy_factory import FileSystemStrategyFactory
from ..utils.file_utils import parse_path_with_range
from ..utils.line_endings import view_lines
from ..validators.validator_chain import ValidatorChain
from .archive_restore_guard import (
    evaluate_archive_full_read_before_content,
    format_archive_restore_block,
)
from .file_integrity_guard import get_file_integrity_guard
from .operation_context import OperationContext, ViewRange
from .read_semaphore import get_read_semaphore
from .result_formatter import DirectoryListing, FileContent, ResultFormatter

logger = logging.getLogger(__name__)


class FileViewService:
    """VIEW operation: files (optionally a line range) and directory listings (optionally an entry range)."""

    def __init__(
        self,
        context: OperationContext,
        io_config: FileIOConfig,
        observer_manager: ObserverManager,
    ) -> None:
        self.context = context
        self.io_config = io_config
        self.observer_manager = observer_manager

    async def execute(self) -> str:
        """执行 VIEW 操作(支持批量并发读取,带并发限制)"""
        #  安全性:限制并发读取数量
        if len(self.context.paths) > self.io_config.max_concurrent_reads:
            logger.warning(
                "Concurrent read count (%d) exceeds limit (%d). Processing in batches.",
                len(self.context.paths),
                self.io_config.max_concurrent_reads,
            )

        # 获取当前事件循环的读取信号量
        semaphore = await get_read_semaphore(self.io_config)

        # 使用信号量控制并发读取
        async def _read_with_semaphore(path_str: str) -> str | Exception:
            async with semaphore:
                try:
                    return await self._view_single_path(path_str)
                except Exception as e:
                    return e

        # 并发读取多个文件
        tasks = [_read_with_semaphore(path_str) for path_str in self.context.paths]
        results = await asyncio.gather(*tasks)

        # 处理异常
        formatted_results: list[str] = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                path_str = self.context.paths[i]
                error_msg = f" Error reading {path_str}: {result}"
                formatted_results.append(error_msg)
                logger.error(error_msg, exc_info=result)
            else:
                formatted_results.append(result)

        # 格式化多个结果
        return ResultFormatter.format_multiple_results(formatted_results)

    async def _view_single_path(self, path_str: str) -> str:
        """查看单个路径

        Args:
            path_str: 路径字符串(可能带范围：文件的行号范围，或目录的条目号范围)

        Returns:
            格式化后的内容
        """
        # 解析路径和范围
        resolved_path, view_range = parse_path_with_range(path_str)

        # 提取显示路径(不含范围)
        display_path = strip_read_range(path_str)

        # 创建策略
        strategy = FileSystemStrategyFactory.create_strategy(
            resolved_path, self.context.skills, executor=self.context.executor
        )

        # 验证(使用安全配置)
        validator_chain = ValidatorChain(strategy, io_config=self.io_config, ranged_read=view_range is not None)
        await validator_chain.validate(self.context, resolved_path)

        # 检查是否是目录
        if await strategy.is_directory(resolved_path):
            entries = await strategy.list_directory(resolved_path)
            listing = DirectoryListing(
                path=resolved_path,
                display_path=display_path,
                entries=entries,
                view_range=view_range,
                max_chars=self.io_config.max_read_chars,
            )
            return ResultFormatter.format_directory_listing(listing)

        pre_read_archive_decision = await evaluate_archive_full_read_before_content(
            strategy=strategy,
            resolved_path=resolved_path,
            view_range=view_range,
        )
        if pre_read_archive_decision is not None:
            decision, estimated_content_tokens = pre_read_archive_decision
            return format_archive_restore_block(
                decision,
                archive_path=resolved_path,
                estimated_tokens=estimated_content_tokens,
            )

        # 读取文件（返回完整行；行号范围切片统一由 ResultFormatter 处理，
        # 以正确报告总行数与续读 offset——strategy 层不二次切片）
        lines = await strategy.read_file(resolved_path)
        if is_context_archive_path(resolved_path):
            blocked = self._archive_refetch_block(resolved_path, lines, view_range)
            if blocked is not None:
                return blocked

        # A line-range read records the hash of the whole file, as the version gate compares the file, not the slice.
        guard = get_file_integrity_guard(self.context.executor)
        if guard is not None:
            guard.record_read(resolved_path, "\n".join(lines))

        # 通知观察者
        await self.observer_manager.notify_file_viewed(resolved_path)

        # 格式化输出
        content = FileContent(
            path=resolved_path,
            display_path=display_path,
            lines=lines,
            view_range=view_range,
        )
        return ResultFormatter.format_file_content(
            content,
            max_line_length=self.io_config.max_read_line_length,
        )

    @staticmethod
    def _archive_refetch_block(resolved_path: str, lines: list[str], view_range: ViewRange | None) -> str | None:
        """The block that refuses a read of archived context past its budget, or ``None`` when the read may go on.

        The read is charged for the lines its range selects (the whole file without one), counted as the view counts
        them (a bare CR ends a line) and before the line clamp and the page cap shorten what is delivered. It is not
        charged for the whole archive: a range read of a large archive is not billed for the rest of it.
        """
        from myrm_agent_harness.agent.context_management.tracking.archive_restore_runtime import (
            evaluate_archive_refetch_for_path,
        )

        shown = view_lines(lines)
        if view_range is not None:
            start_idx, end_idx = view_range.to_slice(len(shown))
            shown = shown[start_idx:end_idx]
        estimated_tokens = estimate_content_tokens("\n".join(shown))
        decision = evaluate_archive_refetch_for_path(
            resolved_path,
            estimated_tokens=estimated_tokens,
            current_chat_id=get_current_chat_id(),
            is_range_read=view_range is not None,
        )
        if decision.allowed:
            return None
        return format_archive_restore_block(decision, archive_path=resolved_path, estimated_tokens=estimated_tokens)
