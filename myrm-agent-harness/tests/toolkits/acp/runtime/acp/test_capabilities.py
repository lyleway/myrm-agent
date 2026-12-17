"""What the host takes from an agent's ``initialize`` answer.

An agent that takes ``additionalDirectories`` only when it creates a session keeps the folders of a resumed session as
they were, so the host is not given that capability for it.
"""

from __future__ import annotations

from acp.schema import AgentCapabilities as AdvertisedCapabilities
from acp.schema import InitializeResponse, SessionAdditionalDirectoriesCapabilities, SessionCapabilities

from myrm_agent_harness.toolkits.acp.drivers import driver_for
from myrm_agent_harness.toolkits.acp.runtime.acp.capabilities import AgentCapabilities

_ADVERTISES_FOLDERS = InitializeResponse(
    protocol_version=1,
    agent_capabilities=AdvertisedCapabilities(
        session_capabilities=SessionCapabilities(additional_directories=SessionAdditionalDirectoriesCapabilities())
    ),
)


def test_an_agent_that_advertises_folders_is_given_them() -> None:
    assert AgentCapabilities.of(_ADVERTISES_FOLDERS).additional_directories is True


def test_an_agent_that_takes_folders_only_at_creation_is_not_given_them() -> None:
    assert AgentCapabilities.of(_ADVERTISES_FOLDERS, driver_for("kimi")) == AgentCapabilities()
