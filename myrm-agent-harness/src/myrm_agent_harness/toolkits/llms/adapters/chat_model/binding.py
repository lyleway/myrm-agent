"""Tool-binding assembly for TransportChatModel.

[INPUT]
- adapters.schema::normalize_tool_schema (POS: provider-compatible OpenAI tool schemas)
- adapters.model_capability::ModelCapabilityDetector (POS: whether an endpoint accepts a constrained tool-call transport, imported lazily)
- adapters.gateway_normalizer::is_transport_stripped (POS: whether a gateway strips constrained transports, imported lazily)

[OUTPUT]
- tool_bind_kwargs(): the keyword arguments ``bind_tools`` hands to ``bind`` (tool-schema conversion, tool-choice normalization, constrained tool-call transport)

[POS]
Pure assembly with no provider call. ``TransportChatModel.bind_tools`` in ``model.py`` keeps the LangChain-facing signature
and delegates here. Structured output has its own module, ``utils.structured_output``, shared with the models that wrap this one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from myrm_agent_harness.toolkits.llms.adapters.schema import normalize_tool_schema

logger = logging.getLogger(__name__)

JsonObject = dict[str, object]


def tool_bind_kwargs(
    tools: Sequence[JsonObject | type | BaseTool | Callable[..., object]],
    *,
    model_id: str,
    api_base: str,
    custom_llm_provider: str,
    tool_choice: str | JsonObject | None,
    parallel_tool_calls: bool | None,
    extra: JsonObject,
) -> JsonObject:
    """Keyword arguments for ``bind``: OpenAI tool schemas, tool choice and, where supported, a constrained transport."""
    logger.debug(f"bind_tools called with {len(tools) if tools else 0} tools")
    openai_tools: list[JsonObject] = []
    for t in tools:
        if isinstance(t, dict) and "function" in t:
            openai_tools.append(normalize_tool_schema(t, model_name=model_id))
        else:
            try:
                openai_tools.append(normalize_tool_schema(convert_to_openai_tool(t), model_name=model_id))
            except Exception as e:
                logger.warning(
                    "Failed to convert tool %s: %s",
                    getattr(t, "name", t),
                    e,
                )
                continue

    tool_choice_param: str | JsonObject | None = None
    if tool_choice in ("auto", "any"):
        tool_choice_param = "auto"
    elif tool_choice == "none":
        tool_choice_param = "none"
    elif tool_choice == "required":
        tool_choice_param = "required"
    elif isinstance(tool_choice, str):
        # Specific tool name requested
        tool_choice_param = {"type": "function", "function": {"name": tool_choice}}
    elif isinstance(tool_choice, dict):
        tool_choice_param = tool_choice

    bind_kwargs: JsonObject = {"tools": openai_tools}
    if not openai_tools:
        logger.debug(
            "bind_tools produced no OpenAI tools after conversion (input count=%s)",
            len(tools),
        )
    if tool_choice_param:
        bind_kwargs["tool_choice"] = tool_choice_param
    if parallel_tool_calls is not None:
        bind_kwargs["parallel_tool_calls"] = parallel_tool_calls

    # Local weak model grammar / structured output constraint transport
    from myrm_agent_harness.toolkits.llms.adapters.gateway_normalizer import (
        is_transport_stripped,
    )
    from myrm_agent_harness.toolkits.llms.adapters.model_capability import (
        ModelCapabilityDetector,
    )

    detector = ModelCapabilityDetector()
    if (
        openai_tools
        and detector.supports_json_schema_constrained_tool_calls(
            provider=custom_llm_provider,
            model=model_id,
            base_url=api_base,
        )
        and "response_format" not in extra
        and not is_transport_stripped(model=model_id, base_url=api_base)
    ):
        # Inject constrained tool call array schema for local llama-server/ollama/vLLM endpoints
        bind_kwargs["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "tool_calls_transport",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "tool_calls": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "arguments": {"type": "object"},
                                },
                                "required": ["name", "arguments"],
                            },
                        }
                    },
                    "required": ["tool_calls"],
                },
            },
        }

    bind_kwargs.update(extra)

    return bind_kwargs
