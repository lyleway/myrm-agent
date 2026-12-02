"""A realtime voice session is told the user's current local time, so the model can resolve "tomorrow at nine".

The chat path puts a time tag on every message; a voice session has only the instructions given when it is created,
so the clock has to be in them. A client that does not say which zone it is in gets the instructions unchanged: a
clock in the wrong zone would be worse than none.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.voice.gemini_live import GeminiLiveTokenRequest, create_gemini_live_token
from app.api.voice.realtime import RealtimeTokenRequest, create_realtime_token
from app.api.voice.session_clock import with_session_clock

NOW = datetime(2026, 12, 2, 3, 35, 20, tzinfo=UTC)
PROMPT = "You are a voice assistant."
SHANGHAI_CLOCK = re.compile(r"Current time: \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00 \(Asia/Shanghai\)")


class TestWithSessionClock:
    def test_the_clock_follows_the_instructions_in_the_users_zone_with_its_offset(self) -> None:
        text = with_session_clock(PROMPT, "Asia/Shanghai", now=NOW)

        assert text is not None
        assert text.startswith(f"{PROMPT}\n\nCurrent time: 2026-12-02T11:35:20+08:00 (Asia/Shanghai).")

    @pytest.mark.parametrize(
        ("zone", "local"),
        [
            ("America/New_York", "2026-12-01T22:35:20-05:00"),
            ("Asia/Kolkata", "2026-12-02T09:05:20+05:30"),
            ("UTC", "2026-12-02T03:35:20+00:00"),
        ],
    )
    def test_the_local_time_and_offset_follow_the_zone(self, zone: str, local: str) -> None:
        assert f"Current time: {local} ({zone})." in (with_session_clock(PROMPT, zone, now=NOW) or "")

    def test_the_clock_asks_for_schedule_times_with_their_offset(self) -> None:
        assert "UTC offset" in (with_session_clock(PROMPT, "Asia/Shanghai", now=NOW) or "")

    def test_without_instructions_the_clock_stands_alone(self) -> None:
        text = with_session_clock(None, "Asia/Shanghai", now=NOW)

        assert text is not None
        assert text.startswith("Current time: 2026-12-02T11:35:20+08:00")

    @pytest.mark.parametrize("zone", [None, "", "   ", "Mars/Base", "../etc/passwd", "America"])
    def test_a_missing_or_unknown_zone_leaves_the_instructions_unchanged(self, zone: str | None) -> None:
        assert with_session_clock(PROMPT, zone, now=NOW) == PROMPT
        assert with_session_clock(None, zone, now=NOW) is None


def _providers(provider_id: str, key: str) -> dict[str, object]:
    return {
        "providers": [
            {
                "id": provider_id,
                "apiUrl": "https://example.invalid/v1",
                "apiKeys": [{"id": "k0", "key": key, "isActive": True, "remark": ""}],
                "enabledModels": [],
            }
        ],
        "defaultModelConfig": {},
    }


def _profile_resolver() -> MagicMock:
    profile = MagicMock()
    profile.model = "gpt-realtime-2"
    profile.system_prompt = PROMPT
    profile.enabled_builtin_tools = ()
    resolver = MagicMock()
    resolver.resolve = AsyncMock(return_value=profile)
    return resolver


@pytest.mark.asyncio
@pytest.mark.parametrize(("zone", "has_clock"), [("Asia/Shanghai", True), (None, False)])
async def test_gemini_live_token_carries_the_clock_of_the_zone_the_client_reports(zone: str | None, has_clock: bool) -> None:
    configs = MagicMock()
    configs.providers_dict = _providers("google", "AIza-test-key")

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=configs)),
        patch("app.services.agent.profile.profile_resolver.get_agent_profile_resolver", return_value=_profile_resolver()),
    ):
        result = await create_gemini_live_token(GeminiLiveTokenRequest(agent_id="a", timezone=zone))

    assert result.instructions is not None and result.instructions.startswith(PROMPT)
    assert bool(SHANGHAI_CLOCK.search(result.instructions)) is has_clock


@pytest.mark.asyncio
@pytest.mark.parametrize(("zone", "has_clock"), [("Asia/Shanghai", True), (None, False)])
async def test_realtime_token_sends_the_clock_of_the_zone_the_client_reports_to_the_provider(
    zone: str | None, has_clock: bool
) -> None:
    configs = MagicMock()
    configs.providers_dict = _providers("openai", "sk-test")
    configs.voice_dict = {}
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"client_secret": {"value": "ek-test-secret", "expires_at": 1717000000}}
    client = AsyncMock()
    client.post = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=configs)),
        patch("app.services.agent.profile.profile_resolver.get_agent_profile_resolver", return_value=_profile_resolver()),
        patch("httpx.AsyncClient", return_value=client),
    ):
        result = await create_realtime_token(RealtimeTokenRequest(agent_id="a", timezone=zone))

    sent = client.post.await_args.kwargs["json"]["instructions"]
    assert sent.startswith(PROMPT)
    assert bool(SHANGHAI_CLOCK.search(sent)) is has_clock
    assert result.instructions == sent
