"""``SqlChannelPolicyProvider`` resolves every policy from the stored ``channels`` config, and reads it through a short cache.

A channel override beats the global value, the global value beats the built-in default, and a value that cannot be read
falls back to the default instead of failing the inbound message.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from app.channels.protocols.pairing import DmPolicy, GroupPolicy, GroupTriggerMode
from app.channels.types import ReactionLevel
from app.core.channel_bridge import channel_policy
from app.core.channel_bridge.channel_policy import SqlChannelPolicyProvider

Config = dict[str, object]

# (getter, config key, default, a global value, a different override value) — the three enum-valued policies share one rule.
_POLICIES = [
    pytest.param("get_dm_policy", "dmPolicy", DmPolicy.ALLOWLIST, DmPolicy.OPEN, DmPolicy.DISABLED, id="dm"),
    pytest.param("get_group_policy", "groupPolicy", GroupPolicy.DISABLED, GroupPolicy.OPEN, GroupPolicy.ALLOWLIST, id="group"),
    pytest.param(
        "get_reaction_level", "reactionLevel", ReactionLevel.SIMPLE, ReactionLevel.FULL, ReactionLevel.OFF, id="reaction"
    ),
]
_POLICY_PARAMS = ("getter", "key", "default", "global_value", "override_value")

_NOTHING_FOR_THE_CHANNEL: list[Config | None] = [
    None,
    {},
    {"unrelated": 1},
    {"channels": "malformed"},
    {"channels": {"slack": "malformed"}},
]


@pytest.fixture(autouse=True)
def _empty_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cache is process-wide, so every test starts with nothing cached and leaves nothing behind."""
    monkeypatch.setitem(channel_policy._cache_store, "data", None)
    monkeypatch.setitem(channel_policy._cache_store, "ts", 0.0)


@pytest.fixture
def provider_for(monkeypatch: pytest.MonkeyPatch) -> Callable[[Config | None], SqlChannelPolicyProvider]:
    """A provider that sees ``config`` as the stored channels config, without the cache or the database."""

    def build(config: Config | None) -> SqlChannelPolicyProvider:
        provider = SqlChannelPolicyProvider()
        monkeypatch.setattr(provider, "_load_channels_config", AsyncMock(return_value=config))
        return provider

    return build


class _Result:
    def __init__(self, row: object) -> None:
        self._row = row

    def scalar_one_or_none(self) -> object:
        return self._row


class _Session:
    """Answers every query with the same stored value and counts the queries."""

    def __init__(self, row: object) -> None:
        self.row = row
        self.queries = 0

    async def execute(self, _statement: object) -> _Result:
        self.queries += 1
        return _Result(self.row)


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Callable[[object], _Session]:
    """Make the database hold ``row`` as the value of every config key that is read."""

    def store(row: object) -> _Session:
        session = _Session(row)

        @asynccontextmanager
        async def get_session() -> AsyncIterator[_Session]:
            yield session

        monkeypatch.setattr("app.database.connection.get_session", get_session)
        return session

    return store


@pytest.mark.parametrize(_POLICY_PARAMS, _POLICIES)
@pytest.mark.parametrize("config", _NOTHING_FOR_THE_CHANNEL)
async def test_the_default_applies_when_nothing_is_stored_for_the_channel(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
    config: Config | None,
    getter: str,
    key: str,
    default: object,
    global_value: object,
    override_value: object,
) -> None:
    assert await getattr(provider_for(config), getter)("slack") is default


@pytest.mark.parametrize(_POLICY_PARAMS, _POLICIES)
async def test_the_global_value_applies_to_every_channel(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
    getter: str,
    key: str,
    default: object,
    global_value: object,
    override_value: object,
) -> None:
    provider = provider_for({key: str(global_value)})

    assert await getattr(provider, getter)("slack") is global_value
    assert await getattr(provider, getter)("telegram") is global_value


@pytest.mark.parametrize(_POLICY_PARAMS, _POLICIES)
async def test_a_channel_override_beats_the_global_value_for_that_channel_only(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
    getter: str,
    key: str,
    default: object,
    global_value: object,
    override_value: object,
) -> None:
    provider = provider_for({key: str(global_value), "channels": {"slack": {key: str(override_value)}}})

    assert await getattr(provider, getter)("slack") is override_value
    assert await getattr(provider, getter)("telegram") is global_value


@pytest.mark.parametrize(_POLICY_PARAMS, _POLICIES)
async def test_an_override_applies_without_any_global_value(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
    getter: str,
    key: str,
    default: object,
    global_value: object,
    override_value: object,
) -> None:
    provider = provider_for({"channels": {"slack": {key: str(override_value)}}})

    assert await getattr(provider, getter)("slack") is override_value
    assert await getattr(provider, getter)("telegram") is default


@pytest.mark.parametrize(_POLICY_PARAMS, _POLICIES)
async def test_a_value_that_cannot_be_read_falls_back_to_the_default(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
    getter: str,
    key: str,
    default: object,
    global_value: object,
    override_value: object,
) -> None:
    bad_global = provider_for({key: "bogus"})
    bad_override = provider_for({key: str(global_value), "channels": {"slack": {key: "bogus"}}})

    assert await getattr(bad_global, getter)("slack") is default
    # A broken override is not papered over by the global value: the channel gets the default.
    assert await getattr(bad_override, getter)("slack") is default


_TRIGGER_CASES = [
    pytest.param(None, (GroupTriggerMode.MENTION_ONLY, []), id="no-config"),
    pytest.param({"groupTrigger": {"mode": "all"}}, (GroupTriggerMode.ALL, []), id="global-mode"),
    pytest.param(
        {"groupTrigger": {"mode": "prefix", "prefixes": ["!", 7]}},
        (GroupTriggerMode.PREFIX, ["!", "7"]),
        id="prefixes-are-read-as-text",
    ),
    pytest.param({"groupTrigger": "all"}, (GroupTriggerMode.MENTION_ONLY, []), id="trigger-that-is-not-an-object"),
    pytest.param(
        {"groupTrigger": {"mode": "bogus", "prefixes": ["!"]}},
        (GroupTriggerMode.MENTION_ONLY, ["!"]),
        id="unknown-mode-keeps-the-prefixes",
    ),
    pytest.param({"groupTrigger": {"prefixes": ["!"]}}, (GroupTriggerMode.MENTION_ONLY, ["!"]), id="missing-mode"),
    pytest.param({"groupTrigger": {"mode": "prefix", "prefixes": "!"}}, (GroupTriggerMode.PREFIX, []), id="prefixes-not-a-list"),
]


@pytest.mark.parametrize(("config", "expected"), _TRIGGER_CASES)
async def test_the_group_trigger_is_read_from_the_global_config(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider], config: Config | None, expected: object
) -> None:
    assert await provider_for(config).get_group_trigger("slack") == expected


async def test_a_channel_trigger_beats_the_global_one_unless_it_is_empty(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
) -> None:
    provider = provider_for(
        {
            "groupTrigger": {"mode": "all"},
            "channels": {"slack": {"groupTrigger": {"mode": "prefix", "prefixes": ["/"]}}, "discord": {"groupTrigger": {}}},
        }
    )

    assert await provider.get_group_trigger("slack") == (GroupTriggerMode.PREFIX, ["/"])
    assert await provider.get_group_trigger("discord") == (GroupTriggerMode.ALL, [])
    assert await provider.get_group_trigger("telegram") == (GroupTriggerMode.ALL, [])


@pytest.mark.parametrize(
    ("config", "expected"),
    [(None, set()), ({}, set()), ({"enabledGroups": "g1"}, set()), ({"enabledGroups": ["g1", 2]}, {"g1", "2"})],
)
async def test_the_enabled_groups_are_the_listed_ones_as_text(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider], config: Config | None, expected: set[str]
) -> None:
    assert await provider_for(config).get_enabled_groups() == expected


async def test_free_response_chats_come_from_the_channel_list_before_the_global_one(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider],
) -> None:
    provider = provider_for({"freeResponseChats": ["a"], "channels": {"slack": {"freeResponseChats": ["b", 3]}}})

    assert await provider.get_free_response_chats("slack") == {"b", "3"}
    assert await provider.get_free_response_chats("telegram") == {"a"}


@pytest.mark.parametrize("config", [None, {}, {"freeResponseChats": "a"}])
async def test_there_are_no_free_response_chats_without_a_list(
    provider_for: Callable[[Config | None], SqlChannelPolicyProvider], config: Config | None
) -> None:
    assert await provider_for(config).get_free_response_chats("slack") == set()


@pytest.mark.parametrize("credentials", [{}, {"guestMode": "no"}, {"guestMode": False}, {"guestMode": 1}])
async def test_guest_mode_is_on_only_for_an_explicit_yes(monkeypatch: pytest.MonkeyPatch, credentials: Config) -> None:
    monkeypatch.setattr(SqlChannelPolicyProvider, "_load_credential_config", AsyncMock(return_value=credentials))

    assert await SqlChannelPolicyProvider().get_guest_mode("telegram") is False


async def test_the_default_user_is_the_deploy_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.deploy_identity.get_deploy_identity", AsyncMock(return_value="user-1"))

    assert await SqlChannelPolicyProvider().get_default_user_id() == "user-1"


async def test_the_config_is_read_once_per_ttl_and_again_after_an_invalidation(
    database: Callable[[object], _Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    session = database({"dmPolicy": "open"})
    provider = SqlChannelPolicyProvider()

    assert await provider.get_dm_policy("slack") is DmPolicy.OPEN
    assert await provider.get_dm_policy("telegram") is DmPolicy.OPEN
    assert session.queries == 1

    session.row = {"dmPolicy": "disabled"}
    assert await provider.get_dm_policy("slack") is DmPolicy.OPEN  # still the cached read

    SqlChannelPolicyProvider._invalidate_cache()
    assert await provider.get_dm_policy("slack") is DmPolicy.DISABLED
    assert session.queries == 2

    session.row = {"dmPolicy": "pairing"}
    monkeypatch.setitem(channel_policy._cache_store, "ts", time.monotonic() - channel_policy._CACHE_TTL_SECONDS - 1)
    assert await provider.get_dm_policy("slack") is DmPolicy.PAIRING
    assert session.queries == 3


@pytest.mark.parametrize("row", [None, ["not", "an", "object"], "text"])
async def test_a_stored_value_that_is_not_an_object_reads_as_no_config(
    database: Callable[[object], _Session], row: object
) -> None:
    database(row)

    assert await SqlChannelPolicyProvider().get_dm_policy("slack") is DmPolicy.ALLOWLIST


async def test_credentials_are_read_without_the_channels_cache(database: Callable[[object], _Session]) -> None:
    database({"guestMode": "true", "token": "x"})
    provider = SqlChannelPolicyProvider()

    assert await provider.get_guest_mode("telegram") is True
    assert await provider._load_credential_config("telegramCredentials") == {"guestMode": "true", "token": "x"}
    assert channel_policy._cache_store["data"] is None


@pytest.mark.parametrize("row", [None, ["not", "an", "object"]])
async def test_credentials_that_are_not_an_object_read_as_missing(database: Callable[[object], _Session], row: object) -> None:
    database(row)
    provider = SqlChannelPolicyProvider()

    assert await provider._load_credential_config("telegramCredentials") is None
    assert await provider.get_guest_mode("telegram") is False
