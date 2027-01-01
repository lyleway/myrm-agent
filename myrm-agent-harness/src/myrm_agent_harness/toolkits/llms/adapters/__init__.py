"""LLM adapter layer: LangChain chat model, message converters, tool-call parsing, and schema normalization."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.llms.adapters.chat_model import TransportChatModel, clean_model_kwargs
    from myrm_agent_harness.toolkits.llms.adapters.converters import (
        convert_dict_to_message,
        convert_message_to_dict,
        create_usage_metadata,
    )
    from myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer import (
        is_gateway_param_rejection,
        sanitize_gateway_params_on_400,
    )
    from myrm_agent_harness.toolkits.llms.adapters.model_capability import ModelCapabilityDetector
    from myrm_agent_harness.toolkits.llms.adapters.schema import normalize_tool_schema
    from myrm_agent_harness.toolkits.llms.adapters.streaming import extract_reasoning_payload
    from myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers import (
        HTML_ENTITY_RE,
        FunctionCallDict,
        LLMResponseDict,
        ToolCallDict,
        clean_xml_tool_tags,
        decode_html_entities_in_args,
        decode_html_entities_str,
        parse_tool_calls,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "HTML_ENTITY_RE": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "HTML_ENTITY_RE"),
    "TransportChatModel": ("myrm_agent_harness.toolkits.llms.adapters.chat_model", "TransportChatModel"),
    "FunctionCallDict": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "FunctionCallDict"),
    "LLMResponseDict": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "LLMResponseDict"),
    "ModelCapabilityDetector": ("myrm_agent_harness.toolkits.llms.adapters.model_capability", "ModelCapabilityDetector"),
    "ToolCallDict": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "ToolCallDict"),
    "clean_model_kwargs": ("myrm_agent_harness.toolkits.llms.adapters.chat_model", "clean_model_kwargs"),
    "clean_xml_tool_tags": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "clean_xml_tool_tags"),
    "convert_dict_to_message": ("myrm_agent_harness.toolkits.llms.adapters.converters", "convert_dict_to_message"),
    "convert_message_to_dict": ("myrm_agent_harness.toolkits.llms.adapters.converters", "convert_message_to_dict"),
    "create_usage_metadata": ("myrm_agent_harness.toolkits.llms.adapters.converters", "create_usage_metadata"),
    "decode_html_entities_in_args": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "decode_html_entities_in_args"),
    "decode_html_entities_str": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "decode_html_entities_str"),
    "extract_reasoning_payload": ("myrm_agent_harness.toolkits.llms.adapters.streaming", "extract_reasoning_payload"),
    "is_gateway_param_rejection": ("myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer", "is_gateway_param_rejection"),
    "normalize_tool_schema": ("myrm_agent_harness.toolkits.llms.adapters.schema", "normalize_tool_schema"),
    "parse_tool_calls": ("myrm_agent_harness.toolkits.llms.adapters.tool_call_parsers", "parse_tool_calls"),
    "sanitize_gateway_params_on_400": ("myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer", "sanitize_gateway_params_on_400"),
}

__all__ = [
    "HTML_ENTITY_RE",
    "TransportChatModel",
    "FunctionCallDict",
    "LLMResponseDict",
    "ModelCapabilityDetector",
    "ToolCallDict",
    "clean_model_kwargs",
    "clean_xml_tool_tags",
    "convert_dict_to_message",
    "convert_message_to_dict",
    "create_usage_metadata",
    "decode_html_entities_in_args",
    "decode_html_entities_str",
    "extract_reasoning_payload",
    "is_gateway_param_rejection",
    "normalize_tool_schema",
    "parse_tool_calls",
    "sanitize_gateway_params_on_400",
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
