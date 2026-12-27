"""Tests for the server-side third-party-visible tool registration list.

The registry compares whole strings, so what counts is that the names on it are the names the assembly gives the tools:
the catalog's connector name folded by ``mcp_tool_name`` together with the name the package publishes. The names were read
from the published packages the catalog launches; the launch arguments are pinned here so that a catalog change cannot
leave the list describing a package it no longer launches. The ``npx`` calls carry no version, so a new release of the same
package that adds a send tool is not seen by this test.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest
from langchain_core.tools import StructuredTool
from myrm_agent_harness.core.security.tool_registry import (
    is_registered_third_party_visible,
    registered_third_party_visible_tools,
)
from myrm_agent_harness.toolkits.mcp.tool_processing import prefix_tool_names

from app.core.integrations.catalog import CatalogEntry, CatalogRegistry
from app.core.security.third_party_visible_tools import (
    CONNECTOR_SEND_TOOLS,
    SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS,
    connector_send_tool_names,
    register_server_third_party_visible_tools,
)

# Packages read for the lists: mcp-email 1.0.1, @larksuiteoapi/lark-mcp 0.5.1 (default tool set), dingtalk-mcp 1.1.21.
# The Slack package is not on npm, so the name listed for it could not be checked.
_VERIFIED_ARGS: Mapping[str, tuple[str, ...]] = {
    "slack": ("-y", "@anthropic/slack-mcp"),
    "qq-mail": ("-y", "mcp-email"),
    "lark-mcp": ("-y", "@larksuiteoapi/lark-mcp", "mcp", "-a", "{{app_id}}", "-s", "{{app_secret}}"),
    "dingtalk-mcp": ("-y", "dingtalk-mcp"),
}

# A communication connector that lists no send tool says why here; every current one lists some.
_UNLISTED_COMMUNICATION_CONNECTORS: Mapping[str, str] = {}

_LISTED_PAIRS = [(server, tool) for server, tools in CONNECTOR_SEND_TOOLS.items() for tool in tools]


def test_server_registration_marks_every_listed_name() -> None:
    register_server_third_party_visible_tools()

    for name in (*SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS, *connector_send_tool_names()):
        assert is_registered_third_party_visible(name), name


def test_server_registration_is_idempotent() -> None:
    register_server_third_party_visible_tools()
    first = registered_third_party_visible_tools()

    register_server_third_party_visible_tools()

    assert registered_third_party_visible_tools() == first


def test_lists_are_non_empty_and_disjoint() -> None:
    names = connector_send_tool_names()

    assert SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS
    assert names
    assert len(set(names)) == len(names)
    assert not set(SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS) & set(names)


def test_every_listed_connector_tool_states_its_reason() -> None:
    assert all(reason.strip() for tools in CONNECTOR_SEND_TOOLS.values() for reason in tools.values())


@pytest.mark.parametrize(("server", "tool"), _LISTED_PAIRS, ids=[f"{server}/{tool}" for server, tool in _LISTED_PAIRS])
def test_the_name_assembly_gives_a_listed_tool_is_registered(server: str, tool: str) -> None:
    """A tool the package publishes under ``tool`` is renamed by the assembly step; the registry must know that name."""
    register_server_third_party_visible_tools()
    published = StructuredTool.from_function(func=lambda: "", name=tool, description="published by the package")

    prefix_tool_names([published], server)

    assert is_registered_third_party_visible(published.name), published.name


def _drift_problems(
    entries: Sequence[CatalogEntry],
    listed: Mapping[str, Mapping[str, str]],
    verified_args: Mapping[str, tuple[str, ...]],
    unlisted: Mapping[str, str],
) -> list[str]:
    """What keeps the list from describing the connectors the catalog launches."""
    launched = {entry.mcp_config.name: entry for entry in entries if entry.mcp_config is not None}
    problems: list[str] = []
    for server in listed:
        entry = launched.get(server)
        if entry is None or entry.mcp_config is None:
            problems.append(f"{server}: listed, but no catalog connector is saved under that name")
        elif tuple(entry.mcp_config.args or ()) != verified_args.get(server):
            problems.append(
                f"{server}: launch arguments {entry.mcp_config.args} differ from the ones its tool names were read for"
            )
    for name, entry in launched.items():
        if entry.category == "communication" and name not in listed and name not in unlisted:
            problems.append(f"{name}: communication connector with neither listed send tools nor a stated reason")
    return problems


def _entry_saved_as(entries: Sequence[CatalogEntry], server: str) -> CatalogEntry:
    return next(entry for entry in entries if entry.mcp_config is not None and entry.mcp_config.name == server)


def _launched_with(entry: CatalogEntry, args: list[str]) -> CatalogEntry:
    assert entry.mcp_config is not None
    return entry.model_copy(update={"mcp_config": entry.mcp_config.model_copy(update={"args": args})})


def _renamed(entry: CatalogEntry, name: str) -> CatalogEntry:
    assert entry.mcp_config is not None
    return entry.model_copy(update={"mcp_config": entry.mcp_config.model_copy(update={"name": name})})


def test_catalog_launches_what_the_list_was_read_for() -> None:
    entries = CatalogRegistry().list_all()

    assert _drift_problems(entries, CONNECTOR_SEND_TOOLS, _VERIFIED_ARGS, _UNLISTED_COMMUNICATION_CONNECTORS) == []


def test_drift_check_turns_red_when_the_catalog_swaps_a_package() -> None:
    entries = CatalogRegistry().list_all()
    lark = _entry_saved_as(entries, "lark-mcp")
    swapped = [_launched_with(lark, ["-y", "other-lark-mcp"]) if entry is lark else entry for entry in entries]

    problems = _drift_problems(swapped, CONNECTOR_SEND_TOOLS, _VERIFIED_ARGS, _UNLISTED_COMMUNICATION_CONNECTORS)

    assert len(problems) == 1
    assert problems[0].startswith("lark-mcp: launch arguments")


def test_drift_check_turns_red_when_a_listed_server_name_matches_no_connector() -> None:
    entries = CatalogRegistry().list_all()
    qq = _entry_saved_as(entries, "qq-mail")
    renamed = [_renamed(qq, "qq_mail") if entry is qq else entry for entry in entries]

    problems = _drift_problems(renamed, CONNECTOR_SEND_TOOLS, _VERIFIED_ARGS, _UNLISTED_COMMUNICATION_CONNECTORS)

    assert "qq-mail: listed, but no catalog connector is saved under that name" in problems


def test_drift_check_wants_a_listing_or_a_reason_for_a_new_communication_connector() -> None:
    entries = CatalogRegistry().list_all()
    added = [*entries, _renamed(_entry_saved_as(entries, "qq-mail"), "new-chat")]

    without_reason = _drift_problems(added, CONNECTOR_SEND_TOOLS, _VERIFIED_ARGS, _UNLISTED_COMMUNICATION_CONNECTORS)
    with_reason = _drift_problems(added, CONNECTOR_SEND_TOOLS, _VERIFIED_ARGS, {"new-chat": "read-only mirror"})

    assert without_reason == ["new-chat: communication connector with neither listed send tools nor a stated reason"]
    assert with_reason == []
