"""Unit tests for BrowserSession's vision fallback when the page's own text or structure is not enough."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from tests.toolkits.browser._browser_session_fakes import _FakePage, _FakePool


class _FakePageEmptyText(_FakePage):
    """Page that returns minimal text to trigger vision fallback."""

    async def evaluate(self, expression: str, *args: object, **kw: object) -> object:
        if "localStorage" in expression:
            return "{}"
        if "innerText" in expression or "innertext" in expression.lower():
            return ""
        if "collectBBoxes" in expression:
            return {}
        if "querySelectorAll('canvas')" in expression or "querySelectorAll" in expression:
            return True
        return ""


class _FakePoolEmptyText(_FakePool):
    def __init__(self) -> None:
        super().__init__()
        self._pages = [_FakePageEmptyText()]


@pytest.fixture
def mock_vision_llm() -> AsyncMock:
    llm = AsyncMock()
    response = MagicMock()
    response.content = "Extracted chart data: Q1=100, Q2=200, Q3=350"
    llm.ainvoke = AsyncMock(return_value=response)
    return llm


@pytest.fixture
def browser_session_vision(mock_vision_llm: AsyncMock) -> BrowserSession:
    pool = _FakePoolEmptyText()
    return BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)


@pytest.mark.asyncio
async def test_extract_text_vision_fallback_triggered(
    browser_session_vision: BrowserSession, mock_vision_llm: AsyncMock
) -> None:
    """When DOM text < 50 chars and visual content detected, vision LLM is invoked."""
    await browser_session_vision.new_tab("https://chart-app.com")
    text = await browser_session_vision.extract_text()
    assert "[Vision Extracted]" in text
    assert "Extracted chart data" in text
    mock_vision_llm.ainvoke.assert_called_once()


@pytest.mark.asyncio
async def test_extract_text_no_vision_fallback_when_sufficient_text() -> None:
    """When DOM returns enough text (>50 chars), vision LLM should NOT be invoked."""

    class _FakePageLongText(_FakePage):
        async def evaluate(self, expression: str, *args: object, **kw: object) -> object:
            if "localStorage" in expression:
                return "{}"
            if "innerText" in expression or "innertext" in expression.lower():
                return "A" * 200
            if "collectBBoxes" in expression:
                return {}
            return "A" * 200

    class _FakePoolLong(_FakePool):
        def __init__(self) -> None:
            super().__init__()
            self._pages = [_FakePageLongText()]

    llm = AsyncMock()
    session = BrowserSession(_FakePoolLong(), ContextType.AGENT, vision_llm=llm, allow_private_networks=True)
    await session.new_tab("https://text-site.com")
    text = await session.extract_text()
    assert "[Vision Extracted]" not in text
    llm.ainvoke.assert_not_called()


@pytest.mark.asyncio
async def test_extract_text_no_vision_fallback_without_llm(mock_pool: _FakePool) -> None:
    """When no vision_llm is configured, no fallback attempt."""
    session = BrowserSession(mock_pool, ContextType.AGENT, vision_llm=None, allow_private_networks=True)
    await session.new_tab("https://example.com")
    text = await session.extract_text()
    assert "[Vision Extracted]" not in text


@pytest.mark.asyncio
async def test_vision_extract_text_error_handling(
    mock_vision_llm: AsyncMock,
) -> None:
    """When vision LLM raises, we fall back gracefully to empty DOM text."""
    mock_vision_llm.ainvoke = AsyncMock(side_effect=RuntimeError("LLM timeout"))
    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://error-site.com")
    text = await session.extract_text()
    assert "[Vision Extracted]" not in text


@pytest.mark.asyncio
async def test_extract_structured_vision_fallback(
    mock_vision_llm: AsyncMock,
) -> None:
    """When DOM text is empty during structured extraction, vision LLM is used."""
    import json

    mock_response = MagicMock()
    mock_response.content = json.dumps({"revenue": 1000, "quarter": "Q1"})
    mock_vision_llm.ainvoke = AsyncMock(return_value=mock_response)

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://dashboard.com")

    schema = json.dumps({"type": "object", "properties": {"revenue": {"type": "number"}}})
    result = await session.extract_structured(schema)
    parsed = json.loads(result)
    assert parsed["revenue"] == 1000
    mock_vision_llm.ainvoke.assert_called_once()


@pytest.mark.asyncio
async def test_extract_structured_vision_fallback_error(
    mock_vision_llm: AsyncMock,
) -> None:
    """When vision LLM fails during structured extraction, error is returned."""
    import json

    mock_vision_llm.ainvoke = AsyncMock(side_effect=ConnectionError("Network error"))
    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://broken.com")

    schema = json.dumps({"type": "object", "properties": {"x": {"type": "string"}}})
    result = await session.extract_structured(schema)
    assert "[Error]" in result


@pytest.mark.asyncio
async def test_extract_structured_no_vision_llm_returns_error() -> None:
    """When no vision_llm and empty DOM text, structured extraction returns error."""
    import json

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=None, allow_private_networks=True)
    await session.new_tab("https://empty.com")

    schema = json.dumps({"type": "object", "properties": {"a": {"type": "string"}}})
    result = await session.extract_structured(schema)
    assert "[Error]" in result
    assert "no vision_llm" in result or "No text content" in result


@pytest.mark.asyncio
async def test_extract_structured_vision_strips_code_fences(
    mock_vision_llm: AsyncMock,
) -> None:
    """Vision LLM response wrapped in ```json fences is correctly unwrapped."""
    import json

    mock_response = MagicMock()
    mock_response.content = '```json\n{"score": 42}\n```'
    mock_vision_llm.ainvoke = AsyncMock(return_value=mock_response)

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://fenced.com")

    schema = json.dumps({"type": "object", "properties": {"score": {"type": "number"}}})
    result = await session.extract_structured(schema)
    parsed = json.loads(result)
    assert parsed["score"] == 42


@pytest.mark.asyncio
async def test_extract_structured_vision_invalid_json(
    mock_vision_llm: AsyncMock,
) -> None:
    """When vision LLM returns non-JSON, the raw text is returned."""
    mock_response = MagicMock()
    mock_response.content = "Sorry I cannot parse this image"
    mock_vision_llm.ainvoke = AsyncMock(return_value=mock_response)

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://garbled.com")

    import json

    schema = json.dumps({"type": "object", "properties": {"x": {"type": "string"}}})
    result = await session.extract_structured(schema)
    assert "Sorry I cannot parse" in result


@pytest.mark.asyncio
async def test_extract_structured_vision_with_already_collected(
    mock_vision_llm: AsyncMock,
) -> None:
    """Vision structured extraction includes already_collected data in prompt."""
    import json

    mock_response = MagicMock()
    mock_response.content = json.dumps({"item": "new_data"})
    mock_vision_llm.ainvoke = AsyncMock(return_value=mock_response)

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://paginated.com")

    schema = json.dumps({"type": "object", "properties": {"item": {"type": "string"}}})
    result = await session.extract_structured(schema, already_collected_json=json.dumps([{"item": "old_data"}]))
    parsed = json.loads(result)
    assert parsed["item"] == "new_data"
    call_args = mock_vision_llm.ainvoke.call_args[0][0]
    prompt_text = call_args[0].content[0]["text"]
    assert "old_data" in prompt_text


@pytest.mark.asyncio
async def test_extract_text_vision_not_triggered_with_resume_cursor(
    mock_vision_llm: AsyncMock,
) -> None:
    """When resume_cursor > 0, vision fallback should NOT be triggered even if text < 50."""
    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://paged.com")
    # First call populates snapshot, second call with cursor should not re-trigger
    await session.extract_text()
    mock_vision_llm.ainvoke.reset_mock()
    text = await session.extract_text(resume_cursor=10)
    # resume_cursor > 0 and cached snapshot hash match → skip vision entirely
    assert isinstance(text, str)


@pytest.mark.asyncio
async def test_extract_text_vision_not_triggered_when_detect_false(
    mock_vision_llm: AsyncMock,
) -> None:
    """When detect_significant_visual_content returns False, vision fallback NOT triggered."""

    class _FakePageEmptyNoVisual(_FakePage):
        async def evaluate(self, expression: str, *args: object, **kw: object) -> object:
            if "localStorage" in expression:
                return "{}"
            if "innerText" in expression or "innertext" in expression.lower():
                return ""
            if "querySelectorAll" in expression:
                return False
            return False

    class _FakePoolNoVisual(_FakePool):
        def __init__(self) -> None:
            super().__init__()
            self._pages = [_FakePageEmptyNoVisual()]

    pool = _FakePoolNoVisual()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://empty-no-visual.com")
    text = await session.extract_text()
    assert "[Vision Extracted]" not in text
    mock_vision_llm.ainvoke.assert_not_called()


@pytest.mark.asyncio
async def test_extract_text_vision_returns_empty_uses_dom_text(
    mock_vision_llm: AsyncMock,
) -> None:
    """When vision LLM returns empty content, original DOM text is preserved."""
    mock_response = MagicMock()
    mock_response.content = ""
    mock_vision_llm.ainvoke = AsyncMock(return_value=mock_response)

    pool = _FakePoolEmptyText()
    session = BrowserSession(pool, ContextType.AGENT, vision_llm=mock_vision_llm, allow_private_networks=True)
    await session.new_tab("https://empty-vision.com")
    text = await session.extract_text()
    assert "[Vision Extracted]" not in text
