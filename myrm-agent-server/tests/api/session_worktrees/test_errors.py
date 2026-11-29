"""What the session worktree API answers for every way an operation can be refused.

[INPUT]
- app.api.session_worktrees.errors (POS: the maps from a refusal to an HTTP answer)

[OUTPUT]
- Coverage that every refusal the service and the delivery steps can give has an answer (a new one cannot ship unmapped),
  that its reason is its first detail, that a remote's failures are never a 401 or a 403, and that a message cannot leak a
  credential

[POS]
The client picks its own wording from the reason, so a refusal without a mapped answer would reach it as a 500 with no
reason: this is the guard that keeps the two enums and the maps in step.
"""

from __future__ import annotations

import pytest
from myrm_agent_harness.api.git_workspace import DeliveryError, DeliveryFailure

from app.api.session_worktrees.errors import delivery_error, refusal, session_error
from app.services.workspace.session_worktree.gate import Unavailable
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_api import details_of

_REMOTE_FAILURES = {
    DeliveryFailure.AUTH_REQUIRED,
    DeliveryFailure.NETWORK,
    DeliveryFailure.TIMEOUT,
    DeliveryFailure.GH_MISSING,
    DeliveryFailure.GH_UNAUTHENTICATED,
}


def _first_detail(exc: object) -> dict[str, str]:
    return details_of({"detail": exc.detail})[0]  # type: ignore[attr-defined]


@pytest.mark.parametrize("reason", list(SessionWorktreeFailure))
def test_every_refusal_of_the_service_has_an_answer_that_names_its_reason(reason: SessionWorktreeFailure) -> None:
    answer = session_error(SessionWorktreeError(reason))

    assert 400 <= answer.status_code <= 500
    assert _first_detail(answer) == {"field": "reason", "issue": reason.value}


@pytest.mark.parametrize("reason", list(DeliveryFailure))
def test_every_failure_of_a_delivery_step_has_an_answer_that_names_its_reason(reason: DeliveryFailure) -> None:
    answer = delivery_error(DeliveryError(reason))

    assert 400 <= answer.status_code <= 500
    assert _first_detail(answer) == {"field": "reason", "issue": reason.value}


@pytest.mark.parametrize("reason", sorted(_REMOTE_FAILURES))
def test_a_failure_of_the_remote_is_never_taken_for_the_users_own_session_ending(reason: DeliveryFailure) -> None:
    assert delivery_error(DeliveryError(reason)).status_code == 424


@pytest.mark.parametrize("reason", [reason for reason in DeliveryFailure if reason not in _REMOTE_FAILURES])
def test_no_other_delivery_failure_is_a_401_or_a_403(reason: DeliveryFailure) -> None:
    assert delivery_error(DeliveryError(reason)).status_code not in (401, 403, 424)


def test_a_refused_removal_says_how_many_files_it_would_have_lost() -> None:
    answer = session_error(SessionWorktreeError(SessionWorktreeFailure.UNDELIVERED_WORK, files=7))

    assert details_of({"detail": answer.detail}) == [
        {"field": "reason", "issue": "undelivered-work"},
        {"field": "files", "issue": "7"},
    ]


def test_a_refusal_without_files_carries_none() -> None:
    assert len(details_of({"detail": session_error(SessionWorktreeError(SessionWorktreeFailure.NOT_FOUND)).detail})) == 1


@pytest.mark.parametrize("unavailable", list(Unavailable))
def test_every_reason_an_action_is_closed_is_a_403_that_names_it(unavailable: Unavailable) -> None:
    answer = refusal(unavailable)

    assert answer.status_code == 403
    assert _first_detail(answer) == {"field": "reason", "issue": unavailable.value}


def test_a_credential_in_a_message_does_not_reach_the_client() -> None:
    answer = delivery_error(
        DeliveryError(
            DeliveryFailure.REJECTED,
            "failed to push to https://user:ghp_0123456789abcdefghijklmnopqrstuvwxyz0@github.com/a/b.git",
        )
    )

    assert "ghp_0123456789abcdefghijklmnopqrstuvwxyz0" not in str(answer.detail)
