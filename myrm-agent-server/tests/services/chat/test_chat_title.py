from datetime import datetime

import pytest

from app.database.dto import MessageDTO, _TitleModelConfig
from app.services.chat.chat_turn import _ChatTurnMixin


@pytest.mark.asyncio
async def test_generate_chat_title_empty_messages():
    """Test fallback when no messages are provided."""
    title = await _ChatTurnMixin.generate_chat_title(messages=[])
    assert title == "Untitled Chat"


@pytest.mark.asyncio
async def test_generate_chat_title_no_user_messages():
    """Test fallback when no user messages are provided."""
    msg = MessageDTO(
        id="1",
        chat_id="c1",
        role="assistant",
        content="Hello",
        sent_at=datetime.now(),
        sent_timezone="UTC",
        created_at=datetime.now(),
    )
    title = await _ChatTurnMixin.generate_chat_title(messages=[msg])
    assert title == "Untitled Chat"


@pytest.mark.asyncio
async def test_generate_chat_title_code_snippet_fallback():
    """Test fallback when input is just a code block."""
    msg = MessageDTO(
        id="1",
        chat_id="c1",
        role="user",
        content="```python\nprint('hello')\n```",
        sent_at=datetime.now(),
        sent_timezone="UTC",
        created_at=datetime.now(),
    )
    title = await _ChatTurnMixin.generate_chat_title(messages=[msg])
    assert title == "Python Snippet"


@pytest.mark.asyncio
async def test_generate_chat_title_untagged_code_snippet_fallback():
    """Test fallback when input is an untagged code block."""
    msg = MessageDTO(
        id="1",
        chat_id="c1",
        role="user",
        content="```\nprint('hello')\n```",
        sent_at=datetime.now(),
        sent_timezone="UTC",
        created_at=datetime.now(),
    )
    title = await _ChatTurnMixin.generate_chat_title(messages=[msg])
    assert title == "Snippet"


def test_generate_fallback_title_short():
    """Test the static fallback generator with short text."""
    title = _ChatTurnMixin._generate_fallback_title("Hi")
    assert title == "Untitled Chat"


def test_generate_fallback_title_long():
    """Test the static fallback generator with long text."""
    title = _ChatTurnMixin._generate_fallback_title("This is a very long message that should be truncated.")
    assert title == "This is a very long ..."


@pytest.mark.asyncio
async def test_generate_chat_title_no_model():
    """Test fallback when title_model is None."""
    msg = MessageDTO(
        id="1",
        chat_id="c1",
        role="user",
        content="Hello world",
        sent_at=datetime.now(),
        sent_timezone="UTC",
        created_at=datetime.now(),
    )
    title = await _ChatTurnMixin.generate_chat_title(messages=[msg], title_model=None)
    assert title == "Hello world"


@pytest.mark.asyncio
async def test_generate_chat_title_llm_exception(monkeypatch):
    """Test fallback when LLM call throws an exception."""
    msg = MessageDTO(
        id="1",
        chat_id="c1",
        role="user",
        content="Hello world exception",
        sent_at=datetime.now(),
        sent_timezone="UTC",
        created_at=datetime.now(),
    )

    # Mock _call_llm_for_title to raise an exception
    async def mock_call(*args, **kwargs):
        raise ValueError("Simulated LLM failure")

    monkeypatch.setattr(_ChatTurnMixin, "_call_llm_for_title", mock_call)

    title_model_config = _TitleModelConfig(model="test-model", apiKey="test-key", baseUrl="http://test")

    title = await _ChatTurnMixin.generate_chat_title(messages=[msg], title_model=title_model_config)
    assert title == "Hello world exceptio..."


@pytest.mark.asyncio
async def test_call_llm_for_title_keeps_its_cap_off_the_thinking_floor(monkeypatch):
    """A title keeps its own small cap: the call opts out of the thinking-model output floor."""
    from langchain_core.messages import AIMessage
    from myrm_agent_harness.toolkits.llms import llm_manager

    from app.services.chat.chat_title import call_llm_for_title

    captured = {}

    class _TitleLlm:
        async def ainvoke(self, _messages):
            return AIMessage(content="Asyncio blocking")

    async def _get_llm_from_config(cfg, *, streaming):
        captured["cfg"] = cfg
        return _TitleLlm()

    monkeypatch.setattr(llm_manager, "get_llm_from_config", _get_llm_from_config)

    title = await call_llm_for_title(
        "Why does asyncio block?",
        _TitleModelConfig(model="o3-mini", apiKey="test-key", baseUrl="http://test"),
    )

    assert title == "Asyncio blocking"
    assert captured["cfg"].model_kwargs["max_tokens"] == 1024
    assert captured["cfg"].model_kwargs["supports_reasoning"] is False


@pytest.mark.asyncio
async def test_call_llm_for_title_cleanses_and_rejects_dirty_candidates(monkeypatch):
    """Taxonomy cleanses superficial wrappers and drops invalid CoT/menu candidates to fallback."""
    from langchain_core.messages import AIMessage
    from myrm_agent_harness.toolkits.llms import llm_manager

    from app.services.chat.chat_title import call_llm_for_title

    class _MockLlm:
        def __init__(self, response_text: str):
            self._text = response_text

        async def ainvoke(self, _messages):
            return AIMessage(content=self._text)

    cfg = _TitleModelConfig(model="qwen-7b", apiKey="test-key", baseUrl="http://test")

    async def _mock_get(text: str):
        return _MockLlm(text)

    # 1. Superficial wrap is cleanly cleansed
    monkeypatch.setattr(llm_manager, "get_llm_from_config", lambda *a, **kw: _mock_get("Here is a title: Stripe Webhook"))
    t1 = await call_llm_for_title("Configure Stripe webhook", cfg)
    assert t1 == "Stripe Webhook"

    # 2. Option menu is rejected, safely falling back to deterministic preview
    monkeypatch.setattr(
        llm_manager,
        "get_llm_from_config",
        lambda *a, **kw: _mock_get("Option 1: Stripe Webhook\nOption 2: Stripe Signatures"),
    )
    t2 = await call_llm_for_title("Configure Stripe webhook signature verification", cfg)
    assert "Configure Stripe" in t2
    assert t2.endswith("...")

    # 3. Residual unclosed thinking leak is rejected to fallback
    monkeypatch.setattr(
        llm_manager,
        "get_llm_from_config",
        lambda *a, **kw: _mock_get("Thinking Process: I should title this Stripe Integration"),
    )
    t3 = await call_llm_for_title("Configure Stripe webhook signature verification", cfg)
    assert "Configure Stripe" in t3
    assert t3.endswith("...")


def _title_llm(monkeypatch, answer: str) -> _TitleModelConfig:
    """Make the title model reply with ``answer`` and return its config."""
    from langchain_core.messages import AIMessage
    from myrm_agent_harness.toolkits.llms import llm_manager

    class _Llm:
        async def ainvoke(self, _messages):
            return AIMessage(content=answer)

    async def _get_llm_from_config(*_args, **_kwargs):
        return _Llm()

    monkeypatch.setattr(llm_manager, "get_llm_from_config", _get_llm_from_config)
    return _TitleModelConfig(model="qwen-7b", apiKey="test-key", baseUrl="http://test")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        "<|im_start|>assistant\nFix login bug",
        "<|channel|>final<|message|>Fix login bug",
        "<|open|>response",
    ],
)
async def test_call_llm_for_title_falls_back_when_the_model_printed_its_message_framing(monkeypatch, answer):
    """The framing words left once tokens are removed (`assistant`, `final`) must not become the title."""
    from app.services.chat.chat_title import call_llm_for_title, generate_fallback_title

    content = "Why does the login form reject my password?"
    title = await call_llm_for_title(content, _title_llm(monkeypatch, answer))

    assert title == generate_fallback_title(content)


@pytest.mark.asyncio
async def test_call_llm_for_title_keeps_a_title_followed_by_end_of_text_tokens(monkeypatch):
    """Endpoints that print `<|im_end|>` after every answer still give their title."""
    from app.services.chat.chat_title import call_llm_for_title

    cfg = _title_llm(monkeypatch, "Stripe Webhook<|im_end|>")

    assert await call_llm_for_title("Configure Stripe webhook signature verification", cfg) == "Stripe Webhook"


@pytest.mark.asyncio
async def test_call_llm_for_title_keeps_a_control_token_the_user_wrote(monkeypatch):
    """A channel message may quote a token itself; repeating it is not a leak."""
    from app.services.chat.chat_title import call_llm_for_title

    cfg = _title_llm(monkeypatch, "Explain <|im_start|> token")

    assert await call_llm_for_title("What does <|im_start|> mean in ChatML?", cfg) == "Explain <|im_start|> token"


@pytest.mark.asyncio
async def test_call_llm_for_title_keeps_only_the_first_line(monkeypatch):
    """A title followed by the model's explanation is saved as the first line only."""
    from app.services.chat.chat_title import call_llm_for_title

    cfg = _title_llm(monkeypatch, "Stripe Webhook\nThe user asks about verifying signatures")

    assert await call_llm_for_title("Configure Stripe webhook signature verification", cfg) == "Stripe Webhook"
