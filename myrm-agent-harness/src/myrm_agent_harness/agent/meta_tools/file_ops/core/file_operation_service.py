"""文件操作服务

1. 本文件的 INPUT/OUTPUT/POS 注释

[INPUT]
- strategies.strategy_factory::FileSystemStrategyFactory (POS: 文件系统策略工厂)
- validators.validator_chain::ValidatorChain (POS: 验证器链)
- observers.observer_manager::ObserverManager (POS: 观察者管理器)
- observers.snapshot_observer::SnapshotObserver (POS: 文件快照观察者,撤销支持)
- observers.format_observer::FormatObserver (POS: 编辑后自动格式化)
- observers.artifact_observer::ArtifactObserver (POS: 工件追踪)
- observers.diff_collector::DiffCollectorObserver (POS: 实时 diff 推送)
- observers.tracker_observer::TrackerObserver (POS: 生命周期记录)
- observers.activity_observer::FileActivityObserver (POS: 文件活动记录,并发冲突感知)
- operation_context::OperationContext, OperationType (POS: 操作上下文和类型)
- result_formatter::ResultFormatter, FileContent, DirectoryListing (POS: 结果格式化器)
- file_integrity_guard::get_file_integrity_guard, raise_if_integrity_rejection, raise_if_masked_writeback (POS: read/version integrity gates and masked write-back check)
- core.file_conflict_guard::check_conflict_pre_write, check_edit_conflict_pre_write (POS: 文件并发编辑冲突守卫)
- core.batch_str_replace::apply_batch_str_replace, compute_batch_edit_line_range (POS: Batch str-replace engine)
- core.file_view_service::FileViewService (POS: VIEW operation)
- validators.auto_verify::run_auto_verify (POS: Smart Auto-Verify; pyright diagnostics appended after a Python edit)
- validators.markdown_vault_write_guard::MarkdownVaultWriteGuard (POS: vault markdown FM preserve guard)
- validators.office_write_guard::OfficeWriteGuard (POS: secondary Office path text-write warnings)

[OUTPUT]
- FileOperationService: 文件操作服务类(统一的文件操作接口).VIEW 交给 FileViewService.CREATE 只创建新文件并
  notify_file_created(post_write);已存在的路径在验证阶段被拒绝.
  Appends Office fidelity warnings on CREATE and Vault/Office fidelity warnings on STR_REPLACE responses.
  Appends the Auto-Verify report (soft linter diagnostics, the write is kept) to both.

[POS]
File operation service. Provides a unified file operation interface integrating strategies, validator chains, observer pipelines, concurrency control, resource limits, security validation, and concurrent subagent conflict detection. The read side lives in FileViewService.

"""

from __future__ import annotations

import logging

from myrm_agent_harness.agent.config import DEFAULT_FILE_IO_CONFIG, FileIOConfig

from ..observers.activity_observer import FileActivityObserver
from ..observers.artifact_observer import ArtifactObserver
from ..observers.diff_collector import DiffCollectorObserver
from ..observers.format_observer import FormatObserver
from ..observers.observer_manager import ObserverManager
from ..observers.snapshot_observer import SnapshotObserver
from ..observers.tracker_observer import TrackerObserver
from ..strategies.strategy_factory import FileSystemStrategyFactory
from ..validators.validator_chain import ValidatorChain
from .batch_str_replace import apply_batch_str_replace, compute_batch_edit_line_range
from .file_conflict_guard import check_conflict_pre_write, check_edit_conflict_pre_write
from .file_integrity_guard import (
    get_file_integrity_guard,
    raise_if_integrity_rejection,
    raise_if_masked_writeback,
)
from .file_path_lock_manager import acquire_file_path_lock
from .file_view_service import FileViewService
from .operation_context import OperationContext, OperationType
from .result_formatter import ResultFormatter

logger = logging.getLogger(__name__)


class FileOperationService:
    """文件操作服务

    核心服务类,整合:
    - 文件系统策略(本地/WorkspaceFS/MCP)
    - 验证器链(路径/大小/权限/敏感文件)
    - 观察者模式(Artifact/Tracker/DiffCollector)
    - 安全控制(并发限制、资源限制)
    """

    def __init__(self, context: OperationContext, io_config: FileIOConfig | None = None) -> None:
        """初始化服务

        Args:
            context: 操作上下文
            io_config: I/O 配置(可选,默认使用全局配置)
        """
        self.context = context
        self.io_config = io_config or DEFAULT_FILE_IO_CONFIG
        self.observer_manager = ObserverManager()

        # Observer registration order matters:
        # 1. SnapshotObserver FIRST — captures original content before any modification
        # 2. ArtifactObserver — registers artifacts
        # 3. TrackerObserver — records lifecycle
        # 4. FormatObserver — auto-formats after write (must run before DiffCollector)
        # 5. DiffCollectorObserver — emits real-time diffs (sees formatted content)
        # 6. FileActivityObserver — records write activity for concurrent conflict detection
        self.observer_manager.register(SnapshotObserver())
        self.observer_manager.register(ArtifactObserver())
        self.observer_manager.register(TrackerObserver())
        self.observer_manager.register(FormatObserver())
        self.observer_manager.register(DiffCollectorObserver())
        self.observer_manager.register(FileActivityObserver())

    async def execute(self) -> str:
        """执行文件操作

        Returns:
            操作结果

        Raises:
            ValueError: 参数错误
            FileNotFoundError: 文件不存在
            PermissionError: 权限不足
        """
        # 验证上下文参数
        self.context.validate()

        # 根据操作类型分发
        if self.context.operation == OperationType.VIEW:
            return await FileViewService(self.context, self.io_config, self.observer_manager).execute()

        if self.context.operation in (OperationType.CREATE, OperationType.STR_REPLACE):
            if not self.context.path:
                raise ValueError(f"{self.context.operation} operation requires 'path' parameter")

            async with acquire_file_path_lock(self.context.path):
                if self.context.operation == OperationType.CREATE:
                    return await self._execute_create()
                return await self._execute_str_replace()

        raise ValueError(f"Unknown operation: {self.context.operation}")

    async def _execute_create(self) -> str:
        """执行 CREATE 操作：只创建新文件，已存在的路径在验证阶段即被拒绝"""
        logger.info("_execute_create called for path: %s", self.context.path)

        if not self.context.path or self.context.file_text is None:
            raise ValueError("CREATE operation requires 'path' and 'file_text' parameters")

        path = self.context.path

        # 创建策略
        strategy = FileSystemStrategyFactory.create_strategy(path, self.context.skills, executor=self.context.executor)

        # 验证(使用安全配置)
        validator_chain = ValidatorChain(strategy, io_config=self.io_config)
        await validator_chain.validate(self.context, path)

        # Concurrent subagent conflict detection (pre-write)
        conflict_warning = check_conflict_pre_write(path, 1, self.context.file_text.count("\n") + 1)

        # 增量容错语法校验 (Delta Syntax Validator)
        from ..validators.delta_syntax_validator import DeltaSyntaxValidator

        DeltaSyntaxValidator.validate(path, self.context.file_text)

        from ..validators.office_write_guard import OfficeWriteGuard

        file_text, office_warnings = OfficeWriteGuard.apply(path, self.context.file_text)

        # 写入文件
        await strategy.write_file(path, file_text)

        new_content = "\n".join(await strategy.read_file(path))
        logger.info("Calling observer_manager.notify_file_created for %s", path)
        await self.observer_manager.notify_file_created(path, new_content)

        verify_report = await self._auto_verify(path)

        # Record hash AFTER observers and verification so FormatObserver's changes are captured.
        # Re-read to get the post-formatted content; skip re-read when no
        # executor is available (guard would be None anyway).
        guard = get_file_integrity_guard(self.context.executor)
        if guard is not None:
            final_content = "\n".join(await strategy.read_file(path))
            guard.record_write(path, final_content)

        logger.info("Created file: %s", path)

        response = ResultFormatter.format_success("created", path)
        if conflict_warning:
            response = f"{response}\n\n{conflict_warning}"
        if verify_report:
            response = f"{response}\n{verify_report}"
        return self._append_office_warnings(response, office_warnings)

    async def _execute_str_replace(self) -> str:
        """执行 STR_REPLACE 操作（单事务批量 edits）"""
        if not self.context.path or not self.context.edits:
            raise ValueError("STR_REPLACE operation requires 'path' and non-empty 'edits' parameters")

        path = self.context.path

        strategy = FileSystemStrategyFactory.create_strategy(path, self.context.skills, executor=self.context.executor)

        validator_chain = ValidatorChain(strategy, io_config=self.io_config)
        await validator_chain.validate(self.context, path)

        guard = get_file_integrity_guard(self.context.executor)
        raise_if_integrity_rejection(guard, path, require_version=False)

        old_content = "\n".join(await strategy.read_file(path))
        target_anchors = [edit.old_str for edit in self.context.edits if edit.old_str] if self.context.edits else None
        raise_if_integrity_rejection(
            guard,
            path,
            disk_content=old_content,
            require_version=True,
            anchor=target_anchors,
        )

        new_content, strategies = apply_batch_str_replace(old_content, self.context.edits)
        raise_if_masked_writeback(path, old_content, new_content)
        if any(s != "exact" for s in strategies):
            logger.info(
                "Batch str_replace applied with fuzzy strategies path=%s strategies=%s",
                path,
                strategies,
            )

        from ..validators.markdown_vault_write_guard import MarkdownVaultWriteGuard

        new_content, vault_warnings = MarkdownVaultWriteGuard.apply(
            path,
            old_content,
            new_content,
        )

        from ..validators.office_write_guard import OfficeWriteGuard

        new_content, office_warnings = OfficeWriteGuard.apply(path, new_content)

        # Judged on the (old, new) pair the observers record the write under: the lines checked are the lines recorded.
        conflict_warning = check_edit_conflict_pre_write(path, old_content, new_content)

        await strategy.write_file(path, new_content)

        from ..validators.delta_syntax_validator import DeltaSyntaxValidator

        try:
            DeltaSyntaxValidator.validate(path, new_content, pre_content=old_content)
        except ValueError as e:
            await strategy.write_file(path, old_content)
            logger.warning(
                "Delta Syntax Validation failed for %s, changes rolled back. Error: %s",
                path,
                e,
            )
            raise

        await self.observer_manager.notify_file_modified(path, old_content, new_content)

        line_start, line_end = compute_batch_edit_line_range(old_content, self.context.edits)
        verify_report = await self._auto_verify(path, edit_line_start=line_start, edit_line_end=line_end)

        if guard is not None:
            final_content = "\n".join(await strategy.read_file(path))
            guard.record_write(path, final_content)

        logger.info("Replaced text in file: %s", path)

        response = ResultFormatter.format_success("replaced text in", path)
        if conflict_warning:
            response = f"{response}\n\n{conflict_warning}"
        if verify_report:
            response = f"{response}\n{verify_report}"
        return self._append_office_warnings(
            self._append_vault_warnings(response, vault_warnings),
            office_warnings,
        )

    async def _auto_verify(
        self,
        path: str,
        *,
        edit_line_start: int | None = None,
        edit_line_end: int | None = None,
    ) -> str | None:
        """Soft linter diagnostics for the file just written, to append to the response; None when there are none.

        The write is kept whatever the linter says; the model reads the report and fixes the file itself.
        """
        executor = self.context.executor
        if executor is None:
            return None

        from ..validators.auto_verify import run_auto_verify

        return await run_auto_verify(
            executor,
            path,
            edit_line_start=edit_line_start,
            edit_line_end=edit_line_end,
        )

    @staticmethod
    def _append_vault_warnings(response: str, warnings: list[str]) -> str:
        if not warnings:
            return response
        warning_lines = "\n".join(f"Vault: {item}" for item in warnings)
        return f"{response}\n\n{warning_lines}"

    @staticmethod
    def _append_office_warnings(response: str, warnings: list[str]) -> str:
        if not warnings:
            return response
        warning_lines = "\n".join(f"Office: {item}" for item in warnings)
        return f"{response}\n\n{warning_lines}"
