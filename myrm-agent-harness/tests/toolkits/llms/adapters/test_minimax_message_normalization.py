from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, BaseMessage, ChatMessage, HumanMessage, SystemMessage

from myrm_agent_harness.toolkits.llms.adapters.chat_model import TransportChatModel
from myrm_agent_harness.toolkits.llms.adapters.converters import convert_dict_to_message, convert_message_to_dict


def test_message_name_round_trip() -> None:
    message = SystemMessage(content="You are helpful.", name="MiniMax AI")

    message_dict = convert_message_to_dict(message)
    restored = convert_dict_to_message(message_dict)

    assert message_dict["role"] == "system"
    assert message_dict["name"] == "MiniMax AI"
    assert isinstance(restored, SystemMessage)
    assert restored.content == "You are helpful."
    assert restored.name == "MiniMax AI"


def _minimax_model() -> TransportChatModel:
    return TransportChatModel.model_construct(
        client=MagicMock(),
        model="minimax/MiniMax-M2.5",
        api_base="https://api.minimaxi.com/v1",
        custom_llm_provider="minimax",
    )


def test_minimax_request_keeps_every_system_message_in_place() -> None:
    messages = [
        SystemMessage(content="You are a concise assistant."),
        HumanMessage(content="Hello"),
        SystemMessage(content="Answer in one paragraph."),
        AIMessage(content="Hi there."),
    ]

    message_dicts, params = _minimax_model()._create_message_dicts(messages, stop=None)

    assert params["api_base"] == "https://api.minimaxi.com/v1"
    assert [(entry["role"], entry["content"]) for entry in message_dicts] == [
        ("system", "You are a concise assistant."),
        ("user", "Hello"),
        ("system", "Answer in one paragraph."),
        ("assistant", "Hi there."),
    ]


def test_minimax_chat_message_system_role_stays_a_system_message() -> None:
    messages = [
        ChatMessage(content="You are a concise assistant.", role="system"),
        HumanMessage(content="Hello"),
    ]

    message_dicts, _ = _minimax_model()._create_message_dicts(messages, stop=None)

    assert [(entry["role"], entry["content"]) for entry in message_dicts] == [
        ("system", "You are a concise assistant."),
        ("user", "Hello"),
    ]


def test_a_minimax_name_does_not_change_the_messages_the_adapter_builds() -> None:
    messages = [
        SystemMessage(content="Rules."),
        HumanMessage(content="Hello"),
        SystemMessage(content="Later rules."),
        AIMessage(content="Hi."),
    ]
    other = TransportChatModel.model_construct(
        client=MagicMock(),
        model="acme/model-1",
        api_base="https://api.acme.example/v1",
        custom_llm_provider="acme",
    )

    assert (
        _minimax_model()._create_message_dicts(messages, stop=None)[0]
        == other._create_message_dicts(messages, stop=None)[0]
    )


def test_sanitize_image_urls_strips_auto_detail() -> None:
    model = TransportChatModel.model_construct(
        client=MagicMock(),
        model="minimax/MiniMax-M3",
        api_base="https://api.minimaxi.com/v1",
        custom_llm_provider="minimax",
    )

    messages: list[BaseMessage] = [
        HumanMessage(
            content=[
                {"type": "text", "text": "Describe this image"},
                {"type": "image_url", "image_url": {"url": "https://example.com/test.jpg", "detail": "auto"}},
            ]
        ),
    ]

    message_dicts, _ = model._create_message_dicts(messages, stop=None)

    assert len(message_dicts) == 1
    content = message_dicts[0]["content"]
    assert isinstance(content, list)
    image_block = next(b for b in content if isinstance(b, dict) and b.get("type") == "image_url")
    assert "detail" not in image_block["image_url"]
    assert image_block["image_url"]["url"] == "https://example.com/test.jpg"
