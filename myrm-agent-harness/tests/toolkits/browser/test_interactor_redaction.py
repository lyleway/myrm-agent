"""A plain-text action never reaches a password field: it is refused before anything is typed."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo
from tests.toolkits.browser._interactor_factory import make_interactor

_SETTLE = "myrm_agent_harness.toolkits.browser.session.interactor.settle_after_action"


def _field(input_type: str) -> tuple[MagicMock, AsyncMock]:
    """A page whose only ref is a textbox of the given input type, and the locator that ref resolves to."""
    page = MagicMock()
    locator = AsyncMock()
    locator.get_attribute.return_value = input_type
    page.locator.return_value = locator
    return page, locator


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "refused_call"), [("fill", "fill"), ("type", "type")])
async def test_plain_text_into_a_password_field_is_refused(
    monkeypatch: pytest.MonkeyPatch, action: str, refused_call: str
) -> None:
    monkeypatch.setattr(_SETTLE, AsyncMock())
    page, locator = _field("password")
    interactor = make_interactor(page, {"e1": RefInfo(role="textbox", name="password")})

    with pytest.raises(ValueError, match="strictly forbidden"):
        await interactor.interact(action=action, ref="e1", text="super_secret_password")

    getattr(locator, refused_call).assert_not_awaited()


@pytest.mark.asyncio
async def test_plain_text_into_an_ordinary_field_is_filled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_SETTLE, AsyncMock())
    page, locator = _field("text")
    interactor = make_interactor(page, {"e2": RefInfo(role="textbox", name="text")})

    result = await interactor.interact(action="fill", ref="e2", text="hello world")

    assert "hello world" in result
    locator.fill.assert_awaited_once_with("hello world", timeout=pytest.approx(10000, abs=5000))
