"""Structured output for the harness chat models: JSON mode, the reply contract and the parser.

[INPUT]
- langchain_core (POS: messages, prompt values, runnables and output parsers the chain is built from)
- utils.model_kwargs::should_skip_response_format (POS: whether a model rejects ``response_format``)

[OUTPUT]
- StructuredOutputMixin: the one ``with_structured_output`` of the transport model, the key pool and privacy routing
- structured_output_bind_kwargs() / structured_output_chain(): the JSON-mode binding arguments and the chain behind them

[POS]
A Pydantic schema reaches the model three ways at once, so the answer does not depend on the model's habits: the
provider's JSON mode, the schema's format instructions at the tail of the last human message, and a parser that
raises on anything that is not that JSON. Any other schema (a dict, a dataclass, none) keeps JSON mode and the lenient
JSON parser: nothing validates its shape, so there is no format to promise in words. LangChain's default asks the
model to call a tool named after the schema with ``tool_choice=auto``, which a model is free to ignore; a wrapper
that kept it would answer differently from the transport model it wraps, so the key pool and privacy routing inherit
this method and the fallback wrapper hands it to its main model. The arguments of a binding travel through a wrapper
to whichever model answers, which leaves the wrapper's own routing intact.
"""

from __future__ import annotations

from functools import partial
from operator import itemgetter
from typing import TYPE_CHECKING, cast

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, convert_to_messages
from langchain_core.output_parsers import JsonOutputParser, PydanticOutputParser
from langchain_core.runnables import Runnable, RunnableLambda, RunnableMap, RunnablePassthrough
from langchain_core.utils.pydantic import is_basemodel_subclass
from pydantic import BaseModel

from myrm_agent_harness.toolkits.llms.utils.model_kwargs import should_skip_response_format

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

JsonObject = dict[str, object]


def structured_output_bind_kwargs(schema: JsonObject | type | None, *, skip_response_format: bool) -> JsonObject:
    """Keyword arguments for ``bind`` that put the model in JSON mode for ``schema``."""
    bind_kwargs: JsonObject = {
        "_json_mode_fallback": True,
        "stream": False,
        "ls_structured_output_format": {"kwargs": {}, "schema": schema},
    }
    if not skip_response_format:
        bind_kwargs["response_format"] = {"type": "json_object"}
    return bind_kwargs


def _with_reply_contract(model_input: LanguageModelInput, *, contract: str) -> list[BaseMessage]:
    """``model_input`` with ``contract`` at its very end, where the model reads it last.

    The system prompt and every earlier message stay as they are, so a provider's prompt-prefix cache still hits. The
    messages are copied rather than changed: callers reuse theirs.
    """
    # A bare string is one human turn; ``convert_to_messages`` would read it character by character.
    messages = [HumanMessage(content=model_input)] if isinstance(model_input, str) else convert_to_messages(model_input)
    last = messages[-1] if messages else None
    if not isinstance(last, HumanMessage):
        return [*messages, HumanMessage(content=contract)]
    content = last.content
    merged = f"{content}\n\n{contract}" if isinstance(content, str) else [*content, {"type": "text", "text": contract}]
    return [*messages[:-1], last.model_copy(update={"content": merged})]


def _reply_contract_step(contract: str) -> Runnable[LanguageModelInput, list[BaseMessage]]:
    """The chain step that appends ``contract`` to a model input."""
    append = partial(_with_reply_contract, contract=contract)

    async def append_async(model_input: LanguageModelInput) -> list[BaseMessage]:
        return append(model_input)

    return RunnableLambda(append, afunc=append_async, name="reply_contract")


def structured_output_chain[BM: BaseModel](
    llm: Runnable[LanguageModelInput, AIMessage],
    schema: JsonObject | type[BM] | type | None,
    *,
    include_raw: bool,
) -> Runnable[LanguageModelInput, JsonObject | BM]:
    """Chain the JSON-mode ``llm`` into the parser that matches ``schema``; a Pydantic schema is also put in words."""
    asking: Runnable[LanguageModelInput, AIMessage] = llm
    if isinstance(schema, type) and is_basemodel_subclass(schema):
        # schema is guaranteed to be Type[BaseModel] when is_basemodel_subclass holds
        output_parser: PydanticOutputParser[BaseModel] | JsonOutputParser = PydanticOutputParser(
            pydantic_object=cast(type[BaseModel], schema)
        )
        asking = _reply_contract_step(output_parser.get_format_instructions()) | llm
    else:
        output_parser = JsonOutputParser()

    if include_raw:
        parser_assign = RunnablePassthrough.assign(
            parsed=itemgetter("raw") | output_parser, parsing_error=lambda _: None
        )
        parser_none = RunnablePassthrough.assign(parsed=lambda _: None)
        parser_with_fallback = parser_assign.with_fallbacks([parser_none], exception_key="parsing_error")
        return RunnableMap(raw=asking) | parser_with_fallback

    return asking | output_parser


class StructuredOutputMixin:
    """``with_structured_output`` of a harness chat model; list it before ``BaseChatModel`` in the bases."""

    def with_structured_output[BM: BaseModel](
        self,
        schema: JsonObject | type[BM] | type | None = None,
        *,
        include_raw: bool = False,
        **kwargs: object,
    ) -> Runnable[LanguageModelInput, JsonObject | BM]:
        if kwargs:
            raise ValueError(f"Received unsupported arguments {kwargs}")
        # The mixin is composed into a ``BaseChatModel``, so ``bind`` and the model name are there.
        chat_model = cast("BaseChatModel", self)
        model_name = str(getattr(chat_model, "model", None) or getattr(chat_model, "model_name", None) or "")
        bind_kwargs = structured_output_bind_kwargs(
            schema, skip_response_format=should_skip_response_format(model_name)
        )
        return structured_output_chain(chat_model.bind(**bind_kwargs), schema, include_raw=include_raw)
