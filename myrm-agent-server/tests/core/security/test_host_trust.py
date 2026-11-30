"""Which connections the server trusts to act as the user on this machine.

[INPUT]
- app.core.security.host_trust (POS: the predicate the terminal, the setup command and the delivery of a session share)

[OUTPUT]
- Coverage that only the zones the agent's own shell tools are open to are trusted, that a zone the middleware did not
  record or a name nobody knows is refused, and that the zone is read from the state the middleware sets

[POS]
This is the line between a connection that may open a terminal, plant a setup command or push with the user's git account,
and one that may not: a mistake here is an open door, so the unknown and the absent are tested as hard as the known.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.security.host_trust import trust_zone_of, zone_trusts_host_tools


@pytest.mark.parametrize("zone", ["local_trusted", "managed"])
def test_a_zone_the_agents_shell_tools_are_open_to_is_trusted(zone: str) -> None:
    assert zone_trusts_host_tools(zone) is True


@pytest.mark.parametrize("zone", ["remote_exposed", None, "", "unknown", "somewhere_else", "LOCAL_TRUSTED", " local_trusted"])
def test_a_remote_zone_an_absent_one_and_an_unknown_one_are_refused(zone: str | None) -> None:
    assert zone_trusts_host_tools(zone) is False


def test_the_zone_is_what_the_middleware_recorded() -> None:
    assert trust_zone_of(SimpleNamespace(state=SimpleNamespace(trust_zone="remote_exposed"))) == "remote_exposed"  # type: ignore[arg-type]


@pytest.mark.parametrize("recorded", [None, 3, b"local_trusted", ["local_trusted"]])
def test_a_zone_that_is_not_text_is_no_zone(recorded: object) -> None:
    assert trust_zone_of(SimpleNamespace(state=SimpleNamespace(trust_zone=recorded))) is None  # type: ignore[arg-type]


def test_a_connection_the_middleware_did_not_describe_has_no_zone() -> None:
    assert trust_zone_of(SimpleNamespace(state=SimpleNamespace())) is None  # type: ignore[arg-type]
