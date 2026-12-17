"""The two Google Workspace flow helpers a callback leans on: the account the userinfo lookup names, and the skill a
connection enables, whose answer reaches the settings page through ``/status/{state}``."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.integrations.oauth import google_workspace_flow as flow
from app.core.skills.gates.oauth_availability import GOOGLE_WORKSPACE_SKILL_ID
from app.core.skills.models import UserSkillConfig

_ASYNC_CLIENT = "app.api.integrations.oauth.google_workspace_flow.httpx.AsyncClient"


def _userinfo_client(status: int, body: dict[str, str]) -> AsyncMock:
    """A client whose userinfo lookup answers *status* with *body*."""
    response = MagicMock(status_code=status, text="denied")
    response.json.return_value = body
    client = AsyncMock()
    client.get = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    return client


@pytest.mark.parametrize(
    ("body", "account"),
    [
        ({"email": "user@example.com", "id": "1"}, "user@example.com"),
        ({"id": "1"}, "1"),
        ({}, ""),
    ],
    ids=["email-first", "id-when-there-is-no-email", "no-name"],
)
async def test_userinfo_names_the_account_by_email_then_by_id(body: dict[str, str], account: str) -> None:
    client = _userinfo_client(200, body)
    with patch(_ASYNC_CLIENT, return_value=client):
        assert await flow.fetch_google_user_id("tok") == account
    client.get.assert_awaited_once_with(flow.GOOGLE_USERINFO_ENDPOINT, headers={"Authorization": "Bearer tok"})


async def test_a_refused_userinfo_lookup_names_no_account_and_leaves_its_words_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _userinfo_client(401, {"email": "user@example.com"})
    with patch(_ASYNC_CLIENT, return_value=client), caplog.at_level(logging.WARNING, logger=flow.logger.name):
        assert await flow.fetch_google_user_id("tok") == ""
    assert "Google userinfo failed: 401 denied" in caplog.text


@contextmanager
def _skill_service(config: UserSkillConfig) -> Iterator[AsyncMock]:
    """Run against a skill service holding *config*; yields the call that enables a prebuilt skill."""
    enable = AsyncMock()
    service = MagicMock()
    service.user_config.get_config = AsyncMock(return_value=config)
    service.user_config.enable_prebuilt_skill = enable
    with patch("app.core.skills.store.service.skills_service", service):
        yield enable


@pytest.mark.parametrize(
    ("config", "answer", "enabled_by_the_call"),
    [
        (UserSkillConfig(user_id="u"), (True, False), True),
        (UserSkillConfig(user_id="u", enabled_prebuilt_ids=[GOOGLE_WORKSPACE_SKILL_ID]), (True, False), False),
        (UserSkillConfig(user_id="u", disabled_prebuilt_ids=[GOOGLE_WORKSPACE_SKILL_ID]), (False, True), False),
    ],
    ids=["not-yet-enabled", "already-enabled", "turned-off-by-the-user"],
)
async def test_the_google_skill_is_enabled_unless_the_user_turned_it_off(
    config: UserSkillConfig, answer: tuple[bool, bool], enabled_by_the_call: bool
) -> None:
    with _skill_service(config) as enable:
        assert await flow.maybe_enable_google_workspace_skill() == answer
    if enabled_by_the_call:
        enable.assert_awaited_once_with(GOOGLE_WORKSPACE_SKILL_ID)
    else:
        enable.assert_not_awaited()
