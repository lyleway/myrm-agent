"""What a harness chat model asks for when a caller wants a structured answer, and what it accepts back.

The chain runs against a stand-in model that records the messages it was handed, so each test reads the request
the real model would have received (JSON mode itself is covered at the transport boundary in
``tests/toolkits/llms/test_structured_output_parity.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, TypedDict

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, Field

from myrm_agent_harness.toolkits.llms.utils.structured_output import (
    structured_output_bind_kwargs,
    structured_output_chain,
)


class Verdict(BaseModel):
    decision: Literal["allow", "deny"] = Field(description="The decision")
    reason: str = Field(description="Why")


class Item(TypedDict):
    name: str


@dataclass
class Summary:
    text: str


_CONTRACT = PydanticOutputParser(pydantic_object=Verdict).get_format_instructions()
_VALID_REPLY = json.dumps({"decision": "allow", "reason": "ok"})


def _stand_in_model(
    reply: str = _VALID_REPLY,
) -> tuple[Runnable[LanguageModelInput, AIMessage], list[LanguageModelInput]]:
    received: list[LanguageModelInput] = []

    def answer(model_input: LanguageModelInput) -> AIMessage:
        received.append(model_input)
        return AIMessage(content=reply)

    return RunnableLambda(answer), received


async def _received_by_model(model_input: LanguageModelInput) -> list[BaseMessage]:
    model, received = _stand_in_model()
    await structured_output_chain(model, Verdict, include_raw=False).ainvoke(model_input)
    (messages,) = received
    assert isinstance(messages, list)
    return messages


class TestReplyContractPlacement:
    async def test_contract_ends_the_last_human_message_and_nothing_else_changes(self) -> None:
        system, human = SystemMessage(content="system rules"), HumanMessage(content="question")

        messages = await _received_by_model([system, human])

        assert messages[0] is system
        assert messages[1].content == f"question\n\n{_CONTRACT}"
        assert human.content == "question"

    async def test_earlier_turns_are_the_callers_own_objects_so_a_prompt_prefix_cache_still_hits(self) -> None:
        turns = [HumanMessage(content="a"), AIMessage(content="b"), HumanMessage(content="c")]

        messages = await _received_by_model(turns)

        assert messages[:2] == turns[:2]
        assert all(sent is original for sent, original in zip(messages[:2], turns[:2], strict=True))

    async def test_a_bare_string_is_one_human_turn(self) -> None:
        messages = await _received_by_model("question")

        assert messages == [HumanMessage(content=f"question\n\n{_CONTRACT}")]

    async def test_a_multimodal_last_turn_keeps_its_blocks_and_gains_a_text_block(self) -> None:
        blocks = [
            {"type": "text", "text": "look"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
        ]

        messages = await _received_by_model([HumanMessage(content=blocks)])

        assert messages[-1].content == [*blocks, {"type": "text", "text": _CONTRACT}]

    @pytest.mark.parametrize("model_input", [[], [AIMessage(content="done")]], ids=["empty", "ends-with-assistant"])
    async def test_without_a_human_turn_to_end_the_contract_becomes_one(self, model_input: list[BaseMessage]) -> None:
        messages = await _received_by_model(model_input)

        assert messages == [*model_input, HumanMessage(content=_CONTRACT)]

    async def test_a_prompt_value_is_read_as_its_messages(self) -> None:
        prompt = ChatPromptTemplate.from_messages([("system", "rules"), ("human", "{question}")]).invoke(
            {"question": "ask"}
        )

        messages = await _received_by_model(prompt)

        assert [type(message) for message in messages] == [SystemMessage, HumanMessage]
        assert messages[-1].content == f"ask\n\n{_CONTRACT}"


class TestReplyContractWording:
    async def test_a_model_schema_is_asked_for_with_its_own_format_instructions(self) -> None:
        messages = await _received_by_model("q")

        text = str(messages[-1].content)
        assert '"decision"' in text and "The decision" in text and "Why" in text

    @pytest.mark.parametrize(
        "schema",
        [None, {"type": "object", "properties": {"name": {"type": "string"}}}, Item, Summary],
        ids=["no-schema", "json-schema-dict", "typed-dict", "dataclass"],
    )
    async def test_a_schema_nothing_validates_is_not_given_a_contract(self, schema: object) -> None:
        # Its reply is read by the lenient JSON parser, so there is no shape to promise.
        model, received = _stand_in_model()

        await structured_output_chain(model, schema, include_raw=False).ainvoke("q")

        assert received == ["q"]


class TestParsing:
    async def test_a_valid_reply_is_the_parsed_schema(self) -> None:
        model, _ = _stand_in_model()

        result = await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert result == Verdict(decision="allow", reason="ok")

    async def test_a_schema_nothing_validates_yields_the_parsed_json_as_is(self) -> None:
        model, _ = _stand_in_model('{"text": "t"}')

        result = await structured_output_chain(model, Summary, include_raw=False).ainvoke("q")

        assert result == {"text": "t"}

    @pytest.mark.parametrize("reply", ["allow", "Sure! deny", '{"decision": "maybe", "reason": "x"}', ""])
    async def test_anything_but_the_contract_raises_instead_of_being_guessed_at(self, reply: str) -> None:
        model, _ = _stand_in_model(reply)

        with pytest.raises(OutputParserException):
            await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

    async def test_include_raw_returns_raw_parsed_and_no_error_for_a_valid_reply(self) -> None:
        model, _ = _stand_in_model()

        result = await structured_output_chain(model, Verdict, include_raw=True).ainvoke("q")

        assert result["raw"].content == _VALID_REPLY
        assert result["parsed"] == Verdict(decision="allow", reason="ok")
        assert result["parsing_error"] is None

    async def test_include_raw_reports_the_parse_failure_instead_of_raising(self) -> None:
        model, _ = _stand_in_model("deny")

        result = await structured_output_chain(model, Verdict, include_raw=True).ainvoke("q")

        assert result["raw"].content == "deny"
        assert result["parsed"] is None
        assert isinstance(result["parsing_error"], OutputParserException)


class TestJsonModeBinding:
    def test_json_mode_is_bound_with_the_schema_for_tracing(self) -> None:
        bind_kwargs = structured_output_bind_kwargs(Verdict, skip_response_format=False)

        assert bind_kwargs == {
            "_json_mode_fallback": True,
            "stream": False,
            "ls_structured_output_format": {"kwargs": {}, "schema": Verdict},
            "response_format": {"type": "json_object"},
        }

    def test_a_model_that_rejects_response_format_is_still_asked_by_contract_and_parser(self) -> None:
        bind_kwargs = structured_output_bind_kwargs(Verdict, skip_response_format=True)

        assert "response_format" not in bind_kwargs
