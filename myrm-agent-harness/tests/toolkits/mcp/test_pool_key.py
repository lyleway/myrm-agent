"""The pool key: what makes two MCP configs share one warm connection, and the guard that keeps that list complete.

A field the session reads when it connects or on every call must be in the key, or the later config silently gets the
earlier one's value. Every ``MCPConfig`` field is declared in one of three places (keyed, keyed by whether it is set,
or unkeyed with the reason), so a field added later cannot stay out of the key by accident, and the key and the
runtime dictionary a script path rebuilds a config from stay in step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pytest
from pydantic import BaseModel

from myrm_agent_harness.toolkits.mcp.client import MCPServerConfigProtocol
from myrm_agent_harness.toolkits.mcp.config import MCPConfig, mcp_config_to_runtime_dict
from myrm_agent_harness.toolkits.mcp.pool_key import KEYED_BY_PRESENCE, KEYED_FIELDS, UNKEYED_FIELDS, pool_key

_STDIO: dict[str, object] = {"name": "files", "type": "stdio", "command": "npx", "args": ["server"]}
_HTTP: dict[str, object] = {"name": "remote", "type": "streamable_http", "url": "https://mcp.example.com/mcp"}
_MUTUAL_TLS: dict[str, object] = {**_HTTP, "client_cert": "/etc/mcp/client.pem"}


class _Provider:
    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        return {}


class _OwnedProvider(_Provider):
    """A provider whose credentials belong to one principal, as the one reading an agent's secrets does."""

    def __init__(self, owner: str) -> None:
        self.credential_owner = owner


async def _handler_a(*_args: object) -> None:
    return None


async def _handler_b(*_args: object) -> None:
    return None


# Each keyed field: a config that carries it, and the one value of that field the config can be changed to.
_KEYED: dict[str, tuple[dict[str, object], dict[str, object]]] = {
    "name": (_STDIO, {"name": "other"}),
    "type": (_HTTP, {"type": "sse"}),
    "url": (_HTTP, {"url": "https://mcp.example.com/other"}),
    "command": (_STDIO, {"command": "node"}),
    "args": (_STDIO, {"args": ["other"]}),
    "headers": (_HTTP, {"headers": {"X-Tenant": "a"}}),
    "extra_params": (_STDIO, {"extra_params": {"env": {"TOKEN": "a"}}}),
    "tool_include": (_STDIO, {"tool_include": ["read"]}),
    "tool_exclude": (_STDIO, {"tool_exclude": ["write"]}),
    "host_serial": (_STDIO, {"host_serial": True}),
    "keepalive_interval": (_HTTP, {"keepalive_interval": 30.0}),
    "connect_timeout": (_STDIO, {"connect_timeout": 30.0}),
    "execute_timeout": (_STDIO, {"execute_timeout": 30.0}),
    "max_output_chars": (_STDIO, {"max_output_chars": 5000}),
    "ssl_verify": (_HTTP, {"ssl_verify": False}),
    "client_cert": (_HTTP, {"client_cert": "/etc/mcp/client.pem"}),
    "client_key": (_MUTUAL_TLS, {"client_key": "/etc/mcp/client.key"}),
    "client_key_password": (_MUTUAL_TLS, {"client_key_password": "passphrase"}),
}

# Each per-chat object: two different objects of it.
_PER_CHAT_OBJECTS: dict[str, tuple[object, object]] = {
    "auth_provider": (_Provider(), _Provider()),
    "elicitation_handler": (_handler_a, _handler_b),
}

# Each unkeyed field: a config that carries it, and a different value that must still share the connection.
_UNKEYED: dict[str, dict[str, object]] = {
    "description": {"description": "Another description"},
    "required_secrets": {"required_secrets": ["TOKEN"]},
    "cache_ttl_seconds": {"cache_ttl_seconds": 60},
    "cacheable_tools": {"cacheable_tools": ["read"]},
    "oversized_result_handler": {"oversized_result_handler": _handler_a},
}


def _unclassified(model: type[BaseModel]) -> set[str]:
    return set(model.model_fields) - set(KEYED_FIELDS) - set(KEYED_BY_PRESENCE) - set(UNKEYED_FIELDS)


def _key(fields: dict[str, object]) -> str:
    return pool_key([MCPConfig(**fields)])


class TestEveryConfigFieldIsDeclared:
    def test_each_field_is_declared_in_the_pool_key(self) -> None:
        assert not _unclassified(MCPConfig), (
            "MCPConfig fields that pool_key.py does not mention: decide there whether the session reads them: "
            f"{sorted(_unclassified(MCPConfig))}"
        )

    def test_a_new_field_is_reported_until_it_is_declared(self) -> None:
        class _WithNewField(MCPConfig):
            brand_new: str | None = None

        assert _unclassified(_WithNewField) == {"brand_new"}

    def test_no_field_is_declared_twice(self) -> None:
        declared = [*KEYED_FIELDS, *KEYED_BY_PRESENCE, *UNKEYED_FIELDS]

        assert len(declared) == len(set(declared))

    def test_no_declared_name_is_a_field_that_no_longer_exists(self) -> None:
        assert {*KEYED_FIELDS, *KEYED_BY_PRESENCE, *UNKEYED_FIELDS} <= set(MCPConfig.model_fields)

    def test_each_unkeyed_field_says_why(self) -> None:
        assert all(reason.strip() for reason in UNKEYED_FIELDS.values())

    def test_the_runtime_dictionary_carries_every_field_the_key_reads(self) -> None:
        """A script path rebuilds its config from this dictionary; a field missing there would key it differently."""
        assert {*KEYED_FIELDS, *KEYED_BY_PRESENCE} <= set(mcp_config_to_runtime_dict(MCPConfig(**_STDIO)))


class TestWhatTheKeyDistinguishes:
    def test_the_cases_cover_exactly_the_declared_fields(self) -> None:
        assert set(_KEYED) == set(KEYED_FIELDS)
        assert set(_PER_CHAT_OBJECTS) == set(KEYED_BY_PRESENCE)
        assert set(_UNKEYED) == set(UNKEYED_FIELDS)

    @pytest.mark.parametrize("field", KEYED_FIELDS)
    def test_configs_that_differ_in_a_keyed_field_get_different_keys(self, field: str) -> None:
        base, change = _KEYED[field]

        assert _key(base) != _key({**base, **change})

    @pytest.mark.parametrize("field", KEYED_BY_PRESENCE)
    def test_a_config_that_sets_a_per_chat_object_and_one_that_does_not_get_different_keys(self, field: str) -> None:
        first, _ = _PER_CHAT_OBJECTS[field]

        assert _key(_STDIO) != _key({**_STDIO, field: first})

    @pytest.mark.parametrize("field", KEYED_BY_PRESENCE)
    def test_configs_that_set_different_per_chat_objects_share_a_key(self, field: str) -> None:
        first, second = _PER_CHAT_OBJECTS[field]

        assert _key({**_STDIO, field: first}) == _key({**_STDIO, field: second})

    @pytest.mark.parametrize("field", sorted(UNKEYED_FIELDS))
    def test_configs_that_differ_in_an_unkeyed_field_share_a_key(self, field: str) -> None:
        assert _key(_STDIO) == _key({**_STDIO, **_UNKEYED[field]})

    def test_a_stdio_server_ignores_the_endpoint_it_does_not_use(self) -> None:
        assert _key(_STDIO) == _key({**_STDIO, "url": "https://mcp.example.com/mcp"})

    def test_an_http_server_ignores_the_launch_command_it_does_not_use(self) -> None:
        assert _key(_HTTP) == _key({**_HTTP, "command": "npx", "args": ["server"]})


class TestTheOwnerOfAProvidersCredentials:
    """Whose credentials a provider presents is part of what the session is, besides whether it has a provider."""

    @staticmethod
    def _key_with(provider: object) -> str:
        return _key({**_HTTP, "auth_provider": provider})

    def test_providers_of_different_owners_get_different_keys(self) -> None:
        assert self._key_with(_OwnedProvider("alice")) != self._key_with(_OwnedProvider("bob"))

    def test_providers_of_one_owner_share_a_key_whichever_objects_they_are(self) -> None:
        assert self._key_with(_OwnedProvider("alice")) == self._key_with(_OwnedProvider("alice"))

    def test_a_provider_with_an_owner_and_one_without_get_different_keys(self) -> None:
        assert self._key_with(_OwnedProvider("alice")) != self._key_with(_Provider())

    def test_providers_without_an_owner_share_a_key(self) -> None:
        assert self._key_with(_Provider()) == self._key_with(_Provider())

    def test_an_empty_owner_is_no_owner(self) -> None:
        assert self._key_with(_OwnedProvider("")) == self._key_with(_Provider())


class TestTheKeyAsAName:
    def test_the_same_configs_get_the_same_key(self) -> None:
        configs = [MCPConfig(**_STDIO), MCPConfig(**_HTTP)]

        assert pool_key(configs) == pool_key(configs)

    def test_the_order_of_the_servers_does_not_matter(self) -> None:
        stdio, http = MCPConfig(**_STDIO), MCPConfig(**_HTTP)

        assert pool_key([stdio, http]) == pool_key([http, stdio])

    def test_a_server_that_is_not_in_the_list_makes_a_different_key(self) -> None:
        assert pool_key([MCPConfig(**_STDIO)]) != pool_key([MCPConfig(**_STDIO), MCPConfig(**_HTTP)])

    def test_a_config_without_a_field_is_read_as_the_default_of_the_model(self) -> None:
        @dataclass
        class _Bare:
            name: str
            type: str
            command: str
            args: list[str]

        bare = cast("MCPServerConfigProtocol", _Bare(name="files", type="stdio", command="npx", args=["server"]))

        assert pool_key([bare]) == _key(_STDIO)
