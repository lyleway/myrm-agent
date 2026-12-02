"""What a harness chat model asks for when a caller wants a structured answer, what it accepts back, and what it does
when the answer comes back empty.

The chain runs against a stand-in model that records the messages it was handed, so each test reads the request
the real model would have received (JSON mode itself is covered at the transport boundary in
``tests/toolkits/llms/test_structured_output_parity.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Literal, TypedDict, cast

import pytest
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable, RunnableConfig, RunnableLambda
from pydantic import BaseModel, Field

from myrm_agent_harness.toolkits.llms.utils.structured_output import (
    model_name_of,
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


def _reasoning_only(reasoning: str) -> AIMessage:
    return AIMessage(content="", additional_kwargs={"reasoning_content": reasoning})


def _stand_in_model(
    *replies: str | AIMessage,
) -> tuple[Runnable[LanguageModelInput, AIMessage], list[LanguageModelInput]]:
    """A model that answers with ``replies`` in turn (the last one again and again) and records what it was asked."""
    received: list[LanguageModelInput] = []
    answers = [AIMessage(content=reply) if isinstance(reply, str) else reply for reply in replies or (_VALID_REPLY,)]

    def answer(model_input: LanguageModelInput) -> AIMessage:
        received.append(model_input)
        return answers[min(len(received), len(answers)) - 1]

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
            "stream": False,
            "ls_structured_output_format": {"kwargs": {}, "schema": Verdict},
            "response_format": {"type": "json_object"},
        }

    def test_a_model_that_rejects_response_format_is_still_asked_by_contract_and_parser(self) -> None:
        bind_kwargs = structured_output_bind_kwargs(Verdict, skip_response_format=True)

        assert "response_format" not in bind_kwargs

    @pytest.mark.parametrize(
        ("attributes", "expected"),
        [({"model": "gpt-4o"}, "gpt-4o"), ({"model_name": "qwen-plus"}, "qwen-plus"), ({"model": ""}, ""), ({}, "")],
        ids=["model", "model-name", "empty", "none"],
    )
    def test_a_chat_model_is_named_by_the_model_it_carries(self, attributes: dict[str, str], expected: str) -> None:
        assert model_name_of(cast(BaseChatModel, SimpleNamespace(**attributes))) == expected


class TestEmptyAnswer:
    @pytest.mark.parametrize("empty", ["", "  \n"], ids=["empty", "blank"])
    async def test_an_empty_answer_is_asked_again_in_the_same_way_and_the_second_is_parsed(self, empty: str) -> None:
        model, received = _stand_in_model(empty, _VALID_REPLY)

        result = await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert result == Verdict(decision="allow", reason="ok")
        assert len(received) == 2
        assert received[1] == received[0]

    @pytest.mark.parametrize("reasoning", [_VALID_REPLY, f"```json\n{_VALID_REPLY}\n```"], ids=["plain", "fenced"])
    async def test_reasoning_that_is_a_json_document_stands_in_without_asking_again(self, reasoning: str) -> None:
        model, received = _stand_in_model(_reasoning_only(reasoning))

        result = await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert result == Verdict(decision="allow", reason="ok")
        assert len(received) == 1

    async def test_reasoning_that_is_not_a_json_document_is_not_taken_for_the_answer(self) -> None:
        model, received = _stand_in_model(_reasoning_only("weighing it up: deny"), _VALID_REPLY)

        result = await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert result == Verdict(decision="allow", reason="ok")
        assert len(received) == 2

    async def test_a_second_empty_answer_is_refused_like_any_other_reply(self) -> None:
        model, received = _stand_in_model("", "")

        with pytest.raises(OutputParserException):
            await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert len(received) == 2

    async def test_an_answer_is_asked_for_once(self) -> None:
        model, received = _stand_in_model()

        await structured_output_chain(model, Verdict, include_raw=False).ainvoke("q")

        assert len(received) == 1

    def test_a_synchronous_call_is_a_plain_ask(self) -> None:
        model, received = _stand_in_model()

        result = structured_output_chain(model, Verdict, include_raw=False).invoke("q")

        assert result == Verdict(decision="allow", reason="ok")
        assert len(received) == 1

    async def test_a_schema_nothing_validates_is_settled_the_same_way(self) -> None:
        model, received = _stand_in_model("", '{"text": "t"}')

        result = await structured_output_chain(model, Summary, include_raw=False).ainvoke("q")

        assert result == {"text": "t"}
        assert len(received) == 2

    async def test_include_raw_returns_the_settled_answer(self) -> None:
        model, _ = _stand_in_model(_reasoning_only(_VALID_REPLY))

        result = await structured_output_chain(model, Verdict, include_raw=True).ainvoke("q")

        assert result["raw"].content == _VALID_REPLY
        assert result["parsed"] == Verdict(decision="allow", reason="ok")

    async def test_both_asks_run_under_the_callers_config(self) -> None:
        turns: list[object] = []

        def answer(model_input: LanguageModelInput, config: RunnableConfig) -> AIMessage:
            turns.append(config["metadata"]["turn"])
            return AIMessage(content="" if len(turns) == 1 else _VALID_REPLY)

        chain = structured_output_chain(RunnableLambda(answer), Verdict, include_raw=False)
        await chain.ainvoke("q", config={"metadata": {"turn": 7}})

        assert turns == [7, 7]
