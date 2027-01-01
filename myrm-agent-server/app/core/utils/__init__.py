"""Core Utilities

业务特有的工具函数模块
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.utils import extract_file_id_from_url
    from myrm_agent_harness.utils.errors import ToolError

    from app.core.utils.chat_utils import (
        ChatHistory,
        ChatHistoryReq,
        convert_chat_history,
        extract_answer_text,
        extract_completion_text,
        parse_judge_json,
    )
    from app.core.utils.errors import (
        MyrmError,
        StandardHTTPException,
        authentication_error,
        conflict_error,
        external_service_error,
        field_validation_error,
        fold_user_home_paths,
        format_error_message,
        handle_llm_exception,
        internal_error,
        log_and_format_error,
        not_found_error,
        permission_error,
        redact_error_payload,
        register_exception_handlers,
        service_unavailable_error,
        timeout_error,
        unauthorized_error,
        unprocessable_error,
        validation_error,
    )
    from app.core.utils.files_utils import read_image_as_base64
    from app.core.utils.response_utils import ResponseUtils, list_response, paginated_response, success_response

_EXPORTS: dict[str, tuple[str, str]] = {
    "ChatHistory": ("app.core.utils.chat_utils", "ChatHistory"),
    "ChatHistoryReq": ("app.core.utils.chat_utils", "ChatHistoryReq"),
    "convert_chat_history": ("app.core.utils.chat_utils", "convert_chat_history"),
    "extract_answer_text": ("app.core.utils.chat_utils", "extract_answer_text"),
    "extract_completion_text": ("app.core.utils.chat_utils", "extract_completion_text"),
    "parse_judge_json": ("app.core.utils.chat_utils", "parse_judge_json"),
    "extract_file_id_from_url": ("myrm_agent_harness.utils", "extract_file_id_from_url"),
    "read_image_as_base64": ("app.core.utils.files_utils", "read_image_as_base64"),
    "list_response": ("app.core.utils.response_utils", "list_response"),
    "paginated_response": ("app.core.utils.response_utils", "paginated_response"),
    "ResponseUtils": ("app.core.utils.response_utils", "ResponseUtils"),
    "success_response": ("app.core.utils.response_utils", "success_response"),
    "MyrmError": ("app.core.utils.errors", "MyrmError"),
    "register_exception_handlers": ("app.core.utils.errors", "register_exception_handlers"),
    "ToolError": ("myrm_agent_harness.utils.errors", "ToolError"),
    "StandardHTTPException": ("app.core.utils.errors", "StandardHTTPException"),
    "validation_error": ("app.core.utils.errors", "validation_error"),
    "field_validation_error": ("app.core.utils.errors", "field_validation_error"),
    "not_found_error": ("app.core.utils.errors", "not_found_error"),
    "authentication_error": ("app.core.utils.errors", "authentication_error"),
    "unauthorized_error": ("app.core.utils.errors", "unauthorized_error"),
    "permission_error": ("app.core.utils.errors", "permission_error"),
    "conflict_error": ("app.core.utils.errors", "conflict_error"),
    "unprocessable_error": ("app.core.utils.errors", "unprocessable_error"),
    "internal_error": ("app.core.utils.errors", "internal_error"),
    "service_unavailable_error": ("app.core.utils.errors", "service_unavailable_error"),
    "timeout_error": ("app.core.utils.errors", "timeout_error"),
    "external_service_error": ("app.core.utils.errors", "external_service_error"),
    "fold_user_home_paths": ("app.core.utils.errors", "fold_user_home_paths"),
    "format_error_message": ("app.core.utils.errors", "format_error_message"),
    "log_and_format_error": ("app.core.utils.errors", "log_and_format_error"),
    "handle_llm_exception": ("app.core.utils.errors", "handle_llm_exception"),
    "redact_error_payload": ("app.core.utils.errors", "redact_error_payload"),
}

__all__ = [
    "ChatHistory",
    "ChatHistoryReq",
    "convert_chat_history",
    "extract_answer_text",
    "extract_completion_text",
    "parse_judge_json",
    "extract_file_id_from_url",
    "read_image_as_base64",
    "list_response",
    "paginated_response",
    "ResponseUtils",
    "success_response",
    "MyrmError",
    "register_exception_handlers",
    "ToolError",
    "StandardHTTPException",
    "validation_error",
    "field_validation_error",
    "not_found_error",
    "authentication_error",
    "unauthorized_error",
    "permission_error",
    "conflict_error",
    "unprocessable_error",
    "internal_error",
    "service_unavailable_error",
    "timeout_error",
    "external_service_error",
    "fold_user_home_paths",
    "format_error_message",
    "log_and_format_error",
    "handle_llm_exception",
    "redact_error_payload",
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
