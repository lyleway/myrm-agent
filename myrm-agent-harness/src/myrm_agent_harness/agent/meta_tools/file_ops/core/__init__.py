"""Text Editor core business logic module.

[INPUT]
- file_ops/observers, validators, strategies: file operation sub-domains
- toolkits (storage, shared exceptions) / utils (crypto, db, coercion)

[OUTPUT]
- FileOperationService: file operation service (vault markdown FM preserve +
  Office text-write warnings, archive context read guards)
- FileIntegrityGuard / get_file_integrity_guard: read-before-write + content-hash
  version gates, per-agent tracking
- OperationContext / OperationType / StrReplaceEdit / ViewRange: edit context
- ResultFormatter: FileContent / DirectoryListing / ResultFormatter result types
- normalize_edits_payload / merge_edits_for_diff: file_edit payload normalizer
- build_multimodal_result / append_media_text_parts / process_text_paths:
  file_read execution handlers
- truncate_file_output: file_read output truncation
- append_mcp_docs_next_step_hint / is_mcp_function_doc_batch: MCP batch-read hint

[POS]
file_ops 核心业务逻辑子包。聚合工具执行时的核心服务、编辑上下文、读取处理
与校验抽象，供 file_edit_tool / file_read_tool / file_write_tool 门面消费。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.file_ops.core.file_edit_normalizer import (
        merge_edits_for_diff,
        normalize_edits_payload,
    )
    from myrm_agent_harness.agent.meta_tools.file_ops.core.file_integrity_guard import (
        FileIntegrityGuard,
        get_file_integrity_guard,
    )
    from myrm_agent_harness.agent.meta_tools.file_ops.core.file_operation_service import FileOperationService
    from myrm_agent_harness.agent.meta_tools.file_ops.core.file_read import (
        append_media_text_parts,
        build_multimodal_result,
        process_text_paths,
        truncate_file_output,
    )
    from myrm_agent_harness.agent.meta_tools.file_ops.core.mcp_read_next_step_hint import (
        append_mcp_docs_next_step_hint,
        is_mcp_function_doc_batch,
    )
    from myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context import (
        OperationContext,
        OperationType,
        StrReplaceEdit,
        ViewRange,
    )
    from myrm_agent_harness.agent.meta_tools.file_ops.core.result_formatter import ResultFormatter

_EXPORTS: dict[str, tuple[str, str]] = {
    "FileIntegrityGuard": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_integrity_guard", "FileIntegrityGuard"),
    "FileOperationService": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_operation_service", "FileOperationService"),
    "OperationContext": ("myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context", "OperationContext"),
    "OperationType": ("myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context", "OperationType"),
    "ResultFormatter": ("myrm_agent_harness.agent.meta_tools.file_ops.core.result_formatter", "ResultFormatter"),
    "StrReplaceEdit": ("myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context", "StrReplaceEdit"),
    "ViewRange": ("myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context", "ViewRange"),
    "append_mcp_docs_next_step_hint": ("myrm_agent_harness.agent.meta_tools.file_ops.core.mcp_read_next_step_hint", "append_mcp_docs_next_step_hint"),
    "append_media_text_parts": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_read", "append_media_text_parts"),
    "build_multimodal_result": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_read", "build_multimodal_result"),
    "get_file_integrity_guard": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_integrity_guard", "get_file_integrity_guard"),
    "is_mcp_function_doc_batch": ("myrm_agent_harness.agent.meta_tools.file_ops.core.mcp_read_next_step_hint", "is_mcp_function_doc_batch"),
    "merge_edits_for_diff": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_edit_normalizer", "merge_edits_for_diff"),
    "normalize_edits_payload": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_edit_normalizer", "normalize_edits_payload"),
    "process_text_paths": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_read", "process_text_paths"),
    "truncate_file_output": ("myrm_agent_harness.agent.meta_tools.file_ops.core.file_read", "truncate_file_output"),
}

__all__ = [
    "FileIntegrityGuard",
    "FileOperationService",
    "OperationContext",
    "OperationType",
    "ResultFormatter",
    "StrReplaceEdit",
    "ViewRange",
    "append_mcp_docs_next_step_hint",
    "append_media_text_parts",
    "build_multimodal_result",
    "get_file_integrity_guard",
    "is_mcp_function_doc_batch",
    "merge_edits_for_diff",
    "normalize_edits_payload",
    "process_text_paths",
    "truncate_file_output",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
