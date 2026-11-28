"""Whether a terminal can be offered to a connection: the deployment decides first, then where it came from, then the machine."""

from __future__ import annotations

import dataclasses

import pytest

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.terminal import availability
from app.services.terminal.availability import Unavailable, terminal_unavailable

_LOCAL = "local_trusted"


def _decide(
    monkeypatch: pytest.MonkeyPatch, *, deployment_allows: bool, host_supports: bool, zone: str | None = _LOCAL
) -> Unavailable | None:
    monkeypatch.setattr(
        availability,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(get_deployment_capabilities(), allows_interactive_terminal=deployment_allows),
    )
    monkeypatch.setattr(availability, "terminal_supported", lambda: host_supports)
    return terminal_unavailable(zone)


def test_a_terminal_can_be_opened_where_the_deployment_allows_it_to_a_local_connection_on_a_machine_that_can_host_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _decide(monkeypatch, deployment_allows=True, host_supports=True) is None


def test_a_deployment_that_gives_no_shell_is_the_reason_whatever_else_is_true(monkeypatch: pytest.MonkeyPatch) -> None:
    for zone in (_LOCAL, "remote_exposed", None):
        for host_supports in (True, False):
            assert _decide(monkeypatch, deployment_allows=False, host_supports=host_supports, zone=zone) is Unavailable.DEPLOYMENT


@pytest.mark.parametrize("zone", ["remote_exposed", None, "", "somewhere_else", "LOCAL_TRUSTED"])
def test_a_connection_that_is_remote_or_of_unknown_origin_is_offered_no_terminal(
    monkeypatch: pytest.MonkeyPatch, zone: str | None
) -> None:
    assert _decide(monkeypatch, deployment_allows=True, host_supports=True, zone=zone) is Unavailable.REMOTE


def test_the_origin_is_the_reason_before_the_machine_is(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decide(monkeypatch, deployment_allows=True, host_supports=False, zone="remote_exposed") is Unavailable.REMOTE


def test_a_machine_that_cannot_host_a_terminal_is_the_reason_for_a_local_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decide(monkeypatch, deployment_allows=True, host_supports=False) is Unavailable.HOST
