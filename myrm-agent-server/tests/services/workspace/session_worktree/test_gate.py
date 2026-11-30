"""Who may deliver a session's work with the user's accounts, and who may run the user's setup command.

[INPUT]
- app.services.workspace.session_worktree.gate (POS: the two decisions under test)

[OUTPUT]
- Coverage that a hosted deployment refuses both whatever the connection, that a connection the server does not trust with
  the machine's shell is refused both, and that the reason names which of the two it was

[POS]
Both reach beyond the host as the user (their git account and ``gh`` login; a shell line of theirs), so the deployment is
asked first and the connection second.
"""

from __future__ import annotations

import dataclasses

import pytest

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.workspace.session_worktree import gate
from app.services.workspace.session_worktree.gate import Unavailable, delivery_unavailable, setup_command_unavailable

_LOCAL = "local_trusted"


def _deployment(monkeypatch: pytest.MonkeyPatch, *, delivery: bool = True, terminal: bool = True) -> None:
    monkeypatch.setattr(
        gate,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(
            get_deployment_capabilities(), allows_account_delivery=delivery, allows_interactive_terminal=terminal
        ),
    )


def test_a_local_connection_may_deliver_and_run_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    _deployment(monkeypatch)

    assert delivery_unavailable(_LOCAL) is None
    assert setup_command_unavailable(_LOCAL) is None


@pytest.mark.parametrize("zone", ["remote_exposed", None, "", "somewhere_else"])
def test_a_connection_that_is_not_trusted_may_do_neither(monkeypatch: pytest.MonkeyPatch, zone: str | None) -> None:
    _deployment(monkeypatch)

    assert delivery_unavailable(zone) is Unavailable.REMOTE
    assert setup_command_unavailable(zone) is Unavailable.REMOTE


@pytest.mark.parametrize("zone", [_LOCAL, "managed", "remote_exposed", None])
def test_a_deployment_without_the_users_accounts_refuses_delivery_to_every_connection(
    monkeypatch: pytest.MonkeyPatch, zone: str | None
) -> None:
    _deployment(monkeypatch, delivery=False)

    assert delivery_unavailable(zone) is Unavailable.DEPLOYMENT


@pytest.mark.parametrize("zone", [_LOCAL, "managed", "remote_exposed", None])
def test_a_deployment_without_a_shell_for_users_refuses_the_command_to_every_connection(
    monkeypatch: pytest.MonkeyPatch, zone: str | None
) -> None:
    _deployment(monkeypatch, terminal=False)

    assert setup_command_unavailable(zone) is Unavailable.DEPLOYMENT


def test_the_two_decisions_are_independent(monkeypatch: pytest.MonkeyPatch) -> None:
    _deployment(monkeypatch, delivery=False, terminal=True)
    assert (delivery_unavailable(_LOCAL), setup_command_unavailable(_LOCAL)) == (Unavailable.DEPLOYMENT, None)

    _deployment(monkeypatch, delivery=True, terminal=False)
    assert (delivery_unavailable(_LOCAL), setup_command_unavailable(_LOCAL)) == (None, Unavailable.DEPLOYMENT)
